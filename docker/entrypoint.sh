#!/usr/bin/env bash
# RetroSyn 容器入口：首次启动补齐默认模型权重，然后以前台方式启动网关（PID 1 = python）。
#
# 行为：
# - 模型目录：RETROSIN_MODELS_DIR（默认 /app/models，建议挂载持久卷）
# - 首次启动自动下载 RETROSIN_AUTO_DOWNLOAD_MODELS 指定的模型（默认 uspto50k；
#   设为 none 关闭，多个用逗号分隔如 uspto50k,pistachio；已安装的模型自动跳过）
# - 网关以前台方式运行，标准输出直出 docker logs；不尝试打开浏览器
set -uo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$APP_DIR"

PY="${RETROSIN_PYTHON:-python3}"
PORT="${RETROSIN_PORT:-8001}"
HOST="${RETROSIN_HOST:-0.0.0.0}"
MODELS_DIR="${RETROSIN_MODELS_DIR:-$APP_DIR/models}"

export RETROSIN_HOST="$HOST"
export RETROSIN_PORT="$PORT"
export RETROSIN_MODELS_DIR="$MODELS_DIR"
mkdir -p "$MODELS_DIR" "$APP_DIR/data"

AUTO_MODELS="${RETROSIN_AUTO_DOWNLOAD_MODELS-uspto50k}"
if [ -n "$AUTO_MODELS" ] && [ "$AUTO_MODELS" != "none" ]; then
  IFS=',' read -r -a _models <<< "$AUTO_MODELS"
  for _model in "${_models[@]}"; do
    _model="$(printf '%s' "$_model" | tr -d '[:space:]')"
    [ -n "$_model" ] || continue
    echo "[RetroSyn] 检查模型权重：${_model}（目录 ${MODELS_DIR}）"
    if ! "$PY" scripts/download_model.py --model "$_model" --models-dir "$MODELS_DIR"; then
      echo "[RetroSyn] 模型 ${_model} 自动下载失败；服务仍会启动，可稍后在管理后台「模型管理」重试下载"
    fi
  done
fi

echo "[RetroSyn] 启动网关：容器内监听 ${HOST}:${PORT}（宿主机请通过 -p ${PORT}:${PORT} 映射访问）"
exec "$PY" -m app.launcher --foreground --no-open
