# Linux / macOS 从零安装指引

本文档对应「新用户全新安装」的完整流程：从 GitHub 拉取源码后，环境会自动解决 macOS / Linux 上已知的坑，
安装方式可以自己选（终端直接装 / 网页安装页 / 先跳过进管理后台），全程能看到进度和日志。

> 仓库不含权重：`models/` 需要自己下载（见第 3 节）或把已有压缩包导入。
> 安装产物 `runtime/`、`data/` 在首次安装时自动创建。

---

## 1. 一键开始

### 从 GitHub 拉取（三端通用）

```bash
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
```

仓库文件名是 `retrosyn-infer`；下文命令里的目录名按你实际克隆后的目录执行即可。

> **Linux 与 macOS 的命令完全一致**：两边都执行 `./start.sh`（同一份 bash 脚本，参数通用）；Windows 才用 `start.bat`。

### macOS

```bash
chmod +x start.sh scripts/*.sh
./start.sh --install=direct
```

`--install=direct` 会在终端里问你「PyTorch 版本：1 自动 / 2 GPU 版 / 3 CPU 版」（10 秒不输入默认 1 自动）。
也可以直接带参数跳过询问：

```bash
./start.sh --install=direct --mode=cpu    # 强制 CPU 版（约 143 MB，无需显卡）
./start.sh --install=direct --mode=gpu    # 强制 GPU 版（CUDA 12.1，约 2.3 GB；需 NVIDIA 驱动 CUDA ≥ 12.1）
./start.sh --install=direct --mode=auto   # 自动：检测到可用 NVIDIA GPU 装 GPU 版，否则 CPU 版
```

> `--mode=gpu` 在没检测到可用 NVIDIA GPU 时会明确提示并**自动回退 CPU 版继续安装**（不会静默装错，也不会失败中断）。

**macOS 与 Linux 的 GPU 检测提示不一样（按平台区分）**

| 平台 | 检测依据 | 没有可用 GPU 时的提示 |
|---|---|---|
| macOS | 系统本身不支持 NVIDIA CUDA，只会用 `system_profiler` 读取显卡型号用于说明 | 有 NVIDIA 显卡：「检测到 NVIDIA GeForce RTX 4070，但 macOS 不支持 NVIDIA CUDA（没有 nvidia-smi 驱动），无法使用 NVIDIA GPU 加速；将安装 macOS 版 PyTorch（Apple 芯片可用时自动启用 MPS 加速，否则 CPU 运行）；如需 NVIDIA GPU 加速请在 Linux 或 Windows 上运行」；无 NVIDIA 显卡：「macOS 不支持 NVIDIA CUDA 加速，将安装 macOS 版 PyTorch（Apple 芯片 MPS 可用时自动启用，否则 CPU 运行）……」。直接安装菜单里 GPU 版标注「仅 Windows / Linux 可用（选此项会自动改为 CPU 版并继续安装，不会失败）」 |
| Linux | `nvidia-smi`（PATH 找不到时兜底 `/usr/bin`、`/usr/local/bin`、`/usr/local/nvidia/bin`、`/opt/nvidia/bin`、`/usr/lib/wsl/lib`）+ `lspci` 判断是否有 NVIDIA 显卡 | 有显卡但没驱动：「检测到 NVIDIA 显卡（NVIDIA GeForce RTX 4070），但未找到 nvidia-smi：NVIDIA 驱动未安装或不在 PATH，将安装 CPU 版；安装驱动（CUDA ≥ 12.1）后重新运行 ./start.sh 即可自动识别 GPU」；无显卡：「未检测到 NVIDIA 显卡与 nvidia-smi，将安装 CPU 版」 |
| Windows | `nvidia-smi`（PATH + `System32` / `NVIDIA Corporation\NVSMI` 兜底） | 「未检测到 nvidia-smi（未安装 NVIDIA 显卡驱动），将安装 CPU 版」 |

Linux 上驱动 CUDA < 12.1 时提示「驱动 CUDA 版本低于 12.1，GPU 版不可用（将安装 CPU 版）」；检测到可用 GPU 时提示「检测到可用 NVIDIA GPU：型号（CUDA ≥ 12.1），推荐 GPU 版」。

### 运行方式自动选择（Linux / macOS 通用）

装好环境后直接执行 `./start.sh`（首次 `./start.sh --install=direct` 装完也会自动接续），会按当前设备环境自动选择运行方式，不必记参数：

| 设备环境 | `./start.sh` 自动行为 | 等效显式命令 | 浏览器 |
|---|---|---|---|
| macOS 桌面会话 | 后台常驻 + 屏幕右上角菜单栏 RetroSyn 图标，可关闭终端 | `./start.sh --tray` | 自动打开一次 |
| macOS 无桌面 / SSH | 纯后台常驻，不弹浏览器 | `./start.sh --background --no-open` | 不打开 |
| Linux 桌面（`DISPLAY` / Wayland） | 后台常驻 + 系统托盘 RetroSyn 图标，可关闭终端 | `./start.sh --tray` | 自动打开一次 |
| Linux 服务器 / SSH（无桌面） | 纯后台常驻，**不自动打开浏览器**，只打印地址与远程访问方法 | `./start.sh --background --no-open` | 不打开，手动访问 |
| 容器（Docker / Podman / K8s） | 前台运行（PID 1），监听 `0.0.0.0`，日志直出 `docker logs`，不弹浏览器、不建托盘 | `./start.sh --foreground` | 不打开，通过 `-p` 映射访问 |

手动指定（Linux / macOS 一模一样）：

```bash
./start.sh --tray              # 后台常驻 + 托盘/菜单栏图标（macOS 菜单栏；Linux 桌面系统托盘）
./start.sh --tray --no-open    # 后台常驻且不自动弹浏览器
./start.sh --background        # 纯后台常驻（无图标；服务器/SSH 推荐；容器内自动改为前台）
./start.sh --foreground        # 强制前台运行（保留终端窗口，Ctrl+C 停止；容器默认）
./start.sh --no-open           # 不自动打开浏览器（可与任意模式组合）
./start.sh --host=0.0.0.0      # 监听所有网卡供远程访问（等同 RETROSIN_HOST=0.0.0.0）
```

- **有图形界面就显示托盘图标**：Windows 右下角系统托盘（`start.bat`）；macOS 屏幕右上角菜单栏；Linux 桌面系统托盘。图形桌面会话下即使传 `--background` / `--foreground` 也会自动改为 `--tray`。点击图标提供「打开管理后台 / 复制管理地址 / 重启服务 / 退出服务」。托盘图标由 `--tray-host` 宿主进程在主线程显示（macOS Cocoa / Linux Xorg 后端要求主线程），网关在 `--background` 子进程运行；设置页「重启生效」/ 自更新导致子进程退出码 42 时宿主自动重新拉起。
- **Linux 桌面托盘依赖**：`pystray` + `python-xlib`（安装器在 Linux 上自动安装）。KDE / XFCE / Cinnamon 等带托盘区的桌面直接显示；GNOME 默认不显示 XEmbed 托盘，需安装 AppIndicator 扩展。桌面没有可用托盘区时网关仍在后台正常运行，不影响服务。
- **Linux 服务器不会自动打开浏览器**：检测到 SSH（`SSH_CONNECTION` / `SSH_TTY`）或没有 `DISPLAY` / `WAYLAND_DISPLAY` / `XDG_CURRENT_DESKTOP`（以及容器环境）时不会调用 `xdg-open`，只打印访问地址和远程访问指引。
- **容器环境（Docker / Podman / Kubernetes）**：自动识别（`/.dockerenv`、`/run/.containerenv`、cgroup 或 `RETROSIN_CONTAINER=1`），强制前台运行、监听 `0.0.0.0`、不建托盘、不弹浏览器；镜像部署见 [`DOCKER.md`](DOCKER.md)。
- **Linux 远程访问（默认只监听 `127.0.0.1`）**，二选一：
  1. **SSH 隧道（推荐）**：在你自己的电脑执行 `ssh -L 8001:127.0.0.1:8001 用户名@服务器IP`，然后本机浏览器打开 `http://127.0.0.1:8001/admin`；
  2. **对外开放监听**：`RETROSIN_HOST=0.0.0.0 ./start.sh --background`（或 `./start.sh --host=0.0.0.0 --background`），再访问 `http://服务器IP:8001/admin`（注意防火墙与访问安全，公网建议 TLS 反向代理）。
- 日志：`data/launcher.log`、`data/gateway.log`；停止后台服务：`kill $(cat data/launcher.pid)`（macOS 也可菜单栏「退出服务」）。
- 如果首次运行时环境还没装，仍会先走安装流程（终端直接安装 / 网页安装页 / 跳过进后台），装完自动按上表转入对应运行方式。

### Linux

```bash
cd retrosyn-infer
chmod +x start.sh scripts/*.sh
./start.sh
```

Linux 交互终端检测到还没安装时会弹出菜单（10 秒内不输入默认 2；无桌面 / SSH / 容器环境默认 1 直接安装）：

```
[RetroSyn] 检测到运行环境尚未安装，请选择安装方式：
  1) 直接安装     在当前终端直接安装并实时显示进度（无需浏览器，适合服务器 / SSH / 容器）
  2) 网页安装页   启动安装确认页，在浏览器里确认后安装（有桌面环境时自动打开）
  3) 进管理后台   先跳过完整安装（仅最小网关依赖），进管理后台后在「设置 → 运行环境」补装
[RetroSyn] 请输入 1 / 2 / 3 后回车（10 秒内不输入默认 2）：
```

选 `1`（直接安装）后会接着问 PyTorch 版本，连按两个回车就是「直接安装 + 自动选版本」：

```
[RetroSyn] 检测到可用 NVIDIA GPU：NVIDIA GeForce RTX 4090（CUDA ≥ 12.1），推荐 GPU 版
[RetroSyn] 请选择要安装的 PyTorch 版本：
  1) 自动（推荐）：按检测结果选择（当前会装 GPU 版）
  2) GPU 版：CUDA 12.1，约 2.3 GB（需要 NVIDIA 显卡与驱动 CUDA ≥ 12.1；不可用时自动回退 CPU 版）
  3) CPU 版：约 143 MB，无需显卡（纯 CPU 也能推理，速度较慢）
[RetroSyn] 请输入 1 / 2 / 3 后回车（10 秒内不输入默认 1）：
```

也可以不走菜单，直接用参数选：

```bash
./start.sh --install=direct --mode=auto --mirror=tsinghua --models-dir=/data/retrosyn/models
./start.sh --install=direct --mode=gpu      # 直接装 GPU 版
./start.sh --install=direct --mode=cpu      # 直接装 CPU 版
```

选 `2`（网页安装页）时，有图形桌面的系统（macOS / Linux 桌面 / Windows）会自动打开安装确认页；无桌面 / SSH / 容器只打印直达安装链接，手动用浏览器打开；加 `--no-open` 可禁止自动打开。安装进度在页面上实时刷新，**页面关闭会取消安装**（心跳检测）。

无图形桌面 / SSH / 容器环境（交互终端）默认选项为 `1` 直接安装（不需要浏览器）；有桌面的交互终端默认 `2` 网页安装页；
容器环境（即使非交互、无 TTY）自动选择直接安装，不需要人工在菜单里输入；
非容器且非交互的环境（管道 / `nohup` / 无 TTY）不会弹菜单，默认走网页安装页；
服务器/无人值守请显式加 `--install=direct`（不带 `--mode` 时等同 `--mode=auto`，有 GPU 就装 GPU 版）或 `--auto`。
装好后 Linux 桌面自动后台常驻 + 系统托盘图标（自动打开一次浏览器）；服务器/SSH 后台常驻且不打开浏览器，只打印地址与远程访问指引；容器内前台运行、监听 0.0.0.0、日志输出到容器标准输出。

### 三种安装方式对照

| 方式 | 命令 | 说明 |
|---|---|---|
| 直接安装（推荐） | `--install=direct` 或 `--direct` | 不启动安装页、不需要浏览器；进度直接打印在终端；装完自动继续拉起服务；没有「关掉页面就取消」的心跳看门狗 |
| 网页安装页（默认） | `--install=web` | 起 `http://127.0.0.1:8001/` 安装确认页，点「确定安装」后下载；加 `--auto` 则不用点、启动即装 |
| 进管理后台 | `--install=skip` | 只装最小网关依赖（fastapi/uvicorn/rdkit 等，约 60 MB），先进入管理后台，再在「设置 → 运行环境」一键补装 PyTorch 与模型依赖 |

参数说明：

- `--mode=auto|gpu|cpu`：PyTorch 方案，`auto` = 有可用 GPU 时装 GPU 版否则 CPU；`gpu` = 强制 GPU 版（本机不可用时提示并自动回退 CPU 版继续安装）；`cpu` = 强制 CPU 版。直接安装时不给 `--mode` 会在终端里询问选哪个
- `--mirror=auto|tsinghua|ustc|aliyun|tencent|pypi`：下载镜像，`auto` = 测速选最快
- `--models-dir=/path`：固定模型权重目录（不传默认是应用目录下 `models/`，权重放这里即可）
- `--auto`：全自动，不等页面确认直接开始安装（网页模式和命令行都生效）
- 这些参数现在都会真正传给 `scripts/bootstrap.py`（以前在 `start.sh` 里被吃掉，`--auto` 也只是打印个链接等浏览器来点）

---

## 2. 直接安装模式下你会看到什么

以 macOS CPU 为例（实际耗时取决于网速，一般 3~10 分钟）：

```
[RetroSyn] 直接安装模式：在当前终端安装并实时显示进度（不需要浏览器）
  [  0.0%] 正在检查运行环境
  [ 17.8%] 下载便携 Python — [npmmirror] 已下载 7.8 MB / 16.7 MB · 7.7 MB/s
  [ 37.0%] 解压运行环境
  [ 45.0%] 安装依赖 — 正在测速并选择最快镜像
  [ 47.1%] 安装依赖 — torch-2.2.2-cp310-none-macosx_10_9_x86_64.whl：已下载 5.6 MB / 共 143.8 MB（3.9%）
  ...
  [ 96.0%] 校验安装结果 — 导入核心模块并检查 CUDA
[RetroSyn] 直接安装完成：...
[RetroSyn] 环境就绪 · 管理界面地址：http://127.0.0.1:8001/admin
```

看到最后一行就是装好了，同一条命令会继续把服务拉起来（不需要再执行一次）。

说明：

- 便携 Python 3.10 会解压到 `runtime/`；依赖装进 `runtime/lib/python3.10/site-packages/`
- 完整逐行日志在 `data/bootstrap/install.log`，pip 原始输出在 `data/bootstrap/bootstrap-py.log`，
  异常堆栈在 `data/bootstrap/bootstrap-py.error`
- 中断了没关系：重新执行同一条命令会续装（已下载的 wheel 与便携 Python 会复用）

### Linux 开机自启（systemd，可选）

安装完成后同一条命令会自动把服务拉起来（桌面常驻 + 托盘；服务器/SSH 后台常驻），但不会自动注册开机自启；服务器需要开机自启时用 systemd 托管前台模式（推荐用 `--foreground --no-open`，日志进 journald）：

```ini
# /etc/systemd/system/retrosyn.service
[Unit]
Description=RetroSyn Infer
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/retrosyn-infer
ExecStart=/bin/bash /opt/retrosyn-infer/start.sh --foreground --no-open
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now retrosyn
journalctl -u retrosyn -f
```

Docker 部署无需手写 systemd：用 `--restart unless-stopped`（compose 已默认）配合 `sudo systemctl enable --now docker` 即可开机自动拉起容器，见 [`DOCKER.md`](DOCKER.md)。

---

## 3. 装完后的验证（建议按顺序做一遍）

```bash
# 1) 服务健康检查
curl http://127.0.0.1:8001/v1/health
# 期望: {"status":"ok","ok":true,"service":"retrosyn-infer",...}

# 2) 管理后台（浏览器打开，首次会让你设置管理密码）
open http://127.0.0.1:8001/admin          # macOS；Linux 用浏览器访问或 ssh 端口转发
```

3) 下载并部署模型权重（全新克隆的仓库里 `models/` 是空的）。**推荐直接在管理后台「安装模型」页对 `uspto50k` 点「在线下载」**，后台自动下载、MD5 校验并解压部署到权重目录（同一台机器也可以另开终端跑命令行）：

```bash
./runtime/bin/python scripts/download_model.py --model uspto50k
# 约 272 MB，自动选可用源（官方 figshare → 国内备选 ModelScope），带 MD5 校验与断点续传
```

已经有 zip 的情况可在后台「安装模型」页点「选择 zip 导入」，或 `--from-zip 路径/retrochimera_uspto50k.zip`。

4) 在后台「模型管理」里应能看到 `uspto50k` 已安装（权重在 `models/retrochimera_uspto50k`），
   点「加载」等状态变成 `ready`（首次加载会重建规则缓存，约 30~60 秒；之后约 10 秒）。

5) 推理验证（后台调试页或命令行）。命令行方式：

```bash
# 另开终端，在项目目录下执行
TOKEN=$(./runtime/bin/python -c "from app.services import auth; print(auth.issue_session())")
curl -sS -X POST http://127.0.0.1:8001/admin/api/debug/run \
  -H "X-Admin-Token: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"mode":"predict","model":"uspto50k","smiles":"CC(=O)Oc1ccccc1C(=O)O","num_results":3}'
```

期望返回里包含 `"ok": true` 和候选反应列表，例如阿司匹林 top-1：
`CC(=O)Cl.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O`，`probability ≈ 0.975`。

> 想用对外接口 `POST /` 调用：先在后台「Key 管理」创建 API Key，再 `curl -H "X-API-Key: 你的Key"` 调
> `http://127.0.0.1:8001/`（参数见 README 第 7 节）。

---

## 4. 新用户全自动安装会自动兜底的问题（不需要手动处理）

- **macOS**
  - `start.sh` 兼容自带 bash 3.2（变量紧跟中文导致 `unbound variable` 的问题已改为 `${PORT}`）
  - `torch==2.2.2` / `torchvision==0.17.2` 走 PyPI 镜像（macOS 没有 `+cpu` 轮子，以前必挂）
  - 自动附加 `cryptography==44.0.2`（避免 x86_64 回退源码构建、便携 Python 没 Rust 卡死）
  - PyG 扩展取 `data.pyg.org/whl/torch-2.2.0+cpu` 里的 `macosx_11_0_x86_64` 轮子
- **Linux**
  - `install_url()` 正常打印带参数的直达安装链接
  - `--auto` 直接开始安装，无浏览器也不会一直停在「等待确认」
  - 识别 `manylinux` 轮子；torch 多线程分片下载到 `data/bootstrap/wheels/`，失败回退 pip 直连
- **GPU 版本选择 / Apple 芯片 MPS 自动兜底**
  - macOS 或 Linux 没有可用 NVIDIA GPU 时选了 GPU 版（`--mode=gpu` / 菜单选 2 / 网页选 GPU）：打印原因并**自动回退 CPU 版继续安装**，不会报错中断；后台「切换 GPU 版」不可用时直接置灰并提示，不会卸载当前可用版本；Linux 有 GPU 但 CUDA 轮子下载失败也自动改装 CPU 版
  - Apple 芯片 MPS：macOS 版 PyTorch 自带 MPS；真正的 Apple 芯片 Mac 上模型自动优先用 MPS（`cuda` → `mps` → `cpu`），加载时自检、遇到不支持算子或驱动异常自动回退 CPU 重试；Intel/黑苹果默认不自动启用（实测该环境 MPS 驱动不稳定）；`RETROSIN_DEVICE=cpu` 可固定 CPU；worker 日志显示 `推理设备：mps/cpu`
- **通用**
  - 模型 worker 加载失败会自动回收子进程并清 pid（不会残留占用 `8111` 导致下次 `address already in use`）
  - 模型卡片「环境缺失」可一键跳到「系统设置 → 运行环境」修复；接口返回 `503 ENV_NOT_READY`
  - 运行方式按环境自动选择（macOS / Linux 桌面托盘图标后台 / Linux 服务器后台且不弹浏览器 / 容器前台运行），详见第 1 节

---

## 5. 卸载安装 / 想重新清空再来一次

推荐用卸载脚本（交互确认，只删本项目下的固定目录）：

```bash
# 在项目目录（含 start.sh 的那一层）执行
./scripts/uninstall.sh                        # 停服务并删除 runtime/ 与 data/，保留 models/ 权重
./scripts/uninstall.sh --yes                  # 不询问直接卸载
./scripts/uninstall.sh --with-models          # 连 models/ 模型权重一起删除
./scripts/uninstall.sh --yes --with-models    # 不询问并连权重一起删除
```

脚本会先停掉本目录启动的菜单栏/托盘宿主、网关、模型 worker 与安装进程，再删 `runtime/`（便携 Python 与依赖）
和 `data/`（Web 设置、API Key、SQLite、日志）；**默认保留 `models/` 权重**，重新运行 `./start.sh` 时不用重新下载权重。
想手动清理也可以：

```bash
pkill -f "$PWD/runtime/" 2>/dev/null; pkill -f "$PWD/scripts/bootstrap.py" 2>/dev/null
rm -rf runtime data
./start.sh
```

---

## 6. 常见问题

| 现象 | 处理 |
|---|---|
| 下载慢 / 镜像超时 | 指定 `--mirror=tsinghua`（或 ustc / aliyun / tencent / pypi），或重跑（会复用已下载文件） |
| 提示端口 8001 被占用 | 先关掉占用程序，或在已装好后的后台「设置」里改端口；安装阶段可用 `lsof -nP -iTCP:8001` 查看占用进程 |
| 终端输出「安装器退出（代码 1）」 | 看 `data/bootstrap/bootstrap-py.error` 末尾 20 行与 `data/bootstrap/install.log` 最后几十行，常见为网络中断或磁盘空间不足 |
| 想在 Linux 上后台长跑 | 直接 `./start.sh` 会自动后台常驻（服务器/SSH 不弹浏览器，只打印地址）；也可显式 `./start.sh --background` 或 `--background --no-open`；配合 systemd 时可先用 `./start.sh --install=direct --mode=auto` 装完，之后用 `./start.sh --background` 启动，日志看 `data/gateway.log` |
| Linux 服务器打不开管理后台 / 远程访问 | 默认只监听 `127.0.0.1`。用 SSH 隧道：本地 `ssh -L 8001:127.0.0.1:8001 用户@服务器IP` 后打开 `http://127.0.0.1:8001/admin`；或 `./start.sh --host=0.0.0.0 --background`（等同 `RETROSIN_HOST=0.0.0.0`）后访问 `http://服务器IP:8001/admin`（注意防火墙/安全） |
| 选了 GPU 版但本机是 macOS / 没有 NVIDIA 显卡 | 不会失败：安装器说明原因后自动回退 CPU 版继续安装；管理后台切 GPU 版会置灰并提示。Apple 芯片 Mac 会自动尝试 MPS（失败回退 CPU），可用 `RETROSIN_DEVICE=cpu` 固定 CPU |
| 模型加载报 `503 ENV_NOT_READY` / 卡片显示「环境缺失」 | 说明依赖没装全：后台「设置 → 运行环境」点「补装运行环境 / 校验并修复环境」，或重新执行 `./start.sh --install=direct` |

---

## 7. 正版 macOS 能跑吗？

能，但 macOS 上任何机器都没有可用的 NVIDIA CUDA；Apple 芯片可自动尝试 MPS 加速（失败自动回退 CPU）：

| 机器 | 能否跑 | 说明 |
|---|---|---|
| 正版 Intel Mac（x86_64） | ✅ 开箱可用（CPU） | 与本机流程一致，装 CPU 版即可；检测到 NVIDIA 显卡也只会提示 macOS 不支持 CUDA；MPS 默认不自动启用 |
| 正版 Apple Silicon Mac（arm64） | ✅ 需 Rosetta 2 | `torch_scatter / torch_sparse / torch_cluster` 只有 `macosx_11_0_x86_64` 预编译轮子、没有 arm64 轮子（源码编译需 Xcode 工具链）。安装器自动使用 **x86_64 便携 Python + Rosetta 2**；先执行一次 `softwareupdate --install-rosetta --agree-to-license`，之后 `./start.sh --install=direct --mode=cpu` 即可；CPU 推理经过 Rosetta 会慢一些 |
| Apple 芯片想用 GPU（MPS） | ⚙️ 自动尝试，失败回退 CPU | macOS 版 PyTorch 自带 MPS；真正的 Apple 芯片 Mac 上模型自动按 `cuda → mps → cpu` 选设备，加载时先自检，不支持算子/驱动异常自动回退 CPU 重试；`RETROSIN_DEVICE=cpu` 固定 CPU、`RETROSIN_DEVICE=mps` 强制尝试 |
| NVIDIA GPU 加速 | ❌ 任何 macOS 都不行 | macOS 没有 NVIDIA 驱动与 CUDA；需要 GPU 请用 Linux / Windows（见第 8 节在 macOS 上测试 Linux 版） |
| 选 GPU 版但本机不支持 | ✅ 自动回退 CPU | 安装器提示原因并自动改装 CPU 版继续安装，不会失败；后台切 GPU 版按钮会置灰提示 |

另外，全新 Mac 若没有系统 Python，`start.sh` 的自举现在会按系统下载对应的 macOS 便携 Python（x86_64 / Apple 芯片走 Rosetta 的 x86_64）。

---

## 8. 在 macOS 上测试 Linux 版（可选）

Linux 与 macOS 的 `start.sh` 命令完全一样，但依赖轮子不同（macOS 没有 CUDA / manylinux），且 macOS 不能把 NVIDIA 显卡透传给虚拟机/容器。
想在这台 Mac 上验证 Linux 版，按能验证的范围选一种：

### 方式 A：Docker 容器（最快，验证 Linux 安装/推理全流程，CPU）

推荐直接用预构建镜像（GitHub Actions 自动发布到 ghcr.io，依赖已预装、启动无需安装）：

```bash
# 二选一：Docker Desktop（图形界面）或 colima（纯命令行、无需桌面）
brew install --cask docker
# 或：brew install colima docker && colima start --cpu 4 --memory 8

# 直接拉镜像运行（宿主机 8001 被占用时改为 -p 8002:8001）
docker run -d --name retrosyn-linux -p 8002:8001 \
  -v retrosyn-models:/app/models -v retrosyn-data:/app/data \
  ghcr.io/yijiu2025/retrosyn-infer:latest
docker logs -f retrosyn-linux   # 首次启动自动下载 uspto50k 权重并前台运行
```

Mac 浏览器访问 `http://127.0.0.1:8002/admin` 即可。完整说明（compose、环境变量、离线权重、本地构建）见 [`DOCKER.md`](DOCKER.md)。

若要在容器里从源码走一遍「自动安装」（验证 Linux 的安装器、便携 Python 下载、torch manylinux 轮子、网关与推理）：

```bash
docker run --rm -it --platform linux/amd64 -p 8002:8001 \
  -v "$PWD":/work -w /work ubuntu:22.04 bash
# 容器内执行（自动选择直接安装 + 前台运行；无需手动选菜单）：
apt-get update && apt-get install -y curl ca-certificates git
chmod +x start.sh scripts/*.sh
./start.sh --install=direct --mode=cpu --auto
```

- 容器内自动检测为无桌面环境：自动选择直接安装（无 TTY 也一样）、不弹浏览器、监听 `0.0.0.0`、前台运行（`--background` / `--tray` 会被忽略）；`-p 8002:8001` 映射后访问 `http://127.0.0.1:8002/admin`，无需再手动设置 `RETROSIN_HOST`。
- 容器里没有 NVIDIA 驱动与 `lspci`，所以 Linux 分支会走「未检测到 NVIDIA 显卡与 nvidia-smi」→ CPU 版；这验证的是** Linux 的菜单、便携 Python 下载、torch manylinux 轮子、网关与推理**。
- 权重下载可在容器里 `./runtime/bin/python scripts/download_model.py --model uspto50k`；或先拷进宿主机的 `models/`（挂载后容器里也能看到）。
- 用完 `exit` 退出容器；要清理就在宿主机删掉测试目录与容器。

### 方式 B：Linux 虚拟机（UTM / VirtualBox，验证 Linux 完整桌面/服务器体验）

```bash
brew install --cask utm             # 或 virtualbox
```

新建 x86_64 Ubuntu 22.04/24.04 虚拟机（这台机器是 Intel i5-13400F，虚拟化可用 `kern.hv_support=1`），在虚拟机里执行上面的 Linux 步骤。
虚拟机同样**没有 NVIDIA GPU 直通**，只能验证 CPU 路径。

### 方式 C：真 GPU（RTX 4070 + CUDA）只能裸机 Linux 或云主机

- Mac 上没有 NVIDIA 驱动，VM/容器也拿不到 CUDA；要验证 `--mode=gpu` / GPU 版 torch 的真实安装与推理，需要在**裸机 Linux**（双系统、U 盘 Ubuntu Live 试用也可，装好 NVIDIA 驱动 `nvidia-smi` CUDA ≥ 12.1）或一台 **Linux GPU 云服务器**上跑本仓库。
- 验证点：`nvidia-smi` 存在 → `./start.sh --install=direct` 菜单提示「检测到可用 NVIDIA GPU：…，推荐 GPU 版」→ 自动或选 2 装 `torch 2.2.2+cu121` → 后台「系统设置 → 运行环境」显示 CUDA 可用。
