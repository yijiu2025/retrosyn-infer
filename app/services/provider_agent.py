"""共享算力出站代理（Provider 模式，本地优先）。

职责（出站，网关 → 后台 CoreFlow）：
- 注册 / 心跳 / 长轮询接单 / 进度续约 / 结果·失败·释放上报
- 后台未实现（404）→ `unsupported`、Token 无效（401/403）→ `unauthorized`
  （自动重新签发匿名/托管节点凭证后重连）、
  不可达 → `offline`、5xx → `error`；全部按 5→10→20→40→60s 退避重连，
  **不崩溃、不影响本地 /v1 API**
- 本地优先：`accepting_jobs` 依赖本地是否有作业/模型是否加载中；
  社区任务执行中本地来了作业 → JobManager 触发 preempt_hook → 释放（release）回队

注意：本模块只做 HTTP 出站，不 import torch / fastapi。
"""
from __future__ import annotations

import json
import random
import re
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from app import config
from app.errors import AppError
from app.services import catalog, event_log, hardware, model_manager, runtime_config

PROTOCOL_VERSION = 1
_HEARTBEAT_INTERVAL_S = 10.0
_CLAIM_WAIT_S = 20.0
_BACKOFF_STEPS = (5.0, 10.0, 20.0, 40.0, 60.0)
_MAX_FAILS = 5
# 节点凭证被服务端拒绝后自动重新签发的最小间隔（避免与退避重试叠加造成签发风暴）
_AUTH_REPAIR_MIN_S = 30.0

# 管理后台界面不展示任何服务器地址：连接记录/日志里的 URL 一律替换为可读名称
_URL_RE = re.compile(r"https?://[^\s，。；;）)，、\"'<>]+")
_HOST_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b")


def scrub_hosts(text: Any) -> str:
    """把文本里的服务器地址替换成「后台服务」，保留其余内容可读。"""
    out = str(text or "")
    if not out:
        return out
    out = _URL_RE.sub("后台服务", out)
    out = _HOST_RE.sub("后台服务", out)
    return out.replace("后台服务后台服务", "后台服务")


_NET_ERROR_HINTS = (
    "timed out", "timeout", "connection", "refused", "reset", "unreachable",
    "getaddrinfo", "upstream connect failed", "远程主机强迫关闭", "os error",
    "name or service not known", "temporary failure",
)


def _is_transient_net_error(message: str) -> bool:
    """判断请求失败信息是否属于网络层瞬断（超时 / 连接被重置 / 网关 upstream 失败）。"""
    low = str(message or "").lower()
    return any(hint in low for hint in _NET_ERROR_HINTS)

# 基础设施 / 节点能力类故障可回队（云端会换节点重派，最多 MAX_ATTEMPTS 次）；
# 任务参数/受限结构等确定性错误直接终止，不再浪费其他节点。
_RETRIABLE_CODES = {
    "WORKER_UNAVAILABLE",
    "MODEL_LOAD_FAILED",
    "MODEL_NOT_READY",
    "MODEL_NOT_REGISTERED",
    "MODEL_BUSY",
    "MAX_RESIDENT",
    "INSUFFICIENT_MEMORY",
    "WORKER_BAD_RESPONSE",
    "WORKER_OOM",
    "DEVICE_ERROR",
    "INFER_TIMEOUT",
}
_DETERMINISTIC_CODES = {"BAD_REQUEST", "INVALID_TASK", "INVALID_SMILES", "RESTRICTED", "UNKNOWN_MODEL", "MODEL_KIND_MISMATCH"}
_TRANSIENT_HINTS = ("oom", "out of memory", "memory", "terminated", "cuda", "device", "gpu", "timeout", "connection", "网络", "内存", "设备")


def _json_safe(value: Any) -> Any:
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return str(value)


class ProviderAgent:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._generation = 0
        self._started = False
        self._registered = False
        self._stopped = False

        self.status = "disabled"  # disabled | unconfigured | connecting | online | unsupported | unauthorized | offline | error
        self.message = "未启用共享算力"
        self.server = ""
        self.node_name = ""
        self.last_heartbeat_at = 0.0
        self.last_claim_at = 0.0
        self.last_progress_at = 0.0
        self.registered_at = 0.0
        self.next_retry_at = 0.0
        self.backoff_s = 0.0
        self.last_error = ""
        self._fails = 0
        self._auth_repair_at = 0.0

        self.stats = {"claimed": 0, "done": 0, "failed": 0, "released": 0, "report_failed": 0}
        self.active: Dict[str, Any] = {}  # provider_job_id -> Job
        self.recent: List[Dict[str, Any]] = []
        self._last_progress: Dict[str, float] = {}
        self._result_attempts: Dict[str, int] = {}
        self._fingerprints: Dict[str, str] = {}

        self.preempt_hook_installed = False
        self._ml_cache: Optional[Tuple[Any, float, Dict[str, Any]]] = None
        # 本地状态变化时尽快触发一次心跳（繁忙度/模型清单即时上报，最多 1 秒一次）
        self._hb_wake = threading.Event()
        self._last_poke = 0.0

    # ------------------------------------------------------------------ 事件记录
    def _note(self, kind: str, message: str) -> None:
        clean = scrub_hosts(message)
        entry = {"ts": time.time(), "type": kind, "message": clean[:300]}
        with self._lock:
            self.recent.append(entry)
            if len(self.recent) > 40:
                self.recent = self.recent[-40:]
        if kind in ("error", "warn"):
            event_log.log_event("warn" if kind == "warn" else "error", "provider", clean[:400])

    def _log_transition(self, level: str, message: str) -> None:
        clean = scrub_hosts(message)
        lvl = level if level in ("info", "warn", "error") else "info"
        # _note 对 error/warn 已写 event_log；info 状态变化（如连接恢复）单独补记一条，
        # 避免原先 error/warn 被 _note 与这里重复写两次 events 表。
        self._note(lvl, clean)
        if lvl == "info":
            event_log.log_event("info", "provider", clean)

    # ------------------------------------------------------------------ 配置读取
    def _cfg(self) -> Dict[str, Any]:
        try:
            cfg = runtime_config.all_values()
        except Exception:  # noqa: BLE001
            cfg = {}
        return {
            "enabled": bool(cfg.get("provider_enabled")),
            "server": str(cfg.get("provider_server") or "").strip().rstrip("/"),
            "token": str(cfg.get("provider_token") or "").strip(),
            "idle_only": bool(cfg.get("provider_idle_only", True)),
            "models": list(cfg.get("provider_models") or []),
            "max_concurrency": max(1, int(cfg.get("provider_max_concurrency") or 1)),
            "max_queue": max(0, int(cfg.get("provider_max_queue") or 0)),
            "node_name": str(cfg.get("node_name") or runtime_config.get("node_name") or ""),
        }

    # ------------------------------------------------------------------ 启动 / 重载 / 停止
    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._stopped = False
        self._install_preempt_hook()
        self.reload()

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._generation += 1
            self._registered = False
            self.status = "disabled"
            self.message = "服务已停止"
        self._stop_event = True

    def release_active(self, reason: str = "共享算力已关闭") -> None:
        """关闭共享时释放全部在途社区任务，并用当前节点令牌通知服务端回队。"""
        with self._lock:
            items = list(self.active.items())
        if not items:
            return
        for pjob_id, job in items:
            lease_id = getattr(job, "lease_id", "") or ""
            fingerprint = self._fingerprints.get(pjob_id, "")
            self._note("info", f"关闭共享，释放社区任务 {pjob_id[:8]}：{reason}")
            try:
                self._request(
                    "POST",
                    f"/provider/jobs/{pjob_id}/release",
                    {"lease_id": lease_id, "reason": reason, "retriable": True, "task_fingerprint": fingerprint},
                    timeout=6.0,
                )
            except Exception as exc:  # noqa: BLE001
                self._note("warn", f"释放社区任务 {pjob_id[:8]} 失败：{type(exc).__name__}: {exc}")
            self._drop_active(pjob_id)
        with self._lock:
            self.stats["released"] += len(items)

    def reload(self) -> Dict[str, Any]:
        """按当前配置（重新）建立连接；后台保存配置后调用。"""
        cfg = self._cfg()
        self._ml_cache = None
        with self._lock:
            self._generation += 1
            gen = self._generation
            self._hb_wake.clear()
            self._registered = False
            self._fails = 0
            self.backoff_s = 0.0
            self.next_retry_at = 0.0
            self.last_error = ""
            self.server = cfg["server"]
            self.node_name = cfg["node_name"]
            if not self._started:
                self.status = "disabled"
                self.message = "未启动"
                return self.snapshot()
            if cfg["enabled"] and not cfg["server"]:
                self.status = "unconfigured"
                self.message = "已启用共享算力，但未填写后台服务器地址"
            elif cfg["enabled"] and not cfg["token"]:
                self.status = "unconfigured"
                self.message = "尚未签发节点凭证：正在自动申请（未登录为匿名算力，登录后计入账号积分）"
            elif not cfg["enabled"]:
                self.status = "disabled"
                self.message = "未启用共享算力（本地自用模式）"
            else:
                self.status = "connecting"
                self.message = "正在连接后台共享算力服务…"
        if not cfg["enabled"]:
            # 先停线程（generation 已递增），再用仍有效的令牌释放已领取任务
            self.release_active()
        if self.status in ("connecting",):
            threading.Thread(target=self._heartbeat_loop, args=(gen,), name=f"provider-hb-{gen}", daemon=True).start()
            threading.Thread(target=self._claim_loop, args=(gen,), name=f"provider-claim-{gen}", daemon=True).start()
            threading.Thread(target=self._report_loop, args=(gen,), name=f"provider-report-{gen}", daemon=True).start()
        return self.snapshot()

    def _alive(self, gen: int) -> bool:
        return gen == self._generation and not self._stopped

    def _sleep(self, gen: int, seconds: float) -> bool:
        """可被 generation 变化打断的 sleep；返回 False 表示已失效。"""
        deadline = time.time() + max(0.0, seconds)
        while time.time() < deadline:
            if not self._alive(gen):
                return False
            time.sleep(min(0.25, max(0.05, deadline - time.time())))
        return self._alive(gen)

    def _hb_sleep(self, gen: int, seconds: float) -> bool:
        """心跳间隔等待：可被 generation 变化或 request_publish() 提前唤醒。"""
        deadline = time.time() + max(0.0, seconds)
        while time.time() < deadline:
            if not self._alive(gen):
                return False
            if self._hb_wake.wait(timeout=min(0.25, max(0.02, deadline - time.time()))):
                self._hb_wake.clear()
                return self._alive(gen)
        return self._alive(gen)

    def request_publish(self) -> None:
        """本地状态变化（任务入队/开始/结束、模型加载/卸载）时，尽快向云端同步一次繁忙度与模型清单。

        只置位唤醒事件，由心跳线程统一发送，最多每秒触发一次；未注册/未在线时静默忽略。
        """
        now = time.time()
        with self._lock:
            if not self._started or not self._registered or self.status != "online":
                return
            if now - self._last_poke < 1.0:
                return
            self._last_poke = now
        self._hb_wake.set()

    # ------------------------------------------------------------------ HTTP 出站
    def _request(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        timeout: float = 10.0,
    ) -> Tuple[str, int, Dict[str, Any], str]:
        """返回 (kind, status_code, data, message)；kind: ok | unsupported | unauthorized | error | offline"""
        with self._lock:
            server = self.server or self._cfg()["server"]
        token = self._cfg()["token"]
        if not server:
            return "offline", 0, {}, "未配置后台地址"
        url = server + "/api/retrosyn/v1" + path
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        try:
            from app.services import diagnostics
            headers.update(diagnostics.device_headers())
        except Exception:  # noqa: BLE001
            pass
        data = None
        if method.upper() != "GET":
            data = json.dumps(payload or {}).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 后台地址由用户配置
                raw = resp.read().decode("utf-8", errors="replace")
                body: Dict[str, Any] = {}
                if raw:
                    try:
                        parsed = json.loads(raw)
                        body = parsed if isinstance(parsed, dict) else {"data": parsed}
                    except json.JSONDecodeError:
                        body = {"raw": raw[:400]}
                return "ok", resp.status, body, ""
        except urllib.error.HTTPError as exc:
            raw = ""
            try:
                raw = exc.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
            body = {}
            msg = ""
            try:
                parsed = json.loads(raw) if raw else {}
                if isinstance(parsed, dict):
                    body = parsed
                    msg = str(parsed.get("error") or parsed.get("message") or parsed.get("detail") or "")
            except Exception:  # noqa: BLE001
                msg = raw[:200]
            if exc.code == 404:
                return "unsupported", 404, body, "后台暂未开放算力节点接口（/api/retrosyn/v1/provider/* 返回 404）"
            if exc.code in (401, 403):
                return "unauthorized", exc.code, body, msg or "节点凭证无效或无权限（将自动重新签发）"
            return "error", exc.code, body, msg or f"后台返回 HTTP {exc.code}"
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            return "offline", 0, {}, f"无法连接后台：{reason}"
        except Exception as exc:  # noqa: BLE001
            return "error", 0, {}, f"{type(exc).__name__}: {exc}"

    # ------------------------------------------------------------------ 失败退避
    def _mark_fail(self, kind: str, message: str) -> None:
        with self._lock:
            self._fails += 1
            idx = min(len(_BACKOFF_STEPS) - 1, max(0, self._fails - 1))
            self.backoff_s = _BACKOFF_STEPS[idx]
            self.next_retry_at = time.time() + self.backoff_s
            prev = self.status
            self.status = kind
            self.last_error = message
            self.message = f"{message}（{int(self.backoff_s)} 秒后重试）"
            if kind == "offline" and self._fails >= _MAX_FAILS:
                # http(s) 失败时宿主名称会拼在 reason 里（urllib 已替换为主机名，仍兜底清洗）
                self.last_error = scrub_hosts(self.last_error)
                self.message = scrub_hosts(self.message)
            self._registered = False if kind in ("unsupported", "unauthorized") else self._registered
        if prev != kind or self._fails <= 1:
            # 连接层噪声（离线/凭证/接口未开放/网络瞬断）本地记 warn 即可：客户端已自动退避重连，
            # 不应作为异常上报云端；只有非瞬时的意外错误才按 error 处理。
            level = "warn" if (kind in ("unsupported", "unauthorized", "offline") or _is_transient_net_error(message)) else "error"
            self._log_transition(level, f"共享算力连接异常 [{kind}]：{message}（退避 {int(self.backoff_s)}s）")

    def _repair_auth_credentials(self) -> bool:
        """节点凭证被服务端拒绝（401/403）时自动重新签发。

        - 未登录：重新申请匿名算力令牌（只提供算力，不归属账号、不计积分）
        - 已登录：强制换发账号托管令牌
        签发成功后 ensure_* 内部已 reload（generation 递增，旧线程退出）；
        受 `_AUTH_REPAIR_MIN_S` 限频，失败则返回 False 由调用方继续退避重试。
        """
        now = time.time()
        before = self._cfg()["token"]
        with self._lock:
            if now - self._auth_repair_at < _AUTH_REPAIR_MIN_S:
                return False
            self._auth_repair_at = now
        try:
            from app.services import cloud_sync

            if cloud_sync.status(sync=False).get("logged_in"):
                res = cloud_sync.ensure_node_token(force=True)
            else:
                res = cloud_sync.ensure_anonymous_node_token(force=True)
        except Exception as exc:  # noqa: BLE001
            self._note("warn", f"自动重新签发节点凭证失败：{type(exc).__name__}: {exc}")
            return False
        after = self._cfg()["token"]
        if isinstance(res, dict) and res.get("ok") and after and after != before:
            self._note("info", "节点凭证无效，已自动重新签发，正在重新连接")
            return True
        detail = ""
        if isinstance(res, dict):
            detail = str(res.get("message") or res.get("reason") or "")
        self._note("warn", f"自动重新签发节点凭证未成功：{detail or '未签发新凭证'}")
        return False

    def _mark_ok(self, message: str = "") -> None:
        with self._lock:
            changed = self.status != "online" or not self._registered
            self._fails = 0
            self.backoff_s = 0.0
            self.next_retry_at = 0.0
            self.last_error = ""
            self.status = "online"
            if message:
                self.message = message
            elif not self.message or changed:
                self.message = "已连接后台，共享算力就绪"
        if changed:
            self._log_transition("info", f"共享算力已连接（节点 {self.node_name}）")

    # ------------------------------------------------------------------ 状态计算
    def _slots(self) -> List[Dict[str, Any]]:
        return model_manager.manager.status_list()

    def _model_lists(self) -> Dict[str, Any]:
        """一次计算三类模型清单（注册 / 运行中 / 可懒加载），带 2 秒短缓存。

        - running：已加载就绪，社区任务可直接执行（派单优先）；
        - lazy：懒加载开启时未就绪但支持按需自动加载的模型（仅作兜底，不轻易派单）；
        - registered = running + lazy。
        候选 = 后台登记的 provider_models（为空时用硬件推荐逆合成模型）+ 独立正向模型；
        正向模型不参与逆合成排序，之前漏掉导致「正向模型没有注册」，这里显式补入。
        """
        cfg = self._cfg()
        mgr = model_manager.manager
        lazy_ok = bool(runtime_config.get("lazy_load"))
        states = {s.spec.key: s.state for s in mgr.slots.values()}
        sig = (tuple(cfg["models"]), lazy_ok, tuple(sorted(states.items())),
               tuple(sorted((s.spec.key, int(getattr(s, "inflight", 0) or 0)) for s in mgr.slots.values())))
        now = time.time()
        cached = getattr(self, "_ml_cache", None)
        if cached and cached[0] == sig and now - cached[1] < 2.0:
            return cached[2]
        rec = hardware.recommendations(state_by_key=states)
        by_key = {it["key"]: it for it in rec["models"]}
        wanted = [k for k in cfg["models"] if catalog.get_spec(k) is not None]
        candidates = list(wanted) if wanted else list(rec["recommended_models"])
        if catalog.FORWARD_MODEL.key not in candidates:
            candidates.append(catalog.FORWARD_MODEL.key)
        running: List[str] = []
        lazy: List[str] = []
        for k in candidates:
            item = by_key.get(k, {})
            if not (item.get("installed") and item.get("can_run_idle")):
                continue
            state = states.get(k)
            if state == "ready":
                running.append(k)
            elif lazy_ok and state in ("unloaded", "failed", None, "loading"):
                lazy.append(k)
        data = {
            "registered": running + lazy,
            "running": running,
            "lazy": lazy,
            "recommendations": rec,
            "states": states,
            "by_key": by_key,
        }
        self._ml_cache = (sig, now, data)
        return data

    def registered_models(self) -> List[str]:
        """本节点**注册上报**的模型：运行中 + 支持懒加载启动（与云端调度口径一致）。"""
        return list(self._model_lists()["registered"])

    def running_models(self) -> List[str]:
        """当前已加载就绪、可直接执行社区任务的模型（派单优先）。"""
        return list(self._model_lists()["running"])

    def lazy_models(self) -> List[str]:
        """支持懒加载启动的模型（懒加载开启时：可运行且当前未就绪，仅作派单兜底）。"""
        return list(self._model_lists()["lazy"])

    def share_models(self) -> List[str]:
        """上报与接单使用的注册模型列表（与 `registered_models()` 单一来源）。"""
        return self.registered_models()

    def registration_payload(self) -> Dict[str, Any]:
        """注册 / 心跳携带的模型与设备能力信息，供服务端按情况配置调用。"""
        cfg = self._cfg()
        lists = self._model_lists()
        busy = self.busy_snapshot()
        states = lists["states"]
        rec = lists["recommendations"]
        by_key = lists["by_key"]
        keys = list(lists["registered"])
        running = list(lists["running"])
        lazy = list(lists["lazy"])
        running_set = set(running)
        lazy_set = set(lazy)
        # v0.3.10 重构时误删了局部的 mgr 赋值，导致注册/心跳线程首次调用即 NameError 退出
        default = model_manager.manager.default_model()
        models = [
            {
                "key": k,
                "label": by_key[k]["label"],
                "state": states.get(k, "unloaded"),
                "default": k == default,
                "running": k in running_set,
                "lazy_load": k in lazy_set,
                "tier": by_key[k]["tier"],
                "est_ram_gb": by_key[k]["est_ram_gb"],
                "est_vram_gb": by_key[k]["est_vram_gb"],
                "est_load_s": by_key[k]["est_load_s"],
                "capability": by_key[k]["capability"],
                "recommended": by_key[k]["recommended"],
            }
            for k in keys
        ]
        dev = rec["device"]
        try:
            from app.services import diagnostics
            device_code = diagnostics.device_code()
        except Exception:  # noqa: BLE001
            device_code = ""
        return {
            "node_name": cfg["node_name"],
            "device_code": device_code,
            "protocol_version": PROTOCOL_VERSION,
            "models": models,
            "registered_models": keys,
            "running_models": running,
            "lazy_load_models": lazy,
            "lazy_load_enabled": bool(runtime_config.get("lazy_load")),
            "shared_models": keys,
            "busy": busy,
            "hardware": {
                "cpu_cores": dev["cpu"]["cores"],
                "cpu_model": dev["cpu"]["model"],
                "ram_total_gb": dev["memory"]["total_gb"],
                "ram_available_gb": dev["memory"]["available_gb"],
                "gpu": (dev["gpu"] or {}).get("name"),
                "vram_total_gb": dev["gpu_vram_total_gb"],
                "vram_free_gb": dev["gpu_vram_free_gb"],
            },
            "recommended_models": rec["recommended_models"],
            "version": config.VERSION,
        }

    def local_busy(self) -> bool:
        """本地是否有作业或模型在加载（idle_only 时用于暂停接单）。"""
        try:
            if model_manager.manager.loaded_count().get("loading", 0) > 0:
                return True
        except Exception:  # noqa: BLE001
            pass
        from app.services import job_manager as jm_mod

        return jm_mod.jobs.has_local_work()

    def busy_snapshot(self) -> Dict[str, Any]:
        """繁忙度 / 负载快照：注册、心跳、接单与后台页面共用。

        - community_running / community_pending：已领取且正在执行 / 仍在排队的社区任务数
        - local_pending / local_running：本地推理（sync / api / admin）排队与执行数
        - loading_models：正在加载的模型数
        - queue_by_model：每模型排队与执行构成（本地 / 社区），便于排查任务卡在哪个模型
        - effort：在途压力 = 社区在途 + 0.5 × 本地在途（云端按共享份额判断是否让给其他节点）
        - busy / reason：是否不宜再接单及原因（本地优先、模型加载中、社区缓冲已满）
        - accepting：当前是否可接单（在线 + 非 busy）
        """
        cfg = self._cfg()
        from app.services import job_manager as jm_mod

        with self._lock:
            online = self.status == "online" and self._registered
        try:
            snap = jm_mod.jobs.queue_snapshot()
        except Exception:  # noqa: BLE001
            snap = {}
        try:
            loading_models = int(model_manager.manager.loaded_count().get("loading", 0) or 0)
        except Exception:  # noqa: BLE001
            loading_models = 0
        community_running = int(snap.get("community_running", 0) or 0)
        community_pending = int(snap.get("community_pending", 0) or 0)
        local_pending = int(snap.get("local_pending", 0) or 0)
        local_running = int(snap.get("local_running", 0) or 0)
        community_inflight = community_running + community_pending
        max_conc = max(1, int(cfg["max_concurrency"] or 1))
        max_queue = max(0, int(cfg["max_queue"] or 0))
        capacity = max_conc + max_queue

        reason = ""
        if cfg["idle_only"] and loading_models > 0:
            reason = "模型加载中"
        elif cfg["idle_only"] and (local_pending > 0 or local_running > 0):
            reason = "本地任务优先"
        elif community_inflight >= capacity:
            reason = "社区缓冲已满"
        # 本地在途始终计入繁忙度（即使未开启 idle_only，云端也可据此优先把任务分给更闲的节点）
        busy = bool(reason)
        accepting = bool(online and not busy)
        effort = round(community_inflight + 0.5 * (local_pending + local_running), 2)
        util_pct = int(round(min(100.0, max(0.0, community_inflight / float(capacity)) * 100.0))) if capacity > 0 else 0
        by_model = snap.get("queue_by_model") or {}
        return {
            "ts": round(time.time(), 3),
            "online": online,
            "busy": busy,
            "reason": reason,
            "accepting": accepting,
            "idle_only": bool(cfg["idle_only"]),
            "community_running": community_running,
            "community_pending": community_pending,
            "community_inflight": community_inflight,
            "local_pending": local_pending,
            "local_running": local_running,
            "loading_models": loading_models,
            "max_concurrency": max_conc,
            "max_queue": max_queue,
            "capacity": capacity,
            "util_pct": util_pct,
            "effort": effort,
            "queue_total": int(snap.get("queued", 0) or 0),
            "running_total": int(snap.get("running", 0) or 0),
            "queue_by_model": {
                str(k): {
                    "local": int(v.get("local", 0) or 0),
                    "community": int(v.get("community", 0) or 0),
                    "community_running": int(v.get("community_running", 0) or 0),
                }
                for k, v in by_model.items()
                if int(v.get("local", 0) or 0) or int(v.get("community", 0) or 0) or int(v.get("community_running", 0) or 0)
            },
        }

    def accepting_jobs(self) -> bool:
        with self._lock:
            if self.status != "online":
                return False
        return bool(self.busy_snapshot()["accepting"])

    def _current_job_payload(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            items = list(self.active.items())
        for pjob_id, job in items:
            if job.status in ("queued", "running"):
                return {"job_id": pjob_id, "kind": job.kind, "model": job.model, "status": job.status}
        return None

    def _heartbeat_payload(self) -> Dict[str, Any]:
        cfg = self._cfg()
        payload = self.registration_payload()
        busy = self.busy_snapshot()
        active_jobs = self._active_jobs()
        payload.update(
            {
                "accepting_jobs": bool(busy["accepting"]) and self._alive(self._generation),
                "idle_only": cfg["idle_only"],
                # 兼容字段（历史只报 active 计数）+ 繁忙度快照（云端按 effort/份额均衡派单）
                "load": {
                    "running": len([j for j in active_jobs if j.status == "running"]),
                    "queued": len([j for j in active_jobs if j.status == "queued"]),
                    "community_inflight": busy["community_inflight"],
                    "local_inflight": busy["local_pending"] + busy["local_running"],
                    "effort": busy["effort"],
                    "util_pct": busy["util_pct"],
                },
                "busy": busy,
                "current_job": self._current_job_payload(),
                "stats": dict(self.stats),
            }
        )
        return payload

    def _active_jobs(self) -> List[Any]:
        with self._lock:
            return list(self.active.values())

    # ------------------------------------------------------------------ 心跳 / 注册
    def _heartbeat_loop(self, gen: int) -> None:
        while self._alive(gen):
            cfg = self._cfg()
            if not (cfg["enabled"] and cfg["server"] and cfg["token"]):
                return
            with self._lock:
                registered = self._registered
                wait_retry = time.time() < self.next_retry_at
            if not registered:
                if wait_retry:
                    remaining = self.next_retry_at - time.time()
                    if not self._sleep(gen, min(1.0, max(0.05, remaining))):
                        return
                    continue
                payload = self.registration_payload()
                kind, _code, data, msg = self._request("POST", "/provider/register", payload, timeout=8.0)
                if kind == "ok":
                    with self._lock:
                        self._registered = True
                        self.registered_at = time.time()
                        self.last_heartbeat_at = time.time()
                    self._mark_ok()
                else:
                    self._mark_fail(kind, msg)
                    if kind == "unauthorized" and self._repair_auth_credentials():
                        return
                    continue
                if not self._hb_sleep(gen, _HEARTBEAT_INTERVAL_S):
                    return
                continue

            # 已注册 → 心跳
            kind, _code, data, msg = self._request("POST", "/provider/heartbeat", self._heartbeat_payload(), timeout=8.0)
            if kind == "ok":
                with self._lock:
                    self.last_heartbeat_at = time.time()
                self._mark_ok()
            else:
                self._mark_fail(kind, msg)
                # 网络抖动：保持 registered，仅退避后继续心跳；401/403/404 需重新注册
                if kind in ("offline", "error"):
                    with self._lock:
                        self._registered = True
            if not self._hb_sleep(gen, _HEARTBEAT_INTERVAL_S):
                return

    # ------------------------------------------------------------------ 接单
    def _claim_loop(self, gen: int) -> None:
        while self._alive(gen):
            if not self._alive(gen):
                return
            with self._lock:
                online = self.status == "online" and self._registered
            if not online:
                if not self._sleep(gen, 0.8):
                    return
                continue
            if not self.accepting_jobs():
                if not self._sleep(gen, 1.2):
                    return
                continue
            lists = self._model_lists()
            models = list(lists["registered"])
            if not models:
                if not self._sleep(gen, 2.0):
                    return
                continue
            claim_payload = {
                "models": models,
                "running_models": list(lists["running"]),
                "lazy_load_models": list(lists["lazy"]),
                "max_wait_s": int(_CLAIM_WAIT_S),
                "busy": self.busy_snapshot(),
            }
            kind, _code, data, msg = self._request(
                "POST", "/provider/claim", claim_payload, timeout=_CLAIM_WAIT_S + 10.0
            )
            if kind == "ok":
                with self._lock:
                    self.last_claim_at = time.time()
                job = data.get("job") if isinstance(data, dict) else None
                if isinstance(job, dict) and job:
                    self._handle_claim(job)
                else:
                    # 按服务端建议退避（带随机抖动），避免多节点同时空转打服务器
                    retry = float(data.get("retry_after_s", 3) if isinstance(data, dict) else 3)
                    wait = max(1.0, min(30.0, retry)) + random.uniform(0, 2.0)
                    if not self._sleep(gen, wait):
                        return
            elif kind in ("unsupported", "unauthorized"):
                # 连接层已标记，等心跳线程重连
                if not self._sleep(gen, 2.0):
                    return
            else:
                if not self._sleep(gen, 3.0):
                    return

    def _handle_claim(self, job: Dict[str, Any]) -> None:
        from app.services import job_manager as jm_mod

        pjob_id = str(job.get("job_id") or job.get("id") or "").strip()
        kind = str(job.get("kind") or "predict")
        params = job.get("params") if isinstance(job.get("params"), dict) else {}
        lease_id = str(job.get("lease_id") or "")
        fingerprint = str(job.get("task_fingerprint") or "")
        model = job.get("model") or params.get("model")
        if not pjob_id:
            self._note("warn", "收到缺少 job_id 的社区任务，已忽略")
            return
        try:
            j = jm_mod.jobs.submit(
                kind,
                dict(params),
                model=model,
                source="community",
                user={"id": None, "name": "community"},
                client_request_id="provider:" + pjob_id,
                job_id="pg-" + pjob_id[:48],
                lease_id=lease_id,
            )
        except AppError as exc:
            code = str(exc.code or "INVALID_TASK")
            retriable = code in _RETRIABLE_CODES and code not in _DETERMINISTIC_CODES
            self._note("warn", f"社区任务 {pjob_id[:8]} 无法执行（{code}）：{exc.message}")
            self._report_fail_direct(pjob_id, lease_id, exc.message, fingerprint, error_code=code, retriable=retriable)
            return
        except Exception as exc:  # noqa: BLE001
            self._note("error", f"社区任务 {pjob_id[:8]} 入队失败：{exc}")
            self._report_fail_direct(
                pjob_id, lease_id, str(exc), fingerprint, error_code="DEVICE_ERROR", retriable=True
            )
            return
        with self._lock:
            self.active[pjob_id] = j
            self._fingerprints[pjob_id] = fingerprint
            self.stats["claimed"] += 1
            self._result_attempts.pop(pjob_id, None)
        self._note("info", f"接到社区任务 {pjob_id[:8]}（{kind} · {j.model}）")
        self.request_publish()

    def _report_fail_direct(
        self,
        pjob_id: str,
        lease_id: str,
        message: str,
        fingerprint: str = "",
        *,
        error_code: str = "INVALID_TASK",
        retriable: bool = False,
    ) -> None:
        """入队前失败直接上报：节点资源/能力不足按可重试处理（云端换节点重派），任务本身错误不回队。"""
        threading.Thread(
            target=self._request,
            args=("POST", f"/provider/jobs/{pjob_id}/fail"),
            kwargs={
                "payload": {
                    "lease_id": lease_id,
                    "error": message[:500],
                    "error_code": error_code or "INVALID_TASK",
                    "retriable": bool(retriable),
                    "task_fingerprint": fingerprint,
                },
                "timeout": 8.0,
            },
            daemon=True,
        ).start()

    @staticmethod
    def _failure_payload(job: Any, lease_id: str, fingerprint: str) -> Dict[str, Any]:
        code = str(getattr(job, "error_code", "") or "")
        text = str(getattr(job, "error", "") or "")
        low = text.lower()
        retriable = code in _RETRIABLE_CODES or (
            code in ("WORKER_ERROR", "INTERNAL") and any(h in low for h in _TRANSIENT_HINTS)
        )
        if code in _DETERMINISTIC_CODES:
            retriable = False
        # 云端成功回队的错误码以 RETROSIN_* 为准；节点本地码（INSUFFICIENT_MEMORY / MODEL_LOAD_FAILED 等）
        # 映射为云端可识别的 RETROSIN_*，避免云端按「未知错误」保守终止而不是换节点重派。
        cloud_codes = {
            "INSUFFICIENT_MEMORY": "RETROSIN_INSUFFICIENT_MEMORY",
            "MODEL_LOAD_FAILED": "RETROSIN_MODEL_LOAD_FAILED",
            "WORKER_OOM": "RETROSIN_WORKER_OOM",
            "INFER_TIMEOUT": "RETROSIN_INFER_TIMEOUT",
            "DEVICE_ERROR": "RETROSIN_DEVICE_ERROR",
        }
        out_code = code or ("RETROSIN_DEVICE_ERROR" if retriable else "RETROSIN_INVALID_TASK")
        if retriable and out_code in cloud_codes:
            out_code = cloud_codes[out_code]
        return {
            "lease_id": lease_id,
            "error": text[:500] or "执行失败",
            "error_code": out_code,
            "retriable": retriable,
            "task_fingerprint": fingerprint,
        }

    # ------------------------------------------------------------------ 结果 / 进度上报
    def _report_loop(self, gen: int) -> None:
        while self._alive(gen):
            if not self._sleep(gen, 1.5):
                return
            items = self._active_items()
            if not items:
                continue
            with self._lock:
                online = self.status == "online" and self._registered
            if not online:
                continue
            for pjob_id, job in items:
                if not self._alive(gen):
                    return
                self._report_one(pjob_id, job)

    def _active_items(self) -> List[Tuple[str, Any]]:
        with self._lock:
            return list(self.active.items())

    def _drop_active(self, pjob_id: str) -> None:
        with self._lock:
            self.active.pop(pjob_id, None)
            self._last_progress.pop(pjob_id, None)
            self._result_attempts.pop(pjob_id, None)
            self._fingerprints.pop(pjob_id, None)
        self.request_publish()

    def _report_one(self, pjob_id: str, job: Any) -> None:
        lease_id = job.lease_id or ""
        fingerprint = self._fingerprints.get(pjob_id, "")
        base = f"/provider/jobs/{pjob_id}"
        status = job.status
        if status in ("queued", "running"):
            now = time.time()
            last = self._last_progress.get(pjob_id, 0.0)
            if now - last >= 3.0:
                snap = job.snapshot()
                progress = snap.get("progress") or {}
                self._last_progress[pjob_id] = now
                kind, _c, _d, _m = self._request(
                    "POST", base + "/progress", {"lease_id": lease_id, "progress": progress, "task_fingerprint": fingerprint}, timeout=8.0
                )
                if kind == "ok":
                    self.last_progress_at = now
            return

        if status == "done":
            kind, code, _d, msg = self._request(
                "POST", base + "/result", {"lease_id": lease_id, "result": _json_safe(job.result), "task_fingerprint": fingerprint}, timeout=15.0
            )
            if kind == "ok" or code in (409, 410):
                with self._lock:
                    self.stats["done" if kind == "ok" else "released"] += 1
                if kind != "ok":
                    self._note("warn", f"社区任务 {pjob_id[:8]} 结果被拒（租约失效 {code}）：{msg}")
                self._drop_active(pjob_id)
            else:
                self._retry_or_give_up(pjob_id, "result", msg)
            return

        if status == "failed":
            kind, code, _d, msg = self._request(
                "POST", base + "/fail", self._failure_payload(job, lease_id, fingerprint), timeout=8.0
            )
            if kind == "ok" or code in (409, 410):
                with self._lock:
                    self.stats["failed"] += 1
                self._note("warn", f"社区任务 {pjob_id[:8]} 失败并已上报：{(job.error or '')[:160]}")
                self._drop_active(pjob_id)
            else:
                self._retry_or_give_up(pjob_id, "fail", msg)
            return

        if status == "cancelled":
            reason = "本地任务优先，已释放回队" if job.preempted else (job.error or "已取消")
            kind, code, _d, msg = self._request(
                "POST", base + "/release", {"lease_id": lease_id, "reason": reason, "retriable": True, "task_fingerprint": fingerprint}, timeout=8.0
            )
            if kind == "ok" or code in (409, 410):
                with self._lock:
                    self.stats["released"] += 1
                self._note("info", f"社区任务 {pjob_id[:8]} 已释放：{reason}")
                self._drop_active(pjob_id)
            else:
                self._retry_or_give_up(pjob_id, "release", msg)
            return

    def _retry_or_give_up(self, pjob_id: str, what: str, msg: str) -> None:
        with self._lock:
            attempts = self._result_attempts.get(pjob_id, 0) + 1
            self._result_attempts[pjob_id] = attempts
            self.stats["report_failed"] += 1
        if attempts >= _MAX_FAILS:
            self._note("error", f"社区任务 {pjob_id[:8]} 的 {what} 上报连续失败 {attempts} 次，放弃：{msg}")
            self._drop_active(pjob_id)

    # ------------------------------------------------------------------ 本地抢占
    def _install_preempt_hook(self) -> None:
        from app.services import job_manager as jm_mod

        if self.preempt_hook_installed:
            return
        self.preempt_hook_installed = True

        def _hook(job: Any) -> None:
            self.on_preempt(job)

        def _busy_hook(*_args: Any, **_kwargs: Any) -> None:
            # 本地任务入队/开始/完成时尽快把繁忙度上报云端
            self.request_publish()

        jm_mod.jobs.preempt_hook = _hook
        jm_mod.jobs.change_hook = _busy_hook

    def on_preempt(self, job: Any) -> None:
        """本地作业抢占了正在执行的社区任务：只做记录，释放动作在 report 线程里发 /release。"""
        pjob_id = ""
        with self._lock:
            for key, active in self.active.items():
                if active is job:
                    pjob_id = key
                    break
        if pjob_id:
            self._note("info", f"本地任务到达，抢占社区任务 {pjob_id[:8]}（将释放回队）")

    # ------------------------------------------------------------------ 后台快照
    def snapshot(self) -> Dict[str, Any]:
        from app.services import job_manager as jm_mod

        cfg = self._cfg()
        lists = self._model_lists()
        busy = self.busy_snapshot()
        with self._lock:
            active = []
            for pjob_id, job in self.active.items():
                snap = job.snapshot()
                active.append(
                    {
                        "provider_job_id": pjob_id,
                        "job_id": snap.get("job_id"),
                        "kind": snap.get("kind"),
                        "model": snap.get("model"),
                        "status": snap.get("status"),
                        "progress": snap.get("progress"),
                        "created_at": snap.get("created_at"),
                    }
                )
            data = {
                "status": self.status,
                "message": self.message,
                "enabled": bool(cfg["enabled"]),
                "server": cfg["server"],
                "node_name": cfg["node_name"] or runtime_config.get("node_name"),
                "token_set": bool(cfg["token"]),
                "idle_only": cfg["idle_only"],
                "max_concurrency": cfg["max_concurrency"],
                "models": list(lists["registered"]),
                "registered_models": list(lists["registered"]),
                "running_models": list(lists["running"]),
                "lazy_load_models": list(lists["lazy"]),
                "lazy_load_enabled": bool(runtime_config.get("lazy_load")),
                "recommended_models": lists["recommendations"]["recommended_models"],
                "online": self.status == "online" and self._registered,
                "accepting": self.accepting_jobs(),
                "busy": busy,
                "busy_state": "busy" if busy["busy"] else ("open" if busy["accepting"] else "closed"),
                "accepting_reason": busy["reason"],
                "registered_at": self.registered_at,
                "last_heartbeat_at": self.last_heartbeat_at,
                "last_claim_at": self.last_claim_at,
                "last_progress_at": self.last_progress_at,
                "next_retry_at": self.next_retry_at,
                "backoff_s": self.backoff_s,
                "last_error": self.last_error,
                "stats": dict(self.stats),
                "active": active,
                "recent": list(self.recent[-20:]),
                "supported": self.status not in ("unsupported", "unauthorized"),
            }
        try:
            data["community_today"] = jm_mod.jobs.community_stats_today()
        except Exception:  # noqa: BLE001
            data["community_today"] = {"claimed": 0, "done": 0, "failed": 0}
        return data

    # ------------------------------------------------------------------ 控制
    def reconnect(self) -> Dict[str, Any]:
        return self.reload()


agent = ProviderAgent()
