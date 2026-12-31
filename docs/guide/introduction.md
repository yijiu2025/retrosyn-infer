# 简介

RetroSyn 模型服务（`retrosyn-infer`）是 RetroSyn 的**本地逆合成模型服务**（RSIP v1）：
单文件夹、零 `.env`、零环境变量配置，从 GitHub 拉取后双击脚本即可在线装好运行环境与依赖。

- 逆合成单步预测、多步路线搜索、正向可行性、独立正向预测、RDKit 化学工具
- 唯一对外接口：**`POST http://127.0.0.1:8001/`**，通过 `action` 参数区分服务（`/v1/*` 仅作内部兼容保留）
- 网关 `:8001` 秒起（不 `import torch`），模型常驻在独立 worker 子进程（`127.0.0.1:8111~8114`）
- 自带本机管理后台 `http://127.0.0.1:8001/admin`（模型管理 / Key 管理 / 接口文档 / 系统设置 / 日志等）
- 权重不入库：仓库不含 `runtime/`、`data/`、`models/`，这三项首次使用时自动生成或由你放入

> 版本口径：服务版本 **0.3.15**（`app/config.py` 的 `VERSION`，管理后台 / 健康检查显示这个）；安装器版本 **0.4.0**（`scripts/bootstrap.py` 的 `VERSION`，用于旧版本地环境与安装计划判断）。

## 它解决什么问题

逆合成模型（RetroChimera / ForwardChimera）体积大、依赖 PyTorch + PyG + RDKit，
在每台机器上从零装环境既慢又容易踩坑。本项目把「装环境、下权重、起服务、管 Key、看日志」
收进一个单文件夹：

1. 克隆仓库 → 运行 `start.bat` / `./start.sh`，安装器自动下载便携 Python 3.10、装依赖、选镜像；
2. 在管理后台一键下载 / 导入模型权重；
3. 管理后台签发 API Key，调用方只用 `POST http://127.0.0.1:8001/`。

## 能力一览

| 能力 | 说明 |
| --- | --- |
| 单步逆合成预测 | `action: predict`，输入产物 SMILES 返回候选前体与分数 |
| 多步路线搜索 | `action: infer` + `mode: search`，返回多步合成路线 |
| 独立正向预测 | `action: forward`（需 `forward_pistachio` 模型） |
| 路线可行性评分 | `action: feasibility`（需 `forward_pistachio` 模型） |
| 化学工具 | `chem/parse` / `chem/depict` / `chem/descriptors`（RDKit） |
| 异步作业 | `jobs` / `job` / `job/cancel` / `job/events` |
| 多模型常驻 | 每个模型一个 worker 子进程，按需加载 / 卸载 / 设为默认 |
| 管理后台 | 模型管理、安装模型、Key 管理、接口文档、模型调试、日志、系统设置 |
| 共享算力（可选） | 默认开启、无需登录；登录云端账号后换发账号节点凭证（贡献计积分） |
| 安装器 | Windows / Linux / macOS 统一入口，支持终端直装 / 网页安装页 / 跳过；GPU 版按需换装 |
| Docker 镜像 | GitHub Actions 自动构建，Docker Hub + GHCR 双库公开可拉（`linux/amd64` CPU 版） |

## 技术栈

Python 3.10（便携版）+ FastAPI + PyTorch 2.2.2（CPU / CUDA 12.1）+ PyG + RDKit。

端口：**8001**（网关；模型 worker 占 `8111~8114`）。

## 相关仓库

| 项目 | 定位 | 说明 |
| --- | --- | --- |
| [retrosyn](https://github.com/yijiu2025/retrosyn) | 根仓库 / 更新分发 | 总仓库：`endpoint.json` 更新分发、部署脚本、项目文档 |
| [retrosyn-backend](https://github.com/yijiu2025/retrosyn-backend) | 云端后端 | Fastify 后端：账号、设备节点注册、算力调度与结果回写 |
| [retrosyn-web](https://github.com/yijiu2025/retrosyn-web) | 前端 | Vue 3 + Tauri 2 的有机合成逆合成工作台 |
| [CoreFlow](https://github.com/yijiu2025/CoreFlow) | 管理后台 / SSO 框架 | 本项目管理后台与账号体系所用框架 |

::: tip 想先跑起来？
直接看 [快速开始](/guide/quick-start)（Windows 双击 `start.bat`；Linux / macOS 一条 `./start.sh`；Docker 一行 `docker run`）。
:::
