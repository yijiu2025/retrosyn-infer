"""模型权重在线下载安装（Web 管理后台 · 设置页 / 模型管理页）。

与 `scripts/download_model.py --model <key>` 共用同一套实现（下载源自动切换、
多线程分片、断点续传、MD5 校验、临时目录解压后原子替换、失败清理），区别只是
进度、日志与取消通过回调实时写入进程内状态，供前端轮询。

设计要点：
- 只允许安装 `scripts/download_model.py` 的 `MODELS` 中登记的模型（不会执行任意命令）；
- 同一时刻只允许一个下载任务（与 zip 导入互斥，避免同时写同一个模型目录）；
- 取消通过 threading.Event 传递到分片/解压循环，分片保留在
  data/bootstrap/models_dl/<dirname>.zip.parts，下次同模型下载自动续传；
- 下载完成/失败后清除 `catalog` 的安装状态缓存，管理后台模型卡片立即刷新。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Dict, List

from app import config
from app.services import model_import

_STATE: Dict[str, Any] = {
    "running": False,
    "key": "",
    "label": "",
    "phase": "",            # preparing | probing | downloading | verifying | extracting | done | error | cancelled
    "percent": 0.0,
    "detail": "",
    "error": "",
    "result": "",           # "" | ok | skipped | failed | cancelled
    "force": False,
    "bytes_done": 0,
    "bytes_total": 0,
    "speed_bps": 0.0,
    "started_at": 0.0,
    "done_at": 0.0,
    "logs": [],
}
_LOCK = threading.Lock()
_CANCEL = threading.Event()
_THREAD: Any = None


def _log(msg: str) -> None:
    line = time.strftime("%H:%M:%S") + "  " + msg
    with _LOCK:
        _STATE["logs"].append(line)
        if len(_STATE["logs"]) > 80:
            del _STATE["logs"][:-50]


def _set(**kwargs: Any) -> None:
    with _LOCK:
        _STATE.update(kwargs)


def status() -> Dict[str, Any]:
    """线程安全的下载任务状态快照（含 logs 副本与模型清单）。"""
    with _LOCK:
        data = dict(_STATE)
        data["logs"] = list(_STATE["logs"])[-30:]
    data["models"] = models_status()
    data["models_dir"] = str(model_import.default_models_dir())
    return data


def busy() -> bool:
    with _LOCK:
        return bool(_STATE["running"])


def models_status() -> List[Dict[str, Any]]:
    """列出内置模型清单与当前安装状态（供设置页「模型权重」区块渲染）。"""
    dm = model_import._download_module()  # noqa: SLF001
    models_dir = model_import.default_models_dir()
    out: List[Dict[str, Any]] = []
    for key, meta in dm.MODELS.items():
        dirname = str(meta.get("dirname") or "")
        kind = str(meta.get("kind") or "reverse")
        target = models_dir / dirname
        out.append({
            "key": key,
            "label": str(meta.get("label") or key),
            "dirname": dirname,
            "kind": kind,
            "zip_bytes": int(meta.get("zip_bytes") or 0),
            "installed": bool(dm.is_installed(target, kind)),
            "target": str(target),
        })
    return out


class DownloadError_(Exception):
    """带业务码的下载启动错误（由路由层转成 AppError）。"""

    def __init__(self, message: str, code: str = "DOWNLOAD_INVALID", status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def start(key: str, force: bool = False) -> Dict[str, Any]:
    """启动后台下载安装线程；返回初始状态快照。"""
    global _THREAD
    dm = model_import._download_module()
    key = str(key or "").strip().lower()
    if key not in dm.MODELS:
        raise DownloadError_(f"未知模型：{key}（可选：{'、'.join(dm.MODELS)}）", "UNKNOWN_MODEL", 400)
    with _LOCK:
        if _STATE["running"]:
            raise DownloadError_("已有模型下载任务在运行，请等待完成或先取消", "DOWNLOAD_BUSY", 409)
    if model_import.busy():
        raise DownloadError_("已有模型 zip 导入任务在运行，请等待完成后再下载", "IMPORT_BUSY", 409)
    meta = dm.MODELS[key]
    label = str(meta.get("label") or key)
    _CANCEL.clear()
    _set(running=True, key=key, label=label, phase="preparing", percent=0.5,
         detail="正在准备下载…", error="", result="", force=bool(force),
         bytes_done=0, bytes_total=int(meta.get("zip_bytes") or 0), speed_bps=0.0,
         started_at=time.time(), done_at=0.0, logs=[])
    _log(f"开始在线下载模型 {key}（{label}，压缩包约 {int(meta.get('zip_bytes') or 0) / 1048576:.0f} MB）")
    th = threading.Thread(target=_worker, args=(key, bool(force)), name=f"model-download-{key}", daemon=True)
    _THREAD = th
    th.start()
    return status()


def cancel() -> Dict[str, Any]:
    with _LOCK:
        running = bool(_STATE["running"])
    if running:
        _CANCEL.set()
        _log("收到取消请求，正在中止下载…")
    return status()


def _invalidate(key: str) -> None:
    try:
        from app.services import catalog

        catalog.invalidate_caches(key)
    except Exception:  # noqa: BLE001
        pass


def _worker(key: str, force: bool) -> None:
    dm = model_import._download_module()
    t0 = time.time()
    last_emit = [0.0]
    proxy_used = [""]  # 从 "[代理] 使用出口：xxx" 行解析，用于在下载进度里显示当前出口

    def _log_fn(msg: str) -> None:
        _log(str(msg).rstrip())
        low = str(msg).strip()
        if low.startswith("[来源]"):
            _set(detail="下载源：" + low[len("[来源]"):].strip()[:160])
        elif low.startswith("[代理]"):
            _set(detail=low[:160])
            if "使用出口：" in low:
                proxy_used[0] = low.split("使用出口：", 1)[1].split("；", 1)[0].strip()
        elif low.startswith("[解压]"):
            _set(phase="extracting", percent=93.0, detail=low)
        elif low.startswith("[完成]"):
            _set(percent=99.0, detail=low)

    def _prog(phase: str, done: Any, total: Any, extra: Any = None) -> None:
        """统一进度入口。签名固定为 (phase, done, total, extra)：
        - downloading：done/total 为字节数，extra 为 speed_bps；
        - extracting：done/total 为字节数，extra 为文件名；
        - 其他阶段：extra 为可读说明。
        """
        if phase == "downloading":
            done_b, total_b = float(done or 0), float(total or 0)
            speed = float(extra or 0) if isinstance(extra, (int, float)) else 0.0
            now = time.time()
            if now - last_emit[0] < 0.4 and total_b and done_b < total_b:
                return
            last_emit[0] = now
            total_seen = total_b or float(_STATE.get("bytes_total") or 0)
            pct = 3.0 + 87.0 * (min(1.0, done_b / total_seen) if total_seen else 0.0)
            if total_seen >= 1073741824:
                detail_s = f"已下载 {done_b / 1073741824:.2f} GB / 共 {total_seen / 1073741824:.2f} GB"
            else:
                detail_s = f"已下载 {done_b / 1048576.0:.1f} MB / 共 {total_seen / 1048576.0:.1f} MB"
            outlet = f" · 经 {proxy_used[0]}" if proxy_used[0] and proxy_used[0] != "直连" else ""
            _set(phase="downloading", percent=round(min(90.0, pct), 1), bytes_done=int(done_b),
                 bytes_total=int(total_seen), speed_bps=round(speed, 0),
                 detail=detail_s + (f" · {speed / 1048576.0:.1f} MB/s" if speed else "") + outlet)
        elif phase == "extracting":
            done_b, total_b = float(done or 0), float(total or 0)
            now = time.time()
            if now - last_emit[0] < 0.3 and total_b and done_b < total_b:
                return
            last_emit[0] = now
            pct = 93.0 + 6.0 * (min(1.0, done_b / total_b) if total_b else 0.0)
            name = str(extra or "")
            _set(phase="extracting", percent=round(pct, 1), bytes_done=int(done_b),
                 bytes_total=int(total_b),
                 detail=f"正在解压：{name}（{done_b / 1048576.0:.0f} / {total_b / 1048576.0:.0f} MB）" if name
                        else "正在解压模型权重…")
        elif phase == "probing":
            _set(phase="probing", percent=1.0, detail=str(extra or "正在探测可用下载源…"))
        elif phase == "verifying":
            _set(phase="verifying", percent=90.5, detail=str(extra or "正在校验压缩包 MD5…"))
        elif phase == "done":
            _set(percent=100.0, detail=str(extra or "安装完成"))

    def _on_progress(*args: Any) -> None:
        # install_model 的 on_progress(phase, done, total, detail)；download/extract_zip 同签名
        if len(args) >= 4:
            _prog(str(args[0]), args[1], args[2], args[3])
        elif len(args) == 3:
            _prog(str(args[0]), args[1], args[2], "")

    try:
        out = dm.install_model(
            key, model_import.default_models_dir(),
            threads=6, force=force,
            log=_log_fn, on_progress=_on_progress, cancel=_CANCEL.is_set,
        )
        if _CANCEL.is_set():
            # 取消请求到达时恰好收尾：按取消处理，不把结果标成成功/失败
            raise getattr(dm, "_Cancelled", RuntimeError)()
        elapsed = time.time() - t0
        if out.get("ok") == "skipped":
            _log(f"{key} 已安装，无需重复下载：{out.get('target')}")
            _set(running=False, phase="done", percent=100.0, result="skipped", error="",
                 done_at=time.time(), detail="模型已安装，无需重复下载")
            _invalidate(key)
            return
        _log(f"{key} 在线下载并安装完成：{out.get('target')}（用时 {elapsed:.1f} 秒）")
        _set(running=False, phase="done", percent=100.0, result="ok", error="",
             done_at=time.time(), detail=f"下载并安装完成，用时 {elapsed:.0f} 秒")
        _invalidate(key)
    except getattr(dm, "_Cancelled", Exception) as exc:  # type: ignore[misc]
        # 取消：分片保留，下次同模型下载会断点续传
        _CANCEL.clear()
        _log("已取消下载（已下载的分片保留在 data/bootstrap/models_dl，下次下载自动续传）")
        _set(running=False, phase="cancelled", result="cancelled", error="",
             done_at=time.time(), detail="已取消下载，分片已保留")
    except Exception as exc:  # noqa: BLE001
        msg = (getattr(exc, "message", None) or str(exc) or type(exc).__name__).strip()
        _log("下载失败：" + msg[:400])
        _set(running=False, phase="error", result="failed", error=msg[:900],
             done_at=time.time(), detail="下载失败：" + msg[:200])
        _invalidate(key)
