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
  if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { $chosen = $dlg.SelectedPath }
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
  if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { $chosen = $dlg.FileName }
} catch {
  try { [IO.File]::WriteAllText($errFile, $_.Exception.Message, (New-Object Text.UTF8Encoding($false))) } catch {}
}
[IO.File]::WriteAllText($outFile, $chosen, (New-Object Text.UTF8Encoding($false)))
'''
_PS_FILE_ENCODED = base64.b64encode(_PS_FILE.encode("utf-16-le")).decode("ascii")


def _run_pick(encoded: str, env_extra: Dict[str, str], timeout: int) -> Dict[str, Any]:
    fd, tmp = tempfile.mkstemp(prefix="rs-pick-", suffix=".txt")
    os.close(fd)
    err_tmp = tmp + ".err"
    try:
        env = os.environ.copy()
        env.update(env_extra)
        env["RS_PICK_OUTFILE"] = tmp
        env["RS_PICK_ERRFILE"] = err_tmp
        try:
            # CREATE_NO_WINDOW：隐藏 powershell 自身的控制台窗口（WinForms 对话框仍正常弹出）
            subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
                env=env,
                capture_output=True,
                timeout=timeout,
                check=False,
                **no_window_kwargs(),
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "path": "", "reason": "timeout", "cancelled": False}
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


def pick_folder(initial: str = "", title: str = "选择模型权重目录", timeout: int = 180) -> Dict[str, Any]:
    """弹出 Windows 原生目录选择框；返回 {ok, path, reason, cancelled}。"""
    if os.name != "nt":
        return {"ok": False, "path": "", "reason": "unsupported", "cancelled": False}
    return _run_pick(_PS_ENCODED, {
        "RS_PICK_INITIAL": str(initial or ""),
        "RS_PICK_TITLE": str(title or "选择模型权重目录"),
    }, timeout)


def pick_file(initial: str = "", title: str = "选择压缩包",
              file_filter: str = "压缩包 (*.zip)|*.zip|所有文件 (*.*)|*.*",
              timeout: int = 180) -> Dict[str, Any]:
    """弹出 Windows 原生文件选择框；返回 {ok, path, reason, cancelled}。"""
    if os.name != "nt":
        return {"ok": False, "path": "", "reason": "unsupported", "cancelled": False}
    return _run_pick(_PS_FILE_ENCODED, {
        "RS_PICK_INITIAL": str(initial or ""),
        "RS_PICK_TITLE": str(title or "选择文件"),
        "RS_PICK_FILTER": str(file_filter or "压缩包 (*.zip)|*.zip|所有文件 (*.*)|*.*"),
    }, timeout)
