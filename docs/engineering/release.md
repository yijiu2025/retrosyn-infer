# 版本与发版

## 版本号的三处载体

| 位置 | 内容 | 作用 |
| --- | --- | --- |
| `app/config.py` | `VERSION = "0.3.15"` | 服务版本：`/v1/health`、管理后台「关于」、更新检查都读它 |
| `app/admin_ui/index.html` | 资源查询串 `?v=x.y.z` | 防浏览器缓存（每次发版递增） |
| `README.md` / `README.zh-CN.md` / 本文档 | 版本口径说明 | 安装器版本在 `scripts/bootstrap.py` 的 `VERSION`（当前 `0.4.0`），只在安装器行为变化时递增 |

> 常见坑：只打 tag 不改 `app/config.py`，服务自报旧版本，`update_available` 永远为 false。发版前先 `grep -n "^VERSION" app/config.py` 自查。

## 发版步骤（在 `model-backend/` 下）

```bash
# 1) 自检
python -m compileall -q app core scripts

# 2) 提交并打 tag（tag 必须在 main 上，与 config.py 版本一致）
git add -A && git commit -m "chore(release): vX.Y.Z"
git tag -a vX.Y.Z -m "RetroSyn 模型服务 vX.Y.Z"
git push origin main vX.Y.Z

# 3) 打便携包（产物在 ../dist/RetroSyn-Node-X.Y.Z.zip）
python scripts/build-portable.py --out ../dist/RetroSyn-Node-X.Y.Z --zip
#    记下输出里的完整 sha256

# 4) GitHub 建 Release（仓库 yijiu2025/retrosyn-infer，tag vX.Y.Z，上传同名 zip，勾正式版）

# 5) 更新公开更新元数据：改本仓库 docs/public/endpoint.json 的 release 段后提交推送
#    （push main 触发 docs-pages.yml，约 20~60 秒发布到
#    https://yijiu2025.github.io/retrosyn-infer/endpoint.json）
#    也可用根仓库脚本：python ../scripts/update-endpoint.py http://103.236.82.211:5005 \
  --release-version X.Y.Z \
  --release-notes "一句话更新说明" \
  --release-url https://github.com/yijiu2025/retrosyn-infer/releases/download/vX.Y.Z/RetroSyn-Node-X.Y.Z.zip \
  --release-sha256 <第 3 步输出的 sha256>
```

可选参数：`--admin` 改管理后台地址、`--notice` 改公告、`--release-min-version` 强制更新阈值、`--release-force` 强制更新；不传 `--release-version` 不会覆盖已有 `release` 段。

::: tip 发版确认制
正式版本（Release、`endpoint.json` 的 `release` 段）发布前先确认版本号再执行；普通 push 不自动发版。
:::

## 更新是怎么送达客户端的

1. 服务启动后读固定公开地址 `https://yijiu2025.github.io/retrosyn-infer/endpoint.json`（即本仓库 `docs/public/endpoint.json`，多源兜底：raw.githubusercontent → jsDelivr 等，滞后源不提升，见 `app/services/endpoint_discovery.py`）；
2. 对比 `release.version` 与 `VERSION` → 后台顶栏 / 「关于」提示新版本；
3. 用户点「立即更新」→ 下载 zip（多源）→ 校验 `sha256` → 备份受管文件 → 覆盖 `app/ core/ guide/ scripts/` 与 `start.bat / start.sh / requirements.txt / README.md / README.zh-CN.md` → 重启；失败自动回滚（`app/services/self_update.py`）。

机制细节见根仓库 `docs/retrosyn/20-update-mechanism.md`。

## 发版后验证

```bash
# endpoint.json 已更新（Pages 约 20~60 秒生效）
python -c "import urllib.request,json;print(json.load(urllib.request.urlopen('https://yijiu2025.github.io/retrosyn-infer/endpoint.json'))['release'])"

# 下载地址可达（GitHub 302 即正常）
curl -s -o /dev/null -w "%{http_code}\n" -r 0-100 "<release.download_url>"

# 本机更新检查接口（需管理会话）：current / latest / notes / sha256 应齐全
curl -H "Authorization: Bearer <管理令牌>" "http://127.0.0.1:8001/admin/api/update/check?force=1"
```

## 与镜像发布的关系

`docker.yml` 在 push tag `v*` 时会顺带构建 `vX.Y.Z` 镜像（同时推 GHCR 与 Docker Hub），但**不**创建 Release、不写 `endpoint.json`。相关说明见 [镜像发布与双库推送](/engineering/docker-publish)。

## 文档站发布

文档站（含 `docs/public/endpoint.json`）随 `docs/**` / `README.md` / `README.zh-CN.md` 的 push 自动重新构建部署到 GitHub Pages，与版本 tag 无关。
