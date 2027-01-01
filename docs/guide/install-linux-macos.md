# 安装与启动（Linux / macOS）

Linux 与 macOS 共用同一份 `start.sh`（bash），命令两边通用。Windows 用 `start.bat`，见 [安装与启动（Windows）](/guide/install-windows)。

> 完整从零安装指引（含三种安装方式、安装后验证、清空重来、FAQ）见仓库内 [docs/LINUX-MACOS-INSTALL.md](https://github.com/yijiu2025/retrosyn-infer/blob/main/docs/LINUX-MACOS-INSTALL.md)。

## 四步跑通

```bash
# ① 拉源码
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer

# ② 一键装运行环境并启动网关（CPU 版约 6 分钟）
chmod +x start.sh scripts/*.sh
./start.sh --install=direct
#    跳过交互直接指定版本：
#    ./start.sh --install=direct --mode=auto   # 自动（有可用 NVIDIA GPU 就装 GPU 版）
#    ./start.sh --install=direct --mode=gpu    # 强制 GPU 版（无可用 GPU 时提示并回退 CPU）
#    ./start.sh --install=direct --mode=cpu    # 强制 CPU 版

# ③ （可选）另开一个终端下载默认模型权重（约 272 MB；figshare 不可用时自动改用 ModelScope）
#    也可以跳过：登录管理后台后在「安装模型」页直接在线下载并部署
./runtime/bin/python scripts/download_model.py --model uspto50k

# ④ 浏览器打开 http://127.0.0.1:8001/admin → 设置管理密码 →「安装模型」页直接在线下载并部署
#    uspto50k（或选择 zip 导入）→「模型管理」加载 → 调试预测
```

不需要预装 Python：安装器会自动下载便携 Python 3.10。

## 运行方式自动选择

装好环境后执行 `./start.sh`（或 `--install=direct` 自动接续）会按当前设备环境自动选择：

| 设备环境 | `./start.sh` 自动行为 | 等效显式命令 | 是否自动开浏览器 |
| --- | --- | --- | --- |
| macOS 桌面会话 | 后台常驻 + 屏幕右上角菜单栏 RetroSyn 图标 | `./start.sh --tray` | 自动打开一次管理后台 |
| macOS 无桌面 / SSH | 纯后台常驻，不弹浏览器 | `./start.sh --background --no-open` | 不打开 |
| Linux 桌面（`DISPLAY` / Wayland） | 后台常驻 + 系统托盘 RetroSyn 图标 | `./start.sh --tray` | 自动打开一次管理后台 |
| Linux 服务器 / SSH（无桌面） | 纯后台常驻，**不自动打开浏览器**，只打印地址与远程访问方法 | `./start.sh --background --no-open` | 不打开 |
| 容器（Docker / Podman / K8s） | 前台运行（PID 1 保持运行），监听 `0.0.0.0`，日志直出 `docker logs` | `./start.sh --foreground` | 不打开 |

手动指定（Linux / macOS 完全通用）：

```bash
./start.sh --tray              # 后台常驻 + 托盘/菜单栏图标
./start.sh --background        # 纯后台常驻（服务器 / SSH 推荐）
./start.sh --tray --no-open    # 后台常驻且不自动打开浏览器
./start.sh --foreground        # 强制前台运行（Ctrl+C 停止；容器默认）
./start.sh --no-open           # 不自动弹浏览器
./start.sh --host=0.0.0.0      # 监听所有网卡（等同 RETROSIN_HOST=0.0.0.0）
```

- 后台模式日志：`data/launcher.log`、`data/gateway.log`；停止服务：`kill $(cat data/launcher.pid)`（桌面也可点托盘「退出服务」）。
- 桌面环境（macOS Aqua；Linux 有 `DISPLAY` / `WAYLAND_DISPLAY` / `XDG_CURRENT_DESKTOP`）即使传 `--background` / `--foreground` 也会自动改成 `--tray`；Linux 托盘由 `pystray` + `python-xlib` 实现，GNOME 默认不显示 XEmbed 托盘，需 AppIndicator 扩展（没有托盘区时服务照常运行）。
- Linux 服务器无浏览器自动打开：检测到 `SSH_CONNECTION` / `SSH_TTY` 或无 `DISPLAY` 时不调用 `xdg-open`。

## Linux 服务器远程访问

服务默认只监听 `127.0.0.1`，远程访问二选一：

1. **SSH 隧道（推荐）**：在你自己的电脑执行 `ssh -L 8001:127.0.0.1:8001 用户名@服务器IP`，然后本地浏览器打开 `http://127.0.0.1:8001/admin`；
2. **对外开放监听**：`RETROSIN_HOST=0.0.0.0 ./start.sh --background`，访问 `http://服务器IP:8001/admin`（注意防火墙；公网请置于 TLS 反向代理后）。

## 三种安装方式

```bash
./start.sh --install=direct   # 终端直装，进度实时可见（推荐）
./start.sh --install=web      # 打开网页安装页，点确认后开始（加 --auto 不等确认）
./start.sh --install=skip     # 先跳过完整安装，只装最小依赖进管理后台，稍后在「系统设置 → 运行环境」补装
```

## macOS 兜底说明

- 正版 Apple Silicon Mac（arm64）：`torch_scatter / torch_sparse / torch_cluster` 在 `data.pyg.org` 只有 `macosx_11_0_x86_64` 预编译轮子，安装器会自动改用 **x86_64 便携 Python + Rosetta 2**（需先执行一次 `softwareupdate --install-rosetta --agree-to-license`），CPU 推理可用（经 Rosetta 略慢）；MPS 可用时自动尝试加速，失败自动回退 CPU。
- 没有可用 GPU 时 `--mode=auto` 会自动回退 CPU 版；安装器不会在 macOS 上切 GPU 版。

## 卸载

```bash
./scripts/uninstall.sh                       # 停服务 + 卸载 runtime/ data/，保留 models/
./scripts/uninstall.sh --yes --with-models   # 连模型权重一起删
```
