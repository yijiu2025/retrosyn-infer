"""健康检查与模型状态路由（RSIP v1 骨架）。"""
from __future__ import annotations

from fastapi import APIRouter

from app.config import forward_status, model_status, settings
from fastapi import HTTPException
from pydantic import BaseModel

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
    from app.services.job_manager import host

    return {
        "models": model_status(),
        "forward": forward_status(),
        "default_model": settings.default_model,
        "protocol_version": settings.protocol_version,
        "runtime": host.status(),
    }


class ModelLoadBody(BaseModel):
    model: str = "uspto50k"
    forward: bool = False


@router.post("/models/load")
async def load_model(body: ModelLoadBody) -> dict:
    """加载/切换模型（骨架：同步调用 ModelHost；生产建议独立模型进程）。"""
    from app.services.job_manager import host

    try:
        host.load(body.model)
        if body.forward:
            host.load_forward()
        return {"accepted": True, "model": body.model, "state": host.state}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=str(exc)) from exc
