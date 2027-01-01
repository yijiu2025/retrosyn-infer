# 支持与求助

用 RetroSyn 模型服务遇到问题？按下面分流，去对的地方问——放对位置的问题才会被看到。

## 我该去哪

| 情况 | 去处 |
| --- | --- |
| 疑似缺陷（有可复现代码 / 复现步骤） | [Issue · 缺陷报告](https://github.com/yijiu2025/retrosyn-infer/issues/new?template=bug_report.yml) |
| 功能建议 / 新能力提案 | 先去 [Discussions](https://github.com/yijiu2025/retrosyn-infer/discussions) 讨论，达成共识再转 issue |
| 使用方法提问（怎么装 / 怎么调接口 / 模型下载失败） | [Discussions](https://github.com/yijiu2025/retrosyn-infer/discussions)，或先看 [README](README.zh-CN.md) 与 [FAQ](README.zh-CN.md#11-常见问题-faq) |
| 安全漏洞 | **勿开公开 issue / 讨论**，走私密报告：[Security Advisories](https://github.com/yijiu2025/retrosyn-infer/security/advisories/new)（见 [SECURITY.md](SECURITY.md)） |
| 其余 RetroSyn 组件（云端后端 / 管理后台 / 前端） | 到对应仓库报告：<https://github.com/yijiu2025/retrosyn-backend> · <https://github.com/yijiu2025/CoreFlow> · <https://github.com/yijiu2025/retrosyn-web> |

## 提问前

1. 读一遍 [README](README.zh-CN.md)（英文版 [README.md](README.md)）对应章节——安装类问题八成在 2~4 节与 [FAQ](README.zh-CN.md#11-常见问题-faq)，容器问题见 [docs/DOCKER.md](docs/DOCKER.md)，Linux / macOS 见 [docs/LINUX-MACOS-INSTALL.md](docs/LINUX-MACOS-INSTALL.md)；
2. 搜 [Issues](https://github.com/yijiu2025/retrosyn-infer/issues?q=) 与 [Discussions](https://github.com/yijiu2025/retrosyn-infer/discussions) 有没有同型问题；
3. 确认你的版本：服务版本看 `GET /v1/health` 的 `version` 字段，或管理后台「关于」页。

## 报告问题时请附上

- 版本号（`/v1/health` 的 `version` 与安装器版本）与 OS / 架构（Windows / Linux / macOS，x64 / arm64）
- 安装方式：`start.bat` / `./start.sh`（direct / web / skip）、便携版 zip、还是 Docker 镜像
- 复现步骤、期望行为与实际行为
- 相关日志：`data/launcher.log`、`data/gateway.log`（或 `docker logs`），**请先脱敏**（不要贴 API Key、管理密码、设备码）

## 响应口径

这是个人维护的开源项目：issue 与讨论**没有响应时限承诺**，但维护者会尽量在一周内给首次回复；标注 `bug` 且带最小复现的 issue 优先处理。提一个好问题本身就是贡献——见 [CONTRIBUTING.md](CONTRIBUTING.md)。
