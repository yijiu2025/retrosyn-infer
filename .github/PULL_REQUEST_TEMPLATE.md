# Pull Request

## 改动类型

- [ ] `feat` 新功能
- [ ] `fix` 缺陷修复
- [ ] `perf` 性能优化
- [ ] `refactor` 重构（行为不变）
- [ ] `style` 样式 / 格式（不影响逻辑）
- [ ] `test` 测试
- [ ] `docs` 文档
- [ ] `chore` 构建 / 工具 / 杂项
- [ ] `ci` CI 配置
- [ ] `revert` 回滚

## 关联 Issue

closes #<!-- issue 编号，无则删掉本节 -->

## 动机与背景

<!-- 解决什么问题；不写「是什么」，写「为什么」。 -->

## 主要改动

<!-- 按模块列，避免逐行复述 diff：
- app/services/…：…
- scripts/bootstrap.py：…
- docs/DOCKER.md：…
-->

## 测试证据

本地跑过的命令与结果：

- [ ] `python -m py_compile app/main.py app/config.py scripts/bootstrap.py scripts/build-portable.py`
- [ ] `bash -n start.sh`
- [ ] `node --check app/admin_ui/core/app.js`（改了管理后台时）
- [ ] `python scripts/bootstrap.py --check`（改了依赖 / 安装器时）
- [ ] 启动冒烟：`curl -fsS http://127.0.0.1:8001/v1/health`
- [ ] Docker 构建 / 运行（改了 Dockerfile、docker-compose、entrypoint 时）

UI 改动请附截图（`/admin` 桌面 + 窄屏）：

<!-- 拖图到这里 -->

## 自检清单

- [ ] 未提交 `runtime/`、`data/`、`models/`、`*.zip` 或任何密钥
- [ ] 未改动 `core/` 上游源码的许可 / 归属声明
- [ ] 依赖改动已同步 `scripts/bootstrap.py` 与 `Dockerfile`（版本与索引地址一致）
- [ ] 文档已同步：`README.md`（英文）与 `README.zh-CN.md`（中文）、`docs/DOCKER.md`、`docs/LINUX-MACOS-INSTALL.md`
- [ ] 新增 / 修改的文本无敏感信息（API Key、管理密码、设备码等）
- [ ] 提交信息遵循 Conventional Commits，一次提交只做一件事

## Breaking change

- [ ] 无破坏性变更
- [ ] 有破坏性变更（请在下方说明迁移路径，并在提交信息的 footer 写 `BREAKING CHANGE:`）

<!-- 迁移说明 -->

## 给 Reviewer 的提示

<!-- 你最没把握的点、希望重点看的部分；没有就删掉本节。 -->
