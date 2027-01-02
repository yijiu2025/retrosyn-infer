"""P2 聚合读与增量事件流（/admin/api/view/:page、/admin/api/events）。

设计约束（见 docs/engineering/master-refactor-design.md §ADR-01 / §7.2）：
- 视图层**只组合既有 admin 路由函数**，禁止复制任何业务规则；旧 REST 路由全部保留。
- 事件流按 revision 单调递增，支持 `Last-Event-ID` 断线补齐；历史缺口返回 `pages: ["*"]` 让客户端整页重取。
- 管理凭据只走 `X-Admin-Token` Header（不进 URL query），因此 SSE 使用 fetch 流式读取而非 EventSource。
- 响应带 `Content-Encoding: identity`，绕开 GZipMiddleware 的缓冲，保证事件即时送达。
"""
from __future__ import annotations

import asyncio
import json
import threading
import time
from collections import deque
from contextlib import contextmanager
from typing import Any, AsyncIterator, Dict, Iterable, List, Optional, Set, Tuple

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.api.deps import admin_guard
from app.errors import AppError

router = APIRouter(prefix="/admin/api", tags=["admin-views"], dependencies=[Depends(admin_guard)])

_MAX_HISTORY = 128
_HEARTBEAT_S = 15.0
_SAMPLE_INTERVAL_S = 1.5
_LOADING_SAMPLE_INTERVAL_S = 0.8  # 有模型加载中时加快采样，驱动 SSE 推送实时进度

# 静默广播窗口：窗口内状态变化不推送给 SSE 订阅者，退出时吸收指纹。
# 用于「谁请求、谁更新」的写操作（如批量充值），由发起方自行刷新当前视图。
_CLOCK_LOCK = threading.Lock()
_CLOCK_PREV: Dict[str, Any] = {}
_SILENT_DEPTH = 0


@contextmanager
def silent_view_broadcast():
    """暂停 SSE 广播并同步指纹，避免低频采样把窗口内的变化补推给所有客户端。"""
    global _SILENT_DEPTH
    with _CLOCK_LOCK:
        _SILENT_DEPTH += 1
    try:
        yield
    finally:
        with _CLOCK_LOCK:
            _SILENT_DEPTH = max(0, _SILENT_DEPTH - 1)
            zero = _SILENT_DEPTH == 0
        if zero:
            try:
                cur = _fingerprint()
            except Exception:  # noqa: BLE001
                cur = None
            with _CLOCK_LOCK:
                if _SILENT_DEPTH == 0 and cur is not None:
                    _CLOCK_PREV = cur


class ViewBus:
    """进程内事件总线：任何状态变化递增 revision 并唤醒所有 SSE 订阅者。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._revision = 0
        self._history: deque = deque(maxlen=_MAX_HISTORY)
        self._waiters: Set[asyncio.Event] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    @property
    def revision(self) -> int:
        return self._revision

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def bump(self, *pages: str) -> int:
        """线程安全地广播一次变更；pages 为空表示全量失效。"""
        with self._lock:
            self._revision += 1
            rev = self._revision
            self._history.append((rev, tuple(pages) if pages else ("*",)))
            waiters = list(self._waiters)
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._wake, waiters)
        return rev

    @staticmethod
    def _wake(waiters: Iterable[asyncio.Event]) -> None:
        for ev in waiters:
            ev.set()

    def since(self, rev: int) -> List[Tuple[int, Tuple[str, ...]]]:
        """返回游标之后的事件；发生历史缺口时用单条 `*` 全量事件补齐。"""
        with self._lock:
            if not self._history:
                return []
            oldest = self._history[0][0]
            if rev < oldest - 1:
                return [(self._revision, ("*",))]
            return [(r, p) for r, p in self._history if r > rev]

    async def events(self, last_id: int) -> AsyncIterator[Tuple[int, Tuple[str, ...]]]:
        cursor = last_id
        ev = asyncio.Event()
        with self._lock:
            self._waiters.add(ev)
            self._loop = asyncio.get_running_loop()
        try:
            while True:
                for rev, pages in self.since(cursor):
                    cursor = rev
                    yield rev, pages
                ev.clear()
                # 二次检查：clear 与 since 之间可能已发生 bump，避免丢事件
                for rev, pages in self.since(cursor):
                    cursor = rev
                    yield rev, pages
                try:
                    await asyncio.wait_for(ev.wait(), timeout=_HEARTBEAT_S)
                except asyncio.TimeoutError:
                    yield cursor, ()
        finally:
            with self._lock:
                self._waiters.discard(ev)


bus = ViewBus()


def _admin_routes():
    # 延迟导入避免 admin.py ↔ views.py 循环依赖
    from app.api.routes import admin as r

    return r


def _query_int(request: Request, key: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(request.query_params.get(key, default))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def _query_str(request: Request, key: str, default: str = "") -> str:
    return (request.query_params.get(key) or default)[:120]


def _users_view(r: Any, request: Request) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    q = _query_str(request, "q")
    status = _query_str(request, "status", "all") or "all"
    credit = _query_str(request, "credit", "all") or "all"
    sort = _query_str(request, "sort", "newest") or "newest"
    has_page = "page" in request.query_params or "page_size" in request.query_params
    # 未携带分页/筛选时保留旧的全量返回，兼容外部直接调用 view/users
    if not has_page and not q.strip() and status in ("all", "") and credit in ("all", "") and sort in ("newest", ""):
        return r.list_users(), {}
    return r.list_users(
        q=q,
        status=status,
        credit=credit,
        sort=sort,
        page=_query_int(request, "page", 1, 1, 1000000),
        page_size=_query_int(request, "page_size", 10, 1, 100),
    ), {}


def build_view(page: str, request: Request) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """返回 (data, extra)；data 与对应旧 REST 路由返回值逐字段一致。"""
    r = _admin_routes()
    builders = {
        "overview": lambda: (r.overview(request), {}),
        "models": lambda: (r.models(), {"settings": r.get_settings()}),
        "provider": lambda: (r.get_provider(), {}),
        "jobs": lambda: (r.admin_jobs(
            status=_query_str(request, "status"),
            kind=_query_str(request, "kind"),
            source=_query_str(request, "source"),
            limit=_query_int(request, "limit", 100, 1, 500),
        ), {}),
        "logs": lambda: (r.logs(
            limit=_query_int(request, "limit", 200, 1, 1000),
            level=_query_str(request, "level"),
            q=_query_str(request, "q"),
        ), {}),
        "debug": lambda: (r.debug_status(), {}),
        "settings": lambda: (r.get_settings(), {}),
        "cloud": lambda: (r.cloud_status(), {}),
        "usage": lambda: (r.usage(_query_str(request, "period", "today") or "today"), {}),
        "users": lambda: _users_view(r, request),
        "about": lambda: (r.about(), {}),
        "update-notify": lambda: (r.update_notify(), {}),
    }
    fn = builders.get(page)
    if fn is None:
        raise AppError("未知视图", 404, "VIEW_NOT_FOUND")
    return fn()


@router.get("/view/{page}")
def view(page: str, request: Request) -> Dict[str, Any]:
    """按页聚合只读数据；禁止在此复制任何业务规则，只组合既有 service / 路由。"""
    data, extra = build_view(page, request)
    return {"ok": True, "page": page, "revision": bus.revision, "data": data, "extra": extra}


def _sse_frame(rev: int, pages: Tuple[str, ...], comment: bool = False) -> str:
    if comment:
        return ": ping\n\n"
    payload = json.dumps({"revision": rev, "pages": list(pages)}, separators=(",", ":"))
    return f"id: {rev}\nevent: change\ndata: {payload}\n\n"


@router.get("/events")
async def events(request: Request) -> StreamingResponse:
    """SSE 增量事件流；断线重连携带 `Last-Event-ID` 补齐。"""
    raw = request.headers.get("last-event-id", "0")
    try:
        last_id = max(0, int(raw))
    except (TypeError, ValueError):
        last_id = 0

    async def gen() -> AsyncIterator[bytes]:
        async for rev, pages in bus.events(last_id):
            if await request.is_disconnected():
                break
            yield _sse_frame(rev, pages, comment=not pages).encode("utf-8")

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "Content-Encoding": "identity",  # 绕开 GZipMiddleware 缓冲，保证事件即时送达
            "X-Accel-Buffering": "no",
        },
    )


def _cloud_snapshot_fp() -> tuple:
    """云端同步快照指纹：后台 cloud_sync 更新配额/积分/设备后触发 cloud SSE。"""
    from app.services import store

    kv = store.kv_all() or {}
    snap = kv.get("cloud:sync")
    snap = snap if isinstance(snap, dict) else {}

    def _d(v):
        return v if isinstance(v, dict) else {}

    def _l(v):
        return v if isinstance(v, list) else []

    def _row(d, keys):
        d = d if isinstance(d, dict) else {}
        return tuple(d.get(k) for k in keys)

    try:
        synced_at = round(float(snap.get("synced_at") or 0), 2)
    except Exception:  # noqa: BLE001
        synced_at = 0.0

    credits = _d(snap.get("credits"))
    contrib = _d(snap.get("contribution"))
    user = _d(kv.get("cloud:user"))
    providers = tuple(
        _row(p, ("publicId", "name", "status", "online", "sharedEnabled", "lastHeartbeatAt", "dailyUsed", "dailyJobLimit"))
        for p in _l(contrib.get("providers")) if isinstance(p, dict)
    )
    devices = tuple(
        _row(d, ("publicId", "name", "status", "online", "sharedEnabled", "directEnabled", "dailyUsed", "dailyJobLimit", "lastHeartbeatAt"))
        for d in _l(kv.get("cloud:my_devices")) if isinstance(d, dict)
    )
    credit_recent = tuple(
        _row(r, ("id", "publicId", "createdAt", "created_at", "credits", "delta", "balanceAfter", "note", "status"))
        for r in _l(credits.get("recent"))[:10] if isinstance(r, dict)
    )
    contrib_recent = tuple(
        _row(r, ("id", "publicId", "createdAt", "created_at", "credits", "delta", "note", "status"))
        for r in _l(contrib.get("recent"))[:10] if isinstance(r, dict)
    )
    cfg_vals = tuple(sorted((str(k), str(v)) for k, v in _d(credits.get("configValues")).items()))
    base_cost = tuple(sorted((str(k), str(v)) for k, v in _d(credits.get("baseCost")).items()))
    return (
        synced_at,
        user.get("username"), user.get("name"), user.get("email"),
        user.get("avatar") or user.get("avatarUrl") or user.get("avatar_url") or "",
        credits.get("balance"), credits.get("earnBalance"), credits.get("purchasedBalance"),
        credits.get("earnPerSec"), credits.get("dailyEarnCap"), credits.get("maxEarnPerJob"),
        cfg_vals, base_cost, credit_recent,
        contrib.get("credits"), contrib.get("done_jobs"), contrib.get("suspicious_jobs"), contrib.get("online_providers"),
        tuple(str(x) for x in _l(contrib.get("shared_models"))), contrib_recent, providers, devices,
        kv.get("cloud:last_error"), kv.get("cloud:auto_sync"), kv.get("cloud:node_public_id"),
        kv.get("cloud:device_owner"), bool(kv.get("cloud:node_token")), bool(kv.get("cloud:anonymous_node_token")),
    )


def _fingerprint() -> Dict[str, Any]:
    """低成本状态指纹：仅读内存快照与轻量 SQLite 计数，不触发推理或网络请求。"""
    from app.services import job_manager, provider_agent, runtime_config, store

    try:
        mgr = _admin_routes()._mgr()
        model_fp = tuple(
            (
                m.get("key"),
                m.get("state"),
                round(float(m.get("progress") or 0), 1),
                int(float(m.get("elapsed") or 0) or 0),
                m.get("load_seconds"),
                m.get("error"),
                m.get("phase") or "",
            )
            for m in mgr.status_list()
        )
        default_model = mgr.default_model()
    except Exception:  # noqa: BLE001
        model_fp, default_model = (), None

    try:
        queue_fp = tuple(sorted((job_manager.jobs.queue_snapshot() or {}).items()))
    except Exception:  # noqa: BLE001
        queue_fp = ()

    try:
        snap = provider_agent.agent.snapshot() or {}
        busy = snap.get("busy") or {}
        # snapshot() 会刷新 busy.ts：指纹只取稳定字段，避免采样自触发无限广播
        busy_fp = tuple(busy.get(k) for k in ("online", "busy", "reason", "accepting", "idle_only", "community_running", "community_pending"))
        provider_fp = tuple(snap.get(k) for k in ("status", "message", "online", "accepting", "busy_state", "node_name")) + busy_fp
    except Exception:  # noqa: BLE001
        provider_fp = ()

    try:
        # 轻量指纹：单条 SQL 聚合，避免每轮采样构造全量用户对象
        users_fp = store.users_fingerprint()
        last_event = store.list_events(limit=1)
        event_id = last_event[0].get("id") if last_event else None
    except Exception:  # noqa: BLE001
        users_fp, event_id = (), None

    try:
        cfg_fp = tuple(sorted((runtime_config.all_values() or {}).items()))
    except Exception:  # noqa: BLE001
        cfg_fp = ()

    # 概览「设备资源」实时占用：device_info 自带 5s 缓存（GPU 15s 后台刷新），这里只按 UI 展示精度取整，
    # 避免采样噪声每个周期都广播；内存 / 显存 / 磁盘占用变化时推送 overview 页刷新。
    try:
        from app.services import hardware

        dev = hardware.device_info() or {}
        mem = dev.get("memory") or {}
        gpu = dev.get("gpu") or {}
        disk = ((dev.get("disk") or {}).get("models") or {})
        gpu_fp = None
        if gpu:
            gpu_fp = (
                round(float(gpu.get("memory_used_mb") or 0) / 102.4) / 10.0,  # 0.1 GB 步进
                int(round(float(gpu.get("utilization") or 0) / 5.0)) * 5,    # 5% 步进
                int(round(float(gpu.get("temperature") or 0))),
            )
        hw_fp = (
            int(round(float(mem.get("percent") or 0))),
            round(float(mem.get("used_gb") or 0), 1),
            gpu_fp,
            round(float(disk.get("free_gb") or 0), 1),
        )
    except Exception:  # noqa: BLE001
        hw_fp = ()

    # 今日请求统计 / 用量页：一次聚合 SQL 的低成本指纹，新请求写入后立即推送
    try:
        usage_fp = store.usage_fingerprint_today()
    except Exception:  # noqa: BLE001
        usage_fp = ()

    try:
        cloud_fp = _cloud_snapshot_fp()
    except Exception:  # noqa: BLE001
        cloud_fp = ()

    return {
        "overview": (model_fp, default_model, queue_fp, provider_fp, users_fp, event_id, cfg_fp, hw_fp, usage_fp),
        "models": (model_fp, default_model, cfg_fp),
        "provider": provider_fp,
        "jobs": (queue_fp, event_id),
        "logs": (event_id,),
        "debug": (model_fp, queue_fp),
        "settings": (cfg_fp,),
        "cloud": (event_id, cfg_fp, cloud_fp),
        "users": (users_fp,),
        "usage": (users_fp, event_id, usage_fp),
    }


def _models_loading(cur: Dict[str, Any]) -> bool:
    """指纹快照中是否有模型处于 loading（用于缩短采样间隔）。"""
    try:
        model_fp = (cur.get("models") or ((),))[0]
        return any(len(row) > 1 and row[1] == "loading" for row in model_fp)
    except Exception:  # noqa: BLE001
        return False


def start_view_clock() -> None:
    """后台低频采样：把异步状态变化（模型加载进度、队列、日志、云端任务）广播给 SSE。"""
    global _CLOCK_PREV
    try:
        _CLOCK_PREV = _fingerprint()
    except Exception:  # noqa: BLE001
        _CLOCK_PREV = {}

    def _run() -> None:
        global _CLOCK_PREV  # 少了这句时 _CLOCK_PREV 会被当成 _run 的局部变量 → UnboundLocalError 被 except 吞掉，时钟线程空转
        while True:
            cur: Dict[str, Any] = {}
            try:
                cur = _fingerprint()
                with _CLOCK_LOCK:
                    silent = _SILENT_DEPTH > 0
                    prev = _CLOCK_PREV
                    _CLOCK_PREV = cur
                if not silent:
                    changed = [k for k, v in cur.items() if prev.get(k) != v]
                    if changed:
                        bus.bump(*changed)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(_LOADING_SAMPLE_INTERVAL_S if _models_loading(cur) else _SAMPLE_INTERVAL_S)

    threading.Thread(target=_run, name="view-bus-clock", daemon=True).start()
