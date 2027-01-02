/* Key 管理：创建、重命名、轮换、启停、配额、Key 积分（充值/扣减/流水）与删除（统一弹窗）
 * 万级 Key 支持：服务端搜索（名称 / 密钥片段 / ID）、状态与积分模式筛选、排序、分页与每页条数 */
import { $, esc, num, fmtInt, fmtAgo, toast, icon, openModal, closeModal, confirmDialog, promptDialog } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, loadPage } from '../core/state.js';
import { meterBar } from '../core/ui.js';

const SORTS = [['newest', '最新创建'], ['oldest', '最早创建'], ['name', '名称 A→Z'], ['today', '今日用量优先'], ['last_used', '最近使用优先']];
const PAGE_SIZES = [10, 20, 50];
const filters = { q: '', status: 'all', credit: 'all', sort: 'newest', page: 1, page_size: 10 };
let searchTimer = null;
let reqSeq = 0;

function filterActive() {
  return !!filters.q.trim() || filters.status !== 'all' || filters.credit !== 'all' || filters.sort !== 'newest';
}
function narrowed() {
  return !!filters.q.trim() || filters.status !== 'all' || filters.credit !== 'all';
}

function fetchUsers() {
  const p = new URLSearchParams();
  const q = filters.q.trim();
  if (q) p.set('q', q);
  if (filters.status !== 'all') p.set('status', filters.status);
  if (filters.credit !== 'all') p.set('credit', filters.credit);
  p.set('sort', filters.sort);
  p.set('page', String(filters.page));
  p.set('page_size', String(filters.page_size));
  return api('/admin/api/users?' + p.toString());
}

function syncFromData(data) {
  if (!data) return;
  filters.page = Math.max(1, Math.floor(num(data.page)) || 1);
  if (PAGE_SIZES.includes(num(data.page_size))) filters.page_size = num(data.page_size);
  if (data.sort) filters.sort = String(data.sort);
}

export async function load() {
  const seq = ++reqSeq;
  const data = await fetchUsers();
  if (seq !== reqSeq || state.page !== 'users') return;
  syncFromData(data);
  state.data.users = data;
  renderIfChanged('users', data);
}

function syncToolbar() {
  const clear = $('#ukSearchClear'), reset = $('#ukReset');
  if (clear) clear.hidden = !filters.q;
  if (reset) reset.hidden = !filterActive();
}

function scrollToResults() {
  const card = $('.uk-keys-card');
  if (!card) return;
  const top = card.getBoundingClientRect().top + window.scrollY - 64;
  if (window.scrollY > top + 4) window.scrollTo({ top: Math.max(0, top), behavior: 'auto' });
}

/** 只刷新结果区（网格 / 分页 / 计数），不重建工具栏，避免搜索输入失焦或中断中文输入 */
async function loadResults() {
  const seq = ++reqSeq;
  const grid = $('#ukGrid');
  if (grid) { grid.classList.add('is-loading'); grid.setAttribute('aria-busy', 'true'); }
  try {
    const data = await fetchUsers();
    if (seq !== reqSeq || state.page !== 'users' || !$('#ukGrid')) return;
    syncFromData(data);
    state.data.users = data;
    state.sig.users = JSON.stringify(data);
    updateResults(data);
  } catch (err) {
    if (seq === reqSeq) toast(err.message || '加载失败', 'error');
  } finally {
    if (seq === reqSeq) {
      const g = $('#ukGrid');
      if (g) { g.classList.remove('is-loading'); g.setAttribute('aria-busy', 'false'); }
    }
  }
}

function updateResults(data) {
  const users = data.users || [];
  const total = data.total === undefined ? users.length : num(data.total);
  const countEl = $('#ukCount');
  if (countEl) {
    countEl.textContent = fmtInt(total);
    countEl.title = narrowed() ? '筛选命中 ' + fmtInt(total) + ' 个 API Key' : '共 ' + fmtInt(total) + ' 个 API Key';
  }
  const grid = $('#ukGrid'), pager = $('#ukPager');
  if (grid) {
    grid.innerHTML = renderCards(data);
    grid.classList.remove('is-loading');
    grid.setAttribute('aria-busy', 'false');
  }
  if (pager) pager.innerHTML = pagerHtml(data);
  const pageEl = $('.uk-page');
  if (pageEl) pageEl.classList.add('uk-fill');
  syncToolbar();
}

function renderCards(data) {
  const users = data.users || [];
  if (!users.length) {
    if (narrowed()) {
      return '<div class="uk-empty"><span class="uk-empty-ico">' + icon('search') + '</span>' +
        '<div class="uk-empty-main"><b>没有匹配的 API Key</b><div class="small muted">换个名称、密钥片段或 ID 试试，也可以重置当前筛选条件。</div></div>' +
        '<button class="btn" type="button" data-uk-reset>重置筛选</button></div>';
    }
    return '<div class="uk-empty"><span class="uk-empty-ico">' + icon('users') + '</span>' +
      '<div class="uk-empty-main"><b>还没有 API Key</b><div class="small muted">创建一个 Key 后，调用方即可携带它访问统一接口。</div></div>' +
      '<button class="btn primary" type="button" data-new-key>' + icon('plus') + '<span>新建 API Key</span></button></div>';
  }
  const creditOn = data.key_credit_enabled === true;
  const cardsHtml = users.map(u => {
    const quota = num(u.quotaDaily);
    const today = num(u.todayCount);
    const pct = quota > 0 ? Math.min(100, today / quota * 100) : (today > 0 ? 100 : 0);
    const credits = num(u.credits);
    const limited = u.creditLimited === true;
    const exhausted = limited && creditOn && credits <= 0;
    const creditCfg = limited
      ? '<div class="uk-credit"><span class="uk-credit-val"><b>' + fmtInt(credits) + '</b>' + (exhausted ? '<span class="pill red">已耗尽</span>' : '') + '</span>' +
          '<span class="uk-credit-sub">累计充值 ' + fmtInt(u.creditTotal || 0) + '</span></div>' +
        '<div class="uk-credit-acts">' +
          '<button class="uk-mini-btn" type="button" data-uact="credits" data-id="' + u.id + '" data-name="' + esc(u.name) + '" data-credits="' + credits + '" title="充值 / 扣减积分">' + icon('star') + '<span>充值</span></button>' +
          '<button class="uk-mini-btn" type="button" data-uact="ledger" data-id="' + u.id + '" data-name="' + esc(u.name) + '" title="查看积分流水">' + icon('logs') + '<span>流水</span></button>' +
        '</div>'
      : '<span class="uk-muted">不限额</span>';
    return '<article class="uk-card' + (u.disabled ? ' is-off' : '') + '" data-key-id="' + u.id + '">' +
      '<div class="uk-card-head">' +
        '<span class="uk-key-ico">' + icon('users') + '</span>' +
        '<div class="uk-id">' +
          '<div class="uk-name-row"><b class="uk-name" title="' + esc(u.name) + '">' + esc(u.name) + '</b>' +
            (u.disabled ? '<span class="pill red">已停用</span>' : '<span class="pill green">可用</span>') + '</div>' +
          '<code class="uk-hint" title="' + esc(u.keyHint) + '">' + esc(u.keyHint) + '</code>' +
        '</div>' +
        '<div class="uk-actions" role="group" aria-label="Key 操作">' +
          '<button class="btn sm" type="button" data-uact="rename" data-id="' + u.id + '" data-name="' + esc(u.name) + '" title="重命名 API Key">改名</button>' +
          '<button class="btn sm" type="button" data-uact="rotate" data-id="' + u.id + '" title="轮换密钥：生成新密钥，旧密钥立即失效">轮换</button>' +
          '<button class="btn sm" type="button" data-uact="toggle" data-id="' + u.id + '" data-disabled="' + (u.disabled ? '1' : '0') + '">' + (u.disabled ? '启用' : '停用') + '</button>' +
          '<button class="btn sm danger" type="button" data-uact="delete" data-id="' + u.id + '" data-name="' + esc(u.name) + '">删除</button>' +
        '</div>' +
      '</div>' +
      '<div class="uk-usage">' +
        '<div class="uk-today">' +
          '<div class="uk-today-top"><span class="uk-lbl">今日用量</span><span class="uk-today-val"><b>' + fmtInt(today) + '</b>' +
            (quota > 0 ? '<span class="uk-of"> / ' + quota + ' 次</span>' : '<span class="uk-of"> 次</span>') + '</span></div>' +
          '<div class="uk-meter">' + meterBar(pct, u.disabled ? 'orange' : 'green') + '</div>' +
        '</div>' +
        '<div class="uk-minis">' +
          '<div class="uk-mini"><span class="uk-lbl">累计请求</span><b>' + fmtInt(u.totalCount) + '</b></div>' +
          '<div class="uk-mini"><span class="uk-lbl">今日成功</span><b>' + fmtInt(u.todayDone) + '</b></div>' +
          '<div class="uk-mini"><span class="uk-lbl">最近使用</span><b>' + (u.lastUsedAt ? fmtAgo(u.lastUsedAt) : '—') + '</b></div>' +
        '</div>' +
      '</div>' +
      '<div class="uk-cfgs">' +
        '<button class="uk-cfg uk-cfg-btn" type="button" data-uact="quota" data-id="' + u.id + '" data-quota="' + quota + '" title="点击修改每日请求配额">' +
          '<span class="uk-lbl">每日配额</span><b>' + (quota > 0 ? quota + ' 次' : '不限') + '</b><span class="uk-cfg-go">' + icon('chevron') + '</span></button>' +
        '<div class="uk-cfg"><span class="uk-lbl">积分限制</span><label class="switch" title="开启后按积分余额计费，可充值；关闭为不限额账户">' +
          '<input type="checkbox" data-uact="credit-limit" data-id="' + u.id + '"' + (limited ? ' checked' : '') + ' aria-label="积分限制"><span class="track"></span></label></div>' +
        '<div class="uk-cfg uk-cfg-credit"><span class="uk-lbl">Key 积分</span>' + creditCfg + '</div>' +
      '</div>' +
    '</article>';
  }).join('');
  // 宽屏只有 1 个 Key 时补一个「新建」占位卡，保持两列铺满、不留半屏空白
  const newTile = users.length === 1
    ? '<button class="uk-new-tile" type="button" data-new-key><span class="uk-new-ico">' + icon('plus') + '</span><span>新建 API Key</span></button>'
    : '';
  return cardsHtml + newTile;
}

function selectHtml(id, label, current, options) {
  return '<select id="' + id + '" aria-label="' + esc(label) + '" title="' + esc(label) + '">' +
    options.map(([val, text]) => '<option value="' + val + '"' + (current === val ? ' selected' : '') + '>' + esc(text) + '</option>').join('') +
    '</select>';
}

function toolbarHtml() {
  return '<div class="uk-toolbar">' +
    '<div class="uk-search">' +
      '<span class="uk-search-ico" aria-hidden="true">' + icon('search') + '</span>' +
      '<input id="ukSearch" class="uk-search-input" type="search" placeholder="搜索名称、密钥片段或 ID" value="' + esc(filters.q) + '" maxlength="80" autocomplete="off" spellcheck="false" enterkeyhint="search" aria-label="搜索 API Key">' +
      '<button type="button" class="uk-search-clear" id="ukSearchClear" title="清空搜索" aria-label="清空搜索"' + (filters.q ? '' : ' hidden') + '>' + icon('close') + '</button>' +
    '</div>' +
    '<div class="uk-filters" role="group" aria-label="筛选与排序">' +
      selectHtml('ukStatus', '按状态筛选', filters.status, [['all', '全部状态'], ['active', '可用'], ['disabled', '已停用']]) +
      selectHtml('ukCredit', '按积分模式筛选', filters.credit, [['all', '全部积分模式'], ['limited', '仅积分限额'], ['unlimited', '仅不限额']]) +
      selectHtml('ukSort', '排序方式', filters.sort, SORTS) +
      '<button type="button" class="btn sm ghost uk-reset" id="ukReset"' + (filterActive() ? '' : ' hidden') + '>重置</button>' +
    '</div>' +
  '</div>';
}

function pageList(page, pages) {
  if (pages <= 7) return Array.from({ length: pages }, (_, i) => i + 1);
  const out = [1];
  let start = Math.max(2, page - 1), end = Math.min(pages - 1, page + 1);
  if (page <= 3) { start = 2; end = 4; }
  if (page >= pages - 2) { start = pages - 3; end = pages - 1; }
  start = Math.max(2, start); end = Math.min(pages - 1, end);
  if (start > 2) out.push('…');
  for (let n = start; n <= end; n++) out.push(n);
  if (end < pages - 1) out.push('…');
  out.push(pages);
  return out;
}

function pagerHtml(data) {
  const users = data.users || [];
  const total = data.total === undefined ? users.length : num(data.total);
  if (!total) return '';
  const pages = Math.max(1, num(data.pages) || 1);
  const page = Math.max(1, Math.min(pages, num(data.page) || 1));
  const size = num(data.page_size) || filters.page_size || 10;
  const start = total ? (page - 1) * size + 1 : 0;
  const end = Math.min(total, page * size);
  const range = pages > 1 ? ' · 显示 ' + fmtInt(start) + '–' + fmtInt(end) : '';
  const info = narrowed()
    ? '筛选命中 ' + fmtInt(total) + ' 个' + range
    : '共 ' + fmtInt(total) + ' 个 Key' + range;
  const nums = pageList(page, pages).map(n => n === '…'
    ? '<span class="uk-page-gap" aria-hidden="true">…</span>'
    : '<button type="button" class="uk-pg-btn' + (n === page ? ' active' : '') + '" data-ukpage="' + n + '" aria-label="第 ' + n + ' 页"' + (n === page ? ' aria-current="page"' : '') + '>' + n + '</button>').join('');
  const prev = '<button type="button" class="uk-pg-btn uk-pg-prev" data-ukpage="' + (page - 1) + '" aria-label="上一页" title="上一页"' + (page <= 1 ? ' disabled' : '') + '>' + icon('chevron') + '</button>';
  const next = '<button type="button" class="uk-pg-btn uk-pg-next" data-ukpage="' + (page + 1) + '" aria-label="下一页" title="下一页"' + (page >= pages ? ' disabled' : '') + '>' + icon('chevron') + '</button>';
  const sizeSel = '<label class="uk-pg-size">每页<select id="ukPageSize" aria-label="每页显示数量">' +
    PAGE_SIZES.map(n => '<option value="' + n + '"' + (n === size ? ' selected' : '') + '>' + n + '</option>').join('') +
    '</select></label>';
  const jump = pages > 1
    ? '<label class="uk-pg-jump">跳至<input type="number" id="ukJump" min="1" max="' + pages + '" value="' + page + '" inputmode="numeric" aria-label="跳转页码">/ ' + fmtInt(pages) + '</label>'
    : '';
  return '<div class="uk-pg-info">' + info + '</div>' +
    '<div class="uk-pg-ctrl">' + sizeSel + (pages > 1 ? prev + nums + next + jump : '') + '</div>';
}

export function paint(data) {
  const box = $('#content'), users = data.users || [], stats = data.stats || {};
  const creditOn = data.key_credit_enabled === true;
  const creditCost = num(data.key_credit_cost);
  const keyRequired = data.api_key_required !== false;
  const total = data.total === undefined ? users.length : num(data.total);

  const reveal = state._revealedKey ? '<div class="key-reveal uk-reveal" role="status" aria-live="polite">' +
    '<span class="uk-reveal-ico">' + icon('info') + '</span>' +
    '<div class="grow uk-reveal-main"><div class="uk-reveal-title">新密钥（仅展示一次，请立即复制保存）</div><code>' + esc(state._revealedKey) + '</code></div>' +
    '<div class="uk-reveal-actions"><button class="btn primary sm" data-global="copy-revealed">' + icon('copy') + '<span>复制</span></button>' +
    '<button class="btn sm ghost" id="keyRevealedClose">收起</button></div></div>' : '';

  const policy = '<div class="uk-policy">' +
    '<div class="uk-pol-item">' +
      '<span class="uk-pol-ico">' + icon('users') + '</span>' +
      '<div class="uk-pol-main"><div class="uk-pol-title">强制 API Key <span class="pill ' + (keyRequired ? 'green' : 'orange') + '">' + (keyRequired ? '已开启' : '已关闭') + '</span></div>' +
        '<div class="uk-pol-sub">' + (keyRequired ? '所有统一接口请求（含本机）须带有效 Key' : '本机回环可匿名调用，不计入任何 Key') + '</div></div>' +
      '<div class="uk-pol-ctrl"><label class="switch" title="强制 API Key">' +
        '<input type="checkbox" id="kpKeyRequired"' + (keyRequired ? ' checked' : '') + ' aria-label="强制 API Key"><span class="track"></span></label></div>' +
    '</div>' +
    '<div class="uk-pol-item' + (creditOn ? '' : ' is-off') + '">' +
      '<span class="uk-pol-ico uk-pol-ico-credit">' + icon('star') + '</span>' +
      '<div class="uk-pol-main"><div class="uk-pol-title">Key 积分 <span class="pill ' + (creditOn ? 'green' : 'orange') + '">' + (creditOn ? '已开启' : '未开启') + '</span></div>' +
        '<div class="uk-pol-sub">' + (creditOn ? '仅已开启「积分限制」的 Key 按余额计费，每次成功调用扣 ' + creditCost + ' 分' : '仅本地 Key 生效，与云端积分不互通；开启后可为限额 Key 充值') + '</div></div>' +
      '<div class="uk-pol-ctrl">' + (creditOn ? '<button class="btn sm uk-cost-btn" id="setKeyCreditCost" type="button" title="修改每次成功调用扣除的积分">' + icon('settings') + '<span>每次扣 <b>' + creditCost + '</b> 分</span></button>' : '') +
        '<label class="switch" title="Key 积分"><input type="checkbox" id="kpKeyCredit"' + (creditOn ? ' checked' : '') + ' aria-label="Key 积分"><span class="track"></span></label></div>' +
    '</div>' +
  '</div>';

  const statsStrip = '<div class="stats-strip">' +
    '<div class="stat"><div class="stat-label">API Key 总数</div><div class="stat-big">' + fmtInt(stats.total) + '<small>个</small></div><div class="stat-foot"><span>可用 <b>' + fmtInt(stats.active) + '</b></span><span>停用 <b>' + fmtInt(stats.disabled) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">今日调用次数</div><div class="stat-big">' + fmtInt(stats.today_requests) + '<small>次</small></div><div class="stat-foot"><span>成功 <b>' + fmtInt(stats.today_done) + '</b></span><span>累计 <b>' + fmtInt(stats.total_requests) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">Key 积分</div><div class="stat-big">' + (creditOn ? '<span class="pill green">已启用</span>' : '<span class="pill orange">未开启</span>') + '</div>' +
      '<div class="stat-foot"><span>限额 Key <b>' + fmtInt(stats.credit_limited) + '</b></span><span>余额 <b>' + fmtInt(stats.total_credits) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">访问鉴权</div><div class="stat-big">' + (keyRequired ? '<span class="pill green">强制 API Key</span>' : '<span class="pill orange">本机免 Key</span>') + '</div>' +
      '<div class="stat-foot"><span>本机调用 <b>' + (keyRequired ? '须鉴权' : '免鉴权') + '</b></span></div></div></div>';

  box.innerHTML = '<div class="uk-page uk-fill">' +
    statsStrip + policy +
    '<div class="card uk-keys-card">' +
      '<div class="uk-keys-head"><div class="uk-keys-title"><h3 class="card-title">Key 管理中心</h3>' +
          '<span class="uk-count" id="ukCount" title="共 ' + fmtInt(total) + ' 个 API Key">' + fmtInt(total) + '</span>' +
          '<button class="btn ghost sm uk-usage-link" data-nav="usage" type="button">查看用量明细 ' + icon('arrow') + '</button></div>' +
        '<div class="btn-row">' +
          '<button class="btn sm" id="uBatchTopup" type="button"' + (num(stats.credit_limited) ? '' : ' disabled title="请先给 Key 开启积分限制"') + '>一键充值</button>' +
          '<button class="btn primary" id="uNew" type="button">' + icon('plus') + '<span>新建 API Key</span></button>' +
        '</div>' +
      '</div>' +
      reveal +
      toolbarHtml() +
      '<div class="uk-grid" id="ukGrid">' + renderCards(data) + '</div>' +
      '<div class="uk-pager" id="ukPager">' + pagerHtml(data) + '</div>' +
      '<div class="uk-keys-foot">' + icon('info') + '<span>不开「积分限制」即为不限额账户，不受积分余额约束、也不能充值。</span></div>' +
    '</div>' +
  '</div>';

  $('#keyRevealedClose')?.addEventListener('click', () => {
    state._revealedKey = '';
    const cur = state.data.users || data;
    paint(cur);
    state.sig.users = JSON.stringify(cur);
  });
  $('#uNew')?.addEventListener('click', () => openNewUserModal());
  $('#uBatchTopup')?.addEventListener('click', () => openBatchTopupModal(state.data.users || data));
  $('#kpKeyRequired')?.addEventListener('change', async e => {
    const input = e.target, next = input.checked;
    const ok = await confirmDialog(next ? '开启强制 API Key' : '临时关闭强制 API Key',
      next ? '开启后所有统一接口请求（含本机）必须带有效 API Key。确定继续？'
           : '关闭后本机回环可匿名调用统一接口，且调用不计入任何 Key。确定临时关闭？',
      '确定', !next, async () => {
        try {
          await api('/admin/api/settings', { method: 'PUT', body: { api_key_required: next } });
          toast(next ? '已开启强制 API Key' : '已关闭强制 API Key', 'ok');
          await loadPage();
        } catch (err) { input.checked = !next; throw err; }
      });
    if (!ok) input.checked = !next;
  });
  $('#kpKeyCredit')?.addEventListener('change', async e => {
    const input = e.target, next = input.checked;
    const ok = await confirmDialog(next ? '开启 Key 积分' : '关闭 Key 积分',
      next ? '开启后仅已开启「积分限制」的 Key 按余额计费（每次扣 ' + creditCost + ' 分）。确定开启？'
           : '关闭后所有 Key 不再扣积分，已充值积分保留。确定关闭？',
      '确定', false, async () => {
        try {
          await api('/admin/api/settings', { method: 'PUT', body: { key_credit_enabled: next } });
          toast(next ? '已开启 Key 积分' : '已关闭 Key 积分', 'ok');
          await loadPage();
        } catch (err) { input.checked = !next; throw err; }
      });
    if (!ok) input.checked = !next;
  });
  $('#setKeyCreditCost')?.addEventListener('click', () => {
    promptDialog('Key 单次调用扣分', '每次成功调用扣除的积分（整数，0 = 不扣分但余额为 0 仍拒绝调用）', String(creditCost), async raw => {
      await api('/admin/api/settings', { method: 'PUT', body: { key_credit_cost: Math.floor(num(raw)) } });
      toast('已更新 Key 扣分', 'ok');
      await loadPage();
    }, raw => (!/^\d+$/.test(raw) || num(raw) > 100000) ? '请输入 0 ~ 100000 的整数' : '');
  });

  wireToolbar();
  wireGrid($('#ukGrid'));
  wirePager($('#ukPager'));
}

function wireToolbar() {
  const search = $('#ukSearch'), clear = $('#ukSearchClear'), reset = $('#ukReset');
  if (!search) return;
  const clearSearch = () => {
    clearTimeout(searchTimer);
    search.value = '';
    filters.q = '';
    filters.page = 1;
    syncToolbar();
    loadResults();
    search.focus();
  };
  search.addEventListener('input', () => {
    filters.q = search.value;
    syncToolbar();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      if (state.page !== 'users') return;
      filters.page = 1;
      loadResults();
    }, 240);
  });
  search.addEventListener('keydown', e => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      clearTimeout(searchTimer);
      filters.q = search.value;
      filters.page = 1;
      loadResults();
    } else if (e.key === 'Escape' && search.value) {
      e.preventDefault();
      clearSearch();
    }
  });
  clear?.addEventListener('click', clearSearch);
  reset?.addEventListener('click', resetFilters);
  const bindSel = (id, key) => {
    const el = $('#' + id);
    el?.addEventListener('change', () => {
      filters[key] = el.value;
      filters.page = 1;
      syncToolbar();
      loadResults();
    });
  };
  bindSel('ukStatus', 'status');
  bindSel('ukCredit', 'credit');
  bindSel('ukSort', 'sort');
}

function resetFilters() {
  clearTimeout(searchTimer);
  filters.q = '';
  filters.status = 'all';
  filters.credit = 'all';
  filters.sort = 'newest';
  filters.page = 1;
  const s = $('#ukSearch'), st = $('#ukStatus'), cr = $('#ukCredit'), so = $('#ukSort');
  if (s) s.value = '';
  if (st) st.value = 'all';
  if (cr) cr.value = 'all';
  if (so) so.value = 'newest';
  syncToolbar();
  loadResults();
}

function wireGrid(grid) {
  if (!grid) return;
  grid.addEventListener('click', async e => {
    if (e.target.closest('[data-new-key]')) { openNewUserModal(); return; }
    if (e.target.closest('[data-uk-reset]')) { resetFilters(); return; }
    const btn = e.target.closest('[data-uact]');
    if (!btn || btn.tagName === 'INPUT') return;
    const act = btn.getAttribute('data-uact'), id = btn.getAttribute('data-id');
    if (act === 'rename') {
      const current = btn.getAttribute('data-name') || '';
      promptDialog('重命名 API Key', 'Key 名称（1 ~ 60 个字符）', current, async raw => {
        if (raw === current) return;
        await api('/admin/api/users/' + id, { method: 'PATCH', body: { name: raw } });
        toast('已重命名为「' + raw + '」', 'ok');
        await loadPage();
      }, raw => {
        if (!raw) return '请输入名称';
        if (raw.length > 60) return '名称不能超过 60 个字符';
        return '';
      });
    } else if (act === 'rotate') {
      confirmDialog('轮换 API Key', '轮换后旧密钥立即失效，确定继续？', '确认轮换', false, async () => {
        const out = await api('/admin/api/users/' + id + '/rotate', { method: 'POST' });
        state._revealedKey = out.key;
        toast('已轮换，旧密钥已失效', 'ok');
        await loadPage();
      });
    } else if (act === 'toggle') {
      const disabled = btn.getAttribute('data-disabled') === '1';
      try {
        await api('/admin/api/users/' + id, { method: 'PATCH', body: { disabled: !disabled } });
        toast(disabled ? '已启用' : '已停用', 'ok');
        await loadPage();
      } catch (err) { toast(err.message, 'error'); }
    } else if (act === 'quota') {
      promptDialog('设置每日配额', '每日请求配额（0 = 不限）', btn.getAttribute('data-quota') || '0', async raw => {
        await api('/admin/api/users/' + id, { method: 'PATCH', body: { quota_daily: Math.floor(num(raw)) } });
        toast('配额已更新', 'ok');
        await loadPage();
      }, raw => (!/^\d+$/.test(raw) || num(raw) > 1000000) ? '请输入 0 ~ 1000000 的整数' : '');
    } else if (act === 'credits') {
      openCreditModal(id, btn.getAttribute('data-name') || '', num(btn.getAttribute('data-credits')));
    } else if (act === 'ledger') {
      openLedgerModal(id, btn.getAttribute('data-name') || '');
    } else if (act === 'delete') {
      confirmDialog('删除 API Key', '删除「' + btn.getAttribute('data-name') + '」的 API Key？使用该 Key 的调用将立即失败。', '确认删除', true, async () => {
        await api('/admin/api/users/' + id, { method: 'DELETE' });
        toast('已删除', 'ok');
        await loadPage();
      });
    }
  });
  grid.addEventListener('change', async e => {
    const el = e.target.closest('input[data-uact="credit-limit"]');
    if (!el) return;
    const next = el.checked, id = el.getAttribute('data-id');
    const ok = await confirmDialog(next ? '开启积分限制' : '关闭积分限制',
      next ? '开启后该 Key 按积分余额计费，可充值；余额为 0 时拒绝调用。确定开启？'
           : '关闭后该 Key 变为不限额账户，不再扣积分（已充值积分保留）。确定关闭？',
      '确定', !next, async () => {
        try {
          await api('/admin/api/users/' + id, { method: 'PATCH', body: { credit_limited: next } });
          toast(next ? '已开启积分限制' : '已关闭积分限制，恢复不限额', 'ok');
          await loadPage();
        } catch (err) { el.checked = !next; throw err; }
      });
    if (!ok) el.checked = !next;
  });
}

function wirePager(pager) {
  if (!pager) return;
  pager.addEventListener('click', e => {
    const b = e.target.closest('[data-ukpage]');
    if (!b || b.disabled) return;
    const p = Number(b.getAttribute('data-ukpage'));
    const pages = Math.max(1, num(state.data.users && state.data.users.pages));
    if (!Number.isInteger(p) || p < 1 || p > pages || p === filters.page) return;
    filters.page = p;
    loadResults();
    scrollToResults();
  });
  pager.addEventListener('change', e => {
    if (e.target && e.target.id === 'ukPageSize') {
      const size = Number(e.target.value);
      if (PAGE_SIZES.includes(size) && size !== filters.page_size) {
        filters.page_size = size;
        filters.page = 1;
        loadResults();
      }
    }
  });
  pager.addEventListener('keydown', e => {
    if (e.target && e.target.id === 'ukJump' && e.key === 'Enter' && !e.isComposing) {
      e.preventDefault();
      const pages = Math.max(1, num(state.data.users && state.data.users.pages));
      const p = Math.floor(Number(e.target.value));
      if (!Number.isInteger(p) || p < 1 || p > pages) {
        toast('请输入 1 ~ ' + pages + ' 的页码', 'error');
        e.target.value = filters.page;
        return;
      }
      if (p === filters.page) { e.target.blur(); return; }
      filters.page = p;
      loadResults();
      scrollToResults();
    }
  });
}

/** 充值 / 扣减弹窗：正数为充值，负数为扣减 */
function openCreditModal(id, name, balance) {
  openModal('Key 积分充值 · ' + name,
    '<div class="field"><label for="crAmount">积分数量（正数 = 充值，负数 = 扣减）</label><input type="number" id="crAmount" step="1" min="-100000000" max="100000000" value="100" placeholder="例如 1000"></div>' +
    '<div class="field"><label for="crNote">备注（可选，写入积分流水）</label><input type="text" id="crNote" maxlength="200" placeholder="例如 月卡充值 / 活动赠送"></div>' +
    '<p class="small muted">当前余额：<b>' + fmtInt(balance) + '</b> 积分（仅本地有效）</p>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="crSubmit">确认</button>');
  $('#crSubmit').addEventListener('click', async () => {
    const raw = $('#crAmount').value.trim();
    const amount = Number(raw);
    if (!raw || !Number.isInteger(amount) || amount === 0) { toast('请输入非 0 整数（正数充值，负数扣减）', 'error'); return; }
    const note = ($('#crNote').value || '').trim();
    try {
      const out = await api('/admin/api/users/' + id + '/credits', { method: 'POST', body: { amount, note } });
      closeModal();
      const delta = out.delta === undefined ? amount : out.delta;
      if (delta === 0) { toast('余额已为 0，无需扣减', 'warn'); await loadPage(); return; }
      toast((delta > 0 ? '已充值 ' : '已扣减 ') + fmtInt(Math.abs(delta)) + ' 积分，余额 ' + fmtInt(out.credits), 'ok');
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
  });
}

/** 一键充值：只给已开启「积分限制」的 Key 各充值固定积分（目标数量取全量统计，分页不影响） */
function openBatchTopupModal(data) {
  const stats = data.stats || {};
  const targets = num(stats.credit_limited);
  const skipped = Math.max(0, num(stats.total) - targets);
  openModal('一键充值 · ' + fmtInt(targets) + ' 个限额 Key',
    '<div class="field"><label for="btAmount">每个 Key 充值积分</label><input type="number" id="btAmount" step="1" min="1" max="100000000" value="1000"></div>' +
    '<div class="field"><label for="btNote">备注（可选，写入积分流水）</label><input type="text" id="btNote" maxlength="200" placeholder="例如 月度充值"></div>' +
    '<p class="small muted">仅充至 <b>' + fmtInt(targets) + '</b> 个已开启「积分限制」的 Key；自动跳过 <b>' + fmtInt(skipped) + '</b> 个不限额账户。</p>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="btSubmit">确认充值</button>');
  $('#btSubmit').addEventListener('click', async () => {
    const amount = Number($('#btAmount').value.trim());
    if (!Number.isInteger(amount) || amount < 1 || amount > 100000000) { toast('请输入 1 ~ 100000000 的整数', 'error'); return; }
    try {
      const out = await api('/admin/api/users/batch-credits', { method: 'POST', body: { amount, note: ($('#btNote').value || '').trim() } });
      closeModal();
      toast('已给 ' + out.count + ' 个限额 Key 各充值 ' + fmtInt(out.amount) + ' 分，跳过 ' + out.skipped.length + ' 个不限额账户', 'ok');
      // 批量充值走被动更新：不通过 SSE 广播给其他窗口，只由发起方自己刷新
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
  });
}

/** 积分流水弹窗 */
function openLedgerModal(id, name) {
  openModal('积分流水 · ' + name, '<div class="small muted">加载中…</div>', '<button class="btn" data-modal-close>关闭</button>');
  api('/admin/api/users/' + id + '/credits?limit=100').then(out => {
    const kinds = { topup: '充值', consume: '调用扣分', refund: '失败退费', adjust: '调整' };
    const rows = (out.ledger || []).map(item =>
      '<tr><td class="small cell-main">' + (item.ts ? new Date(item.ts * 1000).toLocaleString('zh-CN', { hour12: false }) : '—') + '</td>' +
      '<td data-label="类型">' + esc(kinds[item.kind] || item.kind) + '</td>' +
      '<td class="num" data-label="变动">' + (item.delta > 0 ? '+' : '') + fmtInt(item.delta) + '</td>' +
      '<td class="num" data-label="余额">' + fmtInt(item.balanceAfter) + '</td>' +
      '<td class="small muted" data-label="备注">' + esc(item.note || item.operator || '') + '</td></tr>'
    ).join('');
    $('#modalBody').innerHTML = '<p class="small muted">当前余额：<b>' + fmtInt(out.user.credits) + '</b>，最近 ' + (out.ledger || []).length + ' 条流水</p>' +
      '<div class="table-wrap"><table class="tbl resp"><thead><tr><th>时间</th><th>类型</th><th class="num">变动</th><th class="num">余额</th><th>备注</th></tr></thead><tbody>' +
      (rows || '<tr><td colspan="5"><div class="empty">暂无积分流水</div></td></tr>') + '</tbody></table></div>';
  }).catch(err => {
    const body = $('#modalBody');
    if (body) body.innerHTML = '<div class="small muted">加载失败：' + esc(err.message) + '</div>';
  });
}

function openNewUserModal() {
  openModal('新建 API Key',
    '<div class="field"><label for="nuName">名称（用于识别调用来源）</label><input type="text" id="nuName" maxlength="60"></div>' +
    '<div class="field"><label for="nuQuota">每日请求配额（0 = 不限）</label><input type="number" id="nuQuota" min="0" max="1000000" value="0"></div>' +
    '<div class="field"><label class="small"><input type="checkbox" id="nuCreditLimited"> 启用积分限制（按积分余额计费，可充值；不开即不限额）</label></div>' +
    '<div class="field" id="nuCreditsField" style="display:none"><label for="nuCredits">初始积分</label><input type="number" id="nuCredits" min="0" max="100000000" value="0"></div>',
    '<button class="btn" data-modal-close>取消</button><button class="btn primary" id="nuCreate">创建</button>');
  $('#nuCreditLimited').addEventListener('change', e => { $('#nuCreditsField').style.display = e.target.checked ? '' : 'none'; });
  $('#nuCreate').addEventListener('click', async () => {
    const name = ($('#nuName').value || '').trim();
    const quota = Math.floor(num($('#nuQuota').value));
    const creditLimited = $('#nuCreditLimited').checked;
    const credits = creditLimited ? Math.floor(num($('#nuCredits').value)) : 0;
    if (!name) { toast('请输入名称', 'error'); return; }
    if (name.length > 60) { toast('名称不能超过 60 个字符', 'error'); return; }
    if (quota < 0 || quota > 1000000) { toast('配额需在 0 ~ 1000000 之间', 'error'); return; }
    if (credits < 0 || credits > 100000000) { toast('初始积分需在 0 ~ 100000000 之间', 'error'); return; }
    try {
      const out = await api('/admin/api/users', { method: 'POST', body: { name, quota_daily: quota, credit_limited: creditLimited, credits } });
      state._revealedKey = out.key;
      closeModal();
      toast('已创建 API Key，请立即复制保存', 'ok');
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
  });
}
