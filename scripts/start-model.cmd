@echo off
rem 兼容旧入口：统一转发到根目录 start.bat（自动在线安装环境与启动管理界面）
setlocal
call "%~dp0..\start.bat"
exit /b %ERRORLEVEL%
