/* 关于：品牌卡 + 版本状态 + 自动下载更新开关 + 外链 + Star 提示（界面不展示服务器地址） */
import { $, esc, icon, toast, fmtAgo } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged } from '../core/state.js';
import { checkUpdate, showUpdatePage } from '../core/update.js';

const STAR_KEY = 'rs_about_star_dismissed';
const AUTO_UPDATE_TIP = '开启后，后台发现新版会自动下载并更新，失败自动回滚（默认关闭）';
const STAR_TEXT = '喜欢 RetroSyn？在 GitHub 点个 Star 支持一下';

function starDismissed() {
  try { return localStorage.getItem(STAR_KEY) === '1'; } catch (e) { return false; }
}
function dismissStar() {
  try { localStorage.setItem(STAR_KEY, '1'); } catch (e) { /* 隐私模式忽略 */ }
}

function envSummary(rt) {
  const p = (rt && rt.platform) || {};
  return [p.os, p.python ? 'Python ' + p.python : '', p.cpu_count ? p.cpu_count + ' 核' : ''].filter(Boolean).join(' · ');
}

function publishedText(v) {
  if (!v) return '';
  const d = new Date(String(v).replace(' ', 'T'));
  if (isNaN(d.getTime())) return String(v);
  const p = x => (x < 10 ? '0' + x : '' + x);
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
}

function linkBtn(label, href) {
  if (!href) return '';
  return '<a class="btn" href="' + esc(href) + '" target="_blank" rel="noopener noreferrer">' +
    '<span>' + esc(label) + '</span>' + icon('external') + '</a>';
}

function starHtml(links) {
  if (starDismissed()) return '';
  const repo = (links && links.repository) || '';
  return '<div class="ab-star">' +
      icon('star', 'ab-star-ico') +
      '<div class="ab-star-text">' + STAR_TEXT + '</div>' +
      (repo ? '<a class="btn" href="' + esc(repo) + '" target="_blank" rel="noopener noreferrer">' +
        icon('star') + '<span>去点 Star</span></a>' : '') +
      '<button class="ab-star-close" type="button" data-ab="star-close" aria-label="关闭提示" title="关闭">' +
        icon('close') + '</button>' +
    '</div>';
}

function heroButton(up, latest, checking) {
  if (checking) return '<button class="btn ab-update-btn" type="button" disabled>检查中…</button>';
  if (up) return '<button class="btn ab-update-btn ab-new" type="button" data-ab="open-update">更新到 v' + esc(latest) + '</button>';
  return '<button class="btn ab-update-btn" type="button" data-ab="check-update">' + icon('refresh') + '<span>检查更新</span></button>';
}

function verLineHtml(info, err, checking) {
  const up = (info && info.update_available) || false;
  if (checking) return '<div class="ab-ver-line">' + icon('refresh') + '<span>正在检查更新…</span></div>';
  if (err) {
    return '<div class="ab-ver-line">' + icon('info') + '<span>' + esc(err.message || '检查更新失败') + '</span>' +
      '<button class="link-btn" type="button" data-ab="check-update">重试</button></div>';
  }
  if (up) {
    const bits = ['<b>检测到新版本：v' + esc(info.latest || '') + '</b>'];
    if (info.published_at) bits.push('<span>' + esc(publishedText(info.published_at)) + '</span>');
    bits.push('<button class="link-btn" type="button" data-ab="open-update">更新详情</button>');
    return '<div class="ab-ver-line ab-has">' + icon('info') + bits.join('<span class="ab-ver-sep"></span>') + '</div>';
  }
  const cur = (info && info.current) || '';
  return '<div class="ab-ver-line">' + icon('check') + '<span>当前已是最新版本' +
    (cur ? ' <b>v' + esc(cur) + '</b>' : '') + '</span>' +
    (info && info.checked_at ? '<span class="ab-ver-sep"></span><span>' + fmtAgo(info.checked_at) + '检查</span>' : '') +
    '</div>';
}

function viewHtml(rt, info, err, checking) {
  const up = (info && info.update_available) || false;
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
            '<div class="ab-sub">本地推理网关</div>' +
            '<div class="ab-ver">版本 <b>v' + esc(cur || '—') + '</b></div>' +
          '</div>' +
        '</div>' +
        '<div class="ab-actions-main">' + heroButton(up, up ? String(info.latest || '') : '', checking) + '</div>' +
      '</div>' +
      verLineHtml(info, err, checking) +
      '<div class="ab-list">' +
        '<div class="ab-row ab-row-switch">' +
          '<div class="ab-row-main">' +
            '<span class="ab-row-label">自动下载更新</span>' +
            '<button class="ab-q" type="button" aria-label="说明" title="' + esc(AUTO_UPDATE_TIP) + '">?</button>' +
          '</div>' +
          '<div class="ab-row-val">' +
            '<label class="switch" title="' + esc(AUTO_UPDATE_TIP) + '">' +
              '<input type="checkbox" id="abAutoUpdate"' + (autoOn ? ' checked' : '') + ' aria-label="自动下载更新">' +
              '<span class="track"></span>' +
            '</label>' +
          '</div>' +
        '</div>' +
        (env ? '<div class="ab-row"><div class="ab-row-main"><span class="ab-row-label">运行环境</span></div>' +
          '<div class="ab-row-val"><span class="small">' + esc(env) + '</span></div></div>' : '') +
      '</div>' +
      '<div class="ab-links">' +
        linkBtn('官方网站', links.website) +
        linkBtn('更新日志', links.releases) +
        linkBtn('使用文档', links.docs) +
      '</div>' +
      starHtml(links) +
      '<div class="ab-foot">RSIP v' + esc((rt && rt.protocol_version) || '1') +
        (links.issues ? ' · <a href="' + esc(links.issues) + '" target="_blank" rel="noopener noreferrer">问题反馈</a>' : '') +
      '</div>' +
    '</div>';
}

export async function load() {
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
    err: info ? null : { message: '检查更新失败' },
    checking: false
  };
  state.data.about = next;
  refreshHeader(next);
}

/* 只更新版本状态行与主按钮，不重绘整页（避免开关切换被覆盖、Star 横幅被重置） */
function refreshHeader(data) {
  if (state.page !== 'about') return;
  const wrap = $('.ab-wrap');
  if (!wrap) { renderIfChanged('about', data); return; }
  const d = data || { rt: {}, info: null, err: null, checking: false };
  const tmp = document.createElement('div');
  tmp.innerHTML = viewHtml(d.rt || {}, d.info, d.err, !!d.checking);
  const swap = sel => {
    const oldEl = wrap.querySelector(sel);
    const newEl = tmp.querySelector(sel);
    if (oldEl && newEl) oldEl.replaceWith(newEl);
  };
  swap('.ab-actions-main');
  swap('.ab-ver-line');
  bind(wrap);
}

async function runCheck(btn) {
  if (btn && btn.disabled) return;
  const prevText = btn ? btn.innerHTML : '';
  if (btn) { btn.disabled = true; btn.innerHTML = '<span>检查中…</span>'; }
  try {
    const info = await checkUpdate(true);
    if (!info) {
      toast('检查更新失败，请稍后重试', 'error');
      return;
    }
    const cur = state.data.about || { rt: {} };
    const next = {
      rt: cur.rt || {},
      info: info.update_available ? info : { ...info, checked_at: Math.floor(Date.now() / 1000) },
      err: null,
      checking: false
    };
    state.data.about = next;
    refreshHeader(next);
    if (info.update_available) {
      showUpdatePage(info);
    } else {
      toast('当前已是最新版本' + (info.current ? ' v' + info.current : ''), 'ok');
    }
  } finally {
    if (btn && document.body.contains(btn)) {
      btn.disabled = false;
      if (prevText) btn.innerHTML = prevText;
    }
  }
}

function openUpdate() {
  const info = state.data.about && state.data.about.info;
  showUpdatePage(info || undefined);
}

async function toggleAutoUpdate(sw) {
  const want = !!sw.checked;
  sw.disabled = true;
  try {
    await api('/admin/api/settings', { method: 'PUT', body: { auto_update: want } });
    const rt = (state.data.about && state.data.about.rt) || {};
    rt.auto_update = want;
    toast(want ? '已开启自动下载更新' : '已关闭自动下载更新', 'ok');
  } catch (e) {
    sw.checked = !want;
    toast(e.message || '保存失败', 'error');
  } finally {
    sw.disabled = false;
  }
}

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
  if (state.page !== 'about') return;
  const box = $('#content');
  const d = data || { rt: {}, info: null, err: null, checking: false };
  box.innerHTML = viewHtml(d.rt || {}, d.info, d.err, !!d.checking);
  bind(box);
}
