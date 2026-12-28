/* 全局状态、页面调度、签名去重与自动刷新 */
import { $, $$, esc, hashStr, loadingLabel, toast, icon } from './util.js';
import { api, getToken, showGate } from './api.js';
import { PAGE_TITLES, statePill } from './ui.js';

export const state = {
  page: 'overview',
  timer: null,
  data: {},
  nav: { page: 'overview' },
  sig: {},
  pointer: { down: false, lastUp: 0 },
  pendingPaint: false,
  modelBusy: {},
  loadingKeys: {},
  reqSeq: {},
  cloud: null,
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
export function paintZone(sel, html) {
  const el = $(sel);
  if (!el) return;
  const sig = hashStr(html);
  if (el.dataset.sig !== sig) { el.innerHTML = html; el.dataset.sig = sig; }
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
    const card = $('#mdCards .model-card[data-live-key="' + byKey + '"]');
    if (card) {
      const cbar = $('progress', card);
      if (cbar && m.state === 'loading') cbar.value = Math.max(3, Math.min(100, num(m.progress)));
      const cph = $('.model-phase', card);
      if (cph && m.state === 'loading') cph.textContent = loadingLabel(m);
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
    if (seq !== state.reqSeq[page] || state.page !== page) return;
  } catch (e) {
    if (seq !== state.reqSeq[page] || state.page !== page || e.status === 401) return;
    console.warn('加载页面失败', page, e);
    box.innerHTML = '<div class="card"><div class="banner err">加载失败：' + e.message + '</div><button class="btn" data-global="reload">重试</button></div>';
  }
  scheduleRefresh(page);
}
function scheduleRefresh(page) {
  if (state.logsPaused && page === 'logs') return;
  const live = ['overview', 'models', 'provider', 'jobs', 'logs'];
  if (!live.includes(page)) return;
  const anyLoading = ((state.data[page] && state.data[page].models) || []).some(m => m.state === 'loading');
  const interval = page === 'logs' ? 8000 : (anyLoading ? 1200 : 5000);
  state.timer = setTimeout(() => { if (state.page === page && !document.hidden) silentRefresh(); }, interval);
}
export async function silentRefresh() {
  const page = state.page;
  const fn = pages[page];
  if (!fn || !fn.silent) return;
  const interval = page === 'logs' ? 8000 : (((state.data[page] && state.data[page].models) || []).some(m => m.state === 'loading') ? 1200 : 5000);
  const seq = (state.reqSeq[page] || 0) + 1;
  state.reqSeq[page] = seq;
  try {
    const data = await fn.silent();
    if (!data || seq !== state.reqSeq[page] || state.page !== page) return;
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
    console.warn('静默刷新失败', page, e);
    if (!(state.logsPaused && page === 'logs')) {
      state.timer = setTimeout(() => { if (state.page === page && !document.hidden) silentRefresh(); }, interval);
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
  $('#sideBase').textContent = (ov.service && ov.service.base_url) || '';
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
  const el = $('#topCloud');
  if (!el || !state.cloud) return;
  const c = state.cloud;
  if (c.logged_in) {
    el.textContent = '';
    el.innerHTML = icon('cloud') + esc((c.user && (c.user.name || c.user.username || c.user.uid)) || '已登录') + ' · 已同步';
    el.className = 'pill pill-btn green';
  } else {
    el.innerHTML = icon('cloud') + '未登录 · 仅本地';
    el.className = 'pill pill-btn orange';
  }
}
export function installPointerGuards() {
  document.addEventListener('pointerdown', () => { state.pointer.down = true; }, true);
  document.addEventListener('pointerup', () => { state.pointer.down = false; state.pointer.lastUp = Date.now(); setTimeout(applyPendingPaint, 500); }, true);
  document.addEventListener('pointercancel', () => { state.pointer.down = false; state.pointer.lastUp = Date.now(); }, true);
  setInterval(() => { if (state.pendingPaint && canPaint()) applyPendingPaint(); }, 1200);
}
export { showGate, getToken };
