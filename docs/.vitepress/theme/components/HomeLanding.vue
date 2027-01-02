<script setup>
import { onBeforeUnmount, ref } from 'vue';
import { withBase } from 'vitepress';

function pageLink(path) { return withBase(path.endsWith('/') ? path : path + '.html'); }

const modes = [
  {
    id: 'predict', label: '单步预测',
    req: `POST / HTTP/1.1
Authorization: Bearer sk-rs-••••••••
Content-Type: application/json

{
  "action": "predict",
  "smiles": "CC(=O)Oc1ccccc1C(=O)O",
  "num_results": 5
}`,
    res: `{
  "ok": true,
  "mode": "predict",
  "model": "pistachio",
  "elapsed_ms": 412,
  "result": { "reactions": [ … 5 条候选前体 ] }
}`
  },
  {
    id: 'search', label: '多步搜索',
    req: `POST / HTTP/1.1
Authorization: Bearer sk-rs-••••••••

{
  "action": "infer",
  "mode": "search",
  "smiles": "CC(=O)Oc1ccccc1C(=O)O",
  "preset": "fast",
  "max_routes": 3,
  "time_limit": 60
}`,
    res: `{
  "ok": true,
  "mode": "search",
  "model": "pistachio",
  "elapsed_ms": 1840,
  "result": { "routes": [ … 合成路线树 ] }
}`
  },
  {
    id: 'forward', label: '正向预测',
    req: `POST / HTTP/1.1
Authorization: Bearer sk-rs-••••••••

{
  "action": "forward",
  "smiles": "CC(=O)Oc1ccccc1C(=O)O",
  "top_k": 5
}`,
    res: `{
  "ok": true,
  "mode": "forward",
  "model": "forward_pistachio",
  "elapsed_ms": 96,
  "result": { "reactions": [ … 可合成性预测 ] }
}`
  },
  {
    id: 'chem', label: '化学工具',
    req: `POST / HTTP/1.1
Authorization: Bearer sk-rs-••••••••

{
  "action": "chem/descriptors",
  "smiles": [
    "CC(=O)Oc1ccccc1C(=O)O",
    "c1ccccc1O"
  ]
}`,
    res: `{
  "ok": true,
  "mode": "chem",
  "result": {
    "items": [ { "mw": 180.16, "tpsa": 63.6, … } ]
  }
}`
  }
];
const activeMode = ref('predict');
const currentMode = () => modes.find(m => m.id === activeMode.value) || modes[0];

const osTabs = [
  {
    id: 'windows', label: 'Windows',
    cmd: `git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
.\\start.bat`,
    steps: ['双击 start.bat，浏览器自动打开安装确认页', '确认计算模式与权重目录，点击「确定安装」', '后台「安装模型」在线下载 uspto50k，再到「模型管理」加载']
  },
  {
    id: 'linux', label: 'Linux',
    cmd: `git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
chmod +x start.sh scripts/*.sh
./start.sh --install=direct --mode=auto`,
    steps: ['一条命令装好便携 Python 与依赖', '打开 127.0.0.1:8001/admin 设置管理密码', '「安装模型」页一键下载权重并加载模型']
  },
  {
    id: 'macos', label: 'macOS',
    cmd: `git clone https://github.com/yijiu2025/retrosyn-infer.git
cd retrosyn-infer
chmod +x start.sh scripts/*.sh
./start.sh --install=direct --mode=auto`,
    steps: ['与 Linux 共用同一套安装器入口', 'Apple Silicon 自动选择 CPU 模式', '管理后台「安装模型」在线下载、加载即用']
  },
  {
    id: 'docker', label: 'Docker',
    cmd: `docker run -d --name retrosyn-infer -p 8001:8001 \\
  -v retrosyn-models:/app/models -v retrosyn-data:/app/data \\
  --restart unless-stopped \\
  docker.io/qirly/retrosyn-infer:latest`,
    steps: ['Docker Hub 与 GHCR 双库公开镜像', '首次启动自动下载 uspto50k 权重', 'docker logs -f retrosyn-infer 查看进度']
  }
];
const activeOs = ref('windows');
const currentOs = () => osTabs.find(o => o.id === activeOs.value) || osTabs[0];

const features = [
  { icon: 'M4 7h16M4 12h10M4 17h16', title: '一个 POST 走天下', desc: '所有能力收口到 POST /，用 action 区分预测、搜索、正向、化学工具与异步作业，客户端只需一个地址。' },
  { icon: 'M12 3l8 4v6c0 5-3.5 7.5-8 8-4.5-.5-8-3-8-8V7l8-4z', title: '内存守卫，不炸机器', desc: '启动 worker 前按实时可用内存与显存判断，余量不足直接返回 503，不会把整台机器拖进交换区。' },
  { icon: 'M4 6h16v4H4zM4 14h16v4H4z', title: '4 个模型各住独立进程', desc: 'uspto50k / pistachio / uspto_full / forward_pistachio 各自常驻 8111–8114，按需加载、卸载与切换默认模型。' },
  { icon: 'M3 5h18v14H3zM7 9h10M7 13h6', title: '管理后台开箱即用', desc: '模型管理、安装模型、Key 管理（万级 Key 搜索）、接口文档与模型调试都在 /admin，零 .env、零环境变量。' },
  { icon: 'M12 3a9 9 0 100 18 9 9 0 000-18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18', title: '国内网络友好', desc: '安装器自动挑选清华 / 中科大 / 阿里云 / 腾讯云镜像；官方权重源不可用时自动回退 ModelScope。' },
  { icon: 'M12 3l9 5-9 5-9-5 9-5zM3 12l9 5 9-5M3 16l9 5 9-5', title: 'Windows / Linux / macOS / Docker', desc: '同一套单文件夹结构与安装器，Docker 双库镜像由 GitHub Actions 自动构建，一条 docker run 即可启动。' }
];

const docCols = [
  { title: '指南', items: [
    { text: '快速开始', link: '/guide/quick-start' },
    { text: '项目简介', link: '/guide/introduction' },
    { text: '安装（Windows）', link: '/guide/install-windows' },
    { text: '安装（Linux / macOS）', link: '/guide/install-linux-macos' },
    { text: '管理后台', link: '/guide/admin' }
  ] },
  { title: '参考', items: [
    { text: '推理接口 POST /', link: '/reference/api' },
    { text: '模型清单与资源需求', link: '/reference/models' },
    { text: '配置与数据目录', link: '/reference/config' },
    { text: 'FAQ 常见问题', link: '/reference/faq' },
    { text: 'Docker 部署', link: '/guide/docker' }
  ] },
  { title: '工程与文章', items: [
    { text: '文章中心', link: '/articles/' },
    { text: '单文件夹设计哲学', link: '/articles/one-folder-design' },
    { text: '统一 POST 网关', link: '/articles/single-post-gateway' },
    { text: '多模型常驻与内存守卫', link: '/articles/memory-guard-models' },
    { text: '极致工程化重构设计', link: '/engineering/master-refactor-design' }
  ] }
];

const copied = ref('');
let copyTimer = null;
async function copyText(key, text) {
  try {
    if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(text);
    else {
      const ta = document.createElement('textarea');
      ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
    }
    copied.value = key;
    clearTimeout(copyTimer);
    copyTimer = setTimeout(() => { copied.value = ''; }, 1600);
  } catch { copied.value = ''; }
}
onBeforeUnmount(() => clearTimeout(copyTimer));
</script>

<template>
  <main class="lp">
    <!-- ============ HERO ============ -->
    <section class="lp-hero">
      <div class="lp-hero-grid" aria-hidden="true"></div>
      <div class="lp-orb lp-orb-a" aria-hidden="true"></div>
      <div class="lp-orb lp-orb-b" aria-hidden="true"></div>
      <div class="lp-wrap lp-hero-inner">
        <div class="lp-hero-copy">
          <div class="lp-pill"><span class="lp-dot"></span> RSIP v1 · 本地逆合成模型服务</div>
          <h1>把逆合成大模型<br><span class="lp-grad">装进一个文件夹</span></h1>
          <p class="lp-lead">单文件夹、零 .env、统一 <code>POST /</code> 接口。从装环境、下权重到起服务与管理 Key，一条命令全部接住。</p>
          <div class="lp-cta-row">
            <a class="lp-btn lp-btn-primary" :href="pageLink('/guide/quick-start')">快速开始 <span aria-hidden="true">→</span></a>
            <a class="lp-btn lp-btn-ghost" :href="pageLink('/reference/api')">查看 API 文档</a>
            <a class="lp-btn lp-btn-text" href="https://github.com/yijiu2025/retrosyn-infer" target="_blank" rel="noopener">GitHub ↗</a>
          </div>
          <dl class="lp-stats">
            <div><dt>4</dt><dd>个模型权重，独立 worker</dd></div>
            <div><dt>14</dt><dd>类 action，共用一个入口</dd></div>
            <div><dt>4</dt><dd>大平台：Win / Linux / macOS / Docker</dd></div>
            <div><dt>8001</dt><dd>网关端口，秒级启动</dd></div>
          </dl>
        </div>

        <div class="lp-console">
          <div class="lp-console-bar">
            <span class="lp-dots"><i></i><i></i><i></i></span>
            <span class="lp-console-title">统一推理入口</span>
            <span class="lp-console-method">POST</span>
            <code class="lp-console-url">http://127.0.0.1:8001/</code>
          </div>
          <div class="lp-console-tabs" role="tablist" aria-label="接口示例">
            <button v-for="m in modes" :key="m.id" type="button" role="tab" :aria-selected="activeMode === m.id"
              class="lp-console-tab" :class="{ active: activeMode === m.id }" @click="activeMode = m.id">{{ m.label }}</button>
          </div>
          <div class="lp-console-body">
            <div class="lp-code-head">
              <span>请求 · Request</span>
              <button type="button" class="lp-mini-btn" @click="copyText('req', currentMode().req)">{{ copied === 'req' ? '已复制' : '复制' }}</button>
            </div>
            <pre class="lp-code"><code>{{ currentMode().req }}</code></pre>
            <div class="lp-code-head">
              <span>响应 · Response</span>
              <button type="button" class="lp-mini-btn" @click="copyText('res', currentMode().res)">{{ copied === 'res' ? '已复制' : '复制' }}</button>
            </div>
            <pre class="lp-code lp-code-res"><code>{{ currentMode().res }}</code></pre>
          </div>
          <div class="lp-console-foot">
            <span><i class="lp-ok"></i> 200 OK</span><span>鉴权：Bearer / X-API-Key</span><span>JSON · UTF-8</span>
          </div>
        </div>
      </div>
    </section>

    <!-- ============ 快速开始 ============ -->
    <section class="lp-section lp-quick">
      <div class="lp-wrap">
        <div class="lp-section-head">
          <span class="lp-kicker">QUICK START</span>
          <h2>60 秒，跑起第一份逆合成预测</h2>
          <p>选一个你正在用的平台，复制命令或按步骤点完管理后台即可。</p>
        </div>
        <div class="lp-quick-card">
          <div class="lp-os-tabs" role="tablist" aria-label="操作系统">
            <button v-for="o in osTabs" :key="o.id" type="button" role="tab" :aria-selected="activeOs === o.id"
              class="lp-os-tab" :class="{ active: activeOs === o.id }" @click="activeOs = o.id">{{ o.label }}</button>
          </div>
          <div class="lp-quick-body">
            <div class="lp-quick-cmd">
              <div class="lp-code-head dark">
                <span>终端 · {{ currentOs().label }}</span>
                <button type="button" class="lp-mini-btn" @click="copyText('cmd', currentOs().cmd)">{{ copied === 'cmd' ? '已复制' : '复制命令' }}</button>
              </div>
              <pre class="lp-code lp-cmd"><code>{{ currentOs().cmd }}</code></pre>
            </div>
            <ol class="lp-steps">
              <li v-for="(s, i) in currentOs().steps" :key="i"><span class="lp-step-no">{{ i + 1 }}</span><span>{{ s }}</span></li>
            </ol>
          </div>
          <div class="lp-quick-foot">
            首次进入管理后台会要求设置管理密码；模型权重不随仓库分发，统一在「安装模型」页在线下载或导入 zip。
            <a :href="pageLink('/guide/quick-start')">完整快速开始 →</a>
          </div>
        </div>
      </div>
    </section>

    <!-- ============ 核心能力 ============ -->
    <section class="lp-section lp-features">
      <div class="lp-wrap">
        <div class="lp-section-head">
          <span class="lp-kicker">WHY RETROSYN-INFER</span>
          <h2>为「在本机稳定跑起来」而设计</h2>
          <p>不是把模型脚本包一层，而是把安装、权重、进程、内存、Key 与观测做成一套完整服务。</p>
        </div>
        <div class="lp-feature-grid">
          <article v-for="f in features" :key="f.title" class="lp-feature">
            <span class="lp-feature-icon"><svg viewBox="0 0 24 24" aria-hidden="true"><path :d="f.icon" /></svg></span>
            <h3>{{ f.title }}</h3>
            <p>{{ f.desc }}</p>
          </article>
        </div>
      </div>
    </section>

    <!-- ============ 架构流程 ============ -->
    <section class="lp-section lp-arch">
      <div class="lp-wrap">
        <div class="lp-section-head">
          <span class="lp-kicker">ARCHITECTURE</span>
          <h2>请求从进门到出结果，只走这一条链路</h2>
          <p>网关保持轻量秒起，重依赖与模型全部隔离在独立 worker 子进程。</p>
        </div>
        <div class="lp-flow">
          <div class="lp-flow-node">
            <span class="lp-flow-tag">调用方</span>
            <strong>SDK / curl / 工作台</strong>
            <p>任意 HTTP 客户端，只需一个地址与一把 API Key。</p>
          </div>
          <span class="lp-flow-arrow" aria-hidden="true">→</span>
          <div class="lp-flow-node lp-flow-gateway">
            <span class="lp-flow-tag">网关 · :8001</span>
            <strong>鉴权 · 限速 · 路由</strong>
            <p>不 import torch，秒级启动；统一解析 action 与错误信封。</p>
          </div>
          <span class="lp-flow-arrow" aria-hidden="true">→</span>
          <div class="lp-flow-node">
            <span class="lp-flow-tag">Worker 池 · 8111–8114</span>
            <strong>4 个模型独立常驻</strong>
            <div class="lp-flow-chips"><span>uspto50k</span><span>pistachio</span><span>uspto_full</span><span>forward_pistachio</span></div>
          </div>
          <span class="lp-flow-arrow" aria-hidden="true">→</span>
          <div class="lp-flow-node">
            <span class="lp-flow-tag">模型层</span>
            <strong>规则缓存 · 内存守卫</strong>
            <p>启动前校验内存与显存余量，不足直接拒绝，不拖垮宿主机。</p>
          </div>
        </div>
      </div>
    </section>

    <!-- ============ 文档地图 ============ -->
    <section class="lp-section lp-map">
      <div class="lp-wrap">
        <div class="lp-section-head">
          <span class="lp-kicker">DOCUMENTATION</span>
          <h2>按你的问题，直接找到答案</h2>
        </div>
        <div class="lp-map-grid">
          <div v-for="col in docCols" :key="col.title" class="lp-map-col">
            <h3>{{ col.title }}</h3>
            <ul>
              <li v-for="it in col.items" :key="it.link"><a :href="pageLink(it.link)">{{ it.text }} <span aria-hidden="true">→</span></a></li>
            </ul>
          </div>
        </div>
      </div>
    </section>

    <!-- ============ 底部 CTA ============ -->
    <section class="lp-cta-band">
      <div class="lp-wrap lp-cta-inner">
        <div>
          <h2>本地逆合成，从克隆仓库开始</h2>
          <p>MIT 许可 · 赞助完全自愿 · 模型权重与代码分离分发</p>
        </div>
        <div class="lp-cta-actions">
          <a class="lp-btn lp-btn-white" :href="pageLink('/guide/quick-start')">阅读快速开始</a>
          <a class="lp-btn lp-btn-outline" href="https://github.com/yijiu2025/retrosyn-infer" target="_blank" rel="noopener">前往 GitHub ↗</a>
        </div>
      </div>
    </section>
  </main>
</template>

<style scoped>
.lp { --lp-wrap: 1180px; color: var(--vp-c-text-1); }
.lp-wrap { width: 100%; max-width: var(--lp-wrap); margin: 0 auto; padding: 0 24px; }
.lp-hero { position: relative; overflow: hidden; background: radial-gradient(1100px 520px at 78% 8%, rgba(99, 102, 241, .28), transparent 62%), radial-gradient(800px 460px at 8% 92%, rgba(14, 165, 233, .16), transparent 60%), linear-gradient(180deg, #090d1c 0%, #0c1226 100%); color: #f1f5f9; padding: 76px 0 84px; }
.lp-hero-grid { position: absolute; inset: 0; background-image: linear-gradient(rgba(148, 163, 184, .07) 1px, transparent 1px), linear-gradient(90deg, rgba(148, 163, 184, .07) 1px, transparent 1px); background-size: 44px 44px; mask-image: radial-gradient(ellipse 90% 75% at 50% 40%, #000 35%, transparent 100%); }
.lp-orb { position: absolute; border-radius: 999px; filter: blur(70px); opacity: .5; pointer-events: none; }
.lp-orb-a { width: 380px; height: 380px; right: 6%; top: -120px; background: #4f46e5; }
.lp-orb-b { width: 320px; height: 320px; left: -80px; bottom: -140px; background: #0ea5e9; opacity: .32; }
.lp-hero-inner { position: relative; display: grid; grid-template-columns: minmax(0, 1.02fr) minmax(0, .98fr); gap: 44px; align-items: center; }
.lp-pill { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; font-weight: 550; letter-spacing: .02em; color: #c7d2fe; background: rgba(99, 102, 241, .16); border: 1px solid rgba(129, 140, 248, .34); padding: 5px 12px; border-radius: 999px; }
.lp-dot { width: 6px; height: 6px; border-radius: 999px; background: #34d399; box-shadow: 0 0 0 4px rgba(52, 211, 153, .16); }
.lp-hero h1 { margin: 20px 0 0; font-size: clamp(34px, 4.2vw, 54px); line-height: 1.1; letter-spacing: -.035em; font-weight: 760; color: #fff; }
.lp-grad { background: linear-gradient(92deg, #a5b4fc 0%, #818cf8 38%, #22d3ee 100%); -webkit-background-clip: text; background-clip: text; color: transparent; }
.lp-lead { margin: 18px 0 0; max-width: 540px; font-size: 16px; line-height: 1.75; color: #b6c2d9; }
.lp-lead code { font-family: var(--vp-font-family-mono); font-size: .9em; color: #e0e7ff; background: rgba(99, 102, 241, .22); padding: 2px 6px; border-radius: 6px; }
.lp-cta-row { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-top: 26px; }
.lp-btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; height: 44px; padding: 0 20px; border-radius: 12px; font-size: 14px; font-weight: 620; text-decoration: none !important; border: 1px solid transparent; transition: transform .16s ease, box-shadow .16s ease, background .16s ease, border-color .16s ease; }
.lp-btn:hover { transform: translateY(-1px); }
.lp-btn-primary { background: linear-gradient(180deg, #6366f1, #4f46e5); color: #fff !important; box-shadow: 0 12px 26px -12px rgba(79, 70, 229, .85); }
.lp-btn-primary:hover { box-shadow: 0 16px 32px -12px rgba(79, 70, 229, .95); }
.lp-btn-ghost { color: #e2e8f0 !important; background: rgba(255, 255, 255, .06); border-color: rgba(148, 163, 184, .28); }
.lp-btn-ghost:hover { background: rgba(255, 255, 255, .11); border-color: rgba(165, 180, 252, .5); }
.lp-btn-text { color: #c7d2fe !important; padding: 0 8px; }
.lp-btn-text:hover { color: #fff !important; }
.lp-stats { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin: 32px 0 0; padding: 0; }
.lp-stats > div { background: rgba(15, 23, 42, .45); border: 1px solid rgba(148, 163, 184, .16); border-radius: 12px; padding: 11px 12px; }
.lp-stats dt { font-size: 20px; font-weight: 720; letter-spacing: -.02em; color: #fff; line-height: 1.2; }
.lp-stats dd { margin: 4px 0 0; font-size: 11.5px; line-height: 1.45; color: #94a3b8; }

/* Console */
.lp-console { background: #0b1224; border: 1px solid rgba(129, 140, 248, .26); border-radius: 18px; box-shadow: 0 30px 80px -30px rgba(0, 0, 0, .8), inset 0 1px 0 rgba(255, 255, 255, .04); overflow: hidden; }
.lp-console-bar { display: flex; align-items: center; gap: 10px; padding: 11px 14px; border-bottom: 1px solid rgba(148, 163, 184, .12); background: rgba(15, 23, 42, .6); }
.lp-dots { display: inline-flex; gap: 5px; margin-right: 2px; }
.lp-dots i { width: 9px; height: 9px; border-radius: 999px; background: #334155; }
.lp-dots i:first-child { background: #f87171; opacity: .8; }
.lp-dots i:nth-child(2) { background: #fbbf24; opacity: .8; }
.lp-dots i:nth-child(3) { background: #34d399; opacity: .8; }
.lp-console-title { font-size: 12px; color: #94a3b8; white-space: nowrap; }
.lp-console-method { font-family: var(--vp-font-family-mono); font-size: 10.5px; font-weight: 700; color: #a5b4fc; background: rgba(99, 102, 241, .18); padding: 2px 6px; border-radius: 5px; }
.lp-console-url { font-family: var(--vp-font-family-mono); font-size: 11.5px; color: #e2e8f0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lp-console-tabs { display: flex; gap: 4px; padding: 10px 12px 0; flex-wrap: wrap; }
.lp-console-tab { border: 0; background: transparent; color: #94a3b8; font-size: 12px; font-weight: 550; padding: 6px 10px; border-radius: 8px; cursor: pointer; transition: background .15s, color .15s; }
.lp-console-tab:hover { color: #e2e8f0; background: rgba(148, 163, 184, .08); }
.lp-console-tab.active { color: #fff; background: rgba(99, 102, 241, .28); box-shadow: inset 0 0 0 1px rgba(129, 140, 248, .35); }
.lp-console-body { padding: 10px 14px 12px; }
.lp-code-head { display: flex; align-items: center; justify-content: space-between; margin: 6px 0 5px; font-size: 11px; color: #7c8aa5; letter-spacing: .03em; }
.lp-code-head.dark { color: #94a3b8; }
.lp-mini-btn { border: 1px solid rgba(148, 163, 184, .22); background: rgba(148, 163, 184, .08); color: #cbd5e1; font-size: 11px; padding: 2px 8px; border-radius: 6px; cursor: pointer; transition: background .15s, color .15s; }
.lp-mini-btn:hover { background: rgba(99, 102, 241, .28); color: #fff; }
.lp-code { margin: 0; padding: 11px 12px; border-radius: 10px; background: #070c18; border: 1px solid rgba(148, 163, 184, .12); font-family: var(--vp-font-family-mono); font-size: 11.5px; line-height: 1.62; color: #dbe4f5; overflow-x: auto; white-space: pre; tab-size: 2; }
.lp-code-res { color: #c7f9e9; }
.lp-console-foot { display: flex; flex-wrap: wrap; gap: 6px 16px; padding: 9px 14px; border-top: 1px solid rgba(148, 163, 184, .12); background: rgba(15, 23, 42, .45); font-size: 11px; color: #8b9ab3; }
.lp-ok { display: inline-block; width: 6px; height: 6px; border-radius: 999px; background: #34d399; margin-right: 5px; }

/* Sections */
.lp-section { padding: 78px 0; }
.lp-section-head { max-width: 640px; }
.lp-kicker { font-size: 11.5px; font-weight: 700; letter-spacing: .14em; color: var(--vp-c-brand-1); }
.lp-section-head h2 { margin: 10px 0 0; font-size: clamp(24px, 2.6vw, 34px); line-height: 1.2; letter-spacing: -.025em; font-weight: 720; }
.lp-section-head p { margin: 10px 0 0; font-size: 15px; line-height: 1.7; color: var(--vp-c-text-2); }

/* Quick start */
.lp-quick { background: var(--vp-c-bg-soft); }
.lp-quick-card { margin-top: 28px; background: var(--vp-c-bg); border: 1px solid var(--vp-c-divider); border-radius: 18px; box-shadow: var(--rp-shadow); overflow: hidden; }
.lp-os-tabs { display: flex; gap: 4px; padding: 10px 12px; border-bottom: 1px solid var(--vp-c-divider); background: var(--vp-c-bg-soft); overflow-x: auto; }
.lp-os-tab { border: 0; background: transparent; color: var(--vp-c-text-2); font-size: 13px; font-weight: 560; padding: 7px 14px; border-radius: 9px; cursor: pointer; white-space: nowrap; transition: background .15s, color .15s; }
.lp-os-tab:hover { color: var(--vp-c-text-1); background: rgba(99, 102, 241, .08); }
.lp-os-tab.active { background: var(--vp-c-brand-soft); color: var(--vp-c-brand-1); font-weight: 650; }
.lp-quick-body { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, .95fr); gap: 24px; padding: 20px 22px 18px; align-items: start; }
.lp-quick-cmd { border-radius: 14px; padding: 10px 12px 12px; background: #0f172a; border: 1px solid rgba(148, 163, 184, .16); }
.lp-cmd { background: transparent; border: 0; padding: 4px 2px 2px; font-size: 12.5px; white-space: pre-wrap; word-break: break-word; color: #e2e8f0; }
.lp-steps { list-style: none; margin: 0; padding: 0; display: grid; gap: 12px; }
.lp-steps li { display: flex; gap: 12px; align-items: flex-start; font-size: 13.5px; line-height: 1.55; }
.lp-step-no { flex: 0 0 24px; height: 24px; display: inline-flex; align-items: center; justify-content: center; border-radius: 999px; background: var(--vp-c-brand-soft); color: var(--vp-c-brand-1); font-size: 12px; font-weight: 700; margin-top: 1px; }
.lp-quick-foot { padding: 12px 22px; border-top: 1px solid var(--vp-c-divider); font-size: 12.5px; color: var(--vp-c-text-3); display: flex; flex-wrap: wrap; gap: 6px 14px; justify-content: space-between; }
.lp-quick-foot a { color: var(--vp-c-brand-1); text-decoration: none; font-weight: 560; white-space: nowrap; }
.lp-quick-foot a:hover { text-decoration: underline; }

/* Features */
.lp-feature-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; margin-top: 28px; }
.lp-feature { padding: 22px 22px 20px; border-radius: 16px; border: 1px solid var(--vp-c-divider); background: var(--vp-c-bg); transition: transform .2s ease, box-shadow .2s ease, border-color .2s ease; }
.lp-feature:hover { transform: translateY(-2px); border-color: rgba(99, 102, 241, .42); box-shadow: var(--rp-shadow); }
.lp-feature-icon { width: 38px; height: 38px; display: inline-flex; align-items: center; justify-content: center; border-radius: 11px; background: var(--vp-c-brand-soft); color: var(--vp-c-brand-1); margin-bottom: 14px; }
.lp-feature-icon svg { width: 21px; height: 21px; fill: none; stroke: currentColor; stroke-width: 1.7; stroke-linecap: round; stroke-linejoin: round; }
.lp-feature h3 { margin: 0; font-size: 16px; font-weight: 650; letter-spacing: -.01em; }
.lp-feature p { margin: 8px 0 0; font-size: 13.5px; line-height: 1.7; color: var(--vp-c-text-2); }

/* Architecture */
.lp-arch { background: var(--vp-c-bg-soft); }
.lp-flow { display: flex; align-items: stretch; gap: 10px; margin-top: 28px; }
.lp-flow-node { flex: 1 1 0; min-width: 0; padding: 18px 16px; background: var(--vp-c-bg); border: 1px solid var(--vp-c-divider); border-radius: 14px; display: flex; flex-direction: column; gap: 7px; }
.lp-flow-gateway { border-color: rgba(99, 102, 241, .45); box-shadow: 0 0 0 3px rgba(99, 102, 241, .08); }
.lp-flow-tag { font-size: 11px; font-weight: 650; letter-spacing: .04em; color: var(--vp-c-brand-1); }
.lp-flow-node strong { font-size: 14.5px; font-weight: 650; }
.lp-flow-node p { margin: 0; font-size: 12.5px; line-height: 1.6; color: var(--vp-c-text-2); }
.lp-flow-chips { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 2px; }
.lp-flow-chips span { font-family: var(--vp-font-family-mono); font-size: 10.5px; padding: 3px 6px; border-radius: 6px; background: var(--vp-c-bg-soft); border: 1px solid var(--vp-c-divider); color: var(--vp-c-text-2); }
.lp-flow-arrow { align-self: center; color: var(--vp-c-brand-3); font-size: 20px; font-weight: 600; flex: 0 0 auto; }

/* Docs map */
.lp-map-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; margin-top: 28px; }
.lp-map-col { padding: 20px 22px; border-radius: 16px; border: 1px solid var(--vp-c-divider); background: var(--vp-c-bg); }
.lp-map-col h3 { margin: 0 0 10px; font-size: 13px; font-weight: 700; letter-spacing: .06em; color: var(--vp-c-text-3); }
.lp-map-col ul { list-style: none; margin: 0; padding: 0; }
.lp-map-col li + li { border-top: 1px dashed var(--vp-c-divider); }
.lp-map-col a { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 9px 2px; font-size: 14px; font-weight: 520; color: var(--vp-c-text-1); text-decoration: none; }
.lp-map-col a span { color: var(--vp-c-brand-3); font-size: 13px; transition: transform .16s ease; }
.lp-map-col a:hover { color: var(--vp-c-brand-1); }
.lp-map-col a:hover span { transform: translateX(3px); }

/* CTA band */
.lp-cta-band { background: linear-gradient(120deg, #312e81 0%, #4338ca 46%, #4f46e5 100%); color: #fff; padding: 44px 0; }
.lp-cta-inner { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 22px; }
.lp-cta-band h2 { margin: 0; font-size: clamp(21px, 2.2vw, 28px); letter-spacing: -.02em; font-weight: 720; }
.lp-cta-band p { margin: 7px 0 0; font-size: 13.5px; color: #c7d2fe; }
.lp-cta-actions { display: flex; flex-wrap: wrap; gap: 10px; }
.lp-btn-white { background: #fff; color: #3730a3 !important; }
.lp-btn-white:hover { background: #eef2ff; }
.lp-btn-outline { color: #fff !important; border-color: rgba(255, 255, 255, .42); background: rgba(255, 255, 255, .06); }
.lp-btn-outline:hover { background: rgba(255, 255, 255, .14); }

/* Responsive */
@media (max-width: 1080px) {
  .lp-hero-inner { grid-template-columns: 1fr; gap: 34px; }
  .lp-console { max-width: 720px; }
  .lp-stats { max-width: 680px; }
  .lp-flow { display: grid; grid-template-columns: 1fr 1fr; }
  .lp-flow-arrow { display: none; }
}
@media (max-width: 860px) {
  .lp-hero { padding: 52px 0 60px; }
  .lp-section { padding: 56px 0; }
  .lp-feature-grid, .lp-map-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .lp-quick-body { grid-template-columns: 1fr; gap: 18px; padding: 16px; }
}
@media (max-width: 600px) {
  .lp-wrap { padding: 0 16px; }
  .lp-hero h1 { font-size: 32px; }
  .lp-lead { font-size: 14.5px; }
  .lp-stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .lp-feature-grid, .lp-map-grid { grid-template-columns: 1fr; }
  .lp-flow { grid-template-columns: 1fr; }
  .lp-section-head h2 { font-size: 24px; }
  .lp-cta-inner { align-items: flex-start; }
  .lp-quick-foot { padding: 12px 16px; }
  .lp-code { font-size: 11px; }
  .lp-console-foot { gap: 4px 10px; }
}
</style>

