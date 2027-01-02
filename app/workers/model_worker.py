"""单模型常驻 worker 进程（由网关 ModelManager 按需拉起，不直接对用户暴露）。

启动顺序（Windows spawn 约束）：
    1. 进程起来仍单线程 → 应用规则进程数补丁 → 加载逆向模型（此时 spawn 规则子进程安全）
    2. 加载完再起 HTTP（uvicorn）
所以「加载模型」必须在进程单线程阶段完成，这也是为什么每个模型一个独立进程。

用法（网关自动拉起）：
    python -m app.workers.model_worker --model uspto50k --port 8111 --state-file data/state/worker-uspto50k.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Dict, Optional

# 中文路径与中文日志兼容：所有 worker / 规则子进程统一 UTF-8 模式
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"
for _p in (str(ROOT), str(CORE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 顶层只放轻量 import：规则子进程 spawn 时会以 __mp_main__ 重新 import 本模块，
# 这里不要 import torch / retrochimera / fastapi。
_WORKER_TOKEN_ENV = "RETROSIN_WORKER_TOKEN"


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, str(path))
    except Exception:  # noqa: BLE001
        pass


class StateWriter:
    """把 worker 状态原子写入 state 文件（网关加载期间靠它拿进度）。"""

    def __init__(self, path: Path, model_key: str, port: int) -> None:
        self.path = path
        self.model_key = model_key
        self.port = port
        self.started_at = time.time()
        self._lock = threading.Lock()

    def write(self, payload: Dict[str, Any]) -> None:
        with self._lock:
            data = dict(payload)
            data.setdefault("pid", os.getpid())
            data.setdefault("port", self.port)
            data.setdefault("model", self.model_key)
            data.setdefault("service", "retrosyn-infer-worker")
            data["updated_at"] = time.time()
            data["started_at"] = self.started_at
            _atomic_write_json(self.path, data)

    def write_from_host(self, host, **extra: Any) -> None:
        payload: Dict[str, Any] = {
            "state": host.state,
            "model": host.model_key or self.model_key,
            "phase": host.phase,
            "error": host.error,
            "progress": round(float(host._progress_now()), 1),  # noqa: SLF001
            "load_seconds": host.load_seconds,
            # 阶段插值元数据：网关在两次状态写入之间用它们把进度平滑推进（不依赖 worker 线程心跳，
            # 避免 Windows spawn 规则子进程时因进程内已有线程而死锁）
            "phase_from": round(float(getattr(host, "_phase_from", 0.0) or 0.0), 1),
            "phase_to": round(float(getattr(host, "_phase_to", 0.0) or 0.0), 1),
            "phase_est_s": float(getattr(host, "_phase_est", 0.0) or 0.0),
            "phase_started_at": float(getattr(host, "_stage_started_at", 0.0) or 0.0),
        }
        payload.update(extra)
        self.write(payload)


def _worker_token() -> str:
    return (os.environ.get(_WORKER_TOKEN_ENV) or "").strip()



def _is_oom(exc: Exception) -> bool:
    text = f"{type(exc).__name__}: {exc}".lower()
    return "out of memory" in text or "outofmemory" in text


def _release_cuda_if_oom(exc: Exception) -> None:
    """CUDA OOM 后释放缓存，避免显存一直被 torch 缓存占着导致后续请求全部 OOM。"""
    if not _is_oom(exc):
        return
    try:
        import gc
        import torch

        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass


def _friendly_error(exc: Exception) -> str:
    if _is_oom(exc):
        return (
            "显存不足（CUDA out of memory）：当前显卡显存不足以同时跑该请求。"
            "可尝试：① 降低 max_routes / max_calls / time_limit；② 多步搜索关闭「可行性过滤」（use_forward_filter=false）；"
            "③ 先卸载其它常驻模型释放显存。原始错误：" + f"{type(exc).__name__}: {exc}"[:300]
        )
    return str(exc)


def build_app(host, writer: StateWriter):
    """构建 worker 内部 HTTP 应用（只服务网关）。"""
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    app = FastAPI(title="RetroSyn Infer Worker", version="0.2.0")
    started_at = time.time()

    @app.middleware("http")
    async def verify_worker_token(request: Request, call_next):
        token = _worker_token()
        if token and request.url.path != "/health":
            provided = request.headers.get("x-worker-token", "")
            if provided != token:
                return JSONResponse(status_code=401, content={"ok": False, "error": "worker token 无效"})
        return await call_next(request)

    def _status_payload() -> Dict[str, Any]:
        st = host.status()
        st.update(
            {
                "ok": True,
                "pid": os.getpid(),
                "port": writer.port,
                "model": host.model_key or writer.model_key,
                "uptime": round(time.time() - started_at, 1),
            }
        )
        return st

    @app.get("/health")
    def health() -> Dict[str, Any]:
        return {"ok": True, "service": "retrosyn-infer-worker", "model": host.model_key, "pid": os.getpid()}

    @app.get("/status")
    def status() -> Dict[str, Any]:
        return _status_payload()

    def _ready_or_error():
        if host.state != "ready" or host._model is None:  # noqa: SLF001
            msg = f"模型未就绪（当前状态：{host.state}"
            if host.error:
                msg += f"，{host.error}"
            msg += "）"
            return JSONResponse(status_code=409, content={"ok": False, "error": msg, "state": host.state})
        return None

    @app.post("/predict")
    def predict(body: Dict[str, Any]) -> Any:
        err = _ready_or_error()
        if err is not None:
            return err
        smiles = str((body or {}).get("smiles") or "").strip()
        if not smiles:
            return JSONResponse(status_code=400, content={"ok": False, "error": "smiles 不能为空"})
        try:
            num_results = max(1, min(int(body.get("num_results", 5)), 20))
        except (TypeError, ValueError):
            num_results = 5
        try:
            results = host.predict(smiles, num_results)
            return {"ok": True, "model": host.model_key, "results": results}
        except Exception as exc:  # noqa: BLE001
            if host.state == "ready":
                traceback.print_exc()
            _release_cuda_if_oom(exc)
            return JSONResponse(status_code=500, content={"ok": False, "error": _friendly_error(exc)})

    @app.post("/search")
    def search(body: Dict[str, Any]) -> Any:
        err = _ready_or_error()
        if err is not None:
            return err
        data = dict(body or {})
        smiles = str(data.get("smiles") or "").strip()
        if not smiles:
            return JSONResponse(status_code=400, content={"ok": False, "error": "smiles 不能为空"})
        # 白名单从统一参数表派生（网关已收敛，这里仅作兜底，不再另维护一份）
        from app.schemas.infer import allowed_fields

        # save_graph / cli_results_dir 仅由网关在 CLI 等价模式注入，不对外暴露为请求参数
        allowed = set(allowed_fields("search")) | {"save_graph", "cli_results_dir"}
        params = {k: v for k, v in data.items() if k in allowed}
        params["smiles"] = smiles
        try:
            out = host.search(params)
            return {"ok": True, "model": host.model_key, "search": out}
        except Exception as exc:  # noqa: BLE001
            if host.state == "ready":
                traceback.print_exc()
            _release_cuda_if_oom(exc)
            return JSONResponse(status_code=500, content={"ok": False, "error": _friendly_error(exc)})

    @app.post("/shutdown")
    def shutdown() -> Dict[str, Any]:
        def _later() -> None:
            time.sleep(0.2)
            try:
                from app.services import model_runtime as mr

                mr.shutdown_rule_servers(host._model)  # noqa: SLF001
            except Exception:  # noqa: BLE001
                pass
            try:
                writer.path.unlink()
            except OSError:
                pass
            os._exit(0)  # noqa: SLF001

        threading.Thread(target=_later, name="worker-shutdown", daemon=True).start()
        return {"ok": True, "bye": True}

    # ---- 优雅退出：尽量回收规则子进程 ----
    def _install_exit_hooks() -> None:
        import atexit

        atexit.register(lambda: _safe_cleanup(host, writer))

    _install_exit_hooks()
    return app


def _safe_cleanup(host, writer: Optional[StateWriter] = None) -> None:
    try:
        from app.services import model_runtime as mr

        mr.shutdown_rule_servers(host._model)  # noqa: SLF001
    except Exception:  # noqa: BLE001
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="RetroSyn model worker")
    parser.add_argument("--model", required=True, help="模型 key（uspto50k / pistachio / uspto_full）")
    parser.add_argument("--port", type=int, required=True, help="内部监听端口（127.0.0.1）")
    parser.add_argument("--state-file", default="", help="状态文件路径（网关读取进度）")
    parser.add_argument("--rule-workers", type=int, default=0, help="规则子进程数（0=取环境变量）")
    args = parser.parse_args()

    from app import config

    os.environ.setdefault("RETROSIN_MODELS_DIR", str(config.models_dir()))
    state_path = Path(args.state_file) if args.state_file else (config.data_dir() / "state" / f"worker-{args.model}.json")
    writer = StateWriter(state_path, args.model, args.port)

    from app.services.rules_limit import apply_rule_worker_limit

    os.environ.setdefault("RETROSIN_LOAD_MODEL", args.model)
    workers = args.rule_workers if args.rule_workers > 0 else config.rule_workers()
    apply_rule_worker_limit(workers)
    if os.name != "nt":
        # Linux/macOS 默认 fork：在主进程安装补丁，规则子进程会继承已打补丁的
        # Rewrite.from_rdkit / RuleBase.load_from_file，从而命中解析缓存并上报真实进度。
        try:
            from app.services.rule_cache import install as _install_rule_cache

            _install_rule_cache()
        except Exception:  # noqa: BLE001
            pass

    import logging

    logging.getLogger().setLevel(logging.WARNING)

    from app.services import model_runtime as mr

    host = mr.ModelHost()
    writer.write({"state": "loading", "model": args.model, "phase": "准备加载模型", "progress": 0.0, "error": ""})
    print(f"[worker {args.model}] 开始加载（端口 {args.port}，规则子进程 {workers}）…", flush=True)

    def on_phase(_name: str, text: str) -> None:
        writer.write_from_host(host)
        print(f"[worker {args.model}]   · {text}", flush=True)

    try:
        host.load(args.model, on_phase=on_phase)
        writer.write_from_host(host)
        print(f"[worker {args.model}] ✓ 就绪，用时 {host.load_seconds}s", flush=True)
    except Exception as exc:  # noqa: BLE001
        host.state = "failed"
        host.error = f"{type(exc).__name__}: {exc}"
        host.phase = ""
        writer.write_from_host(host, traceback=traceback.format_exc()[-4000:])
        print(f"[worker {args.model}] ✕ 加载失败: {host.error}", flush=True)
        traceback.print_exc()

    # 正向模型已拆分为独立进程（app.workers.forward_worker），由 ModelManager 单独预加载。

    writer.write_from_host(host)

    app = build_app(host, writer)
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)


if __name__ == "__mp_main__":
    # Windows spawn 的规则子进程会重新导入本模块作为 __mp_main__；
    # 此时尚未 import 上游 retrochimera，先安装规则 SMARTS 解析缓存补丁。
    try:
        from app.services.rule_cache import install as _install_rule_cache

        _install_rule_cache()
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    from multiprocessing import freeze_support

    # 规则子进程 spawn 时会重新 import 本模块（作为 __mp_main__），freeze_support + 本守卫保证不会二次加载
    freeze_support()
    main()
