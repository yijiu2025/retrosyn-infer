"""生成「单文件夹、换电脑即可运行」的便携版 RetroSyn 节点包。

用法：
  python scripts/build-portable.py --out ../dist/RetroSyn-Node
  python scripts/build-portable.py --out ../dist/RetroSyn-Node --runtime ../portable-python
  python scripts/build-portable.py --out ../dist/RetroSyn-Node --zip

说明：
- 默认不包含模型权重与 data/（用户数据）；首次启动后在 Web「模型管理」引导放入 models/，
  或用 `python scripts/download_model.py --model uspto50k` 下载官方权重。
- 可用 --runtime 指定已准备好的便携 Python 目录（含依赖），复制为包内 runtime/。
- 任何含密钥、个人数据、缓存的文件（.env、data/、models/、.git、__pycache__）均被排除。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INCLUDE_DIRS = ("app", "core", "guide", "scripts")
INCLUDE_FILES = ("requirements.txt", "README.md", "README.en.md", "start.bat", "start.sh")
# 顶层目录按名字排除：ROOT/models 是权重目录，不能随包分发；
# 注意不能把所有名为 models 的目录都排除 —— core/retrochimera/models 是源码包，
# 漏掉会让运行时报 ModuleNotFoundError: No module named 'retrochimera.models'。
EXCLUDE_TOP_DIRS = {"models", "data", "logs", "dist", "runtime", ".venv", "venv"}
# 任意层都排除的缓存/版本库目录
EXCLUDE_ANY_DIRS = {"__pycache__", ".git", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".venv", "venv"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".sqlite3", ".sqlite3-wal", ".sqlite3-shm")
EXCLUDE_NAMES = {".env", ".editorconfig", ".gitattributes", ".gitignore"}
# 行尾规范：Windows 脚本/页面/配置统一 CRLF；Linux 脚本与代码统一 LF。
# （CRLF 内容在 Linux 下运行 .sh 会报错；LF 内容在 Windows PowerShell 5.1 下不稳定）
WIN_EOL_SUFFIXES = {".bat", ".cmd", ".ps1"}
LIN_EOL_SUFFIXES = {".sh", ".py", ".js", ".css", ".json", ".md", ".txt", ".html"}


def _normalize_eol(data: bytes, suffix: str) -> bytes:
    text = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    if suffix.lower() in WIN_EOL_SUFFIXES:
        return text.replace(b"\n", b"\r\n")
    return text


def _ignored(path: Path) -> bool:
    """path 是相对 ROOT 的路径：顶层目录按名排除，缓存目录任意层排除。"""
    parts = path.parts
    if not parts:
        return False
    if parts[0] in EXCLUDE_TOP_DIRS:
        return True
    if any(part in EXCLUDE_ANY_DIRS for part in parts[:-1]):
        return True
    if path.name in EXCLUDE_NAMES or path.name.startswith(".env."):
        return True
    return path.suffix.lower() in EXCLUDE_SUFFIXES


def _copy_tree(src: Path, dst: Path) -> int:
    count = 0
    for item in src.rglob("*"):
        if not item.is_file() or _ignored(item.relative_to(ROOT)):
            continue
        target = dst / item.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = item.read_bytes()
        data = _normalize_eol(data, item.suffix)
        target.write_bytes(data)
        shutil.copystat(item, target)
        count += 1
    return count


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (text.strip() + "\n").encode("utf-8")
    path.write_bytes(_normalize_eol(data, path.suffix))


def build(out: Path, runtime: Path | None, make_zip: bool) -> None:
    if out.resolve() == ROOT.resolve():
        raise SystemExit("输出目录不能与源码目录相同")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)

    files = 0
    for name in INCLUDE_DIRS:
        src = ROOT / name
        if src.is_dir():
            files += _copy_tree(src, out)
    for name in INCLUDE_FILES:
        src = ROOT / name
        if src.is_file():
            target = out / name
            target.write_bytes(_normalize_eol(src.read_bytes(), src.suffix))
            shutil.copystat(src, target)
            files += 1

    (out / "data").mkdir(exist_ok=True)
    (out / "models").mkdir(exist_ok=True)
    if (out / "start.sh").is_file():
        (out / "start.sh").chmod(0o755)

    if runtime:
        if not runtime.is_dir():
            raise SystemExit(f"便携 Python 目录不存在：{runtime}")
        target = out / "runtime"
        shutil.copytree(runtime, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        print(f"已复制便携 Python：{target}")
    else:
        _write_text(out / "runtime" / "README-在线安装.txt", """
runtime/ 目录首次启动时自动在线准备，无需手工配置：

  1. 双击 start.bat（Linux/macOS：./start.sh）；
  2. 浏览器打开安装确认页，先检测 GPU/CPU 并列出安装计划（此时不会下载任何内容）；
  3. 点击「确定安装」后才开始下载便携 Python 3.10（约 35MB）、PyTorch 与全部模型依赖，并显示进度条；
  4. 安装完成后自动跳转管理界面 /admin。

离线机器可先在有网络的同架构电脑上运行一次 start.bat，再把整个文件夹（含 runtime/）拷过去。
""")

    version = "unknown"
    cfg = ROOT / "app" / "config.py"
    for line in cfg.read_text(encoding="utf-8").splitlines():
        if line.startswith("VERSION = "):
            version = line.split("=", 1)[1].strip().strip('"')
            break

    manifest = {
        "product": "RetroSyn Node",
        "version": version,
        "built_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "file_count": files,
        "includes_runtime": bool(runtime),
        "includes_models": False,
    }
    _write_text(out / "portable.json", json.dumps(manifest, ensure_ascii=False, indent=2))

    _write_text(out / "README-快速开始.txt", f"""
RetroSyn 模型服务 · 便携版 v{version}

【启动】
  Windows：双击 start.bat。首次启动会打开安装确认页，先检测 GPU/CPU 并列出安装计划，
  需点击「确定安装」后才开始在线下载便携 Python（约 35MB）与全部依赖，页面显示进度条；
  装好后在后台常驻运行（不保留控制台窗口），右下角系统托盘显示图标：
  左键单击打开管理后台，右键菜单可「打开管理后台 / 复制管理地址 / 重启服务 / 退出服务」。
  已运行时再次双击 start.bat 不会重复启动，直接打开管理后台。
  Linux / macOS：终端执行 ./start.sh（先 chmod +x start.sh scripts/*.sh），
  无桌面环境时不会尝试打开浏览器，请按终端提示的地址在浏览器访问，
  支持零前置自动安装 Python/GPU/CPU 依赖与自动部署启动。
  装好后自动进入 http://127.0.0.1:8001/admin 设置管理密码即可。
  Linux 需系统 Python ≥ 3.7 或能自举便携 Python 3.10（会自动下载 ~35MB 便携包）；
  安装确认页打开后请保持页面/终端在，安装期间页面会轮询 /api/status 作为心跳。
  所有配置（端口、模型目录、安全参数、共享算力等）都在 Web「设置」页修改，无需编辑 .env 或任何环境变量。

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
     本机设备即按设备码自动归属到该账号，无需绑定码或认领；
     也可以在云端前端「我的模型设备」签发节点令牌，填入本机后台「算力共享」。
  2) 在云端前端「我的模型设备」填写设备访问地址（http(s)://主机:端口）、开启「直接使用」，
     即可点击「设为当前推理设备」或「直接使用此设备」发起预测/搜索；
     云端按本机节点令牌派生短效 HMAC 令牌鉴权，不经过社区派单与积分结算。
  未登录的匿名节点不能被绑定，也不会出现在「我的模型设备」中。
""")

    print(f"便携包已生成：{out}（{files} 个源码/资源文件）")
    if make_zip:
        # 注意：不能用 with_suffix(".zip")——目录名里的版本号（如 0.3.9）会被误当成扩展名替换
        zip_path = out.parent / (out.name + ".zip")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in out.rglob("*"):
                if item.is_file():
                    # 更新包根必须是 app/main.py（self_update._apply_zip 校验），不能带顶层目录名
                    # 保留可执行位：zipfile.write 会丢 unix 权限，macOS/Linux 解压后 ./start.sh 会 Permission denied
                    arcname = item.relative_to(out).as_posix()
                    zi = zipfile.ZipInfo.from_file(item, arcname)
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    if item.suffix == ".sh":
                        zi.external_attr = (0o100755 << 16)
                    zf.writestr(zi, item.read_bytes())
        digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
        print(f"已打包：{zip_path}")
        print(f"sha256={digest}")
        print(f"发布：python ../scripts/update-endpoint.py <api_base> --release-version <版本> "
              f"--release-notes \"...\" --release-url <下载地址> --release-sha256 {digest}")


def main() -> None:
    ap = argparse.ArgumentParser(description="生成 RetroSyn 单文件夹便携版")
    ap.add_argument("--out", default=str(ROOT.parent / "dist" / "RetroSyn-Node"), help="输出目录")
    ap.add_argument("--runtime", default="", help="已准备好的便携 Python 目录（可选）")
    ap.add_argument("--zip", action="store_true", help="同时生成 zip 压缩包")
    args = ap.parse_args()
    build(Path(args.out), Path(args.runtime) if args.runtime else None, args.zip)


if __name__ == "__main__":
    main()
