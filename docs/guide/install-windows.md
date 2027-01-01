# 安装与启动（Windows）

前提：Windows 10/11 x64，联网（安装器会自动下载便携 Python 3.10 与依赖）。

## 第 1 步：双击 `start.bat`

普通权限即可。终端会打印：

```
[RetroSyn] 未找到便携 Python，正在打开安装确认页...
[RetroSyn] 请点击页面上的「确定安装」后才会开始下载与安装。
```

并自动用浏览器打开 **`http://127.0.0.1:8001/`** 的**安装确认页**（此阶段不会下载任何东西）。

## 第 2 步：在安装确认页确认并点「确定安装」

页面会列出系统信息、GPU 检测结果与安装计划（便携 Python 3.10 约 35 MB + 依赖：CPU 方案约 193 MB，GPU 方案约 2347 MB）。可选：

- **计算模式**：默认自动（有可用 GPU 时首选 GPU，否则 CPU）；可手动选 GPU 优先（CUDA 12.1）/ CPU 模式
- **下载镜像**：默认自动测速选最快；也可手动选清华 / 中科大 / 阿里云 / 腾讯云 / PyPI 官方
- **模型权重目录**：默认留空 = 应用目录内 `models/`；可弹窗选任意目录（**支持中文路径**）

点击 **「确定安装」** 后才开始下载。

## 第 3 步：等待安装完成

安装页实时显示进度（已下载 / 总大小、速度、当前包名）。可随时终止并清理残留，也可关掉页面后重新双击 `start.bat`。装好后自动跳转管理后台 `http://127.0.0.1:8001/admin`。

> 安装阶段只装运行环境与 Python 依赖，**不会自动下载模型权重**（单个 0.4~4.9 GB）。装完到管理后台 **「安装模型」** 页直接点「在线下载」下载并部署，或「选择 zip 导入」离线部署，见 [放入模型权重](/guide/models)。

## 第 4 步：后台常驻 + 右下角托盘

装完后 `start.bat` 启动后台常驻并退出（不保留控制台窗口）：

- 右下角系统托盘出现紫色图标；**左键单击**打开管理后台
- 右键菜单：打开管理后台 / 复制管理地址 / 重启服务 / 退出服务
- 关掉浏览器不会停止服务；后台常驻调用子进程带 `CREATE_NO_WINDOW`，不弹黑色 cmd 窗口

**已在运行时再次双击 `start.bat`**：不会重复启动，会直接打开管理后台。

## 日志与排错

| 日志 | 位置 |
| --- | --- |
| 安装器日志 | `data/bootstrap/install.log` |
| 依赖安装日志 | `data/bootstrap/bootstrap-py.log`（失败时 `start.bat` 会打印末尾 12 行） |
| 启动器日志 | `data/launcher.log` |
| 网关日志 | `data/gateway.log` |

若 `start.bat` 闪退或无反应，可改在终端手工运行安装脚本观察输出：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\bootstrap.ps1
```

## 卸载 / 清空重装

```bash
./scripts/uninstall.sh                # 停止服务并卸载运行环境（runtime/、data/），保留 models/
./scripts/uninstall.sh --yes --with-models   # 连模型权重一起删除
```
