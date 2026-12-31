"""B 站多方式登录协议与会话管理器单元测试。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from biliup_live.bilibili_login import (
    BILI_TV_APP_KEY,
    BILI_TV_APP_SEC,
    BilibiliLoginError,
    BilibiliLoginService,
    parse_web_cookie_pair,
    save_credential_atomic,
    sign_bili_params,
)


def _sample_login_data(mid: int = 123456) -> dict:
    return {
        "cookie_info": {
            "cookies": [
                {"name": "SESSDATA", "value": "TOP_SECRET_SESSDATA", "expires": 1900000000},
                {"name": "bili_jct", "value": "TOP_SECRET_CSRF", "expires": 1900000000},
                {"name": "DedeUserID", "value": str(mid), "expires": 1900000000},
            ],
            "domains": [".bilibili.com"],
        },
        "sso": ["https://passport.bilibili.com/api/v2/sso"],
        "token_info": {
            "access_token": "TOP_SECRET_ACCESS",
            "expires_in": 15552000,
            "mid": mid,
            "refresh_token": "TOP_SECRET_REFRESH",
        },
    }


def test_sign_bili_params_and_cookie_parsing() -> None:
    """验证 B 站客户端 MD5 签名顺序与网页 Cookie 提取逻辑。"""
    signed = sign_bili_params({"ts": "1700000000", "appkey": BILI_TV_APP_KEY}, BILI_TV_APP_SEC)
    base = f"appkey={BILI_TV_APP_KEY}&ts=1700000000"
    expected = hashlib.md5(f"{base}{BILI_TV_APP_SEC}".encode()).hexdigest()
    assert signed == f"{base}&sign={expected}"

    sess, jct = parse_web_cookie_pair(
        raw_cookie="Cookie: buvid3=abc; SESSDATA=foo%2Cbar*1; bili_jct=csrf123; DedeUserID=9"
    )
    assert sess == "foo%2Cbar*1"
    assert jct == "csrf123"

    with pytest.raises(BilibiliLoginError):
        parse_web_cookie_pair(raw_cookie="buvid3=only_this")


def test_qrcode_login_full_lifecycle_and_atomic_save(tmp_path: Path) -> None:
    """覆盖扫码获取二维码、pending/scanned/confirmed 流转与 biliup 兼容格式落盘。"""
    poll_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        if request.url.path == "/x/passport-tv-login/qrcode/auth_code":
            form = parse_qs(request.content.decode("utf-8"))
            assert form["appkey"] == [BILI_TV_APP_KEY]
            assert "sign" in form
            return httpx.Response(
                200,
                json={
                    "code": 0,
                    "data": {
                        "url": "https://passport.bilibili.com/h5-app/passport/login/scan?auth_code=AC1",
                        "auth_code": "AC1",
                    },
                },
            )
        if request.url.path == "/x/passport-tv-login/qrcode/poll":
            poll_count += 1
            if poll_count == 1:
                return httpx.Response(200, json={"code": 86039, "message": "未扫码"})
            if poll_count == 2:
                return httpx.Response(200, json={"code": 86090, "message": "已扫码未确认"})
            return httpx.Response(200, json={"code": 0, "data": _sample_login_data(668899)})
        raise AssertionError(request.url)

    svc = BilibiliLoginService(client=httpx.Client(transport=httpx.MockTransport(handler)))
    started = svc.start_qrcode_login()
    assert started.qr_url.startswith("https://passport.bilibili.com/")

    r1 = svc.poll_qrcode_login(started.session_id)
    assert r1.status == "pending" and r1.credential is None

    r2 = svc.poll_qrcode_login(started.session_id)
    assert r2.status == "scanned" and r2.credential is None

    r3 = svc.poll_qrcode_login(started.session_id)
    assert r3.status == "confirmed" and r3.credential is not None
    assert r3.credential.mid == 668899
    assert r3.credential.platform == "BiliTV"

    # 确认后会话应已被清理
    r4 = svc.poll_qrcode_login(started.session_id)
    assert r4.status == "expired"

    # 原子落盘并核验 biliup LoginInfo 结构和权限
    out_file = tmp_path / "668899.json"
    save_credential_atomic(out_file, r3.credential)
    saved = json.loads(out_file.read_text(encoding="utf-8"))
    assert saved["platform"] == "BiliTV"
    assert saved["token_info"]["mid"] == 668899
    assert saved["cookie_info"]["cookies"][0]["name"] == "SESSDATA"
    if os.name == "posix":
        assert (out_file.stat().st_mode & 0o777) == 0o600


def test_web_cookie_and_sms_login_flows() -> None:
    """覆盖网页 Cookie 自动确认换绑 TV 凭证与短信登录（含滑块风控分支）。"""
    sms_mode = "send"

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/x/passport-tv-login/qrcode/auth_code":
            return httpx.Response(
                200,
                json={"code": 0, "data": {"url": "https://b23.tv/qr", "auth_code": "WEB_AC"}},
            )
        if request.url.path == "/x/passport-tv-login/h5/qrcode/confirm":
            assert "SESSDATA=my_sess" in request.headers["Cookie"]
            assert "bili_jct=my_jct" in request.headers["Cookie"]
            return httpx.Response(200, json={"code": 0, "message": "0"})
        if request.url.path == "/x/passport-tv-login/qrcode/poll":
            return httpx.Response(200, json={"code": 0, "data": _sample_login_data(778899)})
        if request.url.path == "/x/passport-login/sms/send":
            if sms_mode == "recaptcha":
                return httpx.Response(
                    200,
                    json={
                        "code": 0,
                        "data": {"recaptcha_url": "https://www.bilibili.com/h5/project-msg-pad"},
                    },
                )
            return httpx.Response(200, json={"code": 0, "data": {"captcha_key": "CK_OK"}})
        if request.url.path == "/x/passport-login/login/sms":
            form = parse_qs(request.content.decode("utf-8"))
            assert form["captcha_key"] == ["CK_OK"]
            assert form["code"] == ["123456"]
            return httpx.Response(200, json={"code": 0, "data": _sample_login_data(556677)})
        raise AssertionError(request.url)

    svc = BilibiliLoginService(client=httpx.Client(transport=httpx.MockTransport(handler)))

    web_cred = svc.login_with_web_cookies(
        raw_cookie="SESSDATA=my_sess; bili_jct=my_jct",
        poll_interval_seconds=0.0,
    )
    assert web_cred.mid == 778899
    assert web_cred.platform == "BiliTV"

    # 短信发送成功 + 验证码登录
    sent = svc.send_sms_code("13800138000", 86)
    assert sent.status == "sent" and sent.session_id is not None
    sms_cred = svc.verify_sms_login(sent.session_id, "123456")
    assert sms_cred.mid == 556677
    assert sms_cred.platform == "Android"

    # 触发滑块验证分支
    sms_mode = "recaptcha"
    rec = svc.send_sms_code("13800138000", 86)
    assert rec.status == "recaptcha_required"
    assert rec.session_id is None
