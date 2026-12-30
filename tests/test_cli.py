"""CLI 命令与 doctor 自检测试。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
from typer.testing import CliRunner

from biliup_live.bililive_client import BililiveClient
from biliup_live.biliup_client import BiliupClient, CliResult
from biliup_live.cli import app, run_doctor_checks
from biliup_live.config import load_compatibility_manifest, load_config
from biliup_live.db import StateStore
from biliup_live.remuxer import CommandOutput, FlvRemuxer

PROJECT_ROOT = Path(__file__).resolve().parent.parent
runner = CliRunner()


def _write_test_config(tmp_path: Path, *, base_url: str = "") -> Path:
    rec_root = tmp_path / "rec"
    rec_root.mkdir(parents=True, exist_ok=True)
    cookie = tmp_path / "cookie.json"
    cookie.write_text(json.dumps({"cookie_info": {"cookies": []}}), encoding="utf-8")

    cfg_path = tmp_path / "app.toml"
    cfg_path.write_text(
        f"""
[app]
recordings_root = "{rec_root.as_posix()}"
db_path = "{(tmp_path / 'state.db').as_posix()}"
log_dir = "{(tmp_path / 'logs').as_posix()}"
compatibility_path = "{(PROJECT_ROOT / 'configs' / 'compatibility.toml').as_posix()}"
file_stable_seconds = 60

[bililive]
base_url = "{base_url}"

[upload]
default_cookie = "{cookie.as_posix()}"
min_file_size_mb = 0.001

[[rooms]]
platform = "抖音"
alias = "主播A"
""",
        encoding="utf-8",
    )
    return cfg_path


def test_doctor_validates_v08_v09_and_warns_out_of_range(tmp_path: Path) -> None:
    """doctor 应兼容 v0.8.0-apricity.1 与 v0.9.0-rc.6-apricity.1，并对超范围版本明确告警。"""
    cfg_path = _write_test_config(tmp_path, base_url="http://127.0.0.1:8080")
    cfg = load_config(cfg_path)
    manifest = load_compatibility_manifest(cfg.app.compatibility_path)

    fake_remuxer = FlvRemuxer(
        "ffmpeg", runner=lambda _c: CommandOutput(0, "ffmpeg version 7.1", "")
    )
    fake_biliup_ok = BiliupClient("biliup", runner=lambda _c: CliResult(0, "biliup 1.5.1\n", ""))

    for ver, expected_status in [
        ("v0.8.0-apricity.1", "OK"),
        ("v0.9.0-rc.6-apricity.1-1-g83855d4", "OK"),
        ("v0.10.0-rc.1", "WARN"),
    ]:

        def _make_handler(version_str: str):
            def handler(request: httpx.Request) -> httpx.Response:
                if request.url.path == "/api/info":
                    return httpx.Response(
                        200, json={"app_name": "bililive-go", "app_version": version_str}
                    )
                if request.url.path == "/api/pipeline/tasks/stats":
                    return httpx.Response(200, json={"running_count": 0, "pending_count": 0})
                raise AssertionError(request.url)

            return handler

        bl = BililiveClient(
            cfg.bililive.base_url,
            client=httpx.Client(transport=httpx.MockTransport(_make_handler(ver))),
        )
        checks = run_doctor_checks(
            cfg,
            manifest=manifest,
            biliup_client=fake_biliup_ok,
            remuxer=fake_remuxer,
            bililive_client=bl,
        )
        bl_check = next(c for c in checks if c.item == "bililive-go 接口")
        assert bl_check.status == expected_status, f"version={ver} got {bl_check}"
        assert all(c.status != "FAIL" for c in checks)


def test_cli_state_init_list_retry_and_sync_dry_run(tmp_path: Path) -> None:
    """验证 CLI state init / list / retry-failed 与 sync --dry-run 端到端行为。"""
    cfg_path = _write_test_config(tmp_path)

    # 1. state init（带 --parts 离线导入）
    res_init = runner.invoke(
        app,
        [
            "state",
            "init",
            "--config",
            str(cfg_path),
            "--platform",
            "抖音",
            "--alias",
            "主播A",
            "--bvid",
            "BV1TEST00001",
            "--parts",
            "75",
        ],
    )
    assert res_init.exit_code == 0, res_init.stdout
    assert "BV1TEST00001" in res_init.stdout

    # 2. 放入一个合规视频，执行 sync --dry-run 验证只输出计划且不动文件
    v1 = (
        tmp_path
        / "rec"
        / "抖音"
        / "主播A"
        / "videos"
        / "[2026-12-30 10-00-00][主播A][测试].mp4"
    )
    v1.parent.mkdir(parents=True, exist_ok=True)
    v1.write_bytes(b"z" * 4096)
    old = 1_700_000_000.0
    os.utime(v1, (old, old))

    res_dry = runner.invoke(app, ["sync", "--config", str(cfg_path), "--dry-run"])
    assert res_dry.exit_code == 0, res_dry.stdout
    assert "BV1TEST00001" in res_dry.stdout
    assert v1.is_file()

    # 3. 写入失败记录并用 state retry-failed 重置，再用 state list 查看
    cfg = load_config(cfg_path)
    store = StateStore(cfg.app.db_path)
    store.upsert_file_task(v1, "抖音", "主播A", 4096, "failed", last_error="boom")

    res_list = runner.invoke(app, ["state", "list", "--config", str(cfg_path)])
    assert res_list.exit_code == 0
    assert "BV1TEST00001" in res_list.stdout

    res_retry = runner.invoke(app, ["state", "retry-failed", "--config", str(cfg_path)])
    assert res_retry.exit_code == 0
    assert "已重置 1 条" in res_retry.stdout
    assert store.get_file_task(v1).status == "discovered"
