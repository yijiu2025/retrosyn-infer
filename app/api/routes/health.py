"""健康检查路由（公开，不需要鉴权）。"""
from __future__ import annotations

import time

from fastapi import APIRouter, Request

from app import config
from app.api import deps
from app.services import access, auth, model_manager, provider_agent, runtime_config

router = APIRouter(prefix="/v1", tags=["health"])

_STARTED_AT = time.time()


@router.get("/health")
async def health(request: Request) -> dict:
    """存活探测公开；模型池/队列/共享算力等详细状态仅对已鉴权调用方或本机返回。"""
    from app.services import job_manager as jm_mod

    token = deps._bearer(request)
    privileged = (
        config.public_health_detail()
        or bool(token and deps.resolve_user(token))
        or bool(token and deps.is_device_token(request))
        or bool(token and auth.verify_credential(token))
    )
    base = {
        "status": "ok",
        "ok": True,
        "service": "retrosyn-infer",
        "version": config.VERSION,
        "protocol_version": config.PROTOCOL_VERSION,
        "auth_required": bool(runtime_config.get("api_key_required")),
    }
    if not privileged:
        return base

    mgr = model_manager.manager
    counts = mgr.loaded_count()
    try:
        prov = provider_agent.agent.snapshot()
        busy = prov.get("busy") or {}
        provider = {
            "enabled": prov["enabled"],
            "status": prov["status"],
            "online": prov["online"],
            "accepting": prov["accepting"],
            "busy": bool(busy.get("busy")),
            "accepting_reason": busy.get("reason") or prov.get("accepting_reason") or "",
            "effort": busy.get("effort", 0),
            "local_inflight": int(busy.get("local_pending", 0) or 0) + int(busy.get("local_running", 0) or 0),
            "community_inflight": int(busy.get("community_inflight", 0) or 0),
        }
    except Exception:  # noqa: BLE001
        provider = {"enabled": False, "status": "disabled", "online": False, "accepting": False, "busy": False}
    return {
        "status": "ok",
        "ok": True,
        "service": "retrosyn-infer",
        "version": config.VERSION,
        "protocol_version": config.PROTOCOL_VERSION,
        "uptime_s": round(time.time() - _STARTED_AT, 1),
        "default_model": access.assigned_model(),
        "models": counts,
        "queue": jm_mod.jobs.queue_snapshot(),
        "provider": provider,
        "auth_required": bool(runtime_config.get("api_key_required")),
    }
