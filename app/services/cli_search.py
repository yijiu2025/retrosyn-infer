"""上游 CLI 多步搜索桥接（网关侧）。

仅当 `/v1/infer` / `/v1/search` / `/v1/jobs` 传入 `search_backend="cli"` 时启用。
真正的搜索由独立子进程 `python -m app.workers.cli_search_runner` 执行，
它调用 `core/retrochimera/cli/run_search.py`（上游 `syntheseus.cli.search.main`）。

为什么必须独立进程
------------------
上游 CLI 会按 `model_dir` 重新加载完整 checkpoint 与规则子进程；若直接在
常驻 worker 内调用，会与常驻模型叠加占用双倍显存/内存，还会撞上 Windows
spawn 的单线程约束。独立进程同时保证网关自身不 import torch。
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app import config
from app.errors import AppError
from app.services import ascii_path, model_runtime
from app.services.proc import child_python, no_window_kwargs

ROOT = Path(__file__).resolve().parents[2]
CORE = ROOT / "core"


def _cli_dir() -> Path:
    return config.data_dir() / "cli_search"


def _prune_old(keep_days: int = 2) -> None:
    """清理过期 CLI 结果目录，避免 graph.pkl 长期堆积占满磁盘。"""
    cutoff = time.time() - keep_days * 86400
    try:
        for d in _cli_dir().iterdir():
            if d.is_dir() and d.stat().st_mtime < cutoff:
                import shutil

                shutil.rmtree(d, ignore_errors=True)
    except OSError:
        pass


def validate(params: Dict[str, Any], model_key: str) -> None:
    """CLI 引擎当前能力边界：明确报错，不静默降级。"""
    if params.get("algorithm", "retro_star") != "retro_star":
        raise AppError(
            "上游 CLI 引擎仅支持 algorithm=retro_star；"
            "如需 BFS 请使用默认常驻引擎（search_backend=resident）",
            400,
            "CLI_UNSUPPORTED_ALGORITHM",
        )
    if params.get("use_forward_filter"):
        raise AppError(
            "上游 CLI 引擎暂不支持可行性过滤（use_forward_filter=true）；"
            "请关闭该选项，或改用常驻引擎",
            400,
            "CLI_UNSUPPORTED_FORWARD_FILTER",
        )
    info = model_runtime.MODELS.get(model_key)
    if not info:
        raise AppError(f"未知逆合成模型：{model_key}", 400, "UNKNOWN_MODEL")
    model_dir = Path(info["path"])
    if not (model_dir.is_dir() and any(model_dir.iterdir())):
        raise AppError(
            f"上游 CLI 所需的模型目录不存在或不完整：{model_dir}",
            400,
            "CLI_MODEL_DIR_MISSING",
        )


def _env(model_key: str, job_id: str) -> Dict[str, str]:
    root_native = config.root_native()
    py_path = os.environ.get("PYTHONPATH", "")
    parts = [str(root_native), str(root_native / "core")]
    if py_path:
        parts.append(py_path)
    return ascii_path.child_env({
        "RETROSIN_MODELS_DIR": str(config.models_dir_native()),
        "RETROSIN_LOAD_MODEL": model_key,
        "RETROSIN_LOAD_SESSION": f"cli-{job_id}",
        "RETROSIN_RULE_WORKERS": str(config.rule_workers()),
        "PYTHONPATH": os.pathsep.join(parts),
        "PYTHONUNBUFFERED": "1",
    })


def _terminate(proc: "subprocess.Popen[str]") -> None:
    try:
        if os.name != "nt":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except Exception:  # noqa: BLE001
        try:
            proc.terminate()
        except Exception:  # noqa: BLE001
            pass


def run_cli_search(job: Any, params: Dict[str, Any], model_key: str) -> Dict[str, Any]:
    """执行上游 CLI 搜索，返回与常驻引擎一致的 result 字典。"""
    validate(params, model_key)
    _prune_old()

    results_dir = _cli_dir() / job.job_id
    results_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        # python.exe 而非网关自身的 pythonw：无控制台进程里 loky 规范化子进程会被系统终止
        child_python(),
        "-m",
        "app.workers.cli_search_runner",
        "--smiles", str(params["smiles"]),
        "--model-dir", ascii_path.native_cli_path(model_runtime.MODELS[model_key]["path"]),
        "--results-dir", ascii_path.native_cli_path(results_dir),
        "--model-class", "RetroChimera",
        "--max-routes", str(params.get("max_routes", 5)),
        "--max-calls", str(params.get("max_calls", 60)),
        "--time-limit", str(params.get("time_limit", 120)),
        "--max-depth", str(params.get("max_depth", 3)),
        "--max-heavy-atoms", str(params.get("max_heavy_atoms", 10)),
        "--purchasable", *(params.get("purchasable") or []),
        "--required-materials", *(params.get("required_materials") or []),
    ]
    try:
        time_limit = float(params.get("time_limit", 120) or 120)
    except (TypeError, ValueError):
        time_limit = 120.0
    timeout = min(time_limit, 600.0) + 900.0  # 含冷启动模型加载 + 规则解析

    job.progress = {"phase": "上游 CLI：启动独立进程并加载模型", "percent": 5, "elapsed_s": 0}
    stdout_lines: List[str] = []
    stderr_lines: List[str] = []
    phase_box: Dict[str, str] = {"phase": "上游 CLI：启动独立进程并加载模型"}

    def _drain(stream: Any, bucket: List[str], is_stderr: bool = False) -> None:
        try:
            for line in iter(stream.readline, ""):
                text = line.rstrip("\r\n")
                bucket.append(text)
                if len(bucket) > 400:
                    del bucket[:-200]
                if not is_stderr and text.startswith("CLI_SEARCH_PHASE="):
                    phase_box["phase"] = "上游 CLI：" + text.split("=", 1)[1]
        except Exception:  # noqa: BLE001
            pass
        finally:
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass

    popen_kwargs: Dict[str, Any] = {
        "cwd": str(config.root_native()),
        "env": _env(model_key, job.job_id),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    else:
        # 网关为 pythonw 无控制台进程，子进程不隐藏控制台会弹出黑窗
        popen_kwargs["creationflags"] = no_window_kwargs().get("creationflags", 0)

    proc = subprocess.Popen(cmd, **popen_kwargs)
    t0 = time.time()
    threading.Thread(target=_drain, args=(proc.stdout, stdout_lines), daemon=True).start()
    threading.Thread(target=_drain, args=(proc.stderr, stderr_lines, True), daemon=True).start()

    while proc.poll() is None:
        elapsed = time.time() - t0
        if job.cancel_requested:
            _terminate(proc)
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass
            raise AppError("已取消上游 CLI 搜索", 499, "JOB_CANCELLED")
        if elapsed > timeout:
            _terminate(proc)
            raise AppError(f"上游 CLI 搜索超时（>{int(timeout)}s）", 504, "CLI_TIMEOUT")
        percent = min(90, 5 + int(85 * elapsed / max(60.0, time_limit + 120.0)))
        job.progress = {
            "phase": phase_box["phase"],
            "percent": percent,
            "elapsed_s": round(elapsed, 1),
        }
        time.sleep(0.6)

    # 给输出线程一点时间收尾
    time.sleep(0.2)
    result_file = ascii_path.native_file(results_dir / "result.json")
    if proc.returncode != 0 or not result_file.is_file():
        tail = "\n".join((stderr_lines[-12:] or stdout_lines[-12:]))
        tail = tail.strip()[-600:] or f"退出码 {proc.returncode}"
        raise AppError(f"上游 CLI 搜索失败：{tail}", 500, "CLI_FAILED")

    try:
        result = json.loads(result_file.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise AppError(f"上游 CLI 结果解析失败：{exc}", 500, "CLI_BAD_RESULT") from exc
    result.setdefault("ok", True)
    result["model"] = model_key
    result["search_backend"] = "cli"
    return result
