"""RetroSyn 模型提供后端入口（RSIP v1 骨架）。

启动：uvicorn app.main:app --host 0.0.0.0 --port 8001
本地与云端使用同一份代码，通过环境变量配置模型目录与地址。
"""
from __future__ import annotations

from fastapi import FastAPI

from app.api.routes.health import router as health_router
from app.api.routes.chem import router as chem_router
from app.config import settings

app = FastAPI(title="RetroSyn Infer", version="0.1.0")
app.include_router(health_router)
app.include_router(chem_router)


@app.get("/")
async def root() -> dict:
    """根路径说明。"""
    return {
        "service": "retrosyn-infer",
        "protocol": "RSIP v1",
        "default_model": settings.default_model,
        "docs": "/docs",
    }
