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

> `--mode=gpu` 在没检测到可用 NVIDIA GPU 时会明确提示并回退 CPU 版（不会静默装错）。
> macOS 没有 NVIDIA 显卡驱动，所以 `gpu` 在 Mac 上一定回退 CPU 版。

### Linux

```bash
cd retrosyn-infer
chmod +x start.sh scripts/*.sh
./start.sh
```

Linux 交互终端检测到还没安装时会弹出菜单（10 秒内不输入默认 2）：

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

非交互环境（管道 / `nohup` / 无 TTY）不会弹菜单，默认走网页安装页；
服务器/无人值守请显式加 `--install=direct`（不带 `--mode` 时等同 `--mode=auto`，有 GPU 就装 GPU 版）或 `--auto`。

### 三种安装方式对照

| 方式 | 命令 | 说明 |
|---|---|---|
| 直接安装（推荐） | `--install=direct` 或 `--direct` | 不启动安装页、不需要浏览器；进度直接打印在终端；装完自动继续拉起服务；没有「关掉页面就取消」的心跳看门狗 |
| 网页安装页（默认） | `--install=web` | 起 `http://127.0.0.1:8001/` 安装确认页，点「确定安装」后下载；加 `--auto` 则不用点、启动即装 |
| 进管理后台 | `--install=skip` | 只装最小网关依赖（fastapi/uvicorn/rdkit 等，约 60 MB），先进入管理后台，再在「设置 → 运行环境」一键补装 PyTorch 与模型依赖 |

参数说明：

- `--mode=auto|gpu|cpu`：PyTorch 方案，`auto` = 有可用 GPU 时装 GPU 版否则 CPU；`gpu` = 强制 GPU 版（本机不可用时提示并回退 CPU）；`cpu` = 强制 CPU 版。直接安装时不给 `--mode` 会在终端里询问选哪个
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

---

## 3. 装完后的验证（建议按顺序做一遍）

```bash
# 1) 服务健康检查
curl http://127.0.0.1:8001/v1/health
# 期望: {"status":"ok","ok":true,"service":"retrosyn-infer",...}

# 2) 管理后台（浏览器打开，首次会让你设置管理密码）
open http://127.0.0.1:8001/admin          # macOS；Linux 用浏览器访问或 ssh 端口转发
```

3) 下载模型权重（全新克隆的仓库里 `models/` 是空的）。另开一个终端执行：

```bash
./runtime/bin/python scripts/download_model.py --model uspto50k
# 约 272 MB，自动选可用源（官方 figshare → 国内备选 ModelScope），带 MD5 校验与断点续传
```

也可以不走命令行：后台「安装模型」页面里点 `uspto50k` 的「下载」即可（同一套实现）；
已经有 zip 的情况可 `--from-zip 路径/retrochimera_uspto50k.zip` 或后台「导入」。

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
- **通用**
  - 模型 worker 加载失败会自动回收子进程并清 pid（不会残留占用 `8111` 导致下次 `address already in use`）
  - 模型卡片「环境缺失」可一键跳到「系统设置 → 运行环境」修复；接口返回 `503 ENV_NOT_READY`

---

## 5. 想重新清空再来一次

```bash
# 在项目目录（含 start.sh 的那一层）执行
# 停掉服务（如果还在跑）
pkill -f "app.launcher" 2>/dev/null; pkill -f "scripts/bootstrap.py" 2>/dev/null
# 清掉已安装的环境与运行数据（权重 models/ 保留）
rm -rf runtime data
# 重新开始
./start.sh
```

---

## 6. 常见问题

| 现象 | 处理 |
|---|---|
| 下载慢 / 镜像超时 | 指定 `--mirror=tsinghua`（或 ustc / aliyun / tencent / pypi），或重跑（会复用已下载文件） |
| 提示端口 8001 被占用 | 先关掉占用程序，或在已装好后的后台「设置」里改端口；安装阶段可用 `lsof -nP -iTCP:8001` 查看占用进程 |
| 终端输出「安装器退出（代码 1）」 | 看 `data/bootstrap/bootstrap-py.error` 末尾 20 行与 `data/bootstrap/install.log` 最后几十行，常见为网络中断或磁盘空间不足 |
| 想在 Linux 上后台长跑 | `tmux`/`screen` 里执行 `./start.sh --install=direct ...`；装完后服务本身前台常驻，可用 systemd 托管 |
| 模型加载报 `503 ENV_NOT_READY` / 卡片显示「环境缺失」 | 说明依赖没装全：后台「设置 → 运行环境」点「补装运行环境 / 校验并修复环境」，或重新执行 `./start.sh --install=direct` |
