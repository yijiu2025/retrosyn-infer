# GPU 加速与换装

首次安装会按本机情况自动选择：

- 检测到可用 NVIDIA GPU（驱动 CUDA ≥ 12.1）→ **首选 GPU 版 PyTorch**（约 2347 MB）；
- 没有可用 GPU → 自动装 **CPU 版 PyTorch**（约 193 MB，装完即可运行）；
- Apple 芯片 Mac → macOS 版 PyTorch 自带 **MPS**，模型加载时按 `cuda → mps → cpu` 自动选择，失败自动回退 CPU；Intel / 黑苹果默认不启用 MPS（可用 `RETROSIN_DEVICE=cpu|mps|auto` 强制）。

| 方案 | torch + torchvision（下载量） | 说明 |
| --- | --- | --- |
| CPU 版 | 约 193 MB | 无可用 GPU 时默认；可推理但较慢 |
| GPU 版 | 约 2347 MB | 有可用 GPU 时首选；需 NVIDIA GPU + 驱动 CUDA ≥ 12.1 |

参考：CPU 版装完后 `runtime/` 实测约 1.97 GB（torch 约 1.11 GB、scipy 116 MB、numpy 29 MB、rdkit 27 MB）。

## 运行中换装（不用重装整个环境）

入口：管理后台左侧 **「系统设置」** → 默认标签 **「运行环境」** → 「本机运行环境」卡片：

- **「安装 GPU 版（CUDA 12.1，约 2.3GB）」**：无可用 NVIDIA 显卡时按钮置灰并提示原因；
- **「卸载 GPU 版并回到 CPU 版」**：释放约 2.3 GB 磁盘。

底层由 `scripts/bootstrap.py --switch-torch cpu|gpu` 执行：先卸载现有 torch 系包，再装目标 torch 与对应 PyG 预编译扩展，**耗时数分钟**，期间不要关闭服务与安装进程。装完刷新「系统设置 → 运行环境」即可看到新变体。

::: tip 检测提示按平台区分
Windows / Linux 看 `nvidia-smi` 与驱动 CUDA 版本（Linux 缺驱动但 `lspci` 有 NVIDIA 卡时会单独提示缺驱动；Windows 还会兜底 `System32` / `NVIDIA Corporation\NVSMI` 路径）；macOS 没有 CUDA 驱动，检测到 NVIDIA 卡也只会提示「macOS 不支持 NVIDIA CUDA」，不会误报可用 GPU。
:::

::: warning 选错版本不会失败
无论 `--mode=gpu`、安装页选 GPU 版还是后台补装 GPU，macOS 或 Linux 无可用 NVIDIA GPU 时都会明确提示原因并**自动回退 CPU 版继续安装**（不留半装状态）；Linux 有 GPU 但轮子下载失败也会自动改装 CPU 版。
:::

换装后若加载模型仍走 CPU，请确认驱动 / 显存是否满足：RTX 4070 实测 `template_localization` 权重约占 3.7 GB 显存。

## 离线导入 GPU 安装包（不联网）

入口：**系统设置** → **「运行环境」** → 「本机运行环境」卡片 → **「导入 GPU 安装包（离线）」**。选择 `.zip` 或 wheel 所在目录 → 开始离线导入（二次确认）。导入前**先卸载正在运行的模型**（有模型已加载时接口返回 `409 MODELS_RUNNING`），期间不要关闭服务；`pip` 全程使用 `--no-index --only-binary=:all: --find-links <目录>`，不访问任何索引。

包要求（仅支持 **cp310 · win_amd64**，即 Windows 64 位 + Python 3.10）：

| 包 | 必需 | 文件名示例 |
| --- | --- | --- |
| torch | 必需 | `torch-2.2.2+cu121-cp310-cp310-win_amd64.whl` |
| torchvision | 必需 | `torchvision-0.17.2+cu121-cp310-cp310-win_amd64.whl` |
| torch_scatter | 推荐三件套齐全 | `torch_scatter-2.1.2+pt22cu121-cp310-cp310-win_amd64.whl` |
| torch_sparse | 推荐三件套齐全 | `torch_sparse-0.6.18+pt22cu121-cp310-cp310-win_amd64.whl` |
| torch_cluster | 推荐三件套齐全 | `torch_cluster-1.6.3+pt22cu121-cp310-cp310-win_amd64.whl` |

- 包形式：`.zip`（可含一层顶层目录 / 嵌套子目录）或 wheel 所在目录；
- PyG 三件套：包内含其中一个就必须三个都带且后缀为 `+pt22cu121`；完全不含则要求当前环境已装匹配的 GPU 版 PyG；
- **不支持**：非 cp310 / 非 Windows 的 wheel、`+cpu` 版 torch、其它 torch/CUDA 版本（本节点固定 `torch==2.2.2+cu121`），以及 cp39 的旧版 `gpu-pkgs.zip` 解压目录树（会明确报错并提示不兼容）。

## 模型显存需求

| 模型 | 预估内存 | 预估显存 |
| --- | --- | --- |
| `uspto50k` | 2.6 GB | 1.8 GB |
| `pistachio` | 10.5 GB | 5.0 GB |
| `uspto_full` | 10.5 GB | 5.0 GB |
| `forward_pistachio` | 4.0 GB | 3.0 GB |

加载前开启内存守卫（`memory_guard=true`，默认）：按实时可用内存 / 空闲显存判断，不足直接返回 `503 INSUFFICIENT_MEMORY` / `NO_GPU`，**不会启动进程**；余量内存 0.8 GB、显存 0.5 GB。更多见 [模型清单与资源需求](/reference/models)。
