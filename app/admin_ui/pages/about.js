/* 关于：品牌卡 + 更新状态 + 自动下载更新开关 + 外链按钮 + Star 横幅（界面不展示任何服务器地址） */
import { $, esc, icon, toast, fmtAgo } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged } from '../core/state.js';
import { checkUpdate, showUpdatePage } from '../core/update.js';

const STAR_KEY = 'rs_about_star_dismissed';
const AUTO_UPDATE_HINT = '开启后，后台定时检查发现新版本时会自动下载并替换程序文件，完成后自动重启服务；' +
  '下载仍会校验 SHA-256，失败会自动回滚到更新前版本。默认关闭，建议确认版本说明后再开启。';
const STAR_TEXT = '如果 RetroSyn 帮到了你，欢迎在 GitHub 点个 Star，这对我们意义重大';

function starDismissed() {
  try { return localStorage.getItem(STAR_KEY) === '1'; } catch (e) { return false; }
}
function dismissStar() {
  try { localStorage.setItem(STAR_KEY, '1'); } catch (e) { /* 隐私模式忽略 */ }
}

/* 运行环境摘要（仅本机操作系统 / Python / CPU 核心数，不含任何网络地址） */
function envSummary(rt) {
  const p = (rt && rt.platform) || {};
  const bits = [p.os, p.python ? 'Python ' + p.python : '', p.cpu_count ? p.cpu_count + ' 核' : ''].filter(Boolean);
  return bits.join(' · ');
}

function publishedText(v) {
  if (!v) return '';
  const d = new Date(String(v).replace(' ', 'T'));
  if (isNaN(d.getTime())) return String(v);
  const p = x => (x < 10 ? '0' + x : '' + x);
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
}

function footHtml(rt) {
  const env = envSummary(rt);
  return 'RetroSyn 模型服务 · 版本 v' + esc(rt.version || '—') +
    (env ? ' · ' + esc(env) : '') +
    (rt.protocol_version ? ' · 协议 v' + esc(rt.protocol_version) : '');
}

/* 外链按钮：纯 <a>，target=_blank + rel=noopener，避免站内 SPA 拦截 */
function linkBtn(label, href) {
  if (!href) return '';
  return '<a class="btn" href="' + esc(href) + '" target="_blank" rel="noopener noreferrer">' +
    '<span>' + esc(label) + '</span>' + icon('external') + '</a>';
}

function starHtml(links) {
  if (starDismissed()) return '';
  const repo = (links && links.repository) || '';
  return '<div class="ab-star" id="abStar">' +
      icon('star', 'ab-star-ico') +
      '<div class="ab-star-text">' + STAR_TEXT + '</div>' +
      (repo ? '<a class="btn" href="' + esc(repo) + '" target="_blank" rel="noopener noreferrer">' +
        icon('star') + '<span>去点 Star</span></a>' : '') +
      '<button class="ab-star-close" type="button" data-ab="star-close" aria-label="关闭 Star 提示" title="关闭">' +
        icon('close') + '</button>' +
    '</div>';
}

function heroButton(up, latest, checking) {
  if (checking) return '<button class="btn primary ab-update-btn" type="button" disabled>检查更新中…</button>';
  if (up) {
    return '<button class="btn primary ab-update-btn ab-new" type="button" data-ab="open-update">更新到 v' + esc(latest) + '</button>';
  }
  return '<button class="btn primary ab-update-btn" type="button" data-ab="check-update">' +
    icon('refresh') + '<span>检查更新</span></button>';
}

function verLineHtml(info, err, checking) {
  const up = (info && info.update_available) || false;
  if (checking) {
    return '<div class="ab-ver-line">' + icon('refresh') + '<span>正在检查更新…</span></div>';
  }
  if (err) {
    return '<div class="ab-ver-line">' + icon('info') + '<span>' + esc(err.message || '检查更新失败，请稍后重试') + '</span>' +
      '<button class="link-btn" type="button" data-ab="check-update">重试</button></div>';
  }
  if (up) {
    const bits = ['<b>检测到新版本：v' + esc(info.latest || '') + '</b>'];
    if (info.published_at) bits.push('<span>发布时间 ' + esc(publishedText(info.published_at)) + '</span>');
    bits.push('<button class="link-btn" type="button" data-ab="open-update">查看更新详情</button>');
    return '<div class="ab-ver-line ab-has">' + icon('info') + bits.join('<span class="ab-ver-sep"></span>') + '</div>';
  }
  const cur = (info && info.current) || '';
  return '<div class="ab-ver-line">' + icon('check') + '<span>当前已是最新版本' +
    (cur ? ' <b>v' + esc(cur) + '</b>' : '') + '</span>' +
    (info && info.checked_at ? '<span class="ab-ver-sep"></span><span>最近检查 ' + fmtAgo(info.checked_at) + '</span>' : '') +
    '</div>';
}

function viewHtml(rt, info, err, checking) {
  const up = (info && info.update_available) || false;
  const latest = up ? String(info.latest || '') : '';
  const links = (rt && rt.links) || {};
  const autoOn = !!(rt && rt.auto_update);
  const cur = (rt && rt.version) || (info && info.current) || '';
  const env = envSummary(rt);

  return '<div class="ab-wrap">' +
      '<div class="ab-hero">' +
        '<div class="ab-brand">' +
          '<div class="ab-logo" aria-hidden="true">RS</div>' +
          '<div class="ab-name">' +
            '<div class="ab-title">RetroSyn 模型服务</div>' +
            '<div class="ab-sub">本地推理网关 · 一站式管理后台</div>' +
            '<div class="ab-ver">版本 <b>v' + esc(cur || '—') + '</b>' + (env ? ' · ' + esc(env) : '') + '</div>' +
          '</div>' +
        '</div>' +
        '<div class="ab-actions-main">' + heroButton(up, latest, checking) + '</div>' +
      '</div>' +
      verLineHtml(info, err, checking) +
      '<div class="ab-list">' +
        '<div class="ab-row">' +
          '<div class="ab-row-main">' +
            '<span class="ab-row-label">自动下载更新</span>' +
            '<button class="ab-q" type="button" aria-label="说明" title="' + esc(AUTO_UPDATE_HINT) + '">?</button>' +
            '<div class="ab-row-hint" id="abAutoHint">' +
              (autoOn ? '<b>已开启：</b>发现新版本后将自动下载并在完成后自动重启，可随时在本页关闭。'
                : '默认关闭。开启后仅当检测到新版本且下载源可用时才会自动执行。') +
            '</div>' +
          '</div>' +
          '<div class="ab-row-val">' +
            '<label class="switch" title="自动下载更新">' +
              '<input type="checkbox" id="abAutoUpdate"' + (autoOn ? ' checked' : '') + ' aria-label="自动下载更新">' +
              '<span class="track"></span>' +
            '</label>' +
          '</div>' +
        '</div>' +
      '</div>' +
      '<div class="ab-links">' +
        linkBtn('官方网站', links.website) +
        linkBtn('更新日志', links.releases) +
        linkBtn('使用文档', links.docs) +
        linkBtn('问题反馈', links.issues) +
      '</div>' +
      starHtml(links) +
      '<div class="ab-foot" id="abFoot">' + footHtml(rt || {}) + '</div>' +
    '</div>';
}

export async function load() {
  // 先拿版本与开关等即时数据立刻渲染，再把「检查更新」放到后台做，离线时不阻塞首屏
  const rt = await api('/admin/api/about');
  if (state.page !== 'about') return;
  const first = { rt: rt || {}, info: null, err: null, checking: true };
  state.data.about = first;
  renderIfChanged('about', first);

  const info = await checkUpdate(true).catch(() => null);
  if (state.page !== 'about') return;
  const next = {
    rt: (state.data.about && state.data.about.rt) || rt || {},
    info: info || null,
    err: info ? null : { message: '检查更新失败，请稍后重试' },
    checking: false
  };
  state.data.about = next;
  refreshHeader(next);
}

/* 只更新版本状态行与主按钮，不重绘整页（避免开关正在切换时被覆盖、Star 横幅被重置） */
function refreshHeader(data) {
  const wrap = $('.ab-wrap');
  if (!wrap) { renderIfChanged('about', data); return; }
  const d = data || { rt: {}, info: null, err: null, checking: false };
  const tmp = document.createElement('div');
  tmp.innerHTML = viewHtml(d.rt || {}, d.info, d.err, !!d.checking);
  const swap = sel => {
    const oldEl = wrap.querySelector(sel);
    const newEl = tmp.querySelector(sel);
    if (oldEl && newEl) oldEl.replaceWith(newEl);
    else if (!oldEl && newEl) wrap.appendChild(newEl);
  };
  swap('.ab-actions-main');
  swap('.ab-ver-line');
  swap('#abFoot');
  bind(wrap);
}

/* 检查更新：强制拉取；有新版则打开独立更新页，否则提示已是最新 */
async function runCheck(btn) {
  if (btn && btn.disabled) return;
  const prevText = btn ? btn.innerHTML : '';
  if (btn) { btn.disabled = true; btn.innerHTML = '<span>检查中…</span>'; }
  try {
    // 复用 checkUpdate 对顶栏按钮 / 横幅 / 角标的同步副作用
    const info = await checkUpdate(true);
    if (!info) {
      toast('检查更新失败，请稍后重试', 'error');
      return;
    }
    const cur = state.data.about || { rt: {} };
    if (info.update_available) {
      const next = { rt: cur.rt || {}, info, err: null, checking: false };
      state.data.about = next;
      refreshHeader(next);
      showUpdatePage(info);
    } else {
      const next = {
        rt: cur.rt || {},
        info: { ...info, checked_at: Math.floor(Date.now() / 1000) },
        err: null,
        checking: false
      };
      state.data.about = next;
      refreshHeader(next);
      toast('当前已是最新版本' + (info.current ? ' v' + info.current : ''), 'ok');
    }
  } finally {
    if (btn && document.body.contains(btn)) {
      btn.disabled = false;
      if (prevText) btn.innerHTML = prevText;
    }
  }
}

/* 打开独立更新页：带上最近一次检查结果（无结果时 showUpdatePage 会自行拉取） */
function openUpdate() {
  const info = state.data.about && state.data.about.info;
  showUpdatePage(info || undefined);
}

async function toggleAutoUpdate(sw) {
  const want = !!sw.checked;
  sw.disabled = true;
  try {
    // 只提交 auto_update 一个键，避免覆盖其他运行配置
    await api('/admin/api/settings', { method: 'PUT', body: { auto_update: want } });
    const rt = (state.data.about && state.data.about.rt) || {};
    rt.auto_update = want;
    const hint = $('#abAutoHint');
    if (hint) {
      hint.classList.remove('ab-warn');
      hint.innerHTML = want
        ? '<b>已开启：</b>发现新版本后将自动下载并在完成后自动重启，可随时在本页关闭。'
        : '默认关闭。开启后仅当检测到新版本且下载源可用时才会自动执行。';
    }
    toast(want ? '已开启自动下载更新' : '已关闭自动下载更新', 'ok');
  } catch (e) {
    sw.checked = !want;
    toast(e.message || '保存失败', 'error');
  } finally {
    sw.disabled = false;
  }
}

/* 事件绑定（重绘后重新绑定；用 dataset 标记避免重复绑定） */
function bind(scope) {
  scope.querySelectorAll('[data-ab]').forEach(el => {
    if (el.dataset.abBound === '1') return;
    el.dataset.abBound = '1';
    const act = el.getAttribute('data-ab');
    if (act === 'check-update') el.addEventListener('click', () => runCheck(el));
    else if (act === 'open-update') el.addEventListener('click', () => openUpdate());
    else if (act === 'star-close') el.addEventListener('click', () => {
      dismissStar();
      const banner = el.closest('.ab-star');
      if (banner) banner.remove();
    });
  });
  const sw = scope.querySelector('#abAutoUpdate');
  if (sw && sw.dataset.abBound !== '1') {
    sw.dataset.abBound = '1';
    sw.addEventListener('change', () => toggleAutoUpdate(sw));
  }
}

export function paint(data) {
  const box = $('#content');
  const d = data || { rt: {}, info: null, err: null, checking: false };
  box.innerHTML = viewHtml(d.rt || {}, d.info, d.err, !!d.checking);
  bind(box);
}
