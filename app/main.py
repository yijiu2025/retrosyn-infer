"""RetroSyn 模型服务入口（retrosyn-infer 网关）。

启动：
    uvicorn app.main:app --host 0.0.0.0 --port 8001
或双击 `scripts/start-model.cmd`。

网关本身秒起（不 import torch）；每个逆合成模型是一个独立的常驻 worker 子进程，
由 `ModelManager` 按配置预加载 / 按请求懒加载 / 在 `/admin` 手动加载。
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import config
from app.errors import AppError, error_body
from app.services import cloud_sync, event_log, model_manager, provider_agent, rate_limit, retention, store

ADMIN_UI_DIR = Path(__file__).resolve().parent / "admin_ui"


def _auto_configure_first_boot() -> None:
    """首次启动按硬件推荐自动设置默认模型与预加载，只执行一次。

    尊重已存在的手工配置（kv 覆盖或环境变量显式指定）；后续重启不会覆盖用户选择。
    """
    try:
        if store.kv_get("boot:auto_default_done") is not None:
            return
        if store.kv_get("cfg:default_model") is not None:
            store.kv_set("boot:auto_default_done", True)
            return
        if (os.environ.get("RETROSIN_DEFAULT_MODEL") or "").strip() or (os.environ.get("RETROSIN_PRELOAD_MODELS") or "").strip():
            store.kv_set("boot:auto_default_done", True)
            return
        from app.services import hardware, runtime_config

        rec = hardware.recommendations()
        by_key = {it["key"]: it for it in rec.get("models", [])}
        primary = rec.get("recommended_primary")
        # 优先选「当前空闲资源即可启动」的推荐模型，避免预加载被内存守卫拒绝
        if not primary or not by_key.get(primary, {}).get("can_run_now"):
            primary = next(
                (k for k in rec.get("runnable_models", []) if by_key.get(k, {}).get("tier") == "reverse"),
                primary,
            )
        if primary:
            runtime_config.set("default_model", primary)
            runtime_config.set("preload_models", primary)
            event_log.log_event("info", "gateway", f"首次启动：按硬件推荐自动设置默认模型与预加载为 {primary}")
        else:
            event_log.log_event("warn", "gateway", "首次启动：当前硬件无满足条件的模型，保持默认配置")
        store.kv_set("boot:auto_default_done", True)
    except Exception as exc:  # noqa: BLE001
        event_log.log_event("warn", "gateway", f"首次启动自动推荐配置跳过：{type(exc).__name__}: {exc}")


def _bootstrap() -> None:
    """启动序列：建库 → 首次硬件推荐配置 → 日志桥 → 模型池接管/预加载 → 共享算力代理。"""
    try:
        store.init_db()
    except Exception as exc:  # noqa: BLE001
        print(f"[gateway] init db failed: {exc}", flush=True)
    event_log.install_logging_bridge()
    _auto_configure_first_boot()
    model_manager.manager._gateway_started_at = time.time()  # noqa: SLF001
    event_log.log_event("info", "gateway", f"RetroSyn 模型服务启动（v{config.VERSION}，模型目录 {config.models_dir()}，数据目录 {config.data_dir()}）")
    try:
        model_manager.manager.bootstrap()
    except Exception as exc:  # noqa: BLE001
        event_log.log_event("error", "gateway", f"模型池启动异常：{type(exc).__name__}: {exc}")
    try:
        provider_agent.agent.start()
    except Exception as exc:  # noqa: BLE001
        event_log.log_event("error", "gateway", f"共享算力代理启动异常：{type(exc).__name__}: {exc}")
    retention.start()
    cloud_sync.start()


def create_app() -> FastAPI:
    docs_url = "/docs" if config.public_docs() else None
    app = FastAPI(
        title="RetroSyn Infer",
        version=config.VERSION,
        description="RetroSyn 模型服务（RSIP v1）：逆合成单步预测 / 多步搜索 / 正向可行性 / 化学工具；本地 API 为主，共享算力为辅。",
        docs_url=docs_url,
        redoc_url=docs_url,
        openapi_url="/openapi.json" if config.public_docs() else None,
    )

    # 按 Key 频率/并发限制（纯 ASGI，兼容 SSE）
    app.add_middleware(rate_limit.RateLimitMiddleware)
    # CORS 仅在配置白名单时启用；默认不注册 = 拒绝浏览器跨域直连
    origins = config.cors_origins()
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Admin-Token", "Last-Event-ID"],
        )

    # ---- 统一错误处理 ----
    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError):
        return JSONResponse(status_code=exc.status_code, content=error_body(exc))

    @app.exception_handler(RequestValidationError)
    async def _handle_validation(_request: Request, exc: RequestValidationError):
        errs = exc.errors()
        msg = "请求参数不合法"
        if errs:
            first = errs[0]
            loc = ".".join(str(x) for x in (first.get("loc") or []))
            msg = f"请求参数不合法：{loc} {first.get('msg')}"
        # Pydantic 的 errors() 可能携带原始 bytes（如 Content-Type 非 JSON 时 input=b'{}'），需转成可序列化值
        try:
            from fastapi.encoders import jsonable_encoder

            errs = jsonable_encoder(errs)
        except Exception:  # noqa: BLE001
            errs = [{"loc": e.get("loc"), "msg": e.get("msg"), "type": e.get("type")} for e in errs]
        return JSONResponse(status_code=422, content={"ok": False, "error": msg, "message": msg, "detail": errs, "code": "VALIDATION_ERROR"})

    @app.exception_handler(Exception)
    async def _handle_unexpected(_request: Request, exc: Exception):
        try:
            event_log.log_event("error", "gateway", f"未处理异常：{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001
            pass
        msg = f"服务内部错误：{type(exc).__name__}: {exc}"
        return JSONResponse(status_code=500, content={"ok": False, "error": msg, "message": msg, "detail": msg, "code": "INTERNAL_ERROR"})

    # ---- 路由 ----
    from app.api.routes.admin import router as admin_router
    from app.api.routes.chem import router as chem_router
    from app.api.routes.health import router as health_router
    from app.api.routes.jobs import router as jobs_router
    from app.api.routes.models import router as models_router

    app.include_router(health_router)
    app.include_router(models_router)
    app.include_router(jobs_router)
    app.include_router(chem_router)
    app.include_router(admin_router)

    # ---- 管理后台静态页面 ----
    if ADMIN_UI_DIR.is_dir():
        app.mount("/admin/assets", StaticFiles(directory=str(ADMIN_UI_DIR)), name="admin-assets")

    @app.get("/admin", include_in_schema=False)
    @app.get("/admin/", include_in_schema=False)
    async def admin_index():
        index = ADMIN_UI_DIR / "index.html"
        if not index.is_file():
            return JSONResponse(status_code=503, content={"ok": False, "error": "管理后台静态文件缺失"})
        return FileResponse(str(index), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    @app.get("/", include_in_schema=False)
    async def root() -> dict:
        out: dict = {
            "ok": True,
            "service": "retrosyn-infer",
            "version": config.VERSION,
            "protocol": "RSIP v1",
        }
        if config.public_docs():
            out.update({"admin": "/admin", "docs": "/docs"})
        return out

    @app.on_event("startup")
    def _on_startup() -> None:
        threading.Thread(target=_bootstrap, name="gateway-bootstrap", daemon=True).start()

    return app


app = create_app()
