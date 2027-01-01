# RetroSyn Model Service (retrosyn-infer)

**English** | [简体中文](README.zh-CN.md)

[![Docker](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docker.yml/badge.svg)](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docker.yml)
[![License](https://img.shields.io/badge/License-MIT-blue)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Docker Pulls](https://img.shields.io/docker/pulls/qirly/retrosyn-infer)](https://hub.docker.com/r/qirly/retrosyn-infer)
[![image](https://img.shields.io/badge/image-docker.io%2Fqirly%2Fretrosyn--infer-2496ED?logo=docker&logoColor=white)](https://hub.docker.com/r/qirly/retrosyn-infer)
[![Docs](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docs-pages.yml/badge.svg)](https://github.com/yijiu2025/retrosyn-infer/actions/workflows/docs-pages.yml)
[![文档站](https://img.shields.io/badge/docs-yijiu2025.github.io%2Fretrosyn--infer-2f6feb)](https://yijiu2025.github.io/retrosyn-infer/)

> 📖 **Documentation site**: <https://yijiu2025.github.io/retrosyn-infer/> (guides / reference / engineering, built with VitePress; local `npm run docs:dev`, config in `docs/.vitepress/config.mjs`)

A self-contained local **retrosynthesis model gateway** (RSIP v1): one folder, no `.env`, no environment variables required. Clone from GitHub, double-click the launcher, install the runtime online, drop in model weights, and call a single endpoint: **`POST http://127.0.0.1:8001/`** (the service is selected by the JSON `action` field).

## Requirements

- Windows 10/11 x64, or Linux x64/arm64 (Ubuntu 22.04+), macOS also works
- ~2.2 GB disk for source + CPU runtime, plus per-model weights (0.4–4.9 GB each)
- Internet access for the first install (mirrors are auto-selected) and for weights (or download the zips in a browser)

## 1. Get the code

```bash
git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
```

`runtime/`, `data/` and `models/` are git-ignored and are created/expected locally.

## 2. First install

**Windows** — double-click `start.bat`. A browser opens the install confirm page at `http://127.0.0.1:8001/` (nothing is downloaded until you click **「确定安装」/ confirm**). The compute mode defaults to **auto** (GPU first when an NVIDIA GPU with CUDA ≥ 12.1 is detected, otherwise CPU; ~228 MB total for CPU, ~2.3 GB for GPU); you can also pick CPU / GPU explicitly, optionally pick a models directory (Chinese paths are supported), then confirm. When finished you are redirected to `http://127.0.0.1:8001/admin`. The service then runs in the background with a tray icon: **left-click** opens the admin UI; right-click offers open / copy URL / restart / quit. Double-clicking `start.bat` again just reopens the admin UI.

**Linux / macOS**:

```bash
chmod +x start.sh scripts/*.sh
./start.sh
# optional: fix models dir and auto-confirm install
./start.sh --models-dir=/data/retrosyn/models --mode=auto --mirror=tsinghua --auto
```

No system Python is needed — a portable Python 3.10 is fetched automatically. On Linux with an interactive terminal `./start.sh` asks how to install (1 = direct terminal install, 2 = web confirm page, 3 = skip full install and enter the admin UI first). You can also choose directly:

```bash
./start.sh --install=direct --mode=cpu --mirror=tsinghua --models-dir=/data/retrosyn/models  # live progress in terminal, no browser
./start.sh --install=web --auto    # web installer page, starts without waiting for a click
./start.sh --install=skip          # gateway-only deps first, install the rest from Settings → Runtime
```

Headless servers otherwise only print the confirm URL.

## 3. Put model weights in place

Weights are not in the repo. Default models directory is `./models/` (or whatever you set in the admin UI). Required folder names inside it:

| key | folder name | zip | extracted |
| --- | --- | --- | --- |
| `uspto50k` | `retrochimera_uspto50k` | 272 MB | 408 MB |
| `pistachio` | `retrochimera_pistachio` | 4019 MB | 4.4 GB |
| `uspto_full` | `retrochimera_uspto_full` | 4394 MB | 4.9 GB |
| `forward_pistachio` | `forwardchimera_denovo_pistachio` | 797 MB | 875 MB |

Two ways to install:

```bash
# (a) download directly (multi-threaded, resumable, MD5-checked; auto-picks a working source)
python scripts/download_model.py --list
python scripts/download_model.py --model uspto50k
python scripts/download_model.py --urls          # show candidate URLs (incl. custom mirror)

# (b) import a zip you already downloaded
python scripts/download_model.py --model uspto50k --from-zip "D:/Downloads/retrochimera_uspto50k.zip"
```

Or, without the command line: open the admin UI → **Models → Install Models** (`模型 → 安装模型`, a top-level page with an uninstalled-count badge on the sidebar) and **download and deploy models directly from the admin panel** — click **Online download** (multi-threaded, resumable, MD5-checked, cancelable; automatically falls back to ModelScope when figshare is unavailable; extracts to a temp dir and swaps atomically into the models directory = deployed) or **Choose zip** for offline deployment. Choose zip opens the native file picker directly, runs a read-only pre-check and shows the per-item verification report (structure, models.json, weight files, disk space, official MD5). Nothing is imported yet: click **Upload** to start the import. If the target model is already installed, an **Overwrite installed model** confirmation dialog appears first (cancel aborts). The dialog only shows the check report and the **model install path**. Progress, logs and cancel are shown inline; existing models are only replaced after that confirmation (API requires explicit `force: true`). (The official MD5 is always verified — there is no option to skip it.) The same page also lets you view/change the models directory and restart the service when a change requires it. Once a model shows **Installed**, open **Models** (`模型管理`) and click **Load** (or enable `lazy_load` to load on first request).

Direct browser download links (all verified reachable — use `ndownloader.figshare.com`, not `figshare.com/ndownloader`):

- uspto50k `https://ndownloader.figshare.com/files/59511926` (md5 `f85766b7b2b8693213b429bfb7b20dd6`)
- pistachio `https://ndownloader.figshare.com/files/59468882` (md5 `50406d29b96b165a68fef73fa31448e3`)
- uspto_full `https://ndownloader.figshare.com/files/59494598` (md5 `47d9f2e3be297d32ce50eb3b7e61c868`)
- forward_pistachio `https://ndownloader.figshare.com/files/66654872` (md5 `0eba4b70c9594fde311cd80e80d7b0af`)

**Self-hosted mirror (recommended for redistributing to your own users)**: host the zips yourself and set
`RETROSIN_MODEL_MIRROR` to a URL template with `{key}` / `{fid}` / `{name}` placeholders, separated by `;` for
multiple mirrors, e.g. `RETROSIN_MODEL_MIRROR="https://pub-xxxx.r2.dev/retrosyn/{name}"`. MD5 verification still applies.
The RetroChimera weights are MIT-licensed, so redistribution is allowed (keep attribution).
If figshare returns HTTP 403 from your region (IP-based restriction), the script only uses a proxy you enable/specify yourself
(the `HTTP(S)_PROXY` env vars, the Windows system-proxy setting **only while it is switched on**, `--proxy http://127.0.0.1:7897`,
or `RETROSIN_MODEL_PROXY`); it does **not** auto-probe local proxy ports. `--no-proxy` forces a direct connection; with no proxy the
China ModelScope fallback below takes over.

**China direct-download fallback (ModelScope)**: if every figshare URL is rejected (`HTTP 403`) and no proxy is available,
all four models fall back automatically to the ModelScope mirrors (author qirly2025, same MD5 / same size as the official zip):
`https://www.modelscope.cn/models/qirly2025/uspto50k/resolve/master/retrochimera_uspto50k.zip` (verified direct from China, ~10–11 MB/s),
`https://www.modelscope.cn/models/qirly2025/pistachio/resolve/master/retrochimera_pistachio.zip` (4.21 GB, Range/resume supported),
`https://www.modelscope.cn/models/qirly2025/uspto_full/resolve/master/retrochimera_uspto_full.zip` (4.61 GB, ~10.5 MB/s) and
`https://www.modelscope.cn/models/qirly2025/denovo_pistachio/resolve/master/forwardchimera_denovo_pistachio.zip` (835 MB, ~10.5 MB/s).
For any new model, put the file URL in `MODELS[key]["modelscope"]` in `scripts/download_model.py` to enable the same official-first / China-fallback order.

Then refresh the admin **Models** page (status auto-refreshes every 30 s) and click **Load** on the model card.

## 4. Admin UI and first-run password

Open `http://127.0.0.1:8001/admin`. The first visit asks you to set an admin password (≥ 6 chars). On success a **default API key** (`sk-rs-...`) is created and shown **once** — copy it. Forgot the password? On the machine run:

```bash
python scripts/reset-admin-password.py --new-password YOUR_NEW_PASSWORD
```

## 5. Call the API

Everything goes through the single endpoint `POST http://127.0.0.1:8001/` with an `action` field. Auth header: `Authorization: Bearer sk-rs-...` (or `X-API-Key`). Auth is required by default, including loopback.

```bash
# which models are loaded and callable right now?
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "models/available"}'

# single-step retrosynthesis
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "predict", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}'

# multi-step route search
curl -X POST http://127.0.0.1:8001/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer sk-rs-yourKey" \
  -d '{"action": "infer", "mode": "search", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60, "preset": "fast"}'
```

Other actions: `models`, `hardware`, `health`, `me`, `jobs` / `job` / `job/cancel` / `job/events`, `chem/parse|depict|descriptors`, plus `forward` and `feasibility` (require the separate `forward_pistachio` model). Requesting a model that is not loaded returns `403 MODEL_NOT_READY` (lazy loading is off by default). Responses use the envelope `{ok, mode, model, job_id, elapsed_ms, call_ms, queue_ms, load_seconds, result}`; errors return `{ok:false, error, message, detail, code}`.

## 6. GPU on demand

The default install is CPU-only PyTorch (~193 MB download, ~2 GB installed). With an NVIDIA GPU (driver supporting CUDA ≥ 12.1) go to **System Settings** (`系统设置`) → **Runtime** (`运行环境`) tab in the admin UI and click **安装 GPU 版（约 2.3GB）**; you can switch back to CPU at any time. You can also choose the GPU build during the first install. The switch replaces torch/torchvision and the matching PyG extensions and takes a few minutes.

**Offline GPU package (no internet)**: in **System Settings** (`系统设置`) → **Runtime** (`运行环境`) click **导入离线 GPU 包…** and pick a local `.zip` (or a folder of wheels). The package must contain cp310 / win_amd64 wheels: `torch-2.2.2+cu121`, `torchvision-0.17.2+cu121` and — unless matching GPU PyG (`+pt22cu121`) is already installed — `torch_scatter` / `torch_sparse` / `torch_cluster` with the `+pt22cu121` suffix. The install runs fully offline (`pip --no-index --find-links`), unload running models first, and cp39 packages from the old `F:/retrochimera` `gpu-pkgs.zip` are not compatible (the importer rejects them with a clear message).

## 7. Configuration

There is no `.env` and no user-facing environment variables. All settings live in the admin UI and are stored in `data/infer.sqlite3` (table `kv`): listen address/port (default `127.0.0.1:8001`), models directory, worker port base, rule workers, public docs toggle, key rate/concurrency limits, anonymous reporting toggles, default model, preload list, lazy load, `max_resident`, memory guard, model switch permission, provider (sharing) settings.

> Version note: service version is **0.3.15** (`app/config.py`), installer version is **0.4.0** (`scripts/bootstrap.py`).

## 8. Docker images

GitHub Actions builds the CPU image and publishes it to **both** registries on every push to `main` / `v*` tags (`docker.yml`):

| Registry | Image |
| --- | --- |
| Docker Hub | `docker.io/qirly/retrosyn-infer:latest` / `:vX.Y.Z` / `:sha-<short>` |
| GitHub Container Registry | `ghcr.io/yijiu2025/retrosyn-infer:latest` / `:vX.Y.Z` / `:sha-<short>` |

Both are public and pull anonymously; full guide in [docs/DOCKER.md](docs/DOCKER.md) and the [Docker guide](https://yijiu2025.github.io/retrosyn-infer/guide/docker.html) on the docs site (workflow details: [docs-publish](https://yijiu2025.github.io/retrosyn-infer/engineering/docker-publish.html)).

## 9. Sponsorship

If this project helps you, feel free to buy the author a coffee (or open the [sponsorship page](https://yijiu2025.github.io/retrosyn-infer/payment.html) — same codes, easier to zoom on a phone):

| WeChat Pay (scan to transfer) | Alipay |
| --- | --- |
| <img src=".github/assets/sponsor-wechat.png" width="180" alt="WeChat Pay"> | <img src=".github/assets/sponsor-alipay.png" width="180" alt="Alipay"> |

Every contribution is remembered.

##### Follow the official account "柒染靓月"

| | |
| --- | --- |
| <img src=".github/assets/sponsor-official-account.jpg" width="150" alt="Official account QR"> | Updates and technical write-ups for RetroSyn (retrosyn-infer, retrosyn-backend, retrosyn-web), CoreFlow and skinsuite are published here first — scan to follow so you don't miss new releases and features. Beyond sponsoring, **following is the most direct form of support**. |

## 10. Related projects

| Project | Role | Description |
| --- | --- | --- |
| [retrosyn](https://github.com/yijiu2025/retrosyn) | Root repo / deploy scripts & project docs | Deployment scripts, project docs and the monorepo root (update metadata now lives in this repo: `docs/public/endpoint.json`, published by the docs site) |
| [retrosyn-backend](https://github.com/yijiu2025/retrosyn-backend) | Cloud backend | Fastify backend: accounts, device nodes, compute scheduling, result write-back compatibility |
| [retrosyn-web](https://github.com/yijiu2025/retrosyn-web) | Frontend | Vue 3 + Tauri 2 retrosynthesis workbench |
| [CoreFlow](https://github.com/yijiu2025/CoreFlow) | Admin / SSO framework | Framework behind the admin console and accounts |

## 11. Contributing / Support / License

- Contributing: [CONTRIBUTING.md](CONTRIBUTING.md)
- Code of Conduct: [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)
- Security policy: [SECURITY.md](SECURITY.md)
- Accessibility: [ACCESSIBILITY.md](ACCESSIBILITY.md)
- Support: [SUPPORT.md](SUPPORT.md)
- License: [MIT](LICENSE)
