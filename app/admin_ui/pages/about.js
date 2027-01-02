/* 关于：品牌与版本总览 + 版本更新区 + 更新偏好 + 运行环境 + 资源入口 + Star 提示（界面不展示服务器地址） */
import { $, esc, icon, toast, fmtAgo } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged } from '../core/state.js';
import { checkUpdate, showUpdatePage } from '../core/update.js';

const STAR_KEY = 'rs_about_star_dismissed';
const AUTO_UPDATE_TIP = '开启后，后台发现新版会自动下载并更新，失败自动回滚（默认关闭）';
const STAR_TEXT = '喜欢 RetroSyn？在 GitHub 点个 Star 支持一下';
const CHANNEL_LABELS = { stable: '稳定版', beta: '测试版', nightly: '开发版', dev: '开发版' };

let loadSeq = 0;
let checkBusy = false;

function starDismissed() {
  try { return localStorage.getItem(STAR_KEY) === '1'; } catch (e) { return false; }
}
function dismissStar() {
  try { localStorage.setItem(STAR_KEY, '1'); } catch (e) { /* 隐私模式忽略 */ }
}

function publishedText(v) {
  if (!v) return '';
  const d = new Date(String(v).replace(' ', 'T'));
  if (isNaN(d.getTime())) return String(v);
  const p = x => (x < 10 ? '0' + x : '' + x);
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
}

function channelLabel(raw) {
  const key = String(raw || '').toLowerCase();
  if (!key) return '—';
  return CHANNEL_LABELS[key] || String(raw);
}

function vText(v) {
  const s = String(v == null ? '' : v).trim();
  if (!s) return '—';
  return /^v/i.test(s) ? s : 'v' + s;
}

function linkTile(label, href, ico, desc) {
  if (!href) return '';
  return '<a class="ab-link" href="' + esc(href) + '" target="_blank" rel="noopener noreferrer" title="' + esc(label + '：' + (desc || '')) + '">' +
    '<span class="ab-link-ico">' + icon(ico) + '</span>' +
    '<span class="ab-link-body">' +
      '<span class="ab-link-text">' + esc(label) + '</span>' +
      '<span class="ab-link-sub">' + esc(desc || '') + '</span>' +
    '</span>' +
    icon('external', 'ab-link-ext') + '</a>';
}

function starHtml(links) {
  if (starDismissed()) return '';
  const repo = (links && links.repository) || '';
  return '<div class="ab-star">' +
      icon('star', 'ab-star-ico') +
      '<div class="ab-star-text">' + STAR_TEXT + '</div>' +
      '<div class="ab-star-actions">' +
        (repo ? '<a class="btn" href="' + esc(repo) + '" target="_blank" rel="noopener noreferrer">' +
          icon('star') + '<span>去点 Star</span></a>' : '') +
        '<button class="ab-star-close" type="button" data-ab="star-close" aria-label="关闭提示" title="关闭">' +
          icon('close') + '</button>' +
      '</div>' +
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
    return '<div class="ab-ver-line is-error">' + icon('info') + '<span>' + esc(err.message || '检查更新失败') + '</span>' +
      '<button class="link-btn" type="button" data-ab="check-update">重试</button></div>';
  }
  if (up) {
    const bits = ['<b>检测到新版本：v' + esc(info.latest || '') + '</b>'];
    if (info.published_at) bits.push('<span>' + esc(publishedText(info.published_at)) + '</span>');
    bits.push('<button class="link-btn" type="button" data-ab="open-update">更新详情</button>');
    return '<div class="ab-ver-line ab-has">' + icon('info') + bits.join('<span class="ab-ver-sep"></span>') + '</div>';
  }
  const cur = (info && info.current) || '';
  return '<div class="ab-ver-line is-ok">' + icon('check') + '<span>当前已是最新版本' +
    (cur ? ' <b>v' + esc(cur) + '</b>' : '') + '</span>' +
    (info && info.checked_at ? '<span class="ab-ver-sep"></span><span>' + esc(fmtAgo(info.checked_at)) + '检查</span>' : '') +
    '</div>';
}

function heroStatusHtml(info, err, checking) {
  const up = (info && info.update_available) || false;
  if (checking) return '<span class="pill ab-hero-status">检查中…</span>';
  if (err) return '<span class="pill red ab-hero-status">检查失败</span>';
  if (up) return '<span class="pill orange ab-hero-status">发现新版本</span>';
  return '<span class="pill green ab-hero-status">已是最新</span>';
}

function heroVitalsHtml(rt, info, err, checking) {
  const up = (info && info.update_available) || false;
  const cur = (rt && rt.version) || (info && info.current) || '';
  const latest = (info && info.latest) || (rt && rt.update && rt.update.latest) || '';
  const chRaw = (rt && rt.update && rt.update.channel) || '';
  const published = publishedText((info && info.published_at) || (rt && rt.update && rt.update.published_at));
  const autoOn = !!(rt && rt.auto_update);
  const latestSub = checking ? '正在检查…' : err ? (latest ? '显示上次记录' : '暂时无法确认') : up ? '发现新版本' : '已是最新';
  const items = [
    { k: '当前版本', v: vText(cur), s: '本地推理网关', tone: '' },
    { k: '最新版本', v: vText(latest || cur), s: latestSub, tone: up ? ' is-warn' : (!checking && !err ? ' is-ok' : '') },
    { k: '更新通道', v: channelLabel(chRaw), s: published ? '发布 ' + published : (chRaw ? '默认通道' : '—'), tone: '' },
    { k: '自动更新', v: autoOn ? '已开启' : '已关闭', s: autoOn ? '自动下载并更新' : '需手动确认', tone: autoOn ? ' is-ok' : '' },
  ];
  return items.map(x => '<div class="ab-vital' + x.tone + '" title="' + esc(x.k + '：' + x.v + ' · ' + x.s) + '">' +
    '<span class="ab-vital-k">' + esc(x.k) + '</span>' +
    '<span class="ab-vital-v">' + esc(x.v) + '</span>' +
    '<span class="ab-vital-s">' + esc(x.s) + '</span></div>').join('');
}

function updateDetailHtml(rt, info, err, checking) {
  const up = (info && info.update_available) || false;
  const cur = (rt && rt.version) || (info && info.current) || '';
  const latest = (info && info.latest) || (rt && rt.update && rt.update.latest) || cur;
  const proto = (rt && rt.protocol_version) || 1;
  const published = publishedText((info && info.published_at) || (rt && rt.update && rt.update.published_at));
  const notes = String((info && info.notes) || (rt && rt.update && rt.update.notes) || '').trim();
  const latestPill = checking ? '<span class="pill">检查中</span>'
    : err ? '<span class="pill red">检查失败</span>'
      : up ? '<span class="pill orange">可更新</span>'
        : '<span class="pill green">已是最新</span>';
  const latestCls = 'ab-ver-box is-latest' + (up ? ' is-new' : (!checking && !err ? ' is-ok' : ''));
  return '<div class="ab-ver-pair">' +
      '<div class="ab-ver-box is-current">' +
        '<div class="ab-ver-box-head"><span class="ab-ver-box-k">当前版本</span><span class="pill">已安装</span></div>' +
        '<b class="ab-ver-box-v">' + esc(vText(cur)) + '</b>' +
        '<span class="ab-ver-box-s">RSIP v' + esc(String(proto)) + ' · 本地推理网关</span>' +
      '</div>' +
      '<div class="ab-ver-arrow" aria-hidden="true">' + icon('arrow') + '</div>' +
      '<div class="' + latestCls + '">' +
        '<div class="ab-ver-box-head"><span class="ab-ver-box-k">最新版本</span>' + latestPill + '</div>' +
        '<b class="ab-ver-box-v">' + esc(vText(latest)) + '</b>' +
        '<span class="ab-ver-box-s">' + (up ? '可直接更新' : checking ? '正在从更新源获取' : err ? '使用上次记录' : '当前已是最新') + '</span>' +
      '</div>' +
    '</div>' +
    verLineHtml(info, err, checking) +
    '<div class="ab-notes">' +
      '<div class="ab-notes-head">' +
        '<span class="ab-notes-title">' + icon('docs') + '<span>更新说明</span></span>' +
        '<span class="ab-notes-meta">' + (published ? '发布 ' + esc(published) : '') + '</span>' +
      '</div>' +
      '<div class="ab-notes-body">' + (notes ? esc(notes) : '<span class="ab-notes-empty">暂无更新说明</span>') + '</div>' +
    '</div>';
}

function viewHtml(rt, info, err, checking) {
  const r = rt || {};
  const up = (info && info.update_available) || false;
  const links = r.links || {};
  const pf = r.platform || {};
  const autoOn = !!r.auto_update;
  const cur = r.version || (info && info.current) || '';
  const proto = r.protocol_version || 1;
  const chRaw = (r.update && r.update.channel) || '';
  const ch = channelLabel(chRaw);
  const checkedAt = (info && info.checked_at) || (r.update && r.update.checked_at) || '';
  const autoHint = autoOn ? '发现新版自动下载并更新，失败自动回滚' : '发现新版仅提示，手动确认后更新';

  const envItems = [
    { ico: 'overview', k: '操作系统', v: pf.os || '—' },
    { ico: 'settings', k: 'Python', v: pf.python || '—', mono: true },
    { ico: 'cpu', k: '处理器', v: pf.cpu_count ? pf.cpu_count + ' 核' : '—' },
    { ico: 'provider', k: '主机名', v: r.hostname || '—', mono: true },
    { ico: 'shield', k: '协议版本', v: 'RSIP v' + proto },
    { ico: 'play', k: '启动方式', v: r.launcher_managed ? '面板托管' : '手动启动' },
  ].map(x => '<div class="ab-env-item" title="' + esc(x.k + '：' + x.v) + '"><span class="ab-env-ico">' + icon(x.ico) + '</span>' +
    '<span class="ab-env-body"><span class="ab-env-k">' + esc(x.k) + '</span>' +
    '<b class="ab-env-v' + (x.mono ? ' mono' : '') + '">' + esc(x.v) + '</b></span></div>').join('');

  return '<div class="ab-wrap">' +
      '<div class="ab-hero">' +
        '<div class="ab-brand">' +
          '<div class="ab-logo" aria-hidden="true">RS</div>' +
          '<div class="ab-name">' +
            '<div class="ab-title"><span>RetroSyn 模型服务</span>' + heroStatusHtml(info, err, checking) + '</div>' +
            '<div class="ab-sub">本地推理网关</div>' +
            '<div class="ab-ver">版本 <b>' + esc(vText(cur)) + '</b> · 协议 <b>RSIP v' + esc(String(proto)) + '</b></div>' +
          '</div>' +
        '</div>' +
        '<div class="ab-hero-vitals" role="group" aria-label="版本与更新概览">' + heroVitalsHtml(r, info, err, checking) + '</div>' +
        '<div class="ab-actions-main">' + heroButton(up, up ? String((info && info.latest) || '') : '', checking) + '</div>' +
      '</div>' +
      '<div class="ab-grid">' +
        '<div class="ab-col ab-col-main">' +
          '<div class="ab-card ab-version-card">' +
            '<div class="ab-card-head">' +
              '<div class="ab-card-title">' + icon('download') + '<span>版本与更新</span></div>' +
              '<span class="ab-card-meta">更新通道 · ' + esc(ch) + '</span>' +
            '</div>' +
            '<div class="ab-update-detail">' + updateDetailHtml(r, info, err, checking) + '</div>' +
          '</div>' +
          '<div class="ab-card ab-env-card">' +
            '<div class="ab-card-head">' +
              '<div class="ab-card-title">' + icon('cpu') + '<span>运行环境</span></div>' +
              '<span class="ab-card-meta">本机信息</span>' +
            '</div>' +
            '<div class="ab-env-grid">' + envItems + '</div>' +
          '</div>' +
        '</div>' +
        '<div class="ab-col ab-col-side">' +
          '<div class="ab-card ab-pref-card">' +
            '<div class="ab-card-head">' +
              '<div class="ab-card-title">' + icon('settings') + '<span>更新偏好</span></div>' +
              '<span class="pill ' + (autoOn ? 'green' : '') + ' ab-auto-pill">自动更新' + (autoOn ? '已开启' : '已关闭') + '</span>' +
            '</div>' +
            '<div class="ab-list">' +
              '<div class="ab-row ab-row-switch">' +
                '<div class="ab-switch-main">' +
                  '<div class="ab-switch-top">' +
                    '<span class="ab-row-label">自动下载更新</span>' +
                    '<button class="ab-q" type="button" aria-label="说明" title="' + esc(AUTO_UPDATE_TIP) + '">?</button>' +
                  '</div>' +
                  '<div class="ab-auto-hint">' + esc(autoHint) + '</div>' +
                '</div>' +
                '<div class="ab-row-val">' +
                  '<label class="switch" title="' + esc(AUTO_UPDATE_TIP) + '">' +
                    '<input type="checkbox" id="abAutoUpdate"' + (autoOn ? ' checked' : '') + ' aria-label="自动下载更新">' +
                    '<span class="track"></span>' +
                  '</label>' +
                '</div>' +
              '</div>' +
              '<div class="ab-row">' +
                '<div class="ab-row-main"><span class="ab-row-label">更新通道</span></div>' +
                '<div class="ab-row-val"><code class="ab-code">' + esc(chRaw || '—') + '</code>' +
                  '<span class="pill">' + esc(ch) + '</span></div>' +
              '</div>' +
              '<div class="ab-row">' +
                '<div class="ab-row-main"><span class="ab-row-label">上次检查</span></div>' +
                '<div class="ab-row-val"><span class="small ab-last-check">' +
                  (checking ? '检查中…' : (checkedAt ? esc(fmtAgo(checkedAt)) : '尚未检查')) + '</span></div>' +
              '</div>' +
            '</div>' +
          '</div>' +
          '<div class="ab-card ab-links-card">' +
            '<div class="ab-card-head">' +
              '<div class="ab-card-title">' + icon('models') + '<span>资源与社区</span></div>' +
              '<span class="ab-card-meta">外部链接</span>' +
            '</div>' +
            '<div class="ab-links">' +
              linkTile('官方网站', links.website, 'overview', '产品主页') +
              linkTile('使用文档', links.docs, 'docs', '配置与接入') +
              linkTile('更新日志', links.releases, 'logs', '版本发布记录') +
              linkTile('GitHub 仓库', links.repository, 'star', '源码与反馈') +
            '</div>' +
            starHtml(links) +
            '<div class="ab-foot">RSIP v' + esc(String(proto)) +
              (links.issues ? ' · <a href="' + esc(links.issues) + '" target="_blank" rel="noopener noreferrer">问题反馈</a>' : '') +
            '</div>' +
          '</div>' +
        '</div>' +
      '</div>' +
    '</div>';
}

export async function load() {
  const seq = ++loadSeq;
  checkBusy = false;
  const rt = await api('/admin/api/about');
  if (state.page !== 'about' || seq !== loadSeq) return;
  const first = { rt: rt || {}, info: null, err: null, checking: true };
  state.data.about = first;
  state.sig.about = '';
  renderIfChanged('about', first);

  const info = await checkUpdate(true).catch(() => null);
  if (state.page !== 'about' || seq !== loadSeq) return;
  const next = {
    rt: (state.data.about && state.data.about.rt) || rt || {},
    info: info || null,
    err: info ? null : { message: '检查更新失败' },
    checking: false
  };
  state.data.about = next;
  refreshHeader(next);
}

/* 只更新动态区块，不整页重绘（避免开关焦点/状态被覆盖、Star 横幅被重置） */
function refreshHeader(data) {
  if (state.page !== 'about') return;
  const wrap = $('.ab-wrap');
  if (!wrap) { paint(data); return; }
  const d = data || { rt: {}, info: null, err: null, checking: false };
  const tmp = document.createElement('div');
  tmp.innerHTML = viewHtml(d.rt || {}, d.info, d.err, !!d.checking);
  ['.ab-hero-status', '.ab-hero-vitals', '.ab-actions-main', '.ab-update-detail',
    '.ab-auto-pill', '.ab-auto-hint', '.ab-last-check'].forEach(sel => {
    const oldEl = wrap.querySelector(sel);
    const newEl = tmp.querySelector(sel);
    if (oldEl && newEl) oldEl.replaceWith(newEl);
  });
  bind(wrap);
}

async function runCheck(btn) {
  if (checkBusy) return;
  checkBusy = true;
  const prev = btn ? { html: btn.innerHTML, disabled: btn.disabled } : null;
  if (btn) { btn.disabled = true; btn.innerHTML = '<span>检查中…</span>'; }
  try {
    const info = await checkUpdate(true);
    if (state.page !== 'about') return;
    const cur = state.data.about || { rt: {} };
    if (!info) {
      const next = { rt: cur.rt || {}, info: cur.info || null, err: { message: '检查更新失败' }, checking: false };
      state.data.about = next;
      refreshHeader(next);
      toast('检查更新失败，请稍后重试', 'error');
      return;
    }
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
    checkBusy = false;
    if (btn && document.body.contains(btn)) {
      btn.disabled = prev ? prev.disabled : false;
      if (prev && prev.html) btn.innerHTML = prev.html;
    }
  }
}

function openUpdate() {
  const info = state.data.about && state.data.about.info;
  showUpdatePage(info || undefined);
}

async function toggleAutoUpdate(sw) {
  if (!sw || sw.dataset.abBusy === '1') { if (sw) sw.checked = !sw.checked; return; }
  const want = !!sw.checked;
  sw.dataset.abBusy = '1';
  sw.disabled = true;
  try {
    await api('/admin/api/settings', { method: 'PUT', body: { auto_update: want } });
    const about = state.data.about || { rt: {}, info: null, err: null, checking: false };
    about.rt = about.rt || {};
    about.rt.auto_update = want;
    state.data.about = about;
    toast(want ? '已开启自动下载更新' : '已关闭自动下载更新', 'ok');
    if (state.page === 'about') refreshHeader(about);
  } catch (e) {
    sw.checked = !want;
    toast(e.message || '保存失败', 'error');
  } finally {
    delete sw.dataset.abBusy;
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
