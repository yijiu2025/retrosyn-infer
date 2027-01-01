# RetroSyn 模型服务（retrosyn-infer）

[![Docker](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docker.yml/badge.svg)](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docker.yml)
[![License](https://img.shields.io/badge/License-MIT-blue)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Docker Pulls](https://img.shields.io/docker/pulls/qirly/retrosyn-infer)](https://hub.docker.com/r/qirly/retrosyn-infer)
[![image](https://img.shields.io/badge/image-docker.io%2Fqirly%2Fretrosyn--infer-2496ED?logo=docker&logoColor=white)](https://hub.docker.com/r/qirly/retrosyn-infer)
[![Docs](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docs-pages.yml/badge.svg)](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docs-pages.yml)
[![文档站](https://img.shields.io/badge/docs-yijiu2025.github.io%2Fretrosyn--infer-2f6feb)](https://yijiu2025.github.io/retrosyn-infer/)

> 📖 **文档站**：<https://yijiu2025.github.io/retrosyn-infer/>（指南 / 参考 / 工程，VitePress 构建；本地 `npm run docs:dev`，配置见 `docs/.vitepress/config.mjs`）

RetroSyn 的**本地逆合成模型服务**（RSIP v1）：单文件夹、零 `.env`、零环境变量配置，从 GitHub 拉取后双击脚本即可在线装好运行环境与依赖。

- 逆合成单步预测、多步路线搜索、正向可行性、独立正向预测、RDKit 化学工具
- 唯一对外接口：**`POST http://127.0.0.1:8001/`**，通过 `action` 参数区分服务（`/v1/*` 仅作内部兼容保留）
- 网关 `:8001` 秒起（不 `import torch`），模型常驻在独立 worker 子进程（`127.0.0.1:8111~8114`）
- 自带本机管理后台 `http://127.0.0.1:8001/admin`（模型管理 / 安装模型（直接在线下载并部署权重）/ Key 管理 / 接口文档 / 系统设置 / 日志等）
- 权重不入库：仓库约 300 个源码文件，**不含 `runtime/`、`data/`、`models/`**，这三项首次使用时自动生成或由你放入

> 版本口径：服务版本 **0.3.15**（`app/config.py` 的 `VERSION`，管理后台/健康检查显示这个）；安装器版本 **0.4.0**（`scripts/bootstrap.py` 的 `VERSION`，用于旧版本地环境与安装计划判断）。

---

## 目录

1. [你需要准备什么](#1-你需要准备什么)
2. [从 GitHub 拉取](#2-从-github-拉取)
   - [2.2 Docker 部署（容器镜像）](#22-docker-部署容器镜像)
3. [首次安装（Windows）](#3-首次安装windows)
4. [首次安装（Linux / macOS）](#4-首次安装linux--macos)
5. [放入模型权重](#5-放入模型权重)
6. [打开管理后台（重要）](#6-打开管理后台重要)
7. [调用接口（统一入口 `POST /`）](#7-调用接口统一入口-post-)
8. [GPU 加速：按需换装](#8-gpu-加速按需换装)
9. [模型清单与资源需求](#9-模型清单与资源需求)
10. [管理后台菜单一览](#10-管理后台菜单一览)
11. [常见问题 FAQ](#11-常见问题-faq)
12. [目录结构与配置](#12-目录结构与配置)
13. [English (English README)](#13-english-english-readme)
14. [赞助支持与公众号](#14-赞助支持与公众号)
15. [相关项目](#15-相关项目)
16. [参与贡献 / 报告问题](#16-参与贡献--报告问题)
17. [许可证](#17-许可证)

---

## 1. 你需要准备什么

| 项目 | 要求 |
| --- | --- |
| 操作系统 | Windows 10/11 x64，或 Linux x64 / arm64（Ubuntu 22.04+），macOS 亦可；也提供 Docker 镜像（见 2.2 与 [`docs/DOCKER.md`](docs/DOCKER.md)） |
| 磁盘空间 | 源码 + 运行环境约 **2.2 GB**（CPU 版；GPU 版再加约 2.1 GB 下载）+ 模型权重按需（单模型 0.4~4.9 GB） |
| 网络 | 首次安装需联网（可自动选国内镜像）；模型权重需从 figshare 下载（可用浏览器） |
| Python | **不需要**预装，安装器会自动下载便携 Python 3.10 |

> Windows 上若已有 NVIDIA 显卡（驱动 CUDA ≥ 12.1），安装页会**自动首选 GPU 版**（CUDA 12.1，约 2.3GB）；无可用 GPU 时自动回退 CPU 版。也可以在安装页手动改选。

---

## 2. 从 GitHub 拉取

```bash
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
```

也可以直接在 GitHub 页面点击 **Code → Download ZIP** 下载后解压，效果相同。

拉取后目录里应当能看到 `start.bat`、`start.sh`、`app/`、`core/`、`scripts/`、`requirements.txt`、`README.md`。
此时**还没有** `runtime/`、`data/`、`models/`，这是正常的，下面首次启动会自动创建。

> 行尾规范已配置在 `.gitattributes`：`*.bat / *.cmd / *.ps1` 用 CRLF，其余用 LF；克隆到 Windows 上无需 `autocrlf` 额外处理。

### 2.1 拉下来直接跑通全流程（Linux / macOS 四步）

```bash
# ① 拉源码
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer

# ② 一键装运行环境并启动网关（终端直接装，进度实时可见；CPU 版约 6 分钟）
#    直接安装会在终端里问要装哪个 PyTorch 版本：1 自动（推荐）/ 2 GPU 版 / 3 CPU 版
chmod +x start.sh scripts/*.sh
./start.sh --install=direct

#    想跳过交互直接指定版本：
#    ./start.sh --install=direct --mode=auto   # 自动：检测到可用 NVIDIA GPU 就装 GPU 版（CUDA 12.1，约 2.3GB）
#    ./start.sh --install=direct --mode=gpu    # 强制 GPU 版（没有可用 GPU 时提示并回退 CPU 版）
#    ./start.sh --install=direct --mode=cpu    # 强制 CPU 版（约 143MB）

# ③ （可选）另开一个终端下载默认模型权重（约 272 MB；figshare 不可用时自动改用 ModelScope）
#    也可以跳过这一步：登录管理后台后在「安装模型」页直接在线下载并部署
./runtime/bin/python scripts/download_model.py --model uspto50k

# ④ 浏览器打开 http://127.0.0.1:8001/admin → 首次设置管理密码 →
#    「安装模型」页直接在线下载并部署 uspto50k（或选 zip 导入）→
#    「模型管理」点 uspto50k 的「加载」等状态变成 ready → 「调试」页输入
#    CC(=O)Oc1ccccc1C(=O)O（阿司匹林）即可看到逆合成预测结果
```

- 第 ③ 步无需命令行：管理后台左侧 **模型 → 安装模型** 页面对 `uspto50k` 点 **「在线下载」** 即自动完成下载、MD5 校验与解压部署（也有「选择 zip 导入」离线安装方式）。
- 第 ④ 步的命令行等价写法（加载、调试推理）见 [`docs/LINUX-MACOS-INSTALL.md`](docs/LINUX-MACOS-INSTALL.md) 第 3 节。
- 不想要交互、要开机自启：`./start.sh --install=direct --mode=auto --mirror=tsinghua --models-dir=/data/retrosyn/models`，再配 systemd / tmux。
- Windows：双击 `start.bat`，后续步骤相同，见第 3 节。

**Linux 与 macOS 命令完全一致（都是 `./start.sh`），`./start.sh` 会按设备环境自动选运行方式**

Linux / macOS 共用同一份 `start.sh`（bash），教程里的所有命令两边通用；Windows 才用 `start.bat`。环境装好后执行 `./start.sh`（首次 `./start.sh --install=direct` 装完也会自动接续）会按当前设备环境自动选择：

| 设备环境 | `./start.sh` 自动行为 | 等效显式命令 | 是否自动开浏览器 |
|---|---|---|---|
| macOS 桌面会话 | 后台常驻 + 屏幕右上角菜单栏 RetroSyn 图标，可关闭终端 | `./start.sh --tray` | 自动打开一次管理后台 |
| macOS 无桌面 / SSH | 纯后台常驻，不弹浏览器 | `./start.sh --background --no-open` | 不打开，按提示地址访问 |
| Linux 桌面（`DISPLAY` / Wayland） | 后台常驻 + 系统托盘 RetroSyn 图标，可关闭终端 | `./start.sh --tray` | 自动打开一次管理后台 |
| Linux 服务器 / SSH（无桌面） | 纯后台常驻，**不自动打开浏览器**，只打印地址与远程访问方法 | `./start.sh --background --no-open` | 不打开，手动在浏览器访问 |
| 容器（Docker / Podman / K8s） | 前台运行（PID 1 保持运行），监听 `0.0.0.0`，日志直出 `docker logs`，不弹浏览器 | `./start.sh --foreground` | 不打开，通过 `-p` 端口映射访问 |

手动指定（Linux / macOS 完全通用）：

```bash
./start.sh --tray              # 后台常驻 + 托盘/菜单栏图标（macOS 顶部菜单栏；Linux 桌面系统托盘）
./start.sh --background        # 纯后台常驻（无图标；服务器 / SSH 推荐；容器内自动改为前台）
./start.sh --tray --no-open    # 后台常驻且不自动打开浏览器
./start.sh --foreground        # 强制前台运行（保留终端窗口，Ctrl+C 停止；容器默认）
./start.sh --no-open           # 不自动弹浏览器（可与上面任意模式组合）
./start.sh --host=0.0.0.0      # 监听所有网卡，供远程访问（等同 RETROSIN_HOST=0.0.0.0）
```

- 后台模式命令会返回终端；日志在 `data/launcher.log`、`data/gateway.log`；停止服务：`kill $(cat data/launcher.pid)`（桌面环境也可点托盘 / 菜单栏「退出服务」）。
- **有图形界面的系统都显示托盘图标**：Windows 右下角系统托盘（`start.bat`）、macOS 顶部菜单栏、Linux 桌面系统托盘。只要处于本机图形桌面会话（macOS Aqua；Linux 有 `DISPLAY` / `WAYLAND_DISPLAY` / `XDG_CURRENT_DESKTOP`），即使传 `--background` / `--foreground` 也会自动改成 `--tray`（后台常驻 + 托盘图标）；只有无图形界面的 SSH / 服务器 / 容器才允许纯后台或前台运行。Linux 托盘由 `pystray` + `python-xlib`（安装器已自动安装）实现：KDE / XFCE / Cinnamon 等直接显示；GNOME 默认不显示 XEmbed 托盘，需安装 AppIndicator 扩展。桌面没有可用托盘区时网关仍在后台正常运行（不影响服务）。
- **容器环境（Docker / Podman / Kubernetes）**：自动识别 `/.dockerenv`、`/run/.containerenv`、cgroup 标记或 `RETROSIN_CONTAINER=1`，强制前台运行、监听 `0.0.0.0`、不创建托盘图标、不打开浏览器，`--background` / `--tray` 会被忽略并提示；部署方式见 2.2 与 [`docs/DOCKER.md`](docs/DOCKER.md)。
- **Linux 服务器没有浏览器自动打开这一说**：检测到 SSH（`SSH_CONNECTION` / `SSH_TTY`）或没有 `DISPLAY` / `WAYLAND_DISPLAY` / `XDG_CURRENT_DESKTOP` 时不会调用 `xdg-open`，直接在终端打印访问地址与指引。服务默认只监听 `127.0.0.1`，远程访问两选一：
  1. **SSH 隧道（推荐）**：在你自己的电脑执行 `ssh -L 8001:127.0.0.1:8001 用户名@服务器IP`，然后本地浏览器打开 `http://127.0.0.1:8001/admin`；
  2. **对外开放监听**：`RETROSIN_HOST=0.0.0.0 ./start.sh --background`（或 `./start.sh --host=0.0.0.0 --background`），再访问 `http://服务器IP:8001/admin`（注意防火墙与访问安全，公网请置于 TLS 反向代理后）。
- 服务已在运行时再次执行 `./start.sh` 不会重复启动，会直接打开管理后台（后台模式静默退出）。
- 卸载 / 清空重装：`./scripts/uninstall.sh`（见第 4 节）。

### 2.2 Docker 部署（容器镜像）

GitHub Actions 自动构建 CPU 镜像并**同时发布到 GitHub Container Registry 与 Docker Hub**（[`.github/workflows/docker.yml`](.github/workflows/docker.yml)，双库匿名可拉）：

| 仓库 | 镜像 |
| --- | --- |
| Docker Hub | `docker.io/qirly/retrosyn-infer:latest`（`main`）/ `:vX.Y.Z`（tag）/ `:sha-<短提交>` |
| GitHub Container Registry | `ghcr.io/yijiu2025/retrosyn-infer:latest`（同上标签） |

仓库根目录提供 `Dockerfile` 与 `docker-compose.yml`，完整说明（环境变量、离线权重、远程访问、本地构建、故障排查）见 [`docs/DOCKER.md`](docs/DOCKER.md)。

```bash
# 方式一：docker run（首次启动自动下载 uspto50k 权重约 272 MB）
docker run -d --name retrosyn-infer -p 8001:8001 \
  -v retrosyn-models:/app/models -v retrosyn-data:/app/data \
  --restart unless-stopped \
  docker.io/qirly/retrosyn-infer:latest   # 也可 ghcr.io/yijiu2025/retrosyn-infer:latest

# 方式二：仓库根目录 docker compose
docker compose pull && docker compose up -d

# 方式三：本地构建（不依赖 ghcr）
docker build -t retrosyn-infer:local .
```

- 容器内自动识别环境：**前台运行（日志直出 `docker logs`）、监听 `0.0.0.0`、不弹浏览器、不创建托盘图标**；`--background` / `--tray` 自动忽略。
- 持久化：挂载 `/app/models`（模型权重）与 `/app/data`（管理密码、API Key、设置、日志）；首次启动按 `RETROSIN_AUTO_DOWNLOAD_MODELS` 自动下载模型，设为 `none` 可关闭并在后台「安装模型」页处理。
- 镜像为 `linux/amd64` CPU 版，已预装全部依赖；宿主机浏览器访问 `http://127.0.0.1:8001/admin`。
- 看进度 / 日志：`docker logs -f retrosyn-infer`（模型下载进度与启动日志直出）；`--restart unless-stopped`（compose 已默认）让容器在退出或宿主机重启后自动拉起。
- 不构建镜像时，也可把源码挂载进任意 Linux 容器执行 `./start.sh --install=direct --mode=cpu --auto`，容器检测会自动选择直接安装 + 前台运行（见 `docs/DOCKER.md` 第 8 节）。

---

## 3. 首次安装（Windows）

**第 1 步：双击 `start.bat`**（或右键「以管理员身份运行」，普通权限即可）。

终端窗口会打印：

```
[RetroSyn] 未找到便携 Python，正在打开安装确认页...
[RetroSyn] 请点击页面上的「确定安装」后才会开始下载与安装。
```

并自动用浏览器打开 **`http://127.0.0.1:8001/`** 的**安装确认页**（此阶段不会下载任何东西）。

**第 2 步：在安装确认页确认计划，然后点「确定安装」**

页面会列出：

- 系统信息与 GPU 检测结果（如「检测到 GPU：NVIDIA GeForce RTX 4070 · 显存 12 GB · 驱动 616.92」）
- 安装计划：便携 Python 3.10（约 35 MB）+ 依赖包（CPU 方案约 193 MB，GPU 方案约 2347 MB），以及预计总下载量与镜像
- 选项：
  - **计算模式**：默认 `自动选择（有可用 GPU 时首选 GPU，否则 CPU）`；也可手动选 `GPU 优先（CUDA 12.1，约 2.3GB）` 或 `CPU 模式`
  - **下载镜像**：默认 `自动测速选最快（推荐）`，也可手动选 清华 / 中科大 / 阿里云 / 腾讯云 / PyPI 官方
  - **模型权重目录**：默认留空 = 应用目录内 `models/`；可点「选择目录」弹窗选任意目录（**支持中文路径**）
- 点击页面下方**「确定安装」**按钮才开始下载。

**第 3 步：等待安装完成**

安装页会实时显示进度（已下载/总大小、速度、当前包名）。期间**可以随时终止并清理残留**，也可以直接关掉页面后重新双击 `start.bat`。装好后会自动跳转到管理后台 `http://127.0.0.1:8001/admin`。

> **安装阶段只装运行环境与 Python 依赖，不会自动下载或安装模型权重**。模型权重体积大（单个 0.4~4.9 GB）、需要你决定放哪个磁盘，安装完成后登录管理后台，左侧 **模型 → 安装模型** 页里可对任意模型直接点 **「在线下载」**（自动下载、校验并解压部署到权重目录）或 **「选择 zip 导入」** 离线部署（模型管理页顶部的引导条也能一键跳转过去），装好后到「模型管理」点「加载」即可推理。详见第 5 节。

**第 4 步：后台常驻 + 右下角托盘**

安装完成后 `start.bat` 会启动**后台常驻**模式并立即退出（不保留控制台窗口）：

- 右下角系统托盘出现紫色图标
- **左键单击托盘图标** → 打开管理后台
- 右键菜单：`打开管理后台` / `复制管理地址` / `重启服务` / `退出服务`
- 关掉浏览器或终端窗口**不会**停止服务
- 后台常驻（`pythonw` 无控制台）模式下，网关调用 `nvidia-smi` / 文件选择框 / `pip` 等子进程均带 `CREATE_NO_WINDOW`，**不会弹出黑色 cmd 窗口**（旧版每 5 秒检测 GPU 时闪一次窗口的问题已修复）

**已在运行时再次双击 `start.bat`**：不会重复启动，会直接打开管理后台并提示「服务已在后台运行，已打开管理后台。」

**macOS / Linux 的后台运行与卸载**

```bash
./start.sh --tray         # 后台常驻 + macOS 顶部菜单栏图标（不占终端，可关闭终端；Linux 未适配托盘则纯后台）
./start.sh --background   # 纯后台常驻，无托盘/菜单栏图标
./start.sh --tray --no-open  # 后台常驻且不自动打开浏览器
./scripts/uninstall.sh    # 停止服务并卸载运行环境（runtime/、data/），保留 models/ 权重
./scripts/uninstall.sh --yes --with-models   # 连模型权重一起删除
```

> macOS 没有 Windows 那种「右下角托盘」，对应的位置是**屏幕右上角菜单栏**：点击 RetroSyn 紫色图标弹出「打开管理后台 / 复制管理地址 / 重启服务 / 退出服务」。日志在 `data/launcher.log` 与 `data/gateway.log`。

> 安装日志：`data/bootstrap/install.log`（安装器）与 `data/bootstrap/bootstrap-py.log`（依赖安装）。失败时 `start.bat` 会直接打印 `bootstrap-py.log` 末尾 12 行。

> 若 `start.bat` 窗口闪退/无反应，请先看 `data/bootstrap/install.log`；也可在终端里直接运行 `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\bootstrap.ps1` 观察输出。

---

## 4. 首次安装（Linux / macOS）

> 全新安装 / 手动验证的逐步指引见 [`docs/LINUX-MACOS-INSTALL.md`](docs/LINUX-MACOS-INSTALL.md)（三种安装方式、安装后验证、清空重来）。

```bash
chmod +x start.sh scripts/*.sh
./start.sh
```

- 没有便携 Python 时会**自动自举**便携 Python 3.10 到 `runtime/`（多源测速：npmmirror 优先，失败自动回退 GitHub / ghproxy；需要 `curl` 或 `wget`）。
  - 自举时优先用系统 `python3` / `python`（**要求 ≥ 3.7**；Anolis/CentOS 7 等自带的 Python 3.6 不支持 `from __future__ import annotations`，会自动忽略并继续下载便携 Python）。
  - 自举包布局自动识别：`bin/python3` 存在时整目录作为 `runtime/`（python-build-standalone 安装版），`extract/python/` 存在时取内层目录，避免 `runtime/python` 被误建为目录导致 `Is a directory`。
- **Linux 首次安装**：`bootstrap.py` 的 PyTorch 快速锁定会识别 `manylinux` 轮子（不再误跳过），安装 pip 依赖带 `--retries 5 --timeout 60`；torch 优先多线程分片下载到 `data/bootstrap/wheels/` 再 `--no-index --find-links` 离线安装，失败才回退 pip 直连。
- **安装期间不要关闭安装确认页**：安装页会轮询 `/api/status` 当作心跳；脚本化/后台安装（无浏览器）时请保持页面打开或定时 `curl http://127.0.0.1:8001/api/status`，否则超过 `PAGE_ALIVE_TIMEOUT` 会被判定「用户关闭安装页面」而自动取消。
- **zip 解压后的可执行位**：`build-portable.py` 生成的 zip 保留了 `*.sh` 的 unix 可执行位（`0o100755`），macOS/Linux 解压后可直接 `./start.sh`，不会 `Permission denied`。
- 无桌面环境（服务器 / SSH / 容器）**不会**尝试拉浏览器，只打印安装确认页地址：`http://127.0.0.1:8001/`
- 安装确认页的操作与 Windows 完全一致（点「确定安装」后才下载）。

**安装方式选择（Linux / macOS，推荐先看这里）**

检测到运行环境尚未安装（或依赖不完整）时，**Linux / macOS 交互终端会先让你选安装方式**（有桌面默认 2 网页安装页；无桌面/SSH/容器默认 1 直接安装，10 秒不输入按默认值）；选了「直接安装」后还会接着问 **PyTorch 版本：1 自动 / 2 GPU 版 / 3 CPU 版**（10 秒不输入默认 1 自动）。也可以用参数一步指定，不必等网页确认：

| 序号 | 方式 | 启动命令 | 特点 / 适合场景 |
|---|---|---|---|
| 1 | 直接安装（终端前台） | `./start.sh --install=direct` 或 `./start.sh --direct` | 无需浏览器；进度、当前步骤、当前下载文件（已下载/共多少 MB）实时打印到终端；装完自动继续拉起服务；随后询问 PyTorch 版本（自动 / GPU / CPU） |
| 2 | 网页安装页（桌面环境默认） | `./start.sh --install=web` | 有桌面环境时自动打开确认页，点「确定安装」后开始；页面里可选 CPU/GPU 与模型目录；无桌面/SSH 时只打印直达链接，推荐改用方式 1 |
| 3 | 进管理后台（跳过完整安装） | `./start.sh --install=skip` | 先只装最小网关依赖（约 60MB，1 分钟左右），进管理后台后在「设置 → 运行环境」一键补装 PyTorch 与模型依赖 |

- PyTorch 版本参数（直接安装 / 网页安装都可用）：
  ```bash
  ./start.sh --install=direct --mode=auto   # 自动（默认）：检测到可用 NVIDIA GPU 装 GPU 版，否则 CPU 版
  ./start.sh --install=direct --mode=gpu    # 强制 GPU 版（CUDA 12.1，约 2.3GB）；本机不可用时自动回退 CPU 版并继续安装
  ./start.sh --install=direct --mode=cpu    # 强制 CPU 版（约 143MB）
  ```
  说明：**macOS 或 Linux 无可用 NVIDIA GPU 时选了 GPU 版不会报错中断**——安装器先打印原因，再自动回退 CPU 版并继续安装（macOS 没有 NVIDIA CUDA 驱动；Linux 无显卡/无驱动/CUDA < 12.1 同理）；装完后如果仍检测不到 CUDA 也会自动按 CPU 模式运行。管理后台切「GPU 版」时同样会先检查并给出明确提示，不会把环境改坏。
- 全自动 / 无人值守（脚本、CI、新机器开箱）：
  ```bash
  # 终端直接装完（最省事，Linux 服务器/SSH 推荐）；不带 --mode 时等同 --mode=auto（有 GPU 就装 GPU 版）
  ./start.sh --install=direct --mode=auto --mirror=tsinghua --models-dir=/data/retrosyn/models
  # 或网页安装页：--auto 表示不等页面点击「确定安装」，启动即自动开始（无浏览器环境同样生效）
  ./start.sh --install=web --auto --mode=auto --mirror=tsinghua
  ```
- `--auto` / `--install=*` / `--mode` / `--mirror` / `--models-dir` 现在都会真正传给 `scripts/bootstrap.py`（此前参数在 `start.sh` 解析后被丢弃、`install_url()` 是死代码，已修复）。
- 安装方式只在「需要安装」时询问/生效；已装好后再次运行 `./start.sh` 直接进入服务，不会重复询问。
- 直接安装模式不需要页面心跳（不走 `PAGE_ALIVE_TIMEOUT` 看门狗），关掉终端 SSH 也不会被误判为「安装页面已关闭」；若确实中断，重新执行同一命令会续装（已下载的 wheel 与便携 Python 会复用）。

**全自动安装已自动兜底的问题（新用户无需手工处理）**

- **macOS**：`start.sh` 兼容自带 bash 3.2（`${PORT}` 变量转义，不再 `unbound variable`）；`torch==2.2.2` / `torchvision==0.17.2` 走 PyPI 镜像（macOS 没有 `+cpu` 轮子）；自动附加 `cryptography==44.0.2`（避免 x86_64 回退源码构建、无 Rust 时卡死）；PyG 扩展取 `data.pyg.org/whl/torch-2.2.0+cpu` 里的 `macosx_11_0_x86_64` 轮子。
- **Linux**：`install_url()` 正常打印带 `models_dir / mode / mirror / auto=1` 的直达链接；`--auto` 直接开始安装（不再干等浏览器打开页面）；识别 `manylinux` 轮子；torch 多线程分片下载到 `data/bootstrap/wheels/` 后 `--no-index --find-links` 离线安装，失败自动回退 pip 直连。
- **通用**：模型 worker 加载失败会自动回收子进程并清 pid（不再残留占用 `8111` 端口）；任何一步失败都会把原因写入 `data/bootstrap/install.log`、`data/bootstrap/bootstrap-py.error` 并在终端/页面给出明确提示。

**macOS 运行须知（2026-12 实测通过）**

- **bash 3.2 兼容**：`start.sh` 里 `$PORT（`、`$rc）` 这类「变量紧跟全角字符」在 macOS 自带 bash 3.2 + `set -u` 下会被当成变量名的一部分，报 `PORT（: unbound variable` 直接退出；统一写成 `${PORT}` 即可。
- **PyTorch 轮子**：macOS 没有 `+cpu` 本地版本号的 torch 轮子，pytorch 的 CPU/CUDA 索引也不提供 macosx 轮子；安装器在 macOS 上改走 PyPI 镜像装 `torch==2.2.2` / `torchvision==0.17.2`。
- **cryptography 固定 `44.0.2`**：`51.x` 只发布 arm64 轮子，x86_64 会回退源码构建（需要 Rust，便携 Python 里没有）而卡在 `Preparing metadata`；安装器在 macOS 自动附加 `cryptography==44.0.2`（带 `macosx_10_9_universal2` 轮子）。
- **PyG 扩展**：`torch_scatter / torch_sparse / torch_cluster` 取 `data.pyg.org/whl/torch-2.2.0+cpu` 里现成的 `macosx_11_0_x86_64` 轮子。
- **GPU 检测按平台提示**：macOS 不支持 NVIDIA CUDA，即使机器插着 NVIDIA 显卡（`system_profiler` 能看到型号），检测结果也会明确提示「检测到 NVIDIA GeForce RTX 4070，但 macOS 不支持 NVIDIA CUDA……将安装 macOS 版 PyTorch（Apple 芯片可用时自动启用 MPS 加速，否则 CPU 运行）；如需 NVIDIA GPU 加速请在 Linux 或 Windows 上运行」，菜单里 GPU 版标注「仅 Windows / Linux 可用（选此项会自动改为 CPU 版并继续安装，不会失败）」；Linux 则检测 `nvidia-smi`（含 `/usr/bin`、`/usr/local/nvidia/bin` 等兜底路径），有显卡但缺驱动会提示「检测到 NVIDIA 显卡但未找到 nvidia-smi：驱动未安装或不在 PATH」，无显卡提示「未检测到 NVIDIA 显卡与 nvidia-smi」；Windows 兜底 `System32` 与 `NVIDIA Corporation\NVSMI` 路径。
- **选了 GPU 版但本机不支持时的自动处理**：直接安装（`--install=direct --mode=gpu` / 菜单选 2）→ 打印不可用原因并**自动回退 CPU 版继续安装**，不会中断；网页安装页选 GPU 版 → `build_plan` 自动改为 CPU 计划；后台补装 `--repair --mode gpu` → 同样回退 CPU；后台「切换 GPU 版」按钮在 macOS / 无 NVIDIA 显卡时直接禁用并给出原因，不会卸载当前可用的 CPU 版；若 Linux 有 GPU 但下载/安装 CUDA 轮子失败 → `install_deps` 捕获异常自动改装 CPU 版；若装完 `torch.cuda.is_available()` 仍为 False → 环境仍可正常运行（CUDA 轮子在无 CUDA 时走 CPU），界面/日志标明按 CPU 模式运行。
- **Apple 芯片 MPS 加速（自动尝试 + 失败自动回退 CPU）**：macOS 版 PyTorch 自带 MPS 后端。模型加载时自动选择设备（优先级：CUDA → MPS → CPU），**仅在真正的 Apple 芯片 Mac**（含 Rosetta 下的 x86_64 运行时，通过 `hw.optional.arm64` / `sysctl.proc_translated` 判断）且 `torch.backends.mps.is_available()` 为真时自动启用 MPS；Intel Mac / 黑苹果默认不自动启用（`torch.backends.mps` 可能不可用或驱动不稳定）。启用后先做一次极小自检推理，遇到不支持算子或异常会自动切回 CPU 重新加载并继续服务（运行期异常也会自动回退 CPU 重试一次），worker 日志会打印 `推理设备：mps` 或 `推理设备：cpu`；可用环境变量强制：`RETROSIN_DEVICE=cpu` 固定 CPU、`RETROSIN_DEVICE=mps` 强制尝试 MPS、`RETROSIN_DEVICE=auto`（默认）。本机为 Intel/黑苹果环境：MPS 虽报可用，但推理会触发驱动层崩溃，因此该环境默认不启用 MPS（CPU 模式已实测正常，阿司匹林 top-1 `CC(=O)Cl.O=C(O)c1ccccc1O`，p≈0.975）；Apple Silicon 真机未在本机实测，若个别算子不兼容会自动回退 CPU，也可用 `RETROSIN_DEVICE=cpu` 固定 CPU。
- **后台运行与菜单栏图标（不必一直开终端）**：`./start.sh` 会根据设备自动选择（macOS 桌面 → `--tray` 菜单栏 + 后台；Linux 桌面 → `--background` + 浏览器；Linux 服务器/SSH → `--background --no-open` 只打印地址），也可显式指定（详见 2.1 节表格）。`--tray` 在 macOS 会在屏幕右上角菜单栏出现 RetroSyn 图标（打开管理后台 / 复制管理地址 / 重启服务 / 退出服务）；`--background` 纯后台无图标；`--foreground` 强制前台。实现上 macOS 的 Cocoa 菜单栏必须在主线程，所以由 `--tray-host` 宿主进程显示菜单栏图标、网关运行在 `--background` 子进程里（结构同 Windows 托盘宿主）；设置页「重启生效」或自更新时子进程以退出码 42 退出，宿主会自动重新拉起服务。Linux 暂未适配托盘图标（`--tray` 会自动转为纯后台并提示）。
- **Linux 服务器 / 远程访问**：无桌面 / SSH / 容器环境不会自动打开浏览器，只打印 `http://127.0.0.1:8001/admin` 与远程访问指引；默认只监听 `127.0.0.1`，远程用 SSH 隧道（`ssh -L 8001:127.0.0.1:8001 用户@服务器IP`）或 `./start.sh --host=0.0.0.0 --background`（等同 `RETROSIN_HOST=0.0.0.0`）。后台服务用 `kill $(cat data/launcher.pid)` 停止，日志 `data/launcher.log`、`data/gateway.log`。
- **卸载**：在项目目录执行 `./scripts/uninstall.sh`（交互确认；删除 `runtime/` 与 `data/`，保留 `models/` 权重；加 `--with-models` 连权重一起删，`--yes` 跳过确认）。也可以手动执行 `pkill -f "$PWD/runtime/"` 后 `rm -rf runtime data`。
- **正版 macOS 兼容性（真机也能跑）**：
  - 正版 Intel Mac（x86_64）：与本机流程一致，CPU 版开箱可用（任何 Mac 都没有 NVIDIA CUDA 驱动，GPU 版不适用；MPS 默认不自动启用）。
  - 正版 Apple Silicon Mac（arm64）：`torch_scatter / torch_sparse / torch_cluster` 在 `data.pyg.org` 只有 `macosx_11_0_x86_64` 预编译轮子、没有 arm64 轮子（源码编译要装 Xcode 工具链）；安装器现在会**自动改用 x86_64 便携 Python + Rosetta 2**（需先执行一次 `softwareupdate --install-rosetta --agree-to-license`），CPU 推理可用，只是经过 Rosetta 会慢一些；MPS 可用时自动尝试加速（失败自动回退 CPU）；`start.sh` 的无 Python 自举也已修正为下载 macOS 对应架构的便携 Python（此前会误下 Linux 版）。
- 实测链路：便携 Python 3.10.15 → 补装完整环境（`torch=2.2.2`，CPU）→ 加载 `uspto50k` 权重（约 11s；首次重建规则缓存约 38s）→ `POST /admin/api/debug/run` 预测阿司匹林 `CC(=O)Oc1ccccc1C(=O)O`，top-1 `CC(=O)Cl.O=C(O)c1ccccc1O`（p≈0.975），单次 CPU 约 3.5~7s。

**运行环境安装 / 修复：入口与可见细节**

- **环境不完整时模型卡片的跳转入口**：模型管理页卡片会标 `环境缺失`（与内存/显存不足的 `资源不足` 区分），并在失败信息下方给出 **「前往修复运行环境」**、操作列给出 **「修复环境」** 按钮，点击直达「系统设置 → 运行环境」修复页（`data-nav="settings" data-settings-tab="env"`）；加载被拦时接口返回 `503 ENV_NOT_READY`，文案指明「前往『系统设置 → 运行环境』」或重新双击 `start.bat` / `start.sh`。
- **安装过程可见**：「系统设置 → 运行环境」点「补装运行环境 / 校验并修复环境」后，页面实时显示百分比、当前步骤（下载便携 Python → 解压 → 安装 PyTorch → 安装依赖 → 校验）、当前下载的包与 `已下载 x MB / 共 y MB`，以及滚动日志。
- **命令行 / 无浏览器时直接看磁盘**：
  - `data/bootstrap/repair-status.json`：`status / percent / step / detail / error`（与 `GET /admin/api/environment/install` 同源）
  - `data/bootstrap/install.log`：逐行安装日志（镜像测速、每个包的下载、pip 输出末尾与诊断命令；失败原因同时写入 `repair-status.json` 的 `error`）
  - 首次安装（安装确认页）对应 `data/bootstrap/install.log` 与 `GET http://127.0.0.1:8001/api/status`
- **失败不留残留**：worker 加载失败（如 import 报错）后会被回收子进程并清掉 pid，不会继续占着 `8111` 端口导致下一次加载报 `address already in use`。

**固定模型目录 & 链接直达安装（Linux 常用）**

```bash
# 方式一：命令行参数（Linux 默认会把应用目录下的 models/ 固定为模型目录）
./start.sh --models-dir=/data/retrosyn/models --mode=auto --mirror=tsinghua --auto

# 方式二：直接打开带参数的链接
#   http://127.0.0.1:8001/?models_dir=/data/retrosyn/models&fixed_dir=1&auto=1
```

- `--models-dir`：固定模型权重目录（留给后续安装与后台设置）
- `--mode=auto|gpu|cpu`：`auto` 按本机配置自动选择（支持 GPU 时首选 GPU，否则 CPU）/ 强制 GPU 版 / 强制 CPU 版
- `--mirror=auto|tsinghua|ustc|aliyun|tencent|pypi`：下载镜像
- `--auto`（或链接里 `auto=1`）：不用在页面点「确定安装」，安装器启动后直接开始安装（无浏览器也生效）
- `--install=direct|web|skip`（别名 `--direct`、`--skip-install`）：安装方式，见本节上方「安装方式选择」；不传时 Linux 交互终端会提示选择、其他情况默认 `web`
- 装好后自动按环境选择运行方式（`./start.sh` 默认：macOS 桌面 → 菜单栏后台；Linux 桌面 → 后台并开浏览器；Linux 服务器/SSH → 后台且不弹浏览器，只打印地址）；可显式 `--tray` / `--background` / `--foreground` / `--host=0.0.0.0`，详见 2.1 节；Linux 服务器远程访问用 SSH 隧道或 `--host=0.0.0.0`（可用 systemd / tmux / screen 托管）

服务重启以应用新配置时启动器以退出码 42 退出并被 `start.sh` 的循环自动重新拉起，无需手工干预。

**关于安装日志里的 `.exe`（Linux / macOS 对照）**

pip 装带 `console_scripts` 入口的包时，Windows 会在 `runtime\Scripts\` 生成 `isympy.exe`、`f2py.exe`、`torchrun.exe`、`uvicorn.exe`、`lightning.exe`、`fabric.exe` 等启动器；
Linux / macOS 下功能完全等价，只是生成在 `runtime/bin/` 下、**同名无扩展名、首行带 shebang 的可执行脚本**。
这些只是命令行便捷包装，服务本身用 `python -m app.launcher` 启动、不依赖它们，`bootstrap.py` 也已把 `Scripts`/`bin` 注入子进程 PATH 并静默 `not on PATH` 警告，两端日志都不会再刷这类提示。

---

## 5. 放入模型权重

**权重不随仓库分发**（体积 10 GB 级别）。放入前请先看这一节，否则「模型管理」里所有模型都会显示「未安装」。

### 5.1 模型清单

| 模型 key | 目录名（解压后） | 压缩包大小 | 解压后大小 | 说明 |
| --- | --- | --- | --- | --- |
| `uspto50k` | `retrochimera_uspto50k` | 272 MB | 408 MB | 默认 · 轻量基准，启动最快（约 20 秒） |
| `pistachio` | `retrochimera_pistachio` | 4019 MB | 4.4 GB | 主推 · 性能最强，规则缓存命中后约 100 秒 |
| `uspto_full` | `retrochimera_uspto_full` | 4394 MB | 4.9 GB | 中等 · 规则库 22.8 万条，缓存命中后约 2 分钟 |
| `forward_pistachio` | `forwardchimera_denovo_pistachio` | 797 MB | 875 MB | 独立正向模型（可行性过滤 / 路线评分） |

默认权重目录是应用目录下的 `models/`；你已在安装页或后台「安装模型 · 模型权重目录」改过的话以那里为准。**支持含中文的路径**（服务会自动建 ASCII 别名，不复制权重）。每个模型目录内的布局是最外层直接放模型文件（`models.json` + `template_localization/` + `smiles_transformer/`，正向模型是 `combined.ckpt` + `vocab.txt`）。

### 5.2 方式一：浏览器下载 zip + 一键导入（推荐，最稳）

模型权重托管在 Microsoft 的 figshare 上（MIT 许可，作者 Krzysztof Maziarz / Microsoft Research）。
**下载域名**：`ndownloader.figshare.com`（官方 CDN，支持断点续传）；
`figshare.com/ndownloader/files/<id>` 网页入口偶尔返回 `HTTP 202` 空响应，脚本会自动绕开它。
**地区网络限制**：figshare 会按来源 IP 直接返回 `HTTP 403`（直连被拒、走代理通常可下）。脚本**只使用你手动开启/指定的代理**
（`--proxy` / `RETROSIN_MODEL_PROXY` → `HTTP(S)_PROXY` 环境变量 → Windows 系统代理开启时的设置），
**不会自动探测本机代理软件**（代理软件在后台运行但系统代理关闭时，不会被使用）；没有可用代理就直接连 figshare，
被 403 后自动回退到 ModelScope 国内直连备选（见下）。也可手动指定：`--proxy http://127.0.0.1:7897` 或环境变量 `RETROSIN_MODEL_PROXY`。

用浏览器直接打开下面的地址即可下载（四个链接均已实测可下）：

| 模型 | 官方下载地址 | 压缩包 MD5 |
| --- | --- | --- |
| `uspto50k` | https://ndownloader.figshare.com/files/59511926 | `f85766b7b2b8693213b429bfb7b20dd6` |
| `pistachio` | https://ndownloader.figshare.com/files/59468882 | `50406d29b96b165a68fef73fa31448e3` |
| `uspto_full` | https://ndownloader.figshare.com/files/59494598 | `47d9f2e3be297d32ce50eb3b7e61c868` |
| `forward_pistachio` | https://ndownloader.figshare.com/files/66654872 | `0eba4b70c9594fde311cd80e80d7b0af` |

> 正向模型（`forward_pistachio`）在上游只有这个 figshare 文件链接、没有独立文章页，
> 所以上游文档里只有裸文件链接、没有对应的文章页；用上表这个 `ndownloader.figshare.com` 地址即可直接下。
> 三个逆向模型对应的 figshare 文章页分别是
> [Pistachio](https://figshare.com/articles/software/RetroChimera_Pistachio_/30591107)、
> [USPTO-50K](https://figshare.com/articles/software/RetroChimera_USPTO-50K_/30601718)、
> [USPTO-FULL](https://figshare.com/articles/software/RetroChimera_USPTO-FULL_/30597563)。

> **国内直连备选（ModelScope）**：官方 figshare 全部被 `HTTP 403` 拒绝且本机没有可用代理时，`uspto50k`、`pistachio`、`uspto_full`、`forward_pistachio`
> 都会自动改走 ModelScope 上的镜像（作者 qirly2025，与官方 zip 同 MD5/同大小）：
> - `uspto50k`：`https://www.modelscope.cn/models/qirly2025/uspto50k`（文件直链 `.../qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip`，直连实测约 10~11 MB/s，约 25 秒下完）
> - `pistachio`：`https://www.modelscope.cn/models/qirly2025/pistachio`（文件直链 `.../qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip`，4.21 GB，直连支持 Range 断点续传）
> - `uspto_full`：`https://www.modelscope.cn/models/qirly2025/uspto_full`（文件直链 `.../qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip`，4.61 GB，直连实测约 10.5 MB/s）
> - `forward_pistachio`：`https://www.modelscope.cn/models/qirly2025/denovo_pistachio`（文件直链 `.../qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip`，835 MB，直连实测约 10.5 MB/s）
>
> 四个模型现在都已配置国内备选。以后新增模型时，在 `scripts/download_model.py` 的
> `MODELS[key]["modelscope"]` 填文件直链即可自动启用同样的「官方优先、不可用再用国内备选」逻辑。

**方式一（推荐，不熟命令行）：在管理后台直接下载并部署模型**

打开管理后台 → 左侧 **模型 → 安装模型**（独立一级入口，未安装模型数会显示在菜单角标上）。这一页就是**模型权重的唯一安装入口**，模型无需命令行即可在此直接下载、校验并部署到权重目录：

- **模型权重目录**：页面顶部可查看/修改当前生效目录（输入框或「选择目录」），保存后若提示需重启，点「立即重启服务」即可（约 2~3 秒恢复）；下载与 zip 导入的新模型都会部署到这里（每个模型一个子目录）。
- **在线下载并部署**（推荐）：点对应模型的「在线下载」即可自动完成下载 → MD5 校验 → 解压 → 原子替换部署到权重目录。自动探测 figshare 官方源（可设 `RETROSIN_MODEL_MIRROR` 走镜像），官方源不可用时回退 ModelScope 国内备选；网络出口只使用你**手动开启/指定**的代理（`--proxy` / `RETROSIN_MODEL_PROXY` → 环境变量代理 → Windows 系统代理开启时的设置 → 直连；不会自动探测本机代理软件端口）；6 线程分片、断点续传、临时目录解压后原子替换；进度、速度、日志实时刷新，可随时「取消下载」（已下载分片保留在 `data/bootstrap/models_dl`，下次自动续传）。进度里会显示当前出口（如 `经 http://127.0.0.1:7897`，直连时显示「直连」或不显示）；已安装的模型按钮变为「重新下载」。
- **选择 zip 导入（离线部署）**：点对应模型的「选择 zip 导入」→ **直接弹出本机原生文件选择框**选 `.zip` 文件 → 先做只读预检并**展示校验信息**（逐项「通过 / 未通过」清单：路径、压缩包结构、内容结构、磁盘余量、官方 MD5，失败时列出问题），此时**不会自动导入** → 确认无误后点「**上传**」才开始导入（覆盖已安装模型时先弹二次确认窗「覆盖已安装模型」→「覆盖重装」，取消即中止；校验已过期会自动重新校验）。弹窗只显示**校验信息与模型安装路径**，先解压到临时目录校验权重齐全再原子替换，失败/取消不会破坏已有模型。
- 装好后列表自动刷新为「已安装」（即部署完成），可点该行的「去模型管理加载」跳转（或左侧「模型管理」点卡片上的**「加载」**）；模型管理页顶部也有「前往安装模型」按钮可随时回到本页。

> 说明：zip 导入**始终严格校验官方 MD5**（与 `scripts/download_model.py` 中登记的官方 zip MD5 比对，不一致直接拒绝并提示重新下载；没有关闭开关），并校验 zip 合法性与解压后的所有权重文件是否齐全；支持 zip 外层多一层顶层目录（自动剥掉）；仅接受本机磁盘路径（不经浏览器上传大文件）；覆盖已安装模型必须经二次确认（接口需显式 `force: true`）。

**命令行方式（等价）**：

下载好 zip 后，在**应用目录**执行：

```bash
python scripts/download_model.py --model uspto50k --from-zip "D:/下载/retrochimera_uspto50k.zip"
```

> 说明：本 README 里所有 `python scripts/...` 命令都指「应用目录下的便携 Python」。
> 装好环境后请用 `runtime\python.exe`（Windows）或 `runtime/bin/python`（Linux/macOS）执行；
> 没装环境时用系统自带的 `python` / `python3` 也可以（这几个脚本是纯标准库）。

脚本会自动解压到 `<模型目录>/retrochimera_uspto50k/`，自动剥掉多余的顶层目录，并校验是否找到权重文件。

### 5.3 方式二：命令行直接下载（自动选源）

```bash
python scripts/download_model.py --list                 # 看清单与各模型安装状态
python scripts/download_model.py --model uspto50k       # 下载 + MD5 校验 + 解压（6 线程分片，断点续传）
python scripts/download_model.py --model all            # 四个模型全下（约 9.4 GB 压缩包）
python scripts/download_model.py --model all --check    # 只检查是否已安装
python scripts/download_model.py --urls                 # 打印每个模型的候选下载地址（含自建镜像）与可用网络出口
python scripts/download_model.py --model uspto50k --proxy http://127.0.0.1:7897   # 手动指定代理
python scripts/download_model.py --model uspto50k --no-proxy                     # 强制直连
```

常用参数：`--threads 6` 线程数、`--models-dir D:/models` 指定目录、`--keep-zip` 保留压缩包、`--force` 重新下载、`--no-checksum` 跳过 MD5、`--url <地址>` 指定源、`--proxy <代理>` / `--no-proxy` 指定网络出口。

- **自动选源**：脚本按 `ndownloader.figshare.com` → `api.figshare.com/v2/file/download` → `figshare.com/ndownloader` 依次探测；
  第一个能用的就用。官方源全部不可用时，如该模型配置了国内备选（`uspto50k` / `pistachio` / `uspto_full` / `forward_pistachio` 均已内置 ModelScope 地址，见下表），
  会自动改用 ModelScope 直连下载（并同样做 MD5 校验）。下载前会打印实际使用的 `[代理]` 出口与 `[来源]`。
- **国内备选（ModelScope，可选）**：四个模型均已配置（作者 qirly2025，zip 与官方同 MD5/同大小）：
  - `uspto50k`：`https://www.modelscope.cn/models/qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip`（直连实测约 10~11 MB/s）
  - `pistachio`：`https://www.modelscope.cn/models/qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip`（4.21 GB，支持 Range 断点续传）
  - `uspto_full`：`https://www.modelscope.cn/models/qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip`（4.61 GB，直连实测约 10.5 MB/s）
  - `forward_pistachio`：`https://www.modelscope.cn/models/qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip`（835 MB，直连实测约 10.5 MB/s）
  其它模型上传到 ModelScope 后，在 `scripts/download_model.py` 的 `MODELS[key]["modelscope"]` 填入
  `https://www.modelscope.cn/models/<用户>/<仓库>/resolve/master/<文件名>.zip` 即可（多个用 `;` 分隔）。
- **自动选出口**：`--proxy` / `RETROSIN_MODEL_PROXY` → `HTTP(S)_PROXY` 环境变量 → Windows 系统代理（**仅当系统代理开启时**；关闭时即使注册表留着代理地址也不用）→ 直连。**不会自动探测本机代理软件端口**。
  每个候选都用一次 `Range: bytes=0-0` 探测 figshare，能拿到 `206/200` 才采用；没有可用代理则直连，直连被 `403` 时回退到 ModelScope 国内备选（见 5.2 备注）。
- 分片保留在 `data/bootstrap/models_dl/*.parts`，中断后重新执行同一命令自动续传。
- 如果三个官方源都不可用（部分地区网络 / 没有手动开启代理），脚本会给出提示：手动打开系统代理或设置代理（`--proxy` 或 `RETROSIN_MODEL_PROXY`）、改用 5.2 的浏览器下载 + `--from-zip`、或使用自建镜像（见下）；四个模型同时也都有 ModelScope 国内直连备选。

### 5.4 自建镜像 / 分发给其他用户（重要）

如果你要把模型分发给自己的用户（或内网/离线环境），有两种做法：

**做法 A：托管 zip + 镜像地址（推荐，分发给多人）**

把官方 zip 原样放到你能提供下载的地方（对象存储 / Nginx / 内网文件服务器 / 群晖等），
让用户设置镜像模板后直接走 `download_model.py`（保留 MD5 校验，支持断点续传）：

```bash
# 环境变量方式（适合批量部署脚本）
RETROSIN_MODEL_MIRROR="https://pub-xxxx.r2.dev/retrosyn/{name}" python scripts/download_model.py --model uspto50k

# Windows PowerShell
$env:RETROSIN_MODEL_MIRROR="http://192.168.1.10/retrosyn/{name}"; python scripts/download_model.py --model all
```

模板占位符：`{key}`（如 `uspto50k`）、`{fid}`（figshare 文件 id）、`{name}`（如 `retrochimera_uspto50k.zip`）。
多个镜像用 `;` 分隔（按序探测）。脚本仍会做 **MD5 校验**，大小/哈希不符直接报错，不会留下半成品。

**做法 B：直接把 zip 给用户（单机/离线）**

把 `retrochimera_uspto50k.zip` 等文件通过任意方式传给用户（U 盘 / 网盘 / 企业微信），
用户放到本地后一条命令导入：

```bash
python scripts/download_model.py --model uspto50k --from-zip "D:/下载/retrochimera_uspto50k.zip"
```

**做镜像前请确认许可**：RetroChimera 权重为 **MIT** 许可，允许再分发（请保留原始出处与许可证说明）。

### 5.5 放好后怎么生效

在管理后台「安装模型」页直接「在线下载」或「选择 zip 导入」成功后，模型已部署到权重目录；不需要重启网关。到「模型管理」点卡片上的**「加载」**按钮即可（模型管理页每 30 秒刷新一次安装与加载状态，也可直接刷新页面）。

未安装时，模型卡片会直接显示提示：

> 未找到权重目录：请前往左侧「安装模型」页点「在线下载」直接下载并部署（或选择 zip 压缩包导入，自动解压到 `retrochimera_uspto50k` 并校验 MD5，无需命令行）；装好后回到本页刷新即可加载。

---

## 6. 打开管理后台（重要）

打开 **`http://127.0.0.1:8001/admin`**（托盘左键 / 浏览器均可）。

**首次访问会弹出「首次设置管理密码」**

- 密码至少 6 位，需二次确认
- 设置成功后**自动创建一把默认 API Key**（`sk-rs-...`，名称「本地前端接入」），并**只展示这一次** —— 请立即复制保存；也可以在「Key 管理」再新建/轮换
- 会话有效期 7 天；修改密码后旧会话立即失效
- 凭据只走 Header（`X-Admin-Token` 或 `Authorization: Bearer <token>`），管理后台不接受 `?token=` 查询参数

**忘记管理密码**（在模型机本地执行，无需旧密码、不重启网关、不影响 API Key 与用量数据）：

```bash
python scripts/reset-admin-password.py --new-password 新密码
# 或清除密码，下次打开 /admin 重新设置
python scripts/reset-admin-password.py --reset
```

**接入所需的两个信息**

| 项 | 值 |
| --- | --- |
| Base URL | `http://127.0.0.1:8001`（或 `http://<模型机IP>:8001`） |
| API Key | `sk-rs-...`，放 `Authorization: Bearer <key>`（也兼容 `X-API-Key`） |

默认**强制鉴权**（回环 127.0.0.1 也要 Key）；只有管理员在后台显式关闭「强制 API Key」后才放行本机匿名调用。

---

## 7. 调用接口（统一入口 `POST /`）

**所有服务都走同一个接口**：`POST http://127.0.0.1:8001/`，通过 JSON 体的 `action` 参数区分。

先查询本机**已启动、可直接调用**的模型：

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "models/available"}'
```

返回 `assigned_model`（默认指派模型）与 `models`（**当前已启动**的模型 key 列表）。**请求未启动的模型会直接 403 `MODEL_NOT_READY`，不会自动加载**（默认 `lazy_load=false`），所以先看这个列表。

### 7.1 单步逆合成预测

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}'
```

返回信封：`{ok, mode, model, job_id, elapsed_ms, call_ms, queue_ms, load_seconds, result}`，其中 `result.reactions` 为预测反应列表。

### 7.2 多步路线搜索

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "infer", "mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60, "preset": "fast", "stop_on_first_solution": true}'
```

- `preset` 可选：`fast`（默认，等价上游 CLI）/ `balanced` / `broad` / `verified` / `mcts` / `pdvn`
- 常用参数：`max_routes`(默认5) `max_calls`(60) `time_limit`(120s) `max_depth`(3) `max_heavy_atoms`(10) `use_forward_filter`(false) `model`（在已启动模型里指定）

### 7.3 独立正向预测（需先加载 `forward_pistachio`）

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "forward", "reactants": "CC(=O)OC(=O)C.Oc1ccccc1C(=O)O", "top_k": 5}'
```

返回 `result.products: [{smiles, probability}]`；带上 `product` 可做命中校验（返回 `matched` / `score` / `status`）。

### 7.4 路线可行性评分（需 `forward_pistachio`）

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "feasibility", "steps": [{"product": "CC(=O)Oc1ccccc1C(=O)O", "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"]}], "top_k": 5}'
```

### 7.5 其它 action

| action | 说明 |
| --- | --- |
| `infer` / `predict` / `search` / `forward` / `feasibility` | 同步推理（共用同一套参数与信封） |
| `models/available` | 当前已启动、可直接调用的模型、默认指派模型与硬件摘要 |
| `models` | 模型目录 + 实时状态（含 `data[]` OpenAI 风格） |
| `hardware` | 设备 CPU/内存/GPU/磁盘 + 各模型可运行性与推荐排序 |
| `health` | 健康检查（未鉴权只返回最小存活信息） |
| `me` | 当前 Key 归属、今日用量与配额 |
| `jobs` / `job` / `job/cancel` / `job/events` | 异步作业提交、查询、取消与 SSE 进度流 |
| `chem/parse` / `chem/depict` / `chem/descriptors` | 化学工具（与模型无关） |

异步作业示例：

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "jobs", "kind": "search", "params": {"smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}}'
# 然后查状态
curl -X POST http://127.0.0.1:8001/ -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" -d '{"action": "job", "job_id": "<job_id>"}'
```

### 7.6 说明与错误

- **兼容路径**：`/v1/infer`、`/v1/predict`、`/v1/search`、`/v1/forward`、`/v1/jobs`、`/v1/models/available`、`/v1/health` 等仍然存在（行为一致，仅内部兼容保留，不作为对外文档入口）。
- **不支持图片上传**：`multipart/form-data` 直接返回 400 `BAD_CONTENT_TYPE`（OCR 由前端浏览器本地完成）。
- 错误统一返回 `{"ok": false, "error": "人话消息", "message": "...", "detail": "...", "code": "..."}`；常见错误码：
  - `401 UNAUTHORIZED` / `KEY_DISABLED`：缺少或无效 API Key
  - `403 MODEL_NOT_READY`：请求了未启动模型（先在管理后台加载）
  - `503 NO_READY_MODEL` / `INSUFFICIENT_MEMORY` / `NO_GPU`：没有已启动模型，或内存/显存不足被守卫拦截
  - `400 BAD_ACTION` / `BAD_PARAM`：参数不合法

管理后台「接口文档」页提供每个模型可调能力与资源估算、四种模式完整请求参数与返回格式、错误码和可复制示例（实时生成）。

---

## 8. GPU 加速：按需换装

首次安装默认按本机配置自动选择：检测到可用 NVIDIA GPU（驱动 CUDA ≥ 12.1）时**首选 GPU 版 PyTorch**（约 2347 MB），无可用 GPU 时自动安装 **CPU 版 PyTorch**（约 193 MB，装完即可运行）。

> GPU 检测提示按平台区分：Windows / Linux 看 `nvidia-smi` 与驱动 CUDA 版本（Linux 缺驱动但 `lspci` 有 NVIDIA 显卡时会单独提示缺驱动；Windows 还会兜底 `System32` / `NVIDIA Corporation\NVSMI` 路径）；macOS 没有 NVIDIA CUDA 驱动，检测到 NVIDIA 显卡也只会提示「macOS 不支持 NVIDIA CUDA，将安装 macOS 版 PyTorch（Apple 芯片可用时自动启用 MPS 加速，否则 CPU 运行）」，不会误报可用 GPU。
>
> **选错版本 / 本机不支持 GPU 时自动兜底**：无论命令行 `--mode=gpu`、安装页选 GPU 版还是后台补装指定 GPU，macOS 或 Linux 无可用 NVIDIA GPU 时都会明确提示原因并**自动回退 CPU 版继续安装**（不会失败、不会留下半装状态）；Linux 有 GPU 但 CUDA 轮子下载失败也会自动改装 CPU 版；后台「切换 GPU 版」在不可用时直接禁用并提示，不动当前环境。
>
> **Apple 芯片（MPS）**：macOS 版 PyTorch 自带 MPS 后端；在 Apple 芯片 Mac 上模型会自动检测并优先用 MPS 推理（`cuda` → `mps` → `cpu`），加载时先自检、遇到不支持算子或驱动异常自动回退 CPU 并重试，不影响结果；Intel/黑苹果默认不自动启用 MPS；可用 `RETROSIN_DEVICE=cpu|mps|auto` 强制（详见第 4 节）。
也可随时在「系统设置」中换装（不用重装整个环境）：

- 入口：管理后台左侧 **「系统设置」** 页 → 默认标签 **「运行环境」** → 「本机运行环境」卡片
- 按钮文案：**「安装 GPU 版（CUDA 12.1，约 2.3GB）」**（无可用 NVIDIA GPU 时按钮置灰并提示未检测到可用显卡）
- 反向操作：**「卸载 GPU 版并回到 CPU 版」**（释放约 2.3GB 磁盘）

体积对比（下载口径）：

| 方案 | torch + torchvision | 说明 |
| --- | --- | --- |
| CPU 版 | 约 193 MB | 无可用 GPU 时默认；装完即可推理（较慢） |
| GPU 版 | 约 2347 MB | 检测到可用 GPU 时默认首选；需 NVIDIA GPU + 驱动 CUDA ≥ 12.1 |

参考：本机已装 CPU 版后 `runtime/` 目录实测约 **1.97 GB**（其中 torch 约 1.11 GB、scipy 116 MB、numpy 29 MB、rdkit 27 MB）。

换装过程由 `bootstrap.py --switch-torch cpu|gpu` 执行：先卸载现有 torch 系包，再安装目标 torch 与对应的 PyG 预编译扩展，**耗时数分钟**，期间不要关闭服务与安装进程。装完刷新「系统设置 → 运行环境」标签即可看到新变体。

> 首次安装页默认 `自动选择`：检测到可用 NVIDIA GPU 时直接一步装好 GPU 版（CUDA 12.1）；无可用 GPU 时自动装 CPU 版。若 GPU 换装后加载模型仍走 CPU，请确认驱动/显存满足要求（RTX 4070 实测 `template_localization` 权重占约 3.7 GB 显存）。

### 8.1 离线导入 GPU 安装包（不联网）

机器不能联网、已有打包好的 GPU wheel 时，可在管理后台离线安装：

- 入口：**系统设置** → **「运行环境」** 标签 → 「本机运行环境」卡片 → **「导入 GPU 安装包（离线）」**
- 操作：选择本机 GPU 包（`.zip` 或 wheel 所在目录）→ 「开始离线导入」（会二次确认）；面板显示下载/解压/卸载/安装进度与日志，可取消；完成后自动刷新 PyTorch 信息
- 导入前**请先卸载正在运行的模型**（接口会在有模型已加载/加载中时拦截并返回 `409 MODELS_RUNNING`），导入期间不要关闭服务
- 导入过程中**完全离线**：`pip` 使用 `--no-index --only-binary=:all: --find-links <wheel 目录>`，不访问任何索引

**GPU 安装包要求**（仅支持本节点运行时 **cp310 · win_amd64**，即 Windows 64 位 + Python 3.10）：

| 包 | 必需 | 文件名示例 |
| --- | --- | --- |
| torch | 必需 | `torch-2.2.2+cu121-cp310-cp310-win_amd64.whl` |
| torchvision | 必需 | `torchvision-0.17.2+cu121-cp310-cp310-win_amd64.whl` |
| torch_scatter | 可选（推荐三件套齐全） | `torch_scatter-2.1.2+pt22cu121-cp310-cp310-win_amd64.whl` |
| torch_sparse | 可选（推荐三件套齐全） | `torch_sparse-0.6.18+pt22cu121-cp310-cp310-win_amd64.whl` |
| torch_cluster | 可选（推荐三件套齐全） | `torch_cluster-1.6.3+pt22cu121-cp310-cp310-win_amd64.whl` |

- 包形式：`.zip`（可含一层顶层目录、可嵌套子目录）或 wheel 所在目录；
- PyG 三件套规则：包内含其中一个就**必须三个都带**且版本后缀为 `+pt22cu121`；若包内完全不含 PyG 三件套，则要求当前环境已装匹配的 GPU 版 PyG（三个均为 `+pt22cu121`）；
- **不支持**：非 cp310 / 非 Windows 的 wheel（如 cp39、cp38、cp311、linux）、`+cpu` 版 torch、其它 torch/CUDA 版本（本节点要求 `torch==2.2.2+cu121`）、以及原项目 `F:/retrochimera` 那种 cp39 的 `gpu-pkgs.zip` 已解压目录树（导入时会明确报错并提示不兼容）。

---

## 9. 模型清单与资源需求

| key | 类型 | 预估内存 | 预估显存 | 首次加载(规则缓存命中) | 能力档 |
| --- | --- | --- | --- | --- | --- |
| `uspto50k` | 逆向 | 2.6 GB | 1.8 GB | 约 21 秒 | 1 |
| `pistachio` | 逆向 | 10.5 GB | 5.0 GB | 约 98 秒 | 3 |
| `uspto_full` | 逆向 | 10.5 GB | 5.0 GB | 约 2~3 分钟 | 2 |
| `forward_pistachio` | 正向（独立进程） | 4.0 GB | 3.0 GB | 约 5 秒 | — |

- **加载前预判（内存守卫）**：默认开启（`memory_guard=true`），启动 worker 前按实时可用内存 / 空闲显存判断，不足直接 503 `INSUFFICIENT_MEMORY` / `NO_GPU`，**绝不启动进程**；余量 内存 0.8 GB / 显存 0.5 GB。
- **首次启动自动推荐**：网关首次启动会按硬件推荐首选自动设置「默认模型 / 预加载模型」（只执行一次，之后不覆盖你的选择）。
- **规则解析缓存**：worker 首次加载规则库后会把解析结果缓存到 `data/rule_cache/rewrite-<指纹>.pkl`，可提前预热：
  ```bash
  python scripts/build_rule_cache.py            # 全部已安装逆向模型
  python scripts/build_rule_cache.py pistachio  # 指定模型
  ```
- 默认 `lazy_load=false`（请求未启动模型直接报错）、`max_resident=3`（仅计逆向模型，超限自动卸载最久未用的非默认模型）。
- `forward_pistachio` 在独立 worker（端口 8114）进程里，加载/卸载同样在「模型管理」操作，不作为可选逆合成模型。

---

## 10. 管理后台菜单一览

侧栏按「工作台 / 模型 / 接入与开发 / 账号与云端 / 系统」分组；顶栏最右侧常驻账号卡片（头像 + 未登录/已登录状态，点击进入账号与同步），未登录时顶部会显示可关闭的仅本地模式提醒（每次打开页面重新提示，登录后不再显示）。

| 菜单 | 用途 |
| --- | --- |
| **工作台** · 概览 | 服务状态、模型就绪数、最近调用、云端状态、版本更新提示 |
| **工作台** · 用量统计 | 按 Key / 模型的调用次数、耗时、时间分布 |
| **工作台** · 任务中心 | 异步作业队列与进度 |
| **模型** · 模型管理 | 硬件面板（CPU/内存/GPU + 推荐模型）、模型卡片（加载/卸载/设为默认）、模型服务配置（预加载、默认模型、常驻数、懒加载、内存守卫、允许切换模型）；环境不完整时模型卡片标「环境缺失」并给出「修复环境 / 前往修复运行环境」跳转到「系统设置 → 运行环境」；顶部「安装模型」引导条一键跳转安装页 |
| **模型** · 安装模型 | **模型权重的唯一安装入口**：模型权重目录查看/修改、4 个模型**直接在线下载并部署**（自动下载 → MD5 校验 → 解压 → 原子替换到权重目录）/ 选择 zip 离线部署、下载与导入进度、取消/续传；侧栏角标提示未安装数量，装好后一键去模型管理加载 |
| **接入与开发** · 接入指南 | 三步接入：统一接口地址 + API Key + 模型，最小 curl 示例 |
| **接入与开发** · Key 管理 | 新建 / 停用 / 删除 API Key、限额与配额 |
| **接入与开发** · 接口文档 | 实时生成的完整参数、返回格式、错误码与可复制示例 |
| **接入与开发** · 模型调试 | 选模型 + 模式（predict / search / feasibility / forward）同步测试，查看模型后端运行状况（服务与队列统计、模型池与 Worker 健康、运行环境与关键配置、最近错误、调试历史）；不受懒加载开关影响，跨模型切换测试 |
| **账号与云端** · 账号与同步 | 云端账号登录与同步（可选） |
| **账号与云端** · 算力共享 | 共享算力（**默认开启，无需登录**）：未登录时自动申请匿名节点凭证（只提供算力，不归属账号、不计积分），登录云端账号后自动换发账号节点凭证（贡献与积分计入该账号）；节点凭证被服务端拒绝（401/403）时自动重新签发后重连；节点凭证自动签发无需手填，后台地址跟随云端账号；可随时在页面关闭。顶部 5 卡含**繁忙度**（空闲/本地任务优先/模型加载中/社区缓冲已满 + 进度条），「调度与负载」卡实时显示社区执行/排队、本地排队/执行、加载中模型、容量（并发 + 缓冲）与动态压力 effort 及每模型队列；节点配置含「社区任务排队缓冲」（0~8）；执行推理时自动上报繁忙度，云端据此在多设备间均衡派单 |
| **系统** · 运行日志 | 实时事件日志（加载、调用、错误） |
| **系统** · 系统设置 | 页内 3 个标签：**运行环境**（Python / PyTorch / 显卡三卡总览、设备码、**改回 CPU 版 / 安装 GPU 版**、**导入离线 GPU 包…**、环境修复、前往「安装模型」的入口）、**应用设置**（基础与目录 / 接入与安全 / 模型与资源 三组，含监听地址、端口、安全参数、上报开关，标注「重启生效 / 即时生效」）、**账号与反馈**（云端地址与「立即刷新」、管理密码、问题反馈与上报、更多设置入口）。进入页面先出骨架再分区落位（渐进加载），不再等最慢接口 |

**零 `.env`、零用户环境变量**：所有用户可见配置都在「系统设置」与「模型管理」里修改并保存到 `data/infer.sqlite3` 的 `kv` 表。

> **打开设置页不再卡顿**：页面进入先显示标签与骨架/上次缓存，随后各分区（运行环境 / 应用设置 / 账号与反馈）各自独立落位，互不等待；后端环境探测与云端地址发现也改为后台异步 + 本地缓存（首屏 `/admin/api/environment` 冷启动由约 2.4s 降到约 0.34s，其余接口 10~100ms）。详见 `docs/installer-fixes-2026-12-27.md` §13。模型权重安装已从设置页拆分为独立的「安装模型」页（详见 §20）。

---

## 11. 常见问题 FAQ

**Q1：克隆后 `runtime/`、`data/`、`models/` 都没有？**
正常。三者都在 `.gitignore` 里：`runtime/` 由首次安装在线生成，`data/`（SQLite、日志、规则缓存）首次启动自动创建，`models/` 需要你自己放入权重（见第 5 节）。

**Q2：`start.bat` 双击后没有反应 / 窗口一闪而过？**
看 `data/bootstrap/install.log` 与 `data/bootstrap/bootstrap-py.log`（失败时 `start.bat` 会打印后者末尾 12 行）。排查：端口 8001 是否被占用（`netstat -ano | findstr :8001`）、是否有杀毒软件拦截 PowerShell 脚本、是否在含中文/空格的路径下（支持，但若权限受限建议换到 `D:/retrosyn`）。

**Q3：安装确认页打不开 / 安装中途卡住？**
确认终端窗口还在（`bootstrap.ps1` 用 TcpListener 临时服务 8001）。若被终止，重新双击 `start.bat` 会重新展示进度并自动续装；下载分片与 wheel 缓存在 `data/bootstrap/` 下。

**Q4：模型管理里全显示「未安装」？**
权重没放对位置。核对：`<模型权重目录>/retrochimera_uspto50k/models.json` 是否存在（注意不要多套一层 `retrochimera_uspto50k/retrochimera_uspto50k/`，也不要把 zip 直接放进去）。也可以在管理后台「安装模型」页直接点「在线下载」（下载并部署到权重目录）或「选择 zip 导入」（见 5.2），或从「模型管理」顶部引导条一键跳转过去；`python scripts/download_model.py --list` 可以直接看到安装状态。

**Q5：`download_model.py` 下载报 `HTTP 403` / `HTTP 202`？**
- **`HTTP 403`（`Server: awselb/2.0`）**：figshare 按来源 IP 做的地区访问限制，不是压缩包问题，也不是 UA / Range 被拦；直连被拒、走代理通常可下。
  新版脚本只使用你手动开启/指定的代理：显式 `--proxy` / 环境变量 `RETROSIN_MODEL_PROXY`、`HTTP(S)_PROXY` 环境变量、Windows 系统代理**开启时**的设置；**不会自动探测**本机代理软件端口（关闭系统代理时即使代理软件在后台运行也不会被使用），没有就用直连并回退 ModelScope 国内备选；
  也可以手动指定：`python scripts/download_model.py --model <key> --proxy http://127.0.0.1:7897`，或设环境变量 `RETROSIN_MODEL_PROXY=http://127.0.0.1:7897`（`direct` 表示强制直连；多个用 `;` 分隔）。
  本机没有可用代理时，按失败提示用浏览器打开 `https://ndownloader.figshare.com/files/<文件id>` 下载 zip，再
  `python scripts/download_model.py --model <key> --from-zip <zip路径>` 导入；或设置自建镜像 `RETROSIN_MODEL_MIRROR`（见 5.4）。
- **`HTTP 202`（空响应）**：`figshare.com/ndownloader/...` 网页入口的人机校验页；新版脚本已默认改用 `ndownloader.figshare.com` 并自动在三个官方源间切换，正常不会再遇到。

**Q6：请求返回 `403 MODEL_NOT_READY`？**
请求了未启动的模型。先在「模型管理」点该模型卡片的「加载」，再用 `action=models/available` 确认它出现在 `models` 列表里。默认不会自动加载（`lazy_load=false`）。

**Q7：请求返回 `503 INSUFFICIENT_MEMORY` / `NO_GPU`？**
内存守卫拦下了。关闭其他占用内存的程序，或改用更小的模型（`uspto50k` 只要约 2.6 GB 内存），或在「模型管理」里调整内存守卫 / 规则子进程数。GPU 推理需先装 GPU 版（第 8 节）。

**Q7b：模型卡显示「环境缺失」/ 加载失败「运行环境不完整，已阻止启动…」/ 请求返回 `503 ENV_NOT_READY`？**
运行环境缺 PyTorch 或依赖不全（常见于首次安装时选了「跳过完整安装」，或换机器后 `runtime/` 没装完）。点卡片上的 **「修复环境」** 或失败信息下方的 **「前往修复运行环境」** → 跳到「系统设置 → 运行环境」→ 点「补装运行环境 / 校验并修复环境」；安装过程有百分比、当前步骤、当前文件 `已下载 x MB / 共 y MB` 与滚动日志，命令行可看 `data/bootstrap/repair-status.json`（`percent / step / detail / error`）与 `data/bootstrap/install.log`。装完回到「模型管理」点「重试加载」即可；也可以重新双击 `start.bat` / `./start.sh` 让安装器补装。

**Q7c：macOS 或没有 NVIDIA 显卡的 Linux 上选了 GPU 版会怎样？**
不会失败：安装器打印原因（如「macOS 不支持 NVIDIA CUDA」「未检测到 NVIDIA 显卡与 nvidia-smi」）后自动回退 CPU 版并继续安装；装完直接可用。管理后台切 GPU 版按钮会置灰并提示原因；Apple 芯片 Mac 会在 macOS 版 PyTorch 上自动尝试 MPS 加速，失败也会自动回退 CPU。

**Q7d：Linux 与 macOS 命令一样吗？Linux 服务器怎么访问后台？**
一样，都是 `./start.sh`（同一份 bash 脚本；Windows 用 `start.bat`）。`./start.sh` 自动选运行方式：macOS 桌面 → 菜单栏后台 + 图标（`--tray`）；Linux 桌面 → 后台 + 系统托盘图标（`--tray`）并自动开一次浏览器；Linux 服务器 / SSH → 后台且**不自动打开浏览器**（`--background --no-open`），只打印地址和远程访问方法；容器 → 前台运行、监听 `0.0.0.0`、日志直出 `docker logs`（`--foreground`）。远程访问默认只监听 `127.0.0.1`：推荐 `ssh -L 8001:127.0.0.1:8001 用户@服务器IP` 后本地打开 `http://127.0.0.1:8001/admin`；或 `./start.sh --host=0.0.0.0 --background` 后访问 `http://服务器IP:8001/admin`。停止后台服务 `kill $(cat data/launcher.pid)`。

**Q7e：怎么用 Docker 部署？镜像在哪？**
镜像由 GitHub Actions 构建并**同时推送到 Docker Hub 与 GHCR**：`docker.io/qirly/retrosyn-infer` 与 `ghcr.io/yijiu2025/retrosyn-infer`（都是 `latest` / 版本 tag / `sha-<提交>`，均公开匿名可拉）。例如 `docker run -d -p 8001:8001 -v retrosyn-models:/app/models -v retrosyn-data:/app/data docker.io/qirly/retrosyn-infer:latest`，或仓库根目录 `docker compose up -d`。容器内自动前台运行、监听 `0.0.0.0`、不弹浏览器、首次启动自动下载 `uspto50k` 权重；完整说明见 2.2 与 [`docs/DOCKER.md`](docs/DOCKER.md)。

**Q8：本机已装 CPU 版，换 GPU 版要重新下载多少？**
只额外下载约 2.15 GB（CPU 版 193 MB → GPU 版 2347 MB），在「系统设置 → 运行环境」一键换装，不用重装整个环境。不能联网时用「系统设置 → 运行环境 → 导入 GPU 安装包（离线）」，提供 5 个 cp310 wheel（torch 2.2.2+cu121、torchvision 0.17.2+cu121、torch_scatter/torch_sparse/torch_cluster +pt22cu121）即可，见 8.1。

**Q9：管理密码忘了？**
本地执行 `python scripts/reset-admin-password.py --new-password 新密码`（或 `--reset` 清除后重新设置），无需旧密码、不重启网关、不影响 API Key 与用量数据。

**Q10：如何升级？**
管理后台顶栏与「关于」页会提示新版本（读取公开 `https://yijiu2025.github.io/retrosyn/endpoint.json` 的 `release` 段，多源兜底）；点击「立即更新」会替换受管目录 `app/ core/ guide/ scripts/` 与 `start.bat / start.sh / requirements.txt / README.md` 并重启，更新前自动备份、校验 `sha256`、失败自动回滚。也可直接 `git pull`（会覆盖这些文件，`data/`、`models/`、`runtime/` 不受影响）。发布步骤见仓库 `docs/retrosyn/20-update-mechanism.md`。

**Q11：如何验证安装流程而不污染真实环境？**
```bash
python scripts/bootstrap.py --rehearse --port 18081
```
演练模式在 18081 端口跑同一套安装确认页，可依次测试「确认 → 选目录 → 确定安装 → 终止 → 清理残留 → 重新确认」，不会下载 Python/依赖，也不改真实 `runtime/` 与数据。（原 `scripts/test-install.*` 快捷脚本已随仓库精简删除，直接调用上面的命令即可。）

**Q12：离线机器能用吗？**
先在**同架构**有网电脑上把安装跑完（生成 `runtime/` 与依赖），再把整个文件夹连同 `models/`、`data/` 一起拷过去；数据（密码、Key、用量、设置）都在 `data/infer.sqlite3` 里一并带走。Windows→Linux 需删掉 `start.bat` 用 `./start.sh`，且 `runtime/` 不通用（需在目标机重装）。

**Q13：服务返回 404 / 打不开后台？**
确认服务在跑（`curl http://127.0.0.1:8001/v1/health` 或 `POST /` `{"action":"health"}`）。后台默认访问地址是 `http://127.0.0.1:8001/admin`；网关日志在 `data/gateway.log`，worker 日志在 `data/logs/worker-*.log`。

**Q13：启动后桌面总弹出黑色 cmd 窗口又立刻消失？**
旧版在后台常驻（`pythonw` 无控制台）模式下探测 GPU / 调 `nvidia-smi` / 文件选择框等子进程时未传 `CREATE_NO_WINDOW`，Windows 会为子进程新建可见控制台窗口；新版已给全部子进程加 `CREATE_NO_WINDOW` 并把 GPU 信息缓存延长到 15 秒。请更新到最新代码并重启服务（`git pull` 后重新双击 `start.bat`）。

**Q14：如何把服务开放给局域网 / 公网？**
在「系统设置 → 应用设置」改「监听地址」为 `0.0.0.0`（或指定内网 IP）；公网请置于 TLS 反向代理后并限制来源 IP，不要直接把 `:8001` 暴露公网。`/docs` 与 `/openapi.json` 默认关闭（可开「公开 OpenAPI 文档」动态开启，无需重启）。

---

## 12. 目录结构与配置

```
retrosyn-infer/
├─ start.bat / start.sh     # Windows / Linux 启动脚本（缺环境时自动拉起在线安装）
├─ Dockerfile / docker-compose.yml / docker/entrypoint.sh  # Docker 镜像与容器入口（镜像双推到 Docker Hub + ghcr.io）
├─ .github/workflows/docker.yml  # GitHub Actions：构建并推送镜像到 GHCR 与 Docker Hub（docker.io/qirly/retrosyn-infer）
├─ scripts/
│  ├─ bootstrap.py          # 在线安装器（纯标准库：便携 Python + 依赖 + GPU/CPU 换装 + 演练）
│  ├─ bootstrap.ps1 / bootstrap-web.ps1 / install-page.html  # Windows 安装确认页与引导
│  ├─ download_model.py     # 模型权重下载 / 本地 zip 导入（分片断点续传 + MD5）
│  ├─ build_rule_cache.py   # 预生成规则解析缓存
│  ├─ reset-admin-password.py
│  ├─ build-portable.py     # 生成单文件夹便携包（zip 保留 *.sh 可执行位）
│  └─ bootstrap.py --rehearse  # 安装流程演练（原 test-install 脚本已删除）
├─ app/
│  ├─ main.py / config.py / launcher.py / tray.py / envprobe.py（容器 / 桌面 / SSH 环境探测）
│  ├─ admin_ui/             # /admin 管理后台静态页与脚本
│  ├─ api/routes/           # unified（POST / 唯一入口）、health、models、jobs、chem、admin
│  ├─ services/             # 模型管理、硬件探测、目录、存储、作业、共享算力、自更新…
│  ├─ workers/              # 单模型常驻 worker 子进程
│  └─ schemas/infer.py      # 统一推理参数表（唯一事实来源）
├─ core/                    # RetroChimera / ForwardChimera 上游源码（随仓库分发）
├─ runtime/                 # gitignored：首次安装生成的便携 Python + 依赖（约 2 GB）
├─ data/                    # gitignored：infer.sqlite3、日志、规则缓存、安装下载缓存
└─ models/                  # gitignored：模型权重目录（可用后台改成其它路径）
```

---

## 13. English (English README)

### RetroSyn model service (retrosyn-infer)

A self-contained local **retrosynthesis model gateway** (RSIP v1): one folder, no `.env`, no environment variables required. Clone from GitHub, double-click the launcher, install the runtime online, drop in model weights, and call a single endpoint: **`POST http://127.0.0.1:8001/`** (the service is selected by the JSON `action` field).

#### Requirements

- Windows 10/11 x64, or Linux x64/arm64 (Ubuntu 22.04+), macOS also works
- ~2.2 GB disk for source + CPU runtime, plus per-model weights (0.4–4.9 GB each)
- Internet access for the first install (mirrors are auto-selected) and for weights (or download the zips in a browser)

#### 1. Get the code

```bash
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
```

`runtime/`, `data/` and `models/` are git-ignored and are created/expected locally.

#### 2. First install

**Windows** — double-click `start.bat`. A browser opens the install confirm page at `http://127.0.0.1:8001/` (nothing is downloaded until you click **「确定安装」/ confirm**). The compute mode defaults to **auto** (GPU first when an NVIDIA GPU with CUDA ≥ 12.1 is detected, otherwise CPU; ~228 MB total for CPU, ~2.3 GB for GPU); you can also pick CPU / GPU explicitly, optionally pick a models directory (Chinese paths are supported), then confirm. When finished you are redirected to `http://127.0.0.1:8001/admin`. The service then runs in the background with a tray icon: **left-click** opens the admin UI; right-click offers open / copy URL / restart / quit. Double-clicking `start.bat` again just reopens the admin UI.

**Linux / macOS**:

```bash
chmod +x start.sh scripts/*.sh
./start.sh
# optional: fix models dir and auto-confirm install
./start.sh --models-dir=/data/retrosyn/models --mode=auto --mirror=tsinghua --auto
```

No system Python is needed — a portable Python 3.10 is fetched automatically. On Linux with an interactive terminal `./start.sh` asks how to install (1 = direct terminal install, 2 = web confirm page, 3 = skip full install and enter the admin UI first). You can also choose directly:

```bash
./start.sh --install=direct --mode=cpu --mirror=tsinghua --models-dir=/data/retrosyn/models  # live progress in terminal, no browser
./start.sh --install=web --auto    # web installer page, starts without waiting for a click
./start.sh --install=skip          # gateway-only deps first, install the rest from Settings → Runtime
```

Headless servers otherwise only print the confirm URL.

#### 3. Put model weights in place

Weights are not in the repo. Default models directory is `./models/` (or whatever you set in the admin UI). Required folder names inside it:

| key | folder name | zip | extracted |
| --- | --- | --- | --- |
| `uspto50k` | `retrochimera_uspto50k` | 272 MB | 408 MB |
| `pistachio` | `retrochimera_pistachio` | 4019 MB | 4.4 GB |
| `uspto_full` | `retrochimera_uspto_full` | 4394 MB | 4.9 GB |
| `forward_pistachio` | `forwardchimera_denovo_pistachio` | 797 MB | 875 MB |

Two ways to install:

```bash
# (a) download directly (multi-threaded, resumable, MD5-checked; auto-picks a working source)
python scripts/download_model.py --list
python scripts/download_model.py --model uspto50k
python scripts/download_model.py --urls          # show candidate URLs (incl. custom mirror)

# (b) import a zip you already downloaded
python scripts/download_model.py --model uspto50k --from-zip "D:/Downloads/retrochimera_uspto50k.zip"
```

Or, without the command line: open the admin UI → **Models → Install Models** (`模型 → 安装模型`, a top-level page with an uninstalled-count badge on the sidebar) and **download and deploy models directly from the admin panel** — click **Online download** (multi-threaded, resumable, MD5-checked, cancelable; automatically falls back to ModelScope when figshare is unavailable; extracts to a temp dir and swaps atomically into the models directory = deployed) or **Choose zip** for offline deployment. Choose zip opens the native file picker directly, runs a read-only pre-check and shows the per-item verification report (structure, models.json, weight files, disk space, official MD5). Nothing is imported yet: click **Upload** to start the import. If the target model is already installed, an **Overwrite installed model** confirmation dialog appears first (cancel aborts). The dialog only shows the check report and the **model install path**. Progress, logs and cancel are shown inline; existing models are only replaced after that confirmation (API requires explicit `force: true`). (The official MD5 is always verified — there is no option to skip it.) The same page also lets you view/change the models directory and restart the service when a change requires it. Once a model shows **Installed**, open **Models** (`模型管理`) and click **Load** (or enable `lazy_load` to load on first request).

Direct browser download links (all verified reachable — use `ndownloader.figshare.com`, not `figshare.com/ndownloader`):

- uspto50k `https://ndownloader.figshare.com/files/59511926` (md5 `f85766b7b2b8693213b429bfb7b20dd6`)
- pistachio `https://ndownloader.figshare.com/files/59468882` (md5 `50406d29b96b165a68fef73fa31448e3`)
- uspto_full `https://ndownloader.figshare.com/files/59494598` (md5 `47d9f2e3be297d32ce50eb3b7e61c868`)
- forward_pistachio `https://ndownloader.figshare.com/files/66654872` (md5 `0eba4b70c9594fde311cd80e80d7b0af`)

**Self-hosted mirror (recommended for redistributing to your own users)**: host the zips yourself and set
`RETROSIN_MODEL_MIRROR` to a URL template with `{key}` / `{fid}` / `{name}` placeholders, separated by `;` for
multiple mirrors, e.g. `RETROSIN_MODEL_MIRROR="https://pub-xxxx.r2.dev/retrosyn/{name}"`. MD5 verification still applies.
The RetroChimera weights are MIT-licensed, so redistribution is allowed (keep attribution).
If figshare returns HTTP 403 from your region (IP-based restriction), the script only uses a proxy you enable/specify yourself
(the `HTTP(S)_PROXY` env vars, the Windows system-proxy setting **only while it is switched on**, `--proxy http://127.0.0.1:7897`,
or `RETROSIN_MODEL_PROXY`); it does **not** auto-probe local proxy ports. `--no-proxy` forces a direct connection; with no proxy the
China ModelScope fallback below takes over.

**China direct-download fallback (ModelScope)**: if every figshare URL is rejected (`HTTP 403`) and no proxy is available,
all four models fall back automatically to the ModelScope mirrors (author qirly2025, same MD5 / same size as the official zip):
`https://www.modelscope.cn/models/qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip` (verified direct from China, ~10–11 MB/s),
`https://www.modelscope.cn/models/qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip` (4.21 GB, Range/resume supported),
`https://www.modelscope.cn/models/qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip` (4.61 GB, ~10.5 MB/s) and
`https://www.modelscope.cn/models/qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip` (835 MB, ~10.5 MB/s).
For any new model, put the file URL in `MODELS[key]["modelscope"]` in `scripts/download_model.py` to enable the same official-first / China-fallback order.

Then refresh the admin **Models** page (status auto-refreshes every 30 s) and click **Load** on the model card.

#### 4. Admin UI and first-run password

Open `http://127.0.0.1:8001/admin`. The first visit asks you to set an admin password (≥ 6 chars). On success a **default API key** (`sk-rs-...`) is created and shown **once** — copy it. Forgot the password? On the machine run:

```bash
python scripts/reset-admin-password.py --new-password YOUR_NEW_PASSWORD
```

#### 5. Call the API

Everything goes through the single endpoint `POST http://127.0.0.1:8001/` with an `action` field. Auth header: `Authorization: Bearer sk-rs-...` (or `X-API-Key`). Auth is required by default, including loopback.

```bash
# which models are loaded and callable right now?
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "models/available"}'

# single-step retrosynthesis
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}'

# multi-step route search
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "infer", "mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60, "preset": "fast"}'
```

Other actions: `models`, `hardware`, `health`, `me`, `jobs` / `job` / `job/cancel` / `job/events`, `chem/parse|depict|descriptors`, plus `forward` and `feasibility` (require the separate `forward_pistachio` model). Requesting a model that is not loaded returns `403 MODEL_NOT_READY` (lazy loading is off by default). Responses use the envelope `{ok, mode, model, job_id, elapsed_ms, call_ms, queue_ms, load_seconds, result}`; errors return `{ok:false, error, message, detail, code}`.

#### 6. GPU on demand

The default install is CPU-only PyTorch (~193 MB download, ~2 GB installed). With an NVIDIA GPU (driver supporting CUDA ≥ 12.1) go to **System Settings** (`系统设置`) → **Runtime** (`运行环境`) tab in the admin UI and click **安装 GPU 版（约 2.3GB）**; you can switch back to CPU at any time. You can also choose the GPU build during the first install. The switch replaces torch/torchvision and the matching PyG extensions and takes a few minutes.

**Offline GPU package (no internet)**: in **System Settings** (`系统设置`) → **Runtime** (`运行环境`) click **导入离线 GPU 包…** and pick a local `.zip` (or a folder of wheels). The package must contain cp310 / win_amd64 wheels: `torch-2.2.2+cu121`, `torchvision-0.17.2+cu121` and — unless matching GPU PyG (`+pt22cu121`) is already installed — `torch_scatter` / `torch_sparse` / `torch_cluster` with the `+pt22cu121` suffix. The install runs fully offline (`pip --no-index --find-links`), unload running models first, and cp39 packages from the old `F:/retrochimera` `gpu-pkgs.zip` are not compatible (the importer rejects them with a clear message).

#### 7. Configuration

There is no `.env` and no user-facing environment variables. All settings live in the admin UI and are stored in `data/infer.sqlite3` (table `kv`): listen address/port (default `127.0.0.1:8001`), models directory, worker port base, rule workers, public docs toggle, key rate/concurrency limits, anonymous reporting toggles, default model, preload list, lazy load, `max_resident`, memory guard, model switch permission, provider (sharing) settings.

> Version note: service version is **0.3.15** (`app/config.py`), installer version is **0.4.0** (`scripts/bootstrap.py`).

#### 8. Docker images

GitHub Actions builds the CPU image and publishes it to **both** registries on every push to `main` / `v*` tags (`docker.yml`):

| Registry | Image |
| --- | --- |
| Docker Hub | `docker.io/qirly/retrosyn-infer:latest` / `:vX.Y.Z` / `:sha-<short>` |
| GitHub Container Registry | `ghcr.io/yijiu2025/retrosyn-infer:latest` / `:vX.Y.Z` / `:sha-<short>` |

Both are public and pull anonymously; full guide in [docs/DOCKER.md](docs/DOCKER.md) and the [Docker guide](https://yijiu2025.github.io/retrosyn-infer/guide/docker.html) on the docs site (workflow details: [docs-publish](https://yijiu2025.github.io/retrosyn-infer/engineering/docker-publish.html)).

#### 9. Sponsorship

If this project helps you, feel free to buy the author a coffee (or open the [sponsorship page](https://yijiu2025.github.io/retrosyn-infer/payment.html) — same codes, easier to zoom on a phone):

| WeChat Pay (scan to transfer) | Alipay |
| --- | --- |
| <img src=".github/assets/sponsor-wechat.png" width="180" alt="WeChat Pay"> | <img src=".github/assets/sponsor-alipay.png" width="180" alt="Alipay"> |

Every contribution is remembered.

##### Follow the official account "柒染靓月"

| | |
| --- | --- |
| <img src=".github/assets/sponsor-official-account.jpg" width="150" alt="Official account QR"> | Updates and technical write-ups for RetroSyn (retrosyn-infer, retrosyn-backend, retrosyn-web), CoreFlow and skinsuite are published here first — scan to follow so you don't miss new releases and features. Beyond sponsoring, **following is the most direct form of support**. |

#### 10. Related projects

| Project | Role | Description |
| --- | --- | --- |
| [retrosyn](https://github.com/yijiu2025/retrosyn) | Root repo / updates | `endpoint.json` update channel, deployment scripts, project docs |
| [retrosyn-backend](https://github.com/yijiu2025/retrosyn-backend) | Cloud backend | Fastify backend: accounts, device nodes, compute scheduling, result write-back compatibility |
| [retrosyn-web](https://github.com/yijiu2025/retrosyn-web) | Frontend | Vue 3 + Tauri 2 retrosynthesis workbench |
| [CoreFlow](https://github.com/yijiu2025/CoreFlow) | Admin / SSO framework | Framework behind the admin console and accounts |

#### 11. Contributing / Support / License

- Contributing: [CONTRIBUTING.md](CONTRIBUTING.md)
- Code of Conduct: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- Security policy: [SECURITY.md](SECURITY.md)
- Accessibility: [ACCESSIBILITY.md](ACCESSIBILITY.md)
- Support: [SUPPORT.md](SUPPORT.md)
- License: [MIT](LICENSE)

---

## 14. 赞助支持与公众号

如果这个项目帮到了你，欢迎请作者喝杯咖啡（也可以直接打开[赞助页](https://yijiu2025.github.io/retrosyn-infer/payment.html)，手机上更好放大）：

| 微信收款码 | 支付宝 |
| --- | --- |
| <img src=".github/assets/sponsor-wechat.png" width="180" alt="微信收款码"> | <img src=".github/assets/sponsor-alipay.png" width="180" alt="支付宝收款码"> |

收到的每一笔都会记在心里。

### 关注公众号「柒染靓月」

| | |
| --- | --- |
| <img src=".github/assets/sponsor-official-account.jpg" width="150" alt="公众号二维码"> | RetroSyn 逆合成系列（retrosyn-infer 模型服务、retrosyn-backend 云端、retrosyn-web 前端）、CoreFlow 框架、skinsuite 主题库等开源项目的**更新动态与技术分享**都会第一时间发布在公众号——扫码关注，新版本、新特性不再错过。赞助之外，**关注就是最直接的支持**。 |

---

## 15. 相关项目

| 项目 | 定位 | 说明 |
| --- | --- | --- |
| [retrosyn](https://github.com/yijiu2025/retrosyn) | 根仓库 / 更新分发 | 总仓库：`endpoint.json` 更新分发、部署脚本、项目文档与 `model-backend/` 所在的 monorepo 根 |
| [retrosyn-backend](https://github.com/yijiu2025/retrosyn-backend) | 云端后端 | Fastify 后端：账号、设备节点注册、算力调度与结果回写兼容 |
| [retrosyn-web](https://github.com/yijiu2025/retrosyn-web) | 前端 | Vue 3 + Tauri 2 的有机合成逆合成工作台（本地离线 + 远程分析） |
| [CoreFlow](https://github.com/yijiu2025/CoreFlow) | 管理后台 / SSO 框架 | 本项目管理后台与账号体系所用框架 |

---

## 16. 参与贡献 / 报告问题

- **贡献指南**：[CONTRIBUTING.md](CONTRIBUTING.md)（本地开发、验证清单、提交与 PR 流程）
- **行为准则**：[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- **安全策略**：[SECURITY.md](SECURITY.md)（漏洞请走 [私密报告](https://github.com/yijiu2025/retrosyn-infer/security/advisories/new)，勿开公开 Issue）
- **无障碍声明**：[ACCESSIBILITY.md](ACCESSIBILITY.md)
- **支持与求助**：[SUPPORT.md](SUPPORT.md)（缺陷报告 / 功能建议 / 使用提问 / 文档入口）

---

## 17. 许可证

本项目采用 **[MIT](LICENSE)**；`core/` 下 RetroChimera / ForwardChimera 上游源码保留其原始许可，模型权重为 MIT 许可（见第 5 节与 [README-快速开始.txt](README-快速开始.txt)）。

---
