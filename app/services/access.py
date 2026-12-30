"""本地调用可见模型与「可用模型 / 懒加载」约束。

规则
----
1. 调用方先 `GET /v1/models/available` 获取当前可用模型（已启动的 + 懒加载开启时支持懒加载启动的）；
2. 请求不传 `model` → 使用服务端指派模型 `assigned_model`；
3. 懒加载开启（`lazy_load=True`）：请求已安装且硬件可运行的模型时放通，执行前自动加载；
   懒加载关闭（`lazy_load=False`）：只允许已启动（ready 且 worker 健康）的模型，
   请求未启动模型直接 403 `MODEL_NOT_READY`，没有任何模型已启动时直接 503 `NO_READY_MODEL`；
4. 后台若关闭 `allow_model_switch`，则只能使用指派模型；
5. `POST /v1/models/load|unload` 属于变更模型状态，仅限管理后台操作。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.errors import AppError
from app.services import catalog, hardware, model_manager, runtime_config


def allow_switch() -> bool:
    return bool(runtime_config.get("allow_model_switch"))


def lazy_enabled() -> bool:
    """懒加载是否开启（空闲卸载与其强绑定：idle_unload_s>0 时必为 True）。"""
    return bool(runtime_config.get("lazy_load"))


def all_keys() -> List[str]:
    """四个模型的完整 key 列表（3 个逆合成 + 1 个独立正向）。"""
    return list(catalog.reverse_keys()) + [catalog.FORWARD_MODEL.key]


def registered_local_keys() -> List[str]:
    """后台登记的本机可调用模型（空 = 全部 4 个模型）。"""
    raw = runtime_config.get("local_models") or []
    if isinstance(raw, str):
        raw = [x.strip() for x in raw.split(",") if x.strip()]
    return [k for k in raw if catalog.get_spec(k) is not None]


def _allowed_keys() -> List[str]:
    configured = registered_local_keys()
    return configured if configured else all_keys()


def local_models() -> List[str]:
    """当前**已启动、可直接调用**的模型 key 列表（ready 且 worker 健康）。

    未启动的模型不会出现在这里；懒加载开启时它们会出现在 `lazy_models()` 中，
    由作业执行前自动加载。
    """
    mgr = model_manager.manager
    out: List[str] = []
    for key in _allowed_keys():
        spec = catalog.get_spec(key)
        if not spec or not catalog.is_installed(spec):
            continue
        slot = mgr.slots.get(key)
        if slot is not None and slot.state == "ready" and slot.pid:
            if not mgr.worker_healthy(key):
                continue
            out.append(key)
    return out


def lazy_models() -> List[str]:
    """懒加载开启时，可被按需自动加载的模型（已登记 ∩ 已安装 ∩ 硬件可运行 ∩ 当前未启动）。"""
    if not lazy_enabled():
        return []
    mgr = model_manager.manager
    busy: set = set()
    try:
        from app.services import job_manager as jm_mod

        with jm_mod.jobs._lock:  # noqa: SLF001
            busy = {
                j.model
                for j in jm_mod.jobs._jobs.values()  # noqa: SLF001
                if j.status in ("queued", "running")
            }
    except Exception:  # noqa: BLE001
        busy = set()
    states = {s.spec.key: s.state for s in mgr.slots.values()}
    rec = hardware.recommendations(state_by_key=states)
    by_key = {it["key"]: it for it in rec["models"]}
    ready = set(local_models())
    out: List[str] = []
    for key in _allowed_keys():
        if key in ready or key in busy:
            continue
        item = by_key.get(key)
        if not item or not item.get("installed") or not item.get("can_run_idle"):
            continue
        out.append(key)
    return out


def callable_models() -> List[str]:
    """当前调用可用的模型：已启动的 + （懒加载开启时）可按需自动加载的。"""
    ready = local_models()
    out = list(ready)
    for key in lazy_models():
        if key not in out:
            out.append(key)
    return out


def assigned_model() -> str:
    """服务端指派给调用方的模型（默认模型可用时优先，否则取第一个可用模型）。"""
    default = str(runtime_config.get("default_model") or "uspto50k").strip()
    ready = local_models()
    if default in ready:
        return default
    lazy = lazy_models()
    if default in lazy:
        return default
    if ready:
        return ready[0]
    if lazy:
        return lazy[0]
    return default


def _hint(allowed: List[str], lazy: List[str]) -> str:
    if lazy_enabled():
        return (
            "懒加载已开启：已启动模型与支持懒加载启动的模型都可直接请求（执行前自动加载）。"
            f"当前可用：{', '.join(allowed) or '（无）'}；"
            f"可按需加载：{', '.join(lazy) or '（无）'}"
        )
    return (
        "懒加载已关闭：只能调用已启动的模型，未启动模型不会自动加载。"
        "请先调用 GET /v1/models/available 确认可用模型，或在管理后台加载该模型。"
        f"当前可用：{', '.join(allowed) or '（无）'}"
    )


def resolve_model(requested: Optional[str], *, kind: Optional[str] = None) -> str:
    """把请求里的 model 收敛到可用模型；不满足直接报错。"""
    ready = local_models()
    lazy = lazy_models() if lazy_enabled() else []
    usable = list(ready) + [k for k in lazy if k not in ready]
    assigned = assigned_model()
    req = str(requested or "").strip()

    if not usable:
        if lazy_enabled():
            msg = (
                "当前没有可用的模型：懒加载已开启，但没有已安装且硬件可运行的模型。"
                "请在管理后台「安装模型」页安装权重并确认硬件满足要求。"
            )
        else:
            msg = (
                "懒加载已关闭且当前没有已加载（已启动）的模型，请求被拒绝。"
                "请在管理后台加载模型，或开启懒加载后再调用。" + _hint(ready, lazy)
            )
        raise AppError(
            msg,
            503,
            "NO_READY_MODEL",
            detail={"available_models": ready, "lazy_models": lazy, "assigned_model": assigned, "lazy_load": lazy_enabled()},
        )

    if not req:
        target = assigned if assigned in usable else usable[0]
    else:
        if not allow_switch() and req != assigned:
            raise AppError(
                f"使用者不可切换模型：当前指派模型为 {assigned}。" + _hint(ready, lazy),
                403,
                "MODEL_SWITCH_DISABLED",
                detail={"assigned_model": assigned, "available_models": ready, "lazy_models": lazy},
            )
        target = req
        if target not in usable:
            if target in all_keys() and catalog.is_installed(catalog.get_spec(target)):
                msg = (
                    f"模型 {target} 当前不可用（硬件资源不足或未登记为本机可调用模型）。" + _hint(ready, lazy)
                )
            else:
                msg = f"模型 {target} 未安装或不可调用。" + _hint(ready, lazy)
            raise AppError(
                msg,
                403,
                "MODEL_NOT_READY",
                detail={
                    "available_models": ready,
                    "lazy_models": lazy,
                    "assigned_model": assigned,
                    "requested": target,
                    "lazy_load": lazy_enabled(),
                },
            )

    if target == catalog.FORWARD_MODEL.key and kind in ("predict", "search"):
        raise AppError(
            "forward_pistachio 是独立正向模型，不支持逆合成 predict / search；"
            "请使用 mode=forward（reactants）或 mode=feasibility（steps）。",
            400,
            "MODEL_KIND_MISMATCH",
            detail={"available_models": ready, "lazy_models": lazy},
        )
    if target != catalog.FORWARD_MODEL.key and kind in ("forward", "feasibility"):
        raise AppError(
            f"mode={kind} 仅支持独立正向模型 forward_pistachio。",
            400,
            "MODEL_KIND_MISMATCH",
            detail={"available_models": ready, "lazy_models": lazy},
        )
    return target


def assert_model_operation_allowed() -> None:
    """`/v1/models/load|unload` 始终禁止：模型状态变更仅限管理后台。"""
    raise AppError(
        "使用者不可通过 API 加载/卸载模型：模型加载与卸载仅限管理后台操作；"
        "开启懒加载后，请求可用模型会在执行前自动加载。",
        403,
        "MODEL_SWITCH_DISABLED",
    )


def available_public() -> Dict[str, Any]:
    """`GET /v1/models/available` 的返回体。"""
    mgr = model_manager.manager
    states = {s.spec.key: s.state for s in mgr.slots.values()}
    rec = hardware.recommendations(state_by_key=states)
    by_key = {it["key"]: it for it in rec["models"]}
    allowed = local_models()
    lazy = lazy_models() if lazy_enabled() else []
    usable = allowed + [k for k in lazy if k not in allowed]
    assigned = assigned_model()
    details = []
    for key in all_keys():
        it = by_key.get(key)
        if not it:
            continue
        slot = mgr.slots.get(key)
        details.append(
            {
                "key": key,
                "label": it["label"],
                "tier": it["tier"],
                "state": it["state"],
                "installed": it["installed"],
                "available": key in allowed,
                "lazy_loadable": key in lazy,
                "recommended": it["recommended"],
                "reason": it["reason"],
                "est_ram_gb": it["est_ram_gb"],
                "est_vram_gb": it["est_vram_gb"],
                "load_seconds": slot.load_seconds if slot else 0.0,
                "last_call_ms": slot.last_call_ms if slot else 0.0,
                "last_called_at": slot.last_called_at if slot else 0.0,
            }
        )
    if lazy_enabled():
        hint = (
            "使用 POST /v1/infer（或异步作业 action=jobs）：已启动模型立即执行，"
            "支持懒加载的模型在入队后自动加载再执行。"
        )
    else:
        hint = "使用 POST /v1/infer，通过 mode 与 model 参数选择上述可用模型；懒加载已关闭，未启动模型调用会直接报错。"
    return {
        "ok": True,
        "default_model": assigned,
        "assigned_model": assigned,
        "allow_model_switch": allow_switch(),
        "lazy_load": lazy_enabled(),
        "idle_unload_s": int(runtime_config.get("idle_unload_s") or 0),
        "max_resident": int(runtime_config.get("max_resident") or 3),
        "models": allowed,
        "lazy_models": lazy,
        "callable_models": usable,
        "details": details,
        "recommended_models": rec["recommended_models"],
        "recommended_primary": rec["recommended_primary"],
        "device": {
            "cpu": rec["device"]["cpu"],
            "memory": rec["device"]["memory"],
            "gpu": rec["device"]["gpu"],
        },
        "hint": hint,
    }
