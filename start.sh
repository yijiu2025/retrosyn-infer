#!/usr/bin/env bash
set -u
cd "$(dirname "$0")"
export RETROSIN_LAUNCHER=1
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8

mkdir -p models data

is_container() {
  # 容器环境（Docker / Podman / Kubernetes / LXC）：无图形桌面，不弹浏览器，默认监听 0.0.0.0
  if [ "${RETROSIN_CONTAINER:-}" = "1" ] || [ -n "${container:-}" ] || [ -n "${KUBERNETES_SERVICE_HOST:-}" ]; then return 0; fi
  if [ -f /.dockerenv ] || [ -f /run/.containerenv ]; then return 0; fi
  if [ -r /proc/1/cgroup ] && grep -qaE 'docker|kubepods|containerd|libpod|podman|lxc' /proc/1/cgroup 2>/dev/null; then return 0; fi
  return 1
}

# 链接直达安装参数（可选）：
#   ./start.sh --models-dir=/data/models --auto
#   ./start.sh --install=direct --mode=cpu --mirror=tsinghua        # 终端直接安装（CPU 版），无需浏览器
#   ./start.sh --install=direct --mode=gpu                          # 终端直接安装（GPU 版，CUDA 12.1，约 2.3GB）
#   ./start.sh --install=direct                                     # 终端直接安装，交互选 自动/GPU/CPU 版
#   ./start.sh                                                      # 交互菜单：先选安装方式，再选 PyTorch 版本
#   ./start.sh --install=web --auto                                # 网页安装页，自动确认
#   ./start.sh --install=skip                                      # 跳过完整安装，先进入管理后台
#   ./start.sh                                                     # 自动选运行方式：桌面（macOS/Linux）→ 托盘后台；服务器/SSH→后台不弹浏览器；容器→前台
#   ./start.sh --tray                                              # 后台运行 + 托盘/菜单栏图标（Windows 系统托盘 / macOS 顶部菜单栏 / Linux 桌面系统托盘），可关闭终端
#   ./start.sh --background                                        # 纯后台运行（无图标），可关闭终端（容器内自动改为前台）
#   ./start.sh --tray --no-open                                    # 后台运行且不自动打开浏览器
#   ./start.sh --foreground                                        # 强制前台运行（保持终端窗口；Ctrl+C 停止）
#   ./start.sh --host=0.0.0.0                                      # 监听所有网卡（远程访问；等同 RETROSIN_HOST=0.0.0.0；容器内默认 0.0.0.0）
#   ./start.sh "?models_dir=/data/models&mode=auto&mirror=tsinghua&auto=1"
# Linux 固定模型目录：默认应用目录内 models/，也可由 --models-dir 或链接指定。
QUERY=""; MODELS_DIR=""; MODE=""; MIRROR=""; AUTO=""; INSTALL=""; RUN_MODE=""; NO_OPEN=""; HOST_ARG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --models-dir=*) MODELS_DIR="${1#--models-dir=}"; shift ;;
    --models-dir) MODELS_DIR="${2:-}"; shift 2 ;;
    --mode=*) MODE="${1#--mode=}"; shift ;;
    --mode) MODE="${2:-}"; shift 2 ;;
    --mirror=*) MIRROR="${1#--mirror=}"; shift ;;
    --mirror) MIRROR="${2:-}"; shift 2 ;;
    --auto) AUTO=1; shift ;;
    --install=*) INSTALL="${1#--install=}"; shift ;;
    --install) INSTALL="${2:-}"; shift 2 ;;
    --direct|--install-now) INSTALL=direct; shift ;;
    --skip-install) INSTALL=skip; shift ;;
    --query=*) QUERY="${1#--query=}"; shift ;;
    --tray|--menubar) RUN_MODE=tray; shift ;;
    --background|--bg|--daemon) RUN_MODE=background; shift ;;
    --foreground|--fg) RUN_MODE=foreground; shift ;;
    --host=*) HOST_ARG="${1#--host=}"; shift ;;
    --host) HOST_ARG="${2:-}"; shift 2 ;;
    --no-open) NO_OPEN=1; shift ;;
    \?*) QUERY="${1#\?}"; shift ;;
    http://127.0.0.1:*|http://localhost:*)
      QUERY="${1#*\?}"; [ "$QUERY" = "$1" ] && QUERY=""; shift ;;
    *) shift ;;
  esac
done
if [ -n "$HOST_ARG" ]; then
  export RETROSIN_HOST="$HOST_ARG"
fi
# 容器内默认监听 0.0.0.0，docker run -p 8001:8001 才能从宿主机访问；显式 RETROSIN_HOST / --host 优先
if is_container && [ -z "${RETROSIN_HOST:-}" ]; then
  export RETROSIN_HOST=0.0.0.0
fi
case "$INSTALL" in
  direct|web|skip|"") ;;
  *)
    echo "[RetroSyn] 未知的 --install=${INSTALL}（可选：direct / web / skip），改用网页安装页"
    INSTALL=web ;;
esac

# 选择 Python：便携 runtime 优先；没有时用系统 Python，但必须 >= 3.7
# （bootstrap.py / app 使用 `from __future__ import annotations`，3.6 及更老会直接 SyntaxError，
#   此时继续自举便携 Python 3.10，不把老版本系统 Python 当启动解释器）
PY=""
if [ -x "$PWD/runtime/bin/python" ]; then
  PY="$PWD/runtime/bin/python"
elif [ -x "$PWD/runtime/python" ]; then
  PY="$PWD/runtime/python"
fi

sys_python() {
  local c
  for c in python3 python; do
    c="$(command -v "$c" 2>/dev/null || true)"
    [ -n "$c" ] || continue
    if "$c" -c "import sys;sys.exit(0 if sys.version_info >= (3,7) else 1)" >/dev/null 2>&1; then
      printf '%s' "$c"; return 0
    fi
  done
  return 1
}

port_of() {
  local candidate="$1"
  "$candidate" -c "import sys;sys.path.insert(0,'scripts');import bootstrap;print(bootstrap.gateway_port())" 2>/dev/null || echo 8001
}

# 优先读取 Web「设置」中的端口（rs:PORT）；尚未安装 Python 时回退默认 8001
PORT=8001
if [ -n "$PY" ]; then
  PORT="$(port_of "$PY")"
else
  SYS_INIT="$(sys_python || true)"
  if [ -n "$SYS_INIT" ]; then
    PORT="$(port_of "$SYS_INIT")"
  fi
fi

is_ssh_session() {
  [ -n "${SSH_CONNECTION:-}" ] || [ -n "${SSH_TTY:-}" ] || [ -n "${SSH_CLIENT:-}" ]
}

has_gui_session() {
  # 是否有可用的图形桌面会话（SSH / 容器 / 无 DISPLAY 的 Linux 服务器都算无桌面）
  if is_container; then return 1; fi
  if is_ssh_session; then return 1; fi
  case "$(uname -s)" in
    Darwin)
      if command -v launchctl >/dev/null 2>&1; then
        local mgr
        mgr="$(launchctl managername 2>/dev/null || true)"
        [ "$mgr" = "Aqua" ] && return 0
        [ -n "$mgr" ] && return 1
      fi
      return 0
      ;;
    Linux)
      if [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ] || [ -n "${XDG_CURRENT_DESKTOP:-}" ]; then
        return 0
      fi
      return 1
      ;;
    *) return 0 ;;
  esac
}

open_url() {
  local url="$1"
  if [ -n "$NO_OPEN" ]; then
    echo "[RetroSyn] 已指定 --no-open：请在浏览器手动打开：$url"
    return 0
  fi
  if is_ssh_session; then
    echo "[RetroSyn] 检测到 SSH 远程会话：不会在远端打开浏览器，请在本地浏览器访问：$url"
    return 0
  fi
  # Linux 服务器 / 容器 / 无桌面环境：只打印地址，不尝试拉起浏览器
  case "$(uname -s)" in
    Linux)
      if has_gui_session; then
        (command -v xdg-open >/dev/null 2>&1 && xdg-open "$url" >/dev/null 2>&1 &) || true
        echo "[RetroSyn] 已尝试打开浏览器：$url"
      else
        print_remote_hint "$PORT"
      fi
      ;;
    Darwin)
      if has_gui_session; then
        (command -v open >/dev/null 2>&1 && open "$url" >/dev/null 2>&1 &) || true
      fi
      echo "[RetroSyn] 请在浏览器打开：$url"
      ;;
    *)
      echo "[RetroSyn] 请在浏览器打开：$url"
      ;;
  esac
}

print_remote_hint() {
  local port="$1"
  local bind="${RETROSIN_HOST:-127.0.0.1}"
  if is_container; then
    echo "[RetroSyn] 容器环境：不自动打开浏览器；容器内监听 ${bind}，请映射端口后在宿主机浏览器访问"
    echo "[RetroSyn]   docker run 启动时加 -p ${port}:${port}（docker compose 已在 compose 文件中映射）"
    echo "[RetroSyn]   宿主机浏览器打开：http://127.0.0.1:${port}/admin"
    echo "[RetroSyn]   日志：docker logs 或 data/launcher.log、data/gateway.log"
    return 0
  fi
  echo "[RetroSyn] 无图形桌面/SSH 服务器：不会自动打开浏览器，请手动访问管理后台"
  if [ "$bind" = "127.0.0.1" ] || [ "$bind" = "localhost" ] || [ "$bind" = "::1" ]; then
    echo "[RetroSyn]   本机/转发后访问：http://127.0.0.1:${port}/admin"
    echo "[RetroSyn]   当前只监听 127.0.0.1，远程直接访问不到；两种远程访问方式："
    echo "[RetroSyn]     1) SSH 隧道（推荐）：在你自己的电脑执行"
    echo "[RetroSyn]        ssh -L ${port}:127.0.0.1:${port} 用户名@服务器IP"
    echo "[RetroSyn]        然后浏览器打开 http://127.0.0.1:${port}/admin"
    echo "[RetroSyn]     2) 对外开放监听：使用 RETROSIN_HOST=0.0.0.0 ./start.sh --background"
    echo "[RetroSyn]        （或 ./start.sh --host=0.0.0.0 --background）"
    echo "[RetroSyn]        然后浏览器访问 http://服务器IP:${port}/admin（注意防火墙与访问安全）"
  else
    echo "[RetroSyn]   已在 ${bind} 上监听：请访问 http://服务器IP:${port}/admin（或 http://127.0.0.1:${port}/admin 本机）"
  fi
  echo "[RetroSyn]   日志：data/launcher.log、data/gateway.log；停止：kill \$(cat data/launcher.pid)"
}

url_encode() {
  local pybin
  pybin="$(command -v python3 || command -v python || true)"
  if [ -n "$pybin" ]; then
    # Git Bash 会把 /开头参数自动转成 Windows 路径，禁用该转换以保留 Linux 路径
    MSYS_NO_PATHCONV=1 "$pybin" -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$1" 2>/dev/null || printf '%s' "$1"
  else
    printf '%s' "$1" | sed 's/%/%25/g; s/ /%20/g; s/&/%26/g; s/+/%2B/g; s/?/%3F/g; s/#/%23/g'
  fi
}

# 安装确认页链接：Linux 预先固定模型目录（默认应用目录内 models/），
# 支持 --models-dir / --mode / --mirror / --auto 与 URL 查询参数直达安装。
install_url() {
  local parts=() item key joined='' p has_models=0
  if [ -n "$MODELS_DIR" ]; then
    parts+=("models_dir=$(url_encode "$MODELS_DIR")" "fixed_dir=1")
  fi
  [ -n "$MODE" ] && parts+=("mode=$(url_encode "$MODE")")
  [ -n "$MIRROR" ] && parts+=("mirror=$(url_encode "$MIRROR")")
  [ -n "$AUTO" ] && parts+=("auto=1")
  if [ -n "$QUERY" ]; then
    local IFS='&'
    for item in $QUERY; do
      [ -n "$item" ] || continue
      key="${item%%=*}"
      case "$key" in
        models_dir|fixed_dir) [ -n "$MODELS_DIR" ] && continue ;;
        mode) [ -n "$MODE" ] && continue ;;
        mirror) [ -n "$MIRROR" ] && continue ;;
        auto|install) [ -n "$AUTO" ] && continue ;;
      esac
      parts+=("$item")
    done
  fi
  for item in "${parts[@]}"; do
    [ "${item%%=*}" = "models_dir" ] && has_models=1
  done
  if [ "$has_models" -eq 0 ]; then
    parts=("models_dir=$(url_encode "$PWD/models")" "fixed_dir=1" "${parts[@]}")
  fi
  for p in "${parts[@]}"; do
    if [ -n "$joined" ]; then joined="$joined&$p"; else joined="$p"; fi
  done
  printf 'http://127.0.0.1:%s/?%s' "$PORT" "$joined"
}

wait_port() {
  local i
  for i in $(seq 1 60); do
    if (echo > /dev/tcp/127.0.0.1/"$PORT") >/dev/null 2>&1; then return 0; fi
    sleep 0.2
  done
  return 1
}

relaunch_python() {
  # 安装完成后便携 Python 可能刚下载好：重新指向 runtime/ 里的解释器并刷新端口
  if [ -x "$PWD/runtime/bin/python" ]; then
    PY="$PWD/runtime/bin/python"
  elif [ -x "$PWD/runtime/python" ]; then
    PY="$PWD/runtime/python"
  fi
  PORT="$(port_of "$PY")"
}

run_bootstrap() {
  local rc
  mkdir -p data/bootstrap
  echo "[$(date '+%H:%M:%S')]  start.sh: 调用 bootstrap.py $*" >> data/bootstrap/install.log
  "$PY" scripts/bootstrap.py "$@"
  rc=$?
  if [ "$rc" -eq 42 ]; then
    # 安装完成（含全自动 / 直接安装 / 跳过完整安装）：刷新解释器后继续拉起服务，无需重启 start.sh
    relaunch_python
    return 0
  fi
  echo "[RetroSyn] 安装器退出（代码 ${rc}），日志见 data/bootstrap/install.log 与 data/bootstrap/bootstrap-py.log" >&2
  if [ -s data/bootstrap/bootstrap-py.error ]; then
    echo "[RetroSyn] bootstrap.py 错误摘要：" >&2
    tail -n 20 data/bootstrap/bootstrap-py.error >&2
  fi
  exit "$rc"
}

gpu_probe() {
  # 打印本机 GPU 探测结果（can_gpu/available/name/driver/cuda/reason），供交互菜单展示
  "$PY" scripts/bootstrap.py --probe-gpu 2>/dev/null || true
}

ask_install_mode() {
  # 交互终端（Linux / macOS）：让用户直接选择安装方式（直接安装 / 网页安装页 / 先进管理后台）
  [ -n "$INSTALL" ] && return 0
  [ -n "$AUTO" ] && return 0
  if is_container; then
    INSTALL=direct
    echo "[RetroSyn] 容器环境：自动选择直接安装（当前终端实时显示进度，无需浏览器）"
    return 0
  fi
  case "$QUERY" in *auto=1*|*install=1*) return 0 ;; esac
  [ -t 0 ] || return 0
  case "$(uname -s)" in Linux|Darwin) ;; *) return 0 ;; esac
  echo ""
  echo "[RetroSyn] 检测到运行环境尚未安装，请选择安装方式："
  echo "  1) 直接安装     在当前终端直接安装并实时显示进度（无需浏览器，适合服务器 / SSH / 容器）"
  echo "  2) 网页安装页   启动安装确认页，在浏览器里确认后安装（有桌面环境时自动打开）"
  echo "  3) 进管理后台   先跳过完整安装（仅最小网关依赖），进管理后台后在「设置 → 运行环境」补装"
  local def="2"
  if ! has_gui_session; then
    def="1"
    echo "[RetroSyn] 未检测到图形桌面（服务器 / SSH / 容器）：默认 1) 直接安装，无需浏览器"
  fi
  printf "[RetroSyn] 请输入 1 / 2 / 3 后回车（10 秒内不输入默认 %s）：" "$def"
  local ans=""
  read -r -t 10 ans || true
  echo ""
  case "$ans" in
    1) INSTALL=direct ;;
    3) INSTALL=skip ;;
    "") if [ "$def" = "1" ]; then INSTALL=direct; else INSTALL=web; fi ;;
    *) INSTALL=web ;;
  esac
  echo "[RetroSyn] 已选择安装方式：${INSTALL}"
}

ask_torch_variant() {
  # 直接安装模式下未显式给 --mode 时：在命令行选择自动 / GPU 版 / CPU 版（提示按平台区分）
  [ -n "$MODE" ] && return 0
  [ -t 0 ] || return 0
  local sys_name
  sys_name="$(uname -s)"
  case "$sys_name" in Linux|Darwin) ;; *) return 0 ;; esac
  local probe can name reason hint gpu_opt
  probe="$(gpu_probe)"
  can="$(printf '%s\n' "$probe" | sed -n 's/^can_gpu=//p' | head -1)"
  name="$(printf '%s\n' "$probe" | sed -n 's/^name=//p' | head -1)"
  reason="$(printf '%s\n' "$probe" | sed -n 's/^reason=//p' | head -1)"
  if [ "$can" = "1" ]; then
    hint="检测到可用 NVIDIA GPU：${name:-未知型号}（CUDA ≥ 12.1），推荐 GPU 版"
    gpu_opt="2) GPU 版：CUDA 12.1，约 2.3 GB（需要 NVIDIA 显卡与驱动 CUDA ≥ 12.1；不可用时自动回退 CPU 版）"
  elif [ "$sys_name" = "Darwin" ]; then
    hint="${reason:-macOS 不支持 NVIDIA CUDA 加速，将安装 macOS 版 PyTorch（CPU 运行；Apple 芯片可用时自动启用 MPS 加速）}"
    gpu_opt="2) GPU 版：仅 Windows / Linux 可用（macOS 不支持 CUDA，选此项会自动改为 CPU 版并继续安装，不会失败）"
  else
    hint="${reason:-未检测到可用 NVIDIA GPU，将安装 CPU 版}"
    gpu_opt="2) GPU 版：CUDA 12.1，约 2.3 GB（需要 NVIDIA 显卡与驱动 CUDA ≥ 12.1；本机不可用时自动回退 CPU 版并继续安装）"
  fi
  echo ""
  echo "[RetroSyn] ${hint}"
  echo "[RetroSyn] 请选择要安装的 PyTorch 版本："
  echo "  1) 自动（推荐）：按检测结果选择（当前会装 $([ "$can" = "1" ] && echo "GPU 版" || echo "CPU 版")）"
  echo "  ${gpu_opt}"
  echo "  3) CPU 版：约 143 MB，无需显卡（纯 CPU 也能推理，速度较慢）"
  printf "[RetroSyn] 请输入 1 / 2 / 3 后回车（10 秒内不输入默认 1）："
  local ans=""
  read -r -t 10 ans || true
  echo ""
  case "$ans" in
    2) MODE=gpu ;;
    3) MODE=cpu ;;
    *) MODE=auto ;;
  esac
  if [ "$MODE" = "gpu" ] && [ "$can" != "1" ]; then
    echo "[RetroSyn] 提示：本机未检测到可用 NVIDIA GPU，安装时会自动回退 CPU 版并继续安装（无需手动处理）"
  fi
  echo "[RetroSyn] 已选择 PyTorch 版本：${MODE}"
}

run_install() {
  # 按 INSTALL 组织 bootstrap.py 参数并执行（用 set -- 拼接，避免空数组在 bash 3.2 + set -u 下报 unbound variable）
  case "$INSTALL" in
    direct)
      set -- --direct
      [ -n "$MODE" ] && set -- "$@" --mode="$MODE"
      [ -n "$MIRROR" ] && set -- "$@" --mirror="$MIRROR"
      [ -n "$MODELS_DIR" ] && set -- "$@" --models-dir="$MODELS_DIR"
      ;;
    skip)
      set -- --skip
      [ -n "$MIRROR" ] && set -- "$@" --mirror="$MIRROR"
      ;;
    *)
      set --
      [ -n "$MODE" ] && set -- "$@" --mode="$MODE"
      [ -n "$MIRROR" ] && set -- "$@" --mirror="$MIRROR"
      [ -n "$MODELS_DIR" ] && set -- "$@" --models-dir="$MODELS_DIR"
      [ -n "$AUTO" ] && set -- --auto "$@"
      [ -n "$NO_OPEN" ] && set -- --no-open "$@"
      ;;
  esac
  run_bootstrap "$@"
}

# 没有便携 Python：优先用系统 Python 启动在线安装器（先展示确认页，点击「确定安装」后才下载）
# 系统也没有 Python 时：尝试从 GitHub 下载便携 Python 到 runtime/ 自举，实现零前置依赖安装
if [ -z "$PY" ]; then
  SYS="$(sys_python || true)"
  if [ -z "$SYS" ]; then
    echo "[RetroSyn] 未检测到系统 Python，正在自举便携 Python 3.10..."
    mkdir -p data/bootstrap
    case "$(uname -s):$(uname -m)" in
      Darwin:x86_64|Darwin:i386)
        ASSET="cpython-3.10.15+20241016-x86_64-apple-darwin-install_only.tar.gz" ;;
      Darwin:arm64)
        # 正版 Apple Silicon：PyG 扩展（torch_scatter/sparse/cluster）只有 x86_64 轮子，
        # 统一用 x86_64 便携 Python + Rosetta 2 运行，避免源码编译失败
        if ! /usr/bin/arch -x86_64 /usr/bin/true >/dev/null 2>&1; then
          echo "[RetroSyn] 检测到 Apple Silicon（arm64）：当前依赖只有 x86_64 轮子，需要先安装 Rosetta 2"
          echo "[RetroSyn] 请执行：softwareupdate --install-rosetta --agree-to-license，然后重新运行 ./start.sh"
          exit 1
        fi
        ASSET="cpython-3.10.15+20241016-x86_64-apple-darwin-install_only.tar.gz" ;;
      Linux:aarch64|Linux:arm64)
        ASSET="cpython-3.10.15+20241016-aarch64-unknown-linux-gnu-install_only.tar.gz" ;;
      *)
        ASSET="cpython-3.10.15+20241016-x86_64-unknown-linux-gnu-install_only.tar.gz" ;;
    esac
    ARCHIVE="data/bootstrap/$ASSET"
    SOURCES=(
      "npmmirror|https://registry.npmmirror.com/-/binary/python-build-standalone/20241016/$ASSET"
      "github|https://github.com/astral-sh/python-build-standalone/releases/download/20241016/$ASSET"
      "ghproxy|https://gh-proxy.com/https://github.com/astral-sh/python-build-standalone/releases/download/20241016/$ASSET"
    )
    if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then
      echo "[RetroSyn] 缺少 curl / wget 且无系统 Python，无法自动下载便携 Python"
      exit 1
    fi
    DL_OK=0
    for SRC in "${SOURCES[@]}"; do
      NAME="${SRC%%|*}"
      URL="${SRC#*|}"
      echo "[RetroSyn] 下载便携 Python（源：${NAME}）..."
      rm -f "$ARCHIVE"
      if command -v curl >/dev/null 2>&1; then
        curl -fL --retry 1 --connect-timeout 10 --max-time 600 -o "$ARCHIVE" "$URL" && DL_OK=1
      else
        wget -T 15 -t 1 -O "$ARCHIVE" "$URL" && DL_OK=1
      fi
      [ "$DL_OK" -eq 1 ] && break
      echo "[RetroSyn] 源 $NAME 下载失败，自动切换下一个源..."
    done
    if [ "$DL_OK" -ne 1 ]; then
      echo "[RetroSyn] 便携 Python 下载失败，请检查网络"
      exit 1
    fi
    mkdir -p "data/bootstrap/extract"
    tar -xzf "$ARCHIVE" -C "data/bootstrap/extract" || { echo "[RetroSyn] 便携 Python 解压失败"; exit 1; }
    # python-build-standalone 的安装版压缩包根目录即 bin/lib/include/share，
    # 必须放进 runtime/ 根而不是 runtime/python（否则 runtime/python 变成目录、后续找不到解释器）
    if [ -x "data/bootstrap/extract/bin/python3" ] || [ -x "data/bootstrap/extract/bin/python" ]; then
      mv "data/bootstrap/extract" runtime
    elif [ -d "data/bootstrap/extract/python" ]; then
      mv "data/bootstrap/extract/python" runtime
    else
      mv "data/bootstrap/extract" runtime
    fi
    rm -f "$ARCHIVE"
    rm -rf "data/bootstrap/extract"
    if [ -x "$PWD/runtime/bin/python" ]; then
      PY="$PWD/runtime/bin/python"
      PORT="$(port_of "$PY")"
    elif [ -x "$PWD/runtime/python" ]; then
      PY="$PWD/runtime/python"
      PORT="$(port_of "$PY")"
    else
      echo "[RetroSyn] 自举后未找到便携 Python 可执行文件"
      exit 1
    fi
    echo "[RetroSyn] 便携 Python 已就绪：$PY"
  else
    PY="$SYS"
  fi
  ask_install_mode
  case "$INSTALL" in
    direct)
      echo "[RetroSyn] 直接安装模式：在当前终端安装并实时显示进度（不需要浏览器）"
      ask_torch_variant
      ;;
    skip)
      echo "[RetroSyn] 跳过完整安装模式：仅安装最小网关依赖，装完先进入管理后台"
      ;;
    *)
      echo "[RetroSyn] 正在启动安装确认页：${PORT}（点击「确定安装」；无桌面时打开下方直达链接，或改用 --install=direct 在终端直接安装）"
      echo "[RetroSyn] 直达安装链接（自动带模型目录 / 模式 / 镜像 / auto=1）：$(install_url)"
      ;;
  esac
  run_install
fi

# 便携 Python 存在但依赖不全：打开 Web 安装确认页，点击「确定安装」后补装
# 例外：用户此前选择过「跳过完整安装」（data/bootstrap/skip.flag）时，只要管理后台最小依赖齐全
# （fastapi/uvicorn/rdkit），就直接进入管理后台，不再拦回安装页；PyTorch / 模型依赖可在设置页补装。
skip_flag_present() { [ -f data/bootstrap/skip.flag ]; }
gateway_ready() {
  "$PY" -c "import importlib.util as u,sys; sys.exit(0 if all(u.find_spec(m) for m in ('fastapi','uvicorn','rdkit')) else 1)" >/dev/null 2>&1
}
if ! "$PY" scripts/bootstrap.py --check >/dev/null 2>&1; then
  if skip_flag_present && gateway_ready; then
    echo "[RetroSyn] 已跳过完整安装（仅网关最小依赖）：直接进入管理后台；PyTorch / 模型依赖请在「设置 → 本机运行环境」补装"
  else
    ask_install_mode
    case "$INSTALL" in
      direct)
        echo "[RetroSyn] 环境依赖不完整 · 直接安装模式：在当前终端安装并实时显示进度（不需要浏览器）"
        ask_torch_variant
        ;;
      skip)
        echo "[RetroSyn] 环境依赖不完整 · 跳过完整安装模式：仅安装最小网关依赖，装完先进入管理后台"
        ;;
      *)
        echo "[RetroSyn] 环境依赖不完整，正在启动安装确认页：${PORT}"
        echo "[RetroSyn] 直达安装链接（自动带模型目录 / 模式 / 镜像 / auto=1）：$(install_url)"
        ;;
    esac
    run_install
  fi
fi

health_ok() {
  "$PY" -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+sys.argv[1]+'/v1/health', timeout=1.5).status==200 else 1)" "$PORT" >/dev/null 2>&1
}

resolve_run_mode() {
  # 按设备环境自动选择运行方式：
  # - 容器（Docker / Podman / K8s）→ 前台运行（PID 1，日志直出 docker logs，不弹浏览器，监听 0.0.0.0）
  # - macOS 桌面会话 → --tray（后台常驻 + 顶部菜单栏图标）
  # - macOS 无桌面/SSH → --background --no-open
  # - Linux 桌面会话 → --tray（后台常驻 + 系统托盘图标，自动打开一次浏览器）
  # - Linux 服务器/SSH（无桌面）→ --background --no-open（只打印地址，手动远程访问）
  # - 其他（如 Windows Git Bash）→ --foreground
  local auto_msg=""
  if is_container; then
    if [ -n "$RUN_MODE" ] && [ "$RUN_MODE" != "foreground" ]; then
      echo "[RetroSyn] 容器环境：已忽略 --${RUN_MODE}，改为前台运行（容器主进程需保持前台，日志输出到 docker logs）"
    fi
    RUN_MODE=foreground
    NO_OPEN=1
    echo "[RetroSyn] 自动选择运行方式：容器环境 → 前台运行、不打开浏览器、监听 ${RETROSIN_HOST:-0.0.0.0}"
    return 0
  fi
  # 图形桌面会话（macOS Aqua / Linux X11 或 Wayland）必须显示托盘 / 菜单栏图标：
  # 即使传了 --background / --foreground 也改走 --tray；无图形界面的 SSH / 服务器才允许纯后台或前台
  if has_gui_session; then
    case "$(uname -s)" in
      Darwin|Linux)
        if [ -n "$RUN_MODE" ] && [ "$RUN_MODE" != "tray" ]; then
          echo "[RetroSyn] 图形桌面会话：已强制启用托盘图标（--${RUN_MODE} → --tray）"
        fi
        RUN_MODE=tray
        if [ "$(uname -s)" = "Darwin" ]; then
          echo "[RetroSyn] 自动选择运行方式：macOS 桌面会话 → 后台常驻 + 顶部菜单栏图标"
        else
          echo "[RetroSyn] 自动选择运行方式：Linux 桌面会话 → 后台常驻 + 系统托盘图标"
        fi
        return 0
        ;;
    esac
  fi
  if [ -n "$RUN_MODE" ]; then return 0; fi
  case "$(uname -s)" in
    Darwin)
      RUN_MODE=background
      NO_OPEN=1
      auto_msg="macOS 无桌面/SSH 会话 → 纯后台运行且不弹浏览器（等同 --background --no-open）"
      ;;
    Linux)
      RUN_MODE=background
      NO_OPEN=1
      auto_msg="Linux 服务器/SSH（无桌面）→ 纯后台运行且不自动打开浏览器（等同 --background --no-open）"
      ;;
    *)
      RUN_MODE=foreground
      auto_msg="当前平台 → 前台运行（等同 --foreground；停止请按 Ctrl+C）"
      ;;
  esac
  echo "[RetroSyn] 自动选择运行方式：${auto_msg}"
}

launch_detached() {
  # 后台常驻（可关闭终端）：macOS 顶部菜单栏图标 + 网关子进程；其余情况纯后台
  mkdir -p data
  local log="data/launcher.log"
  local mode="$RUN_MODE"
  if [ "$mode" = "tray" ]; then
    case "$(uname -s)" in
      Darwin|Linux) ;;
      *)
        echo "[RetroSyn] 当前系统暂未适配托盘/菜单栏图标，已改为纯后台运行（--background）"
        mode="background" ;;
    esac
  fi
  if [ "$mode" = "tray" ]; then
    nohup "$PY" -m app.launcher --tray-host ${NO_OPEN:+--no-open} >>"$log" 2>&1 </dev/null &
  else
    nohup "$PY" -m app.launcher --background ${NO_OPEN:+--no-open} >>"$log" 2>&1 </dev/null &
  fi
  local pid=$!
  echo "$pid" > data/launcher.pid
  local i ok=0
  for i in $(seq 1 80); do
    if health_ok; then ok=1; break; fi
    if ! kill -0 "$pid" 2>/dev/null; then break; fi
    sleep 0.5
  done
  if [ "$ok" = "1" ]; then
    echo "[RetroSyn] 服务已在后台运行（PID ${pid}）· 管理界面：http://127.0.0.1:${PORT}/admin"
    if [ "$mode" = "tray" ]; then
      if [ "$(uname -s)" = "Darwin" ]; then
        echo "[RetroSyn] 可以关闭本终端；屏幕右上角菜单栏会出现 RetroSyn 图标（打开管理后台 / 重启服务 / 退出服务）"
        echo "[RetroSyn] 停止服务：菜单栏「退出服务」或 kill \$(cat data/launcher.pid)"
      else
        echo "[RetroSyn] 可以关闭本终端；系统托盘会出现 RetroSyn 图标（点击打开管理后台 / 重启服务 / 退出服务）"
        echo "[RetroSyn] 停止服务：托盘菜单「退出服务」或 kill \$(cat data/launcher.pid)"
      fi
    elif has_gui_session && [ -z "$NO_OPEN" ]; then
      echo "[RetroSyn] 可以关闭本终端；停止服务：kill \$(cat data/launcher.pid)"
      open_url "http://127.0.0.1:${PORT}/admin"
    else
      echo "[RetroSyn] 可以关闭本终端；停止服务：kill \$(cat data/launcher.pid)"
      if has_gui_session; then
        echo "[RetroSyn] 已指定 --no-open：未自动打开浏览器，请手动访问 http://127.0.0.1:${PORT}/admin"
      else
        print_remote_hint "$PORT"
      fi
    fi
  else
    echo "[RetroSyn] 后台启动未确认就绪（PID ${pid}），请查看 ${log} 与 data/gateway.log"
  fi
}

resolve_run_mode
echo "[RetroSyn] 环境就绪 · 管理界面地址：http://127.0.0.1:$PORT/admin"
echo "[RetroSyn] 所有配置均在 Web「设置」页修改，无需编辑 .env 或任何环境变量"
if [ -n "$RUN_MODE" ] && [ "$RUN_MODE" != "foreground" ]; then
  launch_detached
  exit 0
fi

open_url "http://127.0.0.1:$PORT/admin"

while true; do
  "$PY" -m app.launcher ${NO_OPEN:+--no-open}
  rc=$?
  if [ "$rc" -eq 42 ]; then
    echo "[RetroSyn] 正在重启以应用新的启动配置..."
    continue
  fi
  echo "[RetroSyn] 服务已退出（代码 ${rc}）"
  exit "$rc"
done
