"""本机原生文件夹 / 文件选择对话框（Windows）。

浏览器出于安全限制无法把用户选中的完整路径回传给网页，因此由本机服务
调用 Windows 原生对话框，把选中的路径返回给前端。仅允许本机回环调用，
避免远程访问触发服务器弹窗。

实现思路：
- 用 PowerShell -STA 加载 System.Windows.Forms（文件夹用 FolderBrowserDialog，
  文件用 OpenFileDialog）；
- 某些 Windows Server Core 无 WinForms，目录选择回退到 Shell.Application.BrowseForFolder；
- 通过环境变量传参、临时文件回传结果，避免 PowerShell 引号与编码问题。
"""
from __future__ import annotations

import base64
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict

from app.services.proc import no_window_kwargs

_PS = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$initial = $env:RS_PICK_INITIAL
$title = $env:RS_PICK_TITLE
$outFile = $env:RS_PICK_OUTFILE
$errFile = $env:RS_PICK_ERRFILE
$chosen = ''
try {
  Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
  $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
  $dlg.Description = $title
  $dlg.ShowNewFolderButton = $true
  if ($initial -and (Test-Path -LiteralPath $initial -PathType Container)) { $dlg.SelectedPath = $initial }
  # 用一个不可见的 TopMost 窗体作 owner：网关常驻托盘时对话框也能正确置前，不被浏览器盖住
  $owner = New-Object System.Windows.Forms.Form
  $owner.TopMost = $true
  $owner.ShowInTaskbar = $false
  $owner.Opacity = 0
  $owner.StartPosition = 'CenterScreen'
  $owner.Show()
  try { $res = $dlg.ShowDialog($owner) } finally { $owner.Close(); $owner.Dispose() }
  if ($res -eq [System.Windows.Forms.DialogResult]::OK) { $chosen = $dlg.SelectedPath }
} catch {
  try { [IO.File]::WriteAllText($errFile, $_.Exception.Message, (New-Object Text.UTF8Encoding($false))) } catch {}
  try {
    $shell = New-Object -ComObject Shell.Application
    $folder = $shell.BrowseForFolder(0, $title, 0, $initial)
    if ($folder -and $folder.Self) { $chosen = [string]$folder.Self.Path }
  } catch {}
}
[IO.File]::WriteAllText($outFile, $chosen, (New-Object Text.UTF8Encoding($false)))
'''
_PS_ENCODED = base64.b64encode(_PS.encode("utf-16-le")).decode("ascii")

_PS_FILE = r'''
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$initial = $env:RS_PICK_INITIAL
$title = $env:RS_PICK_TITLE
$filter = $env:RS_PICK_FILTER
$outFile = $env:RS_PICK_OUTFILE
$errFile = $env:RS_PICK_ERRFILE
$chosen = ''
try {
  Add-Type -AssemblyName System.Windows.Forms -ErrorAction Stop
  $dlg = New-Object System.Windows.Forms.OpenFileDialog
  $dlg.Title = $title
  if ($filter) { $dlg.Filter = $filter } else { $dlg.Filter = '所有文件 (*.*)|*.*' }
  $dlg.Multiselect = $false
  $dlg.CheckFileExists = $true
  if ($initial) {
    if (Test-Path -LiteralPath $initial -PathType Container) { $dlg.InitialDirectory = $initial }
    elseif (Test-Path -LiteralPath $initial -PathType Leaf) {
      $dlg.InitialDirectory = Split-Path -Parent $initial
      $dlg.FileName = Split-Path -Leaf $initial
    }
  }
  # 用一个不可见的 TopMost 窗体作 owner：网关常驻托盘时对话框也能正确置前，不被浏览器盖住
  $owner = New-Object System.Windows.Forms.Form
  $owner.TopMost = $true
  $owner.ShowInTaskbar = $false
  $owner.Opacity = 0
  $owner.StartPosition = 'CenterScreen'
  $owner.Show()
  try { $res = $dlg.ShowDialog($owner) } finally { $owner.Close(); $owner.Dispose() }
  if ($res -eq [System.Windows.Forms.DialogResult]::OK) { $chosen = $dlg.FileName }
} catch {
  try { [IO.File]::WriteAllText($errFile, $_.Exception.Message, (New-Object Text.UTF8Encoding($false))) } catch {}
}
[IO.File]::WriteAllText($outFile, $chosen, (New-Object Text.UTF8Encoding($false)))
'''
_PS_FILE_ENCODED = base64.b64encode(_PS_FILE.encode("utf-16-le")).decode("ascii")


def _run_pick(encoded: str, env_extra: Dict[str, str], timeout: int, title: str = "") -> Dict[str, Any]:
    fd, tmp = tempfile.mkstemp(prefix="rs-pick-", suffix=".txt")
    os.close(fd)
    err_tmp = tmp + ".err"
    try:
        env = os.environ.copy()
        env.update(env_extra)
        env["RS_PICK_OUTFILE"] = tmp
        env["RS_PICK_ERRFILE"] = err_tmp
        try:
            # CREATE_NO_WINDOW：隐藏 powershell 自身的控制台窗口（WinForms 对话框仍正常弹出）。
            # 用 Popen + 轮询而不是 run(timeout)：网关常驻托盘（pythonw）时对话框可能被浏览器盖住，
            # 弹窗出来后又不会自己抢前台，用户以为「点了没反应」；这里轮询标题匹配的对话框窗口，
            # 把它置前到最上层（SetForegroundWindow + BringWindowToTop）。
            proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **no_window_kwargs(),
            )
            if title:
                _raise_dialog_when_ready(title, proc)
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    pass
                return {"ok": False, "path": "", "reason": "timeout", "cancelled": False}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "path": "", "reason": str(exc)[:200], "cancelled": False}
        chosen = Path(tmp).read_text(encoding="utf-8").strip() if os.path.isfile(tmp) else ""
        if not chosen:
            err = Path(err_tmp).read_text(encoding="utf-8").strip() if os.path.isfile(err_tmp) else ""
            if err:
                return {"ok": False, "path": "", "reason": err[:200], "cancelled": False}
            return {"ok": True, "path": "", "reason": "cancelled", "cancelled": True}
        return {"ok": True, "path": chosen, "reason": "ok", "cancelled": False}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "path": "", "reason": str(exc)[:200], "cancelled": False}
    finally:
        for p in (tmp, err_tmp):
            try:
                os.unlink(p)
            except OSError:
                pass


def _raise_dialog_when_ready(title: str, proc: subprocess.Popen, max_wait: float = 15.0) -> None:
    """轮询标题包含 title 的可见对话框窗口并把其置前（仅 Windows）。

    1. 等待 PowerShell 创建 WinForms 对话框（通常 0.7~2s）；
    2. 用 SetForegroundWindow / BringWindowToTop 把它拉到最前而不是只闪在任务栏。
    任何失败都静默忽略，不影响正常选择流程。
    """
    try:
        import ctypes
        import ctypes.wintypes as wt
        import threading
        import time as _time

        if os.name != "nt":
            return
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
        needle = str(title or "").strip()

        def _find(pid: int):
            found = []

            def _cb(hwnd, _lp):
                try:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    owner_pid = wt.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
                    if owner_pid.value != pid:
                        return True
                    cls = ctypes.create_unicode_buffer(128)
                    user32.GetClassNameW(hwnd, cls, 128)
                    if cls.value != "#32770":
                        return True
                    if needle:
                        n = user32.GetWindowTextLengthW(hwnd)
                        buf = ctypes.create_unicode_buffer(n + 1)
                        user32.GetWindowTextW(hwnd, buf, n + 1)
                        if buf.value and needle not in buf.value and buf.value != needle:
                            return True
                    found.append(hwnd)
                except Exception:  # noqa: BLE001
                    return True
                return True

            user32.EnumWindows(enum_proc(_cb), 0)
            return found

        def _raise(hwnd: int) -> None:
            try:
                cur = kernel32.GetCurrentThreadId()
                fg = user32.GetForegroundWindow()
                fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
                dlg_tid = user32.GetWindowThreadProcessId(hwnd, None)
                if fg_tid:
                    user32.AttachThreadInput(cur, fg_tid, True)
                if dlg_tid:
                    user32.AttachThreadInput(cur, dlg_tid, True)
                user32.ShowWindow(hwnd, 5)  # SW_SHOW
                user32.SetForegroundWindow(hwnd)
                user32.BringWindowToTop(hwnd)
                user32.SetFocus(hwnd)
                if fg_tid:
                    user32.AttachThreadInput(cur, fg_tid, False)
                if dlg_tid:
                    user32.AttachThreadInput(cur, dlg_tid, False)
            except Exception:  # noqa: BLE001
                pass

        def _worker() -> None:
            deadline = _time.time() + max_wait
            raised: set = set()
            while _time.time() < deadline and proc.poll() is None:
                for hwnd in _find(proc.pid):
                    if hwnd not in raised:
                        _raise(hwnd)
                        raised.add(hwnd)
                _time.sleep(0.12)

        threading.Thread(target=_worker, name="pick-dialog-raise", daemon=True).start()
    except Exception:  # noqa: BLE001
        return


def pick_folder(initial: str = "", title: str = "选择模型权重目录", timeout: int = 180) -> Dict[str, Any]:
    """弹出 Windows 原生目录选择框；返回 {ok, path, reason, cancelled}。"""
    if os.name != "nt":
        return {"ok": False, "path": "", "reason": "unsupported", "cancelled": False}
    t = str(title or "选择模型权重目录")
    return _run_pick(_PS_ENCODED, {
        "RS_PICK_INITIAL": str(initial or ""),
        "RS_PICK_TITLE": t,
    }, timeout, title=t)


def pick_file(initial: str = "", title: str = "选择压缩包",
              file_filter: str = "压缩包 (*.zip)|*.zip|所有文件 (*.*)|*.*",
              timeout: int = 180) -> Dict[str, Any]:
    """弹出 Windows 原生文件选择框；返回 {ok, path, reason, cancelled}。"""
    if os.name != "nt":
        return {"ok": False, "path": "", "reason": "unsupported", "cancelled": False}
    t = str(title or "选择文件")
    return _run_pick(_PS_FILE_ENCODED, {
        "RS_PICK_INITIAL": str(initial or ""),
        "RS_PICK_TITLE": t,
        "RS_PICK_FILTER": str(file_filter or "压缩包 (*.zip)|*.zip|所有文件 (*.*)|*.*"),
    }, timeout, title=t)
