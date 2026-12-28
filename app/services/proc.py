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
from typing import Any, Dict

#: CREATE_NO_WINDOW（winbase.h），兜底值防止极老 Python 没有该常量
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def no_window_kwargs() -> Dict[str, Any]:
    """返回让子进程不新建控制台窗口的 subprocess 附加参数（仅 Windows 生效）。"""
    if os.name == "nt":
        return {"creationflags": _CREATE_NO_WINDOW}
    return {}
