"""鉴权依赖：对外 /v1 的 Bearer 用户 API Key 与 /admin/api 的管理校验。"""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any, Dict, Optional

from fastapi import Request

from app.errors import AppError
from app.services import auth, key_credits, runtime_config, store

ANONYMOUS_USER: Dict[str, Any] = {"id": None, "name": "local", "role": "local", "source": "anonymous"}
DEVICE_USER: Dict[str, Any] = {"id": None, "name": "cloud-device", "role": "device", "source": "device"}


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    # 兼容 x-api-key（部分客户端习惯）
    return (request.headers.get("x-api-key") or "").strip()


def resolve_user(token: str) -> Optional[Dict[str, Any]]:
    """把明文 key 解析为库内用户（不存在返回 None）。"""
    if not token:
        return None
    user = store.find_user_by_key(token)
    if user is None:
        return None
    if user.get("disabled"):
        raise AppError("该 API Key 已被停用，请在模型侧管理后台「账号池」启用或重新创建", 403, "KEY_DISABLED")
    return {
        "id": user["id"],
        "name": user["name"],
        "role": user.get("role", "user"),
        "source": "key",
        "quota_daily": int(user.get("quotaDaily") or 0),
        "credit_limited": bool(user.get("creditLimited")),
        "today": int(user.get("todayCount") or 0),
        "credits": int(user.get("credits") or 0),
    }


DEVICE_TOKEN_TTL_S = 300  # 云端直连令牌 5 分钟有效


def is_device_token(request: Request) -> bool:
    """校验云端「直接使用」签发的短效设备令牌。

    云端只保存节点令牌的 SHA-256（`token_hash`），以该哈希作为 HMAC 密钥签发
    `RSA-<publicId>.<ts>.<nonce>.<sig>`；本机用自己保存的明文节点令牌派生同一
    密钥验签，因此**绝不按前缀放行**，伪造或跨设备令牌一律 401。
    设备令牌不是 API Key，也不是管理会话：只用于云端直连用户本人绑定的模型服务，
    不写 API Key 用量、不计每日配额。
    """
    token = _bearer(request)
    if not token.startswith("RSA-"):
        return False
    parts = token[4:].split(".")
    if len(parts) != 4:
        return False
    public_id, ts_text, nonce, sig = parts
    if not public_id or not nonce or not sig:
        return False
    try:
        ts = int(ts_text)
    except ValueError:
        return False
    now = time.time()
    if ts < now - DEVICE_TOKEN_TTL_S or ts > now + 60:
        return False
    secret = str(runtime_config.get("provider_token") or "").strip()
    if not secret:
        return False
    key = hashlib.sha256(secret.encode("utf-8")).digest()
    expected = hmac.new(key, f"{public_id}|{ts_text}|{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig.lower())


def require_api_user(request: Request) -> Dict[str, Any]:
    """FastAPI 依赖：/v1 业务接口鉴权。

    默认 `api_key_required=True`：所有访问（含本机回环）都必须带有效用户 API Key
    （Key 管理中心创建；与云端通信的凭据通过主动登录获取），并把用量归属到对应 Key；
    缺少或无效一律 401。仅当管理员在后台显式关闭「强制 API Key」时，才恢复本机回环匿名放行。
    云端设备令牌（nsk_…）可走同一接口，但不计入本地 Key 用量，也不计本地 Key 积分。
    """
    token = _bearer(request)
    if is_device_token(request):
        request.state.user = DEVICE_USER
        return DEVICE_USER
    if not token:
        if runtime_config.get("api_key_required") or not is_loopback(request):
            raise AppError(
                "缺少 API Key：请在管理后台「Key 管理中心」创建 Key，并在请求头携带 Authorization: Bearer <API Key>",
                401,
                "UNAUTHORIZED",
            )
        # 仅当管理员显式关闭强制 Key 时，回环本机可匿名调用；公网/非回环永不匿名放行
        request.state.user = ANONYMOUS_USER
        return ANONYMOUS_USER

    user = resolve_user(token)
    if user is None:
        raise AppError("API Key 无效或已失效（请在 Key 管理中心检查状态或重新创建）", 401, "UNAUTHORIZED")
    # 轻量只读入口（chem/models 等）同样受 Key 积分约束：开关开启且余额 ≤ 0 时一律拒绝
    key_credits.precheck(user)
    request.state.user = user
    return user


def quota_precheck(user: Dict[str, Any]) -> None:
    """按每日配额做预检（配额 0 = 不限）。"""
    quota = int(user.get("quota_daily") or 0)
    if quota > 0 and user.get("id") is not None:
        today = store.today_count_for_user(int(user["id"]))
        if today >= quota:
            raise AppError(f"今日配额已用完（{today}/{quota}），请明天再试或联系管理员调整配额", 429, "QUOTA_EXCEEDED")


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------
def _client_host(request: Request) -> str:
    return (request.client.host if request.client else "") or ""


def is_loopback(request: Request) -> bool:
    host = _client_host(request)
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


def _admin_credential(request: Request) -> str:
    # 管理凭据只允许走 Header：URL query 会进入访问日志 / Referer，存在泄漏风险
    return (
        request.headers.get("x-admin-token")
        or _bearer(request)
        or ""
    ).strip()


def admin_guard(request: Request) -> None:
    """后台访问校验：管理后台必须凭密码登录（会话令牌）或环境变量管理令牌访问。

    仅 `/admin/api/auth/status`、`/admin/api/auth/login` 免鉴权，
    `/admin/api/auth/setup` 仅在尚未设置密码时可匿名调用。
    """
    path = request.url.path
    if path in ("/admin/api/auth/status", "/admin/api/auth/login"):
        return
    if path == "/admin/api/auth/setup":
        if auth.setup_required() or auth.verify_credential(_admin_credential(request)):
            return
        raise AppError("管理密码已设置，请先登录", 401, "ADMIN_UNAUTHORIZED")
    if not auth.verify_credential(_admin_credential(request)):
        raise AppError("需要管理密码：请在登录框输入密码后进入后台", 401, "ADMIN_UNAUTHORIZED")


def admin_token_required() -> bool:
    return auth.password_configured()
