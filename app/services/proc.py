"""后台子进程辅助工具：避免在 Windows 无控制台进程里弹出控制台窗口。

网关以 ``pythonw.exe -m app.launcher --tray``（无控制台）方式常驻。Windows 下
无控制台的父进程用 ``subprocess`` 启动**控制台程序**（``nvidia-smi.exe``、
``powershell.exe``、``cmd.exe``、``taskkill.exe`` 等）时，如果不传
``CREATE_NO_WINDOW``，系统会为子进程新建一个可见的控制台窗口，程序结束即关闭，
用户看到的就是「一直弹 cmd 黑窗又消失」。

本模块提供统一的 ``no_window_kwargs()``：Windows 下返回
``{"creationflags": CREATE_NO_WINDOW}``，其它平台返回空 dict，可直接用
``subprocess.run(..., **no_window_kwargs())`` 或 ``Popen(..., **no_window_kwargs())``。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict

#: CREATE_NO_WINDOW（winbase.h），兜底值防止极老 Python 没有该常量
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def no_window_kwargs() -> Dict[str, Any]:
    """返回让子进程不新建控制台窗口的 subprocess 附加参数（仅 Windows 生效）。"""
    if os.name == "nt":
        return {"creationflags": _CREATE_NO_WINDOW}
    return {}


def child_python(exe: str | None = None) -> str:
    """返回拉起「控制台子进程 / 推理 worker」时应该用的解释器路径。

    Windows 下托盘网关常驻在 ``pythonw.exe``（无控制台，``sys.executable`` 也是
    pythonw）。若直接拿它去 Popen worker：worker 进程既没有控制台也没有有效标准
    句柄，worker 内 loky 通过 ``_winapi.CreateProcess`` 拉起的 SMILES 规范化子进程
    会一启动就被系统终止（``TerminatedWorkerError``，栈顶
    ``smiles_transformer.py`` 的 ``executor.map(canonicalize_smiles_clear_map, ...)``）。
    这里优先换用同目录的 ``python.exe``，调用方再配合 ``CREATE_NO_WINDOW``
    即可做到「无黑窗 + 标准句柄可用」。
    """
    exe = exe or sys.executable
    if os.name == "nt":
        p = Path(exe)
        if p.name.lower() == "pythonw.exe":
            cand = p.with_name("python.exe")
            if cand.is_file():
                return str(cand)
    return exe


def fix_loky_executable() -> str:
    """兜底：若当前进程仍是 pythonw，把 loky 子进程解释器换成 python.exe。

    正常路径下 worker 已由 ``child_python()`` 直接以 python.exe 启动，这里无需生效；
    仅当 worker 被以 pythonw 方式拉起（手工运行、旧快捷方式等）时作为防御，避免
    loky 规范化子进程在 Windows 上被系统终止。必须在首次 ``get_reusable_executor``
    之前调用。返回最终 loky 使用的解释器路径。
    """
    target = child_python()
    try:
        from loky.backend import spawn as _loky_spawn

        if target != getattr(_loky_spawn, "_python_exe", ""):
            _loky_spawn._python_exe = target
        return target
    except Exception:  # noqa: BLE001 — loky 未安装（纯网关环境）时忽略
        return target
