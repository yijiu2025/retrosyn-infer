# 配置与数据目录

**零 `.env`、零用户环境变量**：所有用户可见配置都在管理后台「系统设置」与「模型管理」里修改，保存到 `data/infer.sqlite3` 的 `kv` 表。仅系统运行所需变量（UTF-8、启动器标记）由程序内部设置。

## 三层目录

| 目录 | 是否入库 | 说明 |
| --- | --- | --- |
| `runtime/` | 否（gitignore） | 首次安装生成的便携 Python 3.10 + 依赖（CPU 版约 1.97 GB，GPU 版再加约 2.3 GB） |
| `data/` | 否 | `infer.sqlite3`（配置、管理密码、API Key、用量）、日志、规则缓存、安装下载缓存 |
| `models/` | 否 | 模型权重（默认目录，可在「安装模型」页修改） |

备份 / 迁移带上 `data/` 与 `models/` 即可（权重可重新下载）；升级时**务必保留** `data/`。

## 数据文件

| 路径 | 内容 |
| --- | --- |
| `data/infer.sqlite3` | SQLite：`kv` 表存所有设置；管理密码哈希、API Key、用量与调用记录、作业、云端账号信息 |
| `data/rule_cache/rewrite-<指纹>.pkl` | 规则解析缓存（可删，自动重建） |
| `data/logs/worker-*.log` | 各模型 worker 子进程日志（8111~8114） |
| `data/launcher.log` | 启动器（托盘 / 后台守护）日志 |
| `data/gateway.log` | 网关日志 |
| `data/bootstrap/install.log` | 安装器日志（Windows 安装页启动） |
| `data/bootstrap/bootstrap-py.log` | `bootstrap.py` 日志 |
| `data/bootstrap/repair-status.json` | 环境修复进度（`percent / step / detail / error`） |
| `data/launcher.pid` | 后台模式 PID（`kill $(cat data/launcher.pid)` 停止） |

## 后台可调项（运行时配置 `kv`）

**模型与资源**（「模型管理」/「系统设置」）：

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `default_model` | `uspto50k` | 默认指派模型 |
| `preload_models` | `uspto50k` | 启动时预加载的模型 |
| `lazy_load` | `false` | 请求未启动模型时是否自动加载 |
| `max_resident` | `3` | 逆向模型常驻上限（超出卸载最久未用） |
| `idle_unload_s` | `0` | 闲置自动卸载秒数（0 = 关闭） |
| `memory_guard` | `true` | 加载前内存 / 显存守卫（不满足直接 503） |
| `local_models` | `[]` | 本地自定义模型清单 |
| `allow_model_switch` | `true` | 是否允许请求里用 `model` 指定已启动模型 |

**接入与安全**：

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `api_key_required` | `true` | 是否强制 API Key |
| `RETROSIN_PUBLIC_DOCS` | `false` | 是否公开 `/docs` 与 `/openapi.json`（即时生效） |
| `RETROSIN_PUBLIC_HEALTH_DETAIL` | `false` | `/v1/health` 是否返回详细信息 |
| `RETROSIN_KEY_RATE_PER_MIN` | `600` | 单 Key 每分钟请求上限 |
| `RETROSIN_KEY_MAX_CONCURRENT` | `4` | 单 Key 并发上限 |
| `RETROSIN_HOST` | `127.0.0.1`（容器 `0.0.0.0`） | 监听地址（重启生效） |
| `RETROSIN_PORT` | `8001` | 网关端口（重启生效） |
| `RETROSIN_MODELS_DIR` | `<仓库>/models` | 模型权重目录 |

**共享算力（默认开启，无需登录）**：

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `provider_enabled` | `true` | 是否参与社区算力共享 |
| `provider_server` | 跟随云端账号 | 共享算力服务器地址 |
| `provider_token` | 自动签发 | 节点凭证（匿名 / 登录后换发账号凭证） |
| `provider_idle_only` | `true` | 仅空闲时接单 |
| `provider_models` | — | 允许对外提供的模型 |
| `provider_max_concurrency` | `1` | 并发上限 |
| `provider_max_queue` | `0` | 排队缓冲（0~8） |
| `node_name` | 主机名 | 节点显示名 |

> 标注「重启生效」的项改完需重启服务；其余即时生效。页面上的「应用设置」还包含上报开关、更新检查等辅助项。

## 系统级环境变量（仅容器 / 命令行使用）

普通部署不需要设置；这些只用于容器、命令行参数或安装脚本：

| 变量 | 说明 |
| --- | --- |
| `RETROSIN_HOST` / `RETROSIN_PORT` | 容器与 `--host` / 端口覆盖 |
| `RETROSIN_MODELS_DIR` | 系统级模型目录覆盖（容器 `/app/models`、`--models-dir`） |
| `RETROSIN_AUTO_DOWNLOAD_MODELS` | 容器首次启动自动下载的模型，`none` 关闭 |
| `RETROSIN_DEVICE` | `cpu` / `mps` / `auto`（强制推理设备） |
| `RETROSIN_MODEL_PROXY` | 模型下载代理，如 `http://127.0.0.1:7897`；`direct` 强制直连，多个用 `;` 分隔 |
| `RETROSIN_MODEL_MIRROR` | 自建模型镜像地址 |
| `RETROSIN_CONTAINER` | 强制标记容器环境（`1`） |
| `RETROSIN_RULE_WORKERS` | 规则子进程数（内存紧张时可调小） |
| `RETROSIN_WORKER_PORT_BASE` | worker 端口基数（默认 8110，实际 8111~8114） |
| `RETROSIN_JOB_TTL_S` | 异步作业保留秒数（默认 3600） |

容器部署的完整环境变量表见 [Docker 部署](/guide/docker)。

## 重置

- 管理密码：`python scripts/reset-admin-password.py --new-password 新密码`（`--reset` 清除后重设，不影响 API Key 与用量）；
- 清空全部数据：停止服务后删除 `data/infer.sqlite3`（会同时丢失 Key 与用量）；
- 端口 / 监听地址：改后台设置或命令行 `--host` / `--port`。
