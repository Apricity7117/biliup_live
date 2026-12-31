"""FastAPI Web 运维台后端全路由、安全脱敏、防路径穿越、单飞互斥与口令鉴权集成测试。"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from biliup_live.bilibili_login import BilibiliLoginService
from biliup_live.bililive_client import BililiveClient
from biliup_live.biliup_client import BiliupClient, CliResult
from biliup_live.config_store import load_runtime_config
from biliup_live.remuxer import CommandOutput, FlvRemuxer
from biliup_live.runtime import RuntimeController
from biliup_live.web import WebContext, create_app

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _setup_test_env(
    tmp_path: Path,
    *,
    web_token: str = "",
    biliup_runner=None,
    login_service: BilibiliLoginService | None = None,
    static_dir: Path | None = None,
):
    rec_root = tmp_path / "rec"
    rec_root.mkdir(parents=True, exist_ok=True)
    cookies_dir = tmp_path / "cookies"
    cookies_dir.mkdir(parents=True, exist_ok=True)
    main_cookie = cookies_dir / "main.json"
    main_cookie.write_text(
        json.dumps(
            {"cookie_info": {"cookies": [{"name": "SESSDATA", "value": "SECRET_TOKEN_XYZ"}]}}
        ),
        encoding="utf-8",
    )
    alt_cookie = cookies_dir / "alt.json"
    alt_cookie.write_text(json.dumps({"cookie_info": {"cookies": []}}), encoding="utf-8")

    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "biliup_live.log").write_text(
        "2026-12-30 10:00:00 [INFO] biliup_live: 服务启动成功\n"
        "2026-12-30 10:01:00 [WARNING] biliup_live: 检测到超大文件告警\n"
        "2026-12-30 10:02:00 [ERROR] biliup_live: 上传限流 601\n",
        encoding="utf-8",
    )

    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{rec_root.as_posix()}"
db_path = "{(tmp_path / 'data' / 'state.db').as_posix()}"
log_dir = "{log_dir.as_posix()}"
compatibility_path = "{(PROJECT_ROOT / 'configs' / 'compatibility.toml').as_posix()}"
file_stable_seconds = 60

[bililive]
base_url = "http://127.0.0.1:8080"

[upload]
default_cookie = "{main_cookie.as_posix()}"
min_file_size_mb = 0.001
lines = ["bda2"]

[web]
cookies_dir = "{cookies_dir.as_posix()}"
covers_dir = "{(tmp_path / 'covers').as_posix()}"

[[rooms]]
platform = "抖音"
alias = "主播A"
display_name = "主播A"
season_id = 100001
section_id = 200001
archive_mode = "shared_season"
""",
        encoding="utf-8",
    )

    _, store, cfg_store = load_runtime_config(cfg_path)
    calls: list[list[str]] = []

    def default_biliup_runner(cmd: list[str]) -> CliResult:
        calls.append(cmd)
        if "--version" in cmd:
            return CliResult(0, "biliup 1.5.1\n", "")
        if "auth" in cmd and "status" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "logged_in": True,
                            "status": "valid",
                            "uid": 9527,
                            "nickname": "脱敏昵称",
                            "level": 6,
                            "online_verified": "--offline" not in cmd,
                            "expires_at": "2027-06-01T00:00:00Z",
                            "verify_note": "ok",
                        },
                    }
                ),
                "",
            )
        if "auth" in cmd and "refresh" in cmd:
            return CliResult(0, json.dumps({"success": True, "data": {"refreshed": True}}), "")
        if "categories" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "total": 2,
                            "items": [
                                {
                                    "id": 65,
                                    "name": "网络游戏",
                                    "desc": "网游",
                                    "parent_id": 4,
                                    "parent_name": "游戏",
                                },
                                {
                                    "id": 171,
                                    "name": "电子竞技",
                                    "desc": "电竞",
                                    "parent_id": 4,
                                    "parent_name": "游戏",
                                },
                            ],
                        },
                    }
                ),
                "",
            )
        if "recommend-tags" in cmd:
            return CliResult(
                0, json.dumps({"success": True, "data": {"tags": ["游戏", "回放"]}}), ""
            )
        if "season" in cmd and "list" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": [
                            {
                                "season": {"id": 100001, "title": "合集A"},
                                "sections": {
                                    "sections": [
                                        {"id": 200001, "title": "正片", "seasonId": 100001}
                                    ]
                                },
                            }
                        ],
                    }
                ),
                "",
            )
        if "season" in cmd and "sections" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "season": {"id": 100001, "title": "合集A"},
                            "sections": [
                                {
                                    "section": {"id": 200001, "title": "正片", "seasonId": 100001},
                                    "episodes": [
                                        {
                                            "id": 11,
                                            "aid": 22,
                                            "bvid": "BV1ONLINE88",
                                            "title": "存量",
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                ),
                "",
            )
        if "video" in cmd and "list" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "total": 1,
                            "total_pages": 1,
                            "archives": [
                                {
                                    "aid": 22,
                                    "bvid": "BV1ONLINE88",
                                    "title": "存量",
                                    "cover": "",
                                    "state": 0,
                                    "state_desc": "开放浏览",
                                    "ctime": 1700000000,
                                    "ptime": 1700000100,
                                }
                            ],
                        },
                    }
                ),
                "",
            )
        if "video" in cmd and "status" in cmd:
            return CliResult(
                0,
                json.dumps(
                    {
                        "success": True,
                        "data": {
                            "bvid": cmd[-1],
                            "aid": 22,
                            "title": "存量",
                            "state": 0,
                            "state_desc": "开放浏览",
                            "videos_count": 42,
                        },
                    }
                ),
                "",
            )
        return CliResult(0, json.dumps({"success": True, "data": {}}), "")

    def bililive_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/info":
            return httpx.Response(
                200, json={"app_name": "bililive-go", "app_version": "v0.9.0-rc.6-apricity.1"}
            )
        if request.url.path == "/api/pipeline/tasks/stats":
            return httpx.Response(200, json={"running_count": 0, "pending_count": 0})
        if request.url.path == "/api/lives":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "1",
                        "platform_cn_name": "抖音",
                        "host_name": "主播A原名",
                        "nick_name": "主播A",
                        "listening": True,
                        "recording": False,
                    },
                    {
                        "id": "2",
                        "platform_cn_name": "B站",
                        "host_name": "新主播B",
                        "nick_name": "新主播B",
                        "listening": True,
                        "recording": True,
                    },
                ],
            )
        raise AssertionError(request.url)

    runner_fn = biliup_runner or default_biliup_runner
    bu_factory = lambda _cfg: BiliupClient("biliup", runner=runner_fn)  # noqa: E731
    bl_factory = lambda cfg: (  # noqa: E731
        BililiveClient(
            cfg.bililive.base_url,
            client=httpx.Client(transport=httpx.MockTransport(bililive_handler)),
        )
        if cfg.bililive.base_url
        else None
    )
    rmx_factory = lambda _cfg: FlvRemuxer(  # noqa: E731
        "ffmpeg", runner=lambda _c: CommandOutput(0, "ffmpeg version 7.1", "")
    )

    controller = RuntimeController(
        cfg_store,
        store,
        biliup_factory=bu_factory,
        bililive_factory=bl_factory,
        remuxer_factory=rmx_factory,
    )
    ctx = WebContext(
        cfg_store,
        store,
        controller,
        web_token=web_token,
        biliup_factory=bu_factory,
        bililive_factory=bl_factory,
        remuxer_factory=rmx_factory,
        login_service=login_service,
        static_dir=static_dir,
    )
    return TestClient(create_app(ctx)), ctx, calls, tmp_path


def test_settings_cookies_covers_and_path_traversal_defense(tmp_path: Path) -> None:
    """覆盖全局配置读写、备份导出、凭证上传脱敏、刷新、封面预览与路径穿越阻断。"""
    client, _ctx, _calls, root = _setup_test_env(tmp_path)

    # 1. 读取并更新全局配置
    r_get = client.get("/api/v1/settings")
    assert r_get.status_code == 200
    data = r_get.json()
    assert data["upload"]["default_tid"] == 65

    data["upload"]["default_tid"] = 171
    data["app_runtime"]["scan_interval_seconds"] = 120
    r_put = client.put(
        "/api/v1/settings",
        json={"app_runtime": data["app_runtime"], "upload": data["upload"]},
    )
    assert r_put.status_code == 200
    assert r_put.json()["upload"]["default_tid"] == 171

    # 导出 JSON/TOML 严禁包含凭证密钥
    exp_json = client.get("/api/v1/settings/export?format=json")
    assert exp_json.status_code == 200
    assert "SECRET_TOKEN_XYZ" not in exp_json.text
    exp_toml = client.get("/api/v1/settings/export?format=toml")
    assert exp_toml.status_code == 200
    assert "SECRET_TOKEN_XYZ" not in exp_toml.text

    # 2. 凭证枚举（脱敏）、上传、路径穿越拦截、刷新
    r_ck = client.get("/api/v1/cookies?check=online")
    assert r_ck.status_code == 200
    assert "SECRET_TOKEN_XYZ" not in r_ck.text
    assert r_ck.json()[0]["uid"] == 9527
    assert r_ck.json()[0]["nickname"] == "脱敏昵称"

    # 合法凭证上传
    up_ok = client.post(
        "/api/v1/cookies/upload",
        files={"file": ("sub_acc.json", b'{"cookie_info":{}}', "application/json")},
    )
    assert up_ok.status_code == 200
    assert up_ok.json()["filename"] == "sub_acc.json"

    # 路径穿越与非法文件名阻断
    up_bad1 = client.post(
        "/api/v1/cookies/upload",
        files={"file": ("../escape.json", b"{}", "application/json")},
    )
    assert up_bad1.status_code == 400
    up_bad2 = client.post(
        "/api/v1/cookies/status",
        json={"cookie": "/etc/passwd"},
    )
    assert up_bad2.status_code == 400

    # 刷新登录态
    ref = client.post("/api/v1/cookies/refresh", json={"cookie": "main.json"})
    assert ref.status_code == 200 and ref.json()["ok"] is True

    # 3. 封面上传、预览与路径穿越阻断
    cov_ok = client.post(
        "/api/v1/covers/upload",
        files={"file": ("banner.png", b"\x89PNG\r\n\x1a\nDATA", "image/png")},
    )
    assert cov_ok.status_code == 200
    preview = client.get(cov_ok.json()["preview_url"])
    assert preview.status_code == 200
    assert preview.content.startswith(b"\x89PNG")

    cov_bad = client.get("/api/v1/covers/file/..%2Fmain.json")
    assert cov_bad.status_code in {400, 404}


def test_rooms_archives_upstream_tasks_dry_run_doctor_and_logs(tmp_path: Path) -> None:
    """覆盖房间 CRUD、录播导入、合集代理与分区缓存、活跃稿件接管校准、任务重试、演练与日志自检。"""
    client, ctx, calls, root = _setup_test_env(tmp_path)

    # 1. bililive-go 状态与房间导入
    bl_status = client.get("/api/v1/bililive/status")
    assert bl_status.status_code == 200 and bl_status.json()["reachable"] is True
    lives = client.get("/api/v1/bililive/lives").json()
    assert len(lives) == 2
    assert lives[0]["already_managed"] is True
    assert lives[1]["already_managed"] is False

    imp = client.post(
        "/api/v1/rooms/import-bililive",
        json={"items": [{"platform": "B站", "alias": "新主播B"}]},
    )
    assert imp.status_code == 200 and imp.json()["added"] == ["B站/新主播B"]

    # 同共享合集不同账号 -> 422 拦截
    conflict = client.post(
        "/api/v1/rooms",
        json={
            "platform": "虎牙",
            "alias": "冲突主播",
            "cookie": str(root / "cookies" / "alt.json"),
            "season_id": 100001,
            "section_id": 200001,
            "archive_mode": "shared_season",
        },
    )
    assert conflict.status_code == 422

    # 2. 内置 biliup 代理（分区树缓存、推荐标签、合集小节、近期稿件）
    cat1 = client.get("/api/v1/biliup/categories")
    cat2 = client.get("/api/v1/biliup/categories")
    assert cat1.status_code == 200 and cat2.status_code == 200
    assert len(cat1.json()["tree"]) == 1
    # 两次请求命中内存缓存，仅调用一次 biliup video categories
    assert sum(1 for c in calls if "categories" in c) == 1

    rtags = client.post("/api/v1/biliup/recommend-tags", json={"title": "测试", "tid": 65})
    assert rtags.status_code == 200 and rtags.json()["tags"] == ["游戏", "回放"]

    seasons = client.get("/api/v1/biliup/seasons").json()
    assert seasons[0]["id"] == 100001
    sec_detail = client.get("/api/v1/biliup/seasons/100001/sections").json()
    assert sec_detail[0]["episodes"][0]["bvid"] == "BV1ONLINE88"
    vids = client.get("/api/v1/biliup/videos").json()
    assert vids["archives"][0]["bvid"] == "BV1ONLINE88"

    # 3. 活跃稿件一键接管、线上校准、重置
    take = client.post(
        "/api/v1/archives/takeover",
        json={"archive_key": "section:200001", "bvid": "BV1ONLINE88"},
    )
    assert take.status_code == 200
    assert take.json()["part_count"] == 42

    cal = client.post("/api/v1/archives/calibrate", json={"archive_key": "section:200001"})
    assert cal.status_code == 200 and len(cal.json()["updated"]) == 1

    # 4. 放置测试视频跑演练预览
    v_file = (
        root / "rec" / "抖音" / "主播A" / "videos" / "[2026-12-30 10-00-00][主播A][演练].mp4"
    )
    v_file.parent.mkdir(parents=True, exist_ok=True)
    v_file.write_bytes(b"v" * 4096)
    old = 1_700_000_000.0
    os.utime(v_file, (old, old))

    dry = client.post("/api/v1/runtime/dry-run", json={})
    assert dry.status_code == 200
    assert dry.json()["total_candidates"] == 1
    assert dry.json()["actions"][0]["action"] == "append"
    assert dry.json()["actions"][0]["target_bvid"] == "BV1ONLINE88"

    # 5. 任务队列查询与重试
    ctx.store.upsert_file_task(v_file, "抖音", "主播A", 4096, "failed", last_error="err")
    ft = client.get("/api/v1/tasks/files?status=failed").json()
    assert len(ft) == 1
    retry_f = client.post("/api/v1/tasks/files/retry-failed", json={"task_id": ft[0]["id"]})
    assert retry_f.json()["reset_count"] == 1

    ctx.store.enqueue_season_task(
        bvid="BV1STASK01",
        platform="抖音",
        alias="主播A",
        season_id=100001,
        section_id=200001,
        season_name=None,
    )
    ctx.store.update_season_task("BV1STASK01", status="failed", last_error="rejected")
    retry_s = client.post("/api/v1/tasks/seasons/BV1STASK01/retry")
    assert retry_s.status_code == 200 and retry_s.json()["status"] == "pending"

    # 6. 环境自检 doctor 与日志筛选
    doc = client.get("/api/v1/system/doctor")
    assert doc.status_code == 200 and doc.json()["overall"] == "OK"

    logs = client.get("/api/v1/system/logs?level=ERROR&keyword=601")
    assert logs.status_code == 200
    assert logs.json()["total_returned"] == 1
    assert "601" in logs.json()["lines"][0]


def test_web_token_auth_and_singleflight_409_and_spa(tmp_path: Path) -> None:
    """验证可选口令鉴权、单飞并发同步返回 409 Conflict 及 SPA 静态回退。"""
    static_dir = tmp_path / "dist"
    static_dir.mkdir(parents=True, exist_ok=True)
    (static_dir / "index.html").write_text(
        "<html><body>BILIUP-LIVE-SPA</body></html>",
        encoding="utf-8",
    )

    entered = threading.Event()
    release = threading.Event()

    def slow_runner(cmd: list[str]) -> CliResult:
        if "video" in cmd and "status" in cmd:
            entered.set()
            release.wait(timeout=5.0)
        return CliResult(
            0,
            json.dumps(
                {
                    "success": True,
                    "data": {
                        "bvid": "BV1LOCK",
                        "aid": 1,
                        "title": "t",
                        "state": -1,
                        "state_desc": "审核中",
                        "videos_count": 1,
                    },
                }
            ),
            "",
        )

    client, ctx, _calls, _root = _setup_test_env(
        tmp_path,
        web_token="my-secret-pass",
        biliup_runner=slow_runner,
        static_dir=static_dir,
    )

    # 1. 免鉴权接口与 SPA 首页放行，受保护 API 返回 401
    assert client.get("/api/v1/health").status_code == 200
    assert "BILIUP-LIVE-SPA" in client.get("/").text
    assert "BILIUP-LIVE-SPA" in client.get("/rooms/edit").text
    assert client.get("/api/v1/settings").status_code == 401

    # 错误口令 401，正确口令登录获得会话 Cookie
    assert client.post("/api/v1/auth/login", json={"token": "wrong"}).status_code == 401
    login = client.post("/api/v1/auth/login", json={"token": "my-secret-pass"})
    assert login.status_code == 200 and login.json()["authenticated"] is True
    assert client.get("/api/v1/settings").status_code == 200

    # 2. 单飞并发触发同步 -> 第二次立即返回 409 Conflict
    ctx.store.enqueue_season_task(
        bvid="BV1LOCK",
        platform="抖音",
        alias="主播A",
        season_id=100001,
        section_id=200001,
        season_name=None,
    )
    r1 = client.post("/api/v1/runtime/sync", json={"async_mode": True, "force_season_check": True})
    assert r1.status_code == 200
    assert entered.wait(timeout=3.0)

    r2 = client.post("/api/v1/runtime/sync", json={"async_mode": True})
    assert r2.status_code == 409

    release.set()

    # 3. 登出后再次访问受保护接口返回 401，Bearer Token 仍可访问
    client.post("/api/v1/auth/logout")
    assert client.get("/api/v1/settings").status_code == 401
    assert (
        client.get(
            "/api/v1/settings",
            headers={"Authorization": "Bearer my-secret-pass"},
        ).status_code
        == 200
    )


def test_bilibili_qrcode_web_cookie_and_sms_login_routes(tmp_path: Path) -> None:
    """验证扫码登录、网页 Cookie 登录、短信登录路由、脱敏保护、设为默认与路径穿越拦截。"""
    qr_polls = 0

    def login_handler(request: httpx.Request) -> httpx.Response:
        nonlocal qr_polls
        login_data = {
            "cookie_info": {
                "cookies": [
                    {"name": "SESSDATA", "value": "NEVER_LEAK_SESSDATA"},
                    {"name": "bili_jct", "value": "NEVER_LEAK_JCT"},
                ]
            },
            "sso": ["https://passport.bilibili.com/api/v2/sso"],
            "token_info": {
                "access_token": "NEVER_LEAK_ACCESS",
                "expires_in": 15552000,
                "mid": 952700,
                "refresh_token": "NEVER_LEAK_REFRESH",
            },
        }
        if request.url.path == "/x/passport-tv-login/qrcode/auth_code":
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {"url": "https://passport.bilibili.com/scan?id=1", "auth_code": "AC99"},
                },
            )
        if request.url.path == "/x/passport-tv-login/qrcode/poll":
            qr_polls += 1
            if qr_polls == 1:
                return httpx.Response(200, json={"code": 86090, "message": "已扫码"})
            return httpx.Response(200, json={"code": 0, "data": login_data})
        if request.url.path == "/x/passport-tv-login/h5/qrcode/confirm":
            return httpx.Response(200, json={"code": 0, "message": "0"})
        if request.url.path == "/x/passport-login/sms/send":
            return httpx.Response(200, json={"code": 0, "data": {"captcha_key": "CK1"}})
        if request.url.path == "/x/passport-login/login/sms":
            return httpx.Response(200, json={"code": 0, "data": login_data})
        raise AssertionError(request.url)

    mock_login = BilibiliLoginService(
        client=httpx.Client(transport=httpx.MockTransport(login_handler))
    )
    client, _ctx, _calls, root = _setup_test_env(tmp_path, login_service=mock_login)

    # 1. 扫码登录：start -> scanned -> confirmed 并自动设为默认账号
    st = client.post("/api/v1/cookies/login/qrcode/start")
    assert st.status_code == 200
    sid = st.json()["session_id"]
    assert st.json()["qr_url"].startswith("https://passport.bilibili.com/")

    # 非法文件名路径穿越提前拦截（400）
    bad_poll = client.post(
        "/api/v1/cookies/login/qrcode/poll",
        json={"session_id": sid, "filename": "../evil.json"},
    )
    assert bad_poll.status_code == 400

    p1 = client.post("/api/v1/cookies/login/qrcode/poll", json={"session_id": sid})
    assert p1.status_code == 200 and p1.json()["status"] == "scanned"

    p2 = client.post(
        "/api/v1/cookies/login/qrcode/poll",
        json={"session_id": sid, "set_as_default": True},
    )
    assert p2.status_code == 200
    body = p2.json()
    assert body["status"] == "confirmed"
    assert body["account"]["filename"] == "952700.json"
    assert body["account"]["is_default"] is True
    for secret in (
        "NEVER_LEAK_SESSDATA",
        "NEVER_LEAK_JCT",
        "NEVER_LEAK_ACCESS",
        "NEVER_LEAK_REFRESH",
    ):
        assert secret not in p2.text
    assert (root / "cookies" / "952700.json").is_file()

    # 2. 网页 Cookie 登录（指定自定义文件名，不带 .json 自动补全）
    wc = client.post(
        "/api/v1/cookies/login/web-cookies",
        json={"raw_cookie": "SESSDATA=s1; bili_jct=j1", "filename": "web_acc"},
    )
    assert wc.status_code == 200
    assert wc.json()["filename"] == "web_acc.json"
    assert "NEVER_LEAK_ACCESS" not in wc.text
    assert (root / "cookies" / "web_acc.json").is_file()

    # 3. 短信验证码登录
    sms_send = client.post("/api/v1/cookies/login/sms/send", json={"phone": "13800138000"})
    assert sms_send.status_code == 200 and sms_send.json()["status"] == "sent"
    sms_ok = client.post(
        "/api/v1/cookies/login/sms/verify",
        json={
            "session_id": sms_send.json()["session_id"],
            "code": "654321",
            "filename": "sms_acc.json",
        },
    )
    assert sms_ok.status_code == 200
    assert sms_ok.json()["filename"] == "sms_acc.json"
    assert "NEVER_LEAK_REFRESH" not in sms_ok.text
    assert (root / "cookies" / "sms_acc.json").is_file()
