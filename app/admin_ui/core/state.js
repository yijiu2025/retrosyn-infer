/* 全局状态、页面调度、签名去重与自动刷新 */
import { $, $$, esc, loadingLabel, toast, icon } from './util.js';
import { api, getToken, showGate, VIEW_BUNDLE_ENABLED } from './api.js';
import { startViewBundle } from './view-bundle.js';
import { PAGE_TITLES, statePill } from './ui.js';

const SAFETY_POLL_MS = 60000;  // SSE 活跃时的兜底轮询间隔（防事件流长时间静默）

/* 提醒条「单列 / 横排」判定阈值（与 admin.css 的 @container toparea 保持一致）：
 * 主区宽度 < 880px（标题 + 说明 + 两个按钮 + 关闭一行放不下）时切到单列排布；
 * 用 JS 同步 .is-stacked 类，兼容不支持容器查询的旧版浏览器/内核（WebView2 / 旧 Chrome）。 */
const NOTICE_STACK_BELOW = 880;

export const state = {
  page: 'overview',
  timer: null,
  pollFails: 0,
  data: {},
  nav: { page: 'overview' },
  sig: {},
  pointer: { down: false, lastUp: 0 },
  pendingPaint: false,
  modelBusy: {},
  loadingKeys: {},
  reqSeq: {},
  cloud: null,
  cloudNoticeDismissed: false,
  gateSetup: false,
  usagePeriod: 'today',
  jobsFilter: { status: '', kind: '', source: '' },
  _jobsFiltersKey: null,
  logsLevel: '',
  logsQuery: '',
  logsPaused: false,
  settingsTab: 'env',
  docsTab: 'models',
  docsMode: 'search',
  debugMode: 'predict',
  debugModel: '',
  debugHistory: [],
  _revealedKey: ''
};

let pages = {};
export function setPages(map) { pages = map; }

export function clearTimer() {
  if (state.timer) { clearTimeout(state.timer); state.timer = null; }
}
function sigOf(data) { try { return JSON.stringify(data); } catch (e) { return ''; } }
export function canPaint() {
  if (state.pointer.down || Date.now() - state.pointer.lastUp < 450) return false;
  const active = document.activeElement;
  if (active && active !== document.body && $('#content').contains(active) && ['INPUT', 'SELECT', 'TEXTAREA'].includes(active.tagName)) return false;
  return true;
}
// 用 WeakMap 保存上次 HTML 原文：精确比对（无 32 位哈希碰撞），省去每次轮询的 FNV 逐字符计算
const zoneHtml = new WeakMap();
export function paintZone(sel, html) {
  const el = $(sel);
  if (!el) return;
  if (zoneHtml.get(el) !== html) { el.innerHTML = html; zoneHtml.set(el, html); }
}
export function notifyLoadTransitions(data) {
  ((data && data.models) || []).forEach(m => {
    const prev = state.loadingKeys[m.key];
    if (prev && m.state !== 'loading') {
      if (m.state === 'ready') toast(m.label + ' 已就绪（用时 ' + (m.load_seconds ? m.load_seconds.toFixed(0) + 's' : '—') + '）', 'ok');
      else if (m.state === 'failed') toast(m.label + ' 加载失败：' + (m.error || '未知原因'), 'error');
      delete state.loadingKeys[m.key];
    } else if (m.state === 'loading') state.loadingKeys[m.key] = true;
  });
}
export function patchLiveProgress(data) {
  ((data && data.models) || []).forEach(m => {
    const byKey = String(m.key).replace(/[^a-zA-Z0-9_-]/g, '');
    const tr = $('#ovModelPool tr[data-live-key="' + byKey + '"]');
    if (tr) {
      const bar = $('progress', tr);
      if (bar && m.state === 'loading') bar.value = Math.max(3, Math.min(100, num(m.progress)));
      const ph = $('.live-phase', tr);
      if (ph && m.state === 'loading') ph.textContent = loadingLabel(m);
      const pill = $('.live-pill', tr);
      if (pill) pill.innerHTML = statePill(m.state);
      const sec = $('.live-loadsec', tr);
      if (sec) sec.textContent = m.state === 'ready' ? (m.load_seconds ? m.load_seconds.toFixed(0) + 's' : '—') : (m.state === 'loading' ? num(m.elapsed).toFixed(0) + 's…' : '—');
    }
    const row = $('#mdTbl tr[data-live-key="' + byKey + '"]');
    if (row) {
      const rbar = $('progress.md-prog', row);
      if (rbar && m.state === 'loading') rbar.value = Math.max(3, Math.min(100, num(m.progress)));
      const rph = $('.live-phase', row);
      if (rph && m.state === 'loading') rph.textContent = loadingLabel(m);
    }
  });
}
function num(v) { const n = Number(v); return isFinite(n) ? n : 0; }

export function paintData(page, data) {
  const fn = pages[page];
  if (fn && fn.paint) fn.paint(data);
  if (data && data.model_counts) updateTopbar(data);
  else if (state.data.overview && state.data.overview.model_counts) updateTopbar(state.data.overview);
  state.sig[page] = sigOf(data);
}
export function renderIfChanged(page, data) {
  if (state.page !== page) return;
  if (state.sig[page] === sigOf(data)) return;
  paintData(page, data);
}
export function applyPendingPaint() {
  if (!state.pendingPaint || !canPaint()) return;
  const page = state.page, data = state.data[page];
  if (!data) return;
  state.sig[page] = sigOf(data);
  state.pendingPaint = false;
  paintData(page, data);
}
export function navigate(page) {
  if (!pages[page]) return;
  const prevPage = state.page;
  const changed = page !== state.page;
  if (changed && pages[prevPage] && typeof pages[prevPage].teardown === 'function') {
    try { pages[prevPage].teardown(); } catch (e) { console.warn('页面清理失败', prevPage, e); }
  }
  state.page = page;
  state.nav.page = page;
  localStorage.setItem('rs_admin_page', page);
  $$('.nav-item').forEach(el => el.classList.toggle('active', el.getAttribute('data-page') === page));
  $('#pageTitle').textContent = PAGE_TITLES[page] || page;
  if (changed) {
    clearTimer();
    state.switching = true;
    const topbar = $('.topbar');
    if (topbar) topbar.classList.add('loading');
    const box = $('#content');
    if (box) box.classList.remove('is-entering');
    if (state.data[page] !== undefined && box) {
      paintData(page, state.data[page]);
      finishPageSwitch(false);
    } else {
      state.sig[page] = '';
      if (box) box.innerHTML = '<div class="skeleton"><div class="sk-row tall"></div><div class="sk-row w70"></div><div class="sk-row"></div></div>';
      finishPageSwitch(true);
    }
  }
  Promise.resolve(loadPage(true)).then(
    () => finishPageSwitch(false),
    () => finishPageSwitch(false)
  );
}
function finishPageSwitch(animate) {
  const topbar = $('.topbar');
  if (topbar) topbar.classList.remove('loading');
  if (!state.switching) return;
  state.switching = false;
  if (!animate) return;
  const box = $('#content');
  if (!box) return;
  box.classList.add('is-entering');
  clearTimeout(finishPageSwitch._t);
  finishPageSwitch._t = setTimeout(() => box.classList.remove('is-entering'), 180);
}

export async function loadPage() {
  clearTimer();
  state.pendingPaint = false;
  const page = state.page, box = $('#content');
  const seq = (state.reqSeq[page] || 0) + 1;
  state.reqSeq[page] = seq;
  try {
    await pages[page].load(box);
    state.pollFails = 0;
    if (VIEW_BUNDLE_ENABLED) startViewBundle(onViewChange);
    if (seq !== state.reqSeq[page] || state.page !== page) return;
  } catch (e) {
    if (seq !== state.reqSeq[page] || state.page !== page || e.status === 401) return;
    console.warn('加载页面失败', page, e);
    box.innerHTML = '<div class="card"><div class="banner err">加载失败：' + esc(e.message) + '</div><button class="btn" data-global="reload">重试</button></div>';
  }
  scheduleRefresh(page);
}
function scheduleRefresh(page) {
  if (state.logsPaused && page === 'logs') return;
  const live = ['overview', 'models', 'provider', 'jobs', 'logs', 'debug'];
  if (!live.includes(page)) return;
  const anyLoading = ((state.data[page] && state.data[page].models) || []).some(m => m.state === 'loading');
  const interval = VIEW_BUNDLE_ENABLED ? SAFETY_POLL_MS : (page === 'logs' ? 8000 : (page === 'debug' ? 6000 : (anyLoading ? 1200 : 5000)));
  state.timer = setTimeout(() => { if (state.page === page && !document.hidden) silentRefresh(); }, interval);
}
const VIEW_PAGES = { overview: 1, models: 1, provider: 1, jobs: 1, logs: 1, debug: 1 };
function onViewChange(evt) {
  if (document.hidden || state.switching) return;
  const page = state.page;
  const changed = evt.pages || ['*'];
  if (!changed.includes('*') && !changed.includes(page)) return;
  if (!VIEW_PAGES[page] || typeof pages[page]?.silent !== 'function') {
    // 非订阅页（如设置 / 账号）：标记签名失效，切回时重绘
    state.sig[page] = '';
    return;
  }
  silentRefresh();
}
export async function silentRefresh() {
  const page = state.page;
  const fn = pages[page];
  if (!fn || !fn.silent) return;
  const anyLoading = ((state.data[page] && state.data[page].models) || []).some(m => m.state === 'loading');
  const interval = VIEW_BUNDLE_ENABLED ? SAFETY_POLL_MS : (page === 'logs' ? 8000 : (page === 'debug' ? 6000 : (anyLoading ? 1200 : 5000)));
  const seq = (state.reqSeq[page] || 0) + 1;
  state.reqSeq[page] = seq;
  try {
    const data = await fn.silent();
    if (!data || seq !== state.reqSeq[page] || state.page !== page) return;
    state.pollFails = 0;
    state.data[page] = data;
    notifyLoadTransitions(data);
    const sig = sigOf(data);
    if (sig !== state.sig[page]) {
      if (canPaint()) { state.sig[page] = sig; state.pendingPaint = false; paintData(page, data); }
      else { patchLiveProgress(data); state.pendingPaint = true; }
    }
    if (!(state.logsPaused && page === 'logs')) {
      state.timer = setTimeout(() => { if (state.page === page && !document.hidden) silentRefresh(); }, interval);
    }
  } catch (e) {
    state.pollFails += 1;
    console.warn('静默刷新失败', page, e);
    // 连续失败时指数退避（最高 15s），避免离线或服务重启期间持续打请求
    const backoff = state.pollFails >= 3 ? Math.min(15000, interval * Math.pow(2, Math.min(3, state.pollFails - 2))) : interval;
    if (!(state.logsPaused && page === 'logs')) {
      state.timer = setTimeout(() => { if (state.page === page && !document.hidden) silentRefresh(); }, backoff);
    }
  }
}

export function updateTopbar(ov) {
  if (!ov) return;
  $('#topModel').textContent = '默认模型 ' + (ov.default_model || '—');
  const q = ov.queue || { queued: 0, running: 0 };
  $('#topQueue').textContent = '运行 ' + num(q.running) + ' · 排队 ' + num(q.queued);
  const dot = $('#sideDot'), status = $('#sideStatus'), counts = ov.model_counts || {};
  if (num(counts.loading) > 0) { dot.className = 'dot blue'; status.textContent = '模型加载中（' + counts.loading + '）'; }
  else if (num(counts.loaded) > 0) { dot.className = 'dot green'; status.textContent = '服务在线 · ' + counts.loaded + ' 个模型就绪'; }
  else if (num(counts.failed) > 0) { dot.className = 'dot red'; status.textContent = '有模型加载失败'; }
  else { dot.className = 'dot orange'; status.textContent = '服务在线 · 无就绪模型'; }
  // 界面不展示服务器地址：侧栏底部只保留在线状态（#sideBase 已移除，兼容旧缓存页面时为空操作）
  const sideBase = $('#sideBase');
  if (sideBase) sideBase.textContent = '';
}

export async function refreshCloudStatus() {
  try {
    const next = await api('/admin/api/cloud/status');
    const changed = JSON.stringify(next) !== JSON.stringify(state.cloud);
    state.cloud = next;
    updateCloudTopbar();
    if (changed) { state.sig.overview = ''; state.sig.provider = ''; state.sig.account = ''; }
  } catch (e) { console.warn('云端状态拉取失败', e); }
  return state.cloud;
}
export function updateCloudTopbar() {
  // 顶栏最右侧账号区：已登录=头像（首字母）+ 昵称 + 同步状态；未登录=灰色默认头像 + 「未登录」+ 仅本地模式
  const btn = $('#topAccount'), avatar = $('#topAccountAvatar'), nameEl = $('#topAccountName'), subEl = $('#topAccountSub');
  if (!btn || !state.cloud) return;
  const c = state.cloud;
  const u = c.user || {};
  if (c.logged_in) {
    const name = u.name || u.username || u.nickname || u.displayName || u.email || '已登录';
    btn.className = 'account-btn online';
    btn.title = '已登录：' + name + ' · 点击进入「账号与同步」';
    if (avatar) {
      const pic = u.avatar || u.avatarUrl || u.avatar_url || '';
      avatar.innerHTML = pic ? '<img src="' + esc(pic) + '" alt="">' : esc(String(name).slice(0, 1).toUpperCase());
    }
    if (nameEl) nameEl.textContent = name;
    if (subEl) subEl.innerHTML = '<span class="dot green"></span>' + (c.auto_sync ? '已登录 · 自动同步' : '已登录 · 手动同步');
  } else {
    btn.className = 'account-btn offline';
    btn.title = '未登录云端账号 · 仅本地模式，点击登录或管理账号';
    if (avatar) avatar.innerHTML = icon('account');
    if (nameEl) nameEl.textContent = '未登录';
    if (subEl) subEl.innerHTML = '<span class="dot orange"></span>仅本地模式';
  }
  updateCloudNotice();
}

/* 顶栏下方（顶栏之后）未登录提醒：置顶显示、可关闭（当次访问有效，不写 localStorage，刷新后重新出现），登录后不再显示 */
export function updateCloudNotice() {
  const el = $('#cloudNotice');
  if (!el || !state.cloud) return;
  const c = state.cloud;
  if (c.logged_in || state.cloudNoticeDismissed) {
    el.classList.add('hidden');
    el.innerHTML = '';
    return;
  }
  el.innerHTML = icon('cloud') +
    '<div class="cloud-notice-text">' +
      '<b class="cloud-notice-title">未登录云端账号</b>' +
      '<span class="cloud-notice-desc">本地推理与 Key 正常可用；登录后可同步积分与贡献。</span>' +
    '</div>' +
    '<div class="cloud-notice-actions">' +
      '<button class="btn primary sm" data-global="cloud-login">登录云端账号</button>' +
      '<button class="btn sm" data-nav="account">账号与同步</button>' +
    '</div>' +
    '<button class="cloud-notice-close" id="cloudNoticeClose" title="关闭本次提醒" aria-label="关闭未登录提醒">' + icon('close') + '</button>';
  el.classList.remove('hidden');
  syncCloudNoticeLayout();
}

/* 按「主区实际宽度」同步提醒条排布（横排 / 单列）；
 * 监听窗口尺寸与 .top-sticky 尺寸（侧边栏展开/收起、内容区滚动条出现等都会触发）。 */
function syncCloudNoticeLayout() {
  const el = $('#cloudNotice');
  if (!el) return;
  const box = el.parentElement || $('.main');
  const w = box ? box.clientWidth : window.innerWidth;
  const stacked = w < NOTICE_STACK_BELOW;
  if (el.classList.contains('is-stacked') !== stacked) el.classList.toggle('is-stacked', stacked);
}
let noticeLayoutBound = false;
function bindCloudNoticeLayout() {
  if (noticeLayoutBound) return;
  noticeLayoutBound = true;
  window.addEventListener('resize', syncCloudNoticeLayout);
  const box = $('#cloudNotice') && $('#cloudNotice').parentElement;
  if (box && typeof ResizeObserver === 'function') {
    try { new ResizeObserver(syncCloudNoticeLayout).observe(box); } catch (e) { /* 忽略：退回 resize 监听 */ }
  }
}
bindCloudNoticeLayout();

// 标签页重新可见时立即补一次刷新，不必等退避计时器走完
document.addEventListener('visibilitychange', () => {
  if (document.hidden) return;
  if (state.timer) { clearTimeout(state.timer); state.timer = null; }
  state.pollFails = 0;
  silentRefresh();
});

export function installPointerGuards() {
  document.addEventListener('pointerdown', () => { state.pointer.down = true; }, true);
  document.addEventListener('pointerup', () => { state.pointer.down = false; state.pointer.lastUp = Date.now(); setTimeout(applyPendingPaint, 500); }, true);
  document.addEventListener('pointercancel', () => { state.pointer.down = false; state.pointer.lastUp = Date.now(); }, true);
  setInterval(() => { if (state.pendingPaint && canPaint()) applyPendingPaint(); }, 1200);
}
export { showGate, getToken };
