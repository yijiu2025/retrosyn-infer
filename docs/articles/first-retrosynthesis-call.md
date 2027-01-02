---
title: 从零完成第一次逆合成调用：安装、下载权重、加载与 curl
description: 照着做就能在本地看到阿司匹林的候选前体与多步合成路线，并顺手掌握 403 / 503 / 400 三类常见错误的排查顺序。
outline: [2, 3]
---

# 从零完成第一次逆合成调用：安装、下载权重、加载与 curl

这篇是实操路线：从克隆仓库开始，到用 `curl` 拿到阿司匹林的逆合成预测结果。全程不需要手写配置文件，也不需要提前装 Python。

## 第一步：把服务跑起来

按你的系统选一条：

::: code-group

```powershell [Windows]
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
# 双击 start.bat，在浏览器确认页点击「确定安装」
```

```bash [Linux / macOS]
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
chmod +x start.sh scripts/*.sh
./start.sh --install=direct --mode=auto
```

```bash [Docker]
docker run -d --name retrosyn-infer -p 8001:8001 \
  -v retrosyn-models:/app/models -v retrosyn-data:/app/data \
  --restart unless-stopped \
  docker.io/qirly/retrosyn-infer:latest
```

:::

安装器会自动准备便携 Python 3.10、挑选国内镜像装依赖，并在检测到 NVIDIA GPU 时安装 CUDA 12.1 对应的 PyTorch。CPU 版装好后也可以在后台「运行环境」一键换装 GPU 版。

装完打开 `http://127.0.0.1:8001/admin`，首次进入需要设置管理密码。

## 第二步：准备模型权重

仓库不带权重。登录管理后台后进入「安装模型」页，找到默认模型 `uspto50k`（约 272 MB），点「在线下载」。后台会自动完成下载、分片校验、MD5 校验并部署到权重目录；官方源不可用时会回退到 ModelScope。

如果你手里已经有 zip 包，也可以点「选择 zip 导入」离线部署。

::: tip 目录层级别套娃
解压后的目录应形如 `models/retrochimera_uspto50k/models.json`。多套一层同名目录是最常见的部署错误，管理后台会替你检查这一点。
:::

## 第三步：加载模型

进入「模型管理」页，对 `uspto50k` 点「加载」，等待状态变为 `ready`。

这里会触发内存守卫检查：如果当前可用内存或显存不足以容纳预估需求加余量（内存 0.8 GB、显存 0.5 GB），加载会被拒绝并给出橙色提示。此时先释放其他占用，或改用更小的模型，不要反复重试。

确认模型已经就绪的最直接方式：

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "models/available"}'
```

`models` 数组里应出现 `uspto50k`。

## 第四步：创建 API Key

第一次进入后台时系统会生成一个默认 Key，完整内容只显示一次，请及时复制保存。

需要更多 Key 时进入「Key 管理」页新建：给 Key 起一个可辨认的名字（例如按项目或调用方），设置启用状态与配额。列表支持按名称搜索与分页，Key 较多时也能快速定位。

所有请求都通过下面两种头之一携带 Key：

```http
Authorization: Bearer sk-rs-你的Key
X-API-Key: sk-rs-你的Key
```

## 第五步：发起第一次单步预测

用阿司匹林 `CC(=O)Oc1ccccc1C(=O)O` 作为目标产物：

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{
    "action": "predict",
    "smiles": "CC(=O)Oc1ccccc1C(=O)O",
    "num_results": 5
  }'
```

成功时返回的 JSON 顶层包含 `ok: true`、`mode: "predict"` 与 `result.reactions`，其中就是候选前体及各自分数。`elapsed_ms` 是端到端耗时，`queue_ms` 能看出是否经历排队。

也可以不手动指定模型：默认模型会接手请求，前提是它已经处于 `ready` 状态。

## 第六步：试试多步路线搜索

把 `action` 换成 `infer` 并加上 `mode: "search"`：

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{
    "action": "infer",
    "mode": "search",
    "smiles": "CC(=O)Oc1ccccc1C(=O)O",
    "preset": "fast",
    "max_routes": 3,
    "time_limit": 60
  }'
```

`preset` 提供了几个开箱即用的参数档位：`fast` 是上游 CLI 等价默认值，`balanced` 更偏复杂度启发，`broad` 覆盖更广，`verified` 会在快速模式基础上叠加正向模型过滤。想自己调参时再逐个覆盖 `time_limit`、`max_tokens` 之类的字段即可。

如果不想同步等结果，可以用 `action: "jobs"` 提交异步作业，再用 `action: "job"` 查询快照，或用 `action: "job/events"` 订阅 SSE 进度。

## 顺手验证化学工具

不需要模型权重也能调用 RDKit 工具：

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-你的Key" \
  -d '{"action": "chem/descriptors", "smiles": ["CC(=O)Oc1ccccc1C(=O)O"]}'
```

## 常见问题速查

| 现象 | 大概率原因 | 处理顺序 |
| --- | --- | --- |
| `403 MODEL_NOT_READY` | 权重装好了但目标模型没加载 | 先查 `models/available`，再到「模型管理」点加载 |
| `503 INSUFFICIENT_MEMORY` / `NO_GPU` | 可用内存或显存不够余量 | 释放占用或换 `uspto50k`；不要连续重试 |
| `400 BAD_CONTENT_TYPE` | 少了 `Content-Type: application/json` 或用了表单 | 改成 JSON 请求体 |
| `401` / Key 被拒 | Key 未启用、复制不完整或用了别的 Key | 到「Key 管理」核对前缀与启用状态 |
| 首次加载很慢 | 规则缓存尚未命中 | 可用 `scripts/build_rule_cache.py` 预热，或耐心等待一次 |

更多细节可以对照：

- [快速开始](/guide/quick-start)
- [推理接口（POST /）](/reference/api)
- [FAQ 常见问题](/reference/faq)
- [多模型常驻与内存守卫](/articles/memory-guard-models)
