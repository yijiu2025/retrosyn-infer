# Docker 部署（容器运行 RetroSyn 模型服务）

本文档覆盖三种容器部署方式，命令均以 `retrosyn-infer` 为服务名、`8001` 为网关端口：

1. **使用 GitHub Container Registry（ghcr.io）或 Docker Hub（docker.io/qirly）镜像**（推荐，镜像由 GitHub Actions 自动构建，双库同步）
2. **本地构建镜像**
3. **在通用 Linux 容器内直接运行 `./start.sh` 自动安装部署**（不依赖预构建镜像）

## 1. 镜像来源与自动构建

仓库已配置 [`.github/workflows/docker.yml`](../.github/workflows/docker.yml)：推送到 `main`、推送版本 tag（`v*`）或在 Actions 页面手动触发时，自动构建 `linux/amd64` 镜像，**同时推送到 GitHub Container Registry 与 Docker Hub**：

| 仓库 | 镜像 | 标签 |
| --- | --- | --- |
| GitHub Container Registry | `ghcr.io/yijiu2025/retrosyn-infer` | `latest`（main）/ `vX.Y.Z`（tag）/ `sha-<短提交>` |
| Docker Hub | `docker.io/qirly/retrosyn-infer` | `latest`（main）/ `vX.Y.Z`（tag）/ `sha-<短提交>` |

- 两个库都是 **public**，匿名字典可直接 `docker pull`（Docker Hub 无需登录）。
- Docker Hub 推送用仓库 secrets `DOCKERHUB_USERNAME`（`qirly`）/ `DOCKERHUB_TOKEN`（与 `oauth-web` 的 `docker-publish.yml` 同一账号）；GHCR 用 `secrets.GITHUB_TOKEN`，无需额外配置。
- 已发布版本示例：`docker.io/qirly/retrosyn-infer:latest`（首次构建 2027-01-01，≈518 MB）。

镜像基于 `python:3.10-slim-bookworm`，构建时已预装全部依赖（PyTorch 2.2.2 CPU、PyG 扩展、RDKit、FastAPI 等，版本取自 `scripts/bootstrap.py` 的同一份依赖清单），容器启动无需再在线安装。

首次拉取公开镜像（两个库均匿名可拉）：

```bash
# GitHub Container Registry
docker pull ghcr.io/yijiu2025/retrosyn-infer:latest

# Docker Hub（国内网络通常更快）
docker pull docker.io/qirly/retrosyn-infer:latest
```

## 2. 快速开始

### 2.1 docker run

```bash
docker run -d --name retrosyn-infer \
  -p 8001:8001 \
  -v retrosyn-models:/app/models \
  -v retrosyn-data:/app/data \
  --restart unless-stopped \
  ghcr.io/yijiu2025/retrosyn-infer:latest
# 也可把镜像换成 docker.io/qirly/retrosyn-infer:latest

# 查看启动日志与健康状态
docker logs -f retrosyn-infer
curl http://127.0.0.1:8001/v1/health
```

启动后浏览器打开 `http://127.0.0.1:8001/admin`，首次进入设置管理密码；「模型管理」中 `uspto50k` 状态为 ready 后即可在「调试」页测试，或按 README 第 7 节调用 `POST http://127.0.0.1:8001/`。

### 2.2 docker compose

仓库根目录自带 [`docker-compose.yml`](../docker-compose.yml)：

```bash
docker compose pull
docker compose up -d
docker compose ps
docker compose logs -f
```

### 2.3 查看进度、访问地址与自动运行

- **看进度 / 日志**：`docker logs -f retrosyn-infer`。首次启动先自动下载模型，下载进度在日志中刷新（如 `uspto50k 12.3/271.7 MB 4.5% 2.1 MB/s`），完成后依次出现 `下载完成：…`、`校验 MD5 … 通过`、`[完成] uspto50k 已安装：…`、`启动配置：0.0.0.0:8001…`、`非回环监听：…`。容器内不需要也无法交互选择安装方式（依赖已预装）。
- **Web 访问地址**：启动日志会打印 `http://127.0.0.1:8001/admin`（容器内端口 8001）以及容器环境提示；若用 `-p 8002:8001` 映射到其他宿主端口，宿主机改访问 `http://127.0.0.1:8002/admin`。
- **自动运行**：镜像入口自动下载模型后前台启动网关，`docker run -d` 即后台常驻；`--restart unless-stopped`（compose 已默认）使容器异常退出或宿主机重启后自动拉起。宿主机重启后 Docker 服务需自启：`sudo systemctl enable --now docker`。停止 / 重启：`docker stop retrosyn-infer` / `docker restart retrosyn-infer`。

## 3. 容器内的自动行为

容器入口 [`docker/entrypoint.sh`](../docker/entrypoint.sh) 与 `start.sh` / `app/envprobe.py` 会自动识别容器环境（`/.dockerenv`、`/run/.containerenv`、cgroup 标记或 `RETROSIN_CONTAINER=1`），无需手动指定参数：

| 项目 | 容器内行为 |
| --- | --- |
| 运行方式 | 前台运行，PID 1 为 Python（网关），标准输出直出 `docker logs`；`--background` / `--tray` 会被忽略（容器主进程必须保持前台） |
| 监听地址 | 默认 `0.0.0.0:8001`，`docker run -p 8001:8001` 即可从宿主机访问（显式 `RETROSIN_HOST` / `--host` 优先） |
| 浏览器 | 不尝试打开浏览器；启动日志打印访问地址（容器内 8001）与容器环境提示，宿主机按映射端口访问 |
| 托盘图标 | 不创建（容器无桌面会话）；有图形界面的系统才会显示托盘 / 菜单栏图标 |
| 模型权重 | 首次启动自动下载 `RETROSIN_AUTO_DOWNLOAD_MODELS` 指定模型（默认 `uspto50k`，约 272 MB）；已安装的模型自动跳过 |
| 数据目录 | `/app/data`（SQLite 设置、管理密码、API Key、日志） |

## 4. 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `RETROSIN_HOST` | `0.0.0.0`（容器内默认） | 监听地址 |
| `RETROSIN_PORT` | `8001` | 网关端口（同时用于 healthcheck） |
| `RETROSIN_MODELS_DIR` | `/app/models` | 模型权重目录 |
| `RETROSIN_AUTO_DOWNLOAD_MODELS` | `uspto50k` | 首次启动自动下载的模型，多个用逗号分隔（如 `uspto50k,pistachio`）；设为 `none` 关闭自动下载，改在管理后台「安装模型」页直接在线下载并部署（或选择 zip 导入） |
| `RETROSIN_DEVICE` | 自动 | 推理设备：`cpu` / `auto`；容器默认 CPU 版 PyTorch |
| `RETROSIN_MODEL_PROXY` | 空 | 模型下载代理（如 `http://host.docker.internal:7897`）；也可用 `--proxy` 手动执行下载脚本 |
| `RETROSIN_CONTAINER` | 自动识别 | 强制标记为容器环境（`1` 生效） |

其余用户配置（默认模型、共享算力、API Key 等）都在管理后台「系统设置」中修改，保存在 `/app/data` 卷内，不需要环境变量。

## 5. 持久化与离线权重

- `retrosyn-models`（`/app/models`）：模型权重，约 272 MB（`uspto50k`）起；删除该卷后下次启动会重新下载。
- `retrosyn-data`（`/app/data`）：数据库、管理密码、API Key、日志；**升级镜像时务必保留**。

离线 / 预置权重（不联网机器）：

```bash
# 方式 A：把本机已下载好的 models/ 目录整体挂载进容器
docker run -d --name retrosyn-infer -p 8001:8001 \
  -v /data/retrosyn/models:/app/models \
  -v /data/retrosyn/data:/app/data \
  -e RETROSIN_AUTO_DOWNLOAD_MODELS=none \
  ghcr.io/yijiu2025/retrosyn-infer:latest

# 方式 B：已有 zip 包时，进入容器导入（不会重新下载）
docker exec -it retrosyn-infer python scripts/download_model.py \
  --model uspto50k --from-zip /tmp/models/retrochimera_uspto50k.zip --models-dir /app/models
# 需先将 zip 挂载进容器：docker run ... -v /host/zip目录:/tmp/models:ro
```

## 6. 远程访问与安全

- 本机使用：`-p 127.0.0.1:8001:8001`（只暴露给本机）。
- 局域网 / 服务器：`-p 8001:8001`，访问 `http://服务器IP:8001/admin`；公网请置于 TLS 反向代理（Nginx / Caddy）之后并限制来源 IP。
- 不需要 API Key 的场景请在后台「Key 管理」中创建 Key；默认 `api_key_required=true`，`POST /` 与 `/v1/*` 需携带 `Authorization: Bearer <API Key>`（`/v1/health` 与 `/admin` 除外）。

## 7. 本地构建镜像

```bash
docker build -t retrosyn-infer:local .
docker run -d --name retrosyn-infer -p 8001:8001 \
  -v retrosyn-models:/app/models -v retrosyn-data:/app/data \
  retrosyn-infer:local
```

或直接使用 compose 中的构建段：取消 `docker-compose.yml` 里 `build:` 的注释后执行 `docker compose up -d --build`。

可覆盖的构建参数（默认值见 `Dockerfile` 顶部）：

| 参数 | 默认值 |
| --- | --- |
| `PYTORCH_INDEX` | `https://download.pytorch.org/whl/cpu` |
| `PYG_INDEX` | `https://data.pyg.org/whl/torch-2.2.0+cpu.html` |
| `TORCH_VERSION` | `2.2.2+cpu` |
| `TORCHVISION_VERSION` | `0.17.2+cpu` |

国内网络构建可同时指定 PyTorch 索引与 PyPI 镜像加速：

```bash
docker build \
  --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
  --build-arg PYTORCH_INDEX=https://mirror.sjtu.edu.cn/pytorch-wheels/cpu \
  -t retrosyn-infer:local .
```

**GPU 说明**：当前镜像为 CPU 版（适配所有 Docker 主机，无需 NVIDIA Container Toolkit）。需要 GPU 推理时请按 README 第 8 节在宿主机直接部署 GPU 版；镜像中的 `RETROSIN_DEVICE=cpu` 为默认值，不提供 CUDA 轮子。

## 8. 在通用 Linux 容器内直接部署（不构建镜像）

不要求预构建镜像，直接把源码挂进任意 Linux 容器执行 `./start.sh`，容器检测到无图形桌面后自动选择「直接安装 + 前台运行」：

```bash
docker run --rm -it --platform linux/amd64 \
  -p 8001:8001 \
  -v "$PWD":/work \
  ubuntu:22.04 bash -lc '
    apt-get update && apt-get install -y curl ca-certificates &&
    cd /work && chmod +x start.sh scripts/*.sh &&
    ./start.sh --install=direct --mode=cpu --auto --no-open
  '
```

- `--no-open` 与容器检测共同保证不尝试打开浏览器；`RETROSIN_HOST` 自动设为 `0.0.0.0`，通过 `-p 8001:8001` 映射访问 `http://127.0.0.1:8001/admin`。
- 安装过程中终端实时输出进度（便携 Python 约 35 MB + 依赖），安装完成后直接在前台启动网关；`Ctrl+C` 停止容器。
- 首次安装会生成容器内 `runtime/`（约 2 GB）；如需持久化 `runtime/`、`models/`、`data/`，把对应目录也挂载到宿主机。
- 此方式与在宿主机 `./start.sh` 的流程、依赖版本完全一致；镜像方式（第 2 节）省略了这一步安装，启动更快。

## 9. 故障排查

| 现象 | 处理 |
| --- | --- |
| 容器启动后退出 | `docker logs retrosyn-infer` 查看退出原因；确认端口未被占用，模型目录可写 |
| `docker logs` 停在模型下载 | 首次启动需下载约 272 MB 权重，网络慢时可设 `RETROSIN_AUTO_DOWNLOAD_MODELS=none` 跳过，之后在后台「安装模型」页直接在线下载并部署，或用第 5 节离线挂载 |
| 无法访问 `http://127.0.0.1:8001/admin` | 确认启动命令带 `-p 8001:8001`；`curl http://127.0.0.1:8001/v1/health` 应返回 `{"status":"ok",...}`；容器内监听地址应为 `0.0.0.0` |
| 健康检查一直 unhealthy | 模型尚未加载完成时 `/v1/health` 仍应返回 200；查看 `docker logs` 确认网关是否启动；镜像内置 `HEALTHCHECK` 每 30 秒探测一次 |
| 启动日志出现「模型自动下载失败」 | 服务仍会启动；稍后在管理后台「模型管理」→「安装模型」页点「在线下载」重试，或执行 `docker exec retrosyn-infer python scripts/download_model.py --model uspto50k --models-dir /app/models --proxy http://宿主机代理IP:端口` |
| 需要修改管理密码 / 重置数据 | 重置数据：删除 `retrosyn-data` 卷（`docker compose down -v`）后重建；保留数据重置密码：`docker exec retrosyn-infer python scripts/reset-admin-password.py --reset` |

## 10. 验证记录

实测环境：Linux x86_64 容器（Docker 29.5.2，`python:3.10-slim-bookworm` 基础镜像），使用国内 PyPI 镜像构建。

| 检查项 | 结果 |
| --- | --- |
| 镜像构建 | `docker build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple -t retrosyn-infer:test .` 成功，耗时约 7 分钟，镜像大小 2.39 GB；镜像内 `python scripts/bootstrap.py --check` 返回 `"ready": true` |
| 容器启动与健康检查 | `docker run -d -p 8001:8001 ...` 启动后 `GET /v1/health` 返回 `200`，`{"status":"ok","service":"retrosyn-infer","version":"0.3.15","auth_required":true}`；`docker inspect` 健康状态 `healthy` |
| 模型自动下载与预加载 | 首次启动自动下载 `uspto50k`（271.7 MB，MD5 校验通过、解压至 `/app/models/retrochimera_uspto50k`，耗时约 80 秒），网关自动预加载该模型并对外可用 |
| API Key 与推理 | 创建 API Key 后 `POST /` `action=predict` 输入 `CC(=O)Oc1ccccc1C(=O)O` 返回 `ok=true`，top-1 为 `CC(=O)Cl.O=C(O)c1ccccc1O`（`CC(=O)Cl.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O`，p≈0.904） |
| 容器内 `./start.sh` | 以 `./start.sh --background --no-open` 启动时自动识别容器环境：忽略 `--background`、前台 PID 1 运行、监听 `0.0.0.0`、不打开浏览器、不创建托盘，网关 `/v1/health` 返回 200 |
| Compose 配置 | `docker-compose.yml` 通过 YAML 解析校验，服务、端口映射、卷与健康检查字段与镜像 `HEALTHCHECK` 一致 |

> 说明：GHCR 镜像推送由 GitHub Actions 完成，本次改动推送到 `main` 后首次构建的结果可在仓库 Actions 页面的 `docker` 工作流查看。
