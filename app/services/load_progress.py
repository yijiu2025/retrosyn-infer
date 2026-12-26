"""模型加载的真实进度跨进程共享 + 历史耗时（用于 ETA 估算）。

规则库由 worker spawn/fork 出的子进程解析，主 worker 在 `RetroChimeraModel(...)`
期间被阻塞，无法直接拿到子进程的解析进度。因此这里用原子写入的小 JSON 文件
把子进程的真实进度（缓存字节读取 / SMARTS 重建条数）传给网关：

    data/state/rule-progress-<model>.json

每次加载用 `RETROSIN_LOAD_SESSION` 区分会话，避免上次残留进度污染本次加载。
历史加载耗时记录在同目录 `load_history.json`，供前端展示「预计还需 X 秒」。
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional

from app import config


def state_dir() -> Path:
    return config.data_dir() / "state"


def progress_path(model_key: str) -> Path:
    return state_dir() / f"rule-progress-{model_key}.json"


def history_path() -> Path:
    return state_dir() / "load_history.json"


def current_session() -> str:
    return os.environ.get("RETROSIN_LOAD_SESSION", "")


def _atomic_json(path: Path, data: Dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:  # noqa: BLE001
        pass


def clear(model_key: str) -> None:
    try:
        progress_path(model_key).unlink(missing_ok=True)
    except OSError:
        pass


def publish(model_key: str, percent: float, detail: str, cached: bool = True) -> None:
    """规则子进程上报真实进度；同一会话内进度单调不回退。"""
    session = current_session()
    path = progress_path(model_key)
    prev: Dict[str, Any] = {}
    if path.is_file():
        try:
            prev = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            prev = {}
    if prev.get("session") and session and prev.get("session") != session:
        prev = {}
    pct = max(float(prev.get("percent") or 0.0), max(0.0, min(100.0, float(percent))))
    _atomic_json(path, {
        "session": session,
        "model": model_key,
        "percent": round(pct, 1),
        "detail": detail,
        "cached": bool(cached),
        "updated_at": time.time(),
    })


def read(model_key: str, session: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """网关读取当前加载会话的规则进度（过期/超时数据返回 None）。"""
    path = progress_path(model_key)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if session:
        if data.get("session") and data.get("session") != session:
            return None
    elif current_session() and data.get("session") and data.get("session") != current_session():
        return None
    if time.time() - float(data.get("updated_at") or 0) > 900:
        return None
    return data


def record_load_seconds(model_key: str, seconds: float) -> None:
    """记录一次成功加载耗时（保留最近 6 次，用于 ETA 估算）。"""
    if seconds <= 0:
        return
    path = history_path()
    hist: Dict[str, List[float]] = {}
    if path.is_file():
        try:
            hist = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            hist = {}
    arr = [float(x) for x in hist.get(model_key, []) if isinstance(x, (int, float)) and x > 0]
    arr.append(round(float(seconds), 1))
    hist[model_key] = arr[-6:]
    _atomic_json(path, hist)


def expected_load_seconds(model_key: str, fallback: float = 0.0) -> float:
    """按历史成功加载耗时的中位数估算本次加载总时长。"""
    path = history_path()
    if not path.is_file():
        return float(fallback)
    try:
        hist = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return float(fallback)
    arr = [float(x) for x in hist.get(model_key, []) if isinstance(x, (int, float)) and x > 0]
    if not arr:
        return float(fallback)
    # 取最近 4 次的中位数，兼顾稳定性与对硬件/缓存变化的响应
    return float(median(arr[-4:]))
