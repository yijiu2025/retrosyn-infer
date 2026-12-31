# 放入模型权重

**权重不随仓库分发**（体积 10 GB 级别）。放入前先看这一节，否则「模型管理」里所有模型都会显示「未安装」。

## 模型清单

| 模型 key | 目录名（解压后） | 压缩包大小 | 解压后大小 | 说明 |
| --- | --- | --- | --- | --- |
| `uspto50k` | `retrochimera_uspto50k` | 272 MB | 408 MB | 默认 · 轻量基准，启动最快（约 20 秒） |
| `pistachio` | `retrochimera_pistachio` | 4019 MB | 4.4 GB | 主推 · 性能最强，规则缓存命中后约 100 秒 |
| `uspto_full` | `retrochimera_uspto_full` | 4394 MB | 4.9 GB | 中等 · 规则库 22.8 万条，缓存命中后约 2 分钟 |
| `forward_pistachio` | `forwardchimera_denovo_pistachio` | 797 MB | 875 MB | 独立正向模型（可行性过滤 / 路线评分） |

默认权重目录是应用目录下的 `models/`；可在安装页或后台「安装模型 · 模型权重目录」修改（**支持含中文路径**，服务自动建 ASCII 别名，不复制权重）。每个模型目录内最外层直接放模型文件（逆向模型：`models.json` + `template_localization/` + `smiles_transformer/`；正向模型：`combined.ckpt` + `vocab.txt`）。

## 方式一：浏览器下载 zip + 一键导入（推荐，最稳）

模型权重托管在 Microsoft 的 figshare 上（MIT 许可，作者 Krzysztof Maziarz / Microsoft Research）。
用浏览器打开对应链接下载 zip，然后在管理后台 **「安装模型」** 页选择 zip 一键导入（自动解压到权重目录）。

四个模型均已配置 **ModelScope 国内直连备选**（与官方 zip 同 MD5 / 同大小），figshare 被 `HTTP 403` 拒绝且无可用代理时，脚本会自动改用 ModelScope：

| 模型 | ModelScope 直链 |
| --- | --- |
| `uspto50k` | `https://www.modelscope.cn/models/qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip`（约 10~11 MB/s） |
| `pistachio` | `https://www.modelscope.cn/models/qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip`（4.21 GB，支持 Range 续传） |
| `uspto_full` | `https://www.modelscope.cn/models/qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip`（4.61 GB） |
| `forward_pistachio` | `https://www.modelscope.cn/models/qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip`（835 MB） |

## 方式二：命令行直接下载（自动选源）

```bash
# 指定模型；脚本自动在多个 figshare 源中探测可用项，直连失败可回退 ModelScope
./runtime/bin/python scripts/download_model.py --model uspto50k
# 指定代理 / 指定 zip 导入
./runtime/bin/python scripts/download_model.py --model uspto50k --proxy http://127.0.0.1:7897
./runtime/bin/python scripts/download_model.py --model uspto50k --from-zip /path/to/retrochimera_uspto50k.zip
```

- **自动选出口**：`--proxy` / `RETROSIN_MODEL_PROXY` → `HTTP(S)_PROXY` 环境变量 → Windows 系统代理（仅当系统代理开启时）→ 直连；**不会自动探测本机代理软件端口**。
- 分片保留在 `data/bootstrap/models_dl/*.parts`，中断后重新执行同一命令自动续传；下载完成后做 MD5 校验。

## 自建镜像 / 分发给其他用户

把 zip 放到内网 HTTP 服务器或 NAS 共享，让对方用 `--from-zip` 或管理后台导入即可，无需重新打包服务。
做镜像前请确认许可：RetroChimera 权重为 **MIT** 许可，允许再分发（请保留原始出处与许可证说明）。

## 放好后怎么生效

1. 管理后台 → **「安装模型」** 页确认模型挂载状态（或直接在此下载 / 导入）；
2. 到 **「模型管理」** 点该模型的 **加载**；等状态从「加载中」变成 `ready`（首次加载会建规则解析缓存）；
3. 可选：预热规则解析缓存 `./runtime/bin/python scripts/build_rule_cache.py [pistachio]`；
4. 到 **「模型调试」** 或调用 `POST /` 验证。
