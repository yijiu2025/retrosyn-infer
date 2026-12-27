@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "RETROSIN_LAUNCHER=1"
set "PY=%~dp0runtime\python.exe"

if not exist "%~dp0models" mkdir "%~dp0models"
if not exist "%~dp0data" mkdir "%~dp0data"

:check_env
if not exist "%PY%" (
  echo [RetroSyn] 未找到便携 Python，正在打开安装确认页...
  echo [RetroSyn] 请点击页面上的「确定安装」后才会开始下载与安装。
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\bootstrap.ps1"
  set "RC=%ERRORLEVEL%"
  if "%RC%"=="42" goto check_env
  if not "%RC%"=="0" goto boot_failed
  goto check_env
)

rem 快速检测：只查 3 个核心模块，避免启动前 import torch 拖慢首次打开浏览器
"%PY%" -c "import fastapi,uvicorn,rdkit" >nul 2>&1
if errorlevel 1 goto install_deps

:app
echo [RetroSyn] 环境就绪 · 所有配置均在 Web「设置」页修改，无需编辑 .env 或任何环境变量
echo [RetroSyn] 正在启动服务并自动打开浏览器（实际端口见下方启动信息）...

:loop
"%PY%" -m app.launcher
set "RC=%ERRORLEVEL%"
if "%RC%"=="42" (
  echo.
  echo [RetroSyn] 正在重启以应用新的启动配置...
  goto loop
)
echo.
echo [RetroSyn] 服务已退出（代码 %RC%）
pause
exit /b %RC%

:install_deps
echo [RetroSyn] 环境依赖不完整，正在启动安装确认页（点击「确定安装」后才开始安装）...
>>"%~dp0data\bootstrap\install.log" echo start.bat: 调用 bootstrap.py
"%PY%" scripts\bootstrap.py
set "RC=%ERRORLEVEL%"
if "%RC%"=="42" goto check_env
if not "%RC%"=="0" goto boot_failed
goto check_env

:boot_failed
echo.
echo [RetroSyn] 环境安装失败，详情见 data\bootstrap\install.log 与 data\bootstrap\bootstrap-py.log
if exist "%~dp0data\bootstrap\bootstrap-py.log" (
  echo [RetroSyn] bootstrap.py 日志末尾：
  powershell -NoProfile -Command "Get-Content -LiteralPath '%~dp0data\bootstrap\bootstrap-py.log' -Tail 12 -Encoding UTF8" 2>nul
)
pause
exit /b 1
