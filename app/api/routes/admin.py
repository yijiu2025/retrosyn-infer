"""本机管理后台 API（/admin/api/*）。

访问校验见 `app.api.deps.admin_guard`：设了 RETROSIN_ADMIN_TOKEN 则要令牌，否则只允许回环。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request

from app import config
from app.api.deps import admin_guard
from app.errors import AppError
from app.services import (
    access as access_policy,
    auth as admin_auth,
    catalog,
    cloud_sync,
    event_log,
    hardware,
    job_manager,
    model_manager,
    provider_agent,
    runtime_config,
    runtime_info,
    store,
)

router = APIRouter(prefix="/admin/api", tags=["admin"], dependencies=[Depends(admin_guard)])


def _mgr():
    return model_manager.manager


# ---------------------------------------------------------------------------
# auth（管理密码 / 会话）
# ---------------------------------------------------------------------------
@router.get("/auth/status")
def auth_status(request: Request) -> dict:
    from app.api.deps import _admin_credential

    out: dict = {
        "ok": True,
        **admin_auth.status(),
        "api_key_required": bool(runtime_config.get("api_key_required")),
    }
    # 登录页免鉴权可访问，Key 数量等内部信息只对已认证管理员可见
    try:
        token = _admin_credential(request)
        if token and admin_auth.verify_credential(token):
            out["keys_count"] = len(store.list_users())
    except Exception:  # noqa: BLE001
        pass
    return out


@router.post("/auth/setup")
def auth_setup(body: Dict[str, Any]) -> dict:
    """首次设置管理密码（仅未设置密码时可用）；同时自动创建一把默认 API Key 供前端接入。"""
    if not admin_auth.setup_required():
        raise AppError("管理密码已设置，请使用登录或修改密码接口", 409, "ALREADY_SETUP")
    token = admin_auth.set_password((body or {}).get("password") or "")
    default_key = None
    if not store.list_users():
        created = store.create_user("本地前端接入", "user", 0)
        default_key = created["key"]
        event_log.log_event("info", "admin", "初始化管理密码并创建默认 API Key：本地前端接入")
    else:
        event_log.log_event("info", "admin", "初始化管理密码")
    return {"ok": True, "token": token, "default_key": default_key, "status": admin_auth.status()}


@router.post("/auth/login")
def auth_login(body: Dict[str, Any], request: Request) -> dict:
    host = request.client.host if request.client else ""
    token = admin_auth.login((body or {}).get("password") or "", host)
    return {"ok": True, "token": token}


@router.post("/auth/password")
def auth_change_password(body: Dict[str, Any]) -> dict:
    token = admin_auth.change_password((body or {}).get("old_password") or "", (body or {}).get("new_password") or "")
    event_log.log_event("info", "admin", "修改管理密码（旧会话已失效）")
    return {"ok": True, "token": token}


# ---------------------------------------------------------------------------
# whoami / overview
# ---------------------------------------------------------------------------
@router.get("/whoami")
def whoami(request: Request) -> dict:
    return {
        "ok": True,
        "token_required": admin_auth.password_configured(),
        "setup_required": admin_auth.setup_required(),
        "api_key_required": bool(runtime_config.get("api_key_required")),
        "loopback": request.client.host in ("127.0.0.1", "::1", "localhost", "testclient") if request.client else False,
        "version": config.VERSION,
    }


def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@router.get("/overview")
def overview(request: Request) -> dict:
    mgr = _mgr()
    counts = mgr.loaded_count()
    usage = store.usage_summary("today")
    week = store.usage_summary("7d")
    provider = provider_agent.agent.snapshot()
    users = store.list_users()
    enabled_users = [u for u in users if not u["disabled"]]
    try:
        queue = job_manager.jobs.queue_snapshot()
    except Exception:  # noqa: BLE001
        queue = {"queued": 0, "running": 0}
    rec = hardware.recommendations(state_by_key={s.spec.key: s.state for s in mgr.slots.values()})

    return {
        "ok": True,
        "service": {
            "name": "retrosyn-infer",
            "version": config.VERSION,
            "protocol_version": config.PROTOCOL_VERSION,
            "host": config.gateway_host(),
            "port": config.gateway_port(),
            "base_url": _base_url(request),
            "started_at": getattr(mgr, "_gateway_started_at", None),
            "auth_required": bool(runtime_config.get("api_key_required")),
            "admin_token_required": admin_auth.password_configured(),
            "models_dir": str(config.models_dir()),
            "data_dir": str(config.data_dir()),
        },
        "models": mgr.status_list(),
        "forward": mgr.forward_public(),
        "model_counts": counts,
        "default_model": mgr.default_model(),
        "usage_today": usage["totals"],
        "usage_week_daily": week["daily"],
        "usage_week_totals": week["totals"],
        "by_model_today": usage["by_model"],
        "provider": {k: provider[k] for k in ("status", "message", "online", "accepting", "enabled", "server", "node_name")},
        "queue": queue,
        "access": {
            "users": len(users),
            "active_users": len(enabled_users),
            "today_requests": sum(u["todayCount"] for u in users),
            "keys": [
                {"id": u["id"], "name": u["name"], "hint": u["keyHint"], "role": u["role"], "disabled": u["disabled"], "today": u["todayCount"]}
                for u in users[:8]
            ],
        },
        "system": {"memory": runtime_info.memory_info(), "gpu": runtime_info.gpu_info(), "cpu_count": runtime_info.cpu_count()},
        "hardware": rec["device"],
        "recommendations": rec["models"],
        "recommended_models": rec["recommended_models"],
        "recommended_primary": rec["recommended_primary"],
        "runnable_models": rec["runnable_models"],
        "available_models": access_policy.local_models(),
        "assigned_model": access_policy.assigned_model(),
        "allow_model_switch": access_policy.allow_switch(),
        "settings": runtime_config.public_settings(),
    }


# ---------------------------------------------------------------------------
# usage
# ---------------------------------------------------------------------------
@router.get("/usage")
def usage(period: str = "today") -> dict:
    if period not in ("hour", "today", "7d", "30d"):
        raise AppError("period 仅支持 hour / today / 7d / 30d", 400, "BAD_PERIOD")
    data = store.usage_summary(period)
    users = store.list_users()
    user_by_id = {u["id"]: u for u in users}
    # 把用户用量条（含没有请求的 key，方便看配额占用）
    for row in data["by_user"]:
        uid = row.get("user_id")
        if uid and uid in user_by_id:
            u = user_by_id[uid]
            row["quota"] = u["quotaDaily"]
            row["today"] = u["todayCount"]
            row["hint"] = u["keyHint"]
            row["disabled"] = u["disabled"]
    # Key 维度使用次数（含 0 次调用的 Key，便于核对）
    by_key = [
        {
            "id": u["id"],
            "name": u["name"],
            "hint": u["keyHint"],
            "disabled": u["disabled"],
            "quota_daily": u["quotaDaily"],
            "period_count": next((r["count"] for r in data["by_user"] if r.get("user_id") == u["id"]), 0),
            "today_count": u["todayCount"],
            "total_count": u["totalCount"],
            "total_done": u["totalDone"],
            "last_used_at": u["lastUsedAt"],
        }
        for u in users
    ]
    return {"ok": True, **data, "by_key": by_key, "users": [{**u} for u in users]}


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------
@router.get("/hardware")
def get_hardware() -> dict:
    """设备硬件画像（内存 / CPU / GPU / 磁盘）与模型运行推荐。"""
    mgr = _mgr()
    states = {s.spec.key: s.state for s in mgr.slots.values()}
    states[catalog.FORWARD_MODEL.key] = mgr.forward_public().get("state", "idle")
    return {"ok": True, **hardware.recommendations(state_by_key=states)}


@router.get("/models")
def models() -> dict:
    mgr = _mgr()
    states = {s.spec.key: s.state for s in mgr.slots.values()}
    states[catalog.FORWARD_MODEL.key] = mgr.forward_public().get("state", "idle")
    rec = hardware.recommendations(state_by_key=states)
    return {
        "ok": True,
        "models": mgr.status_list(),
        "forward": mgr.forward_public(),
        "forward_spec": catalog.spec_public(catalog.FORWARD_MODEL),
        "default_model": mgr.default_model(),
        "settings": runtime_config.public_settings(),
        "loaded": mgr.loaded_keys(),
        "hardware": rec["device"],
        "recommendations": rec["models"],
        "recommended_models": rec["recommended_models"],
        "recommended_primary": rec["recommended_primary"],
        "runnable_models": rec["runnable_models"],
        "available_models": access_policy.local_models(),
        "assigned_model": access_policy.assigned_model(),
        "allow_model_switch": access_policy.allow_switch(),
        "registered_models": provider_agent.agent.registered_models(),
    }


@router.post("/models/{key}/load")
def load_model(key: str, body: Optional[Dict[str, Any]] = None) -> dict:
    """后台触发加载：立即返回，后台线程加载（前端轮询状态看进度）。"""
    mgr = _mgr()
    body = body or {}
    if key not in mgr.slots:
        raise AppError(f"未知模型：{key}", 400, "UNKNOWN_MODEL")
    with mgr._lock:  # noqa: SLF001
        slot = mgr.slots[key]
        if slot.state == "loading" or (slot.state == "ready" and slot.pid):
            return {"ok": True, "started": False, "already": slot.state, "model": slot.public(mgr.default_model(), runtime_config.parse_preload(runtime_config.get("preload_models")))}
    forward = bool(body.get("forward"))
    # 在 HTTP 线程先按常驻上限做 LRU 驱逐，立即把「自动卸载了谁」返回给前端提示；
    # 后台线程的 mgr.load() 复用同一策略，通常无需再次驱逐
    evicted: List[str] = []
    try:
        mgr._guard_resources(mgr._slot(key))  # noqa: SLF001
        evicted = mgr._evict_if_needed(keep=key)  # noqa: SLF001
    except AppError:
        pass  # 资源不足交由后台 load 统一报错
    if evicted:
        event_log.log_event("info", "admin", f"加载 {key} 时常驻已满，自动卸载：{', '.join(evicted)}")

    def _run() -> None:
        try:
            more: List[str] = []
            mgr.load(key, forward=forward, reason="admin", evicted_out=more)
            if more:
                event_log.log_event("info", "admin", f"加载 {key} 时自动卸载：{', '.join(more)}")
        except AppError as exc:
            event_log.log_event("error", "admin", f"后台加载 {key} 失败：{exc.message}")
        except Exception as exc:  # noqa: BLE001
            event_log.log_event("error", "admin", f"后台加载 {key} 异常：{type(exc).__name__}: {exc}")

    threading.Thread(target=_run, name=f"admin-load-{key}", daemon=True).start()
    return {"ok": True, "started": True, "model": key, "state": "loading", "evicted": evicted}


@router.post("/models/{key}/unload")
def unload_model(key: str) -> dict:
    mgr = _mgr()
    if key not in mgr.slots:
        raise AppError(f"未知模型：{key}", 400, "UNKNOWN_MODEL")
    status = mgr.unload(key)
    return {"ok": True, "model": key, "model_status": status}


@router.post("/models/{key}/default")
def set_default_model(key: str) -> dict:
    mgr = _mgr()
    if key not in mgr.slots:
        raise AppError(f"未知模型：{key}", 400, "UNKNOWN_MODEL")
    if mgr.slots[key].spec.tier != "reverse":
        raise AppError(f"{key} 是独立正向模型，不能设为逆合成默认模型", 400, "BAD_TIER")
    runtime_config.set("default_model", key)
    event_log.log_event("info", "admin", f"默认模型切换为 {key}")
    return {"ok": True, "default_model": mgr.default_model()}


@router.post("/models/{key}/reset")
def reset_model(key: str) -> dict:
    """把 failed 状态重置为 unloaded（不杀进程，仅清状态；下次加载会重新拉起）。"""
    mgr = _mgr()
    if key not in mgr.slots:
        raise AppError(f"未知模型：{key}", 400, "UNKNOWN_MODEL")
    with mgr._lock:  # noqa: SLF001
        slot = mgr.slots[key]
        if slot.state in ("loading", "ready"):
            raise AppError(f"模型 {key} 当前为 {slot.state}，不能重置（请先卸载）", 409, "MODEL_BUSY")
        slot.reset()
        try:
            slot.state_file.unlink()
        except OSError:
            pass
    event_log.log_event("info", "admin", f"已重置模型 {key} 状态")
    return {"ok": True, "model": key, "state": "unloaded"}


@router.post("/models/{key}/forward/load")
def load_forward(key: str) -> dict:
    mgr = _mgr()
    if key not in mgr.slots:
        raise AppError(f"未知模型：{key}", 400, "UNKNOWN_MODEL")
    status = mgr.forward_load(key)
    return {"ok": True, "model": key, "forward": mgr.forward_public(), "model_status": status}


@router.post("/models/{key}/forward/unload")
def unload_forward(key: str) -> dict:
    mgr = _mgr()
    if key not in mgr.slots:
        raise AppError(f"未知模型：{key}", 400, "UNKNOWN_MODEL")
    status = mgr.forward_unload(key)
    return {"ok": True, "model": key, "forward": mgr.forward_public(), "model_status": status}


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------
_SCHEMA_META: Dict[str, Dict[str, Any]] = {
    "default_model": {"label": "默认模型", "desc": "请求未带 model 参数时使用的模型", "group": "model", "type": "select"},
    "preload_models": {"label": "启动时预加载", "desc": "网关启动时自动加载的模型（all=全部已安装，none=不预加载）", "group": "model", "type": "multi"},
    "lazy_load": {"label": "懒加载", "desc": "默认关闭：请求未启动模型直接报错，不自动加载；仅管理员在后台手动加载", "group": "model", "type": "bool"},
    "max_resident": {"label": "最大常驻逆合成模型数", "desc": "默认 3（三个逆合成模型可同时常驻，独立正向进程不占名额）；四模型同时驻留仍需内存/显存足够", "group": "model", "type": "int", "min": 1, "max": 5},
    "idle_unload_s": {"label": "空闲卸载（秒）", "desc": "0 = 不自动卸载", "group": "model", "type": "int", "min": 0, "max": 86400},
    "memory_guard": {"label": "严格内存守卫", "desc": "加载前预判内存与显存；关闭时仍按裸峰值硬拦，仅不额外预留安全余量", "group": "model", "type": "bool"},
    "local_models": {"label": "本机可调用模型", "desc": "允许本地调用方使用的模型（空=按设备硬件自动推荐）；不可切换模型时以此为准", "group": "model", "type": "multi"},
    "allow_model_switch": {"label": "允许调用方按参数选择模型", "desc": "默认开启：可在 GET /v1/models/available 返回的已启动模型间用 model 参数选择；未启动模型仍直接报错，加载/卸载仅限后台", "group": "model", "type": "bool"},
    "api_key_required": {"label": "强制 API Key 访问", "desc": "默认开启：所有 /v1 请求（含本机）必须携带有效 API Key，用量归属到对应 Key；关闭后仅本机可匿名调用", "group": "auth", "type": "bool"},
    "node_name": {"label": "节点名称", "desc": "共享算力展示名（默认主机名）", "group": "provider", "type": "str"},
    "provider_enabled": {"label": "启用共享算力", "desc": "开启后向后台上报并领取社区任务（不影响本地 API）", "group": "provider", "type": "bool"},
    "provider_server": {"label": "后台服务器地址", "desc": "如 http://1.2.3.4:3000（不含 /api）", "group": "provider", "type": "str"},
    "provider_token": {"label": "Provider Token", "desc": "后台下发的算力节点令牌（留空表示不修改）", "group": "provider", "type": "secret"},
    "provider_idle_only": {"label": "仅空闲时接单", "desc": "本地有作业或模型加载中时不领取社区任务", "group": "provider", "type": "bool"},
    "provider_models": {"label": "注册上报的模型", "desc": "向共享服务端注册的模型（空 = 按硬件推荐自动注册）；只上报已安装且硬件可运行的模型，服务端据此调度", "group": "provider", "type": "multi"},
    "provider_max_concurrency": {"label": "社区任务并发上限", "desc": "同时执行的社区任务数（建议 1）", "group": "provider", "type": "int", "min": 1, "max": 4},
}


@router.get("/settings")
def get_settings() -> dict:
    return {
        "ok": True,
        "settings": runtime_config.public_settings(),
        "schema": _SCHEMA_META,
        "model_keys": catalog.reverse_keys() + [catalog.FORWARD_MODEL.key],
        "env": {
            "RETROSIN_HOST": config.gateway_host(),
            "RETROSIN_PORT": config.gateway_port(),
            "RETROSIN_MODELS_DIR": str(config.models_dir()),
            "RETROSIN_DATA_DIR": str(config.data_dir()),
            "RETROSIN_WORKER_PORT_BASE": config.worker_port_base(),
            "RETROSIN_RULE_WORKERS": config.rule_workers(),
            "RETROSIN_JOB_TTL_S": config.job_ttl_s(),
            "RETROSIN_OCR_ENABLED": config.ocr_enabled(),
            "RETROSIN_INFER_TOKEN": "已设置" if config.service_token() else "未设置（可直接在 Key 管理中心创建并复制）",
            "RETROSIN_ADMIN_TOKEN": "已设置" if config.admin_token() else "未设置（管理密码存于后台，首次访问时设置）",
        },
        "platform": runtime_info.platform_info(),
        "hostname": runtime_info.hostname(),
        "db_path": str(store.db_path()),
    }


@router.put("/settings")
def put_settings(body: Dict[str, Any]) -> dict:
    changed: List[str] = []
    for key, value in (body or {}).items():
        if key not in runtime_config.EDITABLE:
            continue
        if key == "provider_token" and (value is None or str(value).strip() == ""):
            continue  # 空 = 不修改
        old = runtime_config.get(key)
        new = runtime_config.set(key, value)
        if old != new and key not in changed:
            changed.append(key)
    if "provider_token" in (body or {}) and str(body.get("provider_token") or "").strip() and "provider_token" not in changed:
        changed.append("provider_token")
    if changed:
        event_log.log_event("info", "admin", "修改配置：" + ", ".join(changed))
    # 共享算力相关变更 → 立即按新配置重连；已登录云端账号时自动绑定归属令牌
    if any(k.startswith("provider_") or k == "node_name" for k in changed):
        def _reconnect_and_bind() -> None:
            if cloud_sync.status(sync=False).get("logged_in") and runtime_config.get("provider_enabled"):
                cloud_sync.ensure_node_token()
            provider_agent.agent.reconnect()
        threading.Thread(target=_reconnect_and_bind, daemon=True).start()
    return {"ok": True, "changed": changed, "settings": runtime_config.public_settings()}


# ---------------------------------------------------------------------------
# provider（共享算力）
# ---------------------------------------------------------------------------
@router.get("/provider")
def get_provider() -> dict:
    return {"ok": True, **provider_agent.agent.snapshot()}


@router.post("/provider/reconnect")
def reconnect_provider() -> dict:
    snap = provider_agent.agent.reconnect()
    return {"ok": True, **snap}


@router.post("/provider/pause")
def pause_provider(body: Optional[Dict[str, Any]] = None) -> dict:
    body = body or {}
    return {"ok": True, **provider_agent.agent.set_paused(bool(body.get("paused", True)))}


# ---------------------------------------------------------------------------
# cloud（云端账号绑定与共享数据同步）
# ---------------------------------------------------------------------------
@router.get("/cloud/status")
def cloud_status() -> dict:
    return cloud_sync.status(sync=False)


@router.post("/cloud/server")
def cloud_set_server(body: Dict[str, Any]) -> dict:
    try:
        return cloud_sync.set_server(str((body or {}).get("url") or ""))
    except ValueError as exc:
        raise AppError(str(exc), 400, "INVALID_SERVER") from exc


@router.post("/cloud/server/auto")
def cloud_use_auto_server() -> dict:
    return cloud_sync.use_auto_server()


@router.post("/cloud/endpoint/refresh")
def cloud_refresh_endpoint() -> dict:
    res = cloud_sync.discover_endpoint(force=True)
    return {"ok": True, "endpoint": res, "status": cloud_sync.status(sync=False)}


@router.post("/cloud/adopt-token")
def cloud_adopt_token(body: Dict[str, Any]) -> dict:
    """接收同源 oauth21 登录界面 postMessage 下发的 OAuth 2.1 令牌。"""
    data = body or {}
    try:
        return cloud_sync.adopt_tokens(
            str(data.get("access_token") or ""),
            str(data.get("refresh_token") or ""),
            data.get("expires_in") or 0,
            str(data.get("server") or ""),
        )
    except ValueError as exc:
        raise AppError(str(exc), 400, "INVALID_SERVER") from exc
    except RuntimeError as exc:
        raise AppError(str(exc), 401, "CLOUD_LOGIN_FAILED") from exc


@router.post("/cloud/device/start")
def cloud_device_start(body: Optional[Dict[str, Any]] = None) -> dict:
    try:
        return cloud_sync.start_device_auth(str((body or {}).get("server") or ""))
    except ValueError as exc:
        raise AppError(str(exc), 400, "INVALID_SERVER") from exc
    except RuntimeError as exc:
        raise AppError(str(exc), 502, "DEVICE_AUTH_FAILED") from exc


@router.post("/cloud/device/poll")
def cloud_device_poll(body: Dict[str, Any]) -> dict:
    return cloud_sync.poll_device_auth(str((body or {}).get("device_code") or ""))


@router.post("/cloud/sync")
def cloud_sync_now() -> dict:
    return cloud_sync.sync_now()


@router.post("/cloud/node/bind")
def cloud_bind_node() -> dict:
    return {"ok": True, **cloud_sync.ensure_node_token(force=True)}


@router.post("/cloud/auto-sync")
def cloud_auto_sync(body: Dict[str, Any]) -> dict:
    return cloud_sync.set_auto_sync(bool((body or {}).get("enabled", True)))


@router.post("/cloud/logout")
def cloud_logout(body: Optional[Dict[str, Any]] = None) -> dict:
    return cloud_sync.logout(revoke=bool((body or {}).get("revoke", True)))


# ---------------------------------------------------------------------------
# jobs
# ---------------------------------------------------------------------------
@router.get("/jobs")
def admin_jobs(status: str = "", kind: str = "", source: str = "", limit: int = 100) -> dict:
    return {
        "ok": True,
        "jobs": job_manager.jobs.list_jobs(status=status, kind=kind, source=source, limit=max(1, min(limit, 300))),
        "queue": job_manager.jobs.queue_snapshot(),
    }


@router.get("/jobs/{job_id}")
def admin_job(job_id: str) -> dict:
    job = job_manager.jobs.get(job_id)
    if job is None:
        raise AppError("作业不存在或已过期", 404, "JOB_NOT_FOUND")
    return {"ok": True, **job.snapshot()}


@router.post("/jobs/{job_id}/cancel")
def admin_cancel_job(job_id: str) -> dict:
    job = job_manager.jobs.cancel(job_id)
    if job is None:
        raise AppError("作业不存在或已过期", 404, "JOB_NOT_FOUND")
    return {"ok": True, "job_id": job.job_id, "status": job.status}


# ---------------------------------------------------------------------------
# users（账号池 / API 密钥）
# ---------------------------------------------------------------------------
@router.get("/users")
def list_users() -> dict:
    users = store.list_users()
    return {
        "ok": True,
        "users": users,
        "service_token_set": bool(config.service_token()),
        "api_key_required": bool(runtime_config.get("api_key_required")),
        "auth_status": admin_auth.status(),
        "stats": {
            "total": len(users),
            "active": sum(1 for u in users if not u["disabled"]),
            "disabled": sum(1 for u in users if u["disabled"]),
            "today_requests": sum(u["todayCount"] for u in users),
            "today_done": sum(u["todayDone"] for u in users),
            "total_requests": sum(u["totalCount"] for u in users),
        },
    }


@router.post("/users/by-external")
def bind_external_user(body: Dict[str, Any]) -> dict:
    """按主后端用户 uid 签发 / 复用 / 轮换专属模型 Key（服务端到服务端）。

    仅凭 `RETROSIN_ADMIN_API_TOKEN` 或管理会话调用；明文 Key 仅本次返回。
    绑定后模型侧 usage_events.user_id 可回连主后端 user_user.uid。
    """
    ext = str((body or {}).get("external_uid") or "").strip()[:64]
    if not ext:
        raise AppError("external_uid 不能为空", 400, "MISSING_EXTERNAL_UID")
    name = str((body or {}).get("name") or ext).strip()[:60] or "外部用户"
    try:
        quota = max(0, int((body or {}).get("quota_daily") or 0))
    except (TypeError, ValueError):
        quota = 0
    rotate = bool((body or {}).get("rotate"))
    existing = store.find_user_by_external_uid(ext)
    if existing and not rotate:
        return {"ok": True, "user": existing, "key": None, "reused": True}
    if existing:
        out = store.rotate_user_key(int(existing["id"]))
        event_log.log_event("info", "admin", f"轮换绑定用户模型 Key：{ext}")
    else:
        out = store.create_user(name, "user", quota, external_uid=ext)
        event_log.log_event("info", "admin", f"签发绑定用户模型 Key：{ext}")
    return {"ok": True, "user": out, "key": (out or {}).get("key"), "reused": False}


@router.post("/users")
def create_user(body: Dict[str, Any]) -> dict:
    name = str((body or {}).get("name") or "").strip()
    if not name:
        raise AppError("名称不能为空", 400, "MISSING_NAME")
    role = "admin" if (body or {}).get("role") == "admin" else "user"
    try:
        quota = max(0, int((body or {}).get("quota_daily") or (body or {}).get("quotaDaily") or 0))
    except (TypeError, ValueError):
        quota = 0
    user = store.create_user(name, role, quota)
    event_log.log_event("info", "admin", f"创建 API Key 用户：{name}（{user['keyHint']}）")
    return {"ok": True, "user": user, "key": user["key"]}


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: Dict[str, Any]) -> dict:
    fields: Dict[str, Any] = {}
    for key in ("name", "role", "quota_daily", "disabled"):
        if key in (body or {}):
            fields[key] = body[key]
    if "quotaDaily" in (body or {}) and "quota_daily" not in fields:
        fields["quota_daily"] = body["quotaDaily"]
    user = store.update_user(user_id, **fields)
    if user is None:
        raise AppError("用户不存在", 404, "USER_NOT_FOUND")
    event_log.log_event("info", "admin", f"更新 API Key 用户：{user['name']}（{', '.join(fields.keys()) or '无变更'}）")
    return {"ok": True, "user": user}


@router.post("/users/{user_id}/rotate")
def rotate_user(user_id: int) -> dict:
    user = store.rotate_user_key(user_id)
    if user is None:
        raise AppError("用户不存在", 404, "USER_NOT_FOUND")
    event_log.log_event("info", "admin", f"轮换 API Key：{user['name']}（旧 Key 已失效）")
    return {"ok": True, "user": user, "key": user["key"]}


@router.delete("/users/{user_id}")
def delete_user(user_id: int) -> dict:
    user = store.get_user(user_id)
    if user is None:
        raise AppError("用户不存在", 404, "USER_NOT_FOUND")
    store.delete_user(user_id)
    event_log.log_event("info", "admin", f"删除 API Key 用户：{user['name']}")
    return {"ok": True}


# ---------------------------------------------------------------------------
# logs
# ---------------------------------------------------------------------------
@router.get("/logs")
def logs(limit: int = 200, level: str = "") -> dict:
    return {"ok": True, "logs": store.list_events(limit=max(1, min(limit, 1000)), level=level.strip())}


@router.delete("/logs")
def clear_logs() -> dict:
    store.clear_events()
    event_log.log_event("info", "admin", "已清空日志")
    return {"ok": True}


# ---------------------------------------------------------------------------
# 接入信息
# ---------------------------------------------------------------------------
@router.get("/docs")
def api_docs(request: Request) -> dict:
    """管理后台「接口文档」数据：模型清单、请求参数、返回格式、错误码与示例。"""
    from app.services import api_docs as docs_service

    return docs_service.get_docs(request)


@router.get("/access")
def access(request: Request) -> dict:
    mgr = _mgr()
    default = mgr.default_model()
    base = _base_url(request)
    users = store.list_users()
    available = access_policy.local_models()
    assigned = access_policy.assigned_model()
    rec = hardware.recommendations()
    return {
        "ok": True,
        "base_url": base,
        "v1_url": base + "/v1",
        "default_model": assigned,
        "models": available,
        "assigned_model": assigned,
        "allow_model_switch": access_policy.allow_switch(),
        "recommended_primary": rec["recommended_primary"],
        "auth_required": bool(runtime_config.get("api_key_required")),
        "users": [{"name": u["name"], "hint": u["keyHint"], "role": u["role"]} for u in users],
        "snippets": {
            "curl_infer": (
                f"curl {base}/v1/models/available\n"
                f"curl -X POST {base}/v1/infer \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\''
            ),
            "curl_predict": (
                f"curl -X POST {base}/v1/predict \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}\''
            ),
            "curl_search": (
                f"curl -X POST {base}/v1/search \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\''
            ),
            "curl_search_cli": (
                f"curl -X POST {base}/v1/infer \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"mode": "search", "preset": "fast", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\'\n'
                "# preset=fast 等价上游 CLI 默认；同进程复用已加载模型，默认零落盘\n"
                "# 可加 stop_on_first_solution / and_node_cost_fn_class / limit_iterations 等细粒度参数"
            ),
            "js_fetch": (
                "const available = await (await fetch('" + base + "/v1/models/available')).json();\n"
                "const res = await fetch('" + base + "/v1/infer', {\n"
                "  method: 'POST',\n"
                "  headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + API_KEY },\n"
                "  body: JSON.stringify({ mode: 'predict', smiles: 'CC(=O)Oc1ccccc1C(=O)O' })\n"
                "});\n"
                "const data = await res.json();  // data.result.reactions"
            ),
            "python": (
                "import requests\n"
                f"avail = requests.get('{base}/v1/models/available').json()  # 本机可用模型\n"
                f"r = requests.post('{base}/v1/infer', headers={{'Authorization': 'Bearer <KEY>'}},\n"
                "                  json={'mode': 'predict', 'smiles': 'CC(=O)Oc1ccccc1C(=O)O'})\n"
                "print(r.json()['result']['reactions'])"
            ),
        },
    }
