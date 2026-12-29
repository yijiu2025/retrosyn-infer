#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模型权重下载 / 导入工具（纯标准库，支持多线程分片与断点续传）。

模型权重体积在 272MB ~ 4.3GB 之间，不随 git 仓库分发（`.gitignore` 已忽略 models/）。
本脚本提供两条路：

  1) 在线下载官方 checkpoint 并解压到 <模型目录>/<dirname>/（自动在可用源与网络出口间切换，
     优先 ndownloader.figshare.com；figshare 会按来源 IP 直接拒绝（HTTP 403），
     脚本会自动尝试环境变量代理、Windows 系统代理设置、本机常见代理端口与直连；
     若官方源全部不可用且该模型配置了国内备选（ModelScope），会自动改用 ModelScope 直连下载）；
  2) 已有压缩包时直接从本地 zip 导入（--from-zip），适合用浏览器/网盘下好的情况。

自建镜像/分发给其他用户：设环境变量 RETROSIN_MODEL_MIRROR="https://your-host/{name}"
（占位符 {key} {fid} {name}，多个用分号分隔），或 --url <地址> 指定单次下载源。
指定网络出口：--proxy http://127.0.0.1:7897 或环境变量 RETROSIN_MODEL_PROXY（多个用分号分隔）；
--no-proxy 强制直连。

用法（在 model-backend 目录下执行）：

    python scripts/download_model.py --list
    python scripts/download_model.py --model uspto50k
    python scripts/download_model.py --model pistachio --threads 6
    python scripts/download_model.py --model all --models-dir D:/models
    python scripts/download_model.py --model uspto50k --from-zip D:/下载/retrochimera_uspto50k.zip
    python scripts/download_model.py --model all --check        # 只检查已安装状态

下载完成后无需重启网关：管理后台「模型管理」会在 30 秒内刷新安装状态，直接点「加载」即可。
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import shutil
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DL_DIR = DATA_DIR / "bootstrap" / "models_dl"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) RetroSyn-Node-ModelDownloader/1.0"
CHUNK = 4 * 1024 * 1024
DEFAULT_THREADS = 6
RETRIES = 4

# 与 app/services/catalog.py 的目录名、app/services/model_runtime.py 的 figshare 文件 id 保持一致。
# zip 内的顶层就是模型文件（models.json + 子目录 / combined.ckpt + vocab.txt），解压即目录内容。
MODELS: Dict[str, Dict[str, object]] = {
    "uspto50k": {
        "dirname": "retrochimera_uspto50k",
        "label": "USPTO-50K（默认 · 轻量，约 408MB 解压后）",
        "kind": "reverse",
        "figshare_file": 59511926,
        "zip_bytes": 284852815,
        "md5": "f85766b7b2b8693213b429bfb7b20dd6",
        # 国内备选（ModelScope 仓库文件直链，实测直连约 10~11 MB/s）：仅在官方 figshare 源全部不可用时才用。
        # 目前 uspto50k / pistachio / uspto_full / forward_pistachio 均已配置；新模型上传到 ModelScope 后按同样格式填 URL 即可（留空/省略表示没有备选）。
        "modelscope": "https://www.modelscope.cn/models/qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip",
    },
    "pistachio": {
        "dirname": "retrochimera_pistachio",
        "label": "Pistachio（主推 · 最强，约 4.4GB 解压后）",
        "kind": "reverse",
        "figshare_file": 59468882,
        "zip_bytes": 4213968927,
        "md5": "50406d29b96b165a68fef73fa31448e3",
        # 国内备选（ModelScope，作者 qirly2025）：仅在官方 figshare 源全部不可用时才用。
        "modelscope": "https://www.modelscope.cn/models/qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip",
    },
    "uspto_full": {
        "dirname": "retrochimera_uspto_full",
        "label": "USPTO-FULL（中等，约 4.9GB 解压后）",
        "kind": "reverse",
        "figshare_file": 59494598,
        "zip_bytes": 4607889148,
        "md5": "47d9f2e3be297d32ce50eb3b7e61c868",
        # 国内备选（ModelScope，作者 qirly2025）：仅在官方 figshare 源全部不可用时才用。
        "modelscope": "https://www.modelscope.cn/models/qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip",
    },
    "forward_pistachio": {
        "dirname": "forwardchimera_denovo_pistachio",
        "label": "ForwardChimera（独立正向模型，约 875MB 解压后）",
        "kind": "forward",
        "figshare_file": 66654872,
        "zip_bytes": 835317085,
        "md5": "0eba4b70c9594fde311cd80e80d7b0af",
        # 国内备选（ModelScope，作者 qirly2025）：仅在官方 figshare 源全部不可用时才用。
        "modelscope": "https://www.modelscope.cn/models/qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip",
    },
}

# 官方下载地址（按可用性排序，脚本会依次探测并自动选第一个能用的）：
#   1) ndownloader.figshare.com —— 官方 CDN，实测支持 Range 断点续传；
#   2) api.figshare.com/v2/file/download —— API 入口，302 到上面同一个 CDN；
#   3) figshare.com/ndownloader —— 网页入口，常被 WAF 挑战（HTTP 202 空响应），仅作兜底。
# 三者文件 id 相同；`figshare_file` 是文件 id（不是文章 id）。
FIGSHARE_HOSTS: Tuple[str, ...] = (
    "https://ndownloader.figshare.com/files/{fid}",
    "https://api.figshare.com/v2/file/download/{fid}",
    "https://figshare.com/ndownloader/files/{fid}",
)
FIGSHARE_URL = FIGSHARE_HOSTS[0]  # 兼容旧引用
#: 自建镜像模板（可选）。设置后优先于官方源；支持 {key} / {fid} / {name} 占位符，
#: 例如 https://models.example.com/retrosyn/{name} 或 http://1.2.3.4/files/{fid}。
MIRROR_ENV = "RETROSIN_MODEL_MIRROR"
#: 指定下载代理（可选，优先于自动探测）：http://host:port，多个用分号分隔；设为 direct/none 强制直连。
PROXY_ENV = "RETROSIN_MODEL_PROXY"
_DIRECT_ALIASES = {"direct", "none", "off", "no", "-"}
#: 自动探测本机代理端口（Clash / V2Ray / 其他常见 HTTP 代理端口）
AUTO_PROXY_PORTS: Tuple[int, ...] = (7897, 7890, 7891, 10809, 1080, 2080, 8118)
MD5_CHUNK = 4 * 1024 * 1024


# --------------------------------------------------------------------------- 模型目录
def configured_models_dir() -> Path:
    """读取顺序：Web 设置 rs:MODELS_DIR → 环境变量 RETROSIN_MODELS_DIR → <应用目录>/models。"""
    db = DATA_DIR / "infer.sqlite3"
    if db.is_file():
        try:
            con = sqlite3.connect("file:" + db.as_posix() + "?mode=ro", uri=True, timeout=1.5)
            try:
                row = con.execute("SELECT value FROM kv WHERE key='rs:MODELS_DIR'").fetchone()
                if row and row[0]:
                    text = str(json.loads(row[0]) if row[0].startswith('"') else row[0]).strip()
                    if text:
                        return Path(text)
            finally:
                con.close()
        except Exception:  # noqa: BLE001
            pass
    env = os.environ.get("RETROSIN_MODELS_DIR", "").strip()
    if env:
        return Path(env)
    return ROOT / "models"


def is_installed(target: Path, kind: str) -> bool:
    if not target.is_dir():
        return False
    if (target / "models.json").is_file():
        return True
    if kind == "forward":
        return any(target.glob("*.ckpt")) or any(target.glob("*.pt")) or any(target.glob("*.pth"))
    return False


# --------------------------------------------------------------------------- 下载
class _Progress:
    def __init__(self, total: int, label: str) -> None:
        self.total = max(0, int(total))
        self.label = label
        self.done = 0
        self._lock = threading.Lock()
        self._t0 = time.time()
        self._last = 0.0

    def add(self, n: int) -> None:
        with self._lock:
            self.done += n
            now = time.time()
            if now - self._last < 0.4:
                return
            self._last = now
            self._render(now)

    def render(self) -> None:
        self._render(time.time())

    def _render(self, now: float) -> None:
        speed = self.done / max(0.1, now - self._t0) / 1048576.0
        if self.total > 0:
            pct = min(100.0, self.done * 100.0 / self.total)
            text = f"{self.label} {self.done / 1048576:.1f}/{self.total / 1048576:.1f} MB  {pct:5.1f}%  {speed:.1f} MB/s"
        else:
            text = f"{self.label} {self.done / 1048576:.1f} MB  {speed:.1f} MB/s"
        sys.stdout.write("\r" + text + "   ")
        sys.stdout.flush()


# --------------------------------------------------------------------------- 网络出口（代理 / 直连）
# 背景（2026-12 实测）：figshare 会按来源 IP 直接返回 HTTP 403（Server: awselb/2.0，无 WAF 挑战页），
# 同一台机器上「开系统代理」能下、「关掉系统代理」就 403。urllib 只吃 HTTP_PROXY/HTTPS_PROXY 环境变量，
# 不会读 Windows「系统代理」设置，也不会自动发现本机正在运行的代理，所以这里统一做出口解析：
#   显式 --proxy / RETROSIN_MODEL_PROXY > 环境变量代理 > 注册表 ProxyServer > 本机常见代理端口 > 直连。
# 得到的出口一律是「完整代理 URL」，直连用 "direct" 表示（不走系统代理）。
_PROXY_CTX = threading.local()      # 当前线程使用的出口（供 _open_range / _download_single 等读取）
_PROXY_CACHE: Dict[str, Dict[str, object]] = {}
_PROXY_LOCK = threading.Lock()
_DIRECT = "direct"
_PROXY_PROBE_URL = "https://ndownloader.figshare.com/files/59511926"


def _norm_proxy(raw: object, default_scheme: str = "http") -> str:
    """把 host:port / http://host:port 等归一化成「代理 URL」；空值或 direct 返回 ""。"""
    s = str(raw or "").strip()
    if not s or s.lower() in _DIRECT_ALIASES:
        return ""
    if "://" not in s:
        s = ("socks5h://" if default_scheme == "socks5" else "http://") + s
    try:
        parts = urllib.parse.urlsplit(s)
        if not parts.hostname or not parts.port:
            return ""
    except ValueError:
        return ""
    return s


def _split_proxy_spec(raw: str) -> List[str]:
    out: List[str] = []
    for item in str(raw or "").split(";"):
        item = item.strip()
        if item:
            out.append(item)
    return out


def _env_proxy_values() -> List[str]:
    """环境变量里的代理（优先）；设置 RETROSIN_MODEL_PROXY=direct 时由调用方短路。"""
    try:
        g = urllib.request.getproxies()
    except Exception:  # noqa: BLE001
        g = {}
    vals: List[str] = []
    for scheme in ("https", "http"):
        v = g.get(scheme)
        if v:
            v = str(v)
            vals.append(v if "://" in v else "http://" + v)
    return vals


def _registry_proxy_values(include_disabled: bool = True) -> List[str]:
    """Windows「系统代理」注册表设置里的 ProxyServer（ProxyEnable=0 时仅作候选，默认不算数）。"""
    if os.name != "nt":
        return []
    try:
        import winreg  # type: ignore[import-not-found]
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Internet Settings")
        try:
            try:
                enabled = int(winreg.QueryValueEx(key, "ProxyEnable")[0])
            except OSError:
                enabled = 0
            if not enabled and not include_disabled:
                return []
            try:
                raw = str(winreg.QueryValueEx(key, "ProxyServer")[0])
            except OSError:
                return []
        finally:
            winreg.CloseKey(key)
    except Exception:  # noqa: BLE001
        return []
    out: List[str] = []
    for item in raw.split(";"):
        item = item.strip()
        if not item:
            continue
        if "=" in item:
            scheme, addr = item.split("=", 1)
            scheme = scheme.strip().lower()
            out.append(_norm_proxy(addr.strip(), "socks5" if scheme in ("socks", "socks5") else "http"))
        else:
            out.append(_norm_proxy(item))
    return [p for p in out if p]


def _tcp_to_http_proxy(proxy: str) -> str:
    """不可用出口的兄弟候选（socks5h://127.0.0.1:7897 探测失败时可再试 http://127.0.0.1:7897）。"""
    try:
        p = urllib.parse.urlsplit(proxy)
    except ValueError:
        return ""
    if p.scheme in ("socks5h", "socks5") and p.hostname and p.port:
        return f"http://{p.hostname}:{p.port}"
    return ""


def _local_proxy_candidates() -> List[str]:
    """本机常见代理端口的候选（http 优先，再 socks5h；只要端口在监听就当作候选）。"""
    out: List[str] = []
    for port in AUTO_PROXY_PORTS:
        try:
            with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
                pass
        except OSError:
            continue
        # 先 http：探测更快，且多数本地代理软件（Clash / mihomo / v2rayN 等）都直接监听 HTTP
        out.append(f"http://127.0.0.1:{port}")
        out.append(f"socks5h://127.0.0.1:{port}")
    return out


def _probe_proxy(proxy: str, url: str, timeout: float = 8.0) -> bool:
    """用一次极小的 Range 请求验证「该出口」能否拿到 figshare 数据（206/200 即视为可用）。"""
    if not proxy or proxy == _DIRECT:
        return False
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "*/*", "Range": "bytes=0-0",
    })
    try:
        with _proxy_opener(proxy).open(req, timeout=timeout) as resp:
            return resp.status in (200, 206)
    except Exception:  # noqa: BLE001
        return False


def _probe_direct(url: str, timeout: float = 8.0) -> bool:
    """直连探测（绕开一切环境变量代理）：能拿到 200/206 才算可用。"""
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "*/*", "Range": "bytes=0-0",
    })
    try:
        with _direct_opener().open(req, timeout=timeout) as resp:
            return resp.status in (200, 206)
    except Exception:  # noqa: BLE001
        return False


def _proxy_for_url(proxy: str, url: str) -> str:
    """本地 / 内网 / loopback 目标不走代理（与 NO_PROXY 语义一致，也避免把本地镜像绕进代理）。"""
    if not proxy or proxy == _DIRECT:
        return ""
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    if not host:
        return ""
    if host in ("localhost", "localhost.") or host.endswith(".local"):
        return ""
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private or ip.is_link_local:
            return ""
    except ValueError:
        pass
    return proxy


def _direct_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _proxy_opener(proxy: str) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))


def resolve_proxies(proxy_spec: str = "", url: str = _PROXY_PROBE_URL,
                    use_cache: bool = True, first_only: bool = False) -> List[str]:
    """解析并实测可用的网络出口，返回「可用出口列表」（第一项优先；元素是代理 URL 或 "direct"）。

    顺序：显式 proxy_spec / RETROSIN_MODEL_PROXY > 环境变量代理 > 注册表 ProxyServer（即使 ProxyEnable=0 也作候选）
          > 本机常见代理端口（仅监听中的） > direct。
    每个候选都会用一次 Range: bytes=0-0 探测目标地址；能拿到 206/200 的才算可用。
    first_only=True 时找到第一个可用出口就立即返回（启动下载/给出错误提示时用，避免不必要的串行探测）。
    全部都不通时仍返回 ["direct"]（由调用方报错并给出可操作提示）。
    """
    raw = str(proxy_spec or "").strip()
    if not raw:
        raw = (os.environ.get(PROXY_ENV) or "").strip()
    force_direct = raw.lower() in _DIRECT_ALIASES
    cache_key = f"{raw}\n{url}"
    if use_cache:
        with _PROXY_LOCK:
            hit = _PROXY_CACHE.get(cache_key)
        if hit is not None:
            return list(hit["list"])  # type: ignore[arg-type]
    cands: List[str] = []

    def _add(cand: str) -> None:
        if cand and cand not in cands:
            cands.append(cand)

    if force_direct:
        cands = [_DIRECT]
    else:
        for item in _split_proxy_spec(raw):
            _add(_norm_proxy(item))
        for item in _env_proxy_values():
            _add(_norm_proxy(item))
        for item in _registry_proxy_values(include_disabled=True):
            _add(item)
        for item in _local_proxy_candidates():
            _add(item)
        _add(_DIRECT)
    usable: List[str] = []
    for c in cands:
        if c == _DIRECT:
            ok = _probe_direct(url, timeout=10.0) or _probe_direct(url, timeout=12.0)
            if ok:
                usable.append(_DIRECT)
                if first_only:
                    break
            continue
        ok = _probe_proxy(c, url, timeout=10.0) or _probe_proxy(c, url, timeout=12.0)
        if not ok:
            alt = _tcp_to_http_proxy(c)
            if alt and alt not in cands and (_probe_proxy(alt, url, timeout=10.0) or _probe_proxy(alt, url, timeout=12.0)):
                c = alt
                ok = True
        if ok:
            usable.append(c)
            if first_only:
                break
    if not usable:
        usable = [_DIRECT]
    if use_cache:
        with _PROXY_LOCK:
            _PROXY_CACHE[cache_key] = {"list": usable, "t": time.time()}
    return list(usable)

def _clear_proxy_cache() -> None:
    with _PROXY_LOCK:
        _PROXY_CACHE.clear()


def _use_proxy(proxy: str) -> None:
    _PROXY_CTX.proxy = str(proxy or "")


def current_proxy() -> str:
    """当前线程正在使用的出口（"" 表示直连）。"""
    return str(getattr(_PROXY_CTX, "proxy", "") or "")


def _opener(url: str, proxy: Optional[str] = None) -> urllib.request.OpenerDirector:
    p = current_proxy() if proxy is None else str(proxy or "")
    p = _proxy_for_url(p, url)
    return _proxy_opener(p) if p else _direct_opener()


def _proxy_label(proxy: str) -> str:
    return "直连" if not proxy or proxy == _DIRECT else proxy


def _open_range(url: str, start: int, end: int, timeout: float = 30.0,
                proxy: Optional[str] = None):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "*/*",
        "Range": f"bytes={start}-{end}",
    })
    return _opener(url, proxy).open(req, timeout=timeout)



def candidate_urls(meta: Dict[str, object], override: str = "") -> List[str]:
    """按优先级返回该模型的候选下载地址（探测到第一个可用源就用它）。

    优先级：显式 --url > 环境变量 RETROSIN_MODEL_MIRROR > 官方 FIGSHARE_HOSTS。
    镜像模板可用 {key} / {fid} / {name} 占位符。
    国内备选（ModelScope）由 fallback_urls() 单独返回，只在上面这些源全部不可用时才用。
    """
    urls: List[str] = []
    if override:
        urls.append(override)
    mirror = (os.environ.get(MIRROR_ENV) or "").strip()
    if mirror and not override:
        for tpl in mirror.split(";"):
            tpl = tpl.strip()
            if not tpl:
                continue
            try:
                urls.append(tpl.format(key=meta.get("key", ""), fid=meta.get("figshare_file"),
                                       name=str(meta.get("dirname", "")) + ".zip"))
            except (KeyError, IndexError, ValueError):
                urls.append(tpl)
    if not override:
        for tpl in FIGSHARE_HOSTS:
            urls.append(tpl.replace("{fid}", str(meta["figshare_file"])))
    # 去重保序
    seen, out = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def fallback_urls(meta: Dict[str, object], override: str = "") -> List[str]:
    """国内备选下载地址：ModelScope 仓库文件直链（meta["modelscope"]，可放多个，用 ; 分隔）。

    优先级最低：只有 candidate_urls() 返回的官方源 / 镜像全部不可用时才会用到
    （例如 figshare 直连被 HTTP 403 且本机没有可用代理，或国际访问不可达）。
    """
    if override:
        return []
    raw = str(meta.get("modelscope") or "").strip()
    return [u.strip() for u in raw.split(";") if u.strip()] if raw else []


def _pick_source(urls: List[str], expected_mb: float = 0.0,
                 proxy: Optional[str] = None,
                 fallback: Optional[List[str]] = None) -> Tuple[str, int, bool]:
    """依次探测候选地址：先官方源，全部不可用时才试国内备选（ModelScope）。

    返回第一个可下载（Range 206/200，且不是区域/风控拦截页）的源的 (url, total, range_ok)。
    fallback 里的地址只在 urls 全部失败后才探测，并在日志 / 返回里保持真实 URL（无额外标记）。
    全部失败时抛错：若官方源失败过，错误消息保留官方源的说明（403 / 代理建议等），再附上备选失败原因。
    """
    last_main_err: Optional[Exception] = None
    last_err: Optional[Exception] = None
    for i, url in enumerate(urls):
        try:
            total, range_ok = probe_total(url, proxy=proxy)
            if total <= 0 and not range_ok:
                raise RuntimeError("返回空响应（可能被下载站风控拦截）")
            if i > 0:
                print(f"[下载源] 官方源不可用，已切换到备选：{url}")
            return url, total, range_ok
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if last_main_err is None:
                last_main_err = exc
            first = str(exc).splitlines()[0].strip() if str(exc).strip() else type(exc).__name__
            print(f"[下载源] 探测失败：{url} → {first}")
    fallback = fallback or []
    last_fb_err: Optional[Exception] = None
    # 显式指定了代理（proxy 非空）时按该出口试备选，不再擅自改直连；
    # 自动探测出来的出口则允许在备选失败时改直连（ModelScope 国内直连可达）。
    allow_direct = proxy is None or proxy == ""
    cur_outlet = current_proxy() if proxy is None else str(proxy or "")
    for i, url in enumerate(fallback):
        outlets = [cur_outlet]
        if allow_direct and cur_outlet not in ("", _DIRECT):
            outlets.append(_DIRECT)
        for outlet in outlets:
            try:
                total, range_ok = probe_total(url, proxy=outlet)
                if total <= 0 and not range_ok:
                    raise RuntimeError("返回空响应（可能被下载站风控拦截）")
                if i == 0 and outlet == outlets[0]:
                    print(f"[下载源] 官方源均不可用，改用国内备选（ModelScope）：{url}")
                elif outlet == _DIRECT and outlets[0] != _DIRECT:
                    print(f"[下载源] 国内备选改为直连（{url}）")
                if outlet != cur_outlet:
                    _use_proxy(outlet)
                return url, total, range_ok
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                last_fb_err = exc
                first = str(exc).splitlines()[0].strip() if str(exc).strip() else type(exc).__name__
                print(f"[下载源] 探测失败：{url} → {first}")
    if last_err is None:
        raise RuntimeError("没有可用的下载地址")
    if last_main_err is not None and last_fb_err is not None:
        # 官方源 + 国内备选都失败：保留官方源的完整说明，再补一句备选也失败
        msg = str(last_main_err)
        fb_first = str(last_fb_err).splitlines()[0].strip() if str(last_fb_err).strip() else type(last_fb_err).__name__
        raise RuntimeError(msg + f"\n  国内备选（ModelScope）同样不可用：{fb_first}") from last_err
    raise last_err


def _proxy_advice_text() -> str:
    """给用户的代理设置建议：先说明当前出口，再给出可操作步骤。"""
    cur = current_proxy()
    lines: List[str] = []
    if cur and cur != _DIRECT:
        lines.append(f"当前使用的网络出口：{cur}（仍失败可换一个代理重试，或加 --no-proxy 直连）")
    else:
        lines.append("当前为直连（未使用代理）")
    usable: List[str] = []
    try:
        # 复用本轮 install_model 开始时清空、随后探测填充的缓存，避免每条失败信息都重新扫一遍本机端口
        usable = [p for p in resolve_proxies(first_only=True) if p != _DIRECT]
    except Exception:  # noqa: BLE001
        usable = []
    if usable:
        lines.append(f"· 已探测到本机可用代理：{usable[0]}")
        lines.append(f"    重新执行并加 --proxy {usable[0]}，或设环境变量 {PROXY_ENV}={usable[0]}，管理后台网关进程也会自动探测")
    else:
        lines.append(f"· 未探测到本机可用代理：请先启动代理软件（如 Clash / mihomo），或用 --proxy http://127.0.0.1:7897 指定代理地址")
    return "\n".join(lines)


def probe_total(url: str, proxy: Optional[str] = None, timeout: float = 30.0) -> Tuple[int, bool]:
    """探测总大小与是否支持 Range。返回 (total, range_ok)。
    注意：
    - figshare 会按来源 IP 直接返回 HTTP **403**（Server: awselb/2.0；不是风控挑战，换 UA/Range 都无效），
      此时需要换一个网络出口（--proxy / RETROSIN_MODEL_PROXY / 镜像 / 浏览器下载）；
    - figshare 的网页入口偶尔会返回 HTTP **202 Accepted** + 空 body（人机校验/拦截响应），
      此时不能当成「空文件」继续下载（否则会得到 0 字节 zip），直接给出可操作提示。
    """
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", "Range": "bytes=0-0"})
    try:
        with _opener(url, proxy).open(req, timeout=timeout) as resp:
            if resp.status == 202:
                raise RuntimeError(_waf_hint(202, url))
            if resp.status == 206:
                cr = resp.headers.get("Content-Range") or ""
                if "/" in cr:
                    try:
                        return int(cr.rsplit("/", 1)[1]), True
                    except ValueError:
                        pass
            cl = resp.headers.get("Content-Length") or "0"
            return int(cl or 0), False
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_http_hint(exc, url)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"连接下载源失败：{exc.reason}（请检查网络或改用 --from-zip 导入本地压缩包）") from exc


def _waf_hint(code: int, url: str) -> str:
    """202（风控挑战页）/ 403（按来源 IP 的地域封锁）时的可操作提示。"""
    if code == 403:
        return (
            "下载源返回 HTTP 403（figshare 按来源 IP 限制访问，不是压缩包问题；"
            "直连被拒、开代理通常可下）。已尝试全部官方地址。\n"
            f"  {_proxy_advice_text()}\n"
            "  或改用浏览器打开下面地址下载 zip 后再导入：\n"
            f"    https://ndownloader.figshare.com/files/<fid>  （原始地址：{url}）\n"
            "    python scripts/download_model.py --model <key> --from-zip <zip路径>\n"
            f"  或自建镜像：设环境变量 {MIRROR_ENV}=<你的镜像地址模板>，或 --url <地址>"
        )
    return (
        f"下载源返回 HTTP {code}（下载站风控/人机校验拦截了脚本请求）。"
        "已尝试全部官方地址；可换一个网络出口重试，或改用浏览器打开下面地址下载 zip，再执行："
        f"\n    python scripts/download_model.py --model <key> --from-zip <zip路径>"
        f"\n  可用下载地址：https://ndownloader.figshare.com/files/<fid>"
        f"\n  或自建镜像：设置环境变量 {MIRROR_ENV}=<你的镜像地址模板>，或 --url <地址>"
        f"\n  {_proxy_advice_text()}"
        f"\n  原始地址：{url}"
    )


def _http_hint(exc: urllib.error.HTTPError, url: str) -> str:
    code = getattr(exc, "code", 0)
    if code in (202, 403):
        return _waf_hint(code, url)
    return f"下载源返回 HTTP {code}：{url}"


class _Cancelled(Exception):
    """在线下载被管理后台取消（与 Ctrl-C 区分，便于清理分片）。"""


def _download_range(url: str, path: Path, start: int, end: int, prog: _Progress,
                    cancel=None, proxy: Optional[str] = None) -> None:
    expected = end - start + 1
    for attempt in range(RETRIES):
        have = path.stat().st_size if path.is_file() else 0
        if have >= expected:
            return
        if have > 0 and attempt == 0:
            prog.add(have)  # 续传：把已落盘的部分计入进度
        try:
            with _open_range(url, start + have, end, proxy=proxy) as resp:
                if resp.status != 206:
                    raise RuntimeError(f"服务器未按分片返回（HTTP {resp.status}），无法断点续传")
                with path.open("ab" if have else "wb") as fh:
                    while True:
                        if cancel is not None and cancel():
                            raise _Cancelled()
                        buf = resp.read(262144)
                        if not buf:
                            break
                        fh.write(buf)
                        prog.add(len(buf))
            if path.stat().st_size >= expected:
                return
            raise RuntimeError("分片未下载完整")
        except _Cancelled:
            raise
        except urllib.error.HTTPError as exc:
            if attempt == RETRIES - 1:
                raise RuntimeError(_http_hint(exc, url)) from exc
            time.sleep(1.5 * (attempt + 1))
        except Exception:
            if attempt == RETRIES - 1:
                raise
            time.sleep(1.5 * (attempt + 1))


def _download_single(url: str, path: Path, prog: _Progress, cancel=None,
                     proxy: Optional[str] = None) -> None:
    for attempt in range(RETRIES):
        have = path.stat().st_size if path.is_file() else 0
        headers = {"User-Agent": UA, "Accept": "*/*"}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            req = urllib.request.Request(url, headers=headers)
            with _opener(url, proxy).open(req, timeout=60) as resp:
                if getattr(resp, "status", 200) in (202, 403):
                    raise RuntimeError(_waf_hint(resp.status, url))
                if have and resp.status != 206:
                    have = 0  # 服务器不支持续传，重新下载
                mode = "ab" if have else "wb"
                with path.open(mode) as fh:
                    while True:
                        if cancel is not None and cancel():
                            raise _Cancelled()
                        buf = resp.read(262144)
                        if not buf:
                            break
                        fh.write(buf)
                        prog.add(len(buf))
            return
        except _Cancelled:
            raise
        except urllib.error.HTTPError as exc:
            if attempt == RETRIES - 1:
                raise RuntimeError(_http_hint(exc, url)) from exc
            time.sleep(1.5 * (attempt + 1))
        except Exception:
            if attempt == RETRIES - 1:
                raise
            time.sleep(1.5 * (attempt + 1))


def _overall_timeout(total: float, done: int, speed: float) -> float:
    """根据剩余量与当前速度估算下载总时限：正常 6 线程给 1.6 倍余量；慢速代理给足时间。

    下限 12 分钟（覆盖 272MB / 0.38MB/s ≈ 12 分钟），上限 24 小时；速度为 0 时按 ~15KB/s 估。
    """
    bytes_left = max(0.0, total - done)
    est = bytes_left / max(speed, 15728.64)  # 1.5 KB/s 下限，避免除零/极小值
    return max(720.0, min(86400.0, est * 1.6))


def download(url: str, dest: Path, threads: int, label: str,
             on_progress=None, cancel=None, proxy: Optional[str] = None) -> None:
    """下载到 dest。on_progress("downloading", done, total, speed_bps) / cancel()->bool 可选（管理后台用）。

    proxy 为空时使用当前线程已选定的出口（current_proxy()）；"direct" 表示强制直连。
    支持断点续传（分片保留在 <dest>.parts/），总时限按当前速度与剩余量动态计算。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    eff_proxy = current_proxy() if proxy is None else str(proxy or "")
    total, range_ok = probe_total(url, proxy=eff_proxy)
    prog = _Progress(total, label)
    if on_progress is not None:
        orig_add = prog.add

        def _add(n: int) -> None:
            orig_add(n)
            on_progress("downloading", prog.done, prog.total, prog.done / max(0.1, time.time() - prog._t0))

        prog.add = _add  # type: ignore[method-assign]

    def _noop_prog() -> None:
        if on_progress is not None:
            on_progress("downloading", prog.done, prog.total, prog.done / max(0.1, time.time() - prog._t0))

    n = max(1, min(threads, 8))
    if total <= 0 or not range_ok or n <= 1 or total < 2 * CHUNK:
        prog.render()
        _download_single(url, dest, prog, cancel=cancel, proxy=eff_proxy)
        prog.render()
        _noop_prog()
        sys.stdout.write("\n")
        return
    chunk = (total + n - 1) // n
    parts = dest.parent / (dest.name + ".parts")
    parts.mkdir(parents=True, exist_ok=True)
    jobs: List[Tuple[Path, int, int]] = []
    for i in range(n):
        s = i * chunk
        e = min(total - 1, s + chunk - 1)
        if s > e:
            break
        jobs.append((parts / f"part-{i:02d}", s, e))
    prog.render()
    t0 = time.time()
    try:
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = [pool.submit(_download_range, url, p, s, e, prog, cancel, eff_proxy) for p, s, e in jobs]
            while True:
                if all(f.done() for f in futures):
                    break
                if cancel is not None and cancel():
                    raise _Cancelled()
                speed = prog.done / max(1e-6, time.time() - t0)
                budget = _overall_timeout(total, prog.done, speed)
                if time.time() - t0 > budget:
                    for f in futures:
                        f.cancel()
                    raise RuntimeError(
                        f"下载超时：已下载 {prog.done / 1048576:.1f} / {total / 1048576:.1f} MB，"
                        f"最近速度 {speed / 1048576:.2f} MB/s（分片已保留，可重试续传；"
                        f"若经代理过慢，建议改用镜像或浏览器下载 zip 后导入）")
                time.sleep(0.25)
            for fut in futures:
                fut.result()
    except _Cancelled:
        sys.stdout.write("\n")
        raise
    except Exception:
        sys.stdout.write("\n")
        raise
    prog.render()
    sys.stdout.write("\n")
    with dest.open("wb") as out:
        for p, _s, _e in jobs:
            with p.open("rb") as fh:
                shutil.copyfileobj(fh, out, length=4 * 1024 * 1024)
    shutil.rmtree(parts, ignore_errors=True)
    got = dest.stat().st_size
    if total and got != total:
        raise RuntimeError(f"合并后大小不一致：{got} / {total}")
    _noop_prog()
    print(f"下载完成：{dest}（{got / 1048576:.1f} MB）")


def md5_of(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(4 * 1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def verify_md5(path: Path, expected: str) -> None:
    if not expected:
        return
    t0 = time.time()
    print("校验 MD5 …", end="", flush=True)
    got = md5_of(path)
    if got.lower() != expected.lower():
        print()
        raise RuntimeError(f"MD5 不匹配（期望 {expected}，实际 {got}），压缩包可能损坏，请重新下载")
    print(f" 通过（{time.time() - t0:.0f}s）")


# --------------------------------------------------------------------------- 解压
def extract_zip(zip_path: Path, target: Path, on_progress=None, cancel=None) -> None:
    """把 zip 解压到 target（先解到临时目录再原子替换，避免半成品目录被误判已安装）。

    on_progress("extracting", done_bytes, total_bytes, name) / cancel()->bool 可选（管理后台用）。
    """
    tmp = target.parent / (target.name + ".extracting")
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            bad = [n for n in zf.namelist() if n.startswith("/") or ".." in Path(n).parts]
            if bad:
                raise RuntimeError("压缩包包含非法路径：" + bad[0])
            names = zf.namelist()
            # 兼容「外层多了一层目录」的包：若所有条目都以同一目录名开头，剥掉该层
            tops = {n.split("/", 1)[0] for n in names if n.strip("/")}
            single_dir = len(tops) == 1 and any(n.startswith(next(iter(tops)) + "/") for n in names)
            prefix = (next(iter(tops)) + "/") if single_dir else ""
            infos = [i for i in zf.infolist() if not i.filename.endswith("/")]
            total_bytes = sum(max(0, int(i.file_size or 0)) for i in infos) or 1
            done_bytes = 0
            for info in infos:
                if cancel is not None and cancel():
                    raise _Cancelled()
                name = info.filename
                if prefix and name.startswith(prefix):
                    name = name[len(prefix):]
                if not name or name.startswith("/") or ".." in Path(name).parts:
                    continue
                out = tmp / name
                out.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, out.open("wb") as dst:
                    while True:
                        if cancel is not None and cancel():
                            raise _Cancelled()
                        buf = src.read(4 * 1024 * 1024)
                        if not buf:
                            break
                        dst.write(buf)
                        done_bytes += len(buf)
                        if on_progress is not None:
                            on_progress("extracting", done_bytes, total_bytes, name.rsplit("/", 1)[-1])
    except _Cancelled:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    tmp.replace(target)


# --------------------------------------------------------------------------- 主流程
class _NullLogger:
    """install_model 的默认日志器（脚本调用可传 print）。"""

    def __call__(self, msg: str) -> None:
        print(msg, flush=True)


def install_model(key: str, models_dir: Path, *, from_zip: str = "", url: str = "",
                  threads: int = DEFAULT_THREADS, force: bool = False, keep_zip: bool = False,
                  no_checksum: bool = False, check: bool = False, proxy: str = "",
                  log: Optional[Any] = None, on_progress: Optional[Any] = None,
                  cancel: Optional[Any] = None) -> Dict[str, Any]:
    """单模型安装（下载 → 校验 → 解压 → 校验权重），供脚本与 Web 管理后台共用。

    返回 {"key", "ok" ("ok"|"skipped"|"error"), "target", "zip_path", "error"}。
    log(msg) 写日志；on_progress(phase, done, total, detail) 汇报阶段进度；
    cancel()->bool 返回 True 时中止（下载/解压/校验均会尽快退出）。
    proxy: 显式代理（如 http://127.0.0.1:7897，多个用 ; 分隔；direct/none 强制直连）；
           为空时自动解析（RETROSIN_MODEL_PROXY > 环境变量 > 系统代理设置 > 本机常见代理端口 > 直连）。
    取消时抛 _Cancelled；其他失败抛 RuntimeError/ValueError（消息为中文可读文本）。
    """
    emit = log if log is not None else _NullLogger()
    prog = on_progress if on_progress is not None else (lambda *a: None)
    cancelled = cancel if cancel is not None else (lambda: False)
    if key not in MODELS:
        raise ValueError(f"未知模型 key：{key}（可选：{', '.join(MODELS)}）")
    meta = MODELS[key]
    dirname = str(meta["dirname"])
    target = Path(models_dir) / dirname
    kind = str(meta["kind"])
    label = f"{key}"
    if is_installed(target, kind) and not force:
        emit(f"[跳过] {key} 已安装：{target}")
        return {"key": key, "ok": "skipped", "target": str(target), "zip_path": "", "error": ""}
    if check:
        emit(f"[未安装] {key} → 应为 {target}")
        return {"key": key, "ok": "error", "target": str(target), "zip_path": "",
                "error": "未安装"}

    zip_path: Optional[Path] = None
    if from_zip:
        src = Path(from_zip).expanduser()
        if src.is_dir():
            src = src / f"{dirname}.zip"
        if not src.is_file():
            raise FileNotFoundError(f"找不到本地压缩包：{src}")
        zip_path = src
        emit(f"[导入] {key} ← {zip_path}")
    else:
        urls = candidate_urls({**meta, "key": key}, url or "")
        fb_urls = fallback_urls({**meta, "key": key}, url or "")
        zip_path = DL_DIR / f"{dirname}.zip"
        if force and zip_path.exists():
            zip_path.unlink()
        # ---- 网络出口解析：显式 --proxy / RETROSIN_MODEL_PROXY / 环境变量 / 系统代理 / 本机代理端口 / 直连
        try:
            _clear_proxy_cache()
            usable = resolve_proxies(proxy, first_only=True)
        except Exception:  # noqa: BLE001
            usable = [_DIRECT]
        chosen = usable[0] if usable else _DIRECT
        _use_proxy(chosen)
        emit(f"[代理] 使用出口：{_proxy_label(chosen)}")
        emit(f"[下载] {key}（{int(meta['zip_bytes']) / 1048576:.0f} MB，{threads} 线程，共 {len(urls) + len(fb_urls)} 个候选源）")
        prog("probing", 0, int(meta.get("zip_bytes") or 0), "正在探测可用下载源…")
        try:
            url_sel, total, _range_ok = _pick_source(urls, fallback=fb_urls)
        except Exception as first_exc:  # noqa: BLE001
            # 当前出口失败（例如直连被 figshare 403）时，再探测本机是否有可用代理，有就换过去重试一次
            alt = ""
            try:
                _clear_proxy_cache()
                for cand in resolve_proxies(proxy, url=urls[0], first_only=True):
                    if cand != chosen and cand not in ("", _DIRECT):
                        alt = cand
                        break
                    if cand == _DIRECT and chosen != _DIRECT:
                        alt = _DIRECT
                        break
            except Exception:  # noqa: BLE001
                alt = ""
            if alt:
                emit(f"[代理] 当前出口（{_proxy_label(chosen)}）不可用，改用：{_proxy_label(alt)}")
                _use_proxy(alt)
                chosen = alt
                url_sel, total, _range_ok = _pick_source(urls, fallback=fb_urls)
            else:
                raise first_exc
        if total and int(meta["zip_bytes"]) and total != int(meta["zip_bytes"]):
            emit(f"[提示] 源报告大小 {total} 与官方 {meta['zip_bytes']} 不一致，仍继续下载并做 MD5 校验")
        # 出口可能在探测备选源时被改成直连（国内备选直连可达），这里以当前实际出口为准
        chosen = current_proxy() or _DIRECT
        emit(f"[来源] {url_sel}")
        prog("downloading", 0, total or int(meta.get("zip_bytes") or 0),
             f"正在下载（{threads} 线程，{_proxy_label(chosen)}）：{url_sel}")
        download(url_sel, zip_path, threads, label, on_progress=on_progress, cancel=cancel)
        if cancelled():
            raise _Cancelled()
        if not no_checksum:
            prog("verifying", 0, 0, "正在校验压缩包 MD5…")
            emit("校验 MD5 …")
            verify_md5(zip_path, str(meta.get("md5") or ""))
            emit("MD5 校验通过")

    if cancelled():
        raise _Cancelled()
    emit(f"[解压] {zip_path.name} → {target}")
    prog("extracting", 0, 1, f"正在解压到 {target.name}/")
    extract_zip(zip_path, target, on_progress=on_progress, cancel=cancel)
    if not is_installed(target, kind):
        raise RuntimeError(f"解压完成但未找到权重文件，请检查压缩包内容（应为 models.json 或 combined.ckpt）：{target}")
    emit(f"[完成] {key} 已安装：{target}")
    if not keep_zip and zip_path is not None and zip_path.parent == DL_DIR:
        try:
            zip_path.unlink()
        except OSError:
            pass
    prog("done", 1, 1, f"{key} 已安装：{target}")
    return {"key": key, "ok": "ok", "target": str(target), "zip_path": str(zip_path or ""), "error": ""}


def install_one(key: str, models_dir: Path, args: argparse.Namespace) -> int:
    """命令行入口：复用 install_model（与 Web 管理后台同一套下载/校验/解压逻辑）。"""
    try:
        install_model(
            key, models_dir,
            from_zip=args.from_zip or "",
            url=args.url or "",
            threads=args.threads,
            force=args.force,
            keep_zip=args.keep_zip,
            no_checksum=args.no_checksum,
            check=args.check,
            proxy=getattr(args, "proxy", "") or "",
            log=print,
        )
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] {key}：{exc}", file=sys.stderr)
        return 1


def cmd_list(models_dir: Path) -> int:
    print(f"模型目录：{models_dir}\n")
    print(f"{'key':<18}{'目录名':<36}{'大小(压缩)':<12}状态")
    for key, meta in MODELS.items():
        target = models_dir / str(meta["dirname"])
        ok = is_installed(target, str(meta["kind"]))
        mb = int(meta["zip_bytes"]) / 1048576.0
        print(f"{key:<18}{str(meta['dirname']):<36}{mb:>7.0f} MB   {'已安装' if ok else '未安装'}")
    print("\n下载：python scripts/download_model.py --model uspto50k")
    print("导入：python scripts/download_model.py --model uspto50k --from-zip <zip路径>")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="RetroSyn 模型权重下载 / 导入工具")
    ap.add_argument("--list", action="store_true", help="列出模型清单与安装状态")
    ap.add_argument("--model", action="append", default=[], help="模型 key（可重复）或 all")
    ap.add_argument("--models-dir", default="", help="模型权重目录（默认取 Web 设置 / <应用目录>/models）")
    ap.add_argument("--from-zip", default="", help="从本地 zip 导入（不联网下载）")
    ap.add_argument("--url", default="", help="自定义下载地址（覆盖官方自动选源）")
    ap.add_argument("--no-proxy", dest="proxy", action="store_const", const="direct", default="",
                    help="强制直连（不走任何代理；默认会自动尝试本机代理）")
    ap.add_argument("--proxy", dest="proxy", default="",
                    help="指定下载代理，如 http://127.0.0.1:7897（多个用 ; 分隔；设为 direct 等同 --no-proxy）")
    ap.add_argument("--threads", type=int, default=DEFAULT_THREADS, help="分片下载线程数（默认 6）")
    ap.add_argument("--force", action="store_true", help="已安装也重新下载/解压")
    ap.add_argument("--keep-zip", action="store_true", help="下载后保留压缩包")
    ap.add_argument("--no-checksum", action="store_true", help="跳过 MD5 校验")
    ap.add_argument("--check", action="store_true", help="只检查安装状态，不下载")
    ap.add_argument("--urls", action="store_true", help="打印每个模型的候选下载地址（含自建镜像），不下载")
    args = ap.parse_args()

    models_dir = Path(args.models_dir).expanduser() if args.models_dir else configured_models_dir()
    if args.list:
        return cmd_list(models_dir)

    if args.urls:
        print(f"候选下载地址（按探测顺序；官方源全部不可用时才用国内备选；可设 {MIRROR_ENV} 或 --url 覆盖）：\n")
        for key, meta in MODELS.items():
            print(f"{key}:")
            for u in candidate_urls({**meta, "key": key}, args.url):
                print(f"  {u}")
            for u in fallback_urls({**meta, "key": key}, args.url):
                print(f"  {u}  （国内备选，仅在官方源全部不可用时使用）")
            print()
        print("网络出口（探测可用后按优先顺序使用；--proxy / --no-proxy 可强制指定）：")
        try:
            _clear_proxy_cache()
            for p in resolve_proxies(args.proxy or ""):
                print(f"  {_proxy_label(p)}")
        except Exception as exc:  # noqa: BLE001
            print(f"  探测失败：{exc}")
        return 0

    keys: List[str] = []
    for item in args.model:
        if item == "all":
            keys = list(MODELS)
            break
        if item not in MODELS:
            print(f"未知模型 key：{item}（可选：{', '.join(MODELS)} 或 all）", file=sys.stderr)
            return 2
        if item not in keys:
            keys.append(item)
    if not keys:
        ap.print_help()
        print(f"\n可用模型：{', '.join(MODELS)}", file=sys.stderr)
        return 2

    if args.from_zip and len(keys) > 1:
        print("--from-zip 一次只能导入一个模型，请分别执行", file=sys.stderr)
        return 2

    rc = 0
    for key in keys:
        try:
            rc = max(rc, install_one(key, models_dir, args))
        except KeyboardInterrupt:
            print("\n已中断（分片保留在 data/bootstrap/models_dl/*.parts，下次同命令自动续传）")
            return 130
        except Exception as exc:  # noqa: BLE001
            print(f"[失败] {key}：{exc}", file=sys.stderr)
            rc = 1
    if rc == 0 and not args.check:
        print("\n下一步：管理后台 http://127.0.0.1:8001/admin →「模型管理」→ 点击对应模型的「加载」。")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
