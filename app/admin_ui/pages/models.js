/* 模型管理：设备硬件、模型表（单表横向排列）、模型服务配置（唯一模型加载与管理入口；权重安装见「安装模型」页） */
import { $, $$, esc, num, hashStr, toast, icon } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, loadPage, paintZone } from '../core/state.js';
import { modelTableHtml } from '../core/ui.js';

/* /admin/api/models 不返回 model_keys（只有 /admin/api/settings 有）。这里拉一次 settings 取全量 key，
 * 之后 silent() 的新数据也复用它；cfgKeys() 再按 data.model_keys → 该缓存 → data.models 顺序兜底 */
let _modelKeys = [];
let _flashTimer = 0;

export async function load() {
  const [data, settings] = await Promise.all([
    api('/admin/api/models'),
    api('/admin/api/settings').catch(() => null)
  ]);
  if (state.page !== 'models') return;
  const list = (settings && Array.isArray(settings.model_keys) && settings.model_keys.length)
    ? settings.model_keys
    : (data.model_keys || []);
  if (list.length) _modelKeys = list.slice();
  state.data.models = data;
  renderIfChanged('models', data);
}

/* 页面静默刷新：返回最新模型状态（后台轮询按 data.models 的加载进度就地刷新表格行） */
export async function silent() {
  const data = await api('/admin/api/models');
  return data;
}

/* 离开页面：断开配置卡保存条的 IntersectionObserver */
export function teardown() {
  if (_cfgObserver) { try { _cfgObserver.disconnect(); } catch (e) {} _cfgObserver = null; }
}

/* ---------- 模型表 ---------- */
function renderTable(data) {
  const box = $('#mdTbl');
  if (!box) return;
  const recByKey = {};
  (data.recommendations || []).forEach(r => { recByKey[r.key] = r; });
  const html = modelTableHtml(data.models || [], {
    recByKey, primary: data.recommended_primary,
    available: data.available_models || [],
    busy: state.modelBusy
  });
  const sig = hashStr(html);
  if (box.dataset.sig !== sig) { box.innerHTML = html; box.dataset.sig = sig; }
}

/* ---------- 顶部硬件与实时推荐 hero ---------- */
const fmtG = (v, d = 1) => { const n = num(v); return n % 1 === 0 ? String(n) : n.toFixed(d); };
const clampPct = v => Math.max(0, Math.min(100, Math.round(num(v))));
function shortCpuName(s) {
  return String(s || '').replace(/^\d+(?:st|nd|rd|th)\s+Gen\s+Intel\(R\)\s+Core\(TM\)\s+/i, '').replace(/\bCPU\b/ig, '').trim() || '—';
}
function shortGpuName(s) {
  return String(s || '').replace(/^(?:NVIDIA\s+)?(?:GeForce\s+)?/i, '').trim() || '—';
}
function recShortState(r, callable) {
  if (callable) return '已就绪';
  if (r.can_run_now) return '资源满足';
  if (r.env_issue) return '环境缺失';
  const reason = String(r.reason || '');
  if (reason.includes('显存')) return '显存不足';
  if (reason.includes('内存')) return '内存不足';
  if (r.can_run_idle) return '需空闲资源';
  return '资源不足';
}
function recChipHtml(r, primary, callableSet) {
  const callable = !!(callableSet && callableSet[r.key]);
  const tone = (callable || r.can_run_now) ? 'ok' : (r.can_run_idle ? 'idle' : 'no');
  const tag = r.key === primary ? '推荐首选' : (r.tier === 'forward' ? '独立正向' : '');
  const state = recShortState(r, callable);
  const reasonText = callable
    ? '已就绪可直接调用；冷加载约需 ' + fmtG(r.est_vram_gb) + 'GB 显存'
    : (r.reason || state);
  const title = (r.label || r.key) + '：' + reasonText +
    '（内存 ' + fmtG(r.est_ram_gb) + 'GB / 显存 ' + fmtG(r.est_vram_gb) + 'GB）· 点击定位到模型列表';
  return '<button type="button" class="md-rec ' + tone + '" data-rec-jump="' + esc(r.key) + '" title="' + esc(title) + '">' +
    '<span class="md-rec-main"><span class="md-rec-dot"></span><b class="mono">' + esc(r.key) + '</b>' +
    (tag ? '<em class="md-rec-tag' + (r.key === primary ? ' pri' : '') + '">' + esc(tag) + '</em>' : '') + '</span>' +
    '<span class="md-rec-state">' + esc(state) + '</span>' +
  '</button>';
}
function heroHtml(data) {
  const dev = data.hardware || {}, cpu = dev.cpu || {}, mem = dev.memory || {}, gpu = dev.gpu;
  const recs = data.recommendations || [];
  const primary = data.recommended_primary || '';
  const available = data.available_models || [];
  const lazy = data.lazy_models || [];
  const memPct = mem.percent != null ? clampPct(mem.percent) : (num(mem.total_gb) > 0 ? clampPct((num(mem.total_gb) - num(mem.available_gb)) / num(mem.total_gb) * 100) : 0);
  const vramTotal = gpu ? num(gpu.memory_total_mb) / 1024 : 0;
  const vramFree = gpu ? num(gpu.memory_free_mb) / 1024 : 0;
  const vramUsed = Math.max(0, vramTotal - vramFree);
  const vramPct = vramTotal > 0 ? clampPct(vramUsed / vramTotal * 100) : 0;
  const cpuShort = shortCpuName(cpu.model);
  const gpuShort = gpu ? shortGpuName(gpu.name) : '未检测到';
  const callableText = available.length ? available.join(' / ') : '无';
  const callableSet = {};
  available.forEach(k => { callableSet[k] = true; });
  const primaryReady = !!(primary && callableSet[primary]);
  const primaryValue = primary || available[0] || '无可用模型';
  const primarySub = primary
    ? (primaryReady ? '已就绪 · 可直接调用' : (available.length ? '当前可调用 ' + callableText : '尚未加载'))
    : (available.length ? '已就绪 · 可直接调用' : '暂无可用模型');
  const primaryTitle = '可调用：' + callableText + (lazy.length ? ' · 可懒加载：' + lazy.join(' / ') : '') +
    (primary && !primaryReady && primary ? ' · 首选 ' + primary : '');
  return '<div class="card md-hero">' +
    '<div class="md-hero-grid">' +
      '<div class="md-hstat">' +
        '<div class="md-hstat-head"><span class="md-hstat-ico">' + icon('cpu') + '</span><span class="md-hstat-k">处理器</span></div>' +
        '<div class="md-hstat-v" title="' + esc(cpu.model || '') + '">' + esc(cpuShort) + '</div>' +
        '<div class="md-hstat-s">' + (cpu.cores ? num(cpu.cores) + ' 核' : '核心数未知') + '</div>' +
      '</div>' +
      '<div class="md-hstat">' +
        '<div class="md-hstat-head"><span class="md-hstat-ico">' + icon('mem') + '</span><span class="md-hstat-k">系统内存</span><span class="md-hstat-r">' + memPct + '%</span></div>' +
        '<div class="md-hstat-v">' + fmtG(mem.available_gb) + '<small> GB 可用</small></div>' +
        '<div class="md-hstat-bar"><span style="width:' + memPct + '%"></span></div>' +
        '<div class="md-hstat-s">总 ' + fmtG(mem.total_gb) + ' GB · 已用 ' + fmtG(mem.used_gb) + ' GB</div>' +
      '</div>' +
      '<div class="md-hstat">' +
        '<div class="md-hstat-head"><span class="md-hstat-ico">' + icon('gpu') + '</span><span class="md-hstat-k">显卡 / 显存</span><span class="md-hstat-r">' + vramPct + '%</span></div>' +
        '<div class="md-hstat-v" title="' + esc(gpu ? gpu.name : '') + '">' + esc(gpuShort) + '</div>' +
        '<div class="md-hstat-bar"><span style="width:' + vramPct + '%"></span></div>' +
        '<div class="md-hstat-s">' + (gpu ? '空闲 ' + fmtG(vramFree) + ' / ' + fmtG(vramTotal, 0) + ' GB' : 'CUDA 不可用') + '</div>' +
      '</div>' +
      '<div class="md-hstat">' +
        '<div class="md-hstat-head"><span class="md-hstat-ico">' + icon('models') + '</span><span class="md-hstat-k">' + (primary ? '推荐首选' : '可调用模型') + '</span>' +
          (primaryReady ? '<span class="md-hstat-r md-hstat-ok">可调用</span>' : '') + '</div>' +
        '<div class="md-hstat-v' + (primary ? ' mono' : '') + '" title="' + esc(primaryTitle) + '">' + esc(primaryValue) + '</div>' +
        '<div class="md-hstat-s" title="' + esc(primaryTitle) + '">' + esc(primarySub) + '</div>' +
      '</div>' +
    '</div>' +
    (recs.length
      ? '<div class="md-recs">' + recs.map(r => recChipHtml(r, primary, callableSet)).join('') + '</div>'
      : '<div class="md-recs md-recs-empty">暂无推荐数据</div>') +
  '</div>';
}

/* ---------- 模型服务配置 ---------- */
/* 配置项可用模型 key：data.model_keys → load() 缓存的 settings.model_keys → data.models 推导 */
function cfgKeys(data) {
  const raw = (data && data.model_keys) || (data && data.settings && data.settings.model_keys) || _modelKeys || [];
  const list = (Array.isArray(raw) ? raw : []).filter(k => k && k !== 'all' && k !== 'none');
  if (list.length) return list;
  return ((data && data.models) || []).map(m => m.key).filter(Boolean);
}

/* 注意：空数组 = 后端默认语义（预加载为空 → 不预加载），不能擅自改写 */
function cfgState(data) {
  const s = data.settings || {};
  const preload = Array.isArray(s.preload_models) ? s.preload_models.filter(Boolean) : [];
  return {
    raw_preload: preload,
    preload_all: preload.includes('all'),
    preload_none: preload.includes('none') || !preload.length,
    preload_keys: preload.filter(k => k !== 'all' && k !== 'none'),
    max_resident: Math.max(1, Math.min(5, num(s.max_resident) || 3)),
    idle_unload_s: (() => {
      const v = Math.max(0, Math.min(IDLE_RANGE_MAX, Math.floor(num(s.idle_unload_s) || 0)));
      return v > 0 ? Math.max(IDLE_RANGE_MIN, v) : 0;
    })(),
    lazy_load: !!s.lazy_load,
    memory_guard: !!s.memory_guard,
    allow_model_switch: !!s.allow_model_switch
  };
}

function modelByKey(data, key) {
  return ((data && data.models) || []).find(m => m.key === key) || null;
}

function modelLabel(data, key) {
  const m = modelByKey(data, key);
  return m ? m.label : key;
}

function modelTitle(data, key) {
  const m = modelByKey(data, key);
  return m ? ((m.label || key) + (m.desc ? '：' + m.desc : '')) : key;
}

const IDLE_RANGE_MAX = 86400;
const IDLE_RANGE_MIN = 60;
const IDLE_PRESETS = [
  { s: 0, label: '不自动卸载', title: '0 秒 = 不自动卸载，模型保持常驻' },
  { s: 300, label: '5 分钟', title: '空闲 5 分钟后自动卸载' },
  { s: 900, label: '15 分钟', title: '空闲 15 分钟后自动卸载' },
  { s: 3600, label: '1 小时', title: '空闲 1 小时后自动卸载' }
];
function idleDurationText(sec) {
  const n = Math.max(0, Math.floor(num(sec) || 0));
  if (n <= 0) return '不自动卸载';
  if (n % 3600 === 0) return (n / 3600) + ' 小时';
  if (n % 60 === 0) return (n / 60) + ' 分钟';
  return n + ' 秒';
}
function idleHintText(sec, lazyOn) {
  if (sec > 0 && sec < IDLE_RANGE_MIN) return '开启后最小 60 秒；填 0 表示不自动卸载';
  if (sec > 0) return '空闲 ' + idleDurationText(sec) + '后自动卸载，下次请求自动加载';
  return lazyOn ? '不自动卸载，模型保持常驻' : '不自动卸载；需先开启懒加载';
}

/** 懒加载 + 空闲卸载是绑定关系：空闲卸载 > 0 时懒加载必须开启；懒加载关闭时空闲卸载归 0 */
function lazyHintText(lazyOn, idle) {
  if (lazyOn) return idle > 0 ? '请求时自动加载；空闲 ' + idleDurationText(idle) + '后卸载' : '请求未加载模型时自动加载后执行';
  return '未加载模型直接报错（403 / 503）';
}

function idleBadgeText(sec, lazyOn) {
  if (sec > 0 && sec < IDLE_RANGE_MIN) return '最小 60 秒';
  if (sec <= 0) return lazyOn ? '不自动卸载' : '不自动卸载 · 需开懒加载';
  return idleDurationText(sec);
}
function idlePresetsHtml(val, disabled) {
  return IDLE_PRESETS.map(p => {
    const on = val === p.s;
    return '<button type="button" class="cfg-preset' + (on ? ' on' : '') + '" data-idle-preset="' + p.s + '"' +
      ' aria-pressed="' + (on ? 'true' : 'false') + '"' + (disabled ? ' disabled' : '') +
      ' title="' + esc(p.title) + '">' + esc(p.label) + '</button>';
  }).join('');
}

function localHintText() {
  return '已加载直接调用；开启懒加载后，未加载模型按需启动。';
}

/** 模型当前状态是否属于「可被懒加载按需启动」（与后端 access.lazy_models 规则一致：已安装且硬件可运行、当前未加载） */
function isLazyLoadable(m, recByKey) {
  if (!m || !m.installed) return false;
  if (m.state === 'ready' || m.state === 'loading' || m.state === 'failed' || m.state === 'unloading') return false;
  const r = (recByKey && recByKey[m.key]) || null;
  return !!(r && (r.can_run_idle || r.can_run_now));
}

function faultTag(m) {
  if (!m) return '';
  if (!m.installed) return '<span class="wl-tag">未安装</span>';
  if (m.state === 'failed') return '<span class="wl-tag failed">加载失败</span>';
  if (m.state === 'unloading') return '<span class="wl-tag">卸载中</span>';
  return '';
}

/* ① 启动时预加载：分段模式（指定模型 / 全部已安装 / 不预加载）+ 模型选择列表 */
function preloadSegHtml(st, data) {
  const models = data.models || [];
  const installed = models.filter(m => m.installed);
  const mode = st.preload_all ? 'all' : (st.preload_none ? 'none' : 'pick');
  const seg = (val, label) =>
    '<button type="button" class="cfg-seg-btn ' + (mode === val ? 'active' : '') + '" data-preload-mode="' + val + '" aria-pressed="' + (mode === val ? 'true' : 'false') + '">' +
    label + '</button>';
  const segBar = '<div class="cfg-seg" role="group" aria-label="启动预加载策略">' +
    seg('pick', '指定模型') + seg('all', '全部已安装') + seg('none', '不预加载') + '</div>';
  if (mode === 'all') {
    const names = installed.length ? installed.map(m => m.label).join('、') : '暂无已安装模型';
    return '<div class="cfg-preload-row">' + segBar +
      '<div class="cfg-hint cfg-preload-inline" title="' + esc('服务重启后依次预加载全部已安装模型：' + names + '。实际常驻数量仍受常驻上限与内存守卫约束。') + '">全部已安装 <b>' + installed.length + '</b> 个，受上限与守卫约束</div></div>';
  }
  if (mode === 'none') {
    return '<div class="cfg-preload-row">' + segBar +
      '<div class="cfg-hint cfg-preload-inline">启动时不自动加载模型</div></div>';
  }
  const keys = cfgKeys(data);
  if (!keys.length) {
    return '<div class="cfg-preload-row">' + segBar + '<div class="cfg-model-list"><span class="cfg-empty">暂无可用模型</span></div></div>';
  }
  const listHtml = '<div class="cfg-model-list" id="mdPreload">' + keys.map(k => {
    const m = modelByKey(data, k);
    const checked = st.preload_keys.includes(k);
    const disabled = !m || !m.installed;
    const title = modelLabel(data, k) + ' · ' + k + (m && m.desc ? '：' + m.desc : '') + (disabled ? '（未安装权重，无法预加载）' : '');
    return '<div class="cfg-model">' +
      '<label class="check-pill ' + (checked ? 'on' : '') + (disabled ? ' wl-disabled' : '') + '" data-preload="' + esc(k) + '" title="' + esc(title) + '">' +
        '<input type="checkbox" ' + (checked ? 'checked' : '') + '>' +
        '<span>' + esc(modelLabel(data, k)) + '</span></label>' +
      (m && !m.installed ? '<span class="wl-tag">未安装</span>' : '') +
    '</div>';
  }).join('') + '</div>';
  const hint = '<div class="cfg-hint cfg-preload-hint" id="mdPreloadHint"' + (st.preload_keys.length ? ' hidden' : '') + '>未选择模型：保存后视为不预加载</div>';
  return '<div class="cfg-preload-row">' + segBar + '<div class="cfg-preload-pick">' + listHtml + hint + '</div></div>';
}

/** 懒加载开启时，可被按需自动加载的模型（与后端 access.lazy_models 规则一致） */
function lazyLoadableKeys(data) {
  if (!data) return [];
  if (!cfgState(data).lazy_load) return [];
  const rec = {};
  (data.recommendations || []).forEach(r => { rec[r.key] = r; });
  return (data.models || []).filter(m => isLazyLoadable(m, rec)).map(m => m.key);
}

/* 实际可调用：已就绪（实心）+ 懒加载开启时汇总为「按需加载 N 个」（虚线，悬停列出全部） */
function availHtml(available, lazy) {
  const ready = available || [];
  const lazyList = (lazy || []).filter(k => !ready.includes(k));
  const labelTitle = lazyList.length
    ? '已登记且可被本地调用方调用的模型：已加载就绪（实心）+ 懒加载开启时可按需自动加载（虚线）'
    : '已登记且当前已加载就绪、可被本地调用方调用的模型';
  let chips = ready.map(k => '<span class="wl-chip mono" title="已加载就绪，可直接调用">' + esc(k) + '</span>').join('');
  if (lazyList.length) {
    chips += '<span class="wl-chip wl-chip-lazy" title="' + esc('支持懒加载，请求时自动加载后执行：' + lazyList.join(' / ')) + '">按需加载 ' + lazyList.length + ' 个</span>';
  }
  return '<span class="wl-eff-label" title="' + esc(labelTitle) + '">实际可调用</span>' +
    (chips || '<span class="wl-eff-none">无</span>');
}

function renderConfig(data, force = false) {
  const cfg = $('#mdConfig');
  if (!cfg) return;
  const st = cfgState(data);
  // 配置卡存在未保存修改时，模型/硬件状态刷新不得重绘表单（否则会静默丢失用户刚改的开关/数值）；
  // 只同步「当前生效摘要」与只读的可调用状态，等用户保存或点「还原」再整卡重绘。
  if (!force && cfg.dataset.sig && cfgIsDirty()) {
    const savedSmall = $('#mdSavedTip .small');
    if (savedSmall) savedSmall.innerHTML = '当前生效：' + savedSummaryHtml(st);
    const defName = $('#mdDefaultName');
    if (defName) defName.textContent = data.default_model || (data.settings && data.settings.default_model) || '—';
    refreshWhitelistUi(data);
    return;
  }
  const keys = cfgKeys(data);
  const models = data.models || [];
  const idle = st.idle_unload_s;
  const idleDisabled = !st.lazy_load;
  const idleTitle = idleDisabled ? '空闲卸载依赖懒加载：请先开启懒加载' : '0 = 不自动卸载；开启后最小 60 秒，最大 24 小时';
  const available = data.available_models || [];
  const readyCount = available.length;
  const lazyList = lazyLoadableKeys(data);

  const html =
    '<div class="card md-cfg" id="mdCfgCard">' +
      '<div class="md-cfg-head">' +
        '<div class="md-cfg-head-main"><h3 class="card-title">' + icon('settings') + ' 模型服务配置</h3>' +
          '<span class="md-cfg-sub">保存后立即生效</span></div>' +
        '<button class="btn sm" id="mdReloadSettings" title="放弃未保存的修改，恢复为当前生效的配置">' + icon('refresh') + '<span>还原</span></button>' +
      '</div>' +

      '<div class="md-cfg-grid">' +
      '<div class="cfg-func" id="mdFnPreload">' +
        '<div class="cfg-func-head"><span class="cfg-step-no">1</span><span class="cfg-func-title">启动时预加载</span>' +
          '<span class="cfg-func-sub">重启后生效</span></div>' +
        preloadSegHtml(st, data) +
      '</div>' +

      '<div class="cfg-func" id="mdFnRes">' +
        '<div class="cfg-func-head"><span class="cfg-step-no">2</span><span class="cfg-func-title">常驻与资源</span>' +
          '<span class="cfg-func-sub">避免内存 / 显存超限</span></div>' +
        '<div class="cfg-res-grid">' +
          '<div class="cfg-cell">' +
            '<div class="cfg-rowline"><label class="cfg-label" for="mdMaxResident"><span>最大常驻模型</span><span class="cfg-range">1 – 5</span></label>' +
              '<div class="cfg-ctl"><input type="number" id="mdMaxResident" min="1" max="5" step="1" inputmode="numeric" value="' + st.max_resident + '"></div></div>' +
            '<div class="field-hint">超限自动卸载最久未用；独立正向不占名额</div>' +
          '</div>' +
          '<div class="cfg-cell" id="mdIdleCell">' +
            '<div class="cfg-rowline"><label class="cfg-label" for="mdIdle"><span>空闲卸载</span>' +
              '<span class="cfg-range" id="mdIdleBadge" title="' + esc(idleHintText(idle, st.lazy_load)) + '">' + esc(idleBadgeText(idle, st.lazy_load)) + '</span></label>' +
              '<div class="cfg-ctl"><input type="number" id="mdIdle" min="0" max="' + IDLE_RANGE_MAX + '" step="30" inputmode="numeric" value="' + idle + '" title="' + esc(idleTitle) + '" aria-describedby="mdIdleHint"' + (idleDisabled ? ' disabled' : '') + '></div></div>' +
            '<div class="cfg-presets' + (idleDisabled ? ' disabled' : '') + '" id="mdIdlePresets" role="group" aria-label="空闲卸载快捷时间" title="' + esc(idleDisabled ? '空闲卸载依赖懒加载：请先开启懒加载' : '选择空闲多久后自动卸载；0 = 不自动卸载') + '">' + idlePresetsHtml(idle, idleDisabled) + '</div>' +
            '<span class="sr-only" id="mdIdleHint">' + esc(idleHintText(idle, st.lazy_load)) + '</span>' +
          '</div>' +
          '<div class="cfg-cell">' +
            '<div class="cfg-rowline"><div class="cfg-label"><span>严格内存守卫</span></div>' +
              '<div class="cfg-ctl">' +
                '<label class="cfg-switch-row" title="开启时按裸峰值 + 安全余量严格校验；关闭仍会硬拦超出裸峰值的加载">' +
                  '<input type="checkbox" id="mdGuard" ' + (st.memory_guard ? 'checked' : '') + '>' +
                  '<span class="track"></span><span class="cfg-switch-state">' + (st.memory_guard ? '严格' : '宽松') + '</span>' +
                '</label>' +
              '</div></div>' +
            '<div class="field-hint">开启按裸峰值 + 余量严格预判；关闭仍硬拦超峰值</div>' +
          '</div>' +
        '</div>' +
      '</div>' +

      '<div class="cfg-func" id="mdFnPolicy">' +
        '<div class="cfg-func-head"><span class="cfg-step-no">3</span><span class="cfg-func-title">调用策略</span>' +
          '<span class="cfg-func-sub">选模型与按需加载</span></div>' +
        '<div class="cfg-policy-grid">' +
          '<div class="cfg-cell">' +
            '<div class="cfg-label"><span>模型选择</span></div>' +
            '<label class="cfg-switch-row" title="开启后调用方可用 model 参数在可用模型间切换；关闭后只能使用默认模型">' +
              '<input type="checkbox" id="mdAllowSwitch" ' + (st.allow_model_switch ? 'checked' : '') + '>' +
              '<span class="track"></span><span>允许按 <code>model</code> 切换</span>' +
              '<span class="cfg-switch-state">' + (st.allow_model_switch ? '允许' : '仅默认') + '</span>' +
            '</label>' +
            '<div class="field-hint">可按 <code>model</code> 切换（<span id="mdSwitchLazyTip">' + (st.lazy_load ? '含懒加载模型' : '仅已加载模型') + '</span>）；关闭后仅用默认 <b class="mono" id="mdDefaultName">' +
              esc(data.default_model || data.settings && data.settings.default_model || '—') + '</b></div>' +
          '</div>' +
          '<div class="cfg-cell">' +
            '<div class="cfg-label"><span>未加载模型</span></div>' +
            '<label class="cfg-switch-row" title="开启后：请求未启动但已安装且硬件可运行的模型时，入队后自动加载再执行；关闭后请求未加载模型直接报错">' +
              '<input type="checkbox" id="mdLazy" ' + (st.lazy_load ? 'checked' : '') + '>' +
              '<span class="track"></span><span>懒加载：请求时自动加载</span>' +
              '<span class="cfg-switch-state">' + (st.lazy_load ? '自动加载' : '直接报错') + '</span>' +
            '</label>' +
            '<div class="field-hint" id="mdLazyHint">' + lazyHintText(st.lazy_load, idle) + '</div>' +
          '</div>' +
        '</div>' +
      '</div>' +

      '<div class="cfg-func" id="mdFnLocal">' +
        '<div class="cfg-func-head"><span class="cfg-step-no">4</span><span class="cfg-func-title">当前可调用模型</span>' +
          '<span class="cfg-func-count' + (readyCount ? '' : ' empty') + '" id="mdReadyCount">' + (readyCount ? '已就绪 ' + readyCount + ' 个' : '暂无已就绪') + '</span></div>' +
        '<div class="wl-status ' + (readyCount ? 'set' : 'empty') + '" id="mdLocalSummary">' +
          '<div class="wl-status-eff" id="mdAvail">' + availHtml(available, lazyList) + '</div>' +
        '</div>' +
        '<div class="cfg-hint" id="mdLocalHint">' + localHintText() + '</div>' +
      '</div>' +
      '</div>' +

      '<div class="cfg-foot">' +
        '<div class="cfg-foot-info" id="mdSavedTip">' +
          '<span class="md-saved-dot"></span><span class="small muted">当前生效：' + savedSummaryHtml(st) + '</span>' +
        '</div>' +
        '<div class="cfg-foot-info cfg-foot-dirty" id="mdDirtyTip">有未保存的修改，点击「保存配置」后生效</div>' +
        '<div class="btn-row"><button class="btn primary" id="mdSave" disabled>' + icon('check') + '<span>保存配置</span></button></div>' +
      '</div>' +
    '</div>';
  const sig = hashStr(html);
  if (!force && cfg.dataset.sig === sig) return;
  const active = document.activeElement;
  if (!force && active && active !== document.body && cfg.contains(active)) return;
  cfg.innerHTML = html;
  cfg.dataset.sig = sig;
  bindCfgSticky();
  refreshWhitelistUi(data);
  syncConfigDirty();
}

function savedSummaryHtml(st) {
  const preload = st.preload_all ? '全部已安装' : (st.preload_none ? '不预加载' : (st.preload_keys.length ? st.preload_keys.join('、') : '不预加载'));
  return '预加载 <b>' + esc(preload) + '</b> · 常驻 <b>' + st.max_resident + '</b> · 空闲 <b>' + esc(st.idle_unload_s ? idleDurationText(st.idle_unload_s) : '不自动卸载') + '</b> · 守卫 <b>' + (st.memory_guard ? '严格' : '宽松') + '</b> · 切换 <b>' + (st.allow_model_switch ? '允许' : '仅默认') + '</b> · 懒加载 <b>' + (st.lazy_load ? '开' : '关') + '</b>';
}

/* 保存条仅在配置卡处于视口内时吸底（见 admin.css .md-cfg.in-view .cfg-foot） */
let _cfgObserver = null;
function bindCfgSticky() {
  const card = $('#mdCfgCard');
  if (!card) return;
  if (_cfgObserver) { try { _cfgObserver.disconnect(); } catch (e) {} _cfgObserver = null; }
  if (typeof IntersectionObserver !== 'function') { card.classList.add('in-view'); return; }
  _cfgObserver = new IntersectionObserver(entries => {
    entries.forEach(en => card.classList.toggle('in-view', en.isIntersecting));
  }, { threshold: 0 });
  _cfgObserver.observe(card);
}

/* 收集当前表单 → 与已保存值比较（用于「保存配置」按钮的启用与改动提示）
 * 默认模型不在本卡内编辑（由模型列表行内「设为默认」承担），因此不进入 draft/payload */
function readConfigDraft() {
  const modeBtn = $('#mdCfgCard [data-preload-mode].active');
  const mode = modeBtn ? modeBtn.getAttribute('data-preload-mode') : 'pick';
  let preload;
  if (mode === 'all') preload = ['all'];
  else if (mode === 'none') preload = ['none'];
  else {
    preload = $$('#mdPreload .check-pill input:checked').map(i => i.closest('.check-pill').getAttribute('data-preload'));
    // 指定模型但一个都没勾：提交 none（语义同为不预加载），避免传空数组回退到后端默认
    if (!preload.length) preload = ['none'];
  }
  const lazyEl = $('#mdLazy');
  const idleEl = $('#mdIdle');
  let lazyOn = !!(lazyEl && lazyEl.checked);
  let idleVal = Math.max(0, Math.min(IDLE_RANGE_MAX, Math.floor(num(idleEl && idleEl.value) || 0)));
  if (idleVal > 0 && idleVal < IDLE_RANGE_MIN) idleVal = IDLE_RANGE_MIN;
  if (idleVal > 0) lazyOn = true;
  if (!lazyOn) idleVal = 0;
  return {
    preload_models: preload,
    lazy_load: lazyOn,
    max_resident: Math.max(1, Math.min(5, num($('#mdMaxResident') && $('#mdMaxResident').value) || 3)),
    idle_unload_s: idleVal,
    memory_guard: !!($('#mdGuard') && $('#mdGuard').checked),
    allow_model_switch: !!($('#mdAllowSwitch') && $('#mdAllowSwitch').checked)
  };
}

function setPillChecked(pill, on) {
  if (!pill) return;
  const cb = pill.querySelector('input');
  if (cb) cb.checked = on;
  pill.classList.toggle('on', on);
}

/* 可调用模型状态（只读）：由已加载 + 懒加载决定，不再有独立白名单 */
function refreshWhitelistUi(data) {
  data = data || state.data.models;
  const card = $('#mdCfgCard');
  if (!card || !data) return;
  const available = data.available_models || [];
  const lazyList = lazyLoadableKeys(data);
  const sum = $('#mdLocalSummary');
  if (sum) {
    const readyCount = available.length;
    sum.classList.toggle('set', readyCount > 0);
    sum.classList.toggle('empty', readyCount === 0);
    sum.innerHTML = '<div class="wl-status-eff" id="mdAvail">' + availHtml(available, lazyList) + '</div>';
    const countEl = $('#mdReadyCount');
    if (countEl) {
      countEl.textContent = readyCount ? '已就绪 ' + readyCount + ' 个' : '暂无已就绪';
      countEl.classList.toggle('empty', readyCount === 0);
    }
  }
  const hint = $('#mdLocalHint');
  if (hint) {
    hint.innerHTML = localHintText();
  }
}

/* ---------- 配置改动检测：有改动才提示并启用保存 ---------- */
function cfgIsDirty() {
  const data = state.data.models;
  if (!data) return false;
  const saved = cfgState(data);
  const draft = readConfigDraft();
  const savedNorm = {
    preload_models: saved.raw_preload.length ? saved.raw_preload : ['none'],
    lazy_load: saved.lazy_load,
    max_resident: saved.max_resident,
    idle_unload_s: saved.lazy_load ? saved.idle_unload_s : 0,
    memory_guard: saved.memory_guard,
    allow_model_switch: saved.allow_model_switch
  };
  return JSON.stringify(savedNorm) !== JSON.stringify(draft);
}

function syncConfigDirty() {
  const card = $('#mdCfgCard');
  if (!card) return;
  const dirty = cfgIsDirty();
  card.classList.toggle('dirty', dirty);
  const saveBtn = $('#mdSave');
  if (saveBtn) saveBtn.disabled = !dirty;
  const tip = $('#mdDirtyTip');
  if (tip) tip.textContent = dirty ? '有未保存的修改，点击「保存配置」后生效' : '';
}

/* ---------- 顶部安装引导条：把“下载 / 导入权重”统一指向「安装模型」页，并提示未安装数量 ---------- */
function syncInstallBar(data) {
  const models = (data.models || []);
  const missing = models.filter(m => !m.installed);
  const bar = $('#mdInstallBar');
  if (bar) {
    const sub = $('#mdInstallSub');
    if (sub) {
      const text = !models.length
        ? '前往「安装模型」下载或导入权重'
        : (missing.length
          ? missing.length + ' / ' + models.length + ' 个模型未安装权重（' + missing.map(m => m.key).join('、') + '）'
          : '全部 ' + models.length + ' 个模型权重已安装');
      if (sub.textContent !== text) sub.textContent = text;
      sub.title = text;
    }
    bar.classList.toggle('install-bar-missing', missing.length > 0);
  }
  // 同步侧栏「安装模型」未安装角标（让未安装数量在任何页面都一目了然）
  const badge = $('#navInstallBadge');
  if (badge && models.length) {
    if (missing.length > 0) {
      badge.textContent = String(missing.length);
      badge.classList.add('on');
      badge.title = '还有 ' + missing.length + ' 个模型权重未安装';
    } else {
      badge.textContent = '';
      badge.classList.remove('on');
      badge.title = '';
    }
  }
}

/* 表格标题右侧摘要：已就绪 / 加载中 / 失败 / 未安装 */
function syncTableSummary(data) {
  const el = $('#mdTblSummary');
  if (!el) return;
  const ms = data.models || [];
  const ready = ms.filter(m => m.state === 'ready').length;
  const loading = ms.filter(m => m.state === 'loading').length;
  const failed = ms.filter(m => m.state === 'failed').length;
  const missing = ms.filter(m => !m.installed).length;
  const parts = ['<span class="md-sum"><b>' + ready + '</b> 就绪</span>'];
  if (loading) parts.push('<span class="md-sum blue"><b>' + loading + '</b> 加载中</span>');
  if (failed) parts.push('<span class="md-sum red"><b>' + failed + '</b> 失败</span>');
  if (missing) parts.push('<span class="md-sum orange"><b>' + missing + '</b> 未安装</span>');
  const html = parts.join('<span class="md-sum-sep">·</span>');
  if (el.innerHTML !== html) el.innerHTML = html;
}

export function paint(data) {
  if (!$('#mdRoot')) {
    $('#content').innerHTML =
      '<div id="mdRoot" class="md-root">' +
        '<div id="mdHardware"></div>' +
        '<div class="card md-models" id="mdModelsCard">' +
          '<div class="md-models-head">' +
            '<div class="md-models-head-left"><h3 class="card-title">' + icon('models') + ' 模型列表</h3>' +
              '<span class="md-summary" id="mdTblSummary"></span></div>' +
          '</div>' +
          '<div id="mdTbl"></div>' +
          '<div id="mdInstallBar" class="md-install-foot">' +
            '<div class="md-install-main">' + icon('download') + '<span id="mdInstallSub"></span></div>' +
            '<button class="btn sm" data-nav="install">前往安装模型 ' + icon('arrow') + '</button>' +
          '</div>' +
        '</div>' +
        '<div id="mdConfig"></div>' +
      '</div>';
    bindEvents();
  }
  paintZone('#mdHardware', heroHtml(data));
  renderTable(data);
  renderConfig(data, false);
  syncInstallBar(data);
  syncTableSummary(data);
  refreshWhitelistUi(data);
  syncConfigDirty();
}

/* 空闲卸载提示 / 徽标 / 快捷预设同步（不读写懒加载开关，只按当前控件值刷新展示） */
function updateIdleUi() {
  const lazyEl = $('#mdLazy');
  const idleEl = $('#mdIdle');
  if (!lazyEl || !idleEl) return;
  const lazyOn = !!lazyEl.checked;
  const idleVal = Math.max(0, Math.min(IDLE_RANGE_MAX, Math.floor(num(idleEl.value) || 0)));
  const invalid = idleVal > 0 && idleVal < IDLE_RANGE_MIN;
  const badge = $('#mdIdleBadge');
  if (badge) {
    badge.textContent = idleBadgeText(idleVal, lazyOn);
    badge.classList.toggle('warn', invalid);
    badge.title = idleHintText(idleVal, lazyOn);
  }
  idleEl.classList.toggle('cfg-invalid', invalid);
  idleEl.title = lazyOn ? idleHintText(idleVal, lazyOn) : '空闲卸载依赖懒加载：请先开启懒加载';
  const idleHint = $('#mdIdleHint');
  if (idleHint) {
    idleHint.textContent = idleHintText(idleVal, lazyOn);
    idleHint.classList.toggle('warn', invalid);
  }
  const presetWrap = $('#mdIdlePresets');
  if (presetWrap) {
    presetWrap.classList.toggle('disabled', !lazyOn);
    presetWrap.title = lazyOn ? '选择空闲多久后自动卸载；0 = 不自动卸载' : '空闲卸载依赖懒加载：请先开启懒加载';
  }
  const lazyHint = $('#mdLazyHint');
  if (lazyHint) lazyHint.textContent = lazyHintText(lazyOn, idleVal);
  const swTip = $('#mdSwitchLazyTip');
  if (swTip) swTip.textContent = lazyOn ? '含懒加载模型' : '仅已加载模型';
  const localHint = $('#mdLocalHint');
  if (localHint) localHint.innerHTML = localHintText();
  $$('#mdIdlePresets .cfg-preset').forEach(btn => {
    const on = !invalid && Number(btn.getAttribute('data-idle-preset')) === idleVal;
    btn.classList.toggle('on', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    btn.disabled = !lazyOn;
  });
}

/* 空闲卸载 / 懒加载强绑定：统一刷新联动控件（状态字、提示与禁用态） */
function syncLazyIdleUi() {
  const lazyEl = $('#mdLazy');
  const idleEl = $('#mdIdle');
  if (!lazyEl || !idleEl) return;
  const lazyOn = !!lazyEl.checked;
  if (!lazyOn) {
    // 懒加载关闭 → 空闲卸载归 0 并禁用（空闲卸载依赖懒加载）
    idleEl.value = '0';
    idleEl.disabled = true;
    idleEl.title = '空闲卸载依赖懒加载：请先开启懒加载';
  } else {
    idleEl.disabled = false;
    idleEl.title = '0 = 不自动卸载；开启后最小 60 秒，最大 24 小时';
  }
  const lazyRow = lazyEl.closest('.cfg-switch-row');
  const lazyState = lazyRow && lazyRow.querySelector('.cfg-switch-state');
  if (lazyState) lazyState.textContent = lazyOn ? '自动加载' : '直接报错';
  updateIdleUi();
}

function bindEvents() {
  const root = $('#mdRoot');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', async e => {
    /* ---- 空闲卸载快捷预设：一键填入 0 / 5 分钟 / 15 分钟 / 1 小时 ---- */
    const idlePreset = e.target.closest('[data-idle-preset]');
    if (idlePreset) {
      if (idlePreset.disabled) return;
      const idleEl = $('#mdIdle');
      if (!idleEl || idleEl.disabled) return;
      idleEl.value = idlePreset.getAttribute('data-idle-preset') || '0';
      updateIdleUi();
      syncConfigDirty();
      return;
    }
    /* ---- 顶部推荐条：点击定位并高亮对应模型行 ---- */
    const recJump = e.target.closest('[data-rec-jump]');
    if (recJump) {
      const key = recJump.getAttribute('data-rec-jump') || '';
      const rows = $$('#mdTbl tr[data-live-key]');
      const row = rows.find(r => r.getAttribute('data-live-key') === key);
      if (row) {
        if (row.scrollIntoView) row.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
        $$('#mdTbl tr.md-row-flash').forEach(r => r.classList.remove('md-row-flash'));
        void row.offsetWidth;
        row.classList.add('md-row-flash');
        clearTimeout(_flashTimer);
        _flashTimer = setTimeout(() => row.classList.remove('md-row-flash'), 1500);
      }
      return;
    }
    /* ---- 模型服务配置 ---- */
    const modeBtn = e.target.closest('[data-preload-mode]');
    if (modeBtn) {
      const val = modeBtn.getAttribute('data-preload-mode');
      const data = state.data.models || {};
      const prev = readConfigDraft();
      // 先用当前勾选状态构造新 state 重绘预加载区；切换模式不应丢失已选模型（切到 pick 时尽量保留）
      const st = cfgState(data);
      if (val === 'all') { st.preload_all = true; st.preload_none = false; st.preload_keys = []; }
      else if (val === 'none') { st.preload_all = false; st.preload_none = true; st.preload_keys = []; }
      else {
        st.preload_all = false; st.preload_none = false;
        st.preload_keys = prev.preload_models.filter(k => k !== 'all' && k !== 'none');
        if (!st.preload_keys.length) {
          // 从「全部已安装 / 不预加载」切回「指定模型」：默认勾选当前默认模型（若已安装）
          const def = data.default_model || data.settings && data.settings.default_model;
          if (def && modelByKey(data, def)) st.preload_keys = [def];
        }
      }
      const fn = $('#mdFnPreload');
      if (fn) {
        const head = fn.querySelector('.cfg-func-head').outerHTML;
        fn.innerHTML = head + preloadSegHtml(st, data);
      }
      syncConfigDirty();
      return;
    }
    const pill = e.target.closest('[data-preload]');
    if (pill) {
      e.preventDefault();
      if (pill.classList.contains('wl-disabled')) { toast('该模型尚未安装权重，无法预加载', 'warn'); return; }
      setPillChecked(pill, !pill.querySelector('input').checked);
      const hint = $('#mdPreloadHint');
      if (hint) hint.hidden = !!$$('#mdPreload .check-pill input:checked').length;
      syncConfigDirty();
      return;
    }
    if (e.target.closest('#mdReloadSettings')) {
      state.sig.models = '';
      const ae0 = document.activeElement;
      if (ae0 && ae0 !== document.body) ae0.blur();
      renderConfig(state.data.models || {}, true);
      refreshWhitelistUi();
      syncConfigDirty();
      toast('已还原为当前生效配置', 'ok');
      return;
    }
    if (e.target.closest('#mdSave')) {
      if (!cfgIsDirty()) { toast('配置没有变化', ''); return; }
      const payload = readConfigDraft();
      try {
        await api('/admin/api/settings', { method: 'PUT', body: payload });
        // 用保存成功的值更新本地基线，再由 loadPage() 拉取后端真实状态覆盖。
        // 否则后端把 ['none'] 归一成 [] 后静默刷新签名不变、不重绘，draft(none) 与 saved(空→none) 永远不一致，保存条收不起来。
        const cur = state.data.models || {};
        cur.settings = Object.assign({}, cur.settings || {}, {
          preload_models: payload.preload_models,
          lazy_load: payload.lazy_load,
          max_resident: payload.max_resident,
          idle_unload_s: payload.idle_unload_s,
          memory_guard: payload.memory_guard,
          allow_model_switch: payload.allow_model_switch
        });
        state.sig.models = '';
        toast('配置已保存', 'ok');
        // 点击保存后焦点仍落在 #mdSave 上，renderConfig 会因「焦点在卡内」跳过重绘，导致「当前生效」摘要不更新
        const ae = document.activeElement;
        if (ae && ae !== document.body && $('#mdCfgCard') && $('#mdCfgCard').contains(ae)) ae.blur();
        await loadPage();
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    /* ---- 模型表行内操作 ---- */
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.getAttribute('data-act'), key = btn.getAttribute('data-key');
    if (state.modelBusy[key]) return;
    state.modelBusy[key] = act;
    renderTable(state.data.models || { models: [] });
    try {
      const url = '/admin/api/models/' + encodeURIComponent(key);
      let msg = '';
      if (act === 'load') {
        const out = await api(url + '/load', { method: 'POST', body: {} });
        const evicted = (out && out.evicted) || [];
        msg = '已开始加载 ' + key + (evicted.length ? '；已自动卸载 ' + evicted.join('、') : '');
      } else if (act === 'unload') {
        await api(url + '/unload', { method: 'POST' }); msg = '已卸载 ' + key;
      } else if (act === 'default') {
        await api(url + '/default', { method: 'POST' }); msg = '默认模型已设为 ' + key;
      } else if (act === 'reset') {
        await api(url + '/reset', { method: 'POST' }); msg = '已重置 ' + key;
      }
      toast(msg, 'ok');
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
    finally {
      delete state.modelBusy[key];
      if (state.page === 'models' && state.data.models) renderTable(state.data.models);
      refreshWhitelistUi();
      syncConfigDirty();
    }
  });
  // 表单输入/切换：实时更新改动提示与控件联动（空闲卸载 > 0 必须开懒加载；关懒加载把空闲卸载归 0）
  root.addEventListener('input', e => {
    if (e.target && e.target.id === 'mdIdle') {
      const v = Math.max(0, Math.min(IDLE_RANGE_MAX, Math.floor(num(e.target.value) || 0)));
      const lazyEl = $('#mdLazy');
      if (v > 0 && lazyEl && !lazyEl.checked) {
        // 输入了正数空闲卸载秒数 → 自动开启懒加载并刷新状态
        lazyEl.checked = true;
        syncLazyIdleUi();
        refreshWhitelistUi();
      } else {
        updateIdleUi();
      }
    }
    if (e.target && e.target.closest && e.target.closest('#mdCfgCard')) syncConfigDirty();
  });
  root.addEventListener('change', e => {
    const el = e.target;
    if (el && el.closest && el.closest('#mdCfgCard')) {
      if (el.id === 'mdGuard' || el.id === 'mdLazy' || el.id === 'mdAllowSwitch') {
        const row = el.closest('.cfg-switch-row');
        const stateEl = row && row.querySelector('.cfg-switch-state');
        if (stateEl) {
          if (el.id === 'mdGuard') stateEl.textContent = el.checked ? '严格' : '宽松';
          else if (el.id === 'mdLazy') stateEl.textContent = el.checked ? '自动加载' : '直接报错';
          else stateEl.textContent = el.checked ? '允许' : '仅默认';
        }
      }
      if (el.id === 'mdIdle') {
        // 失焦/提交时归一：0 = 不自动卸载；非 0 最小 60 秒；超出上限夹到 24 小时
        let v = Math.max(0, Math.min(IDLE_RANGE_MAX, Math.floor(num(el.value) || 0)));
        if (v > 0 && v < IDLE_RANGE_MIN) {
          v = IDLE_RANGE_MIN;
          toast('空闲卸载开启后最小 60 秒（0 = 不自动卸载）', 'warn');
        }
        el.value = String(v);
        updateIdleUi();
      }
      if (el.id === 'mdLazy') {
        const idleEl = $('#mdIdle');
        if (idleEl && !el.checked) idleEl.value = '0';
        syncLazyIdleUi();
        refreshWhitelistUi();
      }
      syncConfigDirty();
    }
  });
  // 初始同步联动控件（懒加载关闭时空闲卸载禁用并归 0）
  syncLazyIdleUi();
}
