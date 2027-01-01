# Docker 部署

容器镜像由 GitHub Actions 自动构建，**同时推送到 Docker Hub 与 GitHub Container Registry**，两个库都公开、匿名可拉（`linux/amd64`，CPU 版 PyTorch）：

| 仓库 | 镜像 | 标签 |
| --- | --- | --- |
| Docker Hub（国内通常更快） | `docker.io/qirly/retrosyn-infer` | `latest`（main）/ `vX.Y.Z`（tag）/ `sha-<短提交>` |
| GitHub Container Registry | `ghcr.io/yijiu2025/retrosyn-infer` | 同左 |

```bash
# 任选其一
docker pull docker.io/qirly/retrosyn-infer:latest
docker pull ghcr.io/yijiu2025/retrosyn-infer:latest
```

镜像基于 `python:3.10-slim-bookworm`，构建时已预装全部依赖（PyTorch 2.2.2 CPU、PyG 扩展、RDKit、FastAPI 等，版本取自 `scripts/bootstrap.py` 同一份依赖清单），容器启动**不需要**再在线装环境。

## 快速开始

### docker run

```bash
docker run -d --name retrosyn-infer \
  -p 8001:8001 \
  -v retrosyn-models:/app/models \
  -v retrosyn-data:/app/data \
  --restart unless-stopped \
  docker.io/qirly/retrosyn-infer:latest

# 看日志 / 探活
docker logs -f retrosyn-infer
curl http://127.0.0.1:8001/v1/health
```

启动后打开 `http://127.0.0.1:8001/admin`，首次进入设置管理密码；容器默认已自动下载并加载 `uspto50k`，等 **「模型管理」** 里状态为 `ready` 即可调用 `POST /` 或在 **「模型调试」** 页测试。若启动时用 `RETROSIN_AUTO_DOWNLOAD_MODELS=none` 跳过了自动下载，到 **「安装模型」** 页直接点「在线下载」下载并部署（或「选择 zip 导入」离线部署）即可。

### docker compose

仓库根目录自带 `docker-compose.yml`：

```bash
docker compose pull
docker compose up -d
docker compose ps
docker compose logs -f
```

### 容器内的自动行为

入口 `docker/entrypoint.sh` 与 `start.sh` / `app/envprobe.py` 会自动识别容器环境（`/.dockerenv`、`/run/.containerenv`、cgroup 标记或 `RETROSIN_CONTAINER=1`），**不需要**手动传参：

| 项目 | 容器内行为 |
| --- | --- |
| 运行方式 | 前台运行，PID 1 为网关，标准输出直出 `docker logs`；`--background` / `--tray` 被忽略 |
| 监听地址 | 默认 `0.0.0.0:8001`（`docker run -p 8001:8001` 即可访问；显式 `RETROSIN_HOST` / `--host` 优先） |
| 浏览器 / 托盘 | 不打开浏览器、不创建托盘图标，启动日志直接打印访问地址 |
| 模型权重 | 首次启动自动下载 `RETROSIN_AUTO_DOWNLOAD_MODELS` 指定模型（默认 `uspto50k`，约 272 MB）；已安装的自动跳过 |
| 数据目录 | `/app/data`（SQLite 设置、管理密码、API Key、日志） |

首次启动日志会出现类似 `uspto50k 12.3/271.7 MB 4.5% 2.1 MB/s` → `下载完成` → `校验 MD5 通过` → `[完成] uspto50k 已安装` → `启动配置：0.0.0.0:8001` 的进度行。

## 环境变量

| 变量 | 默认值（容器） | 说明 |
| --- | --- | --- |
| `RETROSIN_HOST` | `0.0.0.0` | 监听地址 |
| `RETROSIN_PORT` | `8001` | 网关端口（同时用于 HEALTHCHECK） |
| `RETROSIN_MODELS_DIR` | `/app/models` | 模型权重目录 |
| `RETROSIN_AUTO_DOWNLOAD_MODELS` | `uspto50k` | 首次启动自动下载的模型，逗号分隔（`uspto50k,pistachio`）；`none` 关闭 |
| `RETROSIN_DEVICE` | 自动 | 推理设备 `cpu` / `auto`；镜像只带 CPU 版 PyTorch |
| `RETROSIN_MODEL_PROXY` | 空 | 模型下载代理（如 `http://host.docker.internal:7897`） |
| `RETROSIN_CONTAINER` | 自动识别 | 强制标记为容器环境（`1` 生效） |

其余用户配置（默认模型、共享算力、API Key、限额等）都在管理后台「系统设置」中修改，持久化在 `/app/data` 卷内，不需要环境变量。

## 持久化与离线权重

- `retrosyn-models`（`/app/models`）：模型权重，`uspto50k` 约 272 MB 起；删除该卷后下次启动会重新下载。
- `retrosyn-data`（`/app/data`）：数据库（含管理密码与 API Key）、日志、规则缓存；**升级镜像时务必保留**。

不联网机器的两种预置方式：

```bash
# 方式 A：把本机已下载好的 models/ 整个挂进容器
docker run -d --name retrosyn-infer -p 8001:8001 \
  -v /data/retrosyn/models:/app/models \
  -v /data/retrosyn/data:/app/data \
  -e RETROSIN_AUTO_DOWNLOAD_MODELS=none \
  docker.io/qirly/retrosyn-infer:latest

# 方式 B：已有 zip 时进容器导入（不会重新下载；需先把 zip 挂进 /tmp/models）
docker exec -it retrosyn-infer python scripts/download_model.py \
  --model uspto50k --from-zip /tmp/models/retrochimera_uspto50k.zip --models-dir /app/models
```

## 远程访问与安全

- 只给本机用：`-p 127.0.0.1:8001:8001`。
- 局域网 / 服务器：`-p 8001:8001`，访问 `http://服务器IP:8001/admin`；公网请放在 TLS 反向代理（Nginx / Caddy）之后并限制来源 IP。
- 默认 `api_key_required=true`：`POST /` 与 `/v1/*` 需带 `Authorization: Bearer <API Key>`（`/v1/health` 与 `/admin` 除外）；`/docs` 与 `/openapi.json` 默认关闭。
- 在「Key 管理」里新建 API Key；不再需要时停用或删除。

## 本地构建镜像

```bash
docker build -t retrosyn-infer:local .
docker run -d --name retrosyn-infer -p 8001:8001 \
  -v retrosyn-models:/app/models -v retrosyn-data:/app/data \
  retrosyn-infer:local
```

或取消 `docker-compose.yml` 中 `build:` 注释后 `docker compose up -d --build`。

可覆盖的构建参数（默认值见 `Dockerfile` 顶部）：`PYTORCH_INDEX`（`https://download.pytorch.org/whl/cpu`）、`PYG_INDEX`（`https://data.pyg.org/whl/torch-2.2.0+cpu.html`）、`TORCH_VERSION`（`2.2.2+cpu`）、`TORCHVISION_VERSION`（`0.17.2+cpu`）。国内网络可加速：

```bash
docker build \
  --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
  --build-arg PYTORCH_INDEX=https://mirror.sjtu.edu.cn/pytorch-wheels/cpu \
  -t retrosyn-infer:local .
```

::: warning GPU 说明
当前镜像为 **CPU 版**（适配所有 Docker 主机，不需要 NVIDIA Container Toolkit）。需要 GPU 推理请在宿主机上直接部署 GPU 版（见 [GPU 加速与换装](./gpu)），镜像不提供 CUDA 轮子。
:::

## 不构建镜像：在通用 Linux 容器内跑源码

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

容器检测到无桌面会话后自动选择「直接安装 + 前台运行 + 监听 0.0.0.0」，首次安装生成容器内 `runtime/`（约 2 GB）；需要持久化时把 `runtime/`、`models/`、`data/` 一并挂到宿主机。

## 故障排查

| 现象 | 处理 |
| --- | --- |
| 容器启动后立刻退出 | `docker logs retrosyn-infer` 看退出原因；确认端口未被占用、模型目录可写 |
| 日志停在模型下载 | 首次需下约 272 MB；网络慢时设 `RETROSIN_AUTO_DOWNLOAD_MODELS=none` 跳过，之后在后台「安装模型」页直接在线下载并部署，或按上文离线挂载 |
| 打不开 `/admin` | 确认带了 `-p 8001:8001`；`curl http://127.0.0.1:8001/v1/health` 应返回 `{"status":"ok",...}`；容器内监听应为 `0.0.0.0` |
| HEALTHCHECK 一直 unhealthy | 模型未就绪时 `/v1/health` 仍应 200；看 `docker logs` 确认网关是否起来；镜像内置每 30 秒探测一次 |
| 日志出现「模型自动下载失败」 | 服务仍会启动；稍后在后台「模型管理 → 安装模型」重试，或 `docker exec ... python scripts/download_model.py --model uspto50k --proxy http://宿主机代理IP:端口` |
| 忘记管理密码 / 想重置数据 | 重置数据：`docker compose down -v` 删卷重建；保留数据只重置密码：`docker exec retrosyn-infer python scripts/reset-admin-password.py --reset` |

完整版（含实测验证记录）见仓库内 [`docs/DOCKER.md`](https://github.com/yijiu2025/retrosyn-infer/blob/main/docs/DOCKER.md)。
