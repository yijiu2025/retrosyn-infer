# 镜像发布与双库推送

仓库的 `.github/workflows/docker.yml` 负责构建并推送 Docker 镜像。**同一次构建同时推两个库**：GitHub Container Registry（GHCR）与 Docker Hub，两者都是公开仓库、匿名可拉。

## 触发条件

```yaml
on:
  push:
    branches: [main]
    tags: ["v*"]
  workflow_dispatch:
```

- 推送到 `main`、打 `vX.Y.Z` 版本 tag、或在 Actions 页面手动触发都会构建；
- 同一分支并发推送时按 `docker-<ref>` 合并，`cancel-in-progress: true` 取消旧构建。

## 镜像名与标签

| 目标库 | 镜像 | 标签 |
| --- | --- | --- |
| GHCR | `ghcr.io/yijiu2025/retrosyn-infer` | `latest`（仅 main）/ 分支名 / `vX.Y.Z` / `sha-<短提交>` |
| Docker Hub | `docker.io/qirly/retrosyn-infer` | 同上 |

标签规则由 `docker/metadata-action@v5` 生成：

```yaml
tags: |
  type=raw,value=latest,enable={{is_default_branch}}
  type=ref,event=branch
  type=semver,pattern={{version}}
  type=sha,format=short
```

- `latest` 只跟随默认分支（main）；版本 tag 生成 `vX.Y.Z`（`semver.pattern={{version}}` 得到 `X.Y.Z`，`type=ref,event=tag` 也会带上 `vX.Y.Z`）；
- 每次构建都额外带一个 `sha-<7位提交>`，便于回溯某次提交对应的镜像；
- 构建平台固定 `linux/amd64`，缓存走 GitHub Actions cache（`type=gha`）。

## 必需的 Secrets

在 GitHub 仓库 **Settings → Secrets and variables → Actions** 配置：

| Secret | 值 | 说明 |
| --- | --- | --- |
| `DOCKERHUB_USERNAME` | `qirly` | Docker Hub 账号（与 `oauth-web` 的 `docker-publish.yml` 同一账号） |
| `DOCKERHUB_TOKEN` | Docker Hub Personal Access Token | 建议使用 **Read & Write** 权限的 PAT（不要用登录密码） |

GHCR 登录用内置 `secrets.GITHUB_TOKEN`，权限来自 workflow 的 `permissions: packages: write`，无需额外配置。

::: warning 令牌轮换
PAT 若曾在任何地方明文出现，请在 Docker Hub → Account settings → Security → Access tokens 中吊销并重新生成，然后**同步更新** `oauth-web` 与 `retrosyn-infer` 两个仓库的 `DOCKERHUB_TOKEN`。
:::

## 构建流程

1. `actions/checkout@v4` 取代码；
2. `docker/setup-buildx-action@v3` 启用 Buildx；
3. 分别登录 `ghcr.io`（`github.actor` + `GITHUB_TOKEN`）与 Docker Hub；
4. `metadata-action` 生成两库的 tags 与 labels；
5. `docker/build-push-action@v6` 以仓库根 `Dockerfile` 构建并推送（已预装全部依赖，Python 3.10-slim-bookworm + PyTorch 2.2.2 CPU + PyG + RDKit + FastAPI）。

构建参数（默认值见 `Dockerfile` 顶部）可通过 `build-args` 覆盖：`PIP_INDEX_URL`、`PYTORCH_INDEX`、`PYG_INDEX`、`TORCH_VERSION`、`TORCHVISION_VERSION`。

## 本地验证镜像

```bash
docker build -t retrosyn-infer:local .
docker run --rm -d --name retrosyn-infer-test -p 18001:8001 \
  -v retrosyn-models:/app/models -v retrosyn-data:/app/data retrosyn-infer:local
curl -fsS http://127.0.0.1:18001/v1/health
docker rm -f retrosyn-infer-test
```

## 发布后核对

```bash
# Docker Hub 标签列表（匿名）
curl -s "https://hub.docker.com/v2/repositories/qirly/retrosyn-infer/tags?page_size=10" | head -c 600

# 匿名拉取测试
docker pull docker.io/qirly/retrosyn-infer:latest
# GHCR（公开仓库匿名可拉）
docker pull ghcr.io/yijiu2025/retrosyn-infer:latest
```

镜像发布与「便携包 Release」是两条**独立**链路：`docker.yml` 只负责容器镜像，不创建 GitHub Release、不改 `endpoint.json`；发版流程见 [版本与发版](/engineering/release)。

## 与其他仓库的对照

| 仓库 | 镜像 | 发布 workflow | 触发 |
| --- | --- | --- | --- |
| `retrosyn-infer`（本仓库） | `ghcr.io/yijiu2025/retrosyn-infer` + `docker.io/qirly/retrosyn-infer` | `.github/workflows/docker.yml` | main / tag / 手动 |
| `oauth-web` | `ghcr.io/yijiu2025/oauth-web` + `docker.io/qirly/oauth-web` | `.github/workflows/docker-publish.yml` | tag `v*` / 手动 |
| `CoreFlow` | 仅 `ghcr.io/yijiu2025/CoreFlow` | `.github/workflows/release-docker.yml` | main / tag / 手动（含 compose 冒烟） |
| `retrosyn-backend` / `retrosyn-web` | 无 | — | — |

## 文档站部署（同仓库另一条 workflow）

`.github/workflows/docs-pages.yml` 在 `docs/**`、`README.md`、`README.en.md`、`package.json`、`package-lock.json` 或自身变更时运行：Node 22 → `npm ci` → `npm run docs:build`（`DOCS_BASE=/retrosyn-infer/`）→ 上传 `docs/.vitepress/dist` → `actions/deploy-pages@v4` 发布到 GitHub Pages（`https://yijiu2025.github.io/retrosyn-infer/`）。首次需在仓库 **Settings → Pages → Build and deployment → Source** 选「GitHub Actions」。
