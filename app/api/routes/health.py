"""健康检查与模型状态路由（RSIP v1 骨架）。"""
from __future__ import annotations

from fastapi import APIRouter

from app.config import forward_status, model_status, settings

router = APIRouter(prefix="/v1", tags=["health"])


@router.get("/health")
async def health() -> dict:
    """返回服务健康状态与协议版本。"""
    return {
        "status": "ok",
        "service": "retrosyn-infer",
        "version": "0.1.0",
        "protocol_version": settings.protocol_version,
    }


@router.get("/models")
async def models() -> dict:
    """返回模型目录与安装状态。"""
    return {
        "models": model_status(),
        "forward": forward_status(),
        "default_model": settings.default_model,
        "protocol_version": settings.protocol_version,
    }
