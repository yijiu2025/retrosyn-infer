"""模型池管理器（网关侧）：每个模型 = 一个常驻 worker 子进程。

职责：
- 按需拉起 `app.workers.model_worker`（进程内单线程加载 → 再起 HTTP）
- 读取 worker 的 state 文件跟踪加载进度；加载完成后保持常驻（不重复加载）
- 卸载 / 崩溃检测 / 空闲卸载 / 常驻上限 LRU 淘汰 / 内存守卫
- 给 API 与后台提供统一的模型状态列表
"""
from __future__ import annotations

import json
import math
import os
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app import config
from app.errors import AppError
from app.services import ascii_path, catalog, event_log, hardware, load_progress, runtime_config, runtime_info, worker_client
from app.services.proc import child_python

ROOT = config.ROOT
STATE_DIR = config.data_dir() / "state"
LOG_DIR = config.data_dir() / "logs"

_LOAD_TIMEOUT_S = 900.0
# 模型进程健康检查失败后的自愈策略：短时间窗口内最多自动重启 N 次，超过则停止并上报真实故障
_RESTART_WINDOW_S = 600.0
_RESTART_MAX = 3


def _atomic_write(path: Path, payload: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp), str(path))
    except OSError:
        pass


def _smooth_loading_progress(sf: Dict[str, Any], now: float) -> float:
    """把 worker 状态文件里的阶段进度锚点按阶段耗时平滑推进（0~99）。

    worker 只在阶段切换时写一次状态文件（不额外起心跳线程：Windows 下加载阶段
    进程内已有线程会让 spawn 规则子进程死锁）。状态文件同时写入阶段插值元数据
    `phase_from / phase_to / phase_est_s / phase_started_at`，网关每 0.4s 读一次
    并按经过时间推进，前端即可看到连续爬升的百分比。"""
    try:
        raw = float(sf.get("progress") or 0.0)
    except (TypeError, ValueError):
        raw = 0.0
    if sf.get("state") != "loading":
        return raw
    try:
        lo = float(sf.get("phase_from", raw) or 0.0)
        hi = float(sf.get("phase_to", raw) or 0.0)
        est = float(sf.get("phase_est_s", 0.0) or 0.0)
        started = float(sf.get("phase_started_at", 0.0) or 0.0)
        if started <= 0.0:
            started = float(sf.get("updated_at") or 0.0)
    except (TypeError, ValueError):
        return raw
    if hi <= lo or est <= 0.0 or started <= 0.0:
        return raw
    elapsed = max(0.0, now - started)
    if elapsed <= est:
        frac = 0.7 * (elapsed / max(est, 0.001))
    else:
        frac = 1.0 - 0.3 * math.exp(-(elapsed - est) / max(est * 0.6, 1.0))
    val = lo + (hi - lo) * frac
    return max(raw, min(99.0, val))


class _ModelSlot:
    def __init__(self, spec: catalog.ModelSpec) -> None:
        self.spec = spec
        self.state = "unloaded"  # unloaded | loading | ready | failed
        self.phase = ""
        self.progress = 0.0
        self.error = ""
        self.pid: Optional[int] = None
        self.port = catalog.worker_port(spec)
        self.load_seconds = 0.0
        self.loaded_at = 0.0
        self.last_used_at = 0.0
        self.last_call_ms = 0.0
        self.last_called_at = 0.0
        self.started_at = 0.0
        self.load_session = ""
        self.inflight = 0
        self.forward: Dict[str, Any] = {
            "key": "",
            "state": "idle",
            "error": "",
            "load_seconds": 0.0,
            "progress": 0.0,
            "loaded": False,
        }
        self._load_lock = threading.Lock()
        self._load_done = threading.Event()
        self._load_done.set()

    @property
    def state_file(self) -> Path:
        return ascii_path.native_file(STATE_DIR / f"worker-{self.spec.key}.json")

    @property
    def log_file(self) -> Path:
        return LOG_DIR / f"worker-{self.spec.key}.log"

    def read_state_file(self) -> Optional[Dict[str, Any]]:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None

    def reset(self) -> None:
        self.state = "unloaded"
        self.phase = ""
        self.progress = 0.0
        self.error = ""
        self.pid = None
        self.load_seconds = 0.0
        self.loaded_at = 0.0
        self.started_at = 0.0
        self.forward = {"key": "", "state": "idle", "error": "", "load_seconds": 0.0, "progress": 0.0, "loaded": False}
        self._load_done.set()

    def public(self, default_model: str, preload: List[str]) -> Dict[str, Any]:
        spec = self.spec
        installed = catalog.is_installed(spec)
        eta_seconds = 0.0
        eta_basis = ""
        elapsed = 0.0
        if self.state == "loading" and self.started_at:
            elapsed = round(time.time() - self.started_at, 1)
            expected = load_progress.expected_load_seconds(spec.key, float(spec.est_load_s))
            has_history = expected != float(spec.est_load_s)
            eta_basis = "历史耗时" if has_history else "模型规格"
            progress_eta = 0.0
            # 进入规则阶段（≥42%）后才有真实百分比，此时用进度推算剩余时间更准；
            # 之前权重阶段只有时间插值，直接用历史耗时倒计时，避免 ETA 越等越长
            if self.progress >= 42.0:
                progress_eta = elapsed / (self.progress / 100.0) * (1.0 - self.progress / 100.0)
                eta = 0.35 * max(0.0, expected - elapsed) + 0.65 * progress_eta
                eta_basis = "历史耗时 + 真实进度" if has_history else "真实进度"
            else:
                eta = max(0.0, expected - elapsed)
            eta_seconds = round(min(eta, 1800.0), 1)
        return {
            "key": spec.key,
            "label": spec.label,
            "desc": spec.desc,
            "dirname": spec.dirname,
            "tier": spec.tier,
            "installed": installed,
            "state": "unavailable" if not installed else self.state,
            "phase": self.phase,
            "progress": round(self.progress, 1),
            "eta_seconds": eta_seconds,
            "eta_basis": eta_basis,
            "elapsed": elapsed,
            "error": self.error,
            "port": self.port,
            "pid": self.pid,
            "load_seconds": self.load_seconds,
            "loaded_at": self.loaded_at,
            "last_used_at": self.last_used_at,
            "last_call_ms": round(self.last_call_ms, 1),
            "last_called_at": self.last_called_at,
            "inflight": self.inflight,
            "default": spec.key == default_model,
            "preload": spec.key in preload,
            "current": spec.key == default_model,
            "est_memory_gb": spec.est_memory_gb,
            "size_bytes": catalog.dir_size_bytes(spec) if installed else 0,
            "forward": dict(self.forward),
        }


class ModelManager:
    @staticmethod
    def _load_or_create_worker_token() -> str:
        """持久化 worker 令牌：网关重启后接管的常驻 worker 仍持有旧令牌，随机重生成会导致「worker token 无效」。"""
        token_file = STATE_DIR / ".worker_token"
        try:
            if token_file.exists():
                token = token_file.read_text(encoding="utf-8").strip()
                if token:
                    return token
        except OSError:
            pass
        token = secrets.token_hex(16)
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            token_file.write_text(token, encoding="utf-8")
        except OSError:
            pass
        return token

    def __init__(self) -> None:
        self._slots: Dict[str, _ModelSlot] = {
            spec.key: _ModelSlot(spec)
            for spec in (*catalog.REVERSE_MODELS, catalog.FORWARD_MODEL)
        }
        self._lock = threading.RLock()
        self._load_start_lock = threading.Lock()
        self._bootstrapped = False
        self._monitor_started = False
        self._restarts: Dict[str, List[float]] = {}
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self._worker_token = self._load_or_create_worker_token()
        os.environ[worker_client.WORKER_TOKEN_ENV] = self._worker_token

    @property
    def slots(self) -> Dict[str, _ModelSlot]:
        return self._slots

    # ------------------------------------------------------------------ 基础
    def _slot(self, key: str) -> _ModelSlot:
        slot = self._slots.get(key)
        if slot is None:
            raise AppError(f"未知模型：{key}（可选：{', '.join(catalog.reverse_keys() + [catalog.FORWARD_MODEL.key])}）", 400, "UNKNOWN_MODEL")
        return slot

    def _default_model(self) -> str:
        key = runtime_config.get("default_model") or "uspto50k"
        if key not in self._slots:
            key = "uspto50k"
        return key

    def _preload_list(self) -> List[str]:
        return runtime_config.parse_preload(runtime_config.get("preload_models"))

    def default_model(self) -> str:
        return self._default_model()

    # ------------------------------------------------------------------ 生命周期
    def bootstrap(self) -> None:
        """网关启动时调用：接管已有 worker / 清理僵尸 / 按配置后台预加载。"""
        if self._bootstrapped:
            return
        self._bootstrapped = True
        for key, slot in self._slots.items():
            sf = slot.read_state_file()
            if sf and worker_client.worker_health(slot.port, timeout=1.0):
                self._adopt_from_state(slot, sf)
                if slot.state == "ready":
                    event_log.log_event("info", "model", f"接管已运行的模型进程：{key}（pid {slot.pid}）")
                elif slot.state == "loading":
                    threading.Thread(target=self._watch_external_load, args=(slot,), daemon=True).start()
                continue
            # 端口上可能残留没有 state 文件的进程
            if worker_client.worker_health(slot.port, timeout=0.6):
                self._kill_port_owner(slot)
            if sf:
                self._terminate_pid(sf.get("pid"))
            try:
                slot.state_file.unlink()
            except OSError:
                pass
            slot.reset()

        for key in self._preload_list():
            if key in self._slots and catalog.is_installed(self._slots[key].spec):
                threading.Thread(target=self._preload_one, args=(key,), daemon=True).start()
        fkey = (os.environ.get("RETROSIN_PRELOAD_FORWARD") or "").strip()
        if fkey and fkey.lower() not in ("none", "0", "false", "off"):
            fslot = self._slots.get(catalog.FORWARD_MODEL.key)
            if fslot and catalog.is_installed(fslot.spec):
                threading.Thread(target=self._preload_one, args=(fslot.spec.key,), daemon=True).start()
        self._start_monitor()

    def _preload_one(self, key: str) -> None:
        try:
            self.load(key, reason="preload")
        except Exception as exc:  # noqa: BLE001
            event_log.log_event("error", "model", f"预加载 {key} 失败：{exc}")

    def _adopt_from_state(self, slot: _ModelSlot, sf: Dict[str, Any]) -> None:
        slot.state = sf.get("state") or "ready"
        slot.phase = sf.get("phase") or ""
        slot.progress = float(sf.get("progress") or 0.0)
        slot.error = sf.get("error") or ""
        slot.pid = sf.get("pid")
        slot.load_seconds = float(sf.get("load_seconds") or 0.0)
        slot.loaded_at = sf.get("updated_at") if slot.state == "ready" else 0.0
        slot.started_at = sf.get("started_at") or 0.0
        if isinstance(sf.get("forward"), dict):
            slot.forward = {**slot.forward, **sf["forward"]}
        slot._load_done.set()

    def _watch_external_load(self, slot: _ModelSlot) -> None:
        """接管一个仍在加载中的 worker：轮询 state 文件直到 ready/failed。"""
        deadline = time.time() + _LOAD_TIMEOUT_S
        while time.time() < deadline:
            sf = slot.read_state_file()
            if not sf:
                break
            with self._lock:
                self._adopt_from_state(slot, sf)
            if slot.state in ("ready", "failed"):
                event_log.log_event("info" if slot.state == "ready" else "error", "model", f"模型 {slot.spec.key} 接管完成：{slot.state} {slot.error}".strip())
                return
            time.sleep(1.0)

    def load(self, key: str, *, forward: bool = False, reason: str = "api", evicted_out: Optional[List[str]] = None) -> Dict[str, Any]:
        """同步加载模型（已有加载中的加载则等待同一轮）。成功返回模型公开状态。"""
        slot = self._slot(key)
        if not catalog.is_installed(slot.spec):
            raise AppError(
                f"模型目录不存在或不完整：{catalog.model_dir(slot.spec)}（请把权重放到 RETROSIN_MODELS_DIR）",
                503,
                "MODEL_UNAVAILABLE",
            )
        # 快速路径：已就绪
        with self._lock:
            if slot.state == "ready" and slot.pid and worker_client.worker_health(slot.port, timeout=1.0):
                slot.last_used_at = time.time()
                if forward:
                    self._ensure_forward(slot)
                return slot.public(self._default_model(), self._preload_list())
            if slot.state == "loading":
                waiter = True
            else:
                waiter = False

        if waiter:
            slot._load_done.wait(timeout=_LOAD_TIMEOUT_S)
            with self._lock:
                if slot.state == "ready":
                    if forward:
                        self._ensure_forward(slot)
                    return slot.public(self._default_model(), self._preload_list())
                raise AppError(f"模型 {key} 加载失败：{slot.error or '未知原因'}", 503, "MODEL_LOAD_FAILED")

        if not slot._load_lock.acquire(blocking=False):
            slot._load_done.wait(timeout=_LOAD_TIMEOUT_S)
            with self._lock:
                if slot.state == "ready":
                    return slot.public(self._default_model(), self._preload_list())
                raise AppError(f"模型 {key} 加载失败：{slot.error or '未知原因'}", 503, "MODEL_LOAD_FAILED")

        try:
            with self._lock:
                if slot.state == "ready" and slot.pid and worker_client.worker_health(slot.port, timeout=1.0):
                    return slot.public(self._default_model(), self._preload_list())
                slot.state = "loading"
                slot.phase = "检查资源"
                slot.progress = 0.0
                slot.error = ""
                slot.started_at = time.time()
                slot._load_done.clear()

            with self._load_start_lock:
                # 先按常驻上限淘汰（释放内存），再预判剩余内存/显存是否够启动，避免误拒
                try:
                    evicted = self._evict_if_needed(keep=key)
                    if evicted_out is not None:
                        evicted_out.extend(evicted)
                    self._guard_resources(slot)
                except AppError as exc:
                    with self._lock:
                        if slot.state == "loading" and slot.pid is None:
                            slot.state = "failed"
                            slot.error = exc.message
                            slot.phase = ""
                            slot.progress = 0.0
                    raise

                slot.log_file.parent.mkdir(parents=True, exist_ok=True)
                root_native = config.root_native()
                paths = [str(root_native), str(root_native / "core")]
                current_py_path = os.environ.get("PYTHONPATH", "")
                if current_py_path:
                    paths.append(current_py_path)
                env = ascii_path.child_env({
                    "PYTHONPATH": os.pathsep.join(paths),
                    "RETROSIN_MODELS_DIR": str(config.models_dir_native()),
                    "RETROSIN_RULE_WORKERS": str(config.rule_workers()),
                    worker_client.WORKER_TOKEN_ENV: self._worker_token,
                    "PYTHONUNBUFFERED": "1",
                })
                # 减少 CUDA 显存碎片，避免长时搜索触发 OOM（已有显式配置时尊重用户设置）
                env.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
                env["RETROSIN_FORWARD_PORT"] = str(self._slots[catalog.FORWARD_MODEL.key].port)
                # 规则子进程共享进度与历史耗时所需的会话标识
                env["RETROSIN_LOAD_MODEL"] = key
                env["RETROSIN_LOAD_SESSION"] = f"{key}-{int(time.time() * 1000)}-{secrets.token_hex(3)}"
                load_progress.clear(key)
                # 用 python.exe 而非网关自身的 pythonw：无控制台的 worker 里 loky 规范化
                # 子进程会被系统终止（TerminatedWorkerError），见 proc.child_python 说明。
                worker_py = child_python()
                if slot.spec.tier == "forward":
                    cmd = [
                        worker_py,
                        "-m",
                        "app.workers.forward_worker",
                        "--forward",
                        key,
                        "--port",
                        str(slot.port),
                        "--state-file",
                        str(slot.state_file),
                    ]
                else:
                    cmd = [
                        worker_py,
                        "-m",
                        "app.workers.model_worker",
                        "--model",
                        key,
                        "--port",
                        str(slot.port),
                        "--state-file",
                        str(slot.state_file),
                        "--rule-workers",
                        str(config.rule_workers()),
                    ]
                creationflags = 0
                start_new_session = False
                if os.name == "nt":
                    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
                else:
                    # Linux/macOS 独立进程组：卸载/取消时可一次终止 worker 及其规则子进程
                    start_new_session = True
                log_fh = open(slot.log_file, "ab")
                # 清理上一次加载遗留的 state 文件：新 worker 启动前若读到旧 ready/failed 会被误判
                try:
                    slot.state_file.unlink()
                except OSError:
                    pass
                try:
                    proc = subprocess.Popen(
                        cmd,
                        cwd=str(root_native),
                        env=env,
                        stdout=log_fh,
                        stderr=subprocess.STDOUT,
                        creationflags=creationflags,
                        start_new_session=start_new_session,
                    )
                finally:
                    log_fh.close()
                with self._lock:
                    slot.pid = proc.pid
                    slot.load_session = env["RETROSIN_LOAD_SESSION"]
                my_pid = proc.pid
            event_log.log_event("info", "model", f"启动模型 {key}（pid {proc.pid}，端口 {slot.port}，来源 {reason}）")

            def _cancelled() -> bool:
                """加载期间用户点了卸载：停止写入 slot，避免把 unloaded 覆盖成 failed/ready。"""
                with self._lock:
                    return slot.state != "loading" or slot.pid != my_pid

            deadline = time.time() + _LOAD_TIMEOUT_S
            last_file_state: Dict[str, Any] = {}
            while time.time() < deadline:
                if _cancelled():
                    return slot.public(self._default_model(), self._preload_list())
                if proc.poll() is not None:
                    sf = slot.read_state_file() or last_file_state
                    err = sf.get("error") or f"worker 进程退出（exit={proc.returncode}）"
                    with self._lock:
                        if slot.state != "loading" or slot.pid != my_pid:
                            return slot.public(self._default_model(), self._preload_list())
                        slot.state = "failed"
                        slot.error = err
                        slot.phase = ""
                        slot.pid = None
                        slot.progress = 0.0
                    raise AppError(f"模型 {key} 加载失败：{err}", 503, "MODEL_LOAD_FAILED")
                sf = slot.read_state_file()
                if sf:
                    last_file_state = sf
                    with self._lock:
                        if slot.state != "loading" or slot.pid != my_pid:
                            return slot.public(self._default_model(), self._preload_list())
                        if sf.get("model") == key or sf.get("state") in ("loading", "ready", "failed"):
                            sf_state = sf.get("state")
                            slot.phase = sf.get("phase") or slot.phase
                            if sf_state == "loading":
                                # 状态文件只在阶段切换时写一次；这里按阶段元数据平滑插值，
                                # 让前端进度条/百分比/阶段文案持续前进（旧值不回退）
                                smooth = _smooth_loading_progress(sf, time.time())
                                slot.progress = max(slot.progress, smooth) if slot.progress < 100.0 else smooth
                            else:
                                slot.progress = float(sf.get("progress") or slot.progress)
                            # 规则子进程上报的真实进度（缓存读取字节 / 规则重建条数）优先于时间插值
                            rp = load_progress.read(key, slot.load_session)
                            if rp and sf_state == "loading":
                                real = 42.0 + 56.0 * float(rp.get("percent") or 0.0) / 100.0
                                if real >= slot.progress:
                                    slot.progress = min(98.0, real)
                                    slot.phase = rp.get("detail") or slot.phase
                            if isinstance(sf.get("forward"), dict):
                                slot.forward = {**slot.forward, **sf["forward"]}
                            if sf.get("state") == "ready":
                                slot.state = "ready"
                                slot.phase = ""
                                slot.progress = 100.0
                                slot.load_seconds = float(sf.get("load_seconds") or (time.time() - slot.started_at))
                                slot.loaded_at = time.time()
                                slot.last_used_at = time.time()
                                slot.error = ""
                                load_progress.record_load_seconds(key, slot.load_seconds)
                            elif sf.get("state") == "failed":
                                slot.state = "failed"
                                slot.error = sf.get("error") or "加载失败"
                                slot.phase = ""
                                slot.progress = 0.0
                    if slot.state == "ready" and worker_client.worker_health(slot.port, timeout=1.0):
                        event_log.log_event("info", "model", f"模型 {key} 已就绪（用时 {slot.load_seconds:.1f}s）")
                        if forward:
                            self._ensure_forward(slot)
                        return slot.public(self._default_model(), self._preload_list())
                    if slot.state == "failed":
                        # worker 上报 failed 后进程可能仍然存活（例如 import 阶段失败时 HTTP 监听已先起来），
                        # 此前只改状态不杀进程：残留 worker 会一直占着模型端口，下一次加载直接
                        # 「address already in use」绑不上端口（表现为 ready 却连到旧进程）。这里必须回收。
                        self._terminate_pid(proc.pid)
                        with self._lock:
                            if slot.pid == my_pid:
                                slot.pid = None
                        raise AppError(f"模型 {key} 加载失败：{slot.error}", 503, "MODEL_LOAD_FAILED")
                time.sleep(0.4)

            if _cancelled():
                return slot.public(self._default_model(), self._preload_list())
            self._terminate_pid(proc.pid)
            with self._lock:
                if slot.state != "loading" or slot.pid != my_pid:
                    return slot.public(self._default_model(), self._preload_list())
                slot.state = "failed"
                slot.error = "加载超时"
                slot.phase = ""
                slot.pid = None
            raise AppError(f"模型 {key} 加载超时（{int(_LOAD_TIMEOUT_S)}s）", 504, "MODEL_LOAD_TIMEOUT")
        finally:
            load_progress.clear(key)
            slot._load_done.set()
            slot._load_lock.release()

    def _ensure_forward(self, slot: _ModelSlot) -> None:
        """兼容旧调用：加载独立的正向模型进程。"""
        fkey = catalog.FORWARD_MODEL.key
        fslot = self._slots[fkey]
        with self._lock:
            if fslot.state == "ready" and fslot.pid and worker_client.worker_health(fslot.port, timeout=1.0):
                return
            if fslot.state == "loading":
                return
        self.load(fkey, reason="forward-compat")

    def ensure_forward_ready(self, key: str, wait: bool = True, timeout: float = 120.0) -> None:
        """确保独立正向模型进程就绪（feasibility / use_forward_filter 作业的前置条件）。"""
        fkey = catalog.FORWARD_MODEL.key
        fslot = self._slots[fkey]
        with self._lock:
            ready = fslot.state == "ready" and bool(fslot.pid)
            loading = fslot.state == "loading"
        if ready and worker_client.worker_health(fslot.port, timeout=1.0):
            return
        if not loading:
            self.load(fkey, reason="forward-required")
        if not wait:
            return
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if fslot.state == "ready" and fslot.pid and worker_client.worker_health(fslot.port, timeout=1.0):
                    return
                if fslot.state == "failed":
                    raise AppError(
                        f"正向模型加载失败：{fslot.error or '未知原因'}", 503, "FORWARD_LOAD_FAILED"
                    )
            time.sleep(0.4)
        raise AppError(f"正向模型加载超时（>{int(timeout)}s）", 504, "FORWARD_LOAD_TIMEOUT")

    def forward_owner(self) -> str:
        """返回独立正向模型 key（兼容旧字段名：以前是挂载该模型的逆向 key）。"""
        return catalog.FORWARD_MODEL.key

    def unload(self, key: str) -> Dict[str, Any]:
        slot = self._slot(key)
        with self._lock:
            pid = slot.pid
            inflight = slot.inflight
        if inflight > 0:
            raise AppError(f"模型 {key} 正在执行 {inflight} 个任务，暂不能卸载", 409, "MODEL_BUSY")
        if pid:
            try:
                worker_client.call_worker(slot.port, "/shutdown", {}, timeout=3.0)
            except Exception:  # noqa: BLE001
                pass
            self._wait_exit(pid, timeout=6.0)
            self._terminate_pid(pid)
        else:
            # 可能是网关重启前留下的 worker（有 state 文件但未接管）
            sf = slot.read_state_file()
            if sf and sf.get("pid"):
                self._terminate_pid(sf.get("pid"))
        try:
            slot.state_file.unlink()
        except OSError:
            pass
        with self._lock:
            slot.reset()
        event_log.log_event("info", "model", f"已卸载模型 {key}")
        return slot.public(self._default_model(), self._preload_list())

    def forward_load(self, key: str = "") -> Dict[str, Any]:
        """加载独立正向模型（兼容旧的 /models/{key}/forward/load 路径）。"""
        fkey = catalog.FORWARD_MODEL.key
        return self.load(fkey, reason="forward")

    def forward_unload(self, key: str = "") -> Dict[str, Any]:
        """卸载独立正向模型。"""
        fkey = catalog.FORWARD_MODEL.key
        return self.unload(fkey)

    # ------------------------------------------------------------------ 资源守卫 / 淘汰
    def _guard_resources(self, slot: _ModelSlot) -> None:
        """加载前硬预判：内存/显存不足直接拒绝启动 worker（绝不先启后 OOM）。

        `memory_guard` 开关控制是否叠加安全余量：开启时用峰值 + 余量严格判断，
        关闭时仍按裸峰值硬拦，只是不再额外预留。
        """
        hardware.assert_can_load(slot.spec.key, margin=bool(runtime_config.get("memory_guard")))

    def _evict_if_needed(self, keep: str) -> List[str]:
        """常驻满时按 LRU 卸载非默认空闲模型，返回被自动卸载的 key 列表（供后台提示用户）。"""
        evicted: List[str] = []
        max_resident = int(runtime_config.get("max_resident") or 2)
        max_resident = max(1, max_resident)
        default = self._default_model()
        with self._lock:
            ready = [s for s in self._slots.values() if s.spec.key != keep and s.state == "ready" and s.spec.tier != "forward"]
        if len(ready) < max_resident:
            return evicted
        # 候选：非默认、空闲、最久未用
        candidates = [s for s in ready if s.spec.key != default and s.inflight == 0]
        candidates.sort(key=lambda s: s.last_used_at or 0.0)
        while len(ready) >= max_resident and candidates:
            victim = candidates.pop(0)
            event_log.log_event("info", "model", f"常驻已满（{max_resident}），自动卸载最久未用的模型 {victim.spec.key}")
            try:
                self.unload(victim.spec.key)
                evicted.append(victim.spec.key)
            except Exception as exc:  # noqa: BLE001
                event_log.log_event("warn", "model", f"自动卸载 {victim.spec.key} 失败：{exc}")
            with self._lock:
                ready = [s for s in self._slots.values() if s.spec.key != keep and s.state == "ready" and s.spec.tier != "forward"]
        if len(ready) >= max_resident:
            raise AppError(
                f"常驻模型已达上限（{max_resident}），且正在运行的模型都忙。请先卸载一个模型或调大最大常驻数。",
                409,
                "MAX_RESIDENT",
            )
        return evicted

    # ------------------------------------------------------------------ 使用中标记
    def acquire(self, key: str) -> None:
        slot = self._slot(key)
        with self._lock:
            slot.inflight += 1
            slot.last_used_at = time.time()

    def release(self, key: str) -> None:
        slot = self._slots.get(key)
        if slot is not None:
            with self._lock:
                slot.inflight = max(0, slot.inflight - 1)
                slot.last_used_at = time.time()

    def touch(self, key: str) -> None:
        slot = self._slots.get(key)
        if slot is not None:
            slot.last_used_at = time.time()

    # ------------------------------------------------------------------ 状态
    def is_ready(self, key: str) -> bool:
        slot = self._slots.get(key)
        return bool(slot and slot.state == "ready" and slot.pid)

    def worker_healthy(self, key: str) -> bool:
        """就绪且对应 worker 进程仍可响应（供可用模型列表实时过滤）。"""
        slot = self._slots.get(key)
        if not slot or slot.state != "ready" or not slot.pid:
            return False
        try:
            return bool(worker_client.worker_health(slot.port, timeout=0.8))
        except Exception:  # noqa: BLE001
            return False

    def record_call(self, key: str, duration_ms: float) -> None:
        """记录最近一次调用耗时（供可用模型列表与后台展示）。"""
        slot = self._slots.get(key)
        if slot is None:
            return
        now = time.time()
        slot.last_used_at = now
        slot.last_called_at = now
        slot.last_call_ms = max(0.0, float(duration_ms or 0.0))

    def worker_port(self, key: str) -> int:
        return self._slot(key).port

    def status_list(self) -> List[Dict[str, Any]]:
        default = self._default_model()
        preload = self._preload_list()
        with self._lock:
            return [self._slots[k].public(default, preload) for k in (*catalog.reverse_keys(), catalog.FORWARD_MODEL.key)]

    def forward_public(self) -> Dict[str, Any]:
        """独立正向模型状态（兼容旧版嵌套在逆向 worker 上的状态回退）。"""
        fslot = self._slots[catalog.FORWARD_MODEL.key]
        with self._lock:
            fwd = dict(fslot.forward)
            state = fslot.state
            if state in ("ready", "loading", "failed"):
                return {
                    "key": catalog.FORWARD_MODEL.key,
                    "label": catalog.FORWARD_MODEL.label,
                    "installed": catalog.is_installed(catalog.FORWARD_MODEL),
                    "state": state,
                    "loaded": state == "ready",
                    "progress": round(float(fslot.progress), 1),
                    "error": fslot.error,
                    "phase": fslot.phase,
                    "load_seconds": fslot.load_seconds,
                    "pid": fslot.pid,
                    "port": fslot.port,
                    "owner": "",
                }
            # 兼容网关重启后接管的旧 worker（内嵌正向模型仍在运行）
            for slot in self._slots.values():
                if slot.spec.tier == "forward":
                    continue
                old_fwd = dict(slot.forward)
                if old_fwd.get("state") == "ready":
                    return {
                        "key": catalog.FORWARD_MODEL.key,
                        "label": catalog.FORWARD_MODEL.label,
                        "installed": catalog.is_installed(catalog.FORWARD_MODEL),
                        "state": "ready",
                        "loaded": True,
                        "progress": 100.0,
                        "error": "",
                        "owner": slot.spec.key,
                    }
        return {
            "key": catalog.FORWARD_MODEL.key,
            "label": catalog.FORWARD_MODEL.label,
            "installed": catalog.is_installed(catalog.FORWARD_MODEL),
            "state": "idle",
            "loaded": False,
            "progress": 0.0,
            "error": "",
            "phase": "",
            "load_seconds": 0.0,
            "pid": None,
            "port": fslot.port,
            "owner": "",
        }

    def runtime_summary(self) -> Dict[str, Any]:
        """兼容旧 /v1/models 的 runtime 字段（当前主模型状态）。"""
        default = self._default_model()
        slot = self._slots.get(default)
        if slot is None:
            return {"state": "unloaded", "model": "", "phase": "", "error": "", "progress": 0.0, "load_seconds": 0.0, "forward": self.forward_public()}
        return {
            "state": slot.state,
            "model": slot.spec.key if slot.state in ("ready", "loading", "failed") else "",
            "phase": slot.phase,
            "error": slot.error,
            "progress": round(slot.progress, 1),
            "load_seconds": slot.load_seconds,
            "forward": self.forward_public(),
        }

    def loaded_keys(self) -> List[str]:
        with self._lock:
            return [k for k, s in self._slots.items() if s.state == "ready"]

    def loaded_count(self) -> Dict[str, int]:
        with self._lock:
            states = [s.state for s in self._slots.values()]
        return {
            "loaded": states.count("ready"),
            "loading": states.count("loading"),
            "failed": states.count("failed"),
            "unloaded": states.count("unloaded"),
        }

    # ------------------------------------------------------------------ 监控
    def _start_monitor(self) -> None:
        if self._monitor_started:
            return
        self._monitor_started = True
        threading.Thread(target=self._monitor_loop, name="model-monitor", daemon=True).start()

    def _monitor_loop(self) -> None:
        tick = 0
        while True:
            time.sleep(1.0)
            tick += 1
            try:
                if tick % 5 == 0:
                    self._health_sweep()
                if tick % 10 == 0:
                    self._idle_sweep()
            except Exception:  # noqa: BLE001
                pass

    def _health_sweep(self) -> None:
        with self._lock:
            slots = [s for s in self._slots.values() if s.state in ("ready", "failed")]
        for slot in slots:
            if slot.state == "ready":
                with self._lock:
                    pid = slot.pid
                # 健康检查期间可能发生了卸载/重载：必须锁定同一 pid，且回落锁内复核状态，
                # 否则卸载后残留的探测结果会把刚 unloaded 的 slot 误标成 failed
                if not pid:
                    continue
                if not worker_client.worker_health(slot.port, timeout=1.2):
                    # 二次确认，避免瞬时抖动误判
                    time.sleep(0.3)
                    if not worker_client.worker_health(slot.port, timeout=1.2):
                        with self._lock:
                            if slot.state != "ready" or slot.pid != pid:
                                continue
                            slot.state = "failed"
                            slot.error = "模型进程无响应或已退出，正在自动重启"
                            slot.phase = ""
                            slot.pid = None
                        if self._allow_restart(slot.spec.key):
                            event_log.log_event(
                                "warn", "model", f"模型 {slot.spec.key} 进程无响应，已自动重启（本轮第 {len(self._restarts.get(slot.spec.key, []))} 次）"
                            )
                            threading.Thread(target=self._restart_worker, args=(slot.spec.key,), daemon=True).start()
                        else:
                            slot.error = "模型进程反复异常，已停止自动重启，请检查模型日志"
                            event_log.log_event(
                                "error", "model", f"模型 {slot.spec.key} 窗口期内自动重启超过 {_RESTART_MAX} 次仍异常，已停止自动重启"
                            )
                else:
                    with self._lock:
                        same = slot.state == "ready" and slot.pid == pid
                    if same:
                        self._sync_forward(slot)
            elif slot.state == "failed":
                sf = slot.read_state_file()
                if sf and sf.get("state") == "ready" and sf.get("pid") and worker_client.worker_health(slot.port, timeout=1.0):
                    with self._lock:
                        if slot.state == "failed":
                            self._adopt_from_state(slot, sf)

    def _allow_restart(self, key: str) -> bool:
        """记录并判断本次是否仍允许自动重启（窗口期内最多 _RESTART_MAX 次）。"""
        now = time.time()
        with self._lock:
            recent = [t for t in self._restarts.get(key, []) if now - t < _RESTART_WINDOW_S]
            self._restarts[key] = recent
            if len(recent) >= _RESTART_MAX:
                return False
            recent.append(now)
            return True

    def _restart_worker(self, key: str) -> None:
        """后台线程自动重启崩溃/无响应的模型进程（不阻塞 _health_sweep 监控循环）。"""
        try:
            self.load(key, reason="auto-restart")
            event_log.log_event("info", "model", f"模型 {key} 已自动重启恢复")
        except Exception as exc:  # noqa: BLE001
            event_log.log_event("error", "model", f"模型 {key} 自动重启失败：{exc}")

    def _sync_forward(self, slot: _ModelSlot) -> None:
        try:
            st = worker_client.call_worker(slot.port, "/status", method="GET", timeout=1.5)
            fwd = st.get("forward")
            if isinstance(fwd, dict):
                with self._lock:
                    slot.forward = {**slot.forward, **fwd}
                    slot.forward["loaded"] = slot.forward.get("state") == "ready"
        except Exception:  # noqa: BLE001
            pass

    def _idle_sweep(self) -> None:
        idle_s = int(runtime_config.get("idle_unload_s") or 0)
        if idle_s <= 0:
            return
        # 防御：空闲卸载依赖懒加载（正常保存路径已强制绑定），未开懒加载时绝不卸载
        if not runtime_config.get("lazy_load"):
            return
        now = time.time()
        with self._lock:
            # 默认模型同样参与空闲卸载（空闲超过阈值且无在途任务即可卸载，下次请求由懒加载拉回）
            victims = [
                s
                for s in self._slots.values()
                if s.state == "ready"
                and s.inflight == 0
                and s.last_used_at
                and now - s.last_used_at > idle_s
            ]
        for slot in victims:
            event_log.log_event("info", "model", f"模型 {slot.spec.key} 空闲超过 {idle_s}s，自动卸载")
            try:
                self.unload(slot.spec.key)
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------ 进程控制
    def _wait_exit(self, pid: Optional[int], timeout: float = 6.0) -> None:
        if not pid:
            return
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self._pid_alive(pid):
                return
            time.sleep(0.2)

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        try:
            import psutil  # type: ignore

            return psutil.pid_exists(pid)
        except Exception:  # noqa: BLE001
            try:
                os.kill(pid, 0)
                return True
            except OSError:
                return False

    def _terminate_pid(self, pid: Optional[int]) -> None:
        if not pid:
            return
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except Exception:  # noqa: BLE001
                pass
        else:
            import signal

            # 先按进程组终止（worker + 规则子进程），避免 Linux 上留下孤儿规则服务；
            # 仅当 pgid == pid（start_new_session 创建的独立组）时才杀组，防止误杀网关自身
            killed = False
            try:
                if os.getpgid(pid) == pid:
                    os.killpg(pid, signal.SIGKILL)
                    killed = True
            except OSError:
                pass
            if not killed:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        # 兜底：进程还在就再等
        self._wait_exit(pid, timeout=2.0)

    def _kill_port_owner(self, slot: _ModelSlot) -> None:
        """杀掉占用 worker 端口但没有 state 文件的僵尸进程（仅限 python）。"""
        try:
            import psutil  # type: ignore

            for conn in psutil.net_connections(kind="tcp"):
                if conn.lport == slot.port and conn.status == "LISTEN" and conn.pid:
                    proc = psutil.Process(conn.pid)
                    if "python" in (proc.name() or "").lower():
                        self._terminate_pid(conn.pid)
                        return
        except Exception:  # noqa: BLE001
            pass


manager = ModelManager()
