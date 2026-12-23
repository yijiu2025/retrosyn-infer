"""RetroSyn 模型提供后端入口（RSIP v1 骨架）。

启动：uvicorn app.main:app --host 0.0.0.0 --port 8001
本地与云端使用同一份代码，通过环境变量配置模型目录与地址。
"""
from __future__ import annotations

import hmac

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.routes.health import router as health_router
from app.api.routes.chem import router as chem_router
from app.api.routes.jobs import router as jobs_router
from app.config import settings

app = FastAPI(title="RetroSyn Infer", version="0.1.0")
app.include_router(health_router)
app.include_router(chem_router)
app.include_router(jobs_router)


@app.middleware("http")
async def verify_internal_token(request: Request, call_next):
    """配置了 RETROSIN_INFER_TOKEN 时，除健康检查外必须带 Bearer 令牌。"""
    token = settings.auth_token
    if token and request.url.path.startswith("/v1") and request.url.path != "/v1/health":
        header = request.headers.get("authorization", "")
        provided = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not provided or not hmac.compare_digest(provided, token):
            return JSONResponse(status_code=401, content={"detail": "无效的内部令牌"})
    return await call_next(request)


@app.get("/")
async def root() -> dict:
    """根路径说明。"""
    return {
        "service": "retrosyn-infer",
        "protocol": "RSIP v1",
        "default_model": settings.default_model,
        "docs": "/docs",
    }
