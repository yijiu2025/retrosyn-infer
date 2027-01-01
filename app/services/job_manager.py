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
from app.services import access, catalog, event_log, hardware, model_manager, runtime_config, store, worker_client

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
        # 异步 API 作业预扣的 Key 积分：失败/取消时按此额度退回（成功则实收）
        self.credit_charged = 0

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

    def pending_by_source(self) -> Dict[str, int]:
        """按来源统计当前排队中（未被取走且未取消）的作业数，用于繁忙度/负载快照。"""
        with self._cond:
            out: Dict[str, int] = {}
            for j in self._high + self._low:
                if j.cancel_requested:
                    continue
                src = str(j.source or "local")
                out[src] = out.get(src, 0) + 1
            return out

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

    def purge(self, job: Job) -> None:
        """作业对象已被回收：清掉队列里对它的残留引用，避免继续占内存。"""
        with self._cond:
            self._high = [j for j in self._high if j is not job]
            self._low = [j for j in self._low if j is not job]
            if self._running is job:
                self._running = None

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
                self.jm._notify_change()  # noqa: SLF001


class JobManager:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._jobs: Dict[str, Job] = {}
        self._by_client_id: Dict[str, str] = {}
        self._queues: Dict[str, _ModelQueue] = {}
        self._running: Dict[str, Optional[Job]] = {}
        self._prune_started = False
        self.preempt_hook: Optional[Callable[[Job], None]] = None
        # 队列状态变化钩子（入队/开始/结束）：provider_agent 用它尽快上报繁忙度
        self.change_hook: Optional[Callable[..., None]] = None
        # 社区作业今日统计计数（日结时间戳 + 计数），替代长期保留 Job 对象，避免内存只增不减
        self._comm_day = 0.0
        self._comm_stats: Dict[str, int] = {"claimed": 0, "done": 0, "failed": 0}

    # ------------------------------------------------------------------ 内部
    def _notify_change(self) -> None:
        hook = self.change_hook
        if hook is None:
            return
        try:
            hook()
        except Exception:  # noqa: BLE001 - 通知失败不影响主流程
            pass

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

    #: 社区已完成作业最多保留条数（超过后按完成时间最旧的先清，防止一天跑满大量社区任务时内存持续增长）
    COMMUNITY_KEEP_MAX = 200

    def _comm_roll_locked(self) -> Dict[str, int]:
        """跨天重置今日社区统计（调用方需持锁）。"""
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        if self._comm_day != midnight:
            self._comm_day = midnight
            self._comm_stats = {"claimed": 0, "done": 0, "failed": 0}
        return self._comm_stats

    def _comm_note(self, status: str) -> None:
        with self._lock:
            stats = self._comm_roll_locked()
            if status == "done":
                stats["done"] += 1
            elif status == "failed":
                stats["failed"] += 1
            elif status == "cancelled":
                stats["failed"] += 1

    def prune(self) -> None:
        ttl = config.job_ttl_s()
        cutoff = time.time() - ttl
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        with self._lock:
            # 社区作业：只看今日计数，不长期持有 Job 对象；
            # 已完成且早于今日（或超出保留上限的最旧记录）直接回收。
            stale = [
                jid
                for jid, job in self._jobs.items()
                if job.finished_at and job.finished_at < cutoff and job.source != "community"
            ]
            comm_done = sorted(
                (
                    (job.finished_at or job.created_at or 0.0, jid, job)
                    for jid, job in self._jobs.items()
                    if job.source == "community" and job.status in ("done", "failed", "cancelled")
                ),
                key=lambda x: x[0],
            )
            drop_ids = set(stale)
            # 跨天：把社区作业的累计计数保留在 _comm_stats，对象本身可安全回收
            excess = len(comm_done) - self.COMMUNITY_KEEP_MAX
            for ts, jid, job in comm_done:
                if ts < midnight or excess > 0:
                    drop_ids.add(jid)
                    if excess > 0:
                        excess -= 1
            dropped: List[Job] = []
            for jid in drop_ids:
                job = self._jobs.pop(jid, None)
                if job and job.client_request_id:
                    self._by_client_id.pop(job.client_request_id, None)
                if job is not None:
                    dropped.append(job)
            queues = {m: self._queues[m] for m in {j.model for j in dropped if j.model in self._queues}}
        # 锁外清理各模型队列里的残留引用（_ModelQueue 自带条件变量锁）
        for job in dropped:
            q = queues.get(job.model)
            if q is not None:
                q.purge(job)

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
        elif source == "admin":
            # 管理后台调试调用：模型由 debug_run 在提交前同步加载（不受 lazy_load 开关影响），
            # 不走对外 API 的「只允许已启动模型」限制，只为调试页服务。
            model_key = preferred_model or model_manager.manager.default_model()
        elif source == "community":
            # 社区任务：云端派单按「运行中模型优先、懒加载兜底」；这里放通本节点可运行的模型，
            # 是否已加载与内存是否足够在 _execute 里统一判断（不够/加载失败走可重试上报）
            from app.services import provider_agent

            registered = provider_agent.agent.registered_models()
            if kind == "feasibility" and not preferred_model:
                preferred_model = model_manager.manager.forward_owner()
            if not preferred_model:
                raise AppError("社区任务缺少模型标识", 400, "MODEL_NOT_REGISTERED")
            if preferred_model not in registered:
                # 懒加载开启时允许派发到「已安装且硬件可运行」的模型，执行前按内存校验再加载
                usable = set(registered)
                try:
                    if access.lazy_enabled():
                        usable |= set(access.lazy_models())
                except Exception:  # noqa: BLE001
                    pass
                if preferred_model not in usable:
                    raise AppError(
                        f"社区任务模型 {preferred_model} 不在本节点可运行模型中（注册：{', '.join(registered) or '无'}）",
                        403,
                        "MODEL_NOT_REGISTERED",
                    )
            model_key = preferred_model
        else:
            # 本地调用：已启动模型直接执行；懒加载开启时支持懒加载启动的模型放通（作业执行前自动加载）；
            # 懒加载关闭且没有已加载模型时由 access.resolve_model 直接报错。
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
            if source == "community":
                self._comm_roll_locked()["claimed"] += 1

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
        self._notify_change()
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
        if job.source == "community" and status in ("done", "failed", "cancelled"):
            self._comm_note(status)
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
        self._refund_credit(job, "作业取消退积分")
        if job.wait_event:
            job.wait_event.set()

    def _refund_credit(self, job: Job, note: str) -> None:
        """异步 API 作业失败/取消：退回提交时预扣的 Key 积分（只退一次）。"""
        amount = int(getattr(job, "credit_charged", 0) or 0)
        if amount <= 0:
            return
        job.credit_charged = 0
        try:
            from app.services import key_credits

            key_credits.refund(job.user or {}, amount, note=note, ref=job.job_id)
        except Exception:  # noqa: BLE001 - 退费失败不影响作业终态
            pass

    # 可预期的用户/环境错误码：只在本地事件日志留一条 warn，不算服务故障，不自动上报
    _EXPECTED_FAIL_CODES = {
        "MODEL_NOT_READY", "NO_READY_MODEL", "FORWARD_NOT_READY", "MODEL_BUSY",
        "BAD_REQUEST", "BAD_KIND", "MISSING_SMILES", "MISSING_STEPS", "MISSING_REACTANTS",
        "UNKNOWN_MODEL", "MODEL_NOT_REGISTERED", "MODEL_SWITCH_DISABLED",
    }

    def _fail(self, job: Job, message: str, code: str) -> None:
        job.status = "failed"
        job.error = message
        job.error_code = code
        job.finished_at = time.time()
        job.progress = {**job.progress, "phase": "失败", "percent": 100}
        self._log(job, "error", message)
        self._record(job, "failed")
        self._refund_credit(job, "作业失败退积分")
        if job.wait_event:
            job.wait_event.set()
        if job.source != "community":
            level = "warn" if code in self._EXPECTED_FAIL_CODES else "error"
            event_log.log_event(level, "job", f"作业失败 {job.job_id[:8]}（{job.model} {job.kind}）：{message[:200]}")

    def _execute(self, job: Job) -> None:
        manager = model_manager.manager
        job.status = "running"
        job.started_at = time.time()
        job.progress = {"phase": "准备执行", "percent": 1, "elapsed_s": 0}
        self._log(job, "info", f"开始执行 {job.kind}（模型 {job.model}）")
        # 懒加载/占用判断需要把作业本身先计入 queued/running（在等待模型 worker 前即生效）；
        # 真正占位在拿到模型前再 acquire，避免加载期间被空闲卸载或重复加载
        acquired = False
        try:
            # 1) 模型未就绪：懒加载（或明确失败）
            if not manager.is_ready(job.model):
                if not runtime_config.get("lazy_load"):
                    if job.kind == "forward":
                        raise AppError(
                            "懒加载已关闭且独立正向模型未就绪 —— 请在管理后台加载，或开启懒加载后重试",
                            503,
                            "FORWARD_NOT_READY",
                        )
                    raise AppError(
                        f"懒加载已关闭且模型 {job.model} 未启动 —— "
                        "请先 GET /v1/models/available 确认可用模型，或在管理后台加载该模型后再调用。",
                        503,
                        "MODEL_NOT_READY",
                    )
                job.progress = {"phase": f"等待加载模型 {job.model}", "percent": 5, "elapsed_s": round(time.time() - job.started_at, 1)}
                event_log.log_event("info", "job", f"作业 {job.job_id[:8]} 需要加载模型 {job.model}（懒加载）")
                # 社区任务：启动前先查内存/显存够不够，不够直接按可重试失败处理（不启动 worker）
                if job.source == "community":
                    try:
                        hardware.assert_can_load(job.model, margin=bool(runtime_config.get("memory_guard")))
                    except AppError as exc:
                        job.error_code = "INSUFFICIENT_MEMORY"
                        raise AppError(
                            f"模型 {job.model} 启动前资源不足：{exc.message}",
                            503,
                            "INSUFFICIENT_MEMORY" if job.source == "community" else "MODEL_LOAD_FAILED",
                        ) from exc
                try:
                    manager.load(job.model, reason="lazy")
                except AppError as exc:
                    raise AppError(
                        f"模型加载失败：{exc.message}",
                        503,
                        str(getattr(exc, "code", "") or "MODEL_LOAD_FAILED") if job.source == "community" else "MODEL_LOAD_FAILED",
                    ) from exc
                self._log(job, "info", f"模型 {job.model} 加载完成")
                if job.kind == "feasibility" or (job.kind == "search" and job.params.get("use_forward_filter")):
                    try:
                        manager.ensure_forward_ready(job.model)
                    except AppError as exc:
                        raise AppError(f"正向模型加载失败：{exc.message}", 503, "FORWARD_NOT_READY") from exc

            manager.acquire(job.model)
            acquired = True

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
            if acquired:
                manager.release(job.model)
            job.finished_at = job.finished_at or time.time()
            if acquired:
                manager.touch(job.model)
            if job.wait_event:
                job.wait_event.set()
            if job.source == "community":
                # 社区任务执行完：后续没有同一模型的排队任务时主动卸载，避免白占内存/显存
                self._maybe_unload_after_community(job)

    def _model_has_pending(self, model: str) -> bool:
        """该模型是否还有排队中的本地/社区作业（含尚未被 worker 取走的）。"""
        with self._lock:
            for j in self._jobs.values():
                if j.model == model and j.status == "queued":
                    return True
        q = self._queues.get(model)
        if q is not None and q.pending_count() > 0:
            return True
        return False

    def _maybe_unload_after_community(self, job: Job) -> None:
        """社区任务结束后的模型回收：没有后续同模型任务就卸载，防止长期占用。

        卸载前留一个极短的可领取窗口（_UNLOAD_GRACE_S，配置项 provider_unload_grace_s）：
        刚上报「运行中」的模型直接卸载，会让云端在心跳/领取的时间差里继续派发该模型的任务，
        节点只能以 MODEL_NOT_READY 回队（多耗一次重试）；先在窗口内把「运行中/可接单」
        刷新给云端，窗口结束后仍无后续任务再卸载。设为 0 则保持原先的立即卸载。
        """
        model = job.model
        try:
            if not model or model == catalog.FORWARD_MODEL.key:
                return
            try:
                grace = float(config.env_float("RETROSIN_PROVIDER_UNLOAD_GRACE_S", 20.0))
            except Exception:  # noqa: BLE001
                grace = 20.0
            if grace > 0 and self._community_share_active():
                # 已在执行线程内：先通知云端刷新（运行中模型清单 + 不再接单），延迟窗口后再卸载
                self._notify_change()
                timer = threading.Timer(
                    grace,
                    lambda: self._finish_unload_if_idle(model),
                    name=f"community-unload-{model}",
                )
                timer.daemon = True
                timer.start()
                return
            self._finish_unload_if_idle(model)
        except Exception as exc:  # noqa: BLE001
            event_log.log_event("warn", "model", f"社区任务后卸载模型 {model} 失败：{exc}")

    def _community_share_active(self) -> bool:
        """共享算力是否在线接单中（只有在向云端上报模型时才需要卸载宽限窗口）。"""
        try:
            from app.services import provider_agent

            agent = provider_agent.agent
            return bool(agent.status == "online" and getattr(agent, "_registered", False))
        except Exception:  # noqa: BLE001
            return False

    def _finish_unload_if_idle(self, model: str) -> None:
        """卸载前复查：期间若又来了同模型任务（本地优先或新领取的社区任务）则保留模型。"""
        try:
            if not model or model == catalog.FORWARD_MODEL.key:
                return
            # 还有同模型任务（含本地任务）排队：继续常驻，避免反复加载
            if self._model_has_pending(model):
                return
            slot = model_manager.manager.slots.get(model)
            if slot is None or slot.state != "ready" or slot.pid is None:
                return
            # 有在途任务（加载中/正在执行）不能卸载；本地任务优先，正在执行的本地任务绝不打断
            if int(getattr(slot, "inflight", 0) or 0) > 0 or getattr(slot, "state", "") == "loading":
                return
            q = self._queues.get(model)
            running = q.running_job() if q else None
            if running is not None and running.status == "running":
                return
            # 社区缓冲里有未开始的同模型任务时也不卸载（它会立刻用到该模型）
            if q is not None and int(q.pending_by_source().get("community", 0) or 0) > 0:
                return
            event_log.log_event("info", "model", f"社区任务完成且无后续任务，自动卸载模型 {model} 释放占用")
            model_manager.manager.unload(model)
        except Exception as exc:  # noqa: BLE001
            event_log.log_event("warn", "model", f"社区任务后卸载模型 {model} 失败：{exc}")
        finally:
            self._notify_change()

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
            self._refund_credit(job, "作业取消退积分")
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
        """队列快照：总数 + 每模型排队（本地/社区）+ 每模型执行中来源。

        兼容旧字段 queued/running/pending_by_model/running_by_model；
        新增按来源拆分（sync/api/admin 归本地，community 归社区），供繁忙度上报与后台展示。
        """
        with self._lock:
            queues = list(self._queues.values())
            running_jobs = dict(self._running)
        pending_by_model: Dict[str, int] = {}
        local_pending = 0
        community_pending = 0
        by_model: Dict[str, Dict[str, int]] = {}
        for q in queues:
            pending_by_model[q.model] = q.pending_count()
            srcs = q.pending_by_source()
            loc = sum(v for k, v in srcs.items() if k != "community")
            com = int(srcs.get("community", 0) or 0)
            local_pending += loc
            community_pending += com
            if loc or com:
                by_model[q.model] = {"local": loc, "community": com, "community_running": 0}
        running_by_model: Dict[str, Optional[str]] = {
            k: (v.job_id if v else None) for k, v in running_jobs.items()
        }
        local_running = 0
        community_running = 0
        for k, job in running_jobs.items():
            if job is None:
                continue
            if job.source == "community":
                community_running += 1
                ent = by_model.setdefault(k, {"local": 0, "community": 0, "community_running": 0})
                ent["community_running"] = ent.get("community_running", 0) + 1
            else:
                local_running += 1
        return {
            "queued": self.queued_count(),
            "running": self.running_count(),
            "pending_by_model": pending_by_model,
            "running_by_model": running_by_model,
            "local_pending": local_pending,
            "community_pending": community_pending,
            "local_running": local_running,
            "community_running": community_running,
            "queue_by_model": by_model,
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
        with self._lock:
            stats = self._comm_roll_locked()
            out = dict(stats)
            # 仍在队列中/执行中的社区任务也算「今日已接单」
            pending = sum(1 for j in self._jobs.values() if j.source == "community" and j.status in ("queued", "running"))
            out["claimed"] = max(out["claimed"], out["done"] + out["failed"] + pending)
        return out


jobs = JobManager()
