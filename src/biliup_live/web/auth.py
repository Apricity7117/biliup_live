"""可选环境变量访问口令鉴权辅助（未设置 BILIUP_LIVE_WEB_TOKEN 时内网免密）。"""

from __future__ import annotations

import hashlib
import hmac

from fastapi import Request

SESSION_COOKIE_NAME = "biliup_live_session"
_COOKIE_SALT = "biliup-live-v2-session-v1"


def compute_session_digest(token: str) -> str:
    """将配置口令单向派生成会话 Cookie 摘要值，避免明文落入 Cookie。"""
    return hmac.new(
        _COOKIE_SALT.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_token_value(expected_token: str, candidate: str) -> bool:
    """使用恒定时间比对校验用户输入的口令。"""
    if not expected_token:
        return True
    return hmac.compare_digest(expected_token, candidate.strip())


def is_request_authenticated(request: Request, expected_token: str) -> bool:
    """判断当前 HTTP 请求是否通过口令鉴权。"""
    if not expected_token:
        return True

    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        provided = auth_header[7:].strip()
        if provided and hmac.compare_digest(expected_token, provided):
            return True

    header_token = request.headers.get("X-Access-Token", "").strip()
    if header_token and hmac.compare_digest(expected_token, header_token):
        return True

    cookie_val = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    if cookie_val:
        expected_digest = compute_session_digest(expected_token)
        if hmac.compare_digest(expected_digest, cookie_val):
            return True

    return False
