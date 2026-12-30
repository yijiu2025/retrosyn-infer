"""模型目录与模型切换路由（RSIP v1）。"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app import config
from app.api.deps import require_api_user
from app.errors import AppError
from app.services import access, catalog, hardware, model_manager, runtime_config

router = APIRouter(prefix="/v1", tags=["models"])


def model_public_list() -> List[Dict[str, Any]]:
    return model_manager.manager.status_list()


@router.get("/models")
async def list_models(request: Request) -> dict:
    """模型目录 + 实时状态（兼容旧 runtime 字段 + OpenAI 风格 data[]）。"""
    require_api_user(request)
    mgr = model_manager.manager
    default = mgr.default_model()
    preload = runtime_config.parse_preload(runtime_config.get("preload_models"))
    models = mgr.status_list()
    data = [
        {
            "id": m["key"],
            "object": "model",
            "created": int(m.get("loaded_at") or time.time()),
            "owned_by": "retrosyn",
            "label": m["label"],
            "state": m["state"],
            "default": m["default"],
            "installed": m["installed"],
        }
        for m in models
    ]
    return {
        "object": "list",
        "data": data,
        "models": models,
        "forward": mgr.forward_public(),
        "default_model": default,
        "protocol_version": config.PROTOCOL_VERSION,
        "runtime": mgr.runtime_summary(),
        "settings": {
            "lazy_load": bool(runtime_config.get("lazy_load")),
            "preload_models": preload,
            "max_resident": int(runtime_config.get("max_resident") or 2),
        },
        "available_models": access.local_models(),
        "lazy_models": access.lazy_models(),
        "assigned_model": access.assigned_model(),
        "allow_model_switch": access.allow_switch(),
    }


@router.get("/models/available")
async def list_available_models(request: Request) -> dict:
    """获取本机可用模型：已启动模型（models）+ 懒加载开启时支持懒加载启动的模型（lazy_models）。"""
    require_api_user(request)
    return access.available_public()


@router.get("/hardware")
async def hardware_recommendations(request: Request) -> dict:
    """读取设备内存 / CPU / GPU / 磁盘，给出可运行模型与推荐排序。"""
    require_api_user(request)
    states = {s.spec.key: s.state for s in model_manager.manager.slots.values()}
    return {"ok": True, **hardware.recommendations(state_by_key=states)}


class ModelLoadBody(BaseModel):
    model: str
    forward: bool = False


@router.post("/models/load")
async def load_model(body: ModelLoadBody, request: Request) -> dict:
    """同步加载 / 切换模型。默认禁止调用方切换；模型变更请走管理后台。"""
    require_api_user(request)
    access.assert_model_operation_allowed()
    mgr = model_manager.manager
    key = body.model.strip()
    if key not in mgr.slots or mgr.slots[key].spec.tier != "reverse":
        raise AppError(f"未知逆合成模型：{key}", 400, "UNKNOWN_MODEL")
    status = mgr.load(key, forward=body.forward, reason="api")
    return {
        "ok": True,
        "accepted": True,
        "model": body.model.strip(),
        "state": status.get("state"),
        "runtime": mgr.runtime_summary(),
        "model_status": status,
    }


class ModelUnloadBody(BaseModel):
    model: str


@router.post("/models/unload")
async def unload_model(body: ModelUnloadBody, request: Request) -> dict:
    """卸载模型。默认禁止调用方切换；模型变更请走管理后台。"""
    require_api_user(request)
    access.assert_model_operation_allowed()
    mgr = model_manager.manager
    key = body.model.strip()
    if key not in mgr.slots or mgr.slots[key].spec.tier != "reverse":
        raise AppError(f"未知逆合成模型：{key}", 400, "UNKNOWN_MODEL")
    status = mgr.unload(key)
    return {"ok": True, "model": key, "state": status.get("state"), "model_status": status}
