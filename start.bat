@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "RETROSIN_LAUNCHER=1"
set "PY=%~dp0runtime\python.exe"
set "PYW=%~dp0runtime\pythonw.exe"

if not exist "%~dp0models" mkdir "%~dp0models"
if not exist "%~dp0data" mkdir "%~dp0data"
if not exist "%~dp0data\bootstrap" mkdir "%~dp0data\bootstrap"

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

rem 已选择「跳过完整安装」（skip.flag）且最小网关依赖齐全：不再因缺少 torch/pystray 拦回安装页
if exist "%~dp0data\bootstrap\skip.flag" (
  "%PY%" -c "import fastapi,uvicorn,rdkit" >nul 2>&1
  if not errorlevel 1 goto app
)

rem 快速检测：只查核心模块（含托盘依赖），避免启动前 import torch 拖慢首次打开浏览器
"%PY%" -c "import fastapi,uvicorn,rdkit,pystray" >nul 2>&1
if errorlevel 1 goto install_deps

:app
echo [RetroSyn] 环境就绪 · 所有配置均在 Web「设置」页修改，无需编辑 .env 或任何环境变量
echo [RetroSyn] 正在后台启动服务并打开管理后台（关闭窗口不会停止服务，托盘常驻右下角）...

if not exist "%PYW%" (
  echo [RetroSyn] 未找到 pythonw.exe，退回前台运行模式...
  goto foreground
)

rem 已在运行（托盘常驻或另一实例）：不再重复启动，直接打开管理后台（--probe-open 返回 0）
"%PY%" -m app.launcher --probe-open >nul 2>&1
if not errorlevel 1 (
  echo [RetroSyn] 服务已在后台运行，已打开管理后台。
  exit /b 0
)

rem 后台常驻：无窗口宿主进程（--tray-host）循环拉起托盘 + 网关子进程。
rem 宿主以 pythonw 后台运行，start.bat 立即退出，不保留控制台窗口。
start "" "%PYW%" -m app.launcher --tray-host
timeout /t 1 /nobreak >nul
echo [RetroSyn] 已在后台启动，右下角系统托盘图标：左键单击打开管理后台，右键可重启 / 退出服务。
exit /b 0

:foreground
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
if exist "%~dp0data\bootstrap\skip.flag" (
  rem 跳过完整安装后仍有依赖缺失（如网关最小依赖也被删了）：重新进入安装页时清掉旧标记，避免循环
  del /q "%~dp0data\bootstrap\skip.flag" >nul 2>&1
)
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
