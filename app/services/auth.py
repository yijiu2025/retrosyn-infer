"""管理后台密码与会话鉴权。

- 密码用 PBKDF2-HMAC-SHA256 + 随机盐存 SQLite `kv`，不以明文落盘；
- 会话令牌用持久化密钥做 HMAC 签名，7 天有效；改密后轮换密钥使旧会话立即失效；
- 零环境变量：所有管理凭据均来自后台密码与会话，云端通信密钥通过主动登录获取。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
import time
from typing import Dict, Optional

from app.errors import AppError
from app.services import store

PASSWORD_KV = "auth:admin_password_v1"
SECRET_KV = "auth:session_secret"
SESSION_TTL_S = 7 * 86400
MIN_PASSWORD_LEN = 6
_ITERATIONS = 120_000

_FAIL_LOCK = threading.Lock()
_FAILS: Dict[str, list] = {}
_MAX_FAIL_CLIENTS = 4096


def setup_required() -> bool:
    return not store.kv_get(PASSWORD_KV)


def password_configured() -> bool:
    return not setup_required()


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return "pbkdf2_sha256${}${}${}".format(_ITERATIONS, salt.hex(), digest.hex())


def _verify_hash(password: str, encoded: str) -> bool:
    try:
        scheme, iters, salt_hex, digest_hex = encoded.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:  # noqa: BLE001
        return False


def set_password(password: str) -> str:
    """首次设置或修改管理密码；返回新的会话令牌。"""
    pwd = str(password or "")
    if len(pwd) < MIN_PASSWORD_LEN:
        raise AppError(f"管理密码至少 {MIN_PASSWORD_LEN} 位", 400, "WEAK_PASSWORD")
    if len(pwd) > 128:
        raise AppError("管理密码过长", 400, "BAD_PASSWORD")
    store.kv_set(PASSWORD_KV, _hash_password(pwd))
    rotate_session_secret()
    return issue_session()


def change_password(old_password: str, new_password: str) -> str:
    if not verify_password(old_password):
        raise AppError("当前管理密码不正确", 401, "BAD_PASSWORD")
    return set_password(new_password)


def verify_password(password: str) -> bool:
    pwd = str(password or "")
    if not pwd:
        return False
    encoded = store.kv_get(PASSWORD_KV)
    return bool(encoded and _verify_hash(pwd, str(encoded)))


def rotate_session_secret() -> str:
    secret = secrets.token_hex(32)
    store.kv_set(SECRET_KV, secret)
    return secret


def _session_secret() -> str:
    secret = store.kv_get(SECRET_KV)
    if not secret:
        secret = rotate_session_secret()
    return str(secret)


def issue_session() -> str:
    exp = int(time.time()) + SESSION_TTL_S
    payload = "admin:{}".format(exp)
    sig = hmac.new(_session_secret().encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode((payload + "." + sig).encode("utf-8")).decode("ascii").rstrip("=")


def verify_session(token: str) -> bool:
    if not token:
        return False
    try:
        pad = "=" * (-len(token) % 4)
        raw = base64.urlsafe_b64decode(token + pad).decode("utf-8")
        payload, sig = raw.rsplit(".", 1)
        expected = hmac.new(_session_secret().encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return False
        role, exp = payload.split(":", 1)
        return role == "admin" and int(exp) > time.time()
    except Exception:  # noqa: BLE001
        return False


def verify_credential(token: str) -> bool:
    return verify_session(token)


def _throttle(client: str) -> None:
    now = time.time()
    with _FAIL_LOCK:
        # 清理过期条目，并限制字典键数量，防止伪造大量客户端键造成内存增长
        if len(_FAILS) > _MAX_FAIL_CLIENTS // 2:
            for k in [k for k, v in _FAILS.items() if not v or now - v[-1] >= 60]:
                _FAILS.pop(k, None)
        recent = [t for t in _FAILS.get(client, []) if now - t < 60]
        if len(recent) >= 8:
            raise AppError("密码错误次数过多，请 1 分钟后重试", 429, "TOO_MANY_ATTEMPTS")
        recent.append(now)
        while client not in _FAILS and len(_FAILS) >= _MAX_FAIL_CLIENTS:
            oldest = min(_FAILS, key=lambda k: _FAILS[k][-1] if _FAILS[k] else 0)
            _FAILS.pop(oldest, None)
        _FAILS[client] = recent


def _clear_throttle(client: str) -> None:
    with _FAIL_LOCK:
        _FAILS.pop(client, None)


def login(password: str, client: str = "") -> str:
    if not verify_password(password):
        _throttle(client)
        raise AppError("管理密码不正确", 401, "BAD_PASSWORD")
    _clear_throttle(client)
    return issue_session()


def status() -> Dict[str, object]:
    return {
        "setup_required": setup_required(),
        "password_configured": password_configured(),
    }
