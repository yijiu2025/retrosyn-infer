"""内存作业管理（RSIP v1 predict/search）。

模型加载在单线程/启动阶段完成；作业在线程中执行，结果保留在内存（TTL 简化版）。
生产可扩展为常驻模型进程 + Redis 队列；此处先打通 RSIP 契约。
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Any, Dict, Optional

from app.services.model_runtime import ModelHost

host = ModelHost()
_jobs: Dict[str, Dict[str, Any]] = {}
_lock = threading.Lock()


def _set(job_id: str, **patch: Any) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(patch)


_SEARCH_KEYS = {
    "smiles", "max_routes", "max_calls", "time_limit", "max_depth", "max_heavy_atoms",
    "value_fn", "purchasable", "required_materials", "use_forward_filter",
    "forward_top_k", "algorithm",
}


def _prune(ttl_seconds: float = 3600.0) -> None:
    """清理过期终态作业，避免内存无限增长。"""
    cutoff = time.time() - ttl_seconds
    with _lock:
        for job_id in [jid for jid, job in _jobs.items() if job.get("finished_at") and job["finished_at"] < cutoff]:
            _jobs.pop(job_id, None)


def submit(kind: str, params: dict, client_request_id: Optional[str] = None) -> dict:
    """提交作业，立即返回 job_id；后台线程执行。"""
    job_id = uuid.uuid4().hex
    _prune()
    with _lock:
        if client_request_id:
            for existing in _jobs.values():
                if existing.get("client_request_id") == client_request_id:
                    return {"job_id": existing["job_id"], "status": existing["status"]}
        _jobs[job_id] = {
            "job_id": job_id,
            "kind": kind,
            "status": "queued",
            "progress": {"phase": "queued", "percent": 0, "elapsed_s": 0},
            "logs": [],
            "result": None,
            "error": None,
            "client_request_id": client_request_id,
            "started_at": None,
            "finished_at": None,
            "cancel_requested": False,
        }

    def run() -> None:
        _set(job_id, status="running", started_at=time.time(), progress={"phase": "running", "percent": 1, "elapsed_s": 0})
        try:
            if host.state != "ready":
                raise RuntimeError(f"模型未就绪（当前状态：{host.state}）—— 先调用 POST /v1/models/load")
            if kind == "predict":
                smiles = params.get("smiles") or params.get("targetSmiles")
                if not smiles:
                    raise ValueError("smiles 不能为空")
                out = host.predict(str(smiles), int(params.get("num_results", 5)))
                reactions = []
                for item in out:
                    raw = item.get("reaction", "")
                    reactants, product = (raw.split(">>", 1) + [""])[:2] if ">>" in raw else ("", raw)
                    reactions.append({
                        "reaction": raw,
                        "reactants": [part for part in reactants.split(".") if part],
                        "product": product,
                        "probability": item.get("probability", 0),
                    })
                result = {"model": host.model_key, "reactions": reactions}
            elif kind == "search":
                smiles = params.get("smiles") or params.get("targetSmiles")
                if not smiles:
                    raise ValueError("smiles 不能为空")
                search_params = {k: v for k, v in params.items() if k in _SEARCH_KEYS}
                search_params["smiles"] = smiles
                result = host.search(search_params)
            else:
                raise ValueError(f"未知作业类型: {kind}")
            finished = time.time()
            with _lock:
                job = _jobs.get(job_id)
                if job and job.get("cancel_requested"):
                    job.update(status="cancelled", finished_at=finished)
                elif job:
                    job.update(status="done", result=result, finished_at=finished,
                               progress={"phase": "done", "percent": 100, "elapsed_s": round(finished - (job.get("started_at") or finished), 1)})
        except Exception as exc:  # noqa: BLE001
            finished = time.time()
            _set(job_id, status="failed", error=str(exc), finished_at=finished,
                 progress={"phase": "failed", "percent": 100, "elapsed_s": round(finished - (_jobs.get(job_id, {}).get("started_at") or finished), 1)})

    threading.Thread(target=run, name=f"job-{job_id[:8]}", daemon=True).start()
    return {"job_id": job_id, "status": "queued"}


def get(job_id: str) -> Optional[dict]:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return None
        snapshot = dict(job)
        if snapshot.get("status") == "running" and snapshot.get("started_at"):
            snapshot["progress"] = {
                **snapshot.get("progress", {}),
                "elapsed_s": round(time.time() - snapshot["started_at"], 1),
            }
        return snapshot


def cancel(job_id: str) -> Optional[dict]:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return None
        job["cancel_requested"] = True
        if job["status"] in ("queued", "running"):
            job["status"] = "cancelled"
            job["finished_at"] = time.time()
        return dict(job)
