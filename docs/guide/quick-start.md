# 快速开始

三条路任选一条，都能在 10 分钟内看到逆合成预测结果。

## 路线 A：Windows（推荐）

```powershell
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
# 双击 start.bat，按浏览器里的「确定安装」即可
```

1. 双击 `start.bat` → 自动打开安装确认页 `http://127.0.0.1:8001/`；
2. 在页面上确认「计算模式 / 下载镜像 / 模型权重目录」，点 **「确定安装」**；
3. 等待进度跑完，自动跳转管理后台 `http://127.0.0.1:8001/admin`；
4. 首次进入设置管理密码 → 到 **「安装模型」** 页对 `uspto50k`（默认，272 MB）点 **「在线下载」**，后台直接下载、MD5 校验并部署到权重目录（无需命令行；也可「选择 zip 导入」离线部署）；
5. 到 **「模型管理」** 点 **加载**，等状态变成 `ready`；到 **「模型调试」** 页输入阿司匹林 `CC(=O)Oc1ccccc1C(=O)O` 即可看到预测。

## 路线 B：Linux / macOS

```bash
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer

chmod +x start.sh scripts/*.sh
./start.sh --install=direct --mode=auto     # 装环境并自动接续启动（CPU 约 6 分钟）
# 可选：也可不跑下一行，登录管理后台后在「安装模型」页直接点「在线下载」下载并部署
./runtime/bin/python scripts/download_model.py --model uspto50k   # 下载默认权重，约 272 MB
```

然后浏览器打开 `http://127.0.0.1:8001/admin`，后续步骤同路线 A 的第 4~5 步（**推荐在「安装模型」页直接在线下载并部署**，命令行与后台是同一套实现）。
`--install=direct` 时 `--mode` 可选 `auto`（自动）/ `gpu` / `cpu`。

## 路线 C：Docker

```bash
docker run -d --name retrosyn-infer -p 8001:8001 \
  -v retrosyn-models:/app/models -v retrosyn-data:/app/data \
  --restart unless-stopped \
  docker.io/qirly/retrosyn-infer:latest
# 或 ghcr.io/yijiu2025/retrosyn-infer:latest
```

容器首次启动会按 `RETROSIN_AUTO_DOWNLOAD_MODELS`（默认 `uspto50k`）自动下载权重，
`docker logs -f retrosyn-infer` 可看进度；设为 `none` 可跳过后在管理后台 **「安装模型」** 页直接在线下载并部署。详情见 [Docker 部署](/guide/docker)。

## 调用接口

```bash
# 健康检查（不需要 Key）
curl http://127.0.0.1:8001/v1/health

# 单步逆合成（Key 在管理后台「Key 管理」里创建）
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}'

# 多步路线搜索
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "infer", "mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60, "preset": "fast"}'
```

更多 `action` 与错误码见 [推理接口](/reference/api)。

## 下一步

- [安装与启动（Windows）](/guide/install-windows)
- [安装与启动（Linux / macOS）](/guide/install-linux-macos)
- [放入模型权重](/guide/models)
- [管理后台](/guide/admin)
- [GPU 加速与换装](/guide/gpu)
