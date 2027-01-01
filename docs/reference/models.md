# 模型清单与资源需求

共 4 个模型权重，**都不随仓库分发**（`models/` 已 gitignore），放到模型权重目录后即可在管理后台加载。默认目录是 `<仓库>/models/`，可在「安装模型」页修改。

| key | 类型 | 权重大小（下载 / 解压） | 预估内存 | 预估显存 | 首次加载（规则缓存命中） | 能力档 |
| --- | --- | --- | --- | --- | --- | --- |
| `uspto50k` | 逆向（单步预测 + 多步搜索） | 约 272 MB / 408 MB | 2.6 GB | 1.8 GB | 约 21 秒 | 1 |
| `pistachio` | 逆向（大规模） | 约 4019 MB / 4.4 GB | 10.5 GB | 5.0 GB | 约 98 秒 | 3 |
| `uspto_full` | 逆向（全量） | 约 4394 MB / 4.9 GB | 10.5 GB | 5.0 GB | 约 2~3 分钟 | 2 |
| `forward_pistachio` | 正向（独立 worker，端口 8114） | 约 797 MB / 875 MB | 4.0 GB | 3.0 GB | 约 5 秒 | — |

- 每个模型在**独立 worker 子进程**里常驻（`127.0.0.1:8111~8114`），网关 `:8001` 不 `import torch`，秒起。
- **默认不自动加载**（`lazy_load=false`）：请求未启动的模型直接 `403 MODEL_NOT_READY`；在「模型管理」点「加载」后才计入 `models/available`。
- `max_resident=3`（仅计逆向模型）：超出时自动卸载最久未用的非默认模型。
- **内存守卫**（`memory_guard=true`）：启动 worker 前按实时可用内存 / 空闲显存判断，不足直接 `503 INSUFFICIENT_MEMORY` / `NO_GPU`，**不会启动进程**；余量内存 0.8 GB、显存 0.5 GB。
- **首次启动自动推荐**：网关首次启动按硬件推荐首选自动设置「默认模型 / 预加载模型」，只执行一次，之后不覆盖你的选择。
- `forward_pistachio` 在独立进程（8114），只服务 `action=forward` / `feasibility` 以及 `use_forward_filter`，不作为可选逆合成模型。

## 权重目录结构

以 `uspto50k` 为例，解压后应是：

```text
models/
└─ retrochimera_uspto50k/
   ├─ models.json
   ├─ ...（权重文件）
```

**不要多套一层**（`retrochimera_uspto50k/retrochimera_uspto50k/` 是常见错误），也不要把 `.zip` 原样放进去。核对命令：`python scripts/download_model.py --list` 可直接看到安装状态。

## 获取方式

1. **管理后台「安装模型」页**（推荐）：直接对 4 个模型点「在线下载」并部署（自动下载、分片断点续传 + MD5 校验、可取消 / 续传、官方源不可用回退 ModelScope），或「选择 zip 导入」离线部署；
2. **命令行**：`./runtime/bin/python scripts/download_model.py --model uspto50k`（可选 `--proxy` / `--from-zip` / `--models-dir`）；
3. **ModelScope 国内备选**：官方源受限时自动回退（`qirly2025/*`）；也可自建镜像 `RETROSIN_MODEL_MIRROR`。

## 规则解析缓存

worker 首次加载规则库后会把解析结果缓存到 `data/rule_cache/rewrite-<指纹>.pkl`，可提前预热以缩短首次加载时间：

```bash
python scripts/build_rule_cache.py            # 全部已安装逆向模型
python scripts/build_rule_cache.py pistachio  # 指定模型
```

## 许可

模型权重按 **MIT** 分发；`core/` 上游源码保留其原始许可，详见仓库 `LICENSE` 与 `CONTRIBUTING.md`。
