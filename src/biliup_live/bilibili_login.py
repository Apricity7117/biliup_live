"""B 站多方式登录协议客户端与会话管理器（兼容 Rust 版 biliup LoginInfo 契约）。"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode

import httpx

BILI_TV_APP_KEY = "4409e2ce8ffd12b8"
BILI_TV_APP_SEC = "59b43e04ad6965f34319062b478f83dd"

ANDROID_APP_KEY = "783bbb7264451d82"
ANDROID_APP_SEC = "2653583c8873dea268ab9386918b1d65"

TV_QRCODE_AUTH_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/auth_code"
TV_QRCODE_POLL_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/poll"
TV_QRCODE_H5_CONFIRM_URL = "https://passport.bilibili.com/x/passport-tv-login/h5/qrcode/confirm"
SMS_SEND_URL = "https://passport.bilibili.com/x/passport-login/sms/send"
SMS_LOGIN_URL = "https://passport.bilibili.com/x/passport-login/login/sms"

DEFAULT_LOGIN_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/63.0.3239.108"
)
WEB_QRCODE_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64; rv:38.0) Gecko/20100101 Firefox/38.0 Iceweasel/38.2.1 BiliApp"
)

SESSION_TTL_SECONDS = 360.0
MAX_ACTIVE_SESSIONS = 64
QRCODE_DISPLAY_EXPIRES_SECONDS = 180


class BilibiliLoginError(RuntimeError):
    """B 站登录请求失败或响应异常（错误信息严格脱敏，不含密钥）。"""


@dataclass(frozen=True)
class BiliLoginCredential:
    """规范化后的 B 站登录凭证，结构与 Rust 版 biliup LoginInfo 完全一致。"""

    cookie_info: dict[str, Any]
    sso: list[str]
    token_info: dict[str, Any]
    platform: Literal["BiliTV", "Android"]

    @property
    def mid(self) -> int:
        """返回账号 UID。"""
        return int(self.token_info["mid"])

    def to_login_info_dict(self) -> dict[str, Any]:
        """导出为 biliup CLI 可直接加载的标准 JSON 字典。"""
        return {
            "cookie_info": self.cookie_info,
            "sso": self.sso,
            "token_info": {
                "access_token": str(self.token_info["access_token"]),
                "expires_in": int(self.token_info.get("expires_in") or 0),
                "mid": int(self.token_info["mid"]),
                "refresh_token": str(self.token_info["refresh_token"]),
            },
            "platform": self.platform,
        }


@dataclass(frozen=True)
class QrSessionStart:
    """创建扫码登录会话后的前端返回体。"""

    session_id: str
    qr_url: str
    expires_in: int


@dataclass(frozen=True)
class QrPollResult:
    """单次扫码状态轮询结果。"""

    status: Literal["pending", "scanned", "confirmed", "expired"]
    message: str
    credential: BiliLoginCredential | None = None


@dataclass(frozen=True)
class SmsSendResult:
    """发送短信验证码结果。"""

    status: Literal["sent", "recaptcha_required"]
    message: str
    session_id: str | None = None
    recaptcha_url: str | None = None


@dataclass
class _QrSession:
    session_id: str
    auth_code: str
    created_at: float


@dataclass
class _SmsSession:
    session_id: str
    payload: dict[str, str]
    created_at: float


def sign_bili_params(params: dict[str, Any], app_sec: str) -> str:
    """按参数键名升序进行 URL 编码并计算 B 站客户端 MD5 签名。"""
    ordered = sorted((str(k), str(v)) for k, v in params.items())
    encoded = urlencode(ordered)
    digest = hashlib.md5(f"{encoded}{app_sec}".encode()).hexdigest()
    return f"{encoded}&sign={digest}"


def parse_web_cookie_pair(
    *,
    sessdata: str | None = None,
    bili_jct: str | None = None,
    raw_cookie: str | None = None,
) -> tuple[str, str]:
    """从独立字段或浏览器完整 Cookie 字符串中提取 SESSDATA 与 bili_jct。

    Args:
        sessdata: 显式传入的 SESSDATA 值。
        bili_jct: 显式传入的 bili_jct 值。
        raw_cookie: 从浏览器请求头复制的整段 Cookie 字符串。

    Returns:
        `(SESSDATA, bili_jct)` 二元组。

    Raises:
        BilibiliLoginError: 缺少必要字段时抛出。
    """
    parsed_sess = (sessdata or "").strip()
    parsed_jct = (bili_jct or "").strip()

    if raw_cookie and raw_cookie.strip():
        text = raw_cookie.strip()
        if text.lower().startswith("cookie:"):
            text = text.split(":", 1)[1].strip()
        kv: dict[str, str] = {}
        for part in text.split(";"):
            seg = part.strip()
            if not seg or "=" not in seg:
                continue
            key, val = seg.split("=", 1)
            k = key.strip()
            v = val.strip()
            if k and v:
                kv[k] = v
        if not parsed_sess:
            parsed_sess = kv.get("SESSDATA", "")
        if not parsed_jct:
            parsed_jct = kv.get("bili_jct", "")

    if not parsed_sess or not parsed_jct:
        raise BilibiliLoginError("请提供完整的 SESSDATA 与 bili_jct（或粘贴包含两者的完整 Cookie）")
    if any(ch in parsed_sess for ch in ("\r", "\n")) or any(
        ch in parsed_jct for ch in ("\r", "\n")
    ):
        raise BilibiliLoginError("Cookie 字段包含非法换行字符")
    return parsed_sess, parsed_jct


def extract_login_credential(
    data: Any,
    *,
    platform: Literal["BiliTV", "Android"],
) -> BiliLoginCredential:
    """校验并提取 B 站登录响应中的完整凭证结构。"""
    if not isinstance(data, dict):
        raise BilibiliLoginError("B 站登录响应缺少有效凭证数据")
    cookie_info = data.get("cookie_info")
    token_info = data.get("token_info")
    if not isinstance(cookie_info, dict) or not isinstance(cookie_info.get("cookies"), list):
        raise BilibiliLoginError("B 站登录响应缺少 cookie_info.cookies")
    if not isinstance(token_info, dict):
        raise BilibiliLoginError("B 站登录响应缺少 token_info")

    access_token = str(token_info.get("access_token") or "").strip()
    refresh_token = str(token_info.get("refresh_token") or "").strip()
    mid_raw = token_info.get("mid")
    if not access_token or not refresh_token or not isinstance(mid_raw, int) or mid_raw <= 0:
        raise BilibiliLoginError("B 站登录响应缺少有效的 access_token、refresh_token 或 mid")

    raw_sso = data.get("sso")
    sso = [str(item) for item in raw_sso] if isinstance(raw_sso, list) else []
    return BiliLoginCredential(
        cookie_info=cookie_info,
        sso=sso,
        token_info=token_info,
        platform=platform,
    )


def save_credential_atomic(target_path: Path, credential: BiliLoginCredential) -> None:
    """以 0600 权限原子写入 biliup 兼容凭证文件。"""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    payload = (
        json.dumps(credential.to_login_info_dict(), ensure_ascii=False, indent=2) + "\n"
    ).encode("utf-8")
    tmp_path = target_path.parent / f".{target_path.name}.{secrets.token_hex(6)}.tmp"
    try:
        tmp_path.write_bytes(payload)
        with contextlib.suppress(OSError):
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, target_path)
        with contextlib.suppress(OSError):
            os.chmod(target_path, 0o600)
    finally:
        if tmp_path.exists():
            with contextlib.suppress(OSError):
                tmp_path.unlink()


class BilibiliLoginService:
    """封装 B 站扫码、网页 Cookie 确认与短信验证码登录及短期会话管理。"""

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        timeout_seconds: float = 15.0,
        now_fn: Any | None = None,
    ) -> None:
        self._client = client or httpx.Client(
            timeout=timeout_seconds,
            headers={
                "Referer": "https://www.bilibili.com/",
                "User-Agent": DEFAULT_LOGIN_USER_AGENT,
            },
        )
        self._owns_client = client is None
        self._now = now_fn or time.monotonic
        self._lock = threading.Lock()
        self._qr_sessions: dict[str, _QrSession] = {}
        self._sms_sessions: dict[str, _SmsSession] = {}

    def close(self) -> None:
        """释放内部 HTTP 客户端连接池。"""
        if self._owns_client:
            self._client.close()

    def _prune_sessions_locked(self) -> None:
        now = self._now()
        expired_qr = [
            sid
            for sid, sess in self._qr_sessions.items()
            if (now - sess.created_at) > SESSION_TTL_SECONDS
        ]
        for sid in expired_qr:
            self._qr_sessions.pop(sid, None)
        while len(self._qr_sessions) >= MAX_ACTIVE_SESSIONS:
            oldest = min(self._qr_sessions.values(), key=lambda s: s.created_at)
            self._qr_sessions.pop(oldest.session_id, None)

        expired_sms = [
            sid
            for sid, sess in self._sms_sessions.items()
            if (now - sess.created_at) > SESSION_TTL_SECONDS
        ]
        for sid in expired_sms:
            self._sms_sessions.pop(sid, None)
        while len(self._sms_sessions) >= MAX_ACTIVE_SESSIONS:
            oldest = min(self._sms_sessions.values(), key=lambda s: s.created_at)
            self._sms_sessions.pop(oldest.session_id, None)

    def _post_signed_form(
        self,
        url: str,
        params: dict[str, Any],
        app_sec: str,
    ) -> dict[str, Any]:
        body = sign_bili_params(params, app_sec)
        try:
            resp = self._client.post(
                url,
                content=body.encode("utf-8"),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            resp.raise_for_status()
            parsed = resp.json()
        except httpx.HTTPError as exc:
            raise BilibiliLoginError(f"请求 B 站认证接口失败: {exc}") from exc
        except ValueError as exc:
            raise BilibiliLoginError("B 站认证接口返回非 JSON 响应") from exc
        if not isinstance(parsed, dict):
            raise BilibiliLoginError("B 站认证接口返回异常数据结构")
        return parsed

    def _request_tv_qrcode(self) -> tuple[str, str]:
        params = {
            "appkey": BILI_TV_APP_KEY,
            "local_id": "0",
            "ts": str(int(time.time())),
        }
        res = self._post_signed_form(TV_QRCODE_AUTH_URL, params, BILI_TV_APP_SEC)
        code = res.get("code")
        if code != 0:
            msg = str(res.get("message") or f"错误码 {code}")
            raise BilibiliLoginError(f"获取登录二维码失败: {msg}")
        data = res.get("data")
        if not isinstance(data, dict):
            raise BilibiliLoginError("获取登录二维码失败: 响应缺少 data")
        qr_url = str(data.get("url") or "").strip()
        auth_code = str(data.get("auth_code") or "").strip()
        if not qr_url or not auth_code:
            raise BilibiliLoginError("获取登录二维码失败: 响应缺少 url 或 auth_code")
        return qr_url, auth_code

    def _poll_tv_auth_code(self, auth_code: str) -> QrPollResult:
        params = {
            "appkey": BILI_TV_APP_KEY,
            "auth_code": auth_code,
            "local_id": "0",
            "ts": str(int(time.time())),
        }
        res = self._post_signed_form(TV_QRCODE_POLL_URL, params, BILI_TV_APP_SEC)
        code = res.get("code")
        if code == 0:
            cred = extract_login_credential(res.get("data"), platform="BiliTV")
            return QrPollResult(status="confirmed", message="扫码登录成功", credential=cred)
        if code == 86039:
            return QrPollResult(status="pending", message="请使用手机哔哩哔哩 App 扫码")
        if code == 86090:
            return QrPollResult(status="scanned", message="已扫码，请在手机端点击确认登录")
        if code == 86038:
            return QrPollResult(status="expired", message="二维码已过期，请刷新后重试")
        msg = str(res.get("message") or f"B 站错误码 {code}")
        raise BilibiliLoginError(f"扫码登录失败: {msg}")

    def start_qrcode_login(self) -> QrSessionStart:
        """创建一次扫码登录会话并返回二维码链接。"""
        qr_url, auth_code = self._request_tv_qrcode()
        session_id = secrets.token_urlsafe(18)
        with self._lock:
            self._prune_sessions_locked()
            self._qr_sessions[session_id] = _QrSession(
                session_id=session_id,
                auth_code=auth_code,
                created_at=self._now(),
            )
        return QrSessionStart(
            session_id=session_id,
            qr_url=qr_url,
            expires_in=QRCODE_DISPLAY_EXPIRES_SECONDS,
        )

    def poll_qrcode_login(self, session_id: str) -> QrPollResult:
        """轮询指定扫码会话的当前状态，成功或过期时自动回收会话。"""
        with self._lock:
            self._prune_sessions_locked()
            sess = self._qr_sessions.get(session_id)
        if sess is None:
            return QrPollResult(status="expired", message="二维码会话已过期或不存在，请刷新二维码")

        result = self._poll_tv_auth_code(sess.auth_code)
        if result.status in {"confirmed", "expired"}:
            with self._lock:
                self._qr_sessions.pop(session_id, None)
        return result

    def login_with_web_cookies(
        self,
        *,
        sessdata: str | None = None,
        bili_jct: str | None = None,
        raw_cookie: str | None = None,
        poll_interval_seconds: float = 0.5,
    ) -> BiliLoginCredential:
        """使用网页端 SESSDATA + bili_jct 自动确认 TV 端二维码以换取完整可刷新凭证。"""
        parsed_sess, parsed_jct = parse_web_cookie_pair(
            sessdata=sessdata,
            bili_jct=bili_jct,
            raw_cookie=raw_cookie,
        )
        _qr_url, auth_code = self._request_tv_qrcode()

        try:
            confirm_resp = self._client.post(
                TV_QRCODE_H5_CONFIRM_URL,
                data={
                    "auth_code": auth_code,
                    "csrf": parsed_jct,
                    "scanning_type": "3",
                },
                headers={
                    "Cookie": f"SESSDATA={parsed_sess}; bili_jct={parsed_jct}",
                    "User-Agent": WEB_QRCODE_USER_AGENT,
                },
            )
            confirm_resp.raise_for_status()
            confirm_json = confirm_resp.json()
        except httpx.HTTPError as exc:
            raise BilibiliLoginError(f"网页 Cookie 确认授权请求失败: {exc}") from exc
        except ValueError as exc:
            raise BilibiliLoginError("网页 Cookie 确认授权返回非 JSON 响应") from exc

        if not isinstance(confirm_json, dict) or confirm_json.get("code") != 0:
            code = confirm_json.get("code") if isinstance(confirm_json, dict) else "unknown"
            raise BilibiliLoginError(
                f"网页 Cookie 校验失败（错误码 {code}），请检查 SESSDATA 与 bili_jct 是否有效"
            )

        for attempt in range(5):
            poll = self._poll_tv_auth_code(auth_code)
            if poll.status == "confirmed" and poll.credential is not None:
                return poll.credential
            if poll.status == "expired":
                break
            if attempt < 4 and poll_interval_seconds > 0:
                time.sleep(poll_interval_seconds)

        raise BilibiliLoginError("网页 Cookie 确认后未能及时换取凭证，请重试或改用扫码登录")

    def send_sms_code(self, phone: str, country_code: int = 86) -> SmsSendResult:
        """向指定手机号发送 B 站登录短信验证码。"""
        digits = "".join(ch for ch in phone.strip() if ch.isdigit())
        if len(digits) < 6 or len(digits) > 15:
            raise BilibiliLoginError("请输入合法的手机号码")
        if country_code <= 0 or country_code > 9999:
            raise BilibiliLoginError("国家/地区区号不合法")

        raw_hex = uuid.uuid4().hex.upper()
        buvid = f"Y{raw_hex[2]}{raw_hex[12]}{raw_hex[22]}{raw_hex}"
        payload: dict[str, str] = {
            "actionKey": "appkey",
            "appkey": ANDROID_APP_KEY,
            "build": "6510400",
            "buvid": buvid,
            "channel": "bili",
            "cid": str(country_code),
            "device": "phone",
            "mobi_app": "android",
            "platform": "android",
            "tel": digits,
            "ts": str(int(time.time())),
        }
        res = self._post_signed_form(SMS_SEND_URL, payload, ANDROID_APP_SEC)
        data = res.get("data")
        if isinstance(data, dict):
            captcha_key = str(data.get("captcha_key") or "").strip()
            if captcha_key:
                payload["captcha_key"] = captcha_key
                session_id = secrets.token_urlsafe(18)
                with self._lock:
                    self._prune_sessions_locked()
                    self._sms_sessions[session_id] = _SmsSession(
                        session_id=session_id,
                        payload=payload,
                        created_at=self._now(),
                    )
                return SmsSendResult(
                    status="sent",
                    message="短信验证码已发送，请在 5 分钟内输入",
                    session_id=session_id,
                )
            recaptcha_url = str(data.get("recaptcha_url") or "").strip()
            if recaptcha_url:
                return SmsSendResult(
                    status="recaptcha_required",
                    message="当前触发 B 站滑块安全验证，建议改用「扫码登录」或「网页 Cookie 登录」",
                    recaptcha_url=recaptcha_url,
                )

        code = res.get("code")
        msg = str(res.get("message") or f"错误码 {code}")
        raise BilibiliLoginError(f"发送短信验证码失败: {msg}")

    def verify_sms_login(self, session_id: str, code: str) -> BiliLoginCredential:
        """校验短信验证码并完成 B 站登录。"""
        digits = "".join(ch for ch in code.strip() if ch.isdigit())
        if len(digits) < 4 or len(digits) > 8:
            raise BilibiliLoginError("请输入合法的短信验证码")

        with self._lock:
            self._prune_sessions_locked()
            sess = self._sms_sessions.get(session_id)
        if sess is None:
            raise BilibiliLoginError("短信验证码会话已过期或不存在，请重新发送验证码")

        payload = dict(sess.payload)
        payload["code"] = digits
        res = self._post_signed_form(SMS_LOGIN_URL, payload, ANDROID_APP_SEC)
        if res.get("code") != 0:
            err_msg = str(res.get("message") or f"错误码 {res.get('code')}")
            raise BilibiliLoginError(f"短信登录失败: {err_msg}")

        cred = extract_login_credential(res.get("data"), platform="Android")
        with self._lock:
            self._sms_sessions.pop(session_id, None)
        return cred
