@echo off
rem ===== RetroSyn model service (retrosyn-infer) launcher for Windows =====
rem Usage: scripts\start-model.cmd  (double click or run from cmd)
setlocal
cd /d "%~dp0\.."

rem --- Python env (conda) ---
set "CONDA_ENV=retrochimera"
set "CONDA_ROOT=C:\ProgramData\miniconda3"
if exist "%CONDA_ROOT%\envs\%CONDA_ENV%\python.exe" (
  set "PY=%CONDA_ROOT%\envs\%CONDA_ENV%\python.exe"
  set "PATH=%CONDA_ROOT%\envs\%CONDA_ENV%\Library\bin;%CONDA_ROOT%\envs\%CONDA_ENV%\Scripts;%PATH%"
) else (
  set "PY=python"
)

rem --- Model weights dir: override with RETROSIN_MODELS_DIR if already set ---
if "%RETROSIN_MODELS_DIR%"=="" (
  if exist "F:\retrochimera\models\retrochimera_uspto50k\models.json" (
    set "RETROSIN_MODELS_DIR=F:\retrochimera\models"
  ) else (
    set "RETROSIN_MODELS_DIR=%~dp0..\models"
  )
)

if "%RETROSIN_PORT%"=="" set "RETROSIN_PORT=8001"
if "%RETROSIN_HOST%"=="" set "RETROSIN_HOST=0.0.0.0"

echo [retrosyn-infer] python       : %PY%
echo [retrosyn-infer] models dir   : %RETROSIN_MODELS_DIR%
echo [retrosyn-infer] listen       : %RETROSIN_HOST%:%RETROSIN_PORT%
echo [retrosyn-infer] admin panel  : http://127.0.0.1:%RETROSIN_PORT%/admin
echo.

"%PY%" -m uvicorn app.main:app --host "%RETROSIN_HOST%" --port "%RETROSIN_PORT%"

endlocal
