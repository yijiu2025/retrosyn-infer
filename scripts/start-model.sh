#!/usr/bin/env bash
# ===== RetroSyn model service (retrosyn-infer) launcher for Linux / macOS =====
# 用法:
#   export RETROSIN_MODELS_DIR=/data/retrochimera/models
#   export RETROSIN_DATA_DIR=/data/retrosyn/model-backend/data
#   bash scripts/start-model.sh
set -euo pipefail
cd "$(dirname "$0")/.."

PY="${PYTHON:-$(command -v python3 || command -v python)}"
export RETROSIN_MODELS_DIR="${RETROSIN_MODELS_DIR:-$PWD/models}"
export RETROSIN_DATA_DIR="${RETROSIN_DATA_DIR:-$PWD/data}"
export RETROSIN_HOST="${RETROSIN_HOST:-0.0.0.0}"
export RETROSIN_PORT="${RETROSIN_PORT:-8001}"
export RETROSIN_RULE_WORKERS="${RETROSIN_RULE_WORKERS:-2}"
export PYTHONUNBUFFERED=1

echo "[retrosyn-infer] python       : $PY"
echo "[retrosyn-infer] models dir   : $RETROSIN_MODELS_DIR"
echo "[retrosyn-infer] data dir     : $RETROSIN_DATA_DIR"
echo "[retrosyn-infer] rule workers : $RETROSIN_RULE_WORKERS"
echo "[retrosyn-infer] listen       : $RETROSIN_HOST:$RETROSIN_PORT"
echo "[retrosyn-infer] admin panel  : http://127.0.0.1:$RETROSIN_PORT/admin"
echo

# 首次部署建议先预生成规则解析缓存（把 2~4 分钟的 SMARTS 解析从启动阶段移到准备阶段）
if [ ! -d "$RETROSIN_DATA_DIR/rule_cache" ]; then
  echo "[retrosyn-infer] 首次启动：预生成规则解析缓存（可稍等，也可 Ctrl+C 跳过）…"
  "$PY" scripts/build_rule_cache.py || echo "[retrosyn-infer] 缓存预生成未完成，将在首次加载时自动构建"
fi

exec "$PY" -m uvicorn app.main:app --host "$RETROSIN_HOST" --port "$RETROSIN_PORT"
