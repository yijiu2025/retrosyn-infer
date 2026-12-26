"""鉴权依赖：对外 /v1 的 Bearer（服务令牌 / 用户 API Key）与 /admin/api 的管理校验。"""
from __future__ import annotations

import hmac
from typing import Any, Dict, Optional

from fastapi import Request

from app import config
from app.errors import AppError
from app.services import auth, runtime_config, store

ANONYMOUS_USER: Dict[str, Any] = {"id": None, "name": "local", "role": "local", "source": "anonymous"}


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization") or ""
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    # 兼容 x-api-key（部分客户端习惯）
    return (request.headers.get("x-api-key") or "").strip()


def _is_service_token(token: str) -> bool:
    expected = config.service_token()
    if not expected or not token:
        return False
    return hmac.compare_digest(token, expected)


def resolve_user(token: str) -> Optional[Dict[str, Any]]:
    """把明文 key 解析为用户（服务令牌 → service；用户 Key → 库内用户；否则 None）。"""
    if not token:
        return None
    if _is_service_token(token):
        return {"id": None, "name": "service", "role": "admin", "source": "service"}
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
        "today": int(user.get("todayCount") or 0),
    }


def require_api_user(request: Request) -> Dict[str, Any]:
    """FastAPI 依赖：/v1 业务接口鉴权。

    默认 `api_key_required=True`：所有访问（含本机回环）都必须带有效 API Key
    （Key 管理中心创建的 `sk-rs-...`，或环境变量 RETROSIN_INFER_TOKEN 服务令牌），
    并把用量归属到对应 Key；缺少或无效一律 401。
    仅当管理员在后台显式关闭「强制 API Key」时，才恢复本机回环匿名放行。
    """
    token = _bearer(request)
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
    # 主后端以服务令牌代调时，可通过 X-External-Uid 声明已登录用户（服务令牌仅主后端持有，
    # 普通用户 Key 携带该头会被忽略，无法伪造归属）。模型侧据此按用户记用量与配额。
    ext_uid = (request.headers.get("x-external-uid") or "").strip()[:64]
    if _is_service_token(token) and ext_uid:
        bound = store.find_user_by_external_uid(ext_uid)
        if bound is None:
            bound = store.create_user("主后端用户:" + ext_uid[:16], "user", 0, external_uid=ext_uid)
        user = {
            "id": bound["id"],
            "name": bound["name"],
            "role": bound["role"],
            "source": "service_bound",
            "external_uid": ext_uid,
            "quota_daily": int(bound.get("quotaDaily") or 0),
            "today": int(bound.get("todayCount") or 0),
        }
        request.state.user = user
        return user

    user = resolve_user(token)
    if user is None:
        raise AppError("API Key 无效或已失效（请在 Key 管理中心检查状态或重新创建）", 401, "UNAUTHORIZED")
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
