/* 算力共享：实时状态总览 + 交互式资源与配置面板 */
import { $, esc, num, hashStr, fmtAgo, toast, icon, confirmDialog } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, loadPage, refreshCloudStatus } from '../core/state.js';
import { PROVIDER_STATUS, jobPill, cloudLineHtml } from '../core/ui.js';

const MAX_CONCURRENCY = 2;
const MAX_QUEUE = 8;

/* 配置草稿：静默刷新期间保留用户未保存的修改，保存 / 重置 / 刷新后与服务端对齐 */
const draft = { enabled: false, idleOnly: false, max: 1, queue: 0, dirty: false, base: null };
let saving = false;

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const queueHint = v => (v > 0
  ? '并发满时最多暂存 ' + v + ' 个任务，本地任务仍优先'
  : '并发满时直接让给其他设备，不暂存任务');
const shortText = (s, re) => String(s || '').replace(re, '').trim();

function serverForm(data) {
  const busy = data.busy || {};
  const queue = busy.max_queue !== undefined ? busy.max_queue : data.max_queue;
  return {
    enabled: !!data.enabled,
    idleOnly: !!data.idle_only,
    max: clamp(num(data.max_concurrency) || 1, 1, MAX_CONCURRENCY),
    queue: clamp(num(queue), 0, MAX_QUEUE),
  };
}

function syncDraft(data) {
  const base = serverForm(data);
  draft.base = base;
  const differs = draft.enabled !== base.enabled || draft.idleOnly !== base.idleOnly || draft.max !== base.max || draft.queue !== base.queue;
  if (!draft.dirty || !differs) {
    draft.enabled = base.enabled;
    draft.idleOnly = base.idleOnly;
    draft.max = base.max;
    draft.queue = base.queue;
    draft.dirty = false;
  }
}

function recalcDirty() {
  const b = draft.base;
  draft.dirty = !!b && (draft.enabled !== b.enabled || draft.idleOnly !== b.idleOnly || draft.max !== b.max || draft.queue !== b.queue);
}

function refreshDraftDom(root) {
  if (!root) return;
  root.classList.toggle('is-dirty', draft.dirty);
  const enabledEl = $('#pvEnabled', root);
  if (enabledEl) enabledEl.checked = draft.enabled;
  const idleEl = $('#pvIdleOnly', root);
  if (idleEl) idleEl.checked = draft.idleOnly;
  const master = root.querySelector('.pv-master');
  if (master) master.classList.toggle('is-on', draft.enabled);
  const enabledHint = root.querySelector('[data-pv-enabled-hint]');
  if (enabledHint) enabledHint.textContent = draft.enabled ? '凭证自动签发，无需手动填写' : '已关闭：不再领取社区任务';
  const dirtyPill = root.querySelector('[data-pv-dirty]');
  if (dirtyPill) dirtyPill.hidden = !draft.dirty;
  const resetBtn = $('#pvReset', root);
  if (resetBtn) resetBtn.disabled = !draft.dirty;
  root.querySelectorAll('[data-pv-pick="max"]').forEach(btn => {
    const on = num(btn.dataset.pvVal) === draft.max;
    btn.classList.toggle('on', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  const maxHint = root.querySelector('[data-pv-max-hint]');
  if (maxHint) maxHint.textContent = '最多同时执行 ' + draft.max + ' 个社区任务';
  const queueVal = root.querySelector('[data-pv-queue-val]');
  if (queueVal) queueVal.textContent = String(draft.queue);
  const queueHintEl = root.querySelector('[data-pv-queue-hint]');
  if (queueHintEl) queueHintEl.textContent = queueHint(draft.queue);
  const dec = root.querySelector('[data-pv-queue="-1"]');
  if (dec) dec.disabled = draft.queue <= 0;
  const inc = root.querySelector('[data-pv-queue="1"]');
  if (inc) inc.disabled = draft.queue >= MAX_QUEUE;
  root.querySelectorAll('[data-pv-slot]').forEach(btn => {
    const on = num(btn.dataset.pvSlot) <= draft.queue;
    btn.classList.toggle('on', on);
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
}

// 历史日志/状态里可能残留地址，渲染前统一兜底折叠（后端新数据已脱敏）
function cleanMsg(text) {
  return String(text == null ? '' : text)
    .replace(/https?:\/\/[^\s，。；;）)，、"']+/g, '后台服务')
    .replace(/\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b/g, '后台服务')
    .replace(/后台服务后台服务/g, '后台服务');
}

export async function load() {
  // 每次进入/刷新都同步一次云端状态，确保账号、设备硬件、配额与实时一致
  await refreshCloudStatus();
  const data = await api('/admin/api/provider');
  if (state.page !== 'provider') return;
  state.data.provider = data;
  renderIfChanged('provider', data);
}

export async function silent() {
  const data = await api('/admin/api/provider');
  return state.page === 'provider' ? data : null;
}

function resourceRows(data, dev, loggedIn) {
  const hw = (dev && dev.hardware) || null;
  const row = (ico, k, value, sub, meterPct) =>
    '<div class="pv-res-row">' +
      '<span class="pv-res-ico">' + icon(ico) + '</span>' +
      '<span class="pv-res-k">' + k + '</span>' +
      '<div class="pv-res-main"><b>' + value + '</b><span>' + sub + '</span></div>' +
      (meterPct === undefined ? '' : '<div class="pv-res-meter"><span class="pv-res-pct">' + meterPct + '%</span>' +
        '<div class="pv-mini-bar' + (meterPct >= 85 ? ' warn' : '') + '"><span style="width:' + meterPct + '%"></span></div></div>') +
    '</div>';
  if (hw && (hw.gpu || hw.cpu_model || hw.ram_total_gb || hw.vram_total_gb)) {
    const vramTotal = num(hw.vram_total_gb);
    const vramFree = num(hw.vram_free_gb);
    const vramKnown = vramTotal > 0 && hw.vram_free_gb != null;
    const vramUsed = vramKnown ? Math.max(0, vramTotal - vramFree) : 0;
    const vramPct = vramKnown ? clamp(Math.round(vramUsed / vramTotal * 100), 0, 100) : 0;
    const ramTotal = num(hw.ram_total_gb);
    const ramAvail = num(hw.ram_available_gb);
    const ramKnown = ramTotal > 0 && hw.ram_available_gb != null;
    const ramUsed = ramKnown ? Math.max(0, ramTotal - ramAvail) : 0;
    const ramPct = ramKnown ? clamp(Math.round(ramUsed / ramTotal * 100), 0, 100) : 0;
    const gpuName = shortText(hw.gpu, /^(?:NVIDIA\s+)?(?:GeForce\s+)?/i) || '—';
    const cpuName = shortText(hw.cpu_model, /^\d+(?:st|nd|rd|th)\s+Gen\s+Intel\(R\)\s+Core\(TM\)\s+/i) || '—';
    return [
      row('gpu', '显卡', esc(gpuName), esc(hw.gpu || '显卡未上报')),
      row('cpu', '处理器', esc(cpuName), hw.cpu_model ? esc(hw.cpu_model) + (hw.cpu_cores ? ' · ' + num(hw.cpu_cores) + ' 核' : '') : '处理器未上报'),
      row('gpu', '显存',
        vramKnown ? vramUsed.toFixed(1) + ' / ' + vramTotal.toFixed(0) + ' GB' : (vramTotal ? vramTotal.toFixed(0) + ' GB' : '—'),
        vramKnown ? '可用 ' + vramFree.toFixed(1) + ' GB' : '显存数据未上报',
        vramKnown ? vramPct : undefined),
      row('mem', '内存',
        ramKnown ? ramUsed.toFixed(1) + ' / ' + ramTotal.toFixed(1) + ' GB' : (ramTotal ? ramTotal.toFixed(1) + ' GB' : '—'),
        ramKnown ? '可用 ' + ramAvail.toFixed(1) + ' GB' : '内存数据未上报',
        ramKnown ? ramPct : undefined),
    ].join('');
  }
  // 未登录云端 / 没有设备硬件时：用共享模型与任务数据填充资源卡
  const running = data.running_models || [];
  const reg = data.registered_models || data.models || [];
  const lazyEnabled = data.lazy_load_enabled !== undefined ? !!data.lazy_load_enabled : !!(state.data.models || {}).lazy_load;
  const lazyModels = data.lazy_load_models || [];
  return [
    row('models', '运行中', esc(running.length ? running.join(' / ') : '无'), running.length ? '正在向社区提供算力' : '当前没有运行中的共享模型'),
    row('provider', '已注册', esc(reg.length ? reg.join(' / ') : '无'), reg.length ? '共 ' + reg.length + ' 个共享模型' : '尚未注册共享模型'),
    row('info', '懒加载', esc(lazyEnabled ? (lazyModels.length ? lazyModels.join(' / ') : '已开启') : '已关闭'), lazyEnabled ? '可按需接单' : '仅运行中模型接单'),
    row('cloud', '账号', loggedIn ? '已登录' : '未登录', loggedIn ? '贡献计入积分' : '匿名共享，不计积分'),
  ].join('');
}

export function paint(data) {
  const box = $('#content');
  if (!$('#pvRoot')) { box.innerHTML = '<div id="pvRoot" class="pv-root"></div>'; bindEvents(); }
  const root = $('#pvRoot');
  root.classList.add('pv-root');

  syncDraft(data);
  const st = PROVIDER_STATUS[data.status] || { label: data.status || '未知', cls: '' };
  const today = data.community_today || {};
  const recent = data.recent || [];
  const activeList = data.active || [];
  const enabled = !!data.enabled;
  const stats = data.stats || {};

  const banner = data.last_error
    ? '<div class="banner warn">' + esc(cleanMsg(data.message || data.last_error)) + '</div>'
    : (data.status === 'unauthorized' ? '<div class="banner err">节点凭证已失效，正在自动重签；可点「重新绑定本机节点」立即修复。</div>' : '');

  const cloud = state.cloud || {};
  const loggedIn = !!cloud.logged_in;
  const devices = cloud.my_devices || [];
  const dev = devices.find(d => d.name === data.node_name) || devices.find(d => d.online) || devices[0] || null;
  const boundMode = cloud.provider_bound_mode || 'none';
  const hasNode = !!(data.provider_bound || data.token_set || loggedIn);
  // 节点凭证自动签发：未登录匿名不计积分，登录后计入账号积分
  const nodeStateText = !loggedIn
    ? (boundMode === 'anonymous' ? '匿名共享中，不计积分；登录后可计入积分。' : '开启后自动签发匿名凭证，不计积分。')
    : (boundMode === 'managed' ? '已绑定当前账号，贡献计入积分。'
      : (boundMode === 'legacy_manual' ? '旧版手动令牌，重新登录后自动替换。' : '开启后自动绑定当前账号并计入积分。'));
  const nodeStatePill = !loggedIn
    ? (boundMode === 'anonymous' ? '<span class="pill">匿名算力 · 不计积分</span>' : '<span class="pill">匿名算力 · 登录可计积分</span>')
    : (boundMode === 'managed' ? '<span class="pill green">已自动绑定</span>'
      : (boundMode === 'legacy_manual' ? '<span class="pill orange">待重新登录</span>' : '<span class="pill">开启后自动签发</span>'));

  const runningModels = data.running_models || [];
  const lazyModels = data.lazy_load_models || [];
  const lazyEnabled = data.lazy_load_enabled !== undefined ? !!data.lazy_load_enabled : !!(state.data.models || {}).lazy_load;
  const regModels = data.registered_models || data.models || [];

  // ---- 繁忙度 / 负载 ----
  const busy = data.busy || {};
  const busyState = data.busy_state || (busy.busy ? 'busy' : (busy.accepting ? 'open' : 'closed'));
  const busyLabel = busyState === 'open' ? '接单中 · 空闲' : (busyState === 'busy' ? '繁忙' : '不接单');
  const busyPill = busyState === 'open'
    ? '<span class="pill green">接单中 · 空闲</span>'
    : (busyState === 'busy' ? '<span class="pill orange">繁忙</span>' : '<span class="pill">不接单</span>');
  const busyReasonText = busyState === 'busy'
    ? (data.accepting_reason || busy.reason || '暂不接单')
    : (busyState === 'open' ? '本地空闲，正在等待 / 领取社区任务' : '当前未在线或未启用共享算力');
  const util = clamp(num(busy.util_pct), 0, 100);
  const capacity = num(busy.capacity || ((data.max_concurrency || 1) + (busy.max_queue || 0)));
  const effort = num(busy.effort).toFixed(1);

  const heroTitle = enabled ? ((st.label || '—') + ' · ' + (busyState === 'open' ? '接单中' : (busyState === 'busy' ? '繁忙' : '暂停接单'))) : (st.label || '未启用');
  const orbCls = data.online ? (busyState === 'busy' ? 'busy' : 'on') : (['error', 'offline', 'unauthorized'].includes(data.status) ? 'err' : '');

  const kpiBusySub = busyState === 'open' ? '在途 ' + num(busy.community_inflight) + ' / ' + capacity : busyReasonText;
  const kpiTodaySub = '完成 ' + num(today.done) + ' · 失败 ' + num(today.failed);
  const kpiAllSub = '领取 ' + num(stats.claimed) + ' · 失败 ' + num(stats.failed) + ' · 释放 ' + num(stats.released);
  const hbVal = data.last_heartbeat_at ? fmtAgo(data.last_heartbeat_at) : '—';
  const claimVal = data.last_claim_at ? fmtAgo(data.last_claim_at) : '—';

  const heroHtml =
    '<div class="pv-hero">' +
      '<div class="pv-hero-id">' +
        '<div class="pv-orb ' + orbCls + '">' + icon('provider') + '</div>' +
        '<div class="pv-hero-info">' +
          '<div class="pv-hero-top">' +
            '<span class="pv-hero-state">' + esc(heroTitle) + '</span>' +
            '<span class="pill ' + st.cls + '">' + esc(st.label) + '</span>' +
            '<span class="pv-node-tag" title="本机节点"><span class="dot ' + (data.online ? 'green' : '') + '"></span>' + esc(data.node_name || '未命名节点') + '</span>' +
          '</div>' +
          '<div class="pv-hero-sub">' + esc(cleanMsg(data.message || (data.enabled ? '共享算力已启用' : '共享算力未启用'))) + '</div>' +
        '</div>' +
      '</div>' +
      '<div class="pv-kpis">' +
        '<div class="pv-kpi"><span class="pv-kpi-k">繁忙度</span><span class="pv-kpi-v">' + util + '%</span><span class="pv-kpi-s" title="' + esc(kpiBusySub) + '">' + esc(kpiBusySub) + '</span></div>' +
        '<div class="pv-kpi"><span class="pv-kpi-k">今日接单</span><span class="pv-kpi-v">' + num(today.claimed) + '</span><span class="pv-kpi-s" title="' + esc(kpiTodaySub) + '">' + esc(kpiTodaySub) + '</span></div>' +
        '<div class="pv-kpi"><span class="pv-kpi-k">累计完成</span><span class="pv-kpi-v">' + num(stats.done) + '</span><span class="pv-kpi-s" title="' + esc(kpiAllSub) + '">' + esc(kpiAllSub) + '</span></div>' +
        '<div class="pv-kpi"><span class="pv-kpi-k">最近心跳</span><span class="pv-kpi-v">' + esc(hbVal) + '</span><span class="pv-kpi-s" title="最近接单 ' + esc(claimVal) + '">接单 ' + esc(claimVal) + ' · 可接单 ' + (data.accepting ? '是' : '否') + '</span></div>' +
      '</div>' +
    '</div>';

  // ---- 调度与负载 ----
  const queueByModel = busy.queue_by_model || {};
  const qKeys = Object.keys(queueByModel);
  const qRows = qKeys.map(m => {
    const q = queueByModel[m] || {};
    return '<tr><td class="mono small cell-main">' + esc(m) + '</td>' +
      '<td class="num" data-label="本地排队">' + (num(q.local) ? '<span class="pill blue">' + num(q.local) + '</span>' : '<span class="muted">0</span>') + '</td>' +
      '<td class="num" data-label="社区排队">' + (num(q.community) ? '<span class="pill purple">' + num(q.community) + '</span>' : '<span class="muted">0</span>') + '</td>' +
      '<td class="num" data-label="社区执行中">' + (num(q.community_running) ? '<span class="pill">' + num(q.community_running) + '</span>' : '<span class="muted">0</span>') + '</td></tr>';
  }).join('');
  const qHtml = qKeys.length
    ? '<div class="pv-qtbl-wrap"><table class="tbl pv-qtbl resp"><thead><tr><th>模型队列</th><th class="num">本地排队</th><th class="num">社区排队</th><th class="num">社区执行中</th></tr></thead><tbody>' + qRows + '</tbody></table></div>'
    : '';

  const activeRows = activeList.map(j => {
    const prog = j.progress || {};
    const pct = clamp(num(prog.percent), 0, 100);
    const phase = String(prog.phase || '').trim();
    return '<tr><td class="mono small cell-main">' + esc(j.provider_job_id) + '</td>' +
      '<td data-label="类型">' + esc(j.kind || '—') + '</td>' +
      '<td data-label="模型">' + esc(j.model || '—') + '</td>' +
      '<td data-label="状态">' + jobPill(j.status) + '</td>' +
      '<td data-label="进度"><div class="pv-prog"><div class="pv-prog-bar"><span style="width:' + pct + '%"></span></div>' +
      '<span class="pv-prog-txt">' + esc(phase ? phase + ' ' : '') + pct + '%</span></div></td></tr>';
  }).join('');
  const activeHtml = activeList.length
    ? '<div class="pv-sub-head"><span class="pv-sub-title">执行中的社区任务</span><span class="pill blue">' + activeList.length + '</span></div>' +
      '<div class="pv-task-tbl-wrap"><table class="tbl pv-task-tbl resp"><thead><tr><th>后台 Job ID</th><th>类型</th><th>模型</th><th>状态</th><th>进度</th></tr></thead><tbody>' + activeRows + '</tbody></table></div>'
    : (qKeys.length
      ? '<div class="pv-inline-empty">' + icon('check') + '<span>当前没有执行中的社区任务</span></div>'
      : '<div class="pv-inline-empty">' + icon('check') + '<span>当前没有排队或执行中的任务</span></div>');

  const chans = [
    ['blue', '社区执行中', busy.community_running],
    ['purple', '社区排队', busy.community_pending],
    ['', '本地排队', busy.local_pending],
    ['green', '本地执行', busy.local_running],
    [(num(busy.loading_models) ? 'orange' : ''), '加载中模型', busy.loading_models],
  ].map(c => '<div class="pv-chan"><span class="pv-chan-dot ' + c[0] + '"></span><span class="pv-chan-k">' + c[1] + '</span><b class="pv-chan-v">' + num(c[2]) + '</b></div>').join('');

  const loadHtml =
    '<div class="card pv-card pv-load">' +
      '<div class="pv-card-head">' +
        '<h3 class="pv-card-title">' + icon('usage') + '调度与负载</h3>' +
        '<div class="pv-card-head-right">' + busyPill +
          '<span class="pv-effort" title="动态压力 = 社区在途 + 0.5 × 本地在途">动态压力 <b>' + effort + '</b></span>' +
        '</div>' +
      '</div>' +
      '<div class="pv-util-row"><span class="pv-util-reason">' + esc(busyReasonText) + '</span>' +
        '<span class="pv-util-side">在途 <b>' + num(busy.community_inflight) + ' / ' + capacity + '</b></span>' +
      '</div>' +
      '<div class="pv-load-track" role="progressbar" aria-label="繁忙度" aria-valuemin="0" aria-valuemax="100" aria-valuenow="' + util + '">' +
        '<div class="pv-load-fill' + (busy.busy ? ' busy' : '') + '" style="width:' + util + '%"></div>' +
      '</div>' +
      '<div class="pv-chans">' + chans + '</div>' +
      '<div class="pv-chan-meta">' +
        '<span>容量 <b>' + num(busy.max_concurrency || data.max_concurrency || 1) + '</b> 并发 + <b>' + num(busy.max_queue) + '</b> 缓冲</span>' +
        '<span>本地优先 <b>' + (data.idle_only ? '开启' : '关闭') + '</b></span>' +
      '</div>' +
      qHtml + activeHtml +
    '</div>';

  // ---- 本机资源 ----
  const resHtml =
    '<div class="card pv-card pv-res">' +
      '<div class="pv-card-head">' +
        '<h3 class="pv-card-title">' + icon('cpu') + '本机资源</h3>' +
        '<span class="pv-hint">' + (dev && dev.hardware ? '来自节点最近上报' : '等待节点硬件上报') + '</span>' +
      '</div>' +
      '<div class="pv-res-list">' + resourceRows(data, dev, loggedIn) + '</div>' +
    '</div>';

  // ---- 共享配置 ----
  const modelsChips = (() => {
    const seen = new Set();
    const out = [];
    runningModels.forEach(m => { seen.add(m); out.push({ m, run: true, lazy: lazyModels.includes(m) }); });
    regModels.forEach(m => { if (!seen.has(m)) { seen.add(m); out.push({ m, run: false, lazy: lazyModels.includes(m) }); } });
    lazyModels.forEach(m => { if (!seen.has(m)) { seen.add(m); out.push({ m, run: false, lazy: true }); } });
    const chips = out.map(x => '<span class="pv-model-chip' + (x.run ? ' on' : '') + '">' +
      '<span class="dot ' + (x.run ? 'green' : '') + '"></span><code>' + esc(x.m) + '</code><em>' + (x.run ? '运行中' : '已注册') + (x.lazy ? ' · 可懒加载' : '') + '</em></span>').join('');
    const regNone = !out.length ? '<span class="pv-hint">尚未注册共享模型</span>' : '';
    const lazyChip = lazyEnabled
      ? (lazyModels.length ? '' : '<span class="pv-model-chip dim">' + icon('info') + '可懒加载 无</span>')
      : '<span class="pv-model-chip dim">' + icon('info') + '懒加载已关闭</span>';
    return chips + lazyChip + regNone;
  })();
  const dailyLimit = dev ? num(dev.dailyJobLimit) : 0;
  const dailyUsed = dev ? num(dev.dailyUsed) : 0;
  const dailyPct = dailyLimit > 0 ? clamp(Math.round(dailyUsed / dailyLimit * 100), 0, 100) : 0;

  const configHtml =
    '<div class="card pv-card pv-config">' +
      '<div class="pv-card-head">' +
        '<h3 class="pv-card-title">' + icon('settings') + '共享算力配置</h3>' +
        '<span class="pill orange pv-dirty-pill" data-pv-dirty' + (draft.dirty ? '' : ' hidden') + '>未保存</span>' +
      '</div>' +
      '<div class="pv-config-body">' +
        '<div class="pv-master' + (draft.enabled ? ' is-on' : '') + '">' +
          '<div class="pv-master-main"><b>启用共享算力</b><span class="pv-hint" data-pv-enabled-hint>' + (draft.enabled ? '凭证自动签发，无需手动填写' : '已关闭：不再领取社区任务') + '</span></div>' +
          '<label class="switch"><input type="checkbox" id="pvEnabled" aria-label="启用共享算力"' + (draft.enabled ? ' checked' : '') + '><span class="track"></span></label>' +
        '</div>' +
        '<div class="pv-sect">' +
          '<div class="pv-sect-title"><span>接入凭证</span></div>' +
          '<div class="pv-cred">' +
            '<div class="pv-cred-main"><span class="pv-cred-label">节点凭证 ' + nodeStatePill + '</span><span class="pv-hint">' + esc(nodeStateText) + '</span></div>' +
            (!loggedIn ? '<button class="btn sm" data-global="cloud-login">登录云端账号</button>' : '') +
          '</div>' +
        '</div>' +
        '<div class="pv-sect">' +
          '<div class="pv-sect-title"><span>调度策略</span></div>' +
          '<div class="pv-opt-row">' +
            '<div class="pv-opt-main"><b>仅空闲时接单</b><span class="pv-hint">本机有任务时暂停接单</span></div>' +
            '<label class="switch"><input type="checkbox" id="pvIdleOnly" aria-label="仅空闲时接单"' + (draft.idleOnly ? ' checked' : '') + '><span class="track"></span></label>' +
          '</div>' +
          '<div class="pv-opt-row">' +
            '<div class="pv-opt-main"><b>社区任务并发</b><span class="pv-hint" data-pv-max-hint>最多同时执行 ' + draft.max + ' 个社区任务</span></div>' +
            '<div class="pv-seg" role="group" aria-label="社区任务并发上限">' + [1, 2].map(n =>
              '<button type="button" class="pv-seg-btn' + (draft.max === n ? ' on' : '') + '" data-pv-pick="max" data-pv-val="' + n + '" aria-pressed="' + (draft.max === n ? 'true' : 'false') + '">' + n + '</button>').join('') +
            '</div>' +
          '</div>' +
          '<div class="pv-opt-row">' +
            '<div class="pv-opt-main"><b>排队缓冲</b><span class="pv-hint" data-pv-queue-hint>' + queueHint(draft.queue) + '</span></div>' +
            '<div class="pv-stepper" role="group" aria-label="排队缓冲数量">' +
              '<button type="button" class="pv-step-btn" data-pv-queue="-1" aria-label="减少排队缓冲"' + (draft.queue <= 0 ? ' disabled' : '') + '>−</button>' +
              '<b class="pv-step-val" data-pv-queue-val>' + draft.queue + '</b>' +
              '<button type="button" class="pv-step-btn" data-pv-queue="1" aria-label="增加排队缓冲"' + (draft.queue >= MAX_QUEUE ? ' disabled' : '') + '>+</button>' +
            '</div>' +
          '</div>' +
          '<div class="pv-slots" role="group" aria-label="排队缓冲槽位">' + Array.from({ length: MAX_QUEUE }, (_, i) =>
            '<button type="button" class="pv-slot' + (i < draft.queue ? ' on' : '') + '" data-pv-slot="' + (i + 1) + '" aria-label="排队缓冲 ' + (i + 1) + ' 个" aria-pressed="' + (i < draft.queue ? 'true' : 'false') + '"></button>').join('') +
          '</div>' +
        '</div>' +
        '<div class="pv-sect">' +
          '<div class="pv-sect-title"><span>共享模型</span>' +
            '<button class="btn sm ghost pv-link-btn" data-nav="models">模型管理 ' + icon('arrow') + '</button>' +
          '</div>' +
          '<div class="pv-models">' + modelsChips + '</div>' +
        '</div>' +
      '</div>' +
      '<div class="pv-config-foot">' +
        '<div class="btn-row pv-foot-main">' +
          '<button class="btn primary" id="pvSave">保存配置</button>' +
          '<button class="btn ghost" id="pvReset"' + (draft.dirty ? '' : ' disabled') + '>重置</button>' +
          '<button class="btn" id="pvRefresh">' + icon('refresh') + '<span>刷新状态</span></button>' +
        '</div>' +
        (hasNode ? '<button class="btn danger ghost pv-unbind" id="pvUnbind">解绑节点</button>' : '') +
      '</div>' +
    '</div>';

  // ---- 连接记录 ----
  const logRows = recent.length ? recent.slice().reverse().map(r => {
    const lvl = r.type === 'error' ? 'error' : (r.type === 'warn' ? 'warn' : 'info');
    return '<div class="pv-log-item"><span class="pv-log-time">' + fmtAgo(r.ts) + '</span>' +
      '<span class="pv-log-dot ' + lvl + '" title="' + esc(r.type || 'info') + '"></span>' +
      '<span class="pv-log-msg">' + esc(cleanMsg(r.message)) + '</span></div>';
  }).join('')
    : '<div class="pv-empty">' + icon('info') + '<span>暂无连接记录</span></div>';
  const logsHtml =
    '<div class="card pv-card pv-log">' +
      '<div class="pv-card-head">' +
        '<h3 class="pv-card-title">' + icon('logs') + '连接记录 <span class="pill">' + recent.length + '</span></h3>' +
        '<span class="pv-live"><span class="dot green"></span>自动刷新</span>' +
      '</div>' +
      '<div class="pv-log-list">' + logRows + '</div>' +
    '</div>';

  // ---- 贡献与配额 ----
  const contrib = (state.cloud && state.cloud.contribution) || {};
  const contribHtml =
    '<div class="card pv-card pv-contrib">' +
      '<div class="pv-card-head">' +
        '<h3 class="pv-card-title">' + icon('cloud') + '贡献概览</h3>' +
        (loggedIn ? '<span class="pv-live"><span class="dot green"></span>已同步</span>' : '') +
      '</div>' +
      (loggedIn
        ? '<div class="pv-contrib-grid">' +
            '<div class="pv-cstat"><span>累计完成</span><b>' + num(contrib.done_jobs) + '</b></div>' +
            '<div class="pv-cstat"><span>贡献积分</span><b>' + num(contrib.credits) + '<small> 分</small></b></div>' +
            '<div class="pv-cstat"><span>在线节点</span><b>' + num(contrib.online_providers) + '</b></div>' +
            '<div class="pv-cstat has-bar"><span>今日配额</span><b>' +
              (dailyLimit > 0 ? dailyUsed + '<small> / ' + dailyLimit + '</small>' : '—') + '</b>' +
              (dailyLimit > 0 ? '<div class="pv-mini-bar' + (dailyPct >= 85 ? ' warn' : '') + '"><span style="width:' + dailyPct + '%"></span></div>' : '') +
            '</div>' +
          '</div>'
        : '<div class="pv-contrib-off"><span>登录云端账号后统计贡献与配额</span>' +
            '<button class="btn sm" data-global="cloud-login">登录云端账号</button></div>') +
    '</div>';

  const html = cloudLineHtml(state.cloud) + banner + heroHtml +
    '<div class="pv-grid">' + loadHtml + configHtml + resHtml + contribHtml + logsHtml + '</div>';

  const sig = hashStr(html);
  if (root.dataset.sig === sig) return;
  const active = document.activeElement;
  const editing = active && active !== document.body && root.contains(active) && ['INPUT', 'SELECT', 'TEXTAREA'].includes(active.tagName);
  if (editing) return;
  root.innerHTML = html;
  root.dataset.sig = sig;
  refreshDraftDom(root);
}

function bindEvents() {
  const root = $('#pvRoot');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';

  root.addEventListener('change', e => {
    const t = e.target;
    if (t.id === 'pvEnabled') { draft.enabled = t.checked; recalcDirty(); refreshDraftDom(root); }
    else if (t.id === 'pvIdleOnly') { draft.idleOnly = t.checked; recalcDirty(); refreshDraftDom(root); }
  });

  root.addEventListener('click', async e => {
    const maxBtn = e.target.closest('[data-pv-pick="max"]');
    if (maxBtn) {
      draft.max = clamp(num(maxBtn.dataset.pvVal) || 1, 1, MAX_CONCURRENCY);
      recalcDirty(); refreshDraftDom(root);
      return;
    }
    const stepBtn = e.target.closest('[data-pv-queue]');
    if (stepBtn) {
      draft.queue = clamp(draft.queue + num(stepBtn.dataset.pvQueue), 0, MAX_QUEUE);
      recalcDirty(); refreshDraftDom(root);
      return;
    }
    const slotBtn = e.target.closest('[data-pv-slot]');
    if (slotBtn) {
      const v = clamp(num(slotBtn.dataset.pvSlot), 1, MAX_QUEUE);
      draft.queue = draft.queue === v ? v - 1 : v;
      recalcDirty(); refreshDraftDom(root);
      return;
    }
    if (e.target.closest('#pvReset')) {
      if (!draft.base) return;
      draft.enabled = draft.base.enabled;
      draft.idleOnly = draft.base.idleOnly;
      draft.max = draft.base.max;
      draft.queue = draft.base.queue;
      draft.dirty = false;
      refreshDraftDom(root);
      return;
    }
    if (e.target.closest('#pvRefresh')) {
      const doRefresh = async () => {
        try {
          await api('/admin/api/provider/reconnect', { method: 'POST' });
          toast('已刷新共享状态', 'ok');
          draft.dirty = false;
          await refreshCloudStatus();
          await loadPage();
        } catch (err) { toast(err.message, 'error'); }
      };
      if (draft.dirty) confirmDialog('放弃未保存的更改？', '刷新状态会拉取服务端最新配置，尚未保存的修改将被丢弃。', '丢弃并刷新', false, doRefresh);
      else await doRefresh();
      return;
    }
    if (e.target.closest('#pvUnbind')) {
      confirmDialog('解绑本机节点', '将关闭共享算力、撤销节点凭证并释放社区任务；重新开启后自动签发。', '确认解绑', true, async () => {
        await api('/admin/api/cloud/node/unbind', { method: 'POST' });
        toast('已解绑节点并关闭共享算力', 'ok');
        draft.dirty = false;
        await refreshCloudStatus();
        await loadPage();
      });
      return;
    }
    if (e.target.closest('#pvSave')) {
      if (saving) return;
      const btn = $('#pvSave');
      saving = true;
      if (btn) { btn.disabled = true; btn.textContent = '保存中…'; }
      try {
        const payload = {
          provider_enabled: draft.enabled,
          provider_idle_only: draft.idleOnly,
          provider_max_concurrency: clamp(draft.max, 1, MAX_CONCURRENCY),
          provider_max_queue: clamp(draft.queue, 0, MAX_QUEUE),
        };
        if (draft.enabled && !loggedIn()) toast('未登录也可共享算力：将自动签发匿名节点凭证（不归属账号、不计积分）；登录后自动换发账号凭证计入积分');
        // 后台地址固定跟随云端账号，界面不提供手动地址
        await api('/admin/api/cloud/server/follow', { method: 'POST', body: { enabled: true } });
        await api('/admin/api/settings', { method: 'PUT', body: payload });
        toast(draft.enabled ? '已保存并应用共享配置' : '已关闭共享算力，已同步关闭服务端的节点共享', 'ok');
        draft.dirty = false;
        await refreshCloudStatus();
        await loadPage();
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        saving = false;
        const b = $('#pvSave');
        if (b) { b.disabled = false; b.textContent = '保存配置'; }
      }
      return;
    }
  });
}

function loggedIn() {
  return !!(state.cloud && state.cloud.logged_in);
}
