/* 左侧导航：桌面折叠/展开（图标栏）、移动端抽屉、分组折叠与缩进定位
 *
 * 状态持久化：
 * - 桌面侧边栏折叠：localStorage rs_nav_collapsed = '1' / '0'
 * - 分组折叠集合：localStorage rs_nav_groups = JSON 数组（记录已收起的分组 key）
 * - 移动端抽屉不持久化；切换到当前页所在分组时自动展开（revealNavGroup）
 */
import { $, $$ } from './util.js';

const COLLAPSE_KEY = 'rs_nav_collapsed';
const GROUPS_KEY = 'rs_nav_groups';
const MOBILE_MQ = '(max-width: 960px)';

let collapsedGroups = loadGroups();
let drawerOpen = false;

function loadGroups() {
  try {
    const raw = JSON.parse(localStorage.getItem(GROUPS_KEY) || '[]');
    return Array.isArray(raw) ? raw.filter(x => typeof x === 'string') : [];
  } catch (e) { return []; }
}

function saveGroups() {
  try { localStorage.setItem(GROUPS_KEY, JSON.stringify(Array.from(new Set(collapsedGroups)))); } catch (e) { /* 隐私模式忽略 */ }
}

function savedCollapsed() {
  try { return localStorage.getItem(COLLAPSE_KEY) === '1'; } catch (e) { return false; }
}

function isMobile() {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(MOBILE_MQ).matches;
}

function sidebarEl() { return $('.sidebar'); }

function applySidebarState() {
  const sb = sidebarEl();
  if (!sb) return;
  const mobile = isMobile();
  const expanded = mobile ? drawerOpen : !sb.classList.contains('is-collapsed');
  const btn = $('#navToggle');
  if (btn) {
    btn.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    btn.setAttribute('aria-label', expanded ? '收起导航菜单' : '展开导航菜单');
    btn.title = expanded ? '收起导航菜单' : '展开导航菜单';
  }
  const bd = $('#navBackdrop');
  if (bd) bd.classList.toggle('hidden', !(mobile && drawerOpen));
  document.body.classList.toggle('nav-drawer-open', mobile && drawerOpen);
}

/** 展开/收起某个分组；persist=false 用于初始化或被动展开（不写存储） */
function setGroup(sec, collapsed, persist = true) {
  if (!sec) return;
  const key = sec.getAttribute('data-nav-sec') || '';
  sec.classList.toggle('is-collapsed', collapsed);
  const btn = sec.querySelector('[data-nav-group]');
  if (btn) btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
  if (persist && key) {
    const set = new Set(collapsedGroups);
    if (collapsed) set.add(key); else set.delete(key);
    collapsedGroups = Array.from(set);
    saveGroups();
  }
}

/** 导航到某页时，确保该页所在分组处于展开状态（例如跨页跳转或刷新恢复） */
export function revealNavGroup(page) {
  const sb = sidebarEl();
  if (!sb || !page) return;
  const item = sb.querySelector('.nav-item[data-page="' + page + '"]');
  if (!item) return;
  const sec = item.closest('.nav-sec');
  if (sec) setGroup(sec, false);
}

function openDrawer() {
  if (!isMobile()) return;
  drawerOpen = true;
  const sb = sidebarEl();
  if (sb) sb.classList.add('is-open');
  applySidebarState();
  const cur = sb && sb.querySelector('.nav-item.active');
  if (cur && typeof cur.scrollIntoView === 'function') {
    try { cur.scrollIntoView({ block: 'nearest' }); } catch (e) { /* 忽略 */ }
  }
}

function closeDrawer(restoreFocus = false) {
  if (!drawerOpen) return;
  drawerOpen = false;
  const sb = sidebarEl();
  if (sb) sb.classList.remove('is-open');
  applySidebarState();
  if (restoreFocus) {
    const btn = $('#navToggle');
    if (btn) btn.focus();
  }
}

function toggleNav() {
  const sb = sidebarEl();
  if (!sb) return;
  if (isMobile()) {
    if (drawerOpen) closeDrawer(true); else openDrawer();
    return;
  }
  const collapsed = !sb.classList.contains('is-collapsed');
  sb.classList.toggle('is-collapsed', collapsed);
  try { localStorage.setItem(COLLAPSE_KEY, collapsed ? '1' : '0'); } catch (e) { /* 忽略 */ }
  applySidebarState();
}

export function initNav() {
  const sb = sidebarEl();
  if (!sb) return;

  // 恢复状态：仅在桌面应用持久化的折叠态；移动端始终以轨道 + 抽屉呈现
  if (!isMobile() && savedCollapsed()) sb.classList.add('is-collapsed');
  if (isMobile()) sb.classList.remove('is-collapsed');

  // 恢复分组折叠状态（轨道/抽屉内由 CSS 覆盖，不会隐藏项目）
  $$('.nav-sec', sb).forEach(sec => {
    const key = sec.getAttribute('data-nav-sec') || '';
    setGroup(sec, collapsedGroups.includes(key), false);
  });
  // 当前页所在分组自动展开
  const activeItem = sb.querySelector('.nav-item.active');
  let currentPage = activeItem ? activeItem.getAttribute('data-page') : '';
  if (!currentPage) {
    try { currentPage = localStorage.getItem('rs_admin_page') || 'overview'; } catch (e) { currentPage = 'overview'; }
  }
  revealNavGroup(currentPage);
  applySidebarState();

  const btn = $('#navToggle');
  if (btn) btn.addEventListener('click', toggleNav);
  const closeBtn = $('#navDrawerClose');
  if (closeBtn) closeBtn.addEventListener('click', () => closeDrawer(true));
  const bd = $('#navBackdrop');
  if (bd) bd.addEventListener('click', () => closeDrawer(true));

  sb.addEventListener('click', e => {
    const grp = e.target.closest('[data-nav-group]');
    if (grp) {
      const sec = grp.closest('.nav-sec');
      if (sec) setGroup(sec, !sec.classList.contains('is-collapsed'));
      return;
    }
    const item = e.target.closest('.nav-item');
    if (!item) return;
    if (isMobile()) closeDrawer(false);
    const sec = item.closest('.nav-sec');
    if (sec) setGroup(sec, false);
  });

  // Esc 关闭移动端抽屉并还原焦点到菜单按钮（捕获阶段优先于弹窗 Esc）
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && drawerOpen) {
      e.stopPropagation();
      e.preventDefault();
      closeDrawer(true);
    }
  }, true);

  // 断点切换：桌面 ↔ 移动端时重置抽屉/折叠呈现
  if (typeof window.matchMedia === 'function') {
    const mq = window.matchMedia(MOBILE_MQ);
    const onChange = () => {
      drawerOpen = false;
      sb.classList.remove('is-open');
      if (isMobile()) sb.classList.remove('is-collapsed');
      else sb.classList.toggle('is-collapsed', savedCollapsed());
      applySidebarState();
    };
    if (mq.addEventListener) mq.addEventListener('change', onChange);
    else if (mq.addListener) mq.addListener(onChange);
  }
}
