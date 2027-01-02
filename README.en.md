# RetroSyn Model Service (retrosyn-infer)

[简体中文](README.md) | **English**

[![Docker](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docker.yml/badge.svg)](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docker.yml)
[![License](https://img.shields.io/badge/License-MIT-blue)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Docker Pulls](https://img.shields.io/docker/pulls/qirly/retrosyn-infer)](https://hub.docker.com/r/qirly/retrosyn-infer)
[![image](https://img.shields.io/badge/image-docker.io%2Fqirly%2Fretrosyn--infer-2496ED?logo=docker&logoColor=white)](https://hub.docker.com/r/qirly/retrosyn-infer)
[![Docs](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docs-pages.yml/badge.svg)](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docs-pages.yml)
[![Docs site](https://img.shields.io/badge/docs-yijiu2025.github.io%2Fretrosyn--infer-2f6feb)](https://yijiu2025.github.io/retrosyn-infer/)

> 📖 **Documentation site**: <https://yijiu2025.github.io/retrosyn-infer/> (guides / reference / engineering, built with VitePress; local `npm run docs:dev`, config in `docs/.vitepress/config.mjs`)

[简体中文](README.md) is the **primary, authoritative version** of this README; this English file is a synced mirror. When the two disagree, the Chinese version and the code win.

The local **retrosynthesis model service** of RetroSyn (RSIP v1): one folder, zero `.env`, zero environment variables — clone from GitHub, double-click the launcher, and the runtime and dependencies are installed online.

- Single-step retrosynthesis prediction, multi-step route search, forward feasibility, standalone forward prediction, RDKit chemistry tools
- One public endpoint: **`POST http://127.0.0.1:8001/`**, with the `action` field selecting the service (`/v1/*` is kept for internal compatibility only)
- Gateway `:8001` starts instantly (does not `import torch`); models live in dedicated worker subprocesses (`127.0.0.1:8111~8114`)
- Built-in local admin console at `http://127.0.0.1:8001/admin` (models / install models (download and deploy weights directly) / API keys / API docs / settings / logs …)
- Weights are not in the repo: ~300 source files, **no `runtime/`, `data/`, `models/`** — those are generated on first use or provided by you

> Version note: service version **0.3.16** (`VERSION` in `app/config.py`, shown by the admin console and health check); installer version **0.4.0** (`VERSION` in `scripts/bootstrap.py`, used to judge old local environments and install plans).

---

## Contents

1. [Requirements](#1-requirements)
2. [Get the code](#2-get-the-code)
   - [2.2 Docker deployment (container images)](#22-docker-deployment-container-images)
3. [First install (Windows)](#3-first-install-windows)
4. [First install (Linux / macOS)](#4-first-install-linux--macos)
5. [Put model weights in place](#5-put-model-weights-in-place)
6. [Open the admin console (important)](#6-open-the-admin-console-important)
7. [Call the API (single endpoint `POST /`)](#7-call-the-api-single-endpoint-post-)
8. [GPU acceleration: switch on demand](#8-gpu-acceleration-switch-on-demand)
9. [Model list and resource requirements](#9-model-list-and-resource-requirements)
10. [Admin console menu overview](#10-admin-console-menu-overview)
11. [FAQ](#11-faq)
12. [Directory layout and configuration](#12-directory-layout-and-configuration)
13. [Sponsorship and official account](#13-sponsorship-and-official-account)
14. [Related projects](#14-related-projects)
15. [Contributing / reporting issues](#15-contributing--reporting-issues)
16. [License](#16-license)

---

## 1. Requirements

| Item | Requirement |
| --- | --- |
| OS | Windows 10/11 x64, or Linux x64 / arm64 (Ubuntu 22.04+), macOS also works; Docker images are also provided (see 2.2 and [`docs/DOCKER.md`](docs/DOCKER.md)) |
| Disk | Source + runtime ~**2.2 GB** (CPU; the GPU build adds ~2.1 GB of downloads) + model weights on demand (0.4–4.9 GB per model) |
| Network | Internet for the first install (China mirrors are auto-selected); model weights come from figshare (a browser works too) |
| Python | **Not required** — the installer fetches a portable Python 3.10 automatically |

> On Windows, when a usable NVIDIA GPU is present (driver CUDA ≥ 12.1), the install page **selects the GPU build first** (CUDA 12.1, ~2.3 GB); with no usable GPU it falls back to CPU automatically. You can also change the selection on the install page.

---

## 2. Get the code

```bash
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
```

You can also click **Code → Download ZIP** on the GitHub page and unpack it — the result is the same.

After cloning you should see `start.bat`, `start.sh`, `app/`, `core/`, `scripts/`, `requirements.txt`, `README.md`, `README.en.md`. There is **no** `runtime/`, `data/` or `models/` yet — that is expected; the first launch creates them.

> Line endings are configured in `.gitattributes`: `*.bat / *.cmd / *.ps1` use CRLF, everything else LF; cloning on Windows needs no extra `autocrlf` handling.

### 2.1 Full flow right after cloning (Linux / macOS, four steps)

```bash
# ① clone the source
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer

# ② install the runtime and start the gateway in one command (progress is printed live; CPU build ~6 minutes)
#    The direct installer asks which PyTorch build to install: 1 auto (recommended) / 2 GPU / 3 CPU
chmod +x start.sh scripts/*.sh
./start.sh --install=direct

#    To skip the prompt and choose explicitly:
#    ./start.sh --install=direct --mode=auto   # auto: GPU build (CUDA 12.1, ~2.3 GB) when a usable NVIDIA GPU is found
#    ./start.sh --install=direct --mode=gpu    # force GPU build (falls back to CPU when no usable GPU)
#    ./start.sh --install=direct --mode=cpu    # force CPU build (~143 MB)

# ③ (optional) download the default model weights in another terminal (~272 MB; auto-switches to ModelScope when figshare is unavailable)
#    You can skip this: log into the admin console and download/deploy directly on the "Install Models" page
./runtime/bin/python scripts/download_model.py --model uspto50k

# ④ open http://127.0.0.1:8001/admin in a browser → set the admin password →
#    download and deploy uspto50k on the "Install Models" page (or import a zip) →
#    click "Load" on uspto50k under "Models" and wait for ready → type CC(=O)Oc1ccccc1C(=O)O
#    (aspirin) on the "Debug" page to see retrosynthesis predictions
```

- Step ③ needs no command line: on **Models → Install Models** in the admin console click **Online download** for `uspto50k` to download, verify MD5 and deploy automatically (a **Choose zip** offline import is also available).
- Command-line equivalents for step ④ (loading, debug inference) are in [`docs/LINUX-MACOS-INSTALL.md`](docs/LINUX-MACOS-INSTALL.md) section 3.
- For unattended installs: `./start.sh --install=direct --mode=auto --mirror=tsinghua --models-dir=/data/retrosyn/models`, then set up systemd / tmux.
- Windows: double-click `start.bat`; the remaining steps are the same as section 3.

**Linux and macOS commands are identical (`./start.sh`); `./start.sh` picks the run mode from the environment**

Linux / macOS share one `start.sh` (bash), so every command applies to both; Windows uses `start.bat`. After the runtime is installed, `./start.sh` (also auto-resumed after `./start.sh --install=direct`) chooses automatically:

| Environment | What `./start.sh` does | Equivalent explicit command | Opens a browser? |
|---|---|---|---|
| macOS desktop session | Background + menu-bar RetroSyn icon, terminal can be closed | `./start.sh --tray` | Opens the admin console once |
| macOS headless / SSH | Background only, no browser | `./start.sh --background --no-open` | No; open the printed URL |
| Linux desktop (`DISPLAY` / Wayland) | Background + system-tray RetroSyn icon, terminal can be closed | `./start.sh --tray` | Opens the admin console once |
| Linux server / SSH (no desktop) | Background, **never opens a browser**, prints URL and remote-access help | `./start.sh --background --no-open` | No; open manually |
| Container (Docker / Podman / K8s) | Foreground (keeps PID 1 alive), listens on `0.0.0.0`, logs to `docker logs`, no browser | `./start.sh --foreground` | No; access via `-p` mapping |

Manual selection (identical on Linux / macOS):

```bash
./start.sh --tray              # background + tray/menu-bar icon (macOS menu bar; Linux desktop tray)
./start.sh --background        # background only (recommended for servers / SSH; containers switch to foreground)
./start.sh --tray --no-open    # background and do not open a browser
./start.sh --foreground        # force foreground (keeps the terminal, Ctrl+C stops; container default)
./start.sh --no-open           # do not open a browser (combines with the modes above)
./start.sh --host=0.0.0.0      # listen on all interfaces for remote access (same as RETROSIN_HOST=0.0.0.0)
```

- Background mode returns the terminal; logs go to `data/launcher.log` and `data/gateway.log`; stop with `kill $(cat data/launcher.pid)` (or "Quit service" in the tray / menu bar on a desktop).
- **Every system with a GUI shows a tray icon**: Windows system tray (bottom right, `start.bat`), macOS menu bar, Linux desktop tray. In any local graphical session (macOS Aqua; Linux with `DISPLAY` / `WAYLAND_DISPLAY` / `XDG_CURRENT_DESKTOP`), even `--background` / `--foreground` is switched to `--tray`; only headless SSH / servers / containers allow pure background or foreground. The Linux tray needs `pystray` + `python-xlib` (installed by the installer): KDE / XFCE / Cinnamon work out of the box; GNOME hides XEmbed trays by default and needs the AppIndicator extension. Without a usable tray area the gateway still runs fine in the background.
- **Container environments (Docker / Podman / Kubernetes)**: detected via `/.dockerenv`, `/.containerenv`, cgroup markers or `RETROSIN_CONTAINER=1`; forced foreground, listens on `0.0.0.0`, no tray icon, no browser, `--background` / `--tray` are ignored with a notice; see 2.2 and [`docs/DOCKER.md`](docs/DOCKER.md).
- **Linux servers never launch a browser**: under SSH (`SSH_CONNECTION` / `SSH_TTY`) or with no `DISPLAY` / `WAYLAND_DISPLAY` / `XDG_CURRENT_DESKTOP`, `xdg-open` is not called and the URL plus guidance are printed. The service listens on `127.0.0.1` by default; for remote access choose one:
  1. **SSH tunnel (recommended)**: run `ssh -L 8001:127.0.0.1:8001 user@server-ip` on your own machine, then open `http://127.0.0.1:8001/admin`;
  2. **Listen externally**: `RETROSIN_HOST=0.0.0.0 ./start.sh --background` (or `./start.sh --host=0.0.0.0 --background`), then open `http://server-ip:8001/admin` (mind the firewall; put a public deployment behind a TLS reverse proxy).
- Running `./start.sh` again while the service is already running does not start a second copy; it opens the admin console (background mode exits silently).
- Uninstall / clean reinstall: `./scripts/uninstall.sh` (see section 4).

### 2.2 Docker deployment (container images)

GitHub Actions builds the CPU image and **publishes it to both GitHub Container Registry and Docker Hub** ([`.github/workflows/docker.yml`](.github/workflows/docker.yml), both pull anonymously):

| Registry | Image |
| --- | --- |
| Docker Hub | `docker.io/qirly/retrosyn-infer:latest` (`main`) / `:vX.Y.Z` (tag) / `:sha-<short>` |
| GitHub Container Registry | `ghcr.io/yijiu2025/retrosyn-infer:latest` (same tags) |

The repo root provides `Dockerfile` and `docker-compose.yml`; the full guide (env vars, offline weights, remote access, local build, troubleshooting) is in [`docs/DOCKER.md`](docs/DOCKER.md).

```bash
# Option 1: docker run (first start auto-downloads uspto50k weights, ~272 MB)
docker run -d --name retrosyn-infer -p 8001:8001 \
  -v retrosyn-models:/app/models -v retrosyn-data:/app/data \
  --restart unless-stopped \
  docker.io/qirly/retrosyn-infer:latest   # or ghcr.io/yijiu2025/retrosyn-infer:latest

# Option 2: docker compose from the repo root
docker compose pull && docker compose up -d

# Option 3: local build (no ghcr dependency)
docker build -t retrosyn-infer:local .
```

- The container detects its environment: **foreground (logs to `docker logs`), listens on `0.0.0.0`, no browser, no tray icon**; `--background` / `--tray` are ignored.
- Persistence: mount `/app/models` (weights) and `/app/data` (admin password, API keys, settings, logs); on first start models are downloaded according to `RETROSIN_AUTO_DOWNLOAD_MODELS`; set it to `none` to disable and handle them on the **Install Models** page.
- The image is `linux/amd64` CPU-only with all dependencies preinstalled; open `http://127.0.0.1:8001/admin` from the host browser.
- Progress / logs: `docker logs -f retrosyn-infer`; `--restart unless-stopped` (compose default) brings the container back after exit or host reboot.
- Without building an image you can mount the source into any Linux container and run `./start.sh --install=direct --mode=cpu --auto`; the container detection picks direct install + foreground (see `docs/DOCKER.md` section 8).

---

## 3. First install (Windows)

**Step 1: double-click `start.bat`** (or "Run as administrator"; normal permissions are enough).

The console prints:

```
[RetroSyn] 未找到便携 Python，正在打开安装确认页...
[RetroSyn] 请点击页面上的「确定安装」后才会开始下载与安装。
```

and opens the **install confirm page** at **`http://127.0.0.1:8001/`** in your browser (nothing is downloaded at this stage).

**Step 2: review the plan on the confirm page, then click 「确定安装」**

The page lists:

- System info and GPU detection (e.g. "GPU detected: NVIDIA GeForce RTX 4070 · 12 GB VRAM · driver 616.92")
- Install plan: portable Python 3.10 (~35 MB) + dependencies (CPU plan ~193 MB, GPU plan ~2347 MB), expected total download and mirrors
- Options:
  - **Compute mode**: default `Auto (prefer GPU when available, otherwise CPU)`; or `GPU first (CUDA 12.1, ~2.3 GB)` / `CPU mode`
  - **Download mirror**: default `Auto speed test (recommended)`, or Tsinghua / USTC / Aliyun / Tencent / official PyPI
  - **Models directory**: empty = `models/` inside the app folder; **Choose directory** opens a picker for any folder (**Chinese paths supported**)
- Clicking **「确定安装」** starts the download.

**Step 3: wait for the install to finish**

The page shows live progress (downloaded / total, speed, current package). You can **abort and clean up** at any time, or close the page and double-click `start.bat` again. When done you are redirected to the admin console `http://127.0.0.1:8001/admin`.

> **The install phase only installs the runtime and Python dependencies; it does not download or install model weights.** Weights are large (0.4–4.9 GB each) and you should choose the disk. After installing, log into the admin console and on **Models → Install Models** click **Online download** (downloads, verifies and deploys directly into the models directory) or **Choose zip** for an offline import (a banner on the Models page also links there). Then click **Load** under **Models** to start inference. See section 5.

**Step 4: background daemon + system tray**

When the install finishes, `start.bat` starts the **background daemon** and exits (no console window):

- A purple icon appears in the system tray (bottom right)
- **Left-click** → open the admin console
- Right-click menu: `Open admin console` / `Copy admin URL` / `Restart service` / `Quit service`
- Closing the browser or terminal does **not** stop the service
- In daemon mode (`pythonw`, no console), subprocesses such as `nvidia-smi` / file pickers / `pip` run with `CREATE_NO_WINDOW`, so **no black cmd windows flash** (the old per-5-second GPU probe window is fixed)

**Double-clicking `start.bat` again while running**: no second copy; it opens the admin console and says the service is already running.

**Background run and uninstall on macOS / Linux**

```bash
./start.sh --tray         # background + macOS menu-bar icon (no terminal; Linux falls back to background without a tray)
./start.sh --background   # background only, no tray/menu-bar icon
./start.sh --tray --no-open  # background and no browser
./scripts/uninstall.sh    # stop the service and remove runtime/ and data/, keeping models/
./scripts/uninstall.sh --yes --with-models   # also remove model weights
```

> macOS has no "bottom-right tray"; the equivalent is the **menu bar at the top right**: click the purple RetroSyn icon for "Open admin console / Copy admin URL / Restart service / Quit service". Logs: `data/launcher.log` and `data/gateway.log`.

> Install logs: `data/bootstrap/install.log` (installer) and `data/bootstrap/bootstrap-py.log` (dependency install). On failure `start.bat` prints the last 12 lines of `bootstrap-py.log`.

> If the `start.bat` window flashes or does nothing, check `data/bootstrap/install.log`; you can also run `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\bootstrap.ps1` in a terminal to see the output.

---

## 4. First install (Linux / macOS)

> Step-by-step guidance for a clean install / manual verification: [`docs/LINUX-MACOS-INSTALL.md`](docs/LINUX-MACOS-INSTALL.md) (three install modes, post-install checks, clean restart).

```bash
chmod +x start.sh scripts/*.sh
./start.sh
```

- With no portable Python, a portable Python 3.10 is **bootstrapped automatically** into `runtime/` (multi-mirror speed test: npmmirror first, falling back to GitHub / ghproxy; needs `curl` or `wget`).
  - Bootstrapping prefers system `python3` / `python` (**≥ 3.7 required**; Python 3.6 on Anolis/CentOS 7 lacks `from __future__ import annotations`, so it is ignored and the portable Python is downloaded).
  - The archive layout is detected automatically: when `bin/python3` exists the whole directory becomes `runtime/` (python-build-standalone layout); when `extract/python/` exists the inner directory is taken, avoiding `runtime/python` being created as a directory and failing with `Is a directory`.
- **First install on Linux**: the PyTorch fast-lock logic in `bootstrap.py` recognizes `manylinux` wheels (no longer skips them by mistake) and installs pip dependencies with `--retries 5 --timeout 60`; torch is downloaded in parallel chunks into `data/bootstrap/wheels/` and installed offline with `--no-index --find-links`, falling back to pip only on failure.
- **Do not close the install confirm page during the install**: the page polls `/api/status` as a heartbeat; for scripted/background installs (no browser) keep the page open or poll `curl http://127.0.0.1:8001/api/status` periodically, otherwise exceeding `PAGE_ALIVE_TIMEOUT` is treated as "user closed the install page" and cancels.
- **Executable bits after zip extraction**: zips produced by `build-portable.py` preserve the unix executable bit on `*.sh` (`0o100755`), so `./start.sh` works right after extraction on macOS/Linux without `Permission denied`.
- Headless environments (servers / SSH / containers) **never** try to open a browser; they print the confirm page URL: `http://127.0.0.1:8001/`
- The confirm page works exactly as on Windows (downloads start only after clicking 「确定安装」).

**Choosing an install mode (Linux / macOS — read this first)**

When the runtime is not installed (or dependencies are incomplete), an **interactive Linux / macOS terminal first asks how to install** (desktop defaults to 2 web page; headless / SSH / containers default to 1 direct install, 10 s timeout takes the default); after "direct install" it also asks **which PyTorch build: 1 auto / 2 GPU / 3 CPU** (10 s timeout defaults to 1 auto). Parameters can select everything up front instead of waiting for the web page:

| # | Mode | Command | Characteristics / when to use |
|---|---|---|---|
| 1 | Direct install (foreground terminal) | `./start.sh --install=direct` or `./start.sh --direct` | No browser; progress, current step and current file (downloaded / total MB) print live; the service starts right after; then asks for the PyTorch build (auto / GPU / CPU) |
| 2 | Web installer page (desktop default) | `./start.sh --install=web` | Opens the confirm page on a desktop and starts after 「确定安装」; lets you pick CPU/GPU and the models directory; on headless/SSH it only prints the link, mode 1 is recommended |
| 3 | Enter the admin console (skip the full install) | `./start.sh --install=skip` | Installs only the minimal gateway dependencies (~60 MB, ~1 minute); add PyTorch and model dependencies later from Settings → Runtime |

- PyTorch build parameter (works for direct and web installs):
  ```bash
  ./start.sh --install=direct --mode=auto   # auto (default): GPU build when a usable NVIDIA GPU is found, otherwise CPU
  ./start.sh --install=direct --mode=gpu    # force GPU build (CUDA 12.1, ~2.3 GB); falls back to CPU when unusable
  ./start.sh --install=direct --mode=cpu    # force CPU build (~143 MB)
  ```
  Note: **choosing the GPU build on macOS or on Linux without a usable NVIDIA GPU does not fail** — the installer prints the reason, falls back to CPU and continues (macOS has no NVIDIA CUDA driver; same for Linux without a GPU / driver / CUDA < 12.1); if CUDA is still unavailable afterwards it runs in CPU mode. Switching to "GPU build" in the admin console performs the same check and shows a clear message instead of breaking the environment.
- Fully automatic / unattended (scripts, CI, fresh machines):
  ```bash
  # Direct install to completion (easiest; recommended for Linux servers/SSH); without --mode it equals --mode=auto (GPU build when available)
  ./start.sh --install=direct --mode=auto --mirror=tsinghua --models-dir=/data/retrosyn/models
  # Or the web installer page: --auto means "do not wait for a click", works without a browser too
  ./start.sh --install=web --auto --mode=auto --mirror=tsinghua
  ```
- `--auto` / `--install=*` / `--mode` / `--mirror` / `--models-dir` are now really forwarded to `scripts/bootstrap.py` (they were parsed and dropped by `start.sh` before, and `install_url()` was dead code — fixed).
- The install mode is asked / applied only when an install is needed; once installed, `./start.sh` goes straight to the service.
- Direct install needs no page heartbeat (no `PAGE_ALIVE_TIMEOUT` watchdog), so closing the SSH terminal during install does not cancel it; if interrupted, rerun the same command to resume (downloaded wheels and the portable Python are reused).

**Issues the automatic install already handles (nothing to do for new users)**

- **macOS**: `start.sh` is compatible with stock bash 3.2 (`${PORT}` variable escaping, no more `unbound variable`); `torch==2.2.2` / `torchvision==0.17.2` come from the PyPI mirror (macOS has no `+cpu` wheels); `cryptography==44.0.2` is appended automatically (avoids an x86_64 source build that hangs without Rust); PyG extensions use the `macosx_11_0_x86_64` wheels from `data.pyg.org/whl/torch-2.2.0+cpu`.
- **Linux**: `install_url()` prints the direct link with `models_dir / mode / mirror / auto=1`; `--auto` starts the install immediately (no waiting for a browser); `manylinux` wheels are recognized; torch is downloaded in parallel chunks into `data/bootstrap/wheels/` and installed offline with `--no-index --find-links`, falling back to pip on failure.
- **Common**: a failed model worker is reaped and its pid cleared (no leftover process holding port `8111`); any failure writes its reason to `data/bootstrap/install.log` and `data/bootstrap/bootstrap-py.error` and prints a clear message in the terminal / page.

**macOS notes (verified on real hardware, 2026-12)**

- **bash 3.2 compatibility**: in `start.sh`, `$PORT（` / `$rc）` (a variable directly followed by a full-width character) makes stock macOS bash 3.2 with `set -u` treat the character as part of the name and exit with `PORT（: unbound variable`; write `${PORT}` instead.
- **PyTorch wheels**: macOS has no `+cpu` local-version torch wheels and the PyTorch CPU/CUDA indexes carry no macosx wheels; the installer uses the PyPI mirror for `torch==2.2.2` / `torchvision==0.17.2` on macOS.
- **cryptography pinned to `44.0.2`**: `51.x` only ships arm64 wheels; x86_64 falls back to a source build (needs Rust, absent from the portable Python) and hangs at `Preparing metadata`; the installer appends `cryptography==44.0.2` (has a `macosx_10_9_universal2` wheel).
- **PyG extensions**: `torch_scatter / torch_sparse / torch_cluster` use the ready-made `macosx_11_0_x86_64` wheels from `data.pyg.org/whl/torch-2.2.0+cpu`.
- **GPU detection is platform-aware**: macOS has no NVIDIA CUDA; even with an NVIDIA card installed (`system_profiler` sees the model) the result says "NVIDIA GeForce RTX 4070 detected, but macOS has no NVIDIA CUDA … the macOS PyTorch build will be installed (Apple silicon uses MPS acceleration when available, otherwise CPU); use Linux or Windows for NVIDIA GPU acceleration", and the GPU build entry in the menu is labelled "Windows / Linux only (selecting it switches to the CPU build and continues — it will not fail)"; Linux checks `nvidia-smi` (including `/usr/bin`, `/usr/local/nvidia/bin` fallbacks), reports "NVIDIA card detected but nvidia-smi not found: driver not installed or not in PATH" when the driver is missing, and "No NVIDIA GPU and nvidia-smi detected" otherwise; Windows also checks `System32` and `NVIDIA Corporation\NVSMI`.
- **Automatic handling when the GPU build is selected but unsupported**: direct install (`--install=direct --mode=gpu` / menu 2) → prints the reason and **falls back to the CPU build automatically**; web installer page with GPU selected → `build_plan` switches to the CPU plan; admin reinstall `--repair --mode gpu` → also falls back to CPU; the "Switch to GPU build" button in the admin console is disabled with a reason on macOS / without an NVIDIA GPU and does not uninstall the working CPU build; if Linux has a GPU but downloading/installing the CUDA wheels fails → `install_deps` catches the error and installs CPU instead; if `torch.cuda.is_available()` is still False afterwards the runtime keeps working (CUDA wheels run on CPU without CUDA) and the UI / logs say CPU mode.
- **Apple silicon MPS acceleration (auto-attempt, automatic CPU fallback)**: the macOS PyTorch build includes the MPS backend. On model load the device is chosen automatically (CUDA → MPS → CPU), and MPS is enabled **only on real Apple silicon Macs** (including x86_64 runtimes under Rosetta, checked via `hw.optional.arm64` / `sysctl.proc_translated`) when `torch.backends.mps.is_available()` is true; Intel Macs / Hackintosh do not enable MPS by default (`torch.backends.mps` may be unavailable or unstable). After enabling, a tiny self-test inference runs; unsupported ops or errors fall back to CPU and reload (runtime errors also retry once on CPU); the worker log prints `推理设备：mps` or `推理设备：cpu`; force with `RETROSIN_DEVICE=cpu` (CPU), `RETROSIN_DEVICE=mps` (try MPS) or `RETROSIN_DEVICE=auto` (default). On the Intel/Hackintosh test machine MPS reports available but crashes the driver during inference, so it is disabled by default there (CPU mode verified: aspirin top-1 `CC(=O)Cl.O=C(O)c1ccccc1O`, p≈0.975); real Apple silicon hardware has not been tested here — incompatible ops fall back to CPU automatically, or pin CPU with `RETROSIN_DEVICE=cpu`.
- **Background run and menu-bar icon (no terminal needed)**: `./start.sh` picks by environment (macOS desktop → `--tray` menu bar + background; Linux desktop → `--tray` tray + background; Linux server/SSH → `--background --no-open` printing the URL), or set it explicitly (see the 2.1 table). With `--tray` on macOS a RetroSyn icon appears in the top-right menu bar (open admin console / copy admin URL / restart / quit); `--background` is background only; `--foreground` forces foreground. Because the macOS Cocoa menu bar must run on the main thread, a `--tray-host` process shows the icon and the gateway runs in a `--background` child (same structure as the Windows tray host); "Restart to apply" in settings or a self-update exits the child with code 42 and the host restarts the service automatically. Linux tray support is not adapted yet (`--tray` falls back to background with a notice).
- **Linux server / remote access**: headless / SSH / container environments never open a browser; they print `http://127.0.0.1:8001/admin` and remote-access guidance. Default listen is `127.0.0.1`; use an SSH tunnel (`ssh -L 8001:127.0.0.1:8001 user@server-ip`) or `./start.sh --host=0.0.0.0 --background` (same as `RETROSIN_HOST=0.0.0.0`). Stop background services with `kill $(cat data/launcher.pid)`; logs in `data/launcher.log` and `data/gateway.log`.
- **Uninstall**: in the project directory run `./scripts/uninstall.sh` (interactive confirmation; removes `runtime/` and `data/`, keeps `models/`; add `--with-models` to remove weights too, `--yes` to skip confirmation). Manually: `pkill -f "$PWD/runtime/"` then `rm -rf runtime data`.
- **Genuine macOS compatibility (real hardware)**:
  - Intel Mac (x86_64): identical to the flow above, CPU build works out of the box (no Mac has NVIDIA CUDA drivers; GPU build not applicable; MPS not enabled automatically).
  - Apple silicon Mac (arm64): `torch_scatter / torch_sparse / torch_cluster` have only `macosx_11_0_x86_64` prebuilt wheels on `data.pyg.org` and no arm64 wheels (a source build needs the Xcode toolchain); the installer now **automatically uses the x86_64 portable Python + Rosetta 2** (run `softwareupdate --install-rosetta --agree-to-license` once first); CPU inference works, just slower through Rosetta; MPS accelerates when available (falls back to CPU on failure); the no-Python bootstrap of `start.sh` was also fixed to download the macOS architecture portable Python (it used to fetch the Linux build).
- Verified chain: portable Python 3.10.15 → full environment (`torch=2.2.2`, CPU) → load `uspto50k` weights (~11 s; first rule-cache rebuild ~38 s) → `POST /admin/api/debug/run` on aspirin `CC(=O)Oc1ccccc1C(=O)O` gives top-1 `CC(=O)Cl.O=C(O)c1ccccc1O` (p≈0.975), about 3.5–7 s per call on CPU.

**Runtime install / repair: entry points and visible details**

- **Jump entry when the environment is incomplete**: model cards show `环境缺失` (distinct from `资源不足` for RAM/VRAM) with **Go fix runtime** and **Fix environment** buttons that open **System Settings → Runtime** (`data-nav="settings" data-settings-tab="env"`); when loading is blocked the API returns `503 ENV_NOT_READY` with a message pointing to "System Settings → Runtime" or a restart via `start.bat` / `start.sh`.
- **Visible install progress**: clicking "Install runtime / Verify and repair" under **System Settings → Runtime** shows percentage, current step (download portable Python → extract → install PyTorch → install dependencies → verify), the current package with `downloaded x MB / total y MB`, and scrolling logs.
- **Directly from disk when using the CLI / no browser**:
  - `data/bootstrap/repair-status.json`: `status / percent / step / detail / error` (same source as `GET /admin/api/environment/install`)
  - `data/bootstrap/install.log`: line-by-line install log (mirror speed tests, every package download, pip output tail and diagnostic commands; the failure reason is also written to `error` in `repair-status.json`)
  - First install (confirm page) uses `data/bootstrap/install.log` and `GET http://127.0.0.1:8001/api/status`
- **No leftovers on failure**: a failed worker load (e.g. import error) reaps the subprocess and clears its pid, so port `8111` is not held and the next load does not fail with `address already in use`.

**Fixed models directory & link-driven install (common on Linux)**

```bash
# Option 1: command line (on Linux the app-local models/ is pinned as the models directory by default)
./start.sh --models-dir=/data/retrosyn/models --mode=auto --mirror=tsinghua --auto

# Option 2: open a URL with parameters
#   http://127.0.0.1:8001/?models_dir=/data/retrosyn/models&fixed_dir=1&auto=1
```

- `--models-dir`: pin the models directory (kept for later installs and admin settings)
- `--mode=auto|gpu|cpu`: auto (GPU when available, otherwise CPU) / force GPU / force CPU
- `--mirror=auto|tsinghua|ustc|aliyun|tencent|pypi`: download mirror
- `--auto` (or `auto=1` in the link): start installing without clicking 「确定安装」 (works without a browser)
- `--install=direct|web|skip` (aliases `--direct`, `--skip-install`): install mode, see "Choosing an install mode" above; when omitted, interactive Linux terminals prompt and others default to `web`
- After install the run mode is chosen by environment (`./start.sh` default: macOS desktop → menu-bar background; Linux desktop → background and open a browser; Linux server/SSH → background without browser, prints the URL); override with `--tray` / `--background` / `--foreground` / `--host=0.0.0.0` (see 2.1); for Linux servers use an SSH tunnel or `--host=0.0.0.0` (systemd / tmux / screen work well)

On restart-to-apply or self-update, the launcher exits with code 42 and the `start.sh` loop restarts it automatically — no manual intervention.

**About `.exe` files in install logs (Linux / macOS comparison)**

When pip installs packages with `console_scripts` entry points, Windows generates launchers such as `isympy.exe`, `f2py.exe`, `torchrun.exe`, `uvicorn.exe`, `lightning.exe`, `fabric.exe` in `runtime\Scripts\`;
on Linux / macOS the functionality is identical, generated in `runtime/bin/` as **executables with no extension and a shebang**.
They are command-line conveniences only; the service starts with `python -m app.launcher` and does not depend on them; `bootstrap.py` also injects `Scripts`/`bin` into the child PATH and silences the `not on PATH` warnings, so neither platform spams them.

---

## 5. Put model weights in place

**Weights do not ship with the repo** (10 GB class). Read this section first, otherwise every model under **Models** shows "Not installed".

### 5.1 Model list

| Model key | Folder name (extracted) | Zip size | Extracted size | Notes |
| --- | --- | --- | --- | --- |
| `uspto50k` | `retrochimera_uspto50k` | 272 MB | 408 MB | Default · lightweight baseline, fastest start (~20 s) |
| `pistachio` | `retrochimera_pistachio` | 4019 MB | 4.4 GB | Recommended · strongest, ~100 s after rule-cache hit |
| `uspto_full` | `retrochimera_uspto_full` | 4394 MB | 4.9 GB | Medium · 228k rule entries, ~2 min after cache hit |
| `forward_pistachio` | `forwardchimera_denovo_pistachio` | 797 MB | 875 MB | Standalone forward model (feasibility filter / route scoring) |

The default weights directory is `models/` inside the app folder; if you changed it on the install page or under **Install Models · Models directory**, that one is used. **Chinese paths are supported** (the service creates an ASCII alias, no copy of weights). Each model folder contains the model files directly at the top level (`models.json` + `template_localization/` + `smiles_transformer/`; the forward model has `combined.ckpt` + `vocab.txt`).

### 5.2 Option 1: browser download + one-click import (recommended, most reliable)

Weights are hosted on Microsoft's figshare (MIT license, author Krzysztof Maziarz / Microsoft Research).
**Download domain**: `ndownloader.figshare.com` (official CDN, supports resume);
the `figshare.com/ndownloader/files/<id>` web entry occasionally returns an empty `HTTP 202`; the script bypasses it automatically.
**Regional network limits**: figshare returns `HTTP 403` by source IP (direct connections are rejected; a proxy usually works). The script **only uses a proxy you enable/specify manually**
(`--proxy` / `RETROSIN_MODEL_PROXY` → `HTTP(S)_PROXY` env vars → the Windows system proxy when it is switched on),
**never auto-probes local proxy software** (a proxy app running in the background with the system proxy off is not used); without a usable proxy it connects directly,
and on 403 falls back to the China ModelScope mirror (below). Or specify manually: `--proxy http://127.0.0.1:7897` or env `RETROSIN_MODEL_PROXY`.

Open these URLs in a browser to download (all four verified reachable):

| Model | Official download URL | Zip MD5 |
| --- | --- | --- |
| `uspto50k` | https://ndownloader.figshare.com/files/59511926 | `f85766b7b2b8693213b429bfb7b20dd6` |
| `pistachio` | https://ndownloader.figshare.com/files/59468882 | `50406d29b96b165a68fef73fa31448e3` |
| `uspto_full` | https://ndownloader.figshare.com/files/59494598 | `47d9f2e3be297d32ce50eb3b7e61c868` |
| `forward_pistachio` | https://ndownloader.figshare.com/files/66654872 | `0eba4b70c9594fde311cd80e80d7b0af` |

> The forward model (`forward_pistachio`) only has this figshare file link upstream and no separate article page,
> so upstream docs only list the bare file link; use the `ndownloader.figshare.com` URL above to download.
> The three retrosynthesis models have figshare article pages:
> [Pistachio](https://figshare.com/articles/software/RetroChimera_Pistachio_/30591107),
> [USPTO-50K](https://figshare.com/articles/software/RetroChimera_USPTO-50K_/30601718),
> [USPTO-FULL](https://figshare.com/articles/software/RetroChimera_USPTO-FULL_/30597563).

> **China direct fallback (ModelScope)**: when figshare rejects every request with `HTTP 403` and no proxy is available, `uspto50k`, `pistachio`, `uspto_full`, `forward_pistachio`
> all switch automatically to the ModelScope mirrors (author qirly2025, same MD5 / same size as the official zip):
> - `uspto50k`: `https://www.modelscope.cn/models/qirly2025/uspto50k` (direct file link `.../qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip`, ~10–11 MB/s direct, ~25 s)
> - `pistachio`: `https://www.modelscope.cn/models/qirly2025/pistachio` (direct file link `.../qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip`, 4.21 GB, Range resume supported)
> - `uspto_full`: `https://www.modelscope.cn/models/qirly2025/uspto_full` (direct file link `.../qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip`, 4.61 GB, ~10.5 MB/s direct)
> - `forward_pistachio`: `https://www.modelscope.cn/models/qirly2025/denovo_pistachio` (direct file link `.../qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip`, 835 MB, ~10.5 MB/s direct)
>
> All four models now have China fallbacks configured. For new models, fill `MODELS[key]["modelscope"]` in
> `scripts/download_model.py` with the direct file link to enable the same "official first, China fallback" logic.

**Option 1 (recommended, no CLI): download and deploy models directly in the admin console**

Open the admin console → **Models → Install Models** on the left (a top-level entry; the uninstalled count is shown as a badge). This page is the **single entry for model weights**; no command line is needed to download, verify and deploy into the models directory:

- **Models directory**: view/change the effective directory at the top of the page (input or **Choose directory**); if a restart is required after saving, click **Restart service now** (~2–3 s); downloads and zip imports deploy here (one subdirectory per model).
- **Online download and deploy** (recommended): click **Online download** on a model to download → verify MD5 → extract → atomically replace into the models directory. Probes the official figshare source (set `RETROSIN_MODEL_MIRROR` for a mirror); falls back to the ModelScope China mirror when the official source is unavailable; only uses a proxy you **enable/specify manually** (`--proxy` / `RETROSIN_MODEL_PROXY` → env proxy → Windows system proxy on → direct; never auto-probes local proxy ports); 6 parallel chunks, resume, extraction in a temp dir then atomic swap; live progress, speed and logs, cancelable ("Cancel download" keeps downloaded chunks in `data/bootstrap/models_dl` for resume). The progress line shows the current egress (e.g. `via http://127.0.0.1:7897`, or "direct"); installed models change to "Download again".
- **Choose zip import (offline deploy)**: click **Choose zip** on a model → the **native file picker opens directly** for a `.zip` → a read-only pre-check runs and **shows the verification report** (per-item pass/fail: path, archive structure, content structure, free disk, official MD5; problems listed on failure) and **nothing is imported yet** → click **Upload** to start importing (overwriting an installed model first shows the **Overwrite installed model** confirmation; cancel aborts; an expired check is re-run). The dialog only shows the **verification report and the model install path**; the zip is extracted to a temp dir, checked for all weight files, then atomically swapped — failures or cancels never damage an existing model.
- When done the list refreshes to "Installed" (deployed); click **Go to Models and load** on that row (or **Load** on the card under **Models**); a **Go to Install Models** button on the Models page also returns here.

> Notes: zip import **always strictly verifies the official MD5** (compared with the official zip MD5 registered in `scripts/download_model.py`; a mismatch is rejected with a re-download prompt; no bypass switch), and checks the zip validity and that all weight files exist after extraction; a single extra top-level directory inside the zip is stripped automatically; only local disk paths are accepted (no large browser uploads); overwriting an installed model requires the second confirmation (API needs an explicit `force: true`).

**Command-line equivalent**:

After downloading the zip, run in the **app folder**:

```bash
python scripts/download_model.py --model uspto50k --from-zip "D:/Downloads/retrochimera_uspto50k.zip"
```

> Note: every `python scripts/...` command in this README refers to the **portable Python of the app folder**.
> Once the runtime is installed use `runtime\python.exe` (Windows) or `runtime/bin/python` (Linux/macOS);
> before installing, the system `python` / `python3` also works (these scripts use only the standard library).

The script extracts to `<models dir>/retrochimera_uspto50k/`, strips an extra top-level directory and verifies the weight files are present.

### 5.3 Option 2: download from the command line (auto source selection)

```bash
python scripts/download_model.py --list                 # list models and install status
python scripts/download_model.py --model uspto50k       # download + MD5 verify + extract (6 parallel chunks, resume)
python scripts/download_model.py --model all            # all four models (~9.4 GB of zips)
python scripts/download_model.py --model all --check    # check whether installed
python scripts/download_model.py --urls                 # print candidate URLs per model (incl. custom mirrors) and usable egress
python scripts/download_model.py --model uspto50k --proxy http://127.0.0.1:7897   # explicit proxy
python scripts/download_model.py --model uspto50k --no-proxy                     # force direct
```

Common flags: `--threads 6`, `--models-dir D:/models`, `--keep-zip`, `--force` re-download, `--no-checksum` skip MD5, `--url <url>` pick a source, `--proxy <proxy>` / `--no-proxy`.

- **Auto source selection**: the script probes `ndownloader.figshare.com` → `api.figshare.com/v2/file/download` → `figshare.com/ndownloader` in order;
  the first working one is used. When every official source fails and the model has a China fallback (`uspto50k` / `pistachio` / `uspto_full` / `forward_pistachio` all have ModelScope URLs built in, see the table),
  it switches to the ModelScope direct download (with the same MD5 check). The actual `[proxy]` egress and `[source]` are printed before downloading.
- **China fallback (ModelScope, optional)**: all four models configured (author qirly2025, same MD5 / same size as official):
  - `uspto50k`: `https://www.modelscope.cn/models/qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip` (~10–11 MB/s direct)
  - `pistachio`: `https://www.modelscope.cn/models/qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip` (4.21 GB, Range resume)
  - `uspto_full`: `https://www.modelscope.cn/models/qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip` (4.61 GB, ~10.5 MB/s direct)
  - `forward_pistachio`: `https://www.modelscope.cn/models/qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip` (835 MB, ~10.5 MB/s direct)
  After uploading another model to ModelScope, fill `https://www.modelscope.cn/models/<user>/<repo>/resolve/master/<file>.zip` into
  `MODELS[key]["modelscope"]` in `scripts/download_model.py` (separate several with `;`).
- **Auto egress selection**: `--proxy` / `RETROSIN_MODEL_PROXY` → `HTTP(S)_PROXY` env vars → Windows system proxy (**only while it is switched on**; a leftover registry value is ignored when off) → direct. **Never auto-probes local proxy ports**.
  Each candidate is probed against figshare with `Range: bytes=0-0` and used only on `206/200`; with no usable proxy it goes direct, and on `403` falls back to the ModelScope mirror (see the 5.2 note).
- Chunks stay in `data/bootstrap/models_dl/*.parts`; rerun the same command to resume.
- If all three official sources are unavailable (regional network / system proxy not enabled), the script suggests: enable the system proxy or set a proxy (`--proxy` / `RETROSIN_MODEL_PROXY`), use the 5.2 browser download + `--from-zip`, or a self-hosted mirror (below); all four models also have ModelScope fallbacks.

### 5.4 Self-hosted mirror / distributing to other users (important)

To distribute models to your own users (or an intranet / offline environment), two approaches:

**Approach A: host the zips + mirror URL (recommended for many users)**

Put the official zips unchanged on a place you serve (object storage / Nginx / intranet file server / NAS) and
let users set the mirror template so `download_model.py` uses it (MD5 still verified, resume supported):

```bash
# Environment variable (good for batch deploy scripts)
RETROSIN_MODEL_MIRROR="https://pub-xxxx.r2.dev/retrosyn/{name}" python scripts/download_model.py --model uspto50k

# Windows PowerShell
$env:RETROSIN_MODEL_MIRROR="http://192.168.1.10/retrosyn/{name}"; python scripts/download_model.py --model all
```

Template placeholders: `{key}` (e.g. `uspto50k`), `{fid}` (figshare file id), `{name}` (e.g. `retrochimera_uspto50k.zip`).
Separate several mirrors with `;` (probed in order). **MD5 is still verified**; a size/hash mismatch is an error and leaves no partial files.

**Approach B: hand the zips to users (single machine / offline)**

Send `retrochimera_uspto50k.zip` etc. by any means (USB drive / cloud drive / WeCom); the user imports with one command:

```bash
python scripts/download_model.py --model uspto50k --from-zip "D:/Downloads/retrochimera_uspto50k.zip"
```

**Check the license before mirroring**: RetroChimera weights are **MIT** licensed and may be redistributed (keep the original attribution and license notice).

### 5.5 Making the weights take effect

After **Online download** or **Choose zip** succeeds on the **Install Models** page, the model is deployed in the models directory; no gateway restart is needed. Go to **Models** and click **Load** on the card (the page refreshes install/load status every 30 s, or just reload).

When not installed, the card shows:

> 未找到权重目录：请前往左侧「安装模型」页点「在线下载」直接下载并部署（或选择 zip 压缩包导入，自动解压到 `retrochimera_uspto50k` 并校验 MD5，无需命令行）；装好后回到本页刷新即可加载。

---

## 6. Open the admin console (important)

Open **`http://127.0.0.1:8001/admin`** (tray left-click or a browser).

**The first visit asks you to set an admin password**

- At least 6 characters, entered twice
- On success a **default API key** is created (`sk-rs-...`, named "本地前端接入") and **shown only once** — copy it right away; you can also create/rotate keys under **API Keys**
- Sessions last 7 days; changing the password invalidates old sessions immediately
- Credentials travel only in headers (`X-Admin-Token` or `Authorization: Bearer <token>`); the admin console does not accept `?token=` query parameters

**Forgot the admin password** (run locally on the model machine; no old password, no gateway restart, API keys and usage data untouched):

```bash
python scripts/reset-admin-password.py --new-password NEW_PASSWORD
# Or clear the password and set it again next time /admin is opened
python scripts/reset-admin-password.py --reset
```

**Two values needed for integration**

| Item | Value |
| --- | --- |
| Base URL | `http://127.0.0.1:8001` (or `http://<model-host-ip>:8001`) |
| API Key | `sk-rs-...` in `Authorization: Bearer <key>` (`X-API-Key` also accepted) |

Auth is **enforced by default** (even loopback 127.0.0.1 needs a key); anonymous local calls are allowed only after an admin explicitly turns off "Force API key" in the console.

---

## 7. Call the API (single endpoint `POST /`)

**Every service goes through the same endpoint**: `POST http://127.0.0.1:8001/`, selected by the JSON `action` field.

First query which models are **loaded and callable**:

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "models/available"}'
```

Returns `assigned_model` (default model) and `models` (keys of **currently loaded** models). **Requesting an unloaded model returns 403 `MODEL_NOT_READY`; it is not loaded automatically** (`lazy_load=false` by default), so check this list first.

### 7.1 Single-step retrosynthesis prediction

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}'
```

Envelope: `{ok, mode, model, job_id, elapsed_ms, call_ms, queue_ms, load_seconds, result}`, where `result.reactions` is the list of predicted reactions.

### 7.2 Multi-step route search

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "infer", "mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60, "preset": "fast", "stop_on_first_solution": true}'
```

- `preset`: `fast` (default, same as upstream CLI) / `balanced` / `broad` / `verified` / `mcts` / `pdvn`
- Common params: `max_routes` (5) `max_calls` (60) `time_limit` (180 s) `max_depth` (3) `max_heavy_atoms` (0 = auto, 10–40 by target size) `use_forward_filter` (false) `model` (pick among loaded models)

### 7.3 Standalone forward prediction (requires `forward_pistachio` loaded)

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "forward", "reactants": "CC(=O)OC(=O)C.Oc1ccccc1C(=O)O", "top_k": 5}'
```

Returns `result.products: [{smiles, probability}]`; pass `product` for a match check (returns `matched` / `score` / `status`).

### 7.4 Route feasibility scoring (requires `forward_pistachio`)

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "feasibility", "steps": [{"product": "CC(=O)Oc1ccccc1C(=O)O", "reactants": ["CC(=O)Cl", "O=C(O)c1ccccc1O"]}], "top_k": 5}'
```

### 7.5 Other actions

| action | Description |
| --- | --- |
| `infer` / `predict` / `search` / `forward` / `feasibility` | Synchronous inference (same params and envelope) |
| `models/available` | Loaded, callable models, default model and hardware summary |
| `models` | Model catalog + live status (incl. OpenAI-style `data[]`) |
| `hardware` | CPU / memory / GPU / disk + per-model runnability and ranking |
| `health` | Health check (minimal liveness info when unauthenticated) |
| `me` | Current key owner, today's usage, quota and key credits (`credits`: `{enabled, balance, cost}`) |
| `jobs` / `job` / `job/cancel` / `job/events` | Async job submit, query, cancel and SSE progress stream |
| `chem/parse` / `chem/depict` / `chem/descriptors` | Chemistry tools (model-independent) |

Async job example:

```bash
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "jobs", "kind": "search", "params": {"smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}}'
# then check status
curl -X POST http://127.0.0.1:8001/ -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" -d '{"action": "job", "job_id": "<job_id>"}'
```

### 7.6 Notes and errors

- **Compatibility paths**: `/v1/infer`, `/v1/predict`, `/v1/search`, `/v1/forward`, `/v1/jobs`, `/v1/models/available`, `/v1/health` etc. still exist (same behavior, internal compatibility only, not part of the public docs).
- **No image upload**: `multipart/form-data` returns 400 `BAD_CONTENT_TYPE` (OCR runs locally in the browser).
- Errors return `{"ok": false, "error": "human message", "message": "...", "detail": "...", "code": "..."}`; common codes:
  - `401 UNAUTHORIZED` / `KEY_DISABLED`: missing or invalid API key
  - `402 INSUFFICIENT_CREDITS`: the key's credit balance is insufficient (only when **Key credits** is enabled; a zero balance blocks calls — top up the key under **API Keys**)
  - `403 MODEL_NOT_READY`: requested a model that is not loaded (load it in the admin console)
  - `503 NO_READY_MODEL` / `INSUFFICIENT_MEMORY` / `NO_GPU`: no loaded model, or blocked by the memory/VRAM guard
  - `400 BAD_ACTION` / `BAD_PARAM`: invalid parameters

The **API docs** page in the admin console lists each model's callable capabilities and resource estimates, full request params and response formats for the four modes, error codes and copyable examples (generated live).

---

## 8. GPU acceleration: switch on demand

The first install picks automatically: with a usable NVIDIA GPU (driver CUDA ≥ 12.1) it **prefers the GPU PyTorch build** (~2347 MB), otherwise it installs the **CPU PyTorch build** (~193 MB, ready to run).

> The GPU detection message is platform-aware: Windows / Linux check `nvidia-smi` and the driver CUDA version (Linux reports a missing driver separately when `lspci` shows an NVIDIA card; Windows also falls back to `System32` / `NVIDIA Corporation\NVSMI`); macOS has no NVIDIA CUDA driver, so even with an NVIDIA card it only says "macOS has no NVIDIA CUDA; the macOS PyTorch build will be installed (Apple silicon uses MPS when available, otherwise CPU)" — never a false positive.
>
> **Automatic fallback when the build is wrong / GPU unsupported**: whether via CLI `--mode=gpu`, the install page or an admin reinstall, macOS or Linux without a usable NVIDIA GPU prints the reason and **falls back to the CPU build and continues** (no failure, no half-installed state); if Linux has a GPU but the CUDA wheels fail to download it installs CPU instead; the "Switch to GPU build" button in the admin console is disabled with a reason when unsupported and leaves the environment untouched.
>
> **Apple silicon (MPS)**: the macOS PyTorch build includes MPS; on Apple silicon Macs the model detects and prefers MPS (`cuda` → `mps` → `cpu`), self-tests on load and falls back to CPU and retries on unsupported ops or driver errors without affecting results; Intel / Hackintosh do not enable MPS automatically; force with `RETROSIN_DEVICE=cpu|mps|auto` (see section 4).

You can switch at any time in **System Settings** (no full reinstall):

- Entry: admin console **System Settings** → the **Runtime** tab (default) → the "Local runtime" card
- Button: **Install GPU build (CUDA 12.1, ~2.3 GB)** (greyed out with a "no usable GPU detected" notice when none is available)
- Reverse: **Uninstall GPU build and return to CPU** (frees ~2.3 GB)

Size comparison (download):

| Build | torch + torchvision | Notes |
| --- | --- | --- |
| CPU | ~193 MB | Default without a usable GPU; ready to infer (slower) |
| GPU | ~2347 MB | Preferred by default when a usable GPU is found; needs NVIDIA GPU + driver CUDA ≥ 12.1 |

Reference: on the test machine with the CPU build installed, `runtime/` is about **1.97 GB** (torch ~1.11 GB, scipy 116 MB, numpy 29 MB, rdkit 27 MB).

Switching runs `bootstrap.py --switch-torch cpu|gpu`: it uninstalls the current torch packages, then installs the target torch and matching prebuilt PyG extensions; **it takes several minutes** — do not stop the service or installer meanwhile. Refresh **System Settings → Runtime** afterwards to see the new variant.

> The first install page defaults to `Auto`: it installs the GPU build (CUDA 12.1) in one step when a usable NVIDIA GPU is found, otherwise the CPU build. If loading still runs on CPU after switching to GPU, check the driver / VRAM (RTX 4070 measured ~3.7 GB VRAM for `template_localization`).

### 8.1 Offline GPU package import (no internet)

On a machine without internet but with prebuilt GPU wheels, install offline from the admin console:

- Entry: **System Settings** → **Runtime** tab → "Local runtime" card → **Import GPU package (offline)**
- Action: choose a local GPU package (`.zip` or a folder of wheels) → **Start offline import** (second confirmation); the panel shows download/extract/uninstall/install progress and logs, cancelable; PyTorch info refreshes on completion
- **Unload running models first** (the API blocks with `409 MODELS_RUNNING` while a model is loaded/loading); do not stop the service during the import
- The import is **fully offline**: `pip` uses `--no-index --only-binary=:all: --find-links <wheel dir>` and touches no index

**GPU package requirements** (only the **cp310 · win_amd64** runtime of this node, i.e. 64-bit Windows + Python 3.10):

| Package | Required | Example file name |
| --- | --- | --- |
| torch | Yes | `torch-2.2.2+cu121-cp310-cp310-win_amd64.whl` |
| torchvision | Yes | `torchvision-0.17.2+cu121-cp310-cp310-win_amd64.whl` |
| torch_scatter | Optional (all three recommended) | `torch_scatter-2.1.2+pt22cu121-cp310-cp310-win_amd64.whl` |
| torch_sparse | Optional (all three recommended) | `torch_sparse-0.6.18+pt22cu121-cp310-cp310-win_amd64.whl` |
| torch_cluster | Optional (all three recommended) | `torch_cluster-1.6.3+pt22cu121-cp310-cp310-win_amd64.whl` |

- Package form: `.zip` (may contain one top-level directory and nested subdirectories) or a wheel directory;
- PyG rule: if the package contains any of the three PyG wheels it **must contain all three** with the `+pt22cu121` suffix; if it contains none, the environment must already have the matching GPU PyG (`+pt22cu121`) installed;
- **Not supported**: non-cp310 / non-Windows wheels (e.g. cp39, cp38, cp311, linux), `+cpu` torch, other torch/CUDA versions (this node requires `torch==2.2.2+cu121`), and old cp39 packages such as the original project's `F:/retrochimera` `gpu-pkgs.zip` tree (the importer rejects them with a clear error).

---

## 9. Model list and resource requirements

| key | Type | Est. RAM | Est. VRAM | First load (rule cache hit) | Capability tier |
| --- | --- | --- | --- | --- | --- |
| `uspto50k` | Retrosynthesis | 2.6 GB | 1.8 GB | ~21 s | 1 |
| `pistachio` | Retrosynthesis | 10.5 GB | 5.0 GB | ~98 s | 3 |
| `uspto_full` | Retrosynthesis | 10.5 GB | 5.0 GB | ~2–3 min | 2 |
| `forward_pistachio` | Forward (separate process) | 4.0 GB | 3.0 GB | ~5 s | — |

- **Pre-load guard (memory guard)**: enabled by default (`memory_guard=true`); before starting a worker it checks live free RAM / free VRAM and returns 503 `INSUFFICIENT_MEMORY` / `NO_GPU` directly, **never starting the process**; headroom 0.8 GB RAM / 0.5 GB VRAM.
- **First-start recommendation**: the gateway recommends the default model / preload list from the hardware once on first start (never overwrites your later choices).
- **Rule-parsing cache**: after a worker first loads the rule base it caches the parse result in `data/rule_cache/rewrite-<fingerprint>.pkl`; warm it up:
  ```bash
  python scripts/build_rule_cache.py            # all installed retrosynthesis models
  python scripts/build_rule_cache.py pistachio  # a specific model
  ```
- Defaults: `lazy_load=false` (requesting an unloaded model is an error), `max_resident=3` (retrosynthesis models only; beyond that the least recently used non-default model is unloaded).
- `forward_pistachio` runs in its own worker (port 8114); load/unload it under **Models** as well; it is not a selectable retrosynthesis model.

---

## 10. Admin console menu overview

The sidebar is grouped as "Workspace / Models / Access & Development / Account & Cloud / System"; an account card is always shown at the far right of the top bar (avatar + signed in/out state, click for account & sync); when signed out a dismissible local-only notice appears at the top (shown again on every page load; hidden after signing in).

| Menu | Purpose |
| --- | --- |
| **Workspace** · Overview | Service status, ready model count, recent calls, cloud status, version update notice |
| **Workspace** · Usage | Call counts, latency and time distribution by key / model |
| **Workspace** · Tasks | Async job queue and progress |
| **Models** · Models | Hardware panel (CPU/RAM/GPU + recommended model), model cards (load/unload/set default), model service config (preload, default model, resident limit, lazy load, memory guard, model switching allowed); cards show `环境缺失` with **Fix environment / Go fix runtime** when the runtime is incomplete (links to System Settings → Runtime); a **Go to Install Models** banner at the top |
| **Models** · Install Models | **The single entry for model weights**: view/change the models directory, **online download and deploy** for the 4 models (download → MD5 verify → extract → atomic replace into the models directory) / choose a zip for offline deploy, download/import progress, cancel/resume; sidebar badge counts uninstalled models; one click to Models to load once installed |
| **Access & Development** · Integration guide | Three-step integration: endpoint + API key + model, minimal curl example |
| **Access & Development** · API Keys | Create / disable / delete API keys, limits and quotas; **Key credits** (optional switch, off by default, only local published keys are charged, cloud account credits are neither counted nor shared): once enabled each successful call deducts the unit cost, failed/cancelled jobs are refunded automatically, and a zero balance blocks calls (402 `INSUFFICIENT_CREDITS`); top up / deduct a key, set an initial balance at creation and view the ledger (`credit_ledger`); device tokens / local anonymous / debug / community tasks are never charged |
| **Access & Development** · API docs | Live-generated full params, response formats, error codes and copyable examples |
| **Access & Development** · Model debug | Pick model + mode (predict / search / feasibility / forward) for synchronous tests, backend health (service and queue stats, model pool and worker health, runtime and key config, recent errors, debug history); ignores the lazy-load switch, switch models across tests |
| **Account & Cloud** · Account & sync | Cloud account login and sync (optional) |
| **Account & Cloud** · Compute sharing | Share compute (**enabled by default, no login required**): when signed out an anonymous node credential is requested automatically (compute only, not owned by an account, no points); after cloud login an account node credential is issued (contribution and points go to that account); rejected credentials (401/403) are reissued automatically and reconnect; issuance is automatic with nothing to enter; backend address follows the cloud account; can be turned off on the page at any time. Top 5 cards include **busyness** (idle / local tasks first / model loading / community buffer full + progress bar); the "Scheduling & load" card shows live community executing/queued, local queued/executing, loading models, capacity (concurrency + buffer), dynamic pressure effort and per-model queues; node config includes "community task queue buffer" (0–8); busyness is reported during inference so the cloud balances across devices |
| **System** · Logs | Live event log (loads, calls, errors) |
| **System** · System Settings | Three in-page tabs: **Runtime** (Python / PyTorch / GPU summary cards, device code, **Switch back to CPU / Install GPU build**, **Import offline GPU package…**, repair runtime, link to "Install Models"), **App settings** (basics & paths / access & security / models & resources, including listen address, port, security params, reporting switches, marked "restart to apply / instant"), **Account & feedback** (cloud address and **Refresh now**, admin password, issue feedback & reporting, more settings). The page renders a skeleton first and fills sections progressively instead of waiting for the slowest API |
| **System** · About | Version and runtime summary, manual update check and standalone update page, **Auto-download updates** switch (off by default; when enabled, the periodic background check automatically downloads, verifies SHA-256, backs up and applies new releases, rolling back on failure and trying each version at most once), official website / changelog / docs / issues links, and a dismissible GitHub Star banner |

**Zero `.env`, zero user environment variables**: every user-visible setting is edited in **System Settings** and **Models** and stored in the `kv` table of `data/infer.sqlite3`.

> **Settings pages no longer stall**: the page shows tabs and a skeleton/last cache first, then the blocks (Runtime / App settings / Account & feedback) fill in independently; backend environment probing and cloud-address discovery are also async + cached (first `/admin/api/environment` cold start went from ~2.4 s to ~0.34 s, other endpoints 10–100 ms). See `docs/installer-fixes-2026-12-27.md` §13. Model weight installation moved out of settings into the standalone **Install Models** page (see §20).

---

## 11. FAQ

**Q1: After cloning there is no `runtime/`, `data/` or `models/`?**
Expected. All three are in `.gitignore`: `runtime/` is generated online by the first install, `data/` (SQLite, logs, rule cache) is created on first start, and `models/` is where you put weights (see section 5).

**Q2: Double-clicking `start.bat` does nothing / the window flashes?**
Check `data/bootstrap/install.log` and `data/bootstrap/bootstrap-py.log` (on failure `start.bat` prints the last 12 lines of the latter). Check whether port 8001 is busy (`netstat -ano | findstr :8001`), whether antivirus blocks the PowerShell script, and whether the path has Chinese characters/spaces (supported, but `D:/retrosyn` is safer if permissions are restricted).

**Q3: The install confirm page does not open / the install hangs?**
Make sure the console window is still open (`bootstrap.ps1` uses a TcpListener temporary service on 8001). If killed, double-click `start.bat` again to show progress and resume; chunks and wheels are cached under `data/bootstrap/`.

**Q4: Every model under Models shows "Not installed"?**
The weights are not in the right place. Check that `<models dir>/retrochimera_uspto50k/models.json` exists (do not nest an extra `retrochimera_uspto50k/retrochimera_uspto50k/`, and do not put the zip itself inside). Or click **Online download** (download and deploy into the models directory) or **Choose zip** on the **Install Models** page (see 5.2), or use the banner at the top of **Models**; `python scripts/download_model.py --list` shows the install status directly.

**Q5: `download_model.py` returns `HTTP 403` / `HTTP 202`?**
- **`HTTP 403` (`Server: awselb/2.0`)**: a regional access limit by figshare on the source IP — not a zip problem, not a UA / Range block; direct connections are rejected while a proxy usually works.
  The current script only uses a proxy you enable/specify manually: explicit `--proxy` / env `RETROSIN_MODEL_PROXY`, `HTTP(S)_PROXY` env vars, the Windows system proxy **when it is switched on**; it **never auto-probes** local proxy ports (a proxy app running with the system proxy off is not used); without one it goes direct and falls back to the ModelScope China mirror;
  or specify `python scripts/download_model.py --model <key> --proxy http://127.0.0.1:7897`, or set `RETROSIN_MODEL_PROXY=http://127.0.0.1:7897` (`direct` forces a direct connection; separate several with `;`).
  With no usable proxy, follow the failure prompt: download the zip in a browser from `https://ndownloader.figshare.com/files/<file id>` and
  `python scripts/download_model.py --model <key> --from-zip <zip path>`, or set a self-hosted mirror `RETROSIN_MODEL_MIRROR` (see 5.4).
- **`HTTP 202` (empty response)**: the human-verification page of the `figshare.com/ndownloader/...` web entry; the current script already defaults to `ndownloader.figshare.com` and switches among the three official sources, so it no longer occurs.

**Q6: The API returns `403 MODEL_NOT_READY`?**
You requested an unloaded model. Click **Load** on its card under **Models**, then confirm it appears in `models` via `action=models/available`. It is not loaded automatically by default (`lazy_load=false`).

**Q7: The API returns `503 INSUFFICIENT_MEMORY` / `NO_GPU`?**
The memory guard blocked it. Close other memory-hungry programs, or use a smaller model (`uspto50k` needs only ~2.6 GB RAM), or adjust the memory guard / rule subprocess count under **Models**. GPU inference needs the GPU build first (section 8).

**Q7b: A model card shows `环境缺失` / loading fails with "runtime incomplete, start blocked" / `503 ENV_NOT_READY`?**
The runtime is missing PyTorch or some dependencies (common when "skip the full install" was chosen, or `runtime/` was not finished after moving machines). Click **Fix environment** on the card or **Go fix runtime** under the failure message → **System Settings → Runtime** → **Install runtime / Verify and repair**; the install shows percentage, current step, current file `downloaded x MB / total y MB` and scrolling logs; from the CLI see `data/bootstrap/repair-status.json` (`percent / step / detail / error`) and `data/bootstrap/install.log`. Then go back to **Models** and click **Retry load**; you can also rerun `start.bat` / `./start.sh` so the installer fills in the gaps.

**Q7c: What happens if the GPU build is chosen on macOS or a Linux machine without an NVIDIA GPU?**
It does not fail: the installer prints the reason (e.g. "macOS has no NVIDIA CUDA", "no NVIDIA GPU and nvidia-smi detected") and falls back to the CPU build and continues; ready right after. The "Switch to GPU build" button in the admin console is greyed out with the reason; Apple silicon Macs try MPS on the macOS PyTorch build automatically and fall back to CPU on failure.

**Q7d: Are Linux and macOS commands the same? How do I reach the console on a Linux server?**
Yes, both use `./start.sh` (the same bash script; Windows uses `start.bat`). `./start.sh` picks the run mode: macOS desktop → menu-bar background + icon (`--tray`); Linux desktop → background + system tray icon (`--tray`) and opens a browser once; Linux server / SSH → background and **no browser** (`--background --no-open`), printing the URL and remote-access help; container → foreground, listens on `0.0.0.0`, logs to `docker logs` (`--foreground`). Remote access listens on `127.0.0.1` by default: `ssh -L 8001:127.0.0.1:8001 user@server-ip` then open `http://127.0.0.1:8001/admin`; or `./start.sh --host=0.0.0.0 --background` then `http://server-ip:8001/admin`. Stop background services with `kill $(cat data/launcher.pid)`.

**Q7e: How do I deploy with Docker? Where are the images?**
GitHub Actions builds the images and publishes to **Docker Hub and GHCR**: `docker.io/qirly/retrosyn-infer` and `ghcr.io/yijiu2025/retrosyn-infer` (`latest` / version tags / `sha-<commit>`, both public and pullable anonymously). E.g. `docker run -d -p 8001:8001 -v retrosyn-models:/app/models -v retrosyn-data:/app/data docker.io/qirly/retrosyn-infer:latest`, or `docker compose up -d` in the repo root. The container runs in the foreground, listens on `0.0.0.0`, opens no browser and downloads `uspto50k` on first start; full guide in 2.2 and [`docs/DOCKER.md`](docs/DOCKER.md).

**Q8: The CPU build is installed; how much does switching to GPU download?**
Only ~2.15 GB more (CPU 193 MB → GPU 2347 MB), one click under **System Settings → Runtime**, no full reinstall. Offline: **System Settings → Runtime → Import GPU package (offline)** with 5 cp310 wheels (torch 2.2.2+cu121, torchvision 0.17.2+cu121, torch_scatter/torch_sparse/torch_cluster +pt22cu121); see 8.1.

**Q9: Forgot the admin password?**
Run `python scripts/reset-admin-password.py --new-password NEW_PASSWORD` locally (or `--reset` to clear and set it again); no old password, no gateway restart, API keys and usage data untouched.

**Q10: How do I upgrade?**
The top bar and About page show new versions (from the `release` section of the public `https://yijiu2025.github.io/retrosyn-infer/endpoint.json`, with multi-source fallback); clicking **Update now** replaces the managed directories `app/ core/ guide/ scripts/` and `start.bat / start.sh / requirements.txt / README.md / README.en.md`, then restarts — with automatic backup, `sha256` verification and automatic rollback on failure. Or simply `git pull` (overwrites those files; `data/`, `models/`, `runtime/` are untouched). Release steps: `docs/retrosyn/20-update-mechanism.md` in the root repo.

**Q11: How do I verify the install flow without polluting the real environment?**
```bash
python scripts/bootstrap.py --rehearse --port 18081
```
Rehearsal runs the same confirm page on port 18081 for "confirm → choose dir → start install → abort → clean up → confirm again", without downloading Python/dependencies or touching the real `runtime/` and data. (The old `scripts/test-install.*` shortcuts were removed with the repository cleanup; call the command above.)

**Q12: Can it run offline?**
Finish the install on an online machine of the **same architecture** (generating `runtime/` and dependencies), then copy the whole folder together with `models/` and `data/`; all data (password, keys, usage, settings) is in `data/infer.sqlite3`. For Windows → Linux delete `start.bat` and use `./start.sh`; `runtime/` is not portable across OSes (reinstall on the target).

**Q13: The service returns 404 / the console will not open?**
Make sure it is running (`curl http://127.0.0.1:8001/v1/health` or `POST /` `{"action":"health"}`). The default console URL is `http://127.0.0.1:8001/admin`; gateway logs in `data/gateway.log`, worker logs in `data/logs/worker-*.log`.

**Q13: Black cmd windows keep flashing on the desktop after start?**
Older builds did not pass `CREATE_NO_WINDOW` to child processes such as GPU probes / `nvidia-smi` / file pickers in daemon mode (`pythonw`, no console), so Windows created visible console windows; the current build passes `CREATE_NO_WINDOW` to all child processes and extends the GPU info cache to 15 s. Update to the latest code and restart the service (`git pull`, then double-click `start.bat`).

**Q14: How do I expose the service to the LAN / internet?**
Set the listen address to `0.0.0.0` (or a specific LAN IP) in **System Settings → App settings**; put a public deployment behind a TLS reverse proxy with source-IP restrictions — do not expose `:8001` directly to the internet. `/docs` and `/openapi.json` are off by default (enable "public OpenAPI docs" dynamically without a restart).

---

## 12. Directory layout and configuration

```
retrosyn-infer/
├─ start.bat / start.sh     # Windows / Linux launchers (auto-start the online install when the runtime is missing)
├─ Dockerfile / docker-compose.yml / docker/entrypoint.sh  # Docker image and container entry (published to Docker Hub + ghcr.io)
├─ .github/workflows/docker.yml  # GitHub Actions: build and push to GHCR and Docker Hub (docker.io/qirly/retrosyn-infer)
├─ scripts/
│  ├─ bootstrap.py          # online installer (stdlib only: portable Python + deps + GPU/CPU switch + rehearsal)
│  ├─ bootstrap.ps1 / bootstrap-web.ps1 / install-page.html  # Windows install confirm page and bootstrap
│  ├─ download_model.py     # model weight download / local zip import (chunked resume + MD5)
│  ├─ build_rule_cache.py   # pre-build the rule parse cache
│  ├─ reset-admin-password.py
│  ├─ build-portable.py     # build the single-folder portable package (zip keeps *.sh exec bits)
│  └─ bootstrap.py --rehearse  # install flow rehearsal (the old test-install scripts are removed)
├─ app/
│  ├─ main.py / config.py / launcher.py / tray.py / envprobe.py (container / desktop / SSH detection)
│  ├─ admin_ui/             # /admin console static pages and scripts
│  ├─ api/routes/           # unified (POST / single entry), health, models, jobs, chem, admin
│  ├─ services/             # model management, hardware probe, catalog, store, jobs, compute sharing, self-update …
│  ├─ workers/              # per-model resident worker subprocess
│  └─ schemas/infer.py      # unified inference parameter table (single source of truth)
├─ core/                    # RetroChimera / ForwardChimera upstream sources (shipped with the repo)
├─ runtime/                 # gitignored: portable Python + deps generated by the first install (~2 GB)
├─ data/                    # gitignored: infer.sqlite3, logs, rule cache, install caches
└─ models/                  # gitignored: model weights directory (can be changed in the console)
```

---

## 13. Sponsorship and official account

If this project has helped you, don't let it cost you a thing — **if you're still fighting to make a living, give me nothing, not a cent**.

Pass this invitation on to those who can afford to care: people who have already reached financial freedom, yet still ache to burn for something bigger than themselves. **Don't let a dream wait for "someday when I'm rich" — fuel it now.** Even the price of one coffee is gratefully received, and turned into a spark that pushes open-source science further into the unknown.

(Or open the [sponsorship page](https://yijiu2025.github.io/retrosyn-infer/payment.html) — same codes, easier to zoom on a phone):

| WeChat Pay (scan to transfer) | Alipay |
| --- | --- |
| <img src=".github/assets/sponsor-wechat.png" width="180" alt="WeChat Pay"> | <img src=".github/assets/sponsor-alipay.png" width="180" alt="Alipay"> |

Every contribution is remembered.

### Follow the official account "柒染靓月"

| | |
| --- | --- |
| <img src=".github/assets/sponsor-official-account.jpg" width="150" alt="Official account QR"> | Updates and technical write-ups for RetroSyn (retrosyn-infer, retrosyn-backend, retrosyn-web), CoreFlow and skinsuite are published here first — scan to follow so you don't miss new releases and features. Beyond sponsoring, **following is the most direct form of support**. |

---

## 14. Related projects

| Project | Role | Description |
| --- | --- | --- |
| [retrosyn](https://github.com/yijiu2025/retrosyn) | Root repo / deploy scripts & project docs | Monorepo root with deploy scripts, project docs and `model-backend/` (update metadata lives in this repo: `docs/public/endpoint.json`, published by the docs site) |
| [retrosyn-backend](https://github.com/yijiu2025/retrosyn-backend) | Cloud backend | Fastify backend: accounts, device nodes, compute scheduling, result write-back compatibility |
| [retrosyn-web](https://github.com/yijiu2025/retrosyn-web) | Frontend | Vue 3 + Tauri 2 retrosynthesis workbench |
| [CoreFlow](https://github.com/yijiu2025/CoreFlow) | Admin / SSO framework | Framework behind the admin console and accounts |

---

## 15. Contributing / reporting issues

- **Contributing**: [CONTRIBUTING.md](CONTRIBUTING.md) (local dev, verification checklist, commit and PR flow)
- **Code of Conduct**: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- **Security policy**: [SECURITY.md](SECURITY.md) (report vulnerabilities privately via [security advisories](https://github.com/yijiu2025/retrosyn-infer/security/advisories/new), not public issues)
- **Accessibility**: [ACCESSIBILITY.md](ACCESSIBILITY.md)
- **Support**: [SUPPORT.md](SUPPORT.md) (bug reports / feature requests / usage questions / docs entry)

---

## 16. License

**[MIT](LICENSE)**; the RetroChimera / ForwardChimera upstream sources under `core/` keep their original licenses; model weights are MIT licensed (see section 5 and [README-快速开始.txt](README-快速开始.txt)).
