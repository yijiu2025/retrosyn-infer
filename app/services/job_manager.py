"""作业管理器：每模型一个 FIFO 队列 + 单消费者线程（单 GPU 串行）。

- predict 优先于 search（同队列内高优先级先执行）
- 本地作业优先于社区任务（社区任务排队时让路；执行中被抢占则释放回队）
- client_request_id 幂等去重
- 支持同步等待（/v1/predict、/v1/search 用）与社区任务（source=community）
- 所有执行结果写入 SQLite usage_events（用量分析唯一数据源）
"""
from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from app import config
from app.errors import AppError
from app.services import access, catalog, event_log, model_manager, runtime_config, store, worker_client

_WORKER_TIMEOUT_SYNC = 300.0
_WORKER_TIMEOUT_SEARCH_EXTRA = 120.0


class Job:
    def __init__(
        self,
        job_id: str,
        kind: str,
        params: Dict[str, Any],
        model: str,
        source: str,
        user: Optional[Dict[str, Any]],
        client_request_id: Optional[str] = None,
        wait_event: Optional[threading.Event] = None,
    ) -> None:
        self.job_id = job_id
        self.kind = kind
        self.params = dict(params or {})
        self.model = model
        self.source = source
        self.user = user or {"id": None, "name": "local"}
        self.client_request_id = client_request_id
        self.status = "queued"  # queued | running | done | failed | cancelled
        self.progress: Dict[str, Any] = {"phase": "排队中", "percent": 0, "elapsed_s": 0}
        self.logs: List[Dict[str, Any]] = []
        self.result: Any = None
        self.error: Optional[str] = None
        self.error_code: Optional[str] = None
        self.created_at = time.time()
        self.started_at: Optional[float] = None
        self.finished_at: Optional[float] = None
        self.cancel_requested = False
        self.wait_event = wait_event
        self.lease_id: Optional[str] = None
        self.preempted = False

    def _load_seconds(self) -> float:
        try:
            slot = model_manager.manager.slots.get(self.model)
            return round(float(slot.load_seconds), 1) if slot else 0.0
        except Exception:  # noqa: BLE001
            return 0.0

    def snapshot(self) -> Dict[str, Any]:
        now = time.time()
        if self.status == "running" and self.started_at:
            progress = {**self.progress, "elapsed_s": round(now - self.started_at, 1)}
        else:
            progress = dict(self.progress)
        return {
            "job_id": self.job_id,
            "kind": self.kind,
            "status": self.status,
            "model": self.model,
            "source": self.source,
            "progress": progress,
            "logs": self.logs[-30:],
            "result": self.result,
            "error": self.error,
            "error_code": self.error_code,
            "client_request_id": self.client_request_id,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": round(max(0.0, ((self.finished_at or now) - (self.started_at or self.created_at))) * 1000.0, 1),
            "load_seconds": self._load_seconds(),
            "user": self.user.get("name") if isinstance(self.user, dict) else None,
        }


def build_predict_result(model: str, raw: List[Dict[str, Any]], target_smiles: str) -> Dict[str, Any]:
    reactions = []
    for item in raw or []:
        reaction = item.get("reaction") or ""
        if ">>" in reaction:
            reactants_part, product = reaction.split(">>", 1)
            reactants = [p for p in reactants_part.split(".") if p]
        else:
            reactants, product = [], reaction
        reactions.append(
            {
                "reaction": reaction,
                "reactants": reactants,
                "product": product or target_smiles,
                "probability": float(item.get("probability", 0.0) or 0.0),
            }
        )
    return {"model": model, "target": target_smiles, "reactions": reactions, "results": reactions}


class _ModelQueue:
    def __init__(self, job_manager: "JobManager", model: str) -> None:
        self.jm = job_manager
        self.model = model
        self._cond = threading.Condition()
        self._high: List[Job] = []
        self._low: List[Job] = []
        self._thread: Optional[threading.Thread] = None
        self._running: Optional[Job] = None
        self.started = False

    def start(self) -> None:
        with self._cond:
            if self.started:
                return
            self.started = True
            self._thread = threading.Thread(target=self._loop, name=f"jobq-{self.model}", daemon=True)
            self._thread.start()

    def put(self, job: Job) -> None:
        with self._cond:
            if job.kind == "predict":
                self._high.append(job)
            else:
                self._low.append(job)
            self._cond.notify()

    def pending_count(self) -> int:
        with self._cond:
            return len(self._high) + len(self._low)

    def running_job(self) -> Optional[Job]:
        with self._cond:
            return self._running

    def _pop_next(self) -> Optional[Job]:
        with self._cond:
            while True:
                self._high = [j for j in self._high if not j.cancel_requested]
                self._low = [j for j in self._low if not j.cancel_requested]
                local_high = [j for j in self._high if j.source != "community"]
                local_low = [j for j in self._low if j.source != "community"]
                pick: Optional[Job] = None
                if local_high:
                    pick = local_high[0]
                    self._high.remove(pick)
                elif local_low:
                    pick = local_low[0]
                    self._low.remove(pick)
                elif self._high:
                    pick = self._high[0]
                    self._high.remove(pick)
                elif self._low:
                    pick = self._low[0]
                    self._low.remove(pick)
                if pick is not None:
                    return pick
                self._cond.wait(timeout=0.5)

    def mark_running(self, job: Optional[Job]) -> None:
        with self._cond:
            self._running = job
        self.jm._set_running(self.model, job)  # noqa: SLF001

    def _loop(self) -> None:
        while True:
            job = self._pop_next()
            if job.cancel_requested:
                self.jm._finish_cancelled(job)  # noqa: SLF001
                continue
            self.mark_running(job)
            try:
                self.jm._execute(job)  # noqa: SLF001
            except Exception as exc:  # noqa: BLE001 - 兜底，_execute 内部已处理
                self.jm._fail(job, f"{type(exc).__name__}: {exc}", "INTERNAL")  # noqa: SLF001
            finally:
                self.mark_running(None)


class JobManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: Dict[str, Job] = {}
        self._by_client_id: Dict[str, str] = {}
        self._queues: Dict[str, _ModelQueue] = {}
        self._running: Dict[str, Optional[Job]] = {}
        self._prune_started = False
        self.preempt_hook: Optional[Callable[[Job], None]] = None

    # ------------------------------------------------------------------ 内部
    def _set_running(self, model: str, job: Optional[Job]) -> None:
        with self._lock:
            self._running[model] = job

    def _queue(self, model: str) -> _ModelQueue:
        with self._lock:
            q = self._queues.get(model)
            if q is None:
                q = _ModelQueue(self, model)
                self._queues[model] = q
                self._start_prune()
            q.start()
            return q

    def _start_prune(self) -> None:
        if self._prune_started:
            return
        self._prune_started = True

        def _loop() -> None:
            while True:
                time.sleep(60)
                try:
                    self.prune()
                except Exception:  # noqa: BLE001
                    pass

        threading.Thread(target=_loop, name="job-prune", daemon=True).start()

    def prune(self) -> None:
        ttl = config.job_ttl_s()
        cutoff = time.time() - ttl
        with self._lock:
            stale = [
                jid
                for jid, job in self._jobs.items()
                if job.finished_at and job.finished_at < cutoff and job.source != "community"
            ]
            for jid in stale:
                job = self._jobs.pop(jid, None)
                if job and job.client_request_id:
                    self._by_client_id.pop(job.client_request_id, None)

    # ------------------------------------------------------------------ 提交
    def submit(
        self,
        kind: str,
        params: Dict[str, Any],
        *,
        model: Optional[str] = None,
        source: str = "api",
        user: Optional[Dict[str, Any]] = None,
        client_request_id: Optional[str] = None,
        wait: bool = False,
        job_id: Optional[str] = None,
        lease_id: Optional[str] = None,
    ) -> Job:
        if kind not in ("predict", "search", "feasibility", "forward"):
            raise AppError("kind 仅支持 predict / search / feasibility / forward", 400, "BAD_KIND")
        params = dict(params or {})
        smiles = str(params.get("smiles") or params.get("targetSmiles") or "").strip()
        if not smiles and kind not in ("feasibility", "forward"):
            raise AppError("smiles 不能为空", 400, "MISSING_SMILES")
        if smiles:
            params["smiles"] = smiles
        if kind == "search":
            params.setdefault("max_routes", 5)
            params.setdefault("max_calls", 60)
            params.setdefault("time_limit", 120)
            params.setdefault("max_depth", 3)
            # algorithm 由 preset 决定（resolve_search_params），此处不能注入 retro_star 默认值，
            # 否则会把 broad/mcts/pdvn 等预设的算法覆盖掉。
        elif kind == "feasibility":
            if not params.get("steps") and params.get("smiles") and params.get("reactants"):
                params["steps"] = [{"step_index": 1, "product": params["smiles"], "reactants": params["reactants"]}]
            if not params.get("steps"):
                raise AppError("feasibility 需要 steps 或 smiles + reactants", 400, "MISSING_STEPS")
        elif kind == "forward":
            reactants = params.get("reactants")
            if isinstance(reactants, str):
                reactants = [p.strip() for p in reactants.split(".") if p.strip()]
            if not reactants:
                raise AppError("reactants 不能为空", 400, "MISSING_REACTANTS")
            params["reactants"] = list(reactants)

        preferred_model = model or params.get("model")
        if kind in ("forward", "feasibility") and source != "community":
            # 正向预测 / 路线可行性评分只依赖独立正向模型（可通过 model 参数指定，默认该模型）
            if preferred_model and preferred_model != catalog.FORWARD_MODEL.key:
                raise AppError(
                    f"mode={kind} 仅支持独立正向模型 {catalog.FORWARD_MODEL.key}。",
                    400,
                    "MODEL_KIND_MISMATCH",
                )
            model_key = access.resolve_model(catalog.FORWARD_MODEL.key, kind=kind)
        elif kind == "forward":
            raise AppError("社区任务仅支持逆合成模型，不支持独立正向预测", 403, "MODEL_NOT_REGISTERED")
        elif source == "community":
            # 社区任务只能用本节点已注册（且硬件可运行）的模型，由后台按注册信息调度
            from app.services import provider_agent

            registered = provider_agent.agent.registered_models()
            if kind == "feasibility" and not preferred_model:
                preferred_model = model_manager.manager.forward_owner()
            if not preferred_model or preferred_model not in registered:
                raise AppError(
                    f"社区任务模型 {preferred_model or '(空)'} 不在本节点已注册模型中（注册：{', '.join(registered) or '无'}）",
                    403,
                    "MODEL_NOT_REGISTERED",
                )
            model_key = preferred_model
        else:
            # 本地调用：model 参数须落在 GET /v1/models/available 返回的已启动模型内；
            # 未启动模型直接报错，不自动加载。
            model_key = access.resolve_model(preferred_model, kind=kind)
        if model_key not in model_manager.manager.slots:
            raise AppError(f"未知模型：{model_key}（可选：{', '.join(catalog.reverse_keys())}）", 400, "UNKNOWN_MODEL")
        params.pop("model", None)

        with self._lock:
            if client_request_id and client_request_id in self._by_client_id:
                existing = self._jobs.get(self._by_client_id[client_request_id])
                if existing is not None:
                    return existing
            jid = job_id or uuid.uuid4().hex
            if jid in self._jobs:
                jid = uuid.uuid4().hex
            event = threading.Event() if wait else None
            job = Job(
                jid,
                kind,
                params,
                model_key,
                source,
                user,
                client_request_id,
                wait_event=event,
            )
            job.lease_id = lease_id
            self._jobs[jid] = job
            if client_request_id:
                self._by_client_id[client_request_id] = jid

        q = self._queue(model_key)
        q.put(job)

        # 本地优先：社区任务执行中来了本地任务 → 通知 provider agent 释放
        if source != "community":
            running = q.running_job()
            if running is not None and running.source == "community":
                running.preempted = True
                hook = self.preempt_hook
                if hook:
                    threading.Thread(target=hook, args=(running,), daemon=True).start()
        return job

    def wait(self, job: Job, timeout: float) -> Job:
        if job.wait_event is not None:
            job.wait_event.wait(timeout=timeout)
        return job

    # ------------------------------------------------------------------ 执行
    def _record(self, job: Job, status: str) -> None:
        q_ms = 0.0
        if job.started_at:
            q_ms = max(0.0, (job.started_at - job.created_at) * 1000.0)
        d_ms = 0.0
        if job.finished_at:
            d_ms = max(0.0, (job.finished_at - (job.started_at or job.created_at)) * 1000.0)
        try:
            if job.started_at and status in ("done", "failed"):
                model_manager.manager.record_call(job.model, d_ms)
        except Exception:  # noqa: BLE001
            pass
        try:
            store.record_usage(
                model=job.model,
                kind=job.kind,
                source=job.source,
                status=status,
                duration_ms=d_ms,
                queue_ms=q_ms,
                error=job.error,
                job_id=job.job_id,
                user=job.user,
            )
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _log(job: Job, level: str, message: str) -> None:
        job.logs.append({"ts": time.time(), "level": level, "message": message[:300]})
        if len(job.logs) > 60:
            del job.logs[:-60]

    def _finish_cancelled(self, job: Job) -> None:
        job.status = "cancelled"
        job.finished_at = time.time()
        job.progress = {"phase": "已取消", "percent": 0, "elapsed_s": 0}
        self._log(job, "warn", "作业已取消")
        self._record(job, "cancelled")
        if job.wait_event:
            job.wait_event.set()

    def _fail(self, job: Job, message: str, code: str) -> None:
        job.status = "failed"
        job.error = message
        job.error_code = code
        job.finished_at = time.time()
        job.progress = {**job.progress, "phase": "失败", "percent": 100}
        self._log(job, "error", message)
        self._record(job, "failed")
        if job.wait_event:
            job.wait_event.set()
        if job.source != "community":
            event_log.log_event("warn", "job", f"作业失败 {job.job_id[:8]}（{job.model} {job.kind}）：{message[:200]}")

    def _execute(self, job: Job) -> None:
        manager = model_manager.manager
        job.status = "running"
        job.started_at = time.time()
        job.progress = {"phase": "准备执行", "percent": 1, "elapsed_s": 0}
        self._log(job, "info", f"开始执行 {job.kind}（模型 {job.model}）")
        manager.acquire(job.model)
        try:
            # 1) 模型未就绪：懒加载（或明确失败）
            if not manager.is_ready(job.model):
                if not runtime_config.get("lazy_load"):
                    if job.kind == "forward":
                        raise AppError(
                            "独立正向模型未就绪 —— 请在管理后台「正向模型」卡片点「加载」",
                            503,
                            "FORWARD_NOT_READY",
                        )
                    raise AppError(
                        f"模型未就绪（{job.model} 当前未启动）—— "
                        "请先 GET /v1/models/available 获取已启动的可用模型，或在管理后台加载该模型；"
                        "未启动模型不会自动加载。",
                        503,
                        "MODEL_NOT_READY",
                    )
                job.progress = {"phase": f"等待加载模型 {job.model}", "percent": 5, "elapsed_s": round(time.time() - job.started_at, 1)}
                event_log.log_event("info", "job", f"作业 {job.job_id[:8]} 需要加载模型 {job.model}（懒加载）")
                try:
                    manager.load(job.model, reason="lazy")
                except AppError as exc:
                    raise AppError(f"模型加载失败：{exc.message}", 503, "MODEL_LOAD_FAILED") from exc
                self._log(job, "info", f"模型 {job.model} 加载完成")

            if job.cancel_requested or job.preempted:
                self._finish_cancelled(job)
                return

            job.progress = {"phase": "推理中", "percent": 10, "elapsed_s": round(time.time() - job.started_at, 1)}
            port = manager.worker_port(job.model)
            params = dict(job.params)

            if job.kind == "forward":
                out = worker_client.call_worker(
                    manager.worker_port(catalog.FORWARD_MODEL.key),
                    "/predict",
                    {
                        "reactants": params.get("reactants") or [],
                        "top_k": params.get("top_k", 5),
                        "product": params.get("product", ""),
                    },
                    timeout=_WORKER_TIMEOUT_SYNC,
                )
                job.result = out.get("forward") or {}
            elif job.kind == "predict":
                try:
                    num = max(1, min(int(params.get("num_results", 5)), 20))
                except (TypeError, ValueError):
                    num = 5
                out = worker_client.call_worker(
                    port, "/predict", {"smiles": params["smiles"], "num_results": num}, timeout=_WORKER_TIMEOUT_SYNC
                )
                job.result = build_predict_result(job.model, out.get("results") or [], params["smiles"])
            elif job.kind == "feasibility":
                manager.ensure_forward_ready(job.model)
                out = worker_client.call_worker(
                    manager.worker_port(catalog.FORWARD_MODEL.key),
                    "/score",
                    {"steps": params.get("steps") or [], "top_k": params.get("top_k", 5)},
                    timeout=_WORKER_TIMEOUT_SYNC,
                )
                feasibility = out.get("feasibility") or {}
                if isinstance(feasibility, dict):
                    feasibility.setdefault("model", job.model)
                job.result = feasibility
            else:
                # 预设优先展开：search_backend 保留为旧别名（cli → preset=fast），
                # 不再有独立引擎分叉，所有档位共用同一常驻 worker 与已加载模型。
                from app.services.model_runtime import resolve_search_params

                backend = str(params.pop("search_backend", "") or "").strip().lower()
                if "preset" not in params:
                    if backend == "cli":
                        params["preset"] = "fast"
                    elif backend == "resident" and "value_fn" not in params and "algorithm" not in params:
                        params["preset"] = "balanced"
                params, preset = resolve_search_params(params)
                params["preset"] = preset
                if params.get("use_forward_filter"):
                    manager.ensure_forward_ready(job.model)
                if config.env_bool("RETROSIN_KEEP_CLI_GRAPHS", False) and preset == "fast":
                    params["save_graph"] = True
                    params["cli_results_dir"] = str(config.data_dir() / "cli_search" / job.job_id)
                try:
                    limit = float(params.get("time_limit", 120) or 120)
                except (TypeError, ValueError):
                    limit = 120.0
                timeout = min(limit, 600.0) + _WORKER_TIMEOUT_SEARCH_EXTRA
                out = worker_client.call_worker(port, "/search", params, timeout=timeout)
                search = out.get("search") or {}
                if isinstance(search, dict):
                    search.setdefault("model", job.model)
                    search.setdefault("preset", preset)
                    if backend:
                        search.setdefault("search_backend", backend)
                job.result = search

            job.finished_at = time.time()
            if job.cancel_requested or job.preempted:
                job.status = "cancelled"
                job.error = "已取消" if not job.preempted else "被本地任务抢占，已释放"
                job.result = None
                job.progress = {"phase": "已取消", "percent": 0, "elapsed_s": round(job.finished_at - (job.started_at or job.finished_at), 1)}
                self._record(job, "cancelled")
            else:
                job.status = "done"
                job.progress = {"phase": "完成", "percent": 100, "elapsed_s": round(job.finished_at - (job.started_at or job.finished_at), 1)}
                self._log(job, "info", "执行完成")
                self._record(job, "done")
        except AppError as exc:
            self._fail(job, exc.message, exc.code)
        except Exception as exc:  # noqa: BLE001
            self._fail(job, f"{type(exc).__name__}: {exc}", "INTERNAL")
        finally:
            manager.release(job.model)
            job.finished_at = job.finished_at or time.time()
            manager.touch(job.model)
            if job.wait_event:
                job.wait_event.set()

    # ------------------------------------------------------------------ 查询
    def get(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> Optional[Job]:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            return None
        job.cancel_requested = True
        if job.status == "queued":
            job.status = "cancelled"
            job.finished_at = time.time()
            job.progress = {"phase": "已取消", "percent": 0, "elapsed_s": 0}
            self._record(job, "cancelled")
            if job.wait_event:
                job.wait_event.set()
        return job

    def list_jobs(self, status: str = "", kind: str = "", source: str = "", limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock:
            jobs = list(self._jobs.values())
        jobs.sort(key=lambda j: -j.created_at)
        out = []
        for job in jobs:
            if status and job.status != status:
                continue
            if kind and job.kind != kind:
                continue
            if source and job.source != source:
                continue
            snap = job.snapshot()
            snap.pop("result", None)
            snap.pop("logs", None)
            out.append(snap)
            if len(out) >= limit:
                break
        return out

    def running_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status == "running")

    def queued_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status == "queued")

    def queue_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            queues = list(self._queues.values())
            running = {k: (v.job_id if v else None) for k, v in self._running.items()}
        return {
            "queued": self.queued_count(),
            "running": self.running_count(),
            "pending_by_model": {q.model: q.pending_count() for q in queues},
            "running_by_model": running,
        }

    def has_local_work(self) -> bool:
        with self._lock:
            for job in self._jobs.values():
                if job.source != "community" and job.status in ("queued", "running"):
                    return True
        return False

    def cancel_community(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is not None:
            job.preempted = True
            job.cancel_requested = True

    def community_stats_today(self) -> Dict[str, int]:
        local_midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        claimed = done = failed = 0
        with self._lock:
            for job in self._jobs.values():
                if job.source != "community" or job.created_at < local_midnight:
                    continue
                claimed += 1
                if job.status == "done":
                    done += 1
                elif job.status == "failed":
                    failed += 1
        return {"claimed": claimed, "done": done, "failed": failed}


jobs = JobManager()
