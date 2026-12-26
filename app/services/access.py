"""本地调用可见模型与「必须先获取可用模型，未启动直接报错」约束。

规则
----
1. 调用方先 `GET /v1/models/available` 获取当前**已启动、可直接调用**的模型；
2. 请求不传 `model` → 使用服务端指派模型 `assigned_model`；
3. 请求带 `model` → 必须落在 available 列表内（已 ready 且 worker 健康），
   否则直接 403 `MODEL_NOT_READY`，**绝不自动启动未加载的模型**；
4. 后台若关闭 `allow_model_switch`，则只能使用指派模型；
5. `POST /v1/models/load|unload` 属于变更模型状态，仅限管理后台操作。
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.errors import AppError
from app.services import catalog, hardware, model_manager, runtime_config


def allow_switch() -> bool:
    return bool(runtime_config.get("allow_model_switch"))


def all_keys() -> List[str]:
    """四个模型的完整 key 列表（3 个逆合成 + 1 个独立正向）。"""
    return list(catalog.reverse_keys()) + [catalog.FORWARD_MODEL.key]


def registered_local_keys() -> List[str]:
    """后台登记的本机可调用模型（空 = 全部 4 个模型）。"""
    raw = runtime_config.get("local_models") or []
    if isinstance(raw, str):
        raw = [x.strip() for x in raw.split(",") if x.strip()]
    return [k for k in raw if catalog.get_spec(k) is not None]


def local_models() -> List[str]:
    """当前**已启动、可直接调用**的模型 key 列表。

    收敛条件：已登记 ∩ 已安装 ∩ state == "ready"（且 worker 健康）。
    未启动的模型不会出现在列表里，调用它会被直接拒绝，不会触发懒加载。
    """
    mgr = model_manager.manager
    configured = registered_local_keys()
    candidates = configured if configured else all_keys()
    out: List[str] = []
    for key in candidates:
        spec = catalog.get_spec(key)
        if not spec or not catalog.is_installed(spec):
            continue
        slot = mgr.slots.get(key)
        if slot is not None and slot.state == "ready" and slot.pid:
            if not mgr.worker_healthy(key):
                continue
            out.append(key)
    return out


def assigned_model() -> str:
    """服务端指派给调用方的模型（默认模型就绪时优先，否则取第一个就绪模型）。"""
    allowed = local_models()
    default = str(runtime_config.get("default_model") or "uspto50k").strip()
    if default in allowed:
        return default
    if allowed:
        return allowed[0]
    return default


def _ready_hint(allowed: List[str]) -> str:
    return (
        "请先调用 GET /v1/models/available 获取当前已启动的可用模型，"
        "或在管理后台加载该模型；未启动模型不会自动加载。"
        f"当前可用：{', '.join(allowed) or '（无）'}"
    )


def resolve_model(requested: Optional[str], *, kind: Optional[str] = None) -> str:
    """把请求里的 model 收敛到已启动的可用模型；不满足直接抛 403。"""
    allowed = local_models()
    assigned = assigned_model()
    req = str(requested or "").strip()
    if not allowed:
        raise AppError(
            "当前没有已启动的可用模型。" + _ready_hint(allowed),
            503,
            "NO_READY_MODEL",
            detail={"available_models": [], "assigned_model": assigned},
        )
    if not req:
        return assigned if assigned in allowed else allowed[0]
    if not allow_switch():
        if req != assigned:
            raise AppError(
                f"使用者不可切换模型：当前指派模型为 {assigned}。" + _ready_hint(allowed),
                403,
                "MODEL_SWITCH_DISABLED",
                detail={"assigned_model": assigned, "available_models": allowed},
            )
        return assigned
    if req not in allowed:
        raise AppError(
            f"模型 {req} 未启动或不可调用。" + _ready_hint(allowed),
            403,
            "MODEL_NOT_READY",
            detail={"available_models": allowed, "assigned_model": assigned, "requested": req},
        )
    if req == catalog.FORWARD_MODEL.key and kind in ("predict", "search"):
        raise AppError(
            "forward_pistachio 是独立正向模型，不支持逆合成 predict / search；"
            "请使用 mode=forward（reactants）或 mode=feasibility（steps）。",
            400,
            "MODEL_KIND_MISMATCH",
            detail={"available_models": allowed},
        )
    if req != catalog.FORWARD_MODEL.key and kind in ("forward", "feasibility"):
        raise AppError(
            f"mode={kind} 仅支持独立正向模型 forward_pistachio。",
            400,
            "MODEL_KIND_MISMATCH",
            detail={"available_models": allowed},
        )
    return req


def assert_model_operation_allowed() -> None:
    """`/v1/models/load|unload` 始终禁止：模型状态变更仅限管理后台。"""
    raise AppError(
        "使用者不可通过 API 加载/卸载模型：请先调用 GET /v1/models/available 获取已启动模型，"
        "模型加载与卸载仅限管理后台操作。",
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
                "recommended": it["recommended"],
                "reason": it["reason"],
                "est_ram_gb": it["est_ram_gb"],
                "est_vram_gb": it["est_vram_gb"],
                "load_seconds": slot.load_seconds if slot else 0.0,
                "last_call_ms": slot.last_call_ms if slot else 0.0,
                "last_called_at": slot.last_called_at if slot else 0.0,
            }
        )
    return {
        "ok": True,
        "default_model": assigned,
        "assigned_model": assigned,
        "allow_model_switch": allow_switch(),
        "lazy_load": bool(runtime_config.get("lazy_load")),
        "max_resident": int(runtime_config.get("max_resident") or 3),
        "models": allowed,
        "details": details,
        "recommended_models": rec["recommended_models"],
        "recommended_primary": rec["recommended_primary"],
        "device": {
            "cpu": rec["device"]["cpu"],
            "memory": rec["device"]["memory"],
            "gpu": rec["device"]["gpu"],
        },
        "hint": "使用 POST /v1/infer，通过 mode 与 model 参数选择上述可用模型；未启动模型调用会直接报错。",
    }
