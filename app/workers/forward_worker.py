"""独立正向模型常驻 worker 进程（由网关 ModelManager 按需拉起，只绑 127.0.0.1）。

与 `model_worker.py` 一样，在单线程阶段完成权重加载后再起 HTTP：
    python -m app.workers.forward_worker --forward forward_pistachio --port 8114 --state-file data/state/worker-forward_pistachio.json

提供的端点：
    GET  /health        健康检查（免 token）
    GET  /status        加载状态与进度
    POST /predict       单组前体 → top-k 预测产物（可选 product 做命中校验）
    POST /predict/batch 多组前体分块预测（供逆向 worker 的可行性过滤代理）
    POST /score         对已有路线各步做可行性评分
    POST /shutdown      优雅退出
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"
for _p in (str(ROOT), str(CORE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from app.workers.model_worker import (  # noqa: E402
    StateWriter,
    _friendly_error,
    _release_cuda_if_oom,
    _worker_token,
)


def _boot_config_value(short_name: str) -> str:
    """读取 Web 设置（rs:<NAME>），兼容旧版 env:RETROSIN_<NAME>。"""
    try:
        import sqlite3

        db = ROOT / "data" / "infer.sqlite3"
        if db.is_file():
            con = sqlite3.connect("file:" + db.as_posix() + "?mode=ro", uri=True, timeout=1.0)
            try:
                for key in ("rs:" + short_name, "env:RETROSIN_" + short_name):
                    row = con.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
                    if row:
                        import json

                        val = json.loads(row[0]) if isinstance(row[0], str) else row[0]
                        return str(val or "").strip()
            finally:
                con.close()
    except Exception:  # noqa: BLE001
        pass
    return ""


class ForwardHost:
    def __init__(self, key: str, path: str, on_phase: Any = None) -> None:
        self.key = key
        self.path = path
        self.model: Any = None
        self.state = "idle"  # idle | loading | ready | failed
        self.phase = ""
        self.error = ""
        self.progress = 0.0
        self.load_seconds = 0.0
        self.started_at = 0.0
        self._stage_started_at = 0.0
        self._phase_from = 0.0
        self._phase_to = 0.0
        self._phase_est = 0.0
        self.on_phase = on_phase
        self._lock = threading.Lock()
        self._inference_lock = threading.Lock()

    def _begin_phase(self, text: str, lo: float, hi: float, est: float) -> None:
        """记录阶段与插值区间（只改内存，不写文件）；阶段切换时通过 on_phase 写一次状态文件，
        网关用 phase_from/to/est + phase_started_at 在两次写入之间平滑推进进度，无需心跳线程。"""
        self.phase = text
        self.progress = float(lo)
        self._phase_from = float(lo)
        self._phase_to = float(hi)
        self._phase_est = float(est)
        self._stage_started_at = time.time()
        if self.on_phase:
            try:
                self.on_phase()
            except Exception:  # noqa: BLE001
                pass

    def _progress_now(self) -> float:
        if self.state == "ready":
            return 100.0
        if self.state != "loading" or not self.started_at:
            return float(self.progress)
        lo, hi, est = self._phase_from, self._phase_to, self._phase_est
        if hi <= lo or est <= 0:
            return float(self.progress)
        base = self._stage_started_at or self.started_at
        elapsed = max(0.0, time.time() - base)
        if elapsed <= est:
            frac = 0.7 * (elapsed / max(est, 0.001))
        else:
            frac = 1.0 - 0.3 * math.exp(-(elapsed - est) / max(est * 0.6, 1.0))
        return min(hi, lo + (hi - lo) * frac)

    def load(self) -> None:
        self.state = "loading"
        self.error = ""
        self.started_at = time.time()
        self._begin_phase("导入正向模型依赖（retrochimera / torch）", 2.0, 28.0, 9.0)
        from retrochimera import ForwardChimeraDeNovoModel

        # 防御：若 worker 以 pythonw 启动，把 loky 子进程解释器换成 python.exe
        try:
            from app.services.proc import fix_loky_executable

            fix_loky_executable()
        except Exception:  # noqa: BLE001
            pass
        # Windows 上 loky 默认 8 个规范化子进程与规则子进程并存时偶发被系统终止，
        # 正向请求并发低，2 个进程足够且稳定（Web「设置 · 正向规范化子进程」可调整）。
        raw_canon = _boot_config_value("FORWARD_CANON_WORKERS")
        canon_workers = max(1, int(raw_canon or 2))
        self._begin_phase(f"加载正向模型权重：{os.path.basename(self.path)}", 30.0, 92.0, 8.0)
        model = ForwardChimeraDeNovoModel(
            model_dir=self.path,
            canonicalization_processes=canon_workers,
        )
        self.model = model
        self.load_seconds = round(time.time() - self.started_at, 1)
        self.progress = 100.0
        self._phase_from = 100.0
        self._phase_to = 100.0
        self._phase_est = 0.0
        self.phase = ""
        self.state = "ready"

    def unload(self) -> None:
        with self._inference_lock:
            self.model = None
            self.state = "idle"
            self.error = ""
            self.progress = 0.0
            self.phase = ""
            self.load_seconds = 0.0
            self.started_at = 0.0
            self._stage_started_at = 0.0
            self._phase_from = 0.0
            self._phase_to = 0.0
            self._phase_est = 0.0
        _release_cuda_if_oom(RuntimeError("out of memory"))

    def status(self) -> Dict[str, Any]:
        prog = round(self._progress_now(), 1)
        return {
            "ok": True,
            "key": self.key,
            "state": self.state,
            "load_seconds": self.load_seconds,
            "phase": self.phase,
            "progress": prog,
            "phase_from": round(self._phase_from, 1),
            "phase_to": round(self._phase_to, 1),
            "phase_est_s": self._phase_est,
            "phase_started_at": self._stage_started_at,
            "error": self.error,
            "loaded": self.state == "ready" and self.model is not None,
            "forward": {
                "key": self.key,
                "state": self.state,
                "load_seconds": self.load_seconds,
                "progress": prog,
                "error": self.error,
                "loaded": self.state == "ready" and self.model is not None,
            },
        }


def _release_cache() -> None:
    """释放 CUDA 缓存与垃圾对象，避免 WDDM 上缓存常驻吃掉十几 GB 内存。"""
    import gc

    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass


def build_app(host: ForwardHost, writer: StateWriter):
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse

    from app.services import forward_runtime as fr

    app = FastAPI(title="RetroSyn Forward Worker", version="0.2.0")
    started_at = time.time()

    @app.middleware("http")
    async def verify_worker_token(request: Request, call_next):
        token = _worker_token()
        if token and request.url.path != "/health":
            if request.headers.get("x-worker-token", "") != token:
                return JSONResponse(status_code=401, content={"ok": False, "error": "worker token 无效"})
        return await call_next(request)

    @app.get("/health")
    def health() -> Dict[str, Any]:
        return {"ok": True, "service": "retrosyn-forward-worker", "model": host.key, "pid": os.getpid()}

    @app.get("/status")
    def status() -> Dict[str, Any]:
        st = host.status()
        st.update({"pid": os.getpid(), "port": writer.port, "uptime": round(time.time() - started_at, 1)})
        return st

    def _ready_or_error():
        if host.state != "ready" or host.model is None:
            msg = f"正向模型未就绪（当前状态：{host.state}）"
            if host.error:
                msg += f"：{host.error}"
            return JSONResponse(status_code=409, content={"ok": False, "error": msg, "state": host.state})
        return None

    @app.post("/predict")
    def predict(body: Dict[str, Any]) -> Any:
        err = _ready_or_error()
        if err is not None:
            return err
        data = dict(body or {})
        try:
            top_k = max(1, min(int(data.get("top_k", 5) or 5), 50))
            with host._inference_lock:
                out = fr.forward_predict(
                    host.model,
                    data.get("reactants"),
                    top_k=top_k,
                    product=str(data.get("product") or ""),
                )
            out["forward_model"] = host.key
            return {"ok": True, "model": host.key, "forward": out}
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            _release_cuda_if_oom(exc)
            return JSONResponse(status_code=500, content={"ok": False, "error": _friendly_error(exc)})
        finally:
            _release_cache()

    @app.post("/predict/batch")
    def predict_batch(body: Dict[str, Any]) -> Any:
        err = _ready_or_error()
        if err is not None:
            return err
        data = dict(body or {})
        try:
            top_k = max(1, min(int(data.get("top_k", 5) or 5), 50))
            batches = data.get("batches") or []
            with host._inference_lock:
                preds = fr.predict_batches(host.model, batches, top_k=top_k)
            return {"ok": True, "model": host.key, "predictions": preds}
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            _release_cuda_if_oom(exc)
            return JSONResponse(status_code=500, content={"ok": False, "error": _friendly_error(exc)})
        finally:
            _release_cache()

    @app.post("/score")
    def score(body: Dict[str, Any]) -> Any:
        err = _ready_or_error()
        if err is not None:
            return err
        data = dict(body or {})
        try:
            top_k = max(1, min(int(data.get("top_k", 5) or 5), 50))
            with host._inference_lock:
                out = fr.score_steps(host.model, data.get("steps") or [], top_k=top_k)
            out["forward_model"] = host.key
            return {"ok": True, "model": host.key, "feasibility": out}
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            _release_cuda_if_oom(exc)
            return JSONResponse(status_code=500, content={"ok": False, "error": _friendly_error(exc)})
        finally:
            _release_cache()

    @app.post("/unload")
    def unload() -> Dict[str, Any]:
        host.unload()
        writer.write(host.status())
        return {"ok": True, **host.status()}

    @app.post("/shutdown")
    def shutdown() -> Dict[str, Any]:
        threading.Thread(target=lambda: os._exit(0), daemon=True).start()
        return {"ok": True}

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--forward", default="forward_pistachio")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--state-file", required=True)
    args = parser.parse_args()

    import logging

    logging.getLogger().setLevel(logging.WARNING)

    from app.services import model_runtime as mr

    if args.forward not in mr.FORWARD_MODELS:
        raise SystemExit(f"未知正向模型：{args.forward}")
    path = mr.FORWARD_MODELS[args.forward]["path"]
    if not (os.path.isdir(path) and os.listdir(path)):
        raise SystemExit(f"正向模型目录不存在或不完整：{path}")

    writer = StateWriter(Path(args.state_file), args.forward, args.port)
    host = ForwardHost(args.forward, path, on_phase=lambda: writer.write(host.status()))
    writer.write({**host.status(), "state": "loading", "phase": "准备加载正向模型", "progress": 0.0})
    print(f"[forward {args.forward}] 开始加载（端口 {args.port}）…", flush=True)
    try:
        host.load()
        writer.write(host.status())
        print(f"[forward {args.forward}] ✓ 就绪，用时 {host.load_seconds}s", flush=True)
    except Exception as exc:  # noqa: BLE001
        host.state = "failed"
        host.error = f"{type(exc).__name__}: {exc}"
        host.phase = ""
        host._phase_from = 0.0  # noqa: SLF001
        host._phase_to = 0.0  # noqa: SLF001
        host._phase_est = 0.0  # noqa: SLF001
        host._stage_started_at = 0.0  # noqa: SLF001
        host.progress = 0.0
        writer.write({**host.status(), "traceback": traceback.format_exc()[-4000:]})
        print(f"[forward {args.forward}] ✕ 加载失败：{host.error}", flush=True)
        traceback.print_exc()

    app = build_app(host, writer)
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
