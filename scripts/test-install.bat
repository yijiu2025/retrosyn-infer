@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."
set "PY=%~dp0..\runtime\python.exe"
if not exist "%PY%" set "PY=python"

echo [RetroSyn] ===== 安装流程手动演练（安全，不修改真实环境）=====
echo [RetroSyn] 请在浏览器打开：http://127.0.0.1:18081
echo [RetroSyn] 可依次测试：安装前确认 → 填写模型目录 → 确定安装 → 终止安装 → 清理残留 → 重新确认完成
echo [RetroSyn] 演练模式不会下载 Python/依赖，也不会改动真实 runtime/ 与 data/infer.sqlite3
echo.
"%PY%" scripts\bootstrap.py --rehearse --port 18081
pause
