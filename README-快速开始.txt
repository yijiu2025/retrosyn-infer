RetroSyn 模型服务 · 便携版 v0.3.15

【从 GitHub 克隆后四步跑通全流程（Linux / macOS）】
  git clone https://github.com/yijiu2025/retrosyn-infer.git && cd retrosyn-infer
  chmod +x start.sh scripts/*.sh
  ./start.sh --install=direct   # ① 装环境并启动网关（进度实时显示约 6 分钟；会问 自动/GPU/CPU 版本）
  #  想直接指定版本：./start.sh --install=direct --mode=gpu（有 NVIDIA 显卡）/ --mode=cpu（纯 CPU）
  # ② （可选）另开终端下权重（约 272MB）；也可跳过，登录后台后在「安装模型」页直接在线下载并部署
  ./runtime/bin/python scripts/download_model.py --model uspto50k
  # ③ 浏览器打开 http://127.0.0.1:8001/admin 设置管理密码
  # ④ 「安装模型」页对 uspto50k 点「在线下载」直接下载并部署（或「选择 zip 导入」）→
  #    「模型管理」点「加载」→ 调试页输入 CC(=O)Oc1ccccc1C(=O)O 即可出结果
  （Windows 双击 start.bat 后同 ②③④；详见 README.zh-CN.md 第 2.1 节 / docs/LINUX-MACOS-INSTALL.md）

【启动】
  Windows：双击 start.bat。首次启动会打开安装确认页，先检测 GPU/CPU 并列出安装计划，
  需点击「确定安装」后才开始在线下载便携 Python（约 35MB）与全部依赖，页面显示进度条；
  装好后在后台常驻运行（不保留控制台窗口），右下角系统托盘显示图标：
  左键单击打开管理后台，右键菜单可「打开管理后台 / 复制管理地址 / 重启服务 / 退出服务」。
  已运行时再次双击 start.bat 不会重复启动，直接打开管理后台。
  Linux / macOS：终端执行 ./start.sh（先 chmod +x start.sh scripts/*.sh），命令两边完全一样；
  无桌面环境时不会尝试打开浏览器，请按终端提示的地址在浏览器访问，
  支持零前置自动安装 Python/GPU/CPU 依赖与自动部署启动；装好后按设备环境自动选运行方式
  （macOS/Linux 桌面→托盘图标后台；Linux 服务器/SSH→后台且不弹浏览器；容器→前台运行）。
  Linux 需系统 Python ≥ 3.7 或能自举便携 Python 3.10（会自动下载 ~35MB 便携包）；
  安装确认页打开后请保持页面/终端在，安装期间页面会轮询 /api/status 作为心跳。
  装好后自动进入 http://127.0.0.1:8001/admin 设置管理密码即可。
  所有配置（端口、模型目录、安全参数、共享算力等）都在 Web「设置」页修改，无需编辑 .env 或任何环境变量。

【运行方式自动选择（Linux / macOS 命令完全一致）】
  Linux 与 macOS 共用同一份 start.sh，命令完全一样；装好环境后直接执行 ./start.sh 会按设备环境自动选择：
    · macOS 桌面会话        → 后台常驻 + 屏幕右上角菜单栏图标（等同 ./start.sh --tray），自动开一次浏览器
    · macOS 无桌面 / SSH    → 纯后台常驻且不弹浏览器（等同 ./start.sh --background --no-open）
    · Linux 桌面（有 DISPLAY/Wayland）→ 后台常驻 + 系统托盘图标（等同 ./start.sh --tray），自动开一次浏览器
    · Linux 服务器 / SSH（无桌面）→ 纯后台常驻且不自动打开浏览器（等同 --background --no-open），只打印地址
    · 容器（Docker / Podman / K8s）→ 前台运行、监听 0.0.0.0、不弹浏览器、不建托盘（等同 --foreground；
      传 --background / --tray 会被忽略并提示），日志直出 docker logs
  也可手动指定（两种系统通用）：
    ./start.sh --tray             后台常驻 + 托盘/菜单栏图标（macOS 菜单栏；Linux 桌面系统托盘）
    ./start.sh --background       纯后台常驻（无图标；服务器 / SSH 推荐；容器内自动改前台）
    ./start.sh --tray --no-open   后台常驻且不自动打开浏览器
    ./start.sh --foreground       强制前台运行（保留终端，Ctrl+C 停止；容器默认）
    ./start.sh --no-open          不自动弹浏览器
    ./start.sh --host=0.0.0.0     监听所有网卡供远程访问（等同 RETROSIN_HOST=0.0.0.0）
  日志：data/launcher.log、data/gateway.log；停止后台：kill $(cat data/launcher.pid)
        （桌面环境也可点托盘 / 菜单栏「退出服务」）
  说明：有图形界面的系统都显示托盘图标：Windows 右下角系统托盘、macOS 顶部菜单栏、Linux 桌面
        系统托盘（pystray + python-xlib，安装器自动装；GNOME 默认不显示托盘的需装 AppIndicator
        扩展，KDE/XFCE 等直接显示；托盘不可用时网关照常后台运行）。托盘图标可
        「打开管理后台 / 复制管理地址 / 重启服务 / 退出服务」；图标由 --tray-host 宿主进程
        在主线程显示，网关在 --background 子进程运行。

【Docker 部署（镜像由 GitHub Actions 自动发布到 ghcr.io）】
  镜像：ghcr.io/yijiu2025/retrosyn-infer:latest（linux/amd64，CPU 版，依赖已预装）
  docker run -d --name retrosyn-infer -p 8001:8001 \
    -v retrosyn-models:/app/models -v retrosyn-data:/app/data \
    --restart unless-stopped ghcr.io/yijiu2025/retrosyn-infer:latest
  或仓库根目录：docker compose pull && docker compose up -d
  · 容器内自动：前台运行（日志 docker logs）、监听 0.0.0.0、不弹浏览器、不建托盘；
    首次启动自动下载 uspto50k 权重（RETROSIN_AUTO_DOWNLOAD_MODELS=none 可关闭）
  · 看进度 / 日志：docker logs -f retrosyn-infer（模型下载进度与启动日志直出）；
    --restart unless-stopped（compose 已默认）使容器退出或宿主重启后自动拉起
  · 挂载 /app/models（权重）与 /app/data（密码、Key、设置、日志）；宿主机访问 http://127.0.0.1:8001/admin
  · 本地构建：docker build -t retrosyn-infer:local .
  · 详细说明（环境变量、离线权重、远程访问、故障排查）：docs/DOCKER.md

【Linux 服务器 / 远程访问（不会自动打开浏览器）】
  检测到 SSH 或没有图形桌面时：不调用 xdg-open，只打印 http://127.0.0.1:8001/admin 与指引。
  服务默认只监听 127.0.0.1，远程访问二选一：
    1) SSH 隧道（推荐）：在本机执行 ssh -L 8001:127.0.0.1:8001 用户名@服务器IP
       然后本机浏览器打开 http://127.0.0.1:8001/admin
    2) 对外开放：RETROSIN_HOST=0.0.0.0 ./start.sh --background（或 --host=0.0.0.0）
       浏览器访问 http://服务器IP:8001/admin（注意防火墙与访问安全）
  停止后台：kill $(cat data/launcher.pid)；日志：data/launcher.log、data/gateway.log

【GPU 选择兜底 & Apple 芯片 MPS】
  · macOS 或 Linux 没有可用 NVIDIA GPU 时选了 GPU 版不会报错中断：安装器说明原因后自动回退
    CPU 版并继续安装；管理后台「切换 GPU 版」在不可用时置灰并提示原因，不会破坏当前环境。
  · Apple 芯片 MPS：macOS 版 PyTorch 自带 MPS；真正的 Apple 芯片 Mac 上模型自动优先用 MPS
    （cuda → mps → cpu），加载时自检、失败自动回退 CPU 重试；Intel/黑苹果默认不自动启用
    （实测该环境 MPS 驱动不稳定）。可用 RETROSIN_DEVICE=cpu 固定 CPU，日志显示「推理设备：cpu/mps」。

【卸载】
  ./scripts/uninstall.sh（删 runtime/ 与 data/，保留 models/ 权重；加 --with-models 连权重删；
  --yes 跳过确认；也可 pkill -f "$PWD/runtime/" 后 rm -rf runtime data）

【正版 macOS 兼容性】
  · 正版 Intel Mac（x86_64）：与本机一致的 CPU 版开箱可用（任何 Mac 都没有 NVIDIA CUDA）。
  · 正版 Apple Silicon（arm64）：PyG 扩展只有 x86_64 轮子，安装器自动改用 x86_64 便携 Python
    + Rosetta 2（先执行一次 softwareupdate --install-rosetta --agree-to-license）；CPU 推理可用；
    MPS 可用时自动尝试加速（失败自动回退 CPU）。

【macOS 与运行环境修复（实测）】
  macOS 上 ./start.sh 已兼容自带 bash 3.2；完整安装会用官方 torch==2.2.2 / torchvision==0.17.2
  （macOS 没有 +cpu 轮子）并固定 cryptography==44.0.2（避免源码构建卡住）。
  模型卡片显示「环境缺失 / 运行环境不完整，已阻止启动…」时：点「修复环境」或「前往修复运行环境」
  直达「系统设置 → 运行环境」→「补装运行环境 / 校验并修复环境」；接口此时返回 503 ENV_NOT_READY。
  安装/修复进度在页面实时显示百分比、当前步骤、当前下载文件与 已下载/总大小；命令行可看
  data/bootstrap/repair-status.json（status/percent/step/detail/error）与 data/bootstrap/install.log。

【安装方式选择（Linux / macOS）】
  检测到需要安装时，Linux / macOS 交互终端会直接让你选（10 秒不输入默认 2；
  无图形桌面 / SSH / 容器环境默认 1 直接安装，不需要浏览器）：
    1) 直接安装   当前终端直接装，实时显示百分比/步骤/下载文件，无需浏览器（服务器 / SSH 推荐）
    2) 网页安装页 启动安装确认页，在浏览器里点「确定安装」后装（有图形桌面时自动打开，无桌面/SSH 只打印链接）
    3) 进管理后台 先只装最小网关依赖（约 60MB），进后台后在「设置 → 运行环境」补装
  选了「直接安装」后还会接着问 PyTorch 版本（10 秒不输入默认 1 自动）：
    1) 自动（推荐） 有可用 NVIDIA GPU 就装 GPU 版（CUDA 12.1，约 2.3GB），否则 CPU 版（约 143MB）
    2) GPU 版      强制 GPU 版；本机不可用时明确提示并自动回退 CPU 版继续安装（不会失败）
    3) CPU 版      强制 CPU 版，无需显卡
  也可以直接用参数指定（脚本 / 无人值守 / 新用户全自动安装推荐）：
    ./start.sh --install=direct --mode=auto --mirror=tsinghua --models-dir=/data/retrosyn/models
    ./start.sh --install=direct --mode=gpu       # 直接装 GPU 版
    ./start.sh --install=direct --mode=cpu       # 直接装 CPU 版
    ./start.sh --install=direct          # 等价别名：./start.sh --direct（会询问 PyTorch 版本）
    ./start.sh --install=web --auto      # 网页安装页，不等页面点击直接开始安装
    ./start.sh --install=skip            # 跳过完整安装，先进管理后台
  --auto 现在会真正让安装器直接开始安装（此前只在链接 auto=1 时靠浏览器 JS 触发，
  无浏览器的 Linux 服务器会一直等确认）；--mode/--mirror/--models-dir 也会真正传给安装器。
  装好后同一条命令会直接拉起服务，不会重复安装/重复询问。

【Linux 固定模型目录与链接安装】
  Linux 预先固定模型权重目录（默认应用目录内 models/），终端会输出带固定目录参数的链接。
  也可以直接通过链接安装（auto=1 表示主动打开链接即视为确认）：
    http://127.0.0.1:8001/?models_dir=/data/retrosyn/models&mode=auto&mirror=tsinghua&auto=1
  或在终端执行：./start.sh --models-dir=/data/retrosyn/models --mode=auto --mirror=tsinghua --auto

【放入模型权重】
  最简单：管理后台左侧「安装模型」页，对目标模型点「在线下载」直接下载并部署（自动 MD5 校验、解压到权重目录），
  或「选择 zip 导入」离线部署；装好后在后台「模型管理」点「加载」。
  也可手动将模型权重目录（retrochimera_uspto50k / retrochimera_pistachio / retrochimera_uspto_full /
  forwardchimera_denovo_pistachio）放到本文件夹的 models/ 下，然后在后台「模型管理」加载。
  如模型在其它盘，也可在「安装模型 · 模型权重目录」中指定绝对路径（支持中文路径）。
  没有权重时可用自带命令行工具准备（在应用目录执行；与后台在线下载同一套实现）：
    python scripts/download_model.py --list                     查看清单与安装状态
    python scripts/download_model.py --model uspto50k           直接下载并解压官方权重
    python scripts/download_model.py --model uspto50k --from-zip D:/下载/retrochimera_uspto50k.zip
  （浏览器下载好 zip 后可用 --from-zip 导入；脚本会在 ndownloader.figshare.com 等
    可用源间自动切换，被 WAF 拦截的 figshare.com 入口会自动跳过；
    官方源均不可用且 `HTTP 403` 时，四个模型会自动改用 ModelScope 国内备选直连。
    要分发/自建镜像：设 RETROSIN_MODEL_MIRROR="https://你的域名/{name}" 即可。）

【GPU 按需换装】
  首次安装默认按本机配置自动选择：检测到可用 NVIDIA GPU（驱动 CUDA ≥ 12.1）时首选 GPU 版
  （CUDA 12.1，约 2.3GB）；无可用 GPU 时自动装 CPU 版。安装后也可在
  「运行环境 · 本机运行环境」一键换装 GPU 版或卸载回到 CPU 版。

【换电脑运行】
  把整个文件夹拷贝到目标电脑（若是 Windows 到 Windows，需要同架构 CUDA 驱动），
  双击 start.bat 即可；data/ 中的账号、Key、用量与配置会一并带走。
  若拷贝到 Linux，请删除 start.bat 并执行 ./start.sh。
  便携 zip 保留了 start.sh 的可执行位，macOS/Linux 解压后可直接 ./start.sh，无需 chmod。
  规则解析缓存 data/rule_cache/ 不随包分发，首次加载模型时自动重建（首次会多等约 30~120 秒）。

【云端地址与更新】
  云端后端地址通过固定 GitHub endpoint.json 自动获取；服务器更换地址无需改本机配置。
  后台顶栏会自动提示新版本，点击「立即更新」可一键下载、替换并重启。

【问题反馈与设备码】
  每台设备首次启动自动生成永久设备码 RS-XXXXXXXX-XXXXXXXX-XXXXXXXX，
  所有对云端的请求都会携带设备码；在「设置 · 问题反馈与上报」可查看并复制，
  有问题把设备码发给开发者即可检索该设备的报错日志。
  未登录云端账号也允许匿名上报节点存在、异常/反馈明细与匿名提供算力，
  只统计有多少人搭建了后端在用，不产生用户归属、日志归属或积分记录；
  服务端按「设备码 + 错误指纹」去重，同一设备同一错误只记录一次，并每天清理过期记录。

【一个账号部署多台模型服务 / 直接使用】
  一个云端账号可拥有多台自部署模型设备，每台以永久设备码区分：
  1) 在本机后台「云端账号」通过通用 oauth21 登录页登录当前账号，
     本机设备即按设备码自动归属到该账号，无需绑定码或认领（节点凭证自动签发，无需手动填写）。
     未登录也可用：共享算力默认开启，未登录时自动申请匿名节点凭证（只提供算力、不计积分），
     登录后自动换发账号节点凭证，贡献与积分计入该账号；不需要时可在「算力共享」页关闭。
  2) 在云端前端「我的模型设备」填写设备访问地址（http(s)://主机:端口）、开启「直接使用」，
     即可点击「设为当前推理设备」或「直接使用此设备」发起预测/搜索；
     云端按本机节点令牌派生短效 HMAC 令牌鉴权，不经过社区派单与积分结算。
  未登录的匿名节点不能被绑定，也不会出现在「我的模型设备」中。
