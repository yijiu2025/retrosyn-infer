"""本机管理后台 API（/admin/api/*）。

访问校验见 `app.api.deps.admin_guard`：必须凭管理密码登录（会话令牌）访问。
"""
from __future__ import annotations

import json
import os
import shutil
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
    chem_toolkit,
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
    torch_probe,
)

router = APIRouter(prefix="/admin/api", tags=["admin"], dependencies=[Depends(admin_guard)])

# 进程实际监听地址（导入时快照）：修改 HOST/PORT 需重启才真正生效，
# 避免「已保存未重启」时概览/接口文档误报当前可用地址。
_PROCESS_LISTEN_HOST = config.gateway_host()
_PROCESS_LISTEN_PORT = config.gateway_port()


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
            out["keys_count"] = store.count_users()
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
    if not store.count_users():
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
    # 万级 Key 场景：只取前 8 个 Key 明细 + 全量聚合统计，不再加载全部用户对象
    users_page = store.query_users(page=1, page_size=8, sort="oldest")
    users_stats = users_page["stats"]
    try:
        queue = job_manager.jobs.queue_snapshot()
    except Exception:  # noqa: BLE001
        queue = {"queued": 0, "running": 0}
    rec = hardware.recommendations(state_by_key={s.spec.key: s.state for s in mgr.slots.values()})
    net = runtime_info.access_urls(_PROCESS_LISTEN_PORT, _PROCESS_LISTEN_HOST)

    return {
        "ok": True,
        "service": {
            "name": "retrosyn-infer",
            "version": config.VERSION,
            "protocol_version": config.PROTOCOL_VERSION,
            "host": _PROCESS_LISTEN_HOST,
            "port": _PROCESS_LISTEN_PORT,
            "base_url": _base_url(request),
            "access_urls": net["urls"],
            "lan_urls": net["lan_urls"],
            "listen_host": net["listen_host"],
            "lan_enabled": net["lan_enabled"],
            "started_at": getattr(mgr, "_gateway_started_at", None),
            "auth_required": bool(runtime_config.get("api_key_required")),
            "admin_token_required": admin_auth.password_configured(),
            "key_credit_enabled": bool(runtime_config.get("key_credit_enabled")),
            "key_credit_cost": int(runtime_config.get("key_credit_cost") or 0),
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
        "provider": {
            k: provider.get(k)
            for k in ("status", "message", "online", "accepting", "enabled", "node_name", "busy", "busy_state", "accepting_reason")
        },
        "queue": queue,
        "access": {
            "users": int(users_stats.get("total") or 0),
            "active_users": int(users_stats.get("active") or 0),
            "today_requests": int(users_stats.get("today_requests") or 0),
            "keys": [
                {"id": u["id"], "name": u["name"], "hint": u["keyHint"], "role": u["role"], "disabled": u["disabled"], "today": u["todayCount"], "credits": int(u.get("credits") or 0)}
                for u in users_page["users"]
            ],
            "total_credits": int(users_stats.get("total_credits") or 0),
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
    # 万级 Key 场景：不再加载全量用户；by_user 明细与全量计数来自聚合结果
    page_users = store.query_users(page=1, page_size=100, sort="last_used")["users"]
    user_by_id = {u["id"]: u for u in page_users}
    # 把用户用量条（含没有请求的 key，方便看配额占用）
    for row in data["by_user"]:
        uid = row.get("user_id")
        if uid and uid in user_by_id:
            u = user_by_id[uid]
            row["quota"] = u["quotaDaily"]
            row["today"] = u["todayCount"]
            row["hint"] = u["keyHint"]
            row["disabled"] = u["disabled"]
    period_count_by_user = {r.get("user_id"): r["count"] for r in data["by_user"] if r.get("user_id")}
    # Key 维度使用次数（最多返回 100 个，按今日用量优先；全量请到 Key 管理搜索）
    by_key = [
        {
            "id": u["id"],
            "name": u["name"],
            "hint": u["keyHint"],
            "disabled": u["disabled"],
            "quota_daily": u["quotaDaily"],
            "period_count": period_count_by_user.get(u["id"], 0),
            "today_count": u["todayCount"],
            "total_count": u["totalCount"],
            "total_done": u["totalDone"],
            "last_used_at": u["lastUsedAt"],
        }
        for u in page_users
    ]
    return {"ok": True, **data, "by_key": by_key, "by_key_total": store.count_users(), "users": [{**u} for u in page_users]}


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


@router.post("/models/import/check")
def check_model_import(body: Optional[Dict[str, Any]] = None) -> dict:
    """同步预检模型 zip 导入（只读，不启动解压）。

    body: {path: 'D:/xxx/retrochimera_uspto50k.zip', key?: 'uspto50k'|'auto', force?: bool}
    校验 zip 结构/解压炸弹/官方 MD5（固定严格校验）/磁盘余量/models.json 与子模型文件齐全；
    目标模型已安装且 force=False 时返回 ok=False + code=ALREADY_INSTALLED（附 label/target），
    供前端弹覆盖确认窗；若目标模型正在运行或加载中，返回 ok=False（需先卸载）。
    strict_md5 字段仅为兼容旧前端保留，服务端始终按严格校验执行。
    """
    payload = body or {}
    raw = str(payload.get("path") or "").strip().strip('"')
    if not raw:
        raise AppError("请先选择或填写模型压缩包（.zip）路径", 400, "NO_SOURCE")
    key = str(payload.get("key") or "auto")
    force = bool(payload.get("force"))
    strict_md5 = True
    res = model_import.check(raw, key, force, strict_md5)
    loaded = _models_in_use_keys()
    problems: List[str] = list(res.get("problems") or [])
    checks: List[Dict[str, Any]] = list(res.get("checks") or [])
    if res.get("ok") and loaded and str(res.get("key") or "") in loaded:
        checks.append({"name": "模型状态", "ok": False,
                       "detail": "目标模型 " + str(res.get("key")) + " 正在运行或加载中"})
        problems.append("目标模型 " + str(res.get("key")) + " 正在运行或加载中，请先在「模型管理」卸载后再覆盖导入")
    elif res.get("ok"):
        checks.append({"name": "模型状态", "ok": True,
                       "detail": "目标模型未在运行" if res.get("key") not in loaded else "有其它模型在运行（不影响导入）"})
    if res.get("already_running"):
        checks.append({"name": "导入任务", "ok": False, "detail": "已有模型导入任务正在运行"})
    ok = bool(res.get("ok")) and not problems and not res.get("already_running")
    return {
        "ok": ok,
        "ok_import": ok,
        "source": str(res.get("source") or raw),
        "key": res.get("key", ""),
        "label": res.get("label", ""),
        "dirname": res.get("dirname", ""),
        "kind": res.get("kind", ""),
        "target": res.get("target", ""),
        "zip_bytes": res.get("zip_bytes", 0),
        "bytes_total": res.get("bytes_total", 0),
        "files_total": res.get("files_total", 0),
        "installed": bool(res.get("installed")),
        "force": bool(res.get("force")),
        "strict_md5": True,
        "md5": res.get("md5") or {},
        "classes": res.get("classes") or {},
        "checks": checks,
        "problems": problems,
        "warnings": list(res.get("warnings") or []),
        "code": res.get("code", ""),
        "status": res.get("status", 200),
    }


@router.post("/models/import")
def start_model_import(body: Optional[Dict[str, Any]] = None) -> dict:
    """从本机 zip 压缩包导入模型权重。

    body: {path: 'D:/xxx/retrochimera_uspto50k.zip', key?: 'uspto50k'|'auto', force?: bool}
    校验通过后启动后台解压线程（校验官方 MD5 → 解到临时目录 → 校验权重 → 原子替换正式目录）。
    目标已安装时必须显式传 force=True（前端覆盖确认窗二次确认后才会传）。
    strict_md5 字段仅为兼容旧前端保留，服务端始终按严格校验执行。
    """
    payload = body or {}
    try:
        st = model_import.start(
            str(payload.get("path") or ""),
            str(payload.get("key") or "auto"),
            bool(payload.get("force")),
            True,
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
        "lazy_models": access_policy.lazy_models(),
        "lazy_load": access_policy.lazy_enabled(),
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
    "lazy_load": {"label": "懒加载", "desc": "开启后：请求未启动但已安装且硬件可运行的模型时，入队后自动加载再执行；关闭后：请求未启动模型直接报错，且空闲卸载同步关闭", "group": "model", "type": "bool"},
    "max_resident": {"label": "最大常驻逆合成模型数", "desc": "默认 3（三个逆合成模型可同时常驻，独立正向进程不占名额）；四模型同时驻留仍需内存/显存足够", "group": "model", "type": "int", "min": 1, "max": 5},
    "idle_unload_s": {"label": "空闲卸载（秒）", "desc": "0 = 不自动卸载；开启后最小 60 秒（推荐 5 分钟起）；设为大于 0 会自动开启懒加载（卸载后由下次请求自动拉回，默认模型同样适用）", "group": "model", "type": "int", "min": 0, "max": 86400},
    "memory_guard": {"label": "严格内存守卫", "desc": "加载前预判内存与显存；关闭时仍按裸峰值硬拦，仅不额外预留安全余量", "group": "model", "type": "bool"},
    "local_models": {"label": "本机可调用模型", "desc": "允许本地调用方使用的模型（空=按设备硬件自动推荐）；不可切换模型时以此为准", "group": "model", "type": "multi"},
    "allow_model_switch": {"label": "允许调用方按参数选择模型", "desc": "默认开启：可在 GET /v1/models/available 返回的可用模型间用 model 参数选择（已启动模型，以及懒加载开启时支持懒加载的模型）；加载/卸载仍仅限后台", "group": "model", "type": "bool"},
    "api_key_required": {"label": "强制 API Key 访问", "desc": "默认开启：本地直连 /v1 请求必须携带有效 API Key；关闭后仅本机可匿名调用。共享算力节点使用自签发节点令牌，不需要 API Key", "group": "auth", "type": "bool"},
    "key_credit_enabled": {"label": "启用 Key 积分", "desc": "总开关，默认关闭。开启后仅「已开启积分限制」的本地 Key 按余额计费，余额为 0 时拒绝调用；未开启积分限制的 Key 视为不限额账户，不受积分约束。云端账号积分不计入、不互通，设备令牌/本机匿名/调试/社区任务不计费", "group": "auth", "type": "bool"},
    "key_credit_cost": {"label": "Key 单次调用扣分", "desc": "开启「Key 积分」后，每次成功调用扣除的积分（整数，0 = 不扣分但余额为 0 仍拒绝调用）", "group": "auth", "type": "int", "min": 0, "max": 100000},
    "node_name": {"label": "节点名称", "desc": "由系统统一分配（主机名），不支持自定义", "group": "provider", "type": "str", "readonly": True},
    "provider_enabled": {"label": "启用共享算力", "desc": "默认开启：未登录时自动申请匿名节点凭证（只提供算力，不归属账号、不计积分），登录云端账号后自动换发账号节点凭证（贡献与积分计入账号）；开启后向后台轮询领取任务并上报运行中的模型（不影响本地 API）", "group": "provider", "type": "bool"},
    "provider_server": {"label": "后台服务器地址", "desc": "后台根地址（不含 /api）；登录云端账号时自动跟随云端地址", "group": "provider", "type": "str"},
    "provider_token": {"label": "Provider Token", "desc": "由云端登录流程自动签发（nsk_ 节点令牌），界面不展示、不可手动填写", "group": "provider", "type": "secret", "internal": True},
    "provider_idle_only": {"label": "仅空闲时接单", "desc": "本地有作业或模型加载中时不领取社区任务", "group": "provider", "type": "bool"},
    "provider_models": {"label": "注册上报的模型", "desc": "向共享服务端注册的模型（空 = 按硬件推荐自动注册）；上报「运行中」与「支持懒加载」的模型，服务端据此调度", "group": "provider", "type": "multi"},
    "provider_max_concurrency": {"label": "社区任务并发上限", "desc": "同时执行的社区任务数（1 ~ 2，防止一次接太多任务占着不执行）", "group": "provider", "type": "int", "min": 1, "max": 2},
    "provider_max_queue": {"label": "社区任务排队缓冲", "desc": "已领取但尚未开始的社区任务缓冲数（0 ~ 8，0=执行槽满即暂停接单；繁忙度会随之上报云端，调度更均衡）", "group": "provider", "type": "int", "min": 0, "max": 8},
    # 关于页「自动下载更新」：默认关闭；仅执行自动下载/替换（仍会校验 sha256、失败回滚），不强制重启
    "auto_update": {"label": "自动下载更新", "desc": "开启后后台定时检查发现新版本时自动下载并替换文件（仍会校验 sha256、失败自动回滚）；默认关闭", "group": "system", "type": "bool"},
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
        if key == "idle_unload_s" and 0 < n < runtime_config.IDLE_UNLOAD_MIN_S:
            raise AppError(
                f"空闲卸载开启后最小 {runtime_config.IDLE_UNLOAD_MIN_S} 秒（关闭请填 0）",
                400,
                "INVALID_SETTING",
            )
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
    # node_name 由系统统一分配：兼容旧版本前端仍会提交该字段，直接忽略而不是报未知配置项
    ignored_node_name = "node_name" in payload
    payload = {k: v for k, v in payload.items() if k != "node_name"}
    unknown = [k for k in payload if k not in runtime_config.EDITABLE]
    if unknown:
        raise AppError("包含未知配置项：" + ", ".join(unknown), 400, "INVALID_SETTING")
    normalized: Dict[str, Any] = {}
    ignored_token = "provider_token" in payload
    for key, value in payload.items():
        if key == "provider_token":
            continue  # 节点令牌只能由登录流程自动签发（顶部/云端登录），任何手动提交一律忽略
        if key == "node_name":
            continue  # 节点名称由系统统一分配（主机名），不接受自定义
        if key == "provider_max_concurrency":
            # 并发上限统一封顶：即使绕过前端提交更大值也收敛到硬上限（而不是报错）
            try:
                raw_n = int(value)
            except (TypeError, ValueError) as exc:
                raise AppError("社区任务并发上限 必须是整数", 400, "INVALID_SETTING") from exc
            normalized[key] = max(1, min(runtime_config.PROVIDER_MAX_CONCURRENCY_CAP, raw_n))
            continue
        if key == "provider_max_queue":
            try:
                raw_q = int(value)
            except (TypeError, ValueError) as exc:
                raise AppError("社区任务排队缓冲 必须是整数", 400, "INVALID_SETTING") from exc
            normalized[key] = max(0, min(runtime_config.PROVIDER_MAX_QUEUE_CAP, raw_q))
            continue
        normalized[key] = _validate_setting(key, value)

    cloud = cloud_sync.status(sync=False)
    prev_values = {
        "lazy_load": bool(runtime_config.get("lazy_load")),
        "idle_unload_s": int(runtime_config.get("idle_unload_s") or 0),
    }
    if "provider_server" in normalized and cloud.get("logged_in") and cloud.get("provider_server_follow", True):
        if normalized["provider_server"] != cloud.get("server"):
            raise AppError(
                "已登录云端账号时，后台地址由云端地址自动跟随；请先关闭「跟随云端地址」或恢复自动获取",
                400,
                "SERVER_FOLLOW_CONFLICT",
            )

    old_enabled = bool(runtime_config.get("provider_enabled"))
    changed: List[str] = []
    removed_provider_token = ignored_token

    # 空闲卸载与懒加载强绑定（入口先归一，避免依赖写入顺序）：
    # - idle_unload_s > 0 → 强制 lazy_load=True
    # - lazy_load=False → 强制 idle_unload_s=0
    if "idle_unload_s" in normalized and int(normalized["idle_unload_s"] or 0) > 0:
        normalized["lazy_load"] = True
    if "lazy_load" in normalized and not normalized["lazy_load"]:
        normalized["idle_unload_s"] = 0

    for key, value in normalized.items():
        old = runtime_config.get(key)
        new = runtime_config.set(key, value)
        if old != new and key not in changed:
            changed.append(key)
    # 联动项即使未显式提交也记录到 changed，便于前端提示与事件日志
    for linked in ("lazy_load", "idle_unload_s"):
        if linked not in changed and runtime_config.get(linked) != prev_values.get(linked):
            changed.append(linked)
    if removed_provider_token:
        event_log.log_event("warn", "admin", "已忽略手动提交的 Provider Token（节点令牌只能由云端登录流程自动签发）")
    if ignored_node_name:
        event_log.log_event("info", "admin", "节点名称由系统统一分配（主机名），已忽略自定义提交")
    if changed:
        event_log.log_event("info", "admin", "修改配置：" + ", ".join(changed))

    new_enabled = bool(runtime_config.get("provider_enabled"))
    if cloud.get("logged_in"):
        # 登录即自动签发：设置保存后确保节点 ID/令牌已就绪（无 ID 时补签，不要求开启共享）
        try:
            cloud_sync.ensure_signed_in_node()
        except Exception:  # noqa: BLE001
            pass
    if old_enabled and not new_enabled:
        # 关闭共享算力：服务端开关、在途任务、节点令牌全部对称关闭
        cloud_sync.disable_node_sharing()
    elif any(k.startswith("provider_") or k == "node_name" for k in changed):
        if cloud.get("logged_in") and new_enabled and cloud.get("provider_server_follow", True):
            cloud_sync._sync_provider_server(cloud.get("server") or cloud_sync.server())
        if not cloud.get("logged_in") and new_enabled and cloud.get("provider_server_follow", True):
            cloud_sync._sync_provider_server(cloud.get("server") or cloud_sync.server())

        def _reconnect_and_bind() -> None:
            # 未登录也能共享算力：开启且无节点令牌时自动申请匿名算力令牌
            # （只提供算力，不归属任何用户、不计积分、不产生具体用户记录）
            if not cloud_sync.status(sync=False).get("logged_in") and new_enabled and not str(runtime_config.get("provider_token") or "").strip():
                cloud_sync.ensure_anonymous_node_token()
            # 已登录且开启共享：节点令牌由登录流程自动签发/续绑，贡献与积分计入当前账号
            if cloud_sync.status(sync=False).get("logged_in") and runtime_config.get("provider_enabled"):
                cloud_sync.ensure_node_token()
            provider_agent.agent.reconnect()

        threading.Thread(target=_reconnect_and_bind, daemon=True).start()
    return {"ok": True, "changed": changed, "settings": runtime_config.public_settings()}


@router.get("/settings/boot")
def get_boot_settings() -> dict:
    """单文件夹便携版启动配置：所有用户设置都可在 Web 修改，无需编辑 .env。"""
    # 非阻塞读取：云端地址过期时由后台线程刷新，不让外网慢/断网拖住设置页
    ep = endpoint_discovery.snapshot()
    values = boot_config.public_values()
    host_meta = values.get("HOST")
    port_meta = values.get("PORT")
    saved_host = host_meta.get("value") if isinstance(host_meta, dict) else host_meta
    saved_port = port_meta.get("value") if isinstance(port_meta, dict) else port_meta
    net = runtime_info.access_urls(saved_port or config.gateway_port(), saved_host or config.gateway_host())
    net["running_host"] = _PROCESS_LISTEN_HOST
    net["running_port"] = _PROCESS_LISTEN_PORT
    return {
        "ok": True,
        "values": values,
        "network": net,
        "runtime": runtime_config.public_settings(),
        "schema": _SCHEMA_META,
        "model_keys": catalog.reverse_keys() + [catalog.FORWARD_MODEL.key],
        "endpoint": {
            # 界面不展示服务器地址：只给主机名与「是否自动获取」状态
            "host": cloud_sync.public_host(),
            "source": "auto" if bool(ep.get("source")) else "local_cache",
            "updated_at": ep.get("updated_at") or "",
            "ok": bool(ep.get("ok")),
        },
        "platform": runtime_info.platform_info(),
        "hostname": runtime_info.hostname(),
        "db_name": store.db_path().name,
        "launcher_managed": os.environ.get("RETROSIN_LAUNCHER") == "1",
        "autostart": _autostart_status(),
        "version": config.VERSION,
    }


def _autostart_status() -> Optional[Dict[str, Any]]:
    """开机自启注册状态；模块异常时返回 None（设置页不展示状态块）。"""
    try:
        from app.services import autostart

        return autostart.status()
    except Exception:  # noqa: BLE001
        return None


@router.put("/settings/boot")
def put_boot_settings(body: Dict[str, Any]) -> dict:
    out = boot_config.set_values(body or {})
    if "AUTOSTART" in out.get("changed", []):
        # 开关变化立即注册 / 取消注册；失败不回滚配置（界面上以错误提示呈现，可重试保存）
        try:
            from app.services import autostart

            out["autostart"] = autostart.sync_from_config()
        except AppError as exc:
            out["autostart"] = {"ok": False, "error": exc.message}
        except Exception as exc:  # noqa: BLE001
            out["autostart"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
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
    """异常自动上报与匿名存在上报：固定常开，不接受关闭配置（请求体一律忽略）。"""
    from app.services import diagnostics

    _ = body or {}
    return {"ok": True, **diagnostics.status()}


@router.post("/feedback/report")
def post_feedback_report(body: Dict[str, Any]) -> dict:
    from app.services import diagnostics

    payload = body or {}
    message = str(payload.get("message") or "").strip()
    if not message:
        raise AppError("请填写问题描述", 400, "EMPTY_FEEDBACK")
    if len(message) > 2000:
        raise AppError("问题描述过长（上限 2000 字）", 400, "FEEDBACK_TOO_LONG")
    # 手动反馈与自动异常上报表分离：不受自动上报开关限制，也不参与自动指纹节流
    out = diagnostics.report_feedback(message, extras={"source": "web"})
    flushed = diagnostics.flush_pending() if out.get("sent") else {"sent": 0, "pending": diagnostics.pending_count()}
    return {"ok": True, **out, "flushed": flushed, **diagnostics.status()}


# ---------------------------------------------------------------------------
# provider（共享算力）
# ---------------------------------------------------------------------------
@router.get("/provider")
def get_provider() -> dict:
    snap = provider_agent.agent.snapshot()
    cloud = cloud_sync.status(sync=False)
    # 界面不展示后台服务器地址：server / cloud_server 统一为云端主机名（来自固定公开配置，不含路径与端口）
    host = cloud_sync.public_host()
    payload = {
        "ok": True,
        **snap,
        "provider_models_config": list(runtime_config.get("provider_models") or []),
        "model_keys": catalog.reverse_keys() + [catalog.FORWARD_MODEL.key],
        "server_follows_cloud": bool(cloud.get("provider_server_follow", True)),
        "cloud_server": host,
        "cloud_logged_in": bool(cloud.get("logged_in")),
        # 不返回令牌掩码/是否已设置：节点令牌属于内部凭据，界面只展示绑定状态
        "provider_bound": bool(cloud.get("provider_bound")),
        "provider_anonymous": bool(cloud.get("provider_anonymous")),
        "provider_bound_mode": str(cloud.get("provider_bound_mode") or "none"),
    }
    payload["server"] = host
    payload["last_error"] = provider_agent.scrub_hosts(payload.get("last_error") or "")
    payload["message"] = provider_agent.scrub_hosts(payload.get("message") or "")
    recent = []
    for r in payload.get("recent") or []:
        item = dict(r)
        item["message"] = provider_agent.scrub_hosts(str(item.get("message") or ""))
        recent.append(item)
    payload["recent"] = recent
    return payload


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
            client=str(data.get("client") or ""),
        )
    except ValueError as exc:
        event_log.log_event("warn", "cloud", f"云端登录失败（服务器地址无效）：{exc}")
        raise AppError(str(exc), 400, "INVALID_SERVER") from exc
    except RuntimeError as exc:
        event_log.log_event("warn", "cloud", f"云端登录失败：{exc}")
        raise AppError(str(exc), 401, "CLOUD_LOGIN_FAILED") from exc
    except Exception as exc:
        event_log.log_event("error", "cloud", f"云端登录异常：{type(exc).__name__}: {exc}")
        raise


@router.post("/cloud/sync")
def cloud_sync_now() -> dict:
    return cloud_sync.sync_now()


@router.post("/cloud/node/bind")
def cloud_bind_node() -> dict:
    """重新绑定/修复本机节点：已登录签发账号托管令牌；未登录签发匿名算力令牌（不归属、不计积分）。"""
    if not cloud_sync.status(sync=False).get("logged_in"):
        res = cloud_sync.ensure_anonymous_node_token(force=True)
        return {"ok": bool(res.get("ok")), **res}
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
# chem（管理页内联结构式渲染：模型调试页的路线可视化）
# ---------------------------------------------------------------------------
@router.post("/chem/depict")
def admin_chem_depict(body: Optional[Dict[str, Any]] = None) -> dict:
    """批量把 SMILES 渲染成内联 SVG，供调试页展示结构式路线（结果带短缓存）。"""
    data = body or {}
    raw = data.get("smiles")
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, list):
        items = [x for x in raw if isinstance(x, str)]
    else:
        items = []
    try:
        width = int(data.get("width") or 360)
        height = int(data.get("height") or 280)
    except (TypeError, ValueError):
        width, height = 360, 280
    width = max(160, min(900, width))
    height = max(120, min(700, height))
    images: Dict[str, Any] = {}
    for smiles in items[:80]:
        key = smiles.strip()
        if not key or key in images:
            continue
        images[key] = chem_toolkit.capture_route_svg(key, width, height)
    return {"ok": True, "images": images, "count": len(images)}


# ---------------------------------------------------------------------------
# debug（模型调试页：运行状况 + 直接调用模型测试）
# ---------------------------------------------------------------------------
_DEBUG_USER = {"id": None, "name": "debug", "role": "admin", "source": "admin"}


def _debug_model_rows(mgr: Any) -> List[Dict[str, Any]]:
    """模型池状态 + 实时 worker 健康探测（不阻塞在慢 worker 上，timeout 0.8s）。"""
    rows: List[Dict[str, Any]] = []
    for item in mgr.status_list():
        try:
            healthy = bool(mgr.worker_healthy(item["key"]))
        except Exception:  # noqa: BLE001
            healthy = False
        rows.append({**item, "worker_healthy": healthy})
    return rows


@router.get("/debug/status")
def debug_status() -> dict:
    """调试页运行状况：服务信息、模型池（含 worker 健康）、队列、硬件、共享算力、最近错误与关键配置。"""
    mgr = _mgr()
    counts = mgr.loaded_count()
    now = time.time()
    started_at = getattr(mgr, "_gateway_started_at", None)
    try:
        queue = job_manager.jobs.queue_snapshot()
    except Exception:  # noqa: BLE001
        queue = {"queued": 0, "running": 0, "pending_by_model": {}, "running_by_model": {}}
    provider = provider_agent.agent.snapshot()
    states = {s.spec.key: s.state for s in mgr.slots.values()}
    states[catalog.FORWARD_MODEL.key] = mgr.forward_public().get("state", "idle")
    try:
        rec = hardware.recommendations(state_by_key=states)
        hw = rec.get("device") or {}
        runnable = rec.get("runnable_models") or []
    except Exception:  # noqa: BLE001
        hw, runnable = {}, []
    try:
        recent_errors = [
            {"ts": e.get("ts"), "level": e.get("level"), "source": e.get("source"), "message": e.get("message")}
            for e in store.list_events(limit=20, level="error")
        ]
    except Exception:  # noqa: BLE001
        recent_errors = []
    settings = runtime_config.public_settings()

    return {
        "ok": True,
        "service": {
            "name": "retrosyn-infer",
            "version": config.VERSION,
            "protocol_version": config.PROTOCOL_VERSION,
            "started_at": started_at,
            "uptime_s": round(max(0.0, now - started_at), 1) if started_at else 0.0,
            "auth_required": bool(settings.get("api_key_required")),
            "admin_token_required": admin_auth.password_configured(),
        },
        "models": _debug_model_rows(mgr),
        "forward": mgr.forward_public(),
        "model_counts": counts,
        "default_model": mgr.default_model(),
        "available_models": access_policy.local_models(),
        "lazy_models": access_policy.lazy_models(),
        "callable_models": access_policy.callable_models(),
        "assigned_model": access_policy.assigned_model(),
        "allow_model_switch": access_policy.allow_switch(),
        "runnable_models": runnable,
        "queue": queue,
        "hardware": {
            "cpu": hw.get("cpu") or {},
            "memory": hw.get("memory") or {},
            "gpu": hw.get("gpu"),
            "gpu_vram_total_gb": hw.get("gpu_vram_total_gb", 0.0),
            "gpu_vram_free_gb": hw.get("gpu_vram_free_gb", 0.0),
            "hostname": hw.get("hostname", ""),
        },
        "provider": {
            k: provider.get(k)
            for k in ("status", "message", "online", "accepting", "enabled", "node_name", "busy", "busy_state", "accepting_reason")
        },
        "recent_errors": recent_errors,
        "settings": {
            "lazy_load": bool(settings.get("lazy_load")),
            "idle_unload_s": int(settings.get("idle_unload_s") or 0),
            "max_resident": int(settings.get("max_resident") or 3),
            "memory_guard": bool(settings.get("memory_guard")),
            "allow_model_switch": bool(settings.get("allow_model_switch")),
            "api_key_required": bool(settings.get("api_key_required")),
            "default_model": mgr.default_model(),
        },
    }


@router.post("/debug/run")
def debug_run(body: Optional[Dict[str, Any]] = None) -> dict:
    """管理端直接调用任一模型做测试（同步返回，支持 predict / search / feasibility / forward）。

    与对外 `/v1/infer` 的差异：
    - 不走 API Key / 配额（管理后台已通过 admin_guard 鉴权），用量事件按用户 `debug`（source=admin）记录；
    - 不要求 ready：模型未启动时在这里直接同步加载（不受 lazy_load 配置开关影响），加载失败给出清晰错误；
    - 失败时返回结构化结果（不是抛错弹窗），方便调试页对照着看每一类错误。
    """
    from app.schemas.infer import MODES, infer_mode, normalize_params

    body = dict(body or {})
    mode = str(body.get("mode") or "").strip().lower()
    if mode not in MODES:
        mode = infer_mode(body)
    try:
        params, model, client_request_id = normalize_params(mode, body)
    except AppError as exc:
        return {"ok": False, "mode": mode, "error_code": exc.code, "error": exc.message,
                "status": exc.status_code, "elapsed_ms": 0.0, "result": None}
    mgr = _mgr()
    started = time.time()
    if mode in ("forward", "feasibility"):
        preferred = model or catalog.FORWARD_MODEL.key
        if preferred != catalog.FORWARD_MODEL.key:
            return {
                "ok": False, "mode": mode, "model": preferred,
                "error_code": "MODEL_KIND_MISMATCH",
                "error": f"mode={mode} 仅支持独立正向模型 {catalog.FORWARD_MODEL.key}，请切换到 forward_pistachio。",
                "status": 400, "elapsed_ms": round((time.time() - started) * 1000.0, 1), "result": None,
            }
        model_key = catalog.FORWARD_MODEL.key
    else:
        model_key = str(model or "").strip() or mgr.default_model()
        if model_key == catalog.FORWARD_MODEL.key:
            return {
                "ok": False, "mode": mode, "model": model_key, "error_code": "MODEL_KIND_MISMATCH",
                "error": f"{catalog.FORWARD_MODEL.key} 是独立正向模型，不支持逆合成 {mode}；请改用 forward / feasibility 模式，或换用逆合成模型。",
                "status": 400, "elapsed_ms": round((time.time() - started) * 1000.0, 1), "result": None,
            }
    if model_key not in mgr.slots:
        return {
            "ok": False, "mode": mode, "model": model_key, "error_code": "UNKNOWN_MODEL",
            "error": f"未知模型：{model_key}（可选：{', '.join(catalog.reverse_keys())} / {catalog.FORWARD_MODEL.key}）",
            "status": 400, "elapsed_ms": round((time.time() - started) * 1000.0, 1), "result": None,
        }
    slot = mgr.slots[model_key]
    if not catalog.is_installed(slot.spec):
        return {
            "ok": False, "mode": mode, "model": model_key, "error_code": "MODEL_UNAVAILABLE",
            "error": f"模型 {model_key} 未安装或模型目录不完整，请先到「安装模型」页安装权重。",
            "status": 503, "elapsed_ms": round((time.time() - started) * 1000.0, 1), "result": None,
        }
    # 调试模式直接同步加载（不走 lazy_load 开关）：长时间阻塞在本次 HTTP 请求里，
    # 前端对 /debug/run 使用了较大超时（600s）。
    if not mgr.is_ready(model_key):
        try:
            mgr.load(model_key, reason="debug")
        except AppError as exc:
            return {
                "ok": False, "mode": mode, "model": model_key, "error_code": exc.code,
                "error": f"模型加载失败：{exc.message}", "status": exc.status_code,
                "elapsed_ms": round((time.time() - started) * 1000.0, 1), "result": None,
                "load_seconds": round(float(slot.load_seconds or 0.0), 1),
            }
    if mode in ("forward", "feasibility"):
        try:
            mgr.ensure_forward_ready(model_key, timeout=180.0)
        except AppError as exc:
            return {
                "ok": False, "mode": mode, "model": catalog.FORWARD_MODEL.key, "error_code": exc.code,
                "error": f"正向模型加载失败：{exc.message}", "status": exc.status_code,
                "elapsed_ms": round((time.time() - started) * 1000.0, 1), "result": None,
            }
    # 入队并等待（source=admin 便于任务中心区分调试调用）
    wait_s = 10.0
    if mode == "search":
        try:
            wait_s = min(float(params.get("time_limit") or 120), 600.0) + 120.0
        except (TypeError, ValueError):
            wait_s = 240.0
    else:
        wait_s = 120.0
    try:
        job = job_manager.jobs.submit(
            mode, params, model=model_key, source="admin", user=_DEBUG_USER,
            client_request_id=client_request_id, wait=True,
        )
        job = job_manager.jobs.wait(job, timeout=wait_s)
    except AppError as exc:
        return {
            "ok": False, "mode": mode, "model": model_key, "error_code": exc.code,
            "error": exc.message, "status": exc.status_code,
            "elapsed_ms": round((time.time() - started) * 1000.0, 1), "result": None,
        }
    elapsed_ms = round((time.time() - started) * 1000.0, 1)
    load_seconds = round(float(slot.load_seconds or 0.0), 1)
    queue_ms = round(max(0.0, (job.started_at - job.created_at)) * 1000.0, 1) if job.started_at else 0.0
    call_ms = round(max(0.0, ((job.finished_at or time.time()) - (job.started_at or job.created_at))) * 1000.0, 1)
    if job.status != "done":
        if job.status in ("queued", "running"):
            job_manager.jobs.cancel(job.job_id)
        return {
            "ok": False, "mode": mode, "model": job.model, "job_id": job.job_id,
            "error_code": job.error_code or ("TIMEOUT" if job.status in ("queued", "running") else "JOB_FAILED"),
            "error": (f"请求超时（>{int(wait_s)}s），已取消作业" if job.status in ("queued", "running")
                      else (job.error or "执行失败")),
            "status": 504 if job.status in ("queued", "running") else (503 if job.status == "failed" else 400),
            "status_text": job.status,
            "elapsed_ms": elapsed_ms, "call_ms": call_ms, "queue_ms": queue_ms,
            "load_seconds": load_seconds, "result": None, "logs": job.logs[-10:],
        }
    result = job.result
    if mode == "predict":
        result_body: Any = {"model": job.model, "target": (result or {}).get("target", ""),
                            "reactions": (result or {}).get("reactions", []),
                            "results": (result or {}).get("results", [])}
    elif isinstance(result, dict):
        result_body = dict(result)
        result_body.setdefault("model", job.model)
    else:
        result_body = {"model": job.model, "result": result}
    slot_after = mgr.slots.get(job.model)
    return {
        "ok": True, "mode": mode, "model": job.model, "job_id": job.job_id,
        "elapsed_ms": elapsed_ms, "call_ms": call_ms, "queue_ms": queue_ms,
        "load_seconds": round(float(slot_after.load_seconds), 1) if slot_after else load_seconds,
        "result": result_body,
    }


# ---------------------------------------------------------------------------
# users（账号池 / API 密钥）
# ---------------------------------------------------------------------------
@router.get("/users")
def list_users(
    q: str = "",
    status: str = "all",
    credit: str = "all",
    sort: str = "newest",
    page: Optional[int] = None,
    page_size: Optional[int] = None,
) -> dict:
    meta = {
        "api_key_required": bool(runtime_config.get("api_key_required")),
        "key_credit_enabled": bool(runtime_config.get("key_credit_enabled")),
        "key_credit_cost": int(runtime_config.get("key_credit_cost") or 0),
        "auth_status": admin_auth.status(),
    }
    # 旧调用方（不带分页参数且无筛选）：保持返回全量 users，字段向后兼容
    if page is None and page_size is None and not q.strip() and status in ("", "all") and credit in ("", "all") and sort in ("", "newest"):
        users = store.list_users()
        stats = {
            "total": len(users),
            "active": sum(1 for u in users if not u["disabled"]),
            "disabled": sum(1 for u in users if u["disabled"]),
            "credit_limited": sum(1 for u in users if u.get("creditLimited")),
            "today_requests": sum(u["todayCount"] for u in users),
            "today_done": sum(u["todayDone"] for u in users),
            "total_requests": sum(u["totalCount"] for u in users),
            "total_credits": sum(int(u.get("credits") or 0) for u in users),
        }
        return {
            "ok": True,
            "users": users,
            "paged": False,
            "total": len(users),
            "page": 1,
            "page_size": len(users) or 10,
            "pages": 1,
            "stats": stats,
            **meta,
        }
    out = store.query_users(
        q=q,
        status=status,
        credit=credit,
        sort=sort,
        page=page if page is not None else 1,
        page_size=page_size if page_size is not None else 10,
    )
    return {"ok": True, "paged": True, **out, **meta}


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
    try:
        credits = max(0, min(100000000, int((body or {}).get("credits") or 0)))
    except (TypeError, ValueError):
        credits = 0
    credit_limited = bool((body or {}).get("credit_limited") or (body or {}).get("creditLimited"))
    if credits > 0 and not credit_limited:
        raise AppError("未开启积分限制的 Key 不能设置初始积分", 400, "CREDIT_LIMIT_DISABLED")
    try:
        user = store.create_user(name, role, quota, credits, credit_limited=credit_limited)
    except ValueError as exc:
        raise AppError(str(exc), 400, "CREDIT_LIMIT_DISABLED") from exc
    event_log.log_event("info", "admin", f"创建 API Key 用户：{name}（{user['keyHint']}，积分限制 {'开' if credit_limited else '关'}，初始积分 {credits}）")
    return {"ok": True, "user": user, "key": user["key"]}


@router.patch("/users/{user_id}")
def update_user(user_id: int, body: Dict[str, Any]) -> dict:
    fields: Dict[str, Any] = {}
    for key in ("name", "role", "quota_daily", "credit_limited", "disabled"):
        if key in (body or {}):
            fields[key] = body[key]
    if "quotaDaily" in (body or {}) and "quota_daily" not in fields:
        fields["quota_daily"] = body["quotaDaily"]
    if "creditLimited" in (body or {}) and "credit_limited" not in fields:
        fields["credit_limited"] = body["creditLimited"]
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


@router.post("/users/batch-credits")
def batch_topup_user_credits(body: Dict[str, Any]) -> dict:
    """一键充值：只给开启「积分限制」的 Key 各充值固定积分，跳过不限额账户。"""
    payload = body or {}
    try:
        amount = int(payload.get("amount"))
    except (TypeError, ValueError) as exc:
        raise AppError("积分数量必须是整数", 400, "INVALID_AMOUNT") from exc
    if amount <= 0 or amount > 100000000:
        raise AppError("单次充值积分须为 1 ~ 100000000 的整数", 400, "INVALID_AMOUNT")
    note = str(payload.get("note") or "").strip()[:200]
    try:
        out = store.batch_topup_credits(amount, operator="admin", note=note or "一键充值")
    except ValueError as exc:
        raise AppError(str(exc), 400, "INVALID_AMOUNT") from exc
    event_log.log_event(
        "info",
        "admin",
        f"一键充值 Key 积分：每个 +{amount}，成功 {len(out['charged'])} 个，跳过不限额 {len(out['skipped'])} 个",
    )
    return {"ok": True, **out, "count": len(out["charged"])}


@router.post("/users/{user_id}/credits")
def topup_user_credits(user_id: int, body: Dict[str, Any]) -> dict:
    """给本地 Key 充值积分（正数=充值/调增，负数=扣减/调降）。仅本地独立积分，不影响云端。"""
    payload = body or {}
    try:
        amount = int(payload.get("amount"))
    except (TypeError, ValueError) as exc:
        raise AppError("积分数量必须是整数", 400, "INVALID_AMOUNT") from exc
    if amount == 0:
        raise AppError("积分数量不能为 0", 400, "INVALID_AMOUNT")
    if abs(amount) > 100000000:
        raise AppError("单次积分调整不能超过 100000000", 400, "INVALID_AMOUNT")
    note = str(payload.get("note") or "").strip()[:200]
    user = store.get_user(user_id)
    if user is None:
        raise AppError("用户不存在", 404, "USER_NOT_FOUND")
    if amount > 0 and not user.get("creditLimited"):
        raise AppError("该 Key 未开启积分限制，不能充值；请先开启后再充值，避免影响不限额账户", 400, "CREDIT_LIMIT_DISABLED")
    updated = store.topup_credits(user_id, amount, operator="admin", note=note or ("管理后台充值" if amount > 0 else "管理后台扣减"))
    if updated is None:
        raise AppError("用户不存在", 404, "USER_NOT_FOUND")
    actual = int(updated["credits"] or 0) - int(user["credits"] or 0)
    event_log.log_event(
        "info",
        "admin",
        f"Key 积分{'充值' if actual > 0 else '扣减'}：{updated['name']} {actual:+d} → 余额 {updated['credits']}",
    )
    return {"ok": True, "user": updated, "credits": updated["credits"], "delta": actual}


@router.get("/users/{user_id}/credits")
def user_credit_ledger(user_id: int, limit: int = 100) -> dict:
    """查看某个 Key 的积分流水（按时间倒序）。"""
    user = store.get_user(user_id)
    if user is None:
        raise AppError("用户不存在", 404, "USER_NOT_FOUND")
    return {
        "ok": True,
        "user": {"id": user["id"], "name": user["name"], "credits": user["credits"]},
        "ledger": store.credit_ledger(user_id, limit=max(1, min(limit, 1000))),
    }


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
    access_users = store.query_users(page=1, page_size=2, sort="oldest")
    users = access_users["users"]
    users_total = int(access_users["stats"].get("total") or 0)
    available = access_policy.local_models()
    assigned = access_policy.assigned_model()
    rec = hardware.recommendations()
    # 界面不展示服务器地址：示例里的地址统一用占位符，复制时前端再替换成当前来源地址；
    # 响应字段名与结构保持不变，避免影响既有调用方。
    PH = "{base_url}"
    net = runtime_info.access_urls(_PROCESS_LISTEN_PORT, _PROCESS_LISTEN_HOST)
    return {
        "ok": True,
        "base_url": PH,
        "endpoint_url": PH,
        "v1_url": PH,
        "access_urls": net["urls"],
        "lan_urls": net["lan_urls"],
        "listen_host": net["listen_host"],
        "lan_enabled": net["lan_enabled"],
        "default_model": assigned,
        "models": available,
        "lazy_models": access_policy.lazy_models(),
        "lazy_load": access_policy.lazy_enabled(),
        "callable_models": access_policy.callable_models(),
        "assigned_model": assigned,
        "allow_model_switch": access_policy.allow_switch(),
        "recommended_primary": rec["recommended_primary"],
        "auth_required": bool(runtime_config.get("api_key_required")),
        "users": [{"name": u["name"], "hint": u["keyHint"], "role": u["role"]} for u in users],
        "users_total": users_total,
        "snippets": {
            "curl_infer": (
                f"curl -X POST {PH}/ \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"action": "infer", "mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\''
            ),
            "curl_predict": (
                f"curl -X POST {PH}/ \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"action": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}\''
            ),
            "curl_search": (
                f"curl -X POST {PH}/ \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"action": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\''
            ),
            "curl_search_cli": (
                f"curl -X POST {PH}/ \\\n"
                '  -H "Content-Type: application/json" \\\n'
                '  -H "Authorization: Bearer <你的API Key>" \\\n'
                '  -d \'{"action": "search", "preset": "fast", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\'\n'
                "# preset=fast 等价上游 CLI 默认；同进程复用已加载模型，默认零落盘\n"
                "# 可加 stop_on_first_solution / and_node_cost_fn_class / limit_iterations 等细粒度参数"
            ),
            "js_fetch": (
                "const API = '" + PH + "/';\n"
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
                f"API = '{PH}/'\n"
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

    info = self_update.check_info(force=force)
    info["has_backup"] = bool(self_update._latest_backup())
    info["residual_files"] = self_update._residual_files()
    return info


@router.get("/update/notify")
def update_notify() -> dict:
    """后台定时检查的最新结果（前端轮询用，不触发网络）：无需刷新页面即可发现新版本。"""
    from app.services import self_update

    st = self_update.check_state()
    return {"ok": True, "checked_at": st.get("checked_at", 0),
            "update_available": bool(st.get("update_available")),
            "latest": st.get("latest", ""), "force": bool(st.get("force")),
            "notes": st.get("notes", ""), "download_url": st.get("download_url", ""),
            "published_at": st.get("published_at", ""), "offline": bool(st.get("offline")),
            "current": str(config.VERSION)}


# ---------------------------------------------------------------------------
# about（关于页：版本、运行环境摘要、项目外链、更新相关状态）
# ---------------------------------------------------------------------------
#: 仅公网官方地址，界面不展示任何服务器 / 内网地址
ABOUT_LINKS = {
    "website": "https://yijiu2025.github.io/retrosyn-infer/",
    "docs": "https://yijiu2025.github.io/retrosyn-infer/guide/admin",
    "repository": "https://github.com/yijiu2025/retrosyn-infer",
    "releases": "https://github.com/yijiu2025/retrosyn-infer/releases",
    "issues": "https://github.com/yijiu2025/retrosyn-infer/issues",
}


@router.get("/about")
def about() -> dict:
    """关于页数据：版本与运行环境摘要、外链、更新检查与自动下载开关状态。

    不返回下载地址 / 镜像地址等服务端细节；更新详情仍走 /admin/api/update/check。
    """
    from app.services import self_update

    ep = endpoint_discovery.snapshot()
    release = ep.get("release") if isinstance(ep.get("release"), dict) else {}
    return {
        "ok": True,
        "version": config.VERSION,
        "protocol_version": config.PROTOCOL_VERSION,
        "platform": runtime_info.platform_info(),
        "hostname": runtime_info.hostname(),
        "launcher_managed": os.environ.get("RETROSIN_LAUNCHER") == "1",
        "auto_update": bool(runtime_config.get("auto_update")),
        "update": {
            "latest": str(release.get("version") or "").strip(),
            "published_at": str(release.get("published_at") or ""),
            "notes": str(release.get("notes") or ""),
            "channel": str(release.get("channel") or "stable"),
            "checked_at": int(self_update.check_state().get("checked_at") or 0),
        },
        "links": dict(ABOUT_LINKS),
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
    mod = torch_probe.torch_module_info()
    cuda = False
    cuda_probing = False
    if mod["installed"] and mod["variant"] == "gpu":
        # 永不阻塞：有缓存直接返回；否则后台子进程探测（torch import + CUDA 初始化约 2.1 秒）
        cuda, cuda_probing = torch_probe.cuda_available(mod["version"])
    torch_info: Dict[str, Any] = {
        "installed": bool(mod["installed"]),
        "variant": mod["variant"],
        "version": mod["version"] or "",
        "cuda": bool(cuda),
        "cuda_probing": bool(cuda_probing),
    }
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


_BOOTSTRAP_MOD: Any = None
_BOOTSTRAP_LOCK = threading.Lock()


def _bootstrap_module() -> Any:
    """按路径懒加载 scripts/bootstrap.py（纯标准库脚本，可安全导入网关进程）。

    只用于只读预检（wheel 标签/版本矩阵/磁盘与清单校验），不会在网关内执行安装或 import torch。
    """
    global _BOOTSTRAP_MOD
    if _BOOTSTRAP_MOD is not None:
        return _BOOTSTRAP_MOD
    with _BOOTSTRAP_LOCK:
        if _BOOTSTRAP_MOD is not None:
            return _BOOTSTRAP_MOD
        import importlib.util

        script = config.ROOT / "scripts" / "bootstrap.py"
        if not script.is_file():
            raise AppError("缺少 scripts/bootstrap.py，无法校验 GPU 安装包", 500, "NO_BOOTSTRAP")
        spec = importlib.util.spec_from_file_location("_retrosin_bootstrap", str(script))
        if spec is None or spec.loader is None:
            raise AppError("无法加载 scripts/bootstrap.py", 500, "NO_BOOTSTRAP")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _BOOTSTRAP_MOD = mod
        return mod


def _models_in_use_keys() -> List[str]:
    """返回正在运行（ready）或加载中（loading）的模型 key 列表。"""
    try:
        mgr = _mgr()
        keys = list(mgr.loaded_keys() or [])
        if not keys:
            keys = [str(m.get("key")) for m in (mgr.status_list() or []) if m.get("state") == "loading"]
        return [str(x) for x in keys if x]
    except Exception:  # noqa: BLE001
        return []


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


def _torch_cuda_cached(torch_version: str = "", max_age: float = 300.0) -> bool:
    """兼容旧调用：返回已缓存的 CUDA 可用性（不再同步阻塞等待子进程，探测逻辑见 torch_probe）。"""
    cuda, _ = torch_probe.cuda_available(torch_version, max_age=max_age)
    return bool(cuda)


def _nvidia_cuda_version() -> str:
    """读取驱动支持的 CUDA 版本（nvidia-smi 首行 "CUDA Version: x.y"；5 分钟缓存）。"""
    return torch_probe.nvidia_cuda_version()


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


_TORCH_TARGETS = {
    "cpu": ("torch==2.2.2+cpu", "torchvision==0.17.2+cpu", "CPU 版 PyTorch（约 0.8 GB 下载）"),
    "gpu": ("torch==2.2.2+cu121", "torchvision==0.17.2+cu121", "GPU 版 PyTorch（CUDA 12.1，约 2.3 GB 下载）"),
}
_TORCH_NET_CACHE: Dict[str, Any] = {}  # variant -> {"at": float, "data": {...}}（只缓存网络探测结果）
_TORCH_NET_TTL = 60.0  # 秒：避免切换弹窗/页面刷新时反复探测网络


def _torch_net_probe(mod: Any, variant: str) -> Dict[str, Any]:
    """探测切换 PyTorch 变体所需的下载源是否可达（只读、短超时，结果缓存 60 秒）。

    切换会用到两类源：PyTorch 轮子索引（SJTU 镜像 / 官方，任一可达即可）与 PyG 预编译
    扩展索引（data.pyg.org）；extra-index 的 PyPI 镜像由 bootstrap 自动测速，这里只做提示。
    返回 {ok, torch_ok, pyg_ok, sources[{url,ok,detail,pyg?}], warnings[]}。
    """
    import concurrent.futures

    key = "gpu" if variant == "gpu" else "cpu"
    now = time.time()
    cached = _TORCH_NET_CACHE.get(key)
    if cached and now - float(cached.get("at") or 0.0) < _TORCH_NET_TTL:
        return json.loads(json.dumps(cached.get("data") or {}, ensure_ascii=False))

    timeout = 6.0
    urls = list(mod.TORCH_INDEX.get(key) or [])
    pyg = str((mod.PYG_WHEEL or {}).get(key) or "")

    def _probe(url: str) -> Dict[str, Any]:
        try:
            _data, _headers = mod._http_get(url, timeout, limit=1)
            return {"url": url, "ok": True, "detail": ""}
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if len(msg) > 120:
                msg = msg[:120]
            return {"url": url, "ok": False, "detail": msg or type(exc).__name__}

    todo = urls + ([pyg] if pyg else [])
    results: List[Dict[str, Any]] = []
    if todo:
        try:
            ex = concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(todo)))
            try:
                futs = [ex.submit(_probe, u) for u in todo]
                for fut in futs:
                    try:
                        results.append(fut.result(timeout=timeout + 2.0))
                    except Exception as exc:  # noqa: BLE001
                        results.append({"url": "", "ok": False, "detail": str(exc)[:120]})
            finally:
                ex.shutdown(wait=False)
        except Exception as exc:  # noqa: BLE001
            results.append({"url": "", "ok": False, "detail": str(exc)[:120]})
    by_url = {r["url"]: r for r in results if r.get("url")}
    torch_rows = [by_url.get(u) or {"url": u, "ok": False, "detail": "未探测"} for u in urls]
    torch_ok = any(r.get("ok") for r in torch_rows)
    pyg_row = by_url.get(pyg) if pyg else None
    pyg_ok = bool(pyg_row and pyg_row.get("ok"))
    warnings: List[str] = []
    if not torch_ok:
        warnings.append("PyTorch 下载源（SJTU 镜像与官方源）当前均无法访问，切换可能因下载失败而中止；"
                        "可改用「导入离线 GPU 包」或稍后重试")
    if pyg and not pyg_ok:
        warnings.append("PyG 扩展索引（data.pyg.org）当前无法访问，torch-scatter / torch-sparse / torch-cluster "
                        "可能安装失败；请检查网络或代理后重试")
    data = {
        "ok": torch_ok,
        "torch_ok": torch_ok,
        "pyg_ok": pyg_ok if pyg else True,
        "sources": torch_rows + ([{"url": pyg, "ok": pyg_ok, "detail": (pyg_row or {}).get("detail", ""),
                                   "pyg": True}] if pyg else []),
        "warnings": warnings,
    }
    _TORCH_NET_CACHE[key] = {"at": now, "data": json.loads(json.dumps(data, ensure_ascii=False))}
    return data


def _runtime_missing_modules(py_exe: Any, req_mods: List[str]) -> List[str]:
    """在便携 runtime 的 Python 中检查依赖是否可 import（只 find_spec，不 import torch，约 0.3 秒）。"""
    import subprocess

    code = (
        "import importlib.util, json\n"
        "mods = " + json.dumps(list(req_mods)) + "\n"
        "missing = []\n"
        "for m in mods:\n"
        "    try:\n"
        "        if importlib.util.find_spec(m) is None: missing.append(m)\n"
        "    except Exception: missing.append(m)\n"
        "print(json.dumps({'missing': missing}))\n"
    )
    try:
        r = subprocess.run([str(py_exe), "-c", code], capture_output=True, text=True, timeout=30,
                           encoding="utf-8", errors="replace", **proc.no_window_kwargs())
        if r.returncode != 0:
            return []
        data = json.loads((r.stdout or "").strip().splitlines()[-1])
        return [str(m) for m in (data.get("missing") or [])]
    except Exception:  # noqa: BLE001
        return []


def _torch_switch_check(variant: str, probe_net: bool = True) -> Dict[str, Any]:
    """切换 PyTorch 变体（CPU ↔ GPU）前的只读检查：设备、环境、模型状态、磁盘、网络。

    variant=cpu|gpu。返回 {ok, ok_switch, variant, current, checks[], problems[], warnings[], ...}；
    只读、不修改磁盘；设备检测走 hardware 2 秒缓存（force_gpu 首次约 2~3 秒），网络探测另缓存 60 秒。
    """
    from pathlib import Path as _Path

    variant = "gpu" if str(variant).strip().lower() == "gpu" else "cpu"

    checks: List[Dict[str, Any]] = []
    problems: List[str] = []
    warnings: List[str] = []

    def _add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    # 1) 当前 PyTorch 状态
    mod = torch_probe.torch_module_info()
    cur_variant = str(mod.get("variant") or "none")
    cur_version = str(mod.get("version") or "")
    cur_installed = bool(mod.get("installed"))
    same = cur_installed and cur_variant == variant
    cur_label = {"gpu": "GPU 版", "cpu": "CPU 版", "none": "未安装"}.get(cur_variant, cur_variant)
    _add("当前版本", True, f"{cur_label} torch {cur_version or '—'}；目标：{variant.upper()} 版")

    # 2) 任务互斥（补装 / 切换 / 离线 GPU 包 / 模型导入 / 模型下载）
    busy_parts: List[str] = []
    if _ENV_INSTALL.get("running"):
        busy_parts.append("补装运行环境")
    if _TORCH_SWITCH.get("running"):
        busy_parts.append("PyTorch 切换")
    if _GPU_PKG.get("running"):
        busy_parts.append("离线 GPU 包导入")
    if model_import.busy():
        busy_parts.append("模型 zip 导入")
    if model_download.busy():
        busy_parts.append("模型在线下载")
    if busy_parts:
        msg = "已有环境任务在运行：" + "、".join(busy_parts) + "，请等待完成后再切换"
        _add("任务互斥", False, msg)
        problems.append(msg)
    else:
        _add("任务互斥", True, "当前没有其它环境任务在运行")

    # 3) 模型状态：正在运行/加载的模型会持有旧版 torch 的 DLL，切换前必须先卸载
    loaded = _models_in_use_keys()
    if loaded:
        msg = ("有模型正在运行或加载中（" + "、".join(loaded[:6]) +
               "），请先在「模型管理」卸载后再切换 PyTorch 版本")
        _add("模型状态", False, msg)
        problems.append(msg)
    else:
        _add("模型状态", True, "没有正在运行或加载中的模型")

    # 4) 设备支持（GPU 版必须）
    gpu: Dict[str, Any] = {}
    try:
        gpu = (hardware.device_info(force_gpu=True).get("gpu") or {})
    except Exception:  # noqa: BLE001
        gpu = {}
    gpu_name = str(gpu.get("name") or "")
    cuda_raw = str(gpu.get("cuda") or _nvidia_cuda_version() or "").strip()
    gpu_supported = False
    if variant == "gpu":
        if not gpu_name:
            if sys.platform == "darwin":
                msg = ("macOS 不支持 CUDA 版 PyTorch，无法切换到 GPU 版（继续使用当前版本即可；"
                       "Apple 芯片上 macOS 版 PyTorch 会自动启用 MPS 加速，无需切换）")
            else:
                msg = "本机未检测到 NVIDIA GPU，无法安装 GPU 版 PyTorch（继续使用 CPU 版即可，无需其他操作）"
            _add("设备支持", False, msg)
            problems.append(msg)
        else:
            cuda_ok = True
            if cuda_raw:
                try:
                    if tuple(int(x) for x in cuda_raw.split(".")[:2]) < (12, 1):
                        cuda_ok = False
                except ValueError:
                    pass
            if not cuda_ok:
                msg = (f"本机 GPU 驱动 CUDA 版本 {cuda_raw} 低于 12.1（{gpu_name}），"
                       "无法运行 CUDA 12.1 版 PyTorch；请升级 NVIDIA 驱动或改用 CPU 版")
                _add("设备支持", False, msg)
                problems.append(msg)
            else:
                gpu_supported = True
                detail = f"{gpu_name} · 驱动 CUDA {cuda_raw or '未知（未读到版本，不阻断）'}"
                if gpu.get("memory_total_mb"):
                    detail += f" · 显存 {int(gpu.get('memory_total_mb')) / 1024:.1f} GB"
                _add("设备支持", True, detail)
    else:
        gpu_supported = True
        if gpu_name:
            _add("设备支持", True, f"CPU 版无设备要求（本机 GPU：{gpu_name}，切换后将不再使用 GPU 加速）")
            if cur_variant == "gpu":
                warnings.append("切回 CPU 版后推理速度会明显变慢（GPU 加速将不可用）；之后可随时再切回 GPU 版")
        else:
            _add("设备支持", True, "CPU 版无设备要求（本机未检测到 NVIDIA GPU）")

    # 5) 便携运行时与环境完整性
    root = config.ROOT
    runtime_dir = root / "runtime"
    script = root / "scripts" / "bootstrap.py"
    boot_mod: Any = None
    py_exe: Optional[_Path] = None
    try:
        boot_mod = _bootstrap_module()
        py_exe = boot_mod.runtime_python()
    except Exception:  # noqa: BLE001
        boot_mod = None
    runtime_ok = False
    if not runtime_dir.is_dir():
        msg = "未找到便携运行时目录 runtime/（可能是系统 Python 环境），无法在后台切换 PyTorch 版本"
        _add("便携运行时", False, msg)
        problems.append(msg)
    elif py_exe is None:
        msg = f"便携运行时缺少 Python 可执行文件（{runtime_dir}），请先完成首次环境安装"
        _add("便携运行时", False, msg)
        problems.append(msg)
    else:
        runtime_ok = True
        _add("便携运行时", True, f"{py_exe}（Python {sys.version.split()[0]}）")

    # 6) 环境依赖（网关进程与便携 runtime 各自检查，避免只装网关最小依赖）
    req_mods = ["fastapi", "uvicorn", "pydantic", "multipart", "httpx", "psutil", "numpy", "rdkit",
                "rdchiral", "syntheseus", "torch", "torch_scatter", "torch_sparse", "torch_cluster",
                "lightning", "torch_geometric"]
    gw_missing: List[str] = []
    try:
        import importlib.util

        gw_missing = [m for m in req_mods if importlib.util.find_spec(m) is None]
    except Exception:  # noqa: BLE001
        gw_missing = []
    rt_missing: List[str] = []
    if py_exe is not None:
        rt_missing = _runtime_missing_modules(py_exe, req_mods)
    env_missing = sorted(set(gw_missing) | set(rt_missing))
    if env_missing:
        msg = ("运行环境缺少依赖：" + "、".join(env_missing[:10]) +
               "；请先点击「补装运行环境 / 校验并修复环境」补齐后再切换 PyTorch 版本")
        _add("环境依赖", False, msg)
        problems.append(msg)
    else:
        _add("环境依赖", True, "PyTorch 与模型依赖齐全")

    # 7) 磁盘余量（目标盘：便携 runtime 所在卷；切换是卸载旧版后重新安装，需要完整下载空间）
    _torch_req, _tv_req, target_desc = _TORCH_TARGETS[variant]
    need_gb = 5.5 if variant == "gpu" else 2.5
    disk_target = runtime_dir if runtime_dir.is_dir() else root
    try:
        disk = shutil.disk_usage(str(disk_target))
        free_gb = disk.free / 1073741824
    except OSError:
        free_gb = 0.0
    if free_gb and free_gb < need_gb:
        msg = (f"磁盘空间不足：切换到{target_desc}需要约 {need_gb:.1f} GB 可用空间"
               f"（下载 + 解压 + 依赖），当前 {disk_target} 所在磁盘仅剩 {free_gb:.1f} GB")
        _add("磁盘余量", False, msg)
        problems.append(msg)
    elif free_gb:
        _add("磁盘余量", True, f"可用 {free_gb:.1f} GB，需要约 {need_gb:.1f} GB（{disk_target}）")
    else:
        _add("磁盘余量", True, "无法读取磁盘余量（跳过检查）")

    # 8) 网络下载源可达性（仅提示，不阻断：镜像偶发超时也会自动换源）
    net: Dict[str, Any] = {"ok": True, "torch_ok": True, "pyg_ok": True, "sources": [], "warnings": []}
    if probe_net and boot_mod is not None and script.is_file() and runtime_ok:
        try:
            net = _torch_net_probe(boot_mod, variant)
        except Exception as exc:  # noqa: BLE001
            net = {"ok": True, "torch_ok": True, "pyg_ok": True, "sources": [],
                   "warnings": [f"网络探测失败（不影响切换，可稍后重试）：{str(exc)[:100]}"]}
        if not net.get("torch_ok"):
            _add("下载源", True, "PyTorch 下载源当前不可达（仅提示，可改用离线 GPU 包）")
        elif not net.get("pyg_ok"):
            _add("下载源", True, "PyTorch 源可达，PyG 扩展索引不可达（仅提示，扩展可能安装失败）")
        else:
            _add("下载源", True, "PyTorch 与 PyG 下载源可达")
        warnings.extend(list(net.get("warnings") or []))
    else:
        _add("下载源", True, "未探测（非必需）")

    # 9) 目标态：已经是该版本时提示无需切换
    if same:
        warnings.append(f"当前已经是 {variant.upper()} 版 PyTorch（torch {cur_version}），无需切换")
    elif cur_variant == "none":
        warnings.append("当前尚未安装 PyTorch；切换会先安装目标版本（CPU 版约 0.8 GB，GPU 版约 2.3 GB）")
    # GPU 版已安装但 CUDA 不可用（驱动过旧 / 显卡不支持 / 未装驱动）：明确提示
    if variant == "gpu" and same and gpu_name:
        cuda_ok_flag, probing = torch_probe.cuda_available(cur_version)
        if not probing and not cuda_ok_flag:
            warnings.append(
                "当前 GPU 版 PyTorch 已安装，但 torch.cuda.is_available() 为 False（CUDA 不可用）："
                "请检查 NVIDIA 驱动版本是否满足 CUDA 12.1，或改用 CPU 版")

    # 10) 离线包提示：本机缓存目录已有目标版本 torch wheel 时给出快捷方式
    if variant == "gpu" and not problems:
        try:
            cache_dir = config.data_dir() / "bootstrap" / "wheels"
            cached = list(cache_dir.glob("torch-2.2.2*cu121*.whl")) if cache_dir.is_dir() else []
            if cached:
                warnings.append(f"本机缓存目录已有 GPU 版 torch wheel（{cache_dir}），网络慢时可改用「导入离线 GPU 包」")
        except Exception:  # noqa: BLE001
            pass

    return {
        "ok": not problems,
        "ok_switch": not problems and not same,
        "variant": variant,
        "current": {"variant": cur_variant, "version": cur_version, "installed": cur_installed},
        "same": bool(same),
        "target": {"variant": variant, "torch": _torch_req, "torchvision": _tv_req, "desc": target_desc},
        "gpu": {"name": gpu_name, "cuda": cuda_raw, "supported": bool(gpu_supported)},
        "checks": checks,
        "problems": problems,
        "warnings": warnings,
        "net": net,
        "disk_free_gb": round(free_gb, 1),
        "need_gb": need_gb,
    }


@router.get("/environment/torch")
def get_torch_state() -> dict:
    """查询 torch 变体切换任务进度（CPU ↔ GPU）。"""
    return {"ok": True, **_TORCH_SWITCH}


@router.get("/environment/torch/check")
def check_torch_switch_get(variant: str = "", probe_net: bool = True) -> dict:
    """切换 PyTorch 变体前的只读检查（GET 版，variant=cpu|gpu）。"""
    var = str(variant or "").strip().lower()
    if var not in ("gpu", "cpu"):
        raise AppError("variant 只能是 gpu 或 cpu", 400, "INVALID_VARIANT")
    return _torch_switch_check(var, probe_net=bool(probe_net))


@router.post("/environment/torch/check")
def check_torch_switch(body: Optional[Dict[str, Any]] = None) -> dict:
    """切换 PyTorch 变体（CPU ↔ GPU）前的只读检查：设备是否支持、环境是否完善。

    body: {variant: 'gpu'|'cpu', probe_net?: bool}；返回 {ok, ok_switch, checks, problems,
    warnings, ...}，ok=False 时前端应明示原因并阻止切换。
    """
    payload = body or {}
    var = str(payload.get("variant") or "").strip().lower()
    if var not in ("gpu", "cpu"):
        raise AppError("variant 只能是 gpu 或 cpu", 400, "INVALID_VARIANT")
    return _torch_switch_check(var, probe_net=payload.get("probe_net", True) is not False)


@router.post("/environment/torch")
def switch_torch_variant(body: Optional[Dict[str, Any]] = None) -> dict:
    """按需切换 PyTorch 变体：variant=gpu 安装 CUDA 版；variant=cpu 卸载 GPU 版回到 CPU。

    切换前先做与 /environment/torch/check 相同的只读检查（任务互斥、模型状态、设备、运行时、
    依赖、磁盘），不通过直接返回对应错误码；通过后由 bootstrap 脚本的 switch_torch 执行。
    """
    body = body or {}
    variant = str(body.get("variant") or "").strip().lower()
    if variant not in ("gpu", "cpu"):
        raise AppError("variant 只能是 gpu 或 cpu", 400, "INVALID_VARIANT")
    if _env_task_busy():
        raise AppError("已有环境任务在运行，请稍候", 409, "ENV_TASK_BUSY")
    chk = _torch_switch_check(variant, probe_net=False)
    if not chk.get("ok"):
        probs = list(chk.get("problems") or [])
        msg = probs[0] if probs else "当前环境不满足切换条件"
        checks_bad = [c for c in (chk.get("checks") or []) if not c.get("ok")]
        names_bad = [str(c.get("name") or "") for c in checks_bad]
        code = "TORCH_CHECK_FAILED"
        status = 400
        # 按未通过的检查项名称映射错误码（不要按提示文本猜，磁盘不足的提示里也会出现 GPU/CUDA）
        if "磁盘余量" in names_bad:
            code, status = "NO_SPACE", 400
        elif "模型状态" in names_bad:
            code, status = "MODELS_RUNNING", 409
        elif "任务互斥" in names_bad:
            code, status = "ENV_TASK_BUSY", 409
        elif "设备支持" in names_bad:
            code, status = "NO_GPU", 400
        elif "环境依赖" in names_bad or "便携运行时" in names_bad:
            code, status = "ENV_INCOMPLETE", 400
        raise AppError("无法切换 PyTorch 版本：" + msg, status, code,
                       detail={"problems": probs, "checks": chk.get("checks") or []})
    if chk.get("same"):
        return {"ok": True, "started": False, "already": True, "variant": variant,
                "message": f"当前已经是 {variant.upper()} 版 PyTorch，无需切换"}
    script = config.ROOT / "scripts" / "bootstrap.py"
    if not script.is_file():
        raise AppError("缺少 scripts/bootstrap.py，无法切换 PyTorch 变体", 500, "NO_BOOTSTRAP")
    _TORCH_SWITCH.update(running=True, target=variant, error="", result="",
                         started_at=time.time(), done_at=0.0)
    _TORCH_NET_CACHE.pop(variant, None)  # 切换会改变环境，旧的可达性缓存作废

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
            torch_probe.invalidate()
            _TORCH_NET_CACHE.clear()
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
            torch_probe.invalidate()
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


@router.post("/environment/gpu-package/check")
def check_gpu_package(body: Optional[Dict[str, Any]] = None) -> dict:
    """同步预检离线 GPU 安装包（zip 或 wheel 目录），不修改磁盘、不启动安装。

    body: {path: 'D:/xxx/gpu-package-cu121-cp310.zip', deep?: bool}
    校验压缩包结构/路径穿越/解压炸弹、磁盘余量、可选 SHA256SUMS 清单、wheel 平台标签与
    版本矩阵（复用 bootstrap.check_gpu_package），并附带当前环境是否适合导入的提示。
    """
    from pathlib import Path as _Path

    payload = body or {}
    raw = str(payload.get("path") or "").strip().strip('"')
    deep = payload.get("deep", True) is not False
    if not raw:
        raise AppError("请先选择或填写 GPU 安装包（.zip 或 wheel 目录）路径", 400, "NO_SOURCE")
    mod = _bootstrap_module()
    try:
        res = mod.check_gpu_package(raw, deep=deep)
    except Exception as exc:  # noqa: BLE001
        raise AppError(f"预检 GPU 安装包失败：{str(exc)[:200]}", 500, "GPU_PKG_CHECK_FAILED") from exc
    src = _Path(raw).expanduser()
    checks: List[Dict[str, Any]] = list(res.get("checks") or [])
    problems: List[str] = list(res.get("problems") or [])
    warnings: List[str] = list(res.get("warnings") or [])
    if _env_task_busy():
        checks.append({"name": "环境任务", "ok": False, "detail": "已有环境任务（补装/切换/导入）在运行，请等待完成"})
        problems.append("已有环境任务在运行，请等待完成后再导入 GPU 安装包")
    loaded = _models_in_use_keys()
    if loaded:
        checks.append({"name": "模型状态", "ok": False, "detail": "有模型正在运行或加载中：" + "、".join(loaded[:6])})
        problems.append("有模型正在运行或加载中（" + "、".join(loaded[:6]) +
                        "），请先在「模型管理」卸载后再导入 GPU 安装包")
    gpu = hardware.device_info(force_gpu=True).get("gpu") or {}
    if gpu.get("name"):
        if _can_install_gpu(gpu):
            checks.append({"name": "本机 GPU", "ok": True,
                           "detail": f"{gpu.get('name')} · 驱动 CUDA {str(gpu.get('cuda') or _nvidia_cuda_version() or '未知')}"})
        else:
            msg = f"本机 GPU 驱动 CUDA 版本 {gpu.get('cuda') or '未知'} 低于 12.1，安装 GPU 版后 torch.cuda 可能不可用"
            checks.append({"name": "本机 GPU", "ok": True, "detail": msg})
            warnings.append(msg)
    else:
        warnings.append("未检测到 NVIDIA GPU：仍可导入离线 GPU 包，但 torch.cuda.is_available() 将为 False（只能以 CPU 运行）")
        checks.append({"name": "本机 GPU", "ok": True, "detail": "未检测到 NVIDIA GPU（仅提示，不阻止导入）"})
    return {
        "ok": not problems,
        "ok_install": bool(res.get("ok")) and not _env_task_busy() and not loaded,
        "source": str(src),
        "kind": res.get("kind", ""),
        "checks": checks,
        "problems": problems,
        "warnings": warnings,
        "wheels": res.get("wheels") or [],
        "plan": res.get("plan") or {},
        "total_mb": res.get("total_mb", 0.0),
        "disk_free_gb": res.get("disk_free_gb", 0.0),
        "need_gb": res.get("need_gb", 0.0),
        "sha256_manifest": res.get("sha256_manifest", ""),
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
    loaded = _models_in_use_keys()
    if loaded:
        raise AppError("有模型正在运行或加载中（" + "、".join(loaded) +
                       "），请先在「模型管理」卸载后再导入 GPU 安装包", 409, "MODELS_RUNNING")
    # 服务端兜底预检：与 /gpu-package/check 同一套逻辑（压缩包结构 / 解压炸弹 / 磁盘 / 清单 / wheel 版本），
    # deep=False 只做清单结构校验，逐文件 SHA256 在 bootstrap 解压后按实际文件比对。
    try:
        chk = _bootstrap_module().check_gpu_package(str(src), deep=False)
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise AppError(f"预检 GPU 安装包失败：{str(exc)[:200]}", 500, "GPU_PKG_CHECK_FAILED") from exc
    if not chk.get("ok"):
        raise AppError("GPU 安装包校验未通过：" + "；".join((chk.get("problems") or ["未知问题"])[:4]),
                       400, "GPU_PKG_INVALID", detail={"problems": chk.get("problems") or []})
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
            torch_probe.invalidate()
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
