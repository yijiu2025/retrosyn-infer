"""本机管理后台 API（/admin/api/*）。

访问校验见 `app.api.deps.admin_guard`：必须凭管理密码登录（会话令牌）访问。
"""
from __future__ import annotations

import json
import os
import sys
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
    boot_config,
    catalog,
    cloud_sync,
    endpoint_discovery,
    event_log,
    hardware,
    job_manager,
    model_download,
    model_import,
    model_manager,
    proc,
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


# ---------------------------------------------------------------------------
# 模型压缩包导入（本机 zip → 模型权重目录/<dirname>）
# ---------------------------------------------------------------------------
@router.post("/pick-file")
def pick_file(request: Request, body: Optional[Dict[str, Any]] = None) -> dict:
    """仅本机管理页可用：调起 Windows 原生文件选择对话框（返回绝对路径，不经过浏览器上传）。"""
    from app.services import folder_picker

    client = (request.client.host if request.client else "") or ""
    if client not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise AppError("仅允许本机调用文件选择器", 403, "LOCAL_ONLY")
    payload = body or {}
    out = folder_picker.pick_file(
        initial=str(payload.get("initial") or ""),
        title=str(payload.get("title") or "选择文件"),
        file_filter=str(payload.get("filter") or "压缩包 (*.zip)|*.zip|所有文件 (*.*)|*.*"),
    )
    return {"ok": True, **out}


@router.get("/models/import/status")
def get_model_import_status() -> dict:
    """查询模型压缩包导入任务状态（进程内状态机，供前端轮询）。"""
    return {"ok": True, **model_import.status(), "models": model_import.models_meta()}


@router.post("/models/import")
def start_model_import(body: Optional[Dict[str, Any]] = None) -> dict:
    """从本机 zip 压缩包导入模型权重。

    body: {path: 'D:/xxx/retrochimera_uspto50k.zip', key?: 'uspto50k'|'auto', force?: bool}
    校验通过后启动后台解压线程（解到临时目录 → 校验权重 → 原子替换正式目录）。
    """
    payload = body or {}
    try:
        st = model_import.start(
            str(payload.get("path") or ""),
            str(payload.get("key") or "auto"),
            bool(payload.get("force")),
        )
    except model_import.ImportError_ as exc:
        raise AppError(exc.message, exc.status, exc.code) from exc
    event_log.log_event("info", "admin", f"开始导入模型 {st.get('key') or '?'} ← {st.get('source') or ''}")
    return {"ok": True, "started": True, **st}


@router.post("/models/import/cancel")
def cancel_model_import() -> dict:
    """请求取消正在进行的模型导入（后台线程在下一个数据块边界停止并清理临时目录）。"""
    st = model_import.cancel()
    return {"ok": True, **st}


@router.get("/models/download/status")
def get_model_download_status() -> dict:
    """查询模型在线下载任务状态（含进度、日志与各模型安装状态），供设置页 / 模型页轮询。"""
    return {"ok": True, **model_download.status()}


@router.post("/models/download")
def start_model_download(body: Optional[Dict[str, Any]] = None) -> dict:
    """在线下载并安装官方模型权重（figshare 官方源 / RETROSIN_MODEL_MIRROR 镜像）。

    body: {key: 'uspto50k'|'pistachio'|'uspto_full'|'forward_pistachio', force?: bool}
    后台线程执行下载 → MD5 校验 → 解压 → 校验权重（与 scripts/download_model.py 同一套实现），
    进度写入进程内状态，供前端轮询。
    """
    payload = body or {}
    try:
        st = model_download.start(str(payload.get("key") or ""), bool(payload.get("force")))
    except model_download.DownloadError_ as exc:
        raise AppError(exc.message, exc.status, exc.code) from exc
    event_log.log_event("info", "admin", f"开始在线下载模型 {st.get('key') or '?'}（{st.get('label') or ''}）")
    return {"ok": True, "started": True, **st}


@router.post("/models/download/cancel")
def cancel_model_download() -> dict:
    """请求取消正在进行的模型在线下载（分片保留，下次下载自动续传）。"""
    st = model_download.cancel()
    return {"ok": True, **st}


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
    "provider_server": {"label": "后台服务器地址", "desc": "后台根地址（不含 /api）；登录云端账号时自动跟随云端地址", "group": "provider", "type": "str"},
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
        "env": boot_config.effective_env(),
        "platform": runtime_info.platform_info(),
        "hostname": runtime_info.hostname(),
        "db_name": store.db_path().name,
    }


def _validate_setting(key: str, value: Any) -> Any:
    """入口防御性校验：未知 key、越界数值、非法模型 key 一律拒绝。"""
    meta = _SCHEMA_META.get(key)
    if meta is None:
        raise AppError(f"未知配置项：{key}", 400, "INVALID_SETTING")
    kind = meta.get("type")
    if kind == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if kind == "int":
        try:
            n = int(value)
        except (TypeError, ValueError) as exc:
            raise AppError(f"{meta['label']} 必须是整数", 400, "INVALID_SETTING") from exc
        lo = int(meta.get("min", 0))
        hi = int(meta.get("max", 2**31 - 1))
        if n < lo or n > hi:
            raise AppError(f"{meta['label']} 需在 {lo} ~ {hi} 之间", 400, "INVALID_SETTING")
        return n
    if kind == "multi":
        items = [str(x).strip() for x in (value or []) if str(x).strip()] if not isinstance(value, str) else [x.strip() for x in value.split(",") if x.strip()]
        valid = set(catalog.BY_KEY) | {"all", "none"}
        bad = [x for x in items if x not in valid]
        if bad:
            raise AppError(f"{meta['label']} 包含未知模型：{', '.join(bad)}", 400, "INVALID_SETTING")
        return items
    text = str(value if value is not None else "").strip()
    if len(text) > 300:
        raise AppError(f"{meta['label']} 过长", 400, "INVALID_SETTING")
    if key == "provider_server" and text:
        try:
            cloud_sync.normalize_server(text)
        except ValueError as exc:
            raise AppError(str(exc), 400, "INVALID_SERVER") from exc
    return text


@router.put("/settings")
def put_settings(body: Dict[str, Any]) -> dict:
    payload = body or {}
    unknown = [k for k in payload if k not in runtime_config.EDITABLE]
    if unknown:
        raise AppError("包含未知配置项：" + ", ".join(unknown), 400, "INVALID_SETTING")
    normalized: Dict[str, Any] = {}
    for key, value in payload.items():
        if key == "provider_token" and (value is None or str(value).strip() == ""):
            continue  # 空 = 不修改
        normalized[key] = _validate_setting(key, value)

    cloud = cloud_sync.status(sync=False)
    if "provider_server" in normalized and cloud.get("logged_in") and cloud.get("provider_server_follow", True):
        if normalized["provider_server"] != cloud.get("server"):
            raise AppError(
                "已登录云端账号时，后台地址由云端地址自动跟随；请先关闭「跟随云端地址」或恢复自动获取",
                400,
                "SERVER_FOLLOW_CONFLICT",
            )

    old_enabled = bool(runtime_config.get("provider_enabled"))
    changed: List[str] = []
    for key, value in normalized.items():
        old = runtime_config.get(key)
        new = runtime_config.set(key, value)
        if old != new and key not in changed:
            changed.append(key)
    if "provider_token" in normalized and "provider_token" not in changed:
        changed.append("provider_token")
    if changed:
        event_log.log_event("info", "admin", "修改配置：" + ", ".join(changed))

    new_enabled = bool(runtime_config.get("provider_enabled"))
    if old_enabled and not new_enabled:
        # 关闭共享算力：服务端开关、在途任务、托管令牌全部对称关闭
        cloud_sync.disable_node_sharing()
    elif any(k.startswith("provider_") or k == "node_name" for k in changed):
        if cloud.get("logged_in") and new_enabled and cloud.get("provider_server_follow", True):
            cloud_sync._sync_provider_server(cloud.get("server") or cloud_sync.server())
        if not cloud.get("logged_in") and new_enabled and cloud.get("provider_server_follow", True):
            cloud_sync._sync_provider_server(cloud.get("server") or cloud_sync.server())

        def _reconnect_and_bind() -> None:
            # 未登录云端账号时，若开启共享算力且无节点令牌，自动申请匿名算力令牌：
            # 允许提供算力，但不归属任何用户、不计积分、不产生具体用户记录
            if not cloud_sync.status(sync=False).get("logged_in") and new_enabled and not str(runtime_config.get("provider_token") or "").strip():
                cloud_sync.ensure_anonymous_node_token()
            if cloud_sync.status(sync=False).get("logged_in") and runtime_config.get("provider_enabled"):
                cloud_sync.ensure_node_token()
            provider_agent.agent.reconnect()

        threading.Thread(target=_reconnect_and_bind, daemon=True).start()
    return {"ok": True, "changed": changed, "settings": runtime_config.public_settings()}


@router.get("/settings/boot")
def get_boot_settings() -> dict:
    """单文件夹便携版启动配置：所有用户设置都可在 Web 修改，无需编辑 .env。"""
    ep = endpoint_discovery.fetch()
    return {
        "ok": True,
        "values": boot_config.public_values(),
        "runtime": runtime_config.public_settings(),
        "schema": _SCHEMA_META,
        "model_keys": catalog.reverse_keys() + [catalog.FORWARD_MODEL.key],
        "endpoint": {
            "api_base": (ep.get("config") or {}).get("api_base") or "",
            "source": ep.get("source") or "",
            "updated_at": ep.get("updated_at") or "",
            "ok": bool(ep.get("ok")),
        },
        "platform": runtime_info.platform_info(),
        "hostname": runtime_info.hostname(),
        "db_name": store.db_path().name,
        "launcher_managed": os.environ.get("RETROSIN_LAUNCHER") == "1",
        "version": config.VERSION,
    }


@router.put("/settings/boot")
def put_boot_settings(body: Dict[str, Any]) -> dict:
    out = boot_config.set_values(body or {})
    return {"ok": True, **out}


@router.post("/pick-folder")
def pick_folder(request: Request, body: Optional[Dict[str, Any]] = None) -> dict:
    """仅本机管理页可用：调起 Windows 原生文件夹选择对话框。"""
    from app.services import folder_picker

    client = (request.client.host if request.client else "") or ""
    if client not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise AppError("仅允许本机调用目录选择器", 403, "LOCAL_ONLY")
    payload = body or {}
    out = folder_picker.pick_folder(
        initial=str(payload.get("initial") or ""),
        title=str(payload.get("title") or "选择模型权重目录"),
    )
    return {"ok": True, **out}


@router.post("/service/restart")
def restart_service() -> dict:
    """由启动器托管时重启网关使启动配置生效；退出码 42 表示「需要重启」。"""
    if os.environ.get("RETROSIN_LAUNCHER") != "1":
        raise AppError("当前非启动器托管，请关闭服务后重新双击 start.bat / start.sh 使配置生效", 400, "RESTART_MANUAL")
    threading.Timer(0.4, lambda: os._exit(42)).start()
    return {"ok": True, "restarting": True}


# ---------------------------------------------------------------------------
# feedback（问题反馈与异常上报）
# ---------------------------------------------------------------------------
@router.get("/feedback")
def get_feedback() -> dict:
    from app.services import diagnostics

    return {"ok": True, **diagnostics.status()}


@router.put("/feedback")
def put_feedback(body: Dict[str, Any]) -> dict:
    from app.services import diagnostics

    enabled = diagnostics.set_enabled(bool((body or {}).get("enabled", True)))
    return {"ok": True, "enabled": enabled, **diagnostics.status()}


@router.post("/feedback/report")
def post_feedback_report(body: Dict[str, Any]) -> dict:
    from app.services import cloud_sync, diagnostics

    payload = body or {}
    message = str(payload.get("message") or "").strip()
    if not message:
        raise AppError("请填写问题描述", 400, "EMPTY_FEEDBACK")
    if len(message) > 2000:
        raise AppError("问题描述过长（上限 2000 字）", 400, "FEEDBACK_TOO_LONG")
    out = diagnostics.report("feedback", message, extras={"source": "web"}, queue_on_fail=True, throttle=False)
    flushed = diagnostics.flush_pending() if out.get("sent") else {"sent": 0, "pending": diagnostics.pending_count()}
    return {"ok": True, **out, "flushed": flushed, **diagnostics.status()}


# ---------------------------------------------------------------------------
# provider（共享算力）
# ---------------------------------------------------------------------------
@router.get("/provider")
def get_provider() -> dict:
    snap = provider_agent.agent.snapshot()
    cloud = cloud_sync.status(sync=False)
    public = runtime_config.public_settings()
    return {
        "ok": True,
        **snap,
        "provider_models_config": list(runtime_config.get("provider_models") or []),
        "model_keys": catalog.reverse_keys() + [catalog.FORWARD_MODEL.key],
        "server_follows_cloud": bool(cloud.get("provider_server_follow", True)),
        "cloud_server": cloud.get("server") or "",
        "cloud_logged_in": bool(cloud.get("logged_in")),
        "provider_token_masked": public.get("provider_token_masked") or "",
        "provider_token_set": bool(public.get("provider_token_set")),
    }


@router.post("/provider/reconnect")
def reconnect_provider() -> dict:
    snap = provider_agent.agent.reconnect()
    return {"ok": True, **snap}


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


@router.post("/cloud/server/follow")
def cloud_set_provider_server_follow(body: Dict[str, Any]) -> dict:
    return cloud_sync.set_provider_server_follow(bool((body or {}).get("enabled", True)))


@router.post("/cloud/node/unbind")
def cloud_unbind_node() -> dict:
    out = cloud_sync.disable_node_sharing()
    runtime_config.set("provider_enabled", False)
    from app.services import provider_agent

    provider_agent.agent.reload()
    return out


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
            session_token=str(data.get("session_token") or ""),
            user_agent=str(data.get("user_agent") or ""),
            device_id=str(data.get("device_id") or ""),
        )
    except ValueError as exc:
        raise AppError(str(exc), 400, "INVALID_SERVER") from exc
    except RuntimeError as exc:
        raise AppError(str(exc), 401, "CLOUD_LOGIN_FAILED") from exc


@router.post("/cloud/sync")
def cloud_sync_now() -> dict:
    return cloud_sync.sync_now()


@router.post("/cloud/node/bind")
def cloud_bind_node() -> dict:
    return {"ok": True, **cloud_sync.ensure_node_token(force=True)}


@router.post("/cloud/device/register")
def cloud_register_device() -> dict:
    """已登录云端账号的本地节点自动把本机设备归属到当前账号（无需绑定码/认领）。"""
    return cloud_sync.register_local_device()


@router.post("/cloud/device/my-devices")
def cloud_refresh_my_devices() -> dict:
    """刷新当前账号下的模型设备列表与本机设备归属。"""
    return cloud_sync.refresh_my_devices()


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
def logs(limit: int = 200, level: str = "", q: str = "") -> dict:
    return {"ok": True, "logs": store.list_events(limit=max(1, min(limit, 1000)), level=level.strip(), q=q.strip())}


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
        "endpoint_url": base,
        "v1_url": base,
        "default_model": assigned,
        "models": available,
        "assigned_model": assigned,
        "allow_model_switch": access_policy.allow_switch(),
        "recommended_primary": rec["recommended_primary"],
        "auth_required": bool(runtime_config.get("api_key_required")),
        "users": [{"name": u["name"], "hint": u["keyHint"], "role": u["role"]} for u in users],
        "snippets": {
            "curl_infer": (
                f"curl -X POST {base}/ \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"action": "infer", "mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\''
            ),
            "curl_predict": (
                f"curl -X POST {base}/ \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"action": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}\''
            ),
            "curl_search": (
                f"curl -X POST {base}/ \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"action": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\''
            ),
            "curl_search_cli": (
                f"curl -X POST {base}/ \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"action": "search", "preset": "fast", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\'\n'
                "# preset=fast 等价上游 CLI 默认；同进程复用已加载模型，默认零落盘\n"
                "# 可加 stop_on_first_solution / and_node_cost_fn_class / limit_iterations 等细粒度参数"
            ),
            "js_fetch": (
                "const API = '" + base + "/';\n"
                "const headers = { 'Content-Type': 'application/json', Authorization: 'Bearer ' + API_KEY };\n"
                "const available = await (await fetch(API, { method: 'POST', headers, body: JSON.stringify({ action: 'models/available' }) })).json();\n"
                "const res = await fetch(API, {\n"
                "  method: 'POST', headers,\n"
                "  body: JSON.stringify({ action: 'predict', smiles: 'CC(=O)Oc1ccccc1C(=O)O' })\n"
                "});\n"
                "const data = await res.json();  // data.result.reactions"
            ),
            "python": (
                "import requests\n"
                f"API = '{base}/'\n"
                "H = {'Authorization': 'Bearer <KEY>'}\n"
                "avail = requests.post(API, headers=H, json={'action': 'models/available'}).json()\n"
                "r = requests.post(API, headers=H,\n"
                "                  json={'action': 'predict', 'smiles': 'CC(=O)Oc1ccccc1C(=O)O'})\n"
                "print(r.json()['result']['reactions'])"
            ),
        },
    }


# ---------------------------------------------------------------------------
# 版本更新检查（管理后台与未来 App 共用，来源：固定公开 endpoint.json）
# ---------------------------------------------------------------------------
def _ver_tuple(v: str):
    parts = []
    for p in str(v or "").lstrip("vV").split("."):
        num = ""
        for ch in p:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num or 0))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


@router.get("/update/status")
def update_status() -> dict:
    from app.services import self_update

    return {"ok": True, **self_update.status()}


@router.post("/update/apply")
def update_apply(body: Dict[str, Any] = None) -> dict:
    from app.services import self_update

    return self_update.begin_update(force=bool((body or {}).get("force")))


@router.post("/update/cancel")
def update_cancel() -> dict:
    from app.services import self_update

    return self_update.cancel_update()


@router.post("/update/rollback")
def update_rollback() -> dict:
    from app.services import self_update

    return self_update.rollback_update()


@router.post("/update/cleanup")
def update_cleanup() -> dict:
    from app.services import self_update

    return self_update.cleanup_update_residuals()


@router.get("/update/check")
def update_check(force: bool = False) -> dict:
    """对比本机版本与公开 endpoint.json 的 release 段，返回是否需要更新。

    release 字段示例（写入固定公开地址，无需改客户端域名）：
      {"version": "0.3.1", "min_version": "0.3.0", "published_at": "...",
       "notes": "...", "download_url": "https://...", "force": false}
    App 侧可直读 endpoint.json，也可调用本接口；检测到新版本时前端会发送
    APP_UPDATE_AVAILABLE postMessage 给原生 WebView，由原生层完成下载与安装。
    """
    from app.services import self_update

    res = endpoint_discovery.fetch(force=force)
    rel = res.get("release") or {}
    latest = str(rel.get("version") or "").strip()
    current = str(config.VERSION)
    available = bool(latest) and _ver_tuple(latest) > _ver_tuple(current)
    min_ver = str(rel.get("min_version") or "").strip()
    force_update = bool(rel.get("force")) or (bool(min_ver) and _ver_tuple(current) < _ver_tuple(min_ver))
    return {
        "ok": True,
        "current": current,
        "latest": latest or current,
        "update_available": available,
        "force": bool(available and force_update),
        "published_at": str(rel.get("published_at") or ""),
        "notes": str(rel.get("notes") or ""),
        "download_url": str(rel.get("download_url") or rel.get("url") or ""),
        "sha256": str(rel.get("sha256") or "").lower(),
        "can_auto_update": bool(rel.get("download_url") or rel.get("url")),
        "channel": str(rel.get("channel") or "stable"),
        "source": res.get("source") or "",
        "offline": not res.get("ok"),
        "has_backup": bool(self_update._latest_backup()),
        "residual_files": self_update._residual_files(),
    }


@router.get("/environment")
def environment() -> dict:
    """运行环境自检：Python / GPU / CUDA / 中文路径兼容策略 / 在线安装状态。"""
    from app.services import ascii_path

    try:
        gpu = (hardware.device_info().get("gpu") or {})
    except Exception:  # noqa: BLE001
        gpu = {}
    root = config.ROOT
    models = config.models_dir()
    data = config.data_dir()
    install_log = data / "bootstrap" / "install.log"
    # torch 变体（CPU / GPU）：决定「是否需要换装 GPU 版」的按钮状态。
    # 注意：这里**不能**在网关进程内 `import torch`——torch 的 DLL 会被网关进程长期占用，
    # 之后在设置页离线导入 GPU 包 / 切换变体时 pip 卸载旧 torch 容易因文件被占用而失败
    # 或留下无法删除的残留；同时 import torch 本身要 5 秒以上，会拖慢设置页加载。
    # 这里只用 importlib.metadata 读版本号（约 0.4 秒），CUDA 可用性由子进程探测后缓存。
    torch_info: Dict[str, Any] = {"installed": False, "variant": "none", "version": "", "cuda": False}
    try:
        import importlib.metadata
        import importlib.util

        if importlib.util.find_spec("torch") is not None:
            version = ""
            try:
                version = str(importlib.metadata.version("torch") or "")
            except importlib.metadata.PackageNotFoundError:
                version = ""
            # 注意：这里是 Python，不是 JS——必须用 str.lower()；以前误写成
            # version.toLowerCase() 抛 AttributeError 被外层 except 吞掉，
            # 导致已装 GPU 版 torch 时环境页永远显示「PyTorch 未安装」。
            variant = "gpu" if "+cu" in version.lower() else "cpu"
            cuda = _torch_cuda_cached(version) if variant == "gpu" else False
            torch_info = {
                "installed": True,
                "variant": variant,
                "version": version or "?",
                "cuda": cuda,
            }
    except Exception:  # noqa: BLE001
        pass
    # 运行环境完整性（缺失模块 / 是否只装了网关最小依赖），供设置页提示「补装运行环境」
    missing: List[str] = []
    gateway_ok = False
    try:
        import importlib.util

        gw_mods = ("fastapi", "uvicorn", "pydantic", "multipart", "httpx", "psutil", "numpy", "rdkit")
        req_mods = ("fastapi", "uvicorn", "pydantic", "multipart", "httpx", "psutil", "numpy", "rdkit",
                    "rdchiral", "syntheseus", "torch", "torch_scatter", "torch_sparse", "torch_cluster",
                    "lightning", "torch_geometric")
        missing = [m for m in req_mods if importlib.util.find_spec(m) is None]
        gateway_ok = all(importlib.util.find_spec(m) is not None for m in gw_mods)
    except Exception:  # noqa: BLE001
        pass
    skip_flag = (data / "bootstrap" / "skip.flag").is_file()
    running_install = (bool(_ENV_INSTALL.get("running")) or bool(_TORCH_SWITCH.get("running"))
                       or bool(_GPU_PKG.get("running")))
    return {
        "ok": True,
        "version": config.VERSION,
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "portable_runtime": (root / "runtime").is_dir(),
        "utf8_mode": bool(sys.flags.utf8_mode),
        "launcher_managed": bool(os.environ.get("RETROSIN_LAUNCHER")),
        "gpu": gpu,
        "torch": torch_info,
        "can_install_gpu": _can_install_gpu(gpu),
        "gateway_ok": gateway_ok,
        "missing": missing,
        "skipped_install": skip_flag,
        "install_running": running_install,
        "paths": {
            "root": str(root),
            "root_native": str(config.root_native()),
            "root_alias": ascii_path.alias_kind(root),
            "models": str(models),
            "models_native": str(config.models_dir_native()),
            "models_alias": ascii_path.alias_kind(models),
            "data": str(data),
            "data_native": str(config.data_dir_native()),
            "data_alias": ascii_path.alias_kind(data),
        },
        "install_log": str(install_log) if install_log.is_file() else "",
    }


_TORCH_SWITCH: Dict[str, Any] = {"running": False, "target": "", "error": "", "started_at": 0.0, "done_at": 0.0, "result": ""}
# 管理后台触发的「补装/修复运行环境」任务状态（实际由 bootstrap.py --repair 在后台执行）
_ENV_INSTALL: Dict[str, Any] = {"running": False, "target": "", "error": "", "started_at": 0.0,
                                "done_at": 0.0, "result": "", "step": "", "detail": "", "percent": 0.0,
                                "logs": []}
# 管理后台触发的「离线导入 GPU 安装包」任务状态（实际由 bootstrap.py --install-gpu-package 在后台执行）
_GPU_PKG: Dict[str, Any] = {"running": False, "path": "", "error": "", "started_at": 0.0,
                            "done_at": 0.0, "result": "", "step": "", "detail": "", "percent": 0.0,
                            "logs": []}


def _gpu_pkg_status_file():
    return config.data_dir() / "bootstrap" / "gpu-package-status.json"


def _read_gpu_pkg_status() -> Dict[str, Any]:
    """读取 bootstrap.py --install-gpu-package 写入的进度状态文件（不存在/损坏时返回空 dict）。"""
    path = _gpu_pkg_status_file()
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8", errors="replace")) or {}
    except (OSError, ValueError):
        pass
    return {}


def _env_task_busy() -> bool:
    return (bool(_ENV_INSTALL.get("running")) or bool(_TORCH_SWITCH.get("running"))
            or bool(_GPU_PKG.get("running")))


def _repair_status_file():
    return config.data_dir() / "bootstrap" / "repair-status.json"


def _read_repair_status() -> Dict[str, Any]:
    """读取 bootstrap.py --repair 写入的进度状态文件（不存在/损坏时返回空 dict）。"""
    path = _repair_status_file()
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8", errors="replace")) or {}
    except (OSError, ValueError):
        pass
    return {}


_TORCH_CUDA_CACHE: Dict[str, Any] = {"version": "", "cuda": False, "at": 0.0}
_TORCH_CUDA_LOCK = threading.Lock()


def _torch_cuda_cached(torch_version: str = "", max_age: float = 300.0) -> bool:
    """子进程探测 torch.cuda.is_available()，结果按 torch 版本缓存。

    网关进程不 import torch（避免 DLL 被长期占用导致无法离线换装 GPU 包）；
    探测失败时返回 False，不阻断环境页展示。
    """
    now = time.time()
    with _TORCH_CUDA_LOCK:
        if (_TORCH_CUDA_CACHE["version"] == torch_version
                and now - float(_TORCH_CUDA_CACHE["at"]) < max_age):
            return bool(_TORCH_CUDA_CACHE["cuda"])
    cuda = False
    try:
        script = config.ROOT / "scripts" / "bootstrap.py"
        if script.is_file():
            import subprocess

            code = (
                "import json\n"
                "try:\n"
                "    import torch\n"
                "    print(json.dumps({'cuda': bool(torch.cuda.is_available())}))\n"
                "except Exception:\n"
                "    print(json.dumps({'cuda': False}))\n"
            )
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                               timeout=60, encoding="utf-8", errors="replace", cwd=str(config.ROOT),
                               **proc.no_window_kwargs())
            if r.returncode == 0 and (r.stdout or "").strip():
                cuda = bool(json.loads(r.stdout.strip().splitlines()[-1]).get("cuda"))
    except Exception:  # noqa: BLE001
        cuda = False
    with _TORCH_CUDA_LOCK:
        _TORCH_CUDA_CACHE.update(version=torch_version, cuda=cuda, at=time.time())
    return cuda


def _nvidia_cuda_version() -> str:
    """读取驱动支持的 CUDA 版本（nvidia-smi 首行 "CUDA Version: x.y"）；探测失败返回空。"""
    import re
    import shutil
    import subprocess

    exe = shutil.which("nvidia-smi")
    if not exe:
        return ""
    try:
        r = subprocess.run([exe], capture_output=True, text=True, timeout=5,
                           encoding="utf-8", errors="replace", **proc.no_window_kwargs())
        m = re.search(r"CUDA Version:\s*([0-9]+(?:\.[0-9]+)?)", (r.stdout or "") + (r.stderr or ""))
        return m.group(1) if m else ""
    except Exception:  # noqa: BLE001
        return ""


def _can_install_gpu(gpu: Optional[Dict[str, Any]] = None) -> bool:
    """本机能否安装 GPU 版（需 NVIDIA GPU，且驱动 CUDA ≥ 12.1）。

    与 scripts/bootstrap.py 的 detect_gpu().can_gpu 语义保持一致；
    CUDA 版本读不到时不阻断（实际安装后由 torch.cuda 校验兜底），明确低于 12.1 才判不可用。
    """
    if gpu is None:
        try:
            gpu = (hardware.device_info().get("gpu") or {})
        except Exception:  # noqa: BLE001
            gpu = {}
    if not gpu.get("name"):
        return False
    cuda = str(gpu.get("cuda") or _nvidia_cuda_version() or "").strip()
    if cuda:
        try:
            parts = [int(x) for x in cuda.split(".")[:2]]
            if tuple(parts) < (12, 1):
                return False
        except ValueError:
            pass
    return True


@router.get("/environment/torch")
def get_torch_state() -> dict:
    """查询 torch 变体切换任务进度（CPU ↔ GPU）。"""
    return {"ok": True, **_TORCH_SWITCH}


@router.post("/environment/torch")
def switch_torch_variant(body: Optional[Dict[str, Any]] = None) -> dict:
    """按需切换 PyTorch 变体：variant=gpu 安装 CUDA 版；variant=cpu 卸载 GPU 版回到 CPU。

    由 bootstrap 脚本的 switch_torch 执行（复用同一套多线程下载与镜像测速）。
    """
    body = body or {}
    variant = str(body.get("variant") or "").strip().lower()
    if variant not in ("gpu", "cpu"):
        raise AppError("variant 只能是 gpu 或 cpu", 400, "INVALID_VARIANT")
    if _env_task_busy():
        raise AppError("已有环境任务在运行，请稍候", 409, "ENV_TASK_BUSY")
    if variant == "gpu":
        gpu = hardware.device_info(force_gpu=True).get("gpu") or {}
        if not _can_install_gpu(gpu):
            raise AppError("本机未检测到可用 NVIDIA GPU（或驱动 CUDA 低于 12.1），无法安装 GPU 版",
                           400, "NO_GPU")
    script = config.ROOT / "scripts" / "bootstrap.py"
    if not script.is_file():
        raise AppError("缺少 scripts/bootstrap.py，无法切换 PyTorch 变体", 500, "NO_BOOTSTRAP")
    _TORCH_SWITCH.update(running=True, target=variant, error="", result="",
                         started_at=time.time(), done_at=0.0)

    def _run() -> None:
        try:
            import subprocess

            cmd = [sys.executable, str(script), "--switch-torch", variant]
            p = subprocess.run(cmd, cwd=str(config.ROOT), capture_output=True, text=True,
                               timeout=3600, encoding="utf-8", errors="replace", **proc.no_window_kwargs())
            _TORCH_SWITCH.update(running=False, done_at=time.time(),
                                 result="ok" if p.returncode == 0 else "failed",
                                 error="" if p.returncode == 0 else (p.stderr or p.stdout or "")[-300:])
            hardware.invalidate_cache()
        except Exception as exc:  # noqa: BLE001
            _TORCH_SWITCH.update(running=False, done_at=time.time(), result="failed",
                                 error=str(exc)[:300])

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "started": True, "variant": variant}


@router.get("/environment/install")
def get_env_install_state() -> dict:
    """查询「补装/修复运行环境」任务进度（bootstrap.py --repair 写入 repair-status.json）。"""
    prog = _read_repair_status()
    return {
        "ok": True,
        **_ENV_INSTALL,
        # 提示：设置页补装任务与 GPU 安装包导入互斥；这里带上标记便于前端避免误读补装进度
        "gpu_package_running": bool(_GPU_PKG.get("running")),
        "progress": {
            "status": prog.get("status", ""),
            "percent": prog.get("percent", 0),
            "step": prog.get("step", ""),
            "detail": prog.get("detail", ""),
            "error": prog.get("error", ""),
            "logs": (prog.get("logs") or [])[-20:],
            "download": prog.get("download"),
        },
    }


@router.post("/environment/install")
def start_env_install(body: Optional[Dict[str, Any]] = None) -> dict:
    """管理后台一键补装/修复运行环境（跳过完整安装后补装 PyTorch 与模型依赖）。

    body: {target: 'full'|'gateway', mode: 'auto'|'gpu'|'cpu', mirror: 'auto'|..., force: bool}
    后台线程调用 `scripts/bootstrap.py --repair ...`，进度写入 data/bootstrap/repair-status.json。
    """
    body = body or {}
    target = str(body.get("target") or "full").strip().lower()
    if target not in ("full", "gateway"):
        raise AppError("target 只能是 full 或 gateway", 400, "INVALID_TARGET")
    mode = str(body.get("mode") or "auto").strip().lower()
    if mode not in ("auto", "gpu", "cpu"):
        raise AppError("mode 只能是 auto / gpu / cpu", 400, "INVALID_MODE")
    mirror = str(body.get("mirror") or "auto").strip().lower() or "auto"
    force = bool(body.get("force"))
    if _env_task_busy():
        raise AppError("已有环境任务在运行，请稍候", 409, "ENV_TASK_BUSY")
    script = config.ROOT / "scripts" / "bootstrap.py"
    if not script.is_file():
        raise AppError("缺少 scripts/bootstrap.py，无法补装运行环境", 500, "NO_BOOTSTRAP")
    if target == "full" and mode in ("auto", "gpu"):
        gpu = hardware.device_info(force_gpu=True).get("gpu") or {}
        can_gpu = _can_install_gpu(gpu)
        if mode == "gpu" and not can_gpu:
            # 明确要求 GPU 但本机不可用：不直接报错，交回 bootstrap 按 CPU 回退（与安装页一致）
            pass

    _ENV_INSTALL.update(running=True, target=target, error="", result="", started_at=time.time(),
                        done_at=0.0, step="正在启动补装任务", detail="", percent=0.0, logs=[])
    # 清掉上次的进度文件，避免前端先读到旧状态
    try:
        _repair_status_file().unlink(missing_ok=True)
    except OSError:
        pass

    def _run() -> None:
        try:
            import subprocess

            cmd = [sys.executable, str(script), "--repair", "--repair-target", target,
                   "--mode", mode, "--mirror", mirror, "--no-open"]
            if force:
                cmd.append("--force")
            p = subprocess.run(cmd, cwd=str(config.ROOT), capture_output=True, text=True,
                               timeout=3600, encoding="utf-8", errors="replace", **proc.no_window_kwargs())
            ok = p.returncode == 0
            hardware.invalidate_cache()
            _ENV_INSTALL.update(running=False, done_at=time.time(),
                                result="ok" if ok else "failed",
                                error="" if ok else ((p.stderr or p.stdout or "")[-300:] or "补装失败"))
            if not ok:
                prog = _read_repair_status()
                if prog.get("error"):
                    _ENV_INSTALL["error"] = str(prog.get("error"))[:300]
        except Exception as exc:  # noqa: BLE001
            _ENV_INSTALL.update(running=False, done_at=time.time(), result="failed",
                                error=str(exc)[:300])

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "started": True, "target": target, "mode": mode, "mirror": mirror}


@router.get("/environment/gpu-package")
def get_gpu_package_state() -> dict:
    """查询「离线导入 GPU 安装包」任务进度（bootstrap.py --install-gpu-package 写入 gpu-package-status.json）。"""
    prog = _read_gpu_pkg_status()
    return {
        "ok": True,
        **_GPU_PKG,
        "progress": {
            "status": prog.get("status", ""),
            "percent": prog.get("percent", 0),
            "step": prog.get("step", ""),
            "detail": prog.get("detail", ""),
            "error": prog.get("error", ""),
            "logs": (prog.get("logs") or [])[-20:],
        },
    }


@router.post("/environment/gpu-package")
def start_gpu_package_install(body: Optional[Dict[str, Any]] = None) -> dict:
    """离线导入 GPU 安装包（含 torch/torchvision cu121 与 PyG 三件套的 cp310 wheel 的 zip 或目录）。

    body: {path: 'D:/xxx/gpu-package-cu121-cp310.zip'}
    后台线程调用 `scripts/bootstrap.py --install-gpu-package <path>`，进度写入
    data/bootstrap/gpu-package-status.json。完全离线安装，不访问网络。
    """
    from pathlib import Path

    body = body or {}
    raw = str(body.get("path") or "").strip().strip('"')
    if not raw:
        raise AppError("请先选择或填写 GPU 安装包（.zip 或 wheel 目录）路径", 400, "NO_SOURCE")
    src = Path(raw).expanduser()
    if not src.exists():
        raise AppError(f"找不到 GPU 安装包：{src}", 400, "SOURCE_NOT_FOUND")
    if not (src.is_file() or src.is_dir()):
        raise AppError(f"不是有效的文件或目录：{src}", 400, "SOURCE_NOT_FILE")
    if _env_task_busy():
        raise AppError("已有环境任务在运行，请稍候", 409, "ENV_TASK_BUSY")
    # 模型正在运行/加载时替换 torch 会让 worker 与新库不匹配，先要求卸载
    try:
        loaded = _mgr().loaded_keys()
        if not loaded:
            st_models = _mgr().status_list()
            loaded = [m.get("key") for m in st_models if m.get("state") == "loading"]
    except Exception:  # noqa: BLE001
        loaded = []
    if loaded:
        raise AppError("有模型正在运行或加载中（" + "、".join(str(x) for x in loaded) +
                       "），请先在「模型管理」卸载后再导入 GPU 安装包", 409, "MODELS_RUNNING")
    script = config.ROOT / "scripts" / "bootstrap.py"
    if not script.is_file():
        raise AppError("缺少 scripts/bootstrap.py，无法导入 GPU 安装包", 500, "NO_BOOTSTRAP")
    _GPU_PKG.update(running=True, path=str(src), error="", result="", started_at=time.time(),
                    done_at=0.0, step="正在启动 GPU 安装包导入", detail="", percent=0.0, logs=[])
    try:
        _gpu_pkg_status_file().unlink(missing_ok=True)
    except OSError:
        pass

    def _run() -> None:
        try:
            import subprocess

            cmd = [sys.executable, str(script), "--install-gpu-package", str(src)]
            p = subprocess.run(cmd, cwd=str(config.ROOT), capture_output=True, text=True,
                               timeout=3600, encoding="utf-8", errors="replace", **proc.no_window_kwargs())
            ok = p.returncode == 0
            hardware.invalidate_cache()
            prog = _read_gpu_pkg_status()
            pstatus = str(prog.get("status") or "")
            if ok:
                _GPU_PKG.update(running=False, done_at=time.time(), result="ok", error="")
                event_log.log_event("info", "admin", f"离线导入 GPU 安装包完成：{src}")
            elif pstatus == "cancelled":
                _GPU_PKG.update(running=False, done_at=time.time(), result="cancelled", error="")
                event_log.log_event("info", "admin", f"已取消安装 GPU 安装包：{src}")
            else:
                err = str(prog.get("error") or "").strip()
                if not err:
                    err = ((p.stderr or p.stdout or "")[-300:] or "导入失败").strip()
                err = err[:300]
                _GPU_PKG.update(running=False, done_at=time.time(), result="failed", error=err)
                event_log.log_event("error", "admin", f"离线导入 GPU 安装包失败：{err[:160]}")
        except Exception as exc:  # noqa: BLE001
            _GPU_PKG.update(running=False, done_at=time.time(), result="failed",
                            error=str(exc)[:300])

    threading.Thread(target=_run, daemon=True).start()
    return {"ok": True, "started": True, "path": str(src)}


@router.post("/environment/gpu-package/cancel")
def cancel_gpu_package_install() -> dict:
    """请求取消正在进行的 GPU 安装包导入（通过 cancel.flag 通知子进程退出）。"""
    if not _GPU_PKG.get("running"):
        return {"ok": True, "cancelled": False, "running": False}
    try:
        (config.data_dir() / "bootstrap").mkdir(parents=True, exist_ok=True)
        (config.data_dir() / "bootstrap" / "cancel.flag").write_text("cancel", encoding="utf-8")
    except OSError:
        pass
    return {"ok": True, "cancelled": True, "running": True}
