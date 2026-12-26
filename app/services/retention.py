"""模型侧数据留存治理（只提供算力，不随调用积累用户文件）。

清理范围**仅限运行时副产物**：
- `data/cli_search/<job_id>/`：显式开启 save_graph 时产生的 stats.json / graph.pkl
- `data/logs/worker-*.log`、`data/gateway.log`：超过大小上限时保留尾部

绝不触碰 `data/rule_cache/`（算力基础设施缓存）、`data/state/`（进程状态）
与 `data/infer.sqlite3`（由 store.py 按 TTL 滚动清理）。
"""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

from app import config
from app.services import event_log


def _cli_ttl_s() -> float:
    return max(60.0, float(config.env_int("RETROSIN_CLI_RESULTS_TTL_S", 86400)))


def _log_max_bytes() -> int:
    return max(1, config.env_int("RETROSIN_WORKER_LOG_MAX_MB", 20)) * 1024 * 1024


def _trim_log(path: Path, max_bytes: int) -> bool:
    try:
        if not path.is_file() or path.stat().st_size <= max_bytes:
            return False
        with open(path, "rb") as fh:
            fh.seek(-max_bytes // 2, 2)
            tail = fh.read()
        # 从第一个换行开始，避免截断半行
        idx = tail.find(b"\n")
        if idx >= 0:
            tail = tail[idx + 1 :]
        tmp = path.with_suffix(path.suffix + ".trim")
        tmp.write_bytes(tail)
        tmp.replace(path)
        return True
    except Exception:  # noqa: BLE001
        return False


def prune() -> dict:
    """执行一次清理，返回 {cli_dirs, logs}。"""
    data = config.data_dir()
    cutoff = time.time() - _cli_ttl_s()
    removed = 0
    cli_root = data / "cli_search"
    if cli_root.is_dir():
        for child in cli_root.iterdir():
            if not child.is_dir():
                try:
                    child.unlink()
                except OSError:
                    pass
                continue
            try:
                if child.stat().st_mtime < cutoff:
                    shutil.rmtree(child, ignore_errors=True)
                    removed += 1
            except OSError:
                pass
        # 数量硬上限，防止短时高并发写满磁盘
        dirs = sorted(
            (p for p in cli_root.iterdir() if p.is_dir()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        max_dirs = max(5, config.env_int("RETROSIN_CLI_RESULTS_MAX_DIRS", 50))
        for old in dirs[max_dirs:]:
            shutil.rmtree(old, ignore_errors=True)
            removed += 1

    logs = 0
    max_bytes = _log_max_bytes()
    for path in list((data / "logs").glob("worker-*.log")) + [data / "gateway.log"]:
        if _trim_log(path, max_bytes):
            logs += 1
    return {"cli_dirs": removed, "logs": logs}


def start() -> None:
    """网关启动时清理一次，并每小时后台巡检。"""
    try:
        stats = prune()
        if stats["cli_dirs"] or stats["logs"]:
            event_log.log_event("info", "retention", f"启动清理：临时结果目录 {stats['cli_dirs']} 个，日志 {stats['logs']} 个")
    except Exception as exc:  # noqa: BLE001
        event_log.log_event("warn", "retention", f"启动清理跳过：{type(exc).__name__}: {exc}")

    def _loop() -> None:
        while True:
            time.sleep(3600)
            try:
                prune()
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=_loop, name="gateway-retention", daemon=True).start()
