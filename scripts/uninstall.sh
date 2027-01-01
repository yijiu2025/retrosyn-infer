#!/usr/bin/env bash
# RetroSyn 卸载脚本（macOS / Linux）
#
# 做三件事：
#   1) 停止本目录启动的服务（菜单栏/托盘宿主、网关、模型 worker、安装进程）
#   2) 删除运行环境与运行数据：runtime/、data/（含 Web 设置、日志、SQLite 数据库、API Key）
#   3) 可选：--with-models 同时删除本目录 models/ 里的模型权重
#
# 用法：
#   ./scripts/uninstall.sh                       # 交互确认，保留 models/ 权重
#   ./scripts/uninstall.sh --yes                 # 不询问直接卸载（保留 models/）
#   ./scripts/uninstall.sh --yes --with-models   # 连模型权重一起删除
#
set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
if [ ! -f "$ROOT/start.sh" ] || [ ! -d "$ROOT/scripts" ]; then
  echo "[RetroSyn] 当前目录不像 RetroSyn 项目目录：$ROOT" >&2
  exit 1
fi

ASSUME_YES=0
WITH_MODELS=0
for arg in "$@"; do
  case "$arg" in
    -y|--yes) ASSUME_YES=1 ;;
    --with-models|--purge-models) WITH_MODELS=1 ;;
    -h|--help)
      grep '^# ' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    *)
      echo "[RetroSyn] 未知参数：$arg（可用：--yes / --with-models / --help）" >&2
      exit 2 ;;
  esac
done

size_of() {
  if [ -e "$1" ]; then
    du -sh "$1" 2>/dev/null | awk '{print $1}'
  else
    echo "-"
  fi
}

echo "[RetroSyn] 项目目录：$ROOT"
echo "[RetroSyn] 将停止本目录启动的服务，并删除："
echo "  - runtime/（便携 Python 与已安装依赖）  当前占用：$(size_of "$ROOT/runtime")"
echo "  - data/   （Web 设置、API Key、SQLite、日志）当前占用：$(size_of "$ROOT/data")"
if [ "$WITH_MODELS" -eq 1 ]; then
  echo "  - models/ （模型权重，已指定 --with-models）当前占用：$(size_of "$ROOT/models")"
else
  echo "  - models/ 保留（模型权重不动；要一起删请加 --with-models）"
fi
echo "[RetroSyn] 删除后重新运行 ./start.sh 会重新安装运行环境（权重保留时无需重新下载）。"

if [ "$ASSUME_YES" -ne 1 ]; then
  printf "[RetroSyn] 确认卸载？输入 y 确认，其他任意键取消："
  ans=""
  read -r ans || true
  case "$ans" in
    y|Y|yes|YES) ;;
    *) echo "[RetroSyn] 已取消卸载"; exit 0 ;;
  esac
fi

# 1) 停止服务：优先用 pid 文件，再按本目录路径匹配残留进程（不会误杀其它目录的进程）
if [ -f "$ROOT/data/launcher.pid" ]; then
  pid="$(cat "$ROOT/data/launcher.pid" 2>/dev/null || true)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
  fi
fi
if [ -x "$ROOT/runtime/bin/python" ] || [ -d "$ROOT/runtime" ]; then
  pkill -f "$ROOT/runtime/" 2>/dev/null || true
fi
pkill -f "$ROOT/scripts/bootstrap.py" 2>/dev/null || true
sleep 1
# 仍未退出的强杀一次
if [ -d "$ROOT/runtime" ]; then
  pkill -9 -f "$ROOT/runtime/" 2>/dev/null || true
fi
pkill -9 -f "$ROOT/scripts/bootstrap.py" 2>/dev/null || true

# 2) 删除运行环境与运行数据（只删本目录下的固定子目录）
if [ -d "$ROOT/runtime" ]; then
  rm -rf "$ROOT/runtime"
  echo "[RetroSyn] 已删除 runtime/"
fi
if [ -d "$ROOT/data" ]; then
  rm -rf "$ROOT/data"
  echo "[RetroSyn] 已删除 data/"
fi
if [ "$WITH_MODELS" -eq 1 ] && [ -d "$ROOT/models" ]; then
  rm -rf "$ROOT/models"
  echo "[RetroSyn] 已删除 models/"
fi

echo "[RetroSyn] 卸载完成。源码仍在：$ROOT"
echo "[RetroSyn] 重新安装：cd \"$ROOT\" && ./start.sh --install=direct"
