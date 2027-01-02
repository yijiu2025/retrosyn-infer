"""RetroSyn 模型服务入口（retrosyn-infer 网关）。

启动：
    uvicorn app.main:app --host 0.0.0.0 --port 8001
或双击 `scripts/start-model.cmd`。

网关本身秒起（不 import torch）；每个逆合成模型是一个独立的常驻 worker 子进程，
由 `ModelManager` 按配置预加载 / 按请求懒加载 / 在 `/admin` 手动加载。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.parse
from email.utils import parsedate_to_datetime
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

import httpx
from fastapi import FastAPI, Request, Response
from starlette.middleware.gzip import GZipMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import config
from app.errors import AppError, error_body
from app.services import cloud_sync, event_log, model_manager, provider_agent, rate_limit, retention, store

ADMIN_UI_DIR = Path(__file__).resolve().parent / "admin_ui"
# 同源 /api 代理共享连接池（keep-alive 复用；超时与重定向策略保持不变）
_proxy_client = httpx.AsyncClient(timeout=25.0, follow_redirects=False)
# 云端时间 - 本机时间（毫秒）：由上游响应 Date 头持续校准，供客户端时钟不准时修正登录时间戳
_CLOUD_CLOCK_OFFSET_MS: int | None = None
_TIME_ERR_BYTES = "请求时间戳异常".encode("utf-8")


def _http_date_ms(value: str) -> int | None:
    """把 HTTP Date 头解析为毫秒时间戳（缺失 / 非法返回 None）。"""
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            return None
        return int(dt.timestamp() * 1000)
    except Exception:  # noqa: BLE001
        return None


def _shift_body_timestamp(raw: bytes, delta_ms: int) -> bytes | None:
    """仅对 JSON 且含毫秒 timestamp 的 oauth2.1 请求做时钟偏移校正。

    只改外层 timestamp（云端 decrypt.service 用它做 ±30s 窗口校验）；
    nonce 原子去重、RSA 解密、CSRF 校验全部保持原样，不削弱防重放。
    """
    if not delta_ms or abs(delta_ms) < 5000:
        return raw
    try:
        obj = json.loads(raw)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("timestamp"), (int, float)) or isinstance(obj.get("timestamp"), bool):
        return None
    obj["timestamp"] = int(obj["timestamp"]) + delta_ms
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


def _auto_configure_first_boot() -> None:
    """首次启动按硬件推荐自动设置默认模型与预加载，只执行一次。

    尊重已存在的手工配置（Web 设置或 `cfg:` 覆盖）；后续重启不会覆盖用户选择。
    """
    try:
        if store.kv_get("boot:auto_default_done") is not None:
            return
        if store.kv_get("cfg:default_model") is not None:
            store.kv_set("boot:auto_default_done", True)
            return
        # 旧版 env: 键兜底，无环境变量读取
        if store.kv_get("env:RETROSIN_DEFAULT_MODEL") is not None or store.kv_get("env:RETROSIN_PRELOAD_MODELS") is not None:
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
    try:
        from app.services import self_update

        self_update.start_checker()
    except Exception as exc:  # noqa: BLE001
        event_log.log_event("error", "gateway", f"更新检查线程启动异常：{type(exc).__name__}: {exc}")
    try:
        from app.services import autostart

        # 开机自启路径自愈：目录被整体挪动后重写注册内容（仅配置开启且平台支持时写文件）
        autostart.sync_from_config()
    except Exception as exc:  # noqa: BLE001
        event_log.log_event("error", "gateway", f"开机自启注册异常：{type(exc).__name__}: {exc}")
    try:
        from app.services import diagnostics, endpoint_discovery

        endpoint_discovery.fetch()
        diagnostics.report_presence()
        diagnostics.flush_pending()
    except Exception as exc:  # noqa: BLE001
        event_log.log_event("error", "gateway", f"诊断上报初始化异常：{type(exc).__name__}: {exc}")
    # 预热 PyTorch CUDA 探测（子进程约 2 秒）：放到启动后台线程，打开设置页时直接可用
    try:
        from app.services import torch_probe

        torch_probe.warm()
    except Exception:  # noqa: BLE001
        pass


def create_app() -> FastAPI:
    app = FastAPI(
        title="RetroSyn Infer",
        version=config.VERSION,
        description="RetroSyn 模型服务（RSIP v1）：逆合成单步预测 / 多步搜索 / 正向可行性 / 化学工具；本地 API 为主，共享算力为辅。",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @app.middleware("http")
    async def _docs_toggle(request: Request, call_next):
        """按 Web「设置 · 公开 OpenAPI 文档」动态放行 /docs 与 /openapi.json。"""
        path = request.url.path
        if path in ("/docs", "/redoc", "/openapi.json") and not config.public_docs():
            return JSONResponse(status_code=404, content={"ok": False, "error": "接口文档未公开", "code": "NOT_FOUND"})
        return await call_next(request)

    # 按 Key 频率/并发限制（纯 ASGI，兼容 SSE）
    app.add_middleware(rate_limit.RateLimitMiddleware)
    # 静态资源 gzip（CSS/JS 压缩率 71%~80%）；不压缩已压缩的权重/图片
    app.add_middleware(GZipMiddleware, minimum_size=512)

    @app.middleware("http")
    async def _admin_write_bump(request: Request, call_next):
        """管理后台写操作成功后立即广播变更，UI 无需等下一次采样。

        例外：批量充值走「谁请求、谁更新」——不向 SSE 订阅者推送，
        由发起方在响应成功后自行刷新当前视图，避免打断其他窗口。
        """
        path = request.url.path
        if path == "/admin/api/users/batch-credits" and request.method == "POST":
            from app.api.views import silent_view_broadcast

            with silent_view_broadcast():
                return await call_next(request)
        response = await call_next(request)
        if path.startswith("/admin/api/") and request.method in ("POST", "PUT", "PATCH", "DELETE") and 200 <= response.status_code < 300:
            try:
                from app.api.views import bus

                bus.bump("*")
            except Exception:  # noqa: BLE001
                pass
        return response

    # 不注册 CORS：本地管理页与登录页同源（127.0.0.1:<PORT>），无需跨域白名单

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
        try:
            import traceback
            from app.services import diagnostics

            # 主动上报：未登录云端账号也允许（匿名、脱敏、节流）。
            # 是否上报只由「异常与 Bug 自动上报」开关控制；日志事件已由 event_log 异步上报，这里补完整堆栈。
            tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            diagnostics.report_async(
                "crash",
                f"{type(exc).__name__}: {exc}",
                tb,
                {"path": _request.url.path, "method": _request.method},
                throttle=False,
            )
        except Exception:  # noqa: BLE001
            pass
        msg = f"服务内部错误：{type(exc).__name__}: {exc}"
        return JSONResponse(status_code=500, content={"ok": False, "error": msg, "message": msg, "detail": msg, "code": "INTERNAL_ERROR"})

    # ---- 路由 ----
    from app.api.views import router as views_router
    from app.api.routes.admin import router as admin_router
    from app.api.routes.chem import router as chem_router
    from app.api.routes.health import router as health_router
    from app.api.routes.jobs import router as jobs_router
    from app.api.routes.models import router as models_router
    from app.api.routes.unified import router as unified_router

    # 唯一对外接口 POST /；/v1/* 与 /admin/api/* 仅保留兼容与后台内部调用，不进入公开 OpenAPI
    app.include_router(unified_router)
    app.include_router(health_router, include_in_schema=False)
    app.include_router(models_router, include_in_schema=False)
    app.include_router(jobs_router, include_in_schema=False)
    app.include_router(chem_router, include_in_schema=False)
    app.include_router(admin_router, include_in_schema=False)
    app.include_router(views_router, include_in_schema=False)

    # ---- 管理后台静态页面 ----
    if ADMIN_UI_DIR.is_dir():
        class _RevalidatingStaticFiles(StaticFiles):
            # 入口 index.html 保持 no-store；带 ?v= 的静态资源由 ETag 校验，
            # 重复访问返回 304（0 字节正文），且不使用 immutable 长缓存：
            # core/app.js?v=... 内的相对 ES Module import 不带 ?v=，长缓存会导致改代码后旧模块驻留。
            async def get_response(self, path, scope):
                resp = await super().get_response(path, scope)
                resp.headers["Cache-Control"] = "public, max-age=0, must-revalidate"
                return resp

        app.mount("/admin/assets", _RevalidatingStaticFiles(directory=str(ADMIN_UI_DIR)), name="admin-assets")

    @app.get("/admin", include_in_schema=False)
    @app.get("/admin/", include_in_schema=False)
    async def admin_index():
        index = ADMIN_UI_DIR / "index.html"
        if not index.is_file():
            return JSONResponse(status_code=503, content={"ok": False, "error": "管理后台静态文件缺失"})
        return FileResponse(str(index), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    # ---- 通用 OAuth 2.1 登录界面（本地集成 oauth-web/oauth21 生产产物） ----
    AUTH_UI_DIR = ADMIN_UI_DIR / "auth"
    if AUTH_UI_DIR.is_dir():
        app.mount("/auth/assets", StaticFiles(directory=str(AUTH_UI_DIR / "assets")), name="auth-assets")

    @app.get("/auth", include_in_schema=False)
    @app.get("/auth/", include_in_schema=False)
    @app.get("/auth/{rest:path}", include_in_schema=False)
    async def auth_spa(rest: str = ""):
        if not AUTH_UI_DIR.is_dir():
            return JSONResponse(status_code=503, content={"ok": False, "error": "通用登录界面缺失"})
        candidate = (AUTH_UI_DIR / rest).resolve() if rest else None
        if candidate and candidate.is_file() and str(candidate).startswith(str(AUTH_UI_DIR.resolve())):
            return FileResponse(str(candidate), headers={"Cache-Control": "no-store"})
        index = AUTH_UI_DIR / "index.html"
        return FileResponse(str(index), media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    def _is_admin_login_api(rest: str) -> bool:
        """判断代理路径是否属于登录认证接口（日志来源按模型服务后台 model-admin 记为「模型服务后台」）。

        管理后台的云端登录通过本地同源 iframe 加载 /auth/mini-login（oauth-web 静态页），
        登录/注册/校验/二维码等交互走 /api/oauth2.1/... 与 /api/auth/v1/...、/api/user/v1/...、/api/verify/v1/...；
        其它 /api/... 代理（若存在）仍按本地模型服务 model-service 记。
        """
        path = "/" + str(rest or "").strip("/")
        prefixes = ("/oauth2.1/", "/auth/v1/", "/user/v1/", "/verify/v1/")
        return any(path.startswith(p) for p in prefixes)

    # ---- 同源 /api 代理：让本地集成的 oauth21 登录页直连当前云端地址 ----
    # 只转发到 cloud_sync.server()（由固定公开地址发现控制），不接受任意目标 URL。
    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"], include_in_schema=False)
    async def cloud_api_proxy(rest: str, request: Request):
        global _CLOUD_CLOCK_OFFSET_MS
        # 登录前端埋点上报：云端无对应端点，本地直接吞掉，避免控制台无意义 404
        if rest.strip("/") == "v1/client-error":
            return Response(status_code=204)
        base = cloud_sync.server()
        target = base + "/api/" + rest
        if request.url.query:
            target += "?" + request.url.query
        headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in ("host", "content-length", "accept-encoding", "connection")
        }
        parsed = urllib.parse.urlparse(base)
        headers["host"] = parsed.netloc
        headers["origin"] = base
        headers["referer"] = base + "/auth/"
        # 来源标记：本地模型服务内嵌登录页发出的请求（含 oauth21 登录/失败等）由云端记为
        # model-admin（管理后台登录）或 model-service（服务普通出站），管理后台登录日志据此
        # 与网页端区分；调用方自带时不覆盖。
        proxy_client = cloud_sync.ADMIN_LOGIN_CLIENT if _is_admin_login_api(rest) else cloud_sync.LOGIN_CLIENT
        headers.setdefault("x-retrosyn-client", proxy_client)
        body = await request.body()
        is_oauth_json = ("/" + rest.strip("/")).startswith("/oauth2.1/") and "json" in headers.get("content-type", "").lower()
        retried = False
        for _ in range(2):
            offset = _CLOUD_CLOCK_OFFSET_MS if is_oauth_json else 0
            send_body = (_shift_body_timestamp(body, offset or 0) or body) if is_oauth_json else body
            t0 = time.time()
            try:
                # 复用模块级连接池，避免每条 /api/* 请求重新握手
                resp = await _proxy_client.request(request.method, target, headers=headers, content=send_body)
            except httpx.HTTPError as exc:
                return JSONResponse(status_code=502, content={"ok": False, "error": f"云端连接失败：{type(exc).__name__}"})
            date_ms = _http_date_ms(resp.headers.get("date", ""))
            if date_ms is not None:
                # HTTP Date 精度 1 秒，用半程 RTT 抵消网络延迟，持续校准云端时钟偏移
                _CLOUD_CLOCK_OFFSET_MS = date_ms + int((time.time() - t0) * 500) - int(time.time() * 1000)
            # 客户端时钟偏差导致 400 时，按响应 Date 校正时间戳后自动重试一次。
            # timestamp 校验发生在 nonce 写库之前，同一 nonce 可安全复用；防重放强度不变。
            if (is_oauth_json and not retried and resp.status_code == 400
                    and date_ms is not None and _TIME_ERR_BYTES in resp.content
                    and _shift_body_timestamp(body, _CLOUD_CLOCK_OFFSET_MS or 0)):
                retried = True
                continue
            break
        out = [
            (k.encode("latin-1"), v.encode("latin-1"))
            for k, v in resp.headers.items()
            if k.lower() not in ("content-encoding", "content-length", "transfer-encoding", "connection", "set-cookie")
        ]
        for cookie in resp.headers.get_list("set-cookie"):
            # 去掉上游 Domain，否则浏览器会拒收非本机的 Cookie
            parts = [p for p in cookie.split(";") if not p.strip().lower().startswith("domain=")]
            out.append((b"set-cookie", ";".join(parts).encode("latin-1")))
        result = Response(content=resp.content, status_code=resp.status_code)
        result.raw_headers = out
        return result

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
        from app.api.views import start_view_clock

        start_view_clock()
        threading.Thread(target=_bootstrap, name="gateway-bootstrap", daemon=True).start()

    return app


app = create_app()
