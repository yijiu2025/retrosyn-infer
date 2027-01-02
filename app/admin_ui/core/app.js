/* 管理后台入口：路由注册、鉴权门、全局动作与通用 oauth21 登录 */
import { $, $$, esc, icon, toast, openModal, closeModal, setModalCloseHook, copyText, fillBaseUrl, SNIPPET_TITLES } from './util.js';
import { api, getToken, setToken, showGate, hideGate, isGateSetup } from './api.js';
import { state, setPages, navigate, refreshCloudStatus, updateCloudTopbar, updateCloudNotice, installPointerGuards } from './state.js';
import { initNav } from './nav.js';
import { checkUpdate, showUpdateModal, startUpdateNotify, initUpdateNotice } from './update.js';
import * as overview from '../pages/overview.js';
import * as usage from '../pages/usage.js';
import * as models from '../pages/models.js';
import * as install from '../pages/install.js';
import * as jobs from '../pages/jobs.js';
import * as account from '../pages/account.js';
import * as provider from '../pages/provider.js';
import * as access from '../pages/access.js';
import * as users from '../pages/users.js';
import * as docs from '../pages/docs.js';
import * as debug from '../pages/debug.js';
import * as logs from '../pages/logs.js';
import * as settings from '../pages/settings.js';
import * as about from '../pages/about.js';

setPages({
  overview, usage, models, install, jobs, account, provider, access, users, docs, debug, logs, settings, about
});

let ssoHandler = null;
function stopSsoLogin() {
  if (ssoHandler) { window.removeEventListener('message', ssoHandler); ssoHandler = null; }
}

function openCloudLogin() {
  stopSsoLogin();
  const clientId = (state.cloud && state.cloud.client_id) || 'model-retrosyn';
  const url = '/auth/mini-login?client_id=' + encodeURIComponent(clientId) +
    '&appName=' + encodeURIComponent('模型服务后台') + '&lang=zh_cn&rnd=' + Date.now();
  openModal('登录云端账号 · OAuth 2.1 统一登录',
    '<div class="sso-wrap"><div id="ssoLoading" class="sso-loading">正在加载统一登录界面…</div>' +
    '<iframe id="ssoFrame" class="sso-frame" src="' + esc(url) + '" title="OAuth 2.1 统一登录"></iframe></div>' +
    '<div id="clStage"></div>',
    '<button class="btn" data-modal-close>取消</button>');
  setModalCloseHook(stopSsoLogin);
  const frame = $('#ssoFrame');
  let ssoReady = false;
  const hideLoading = () => { ssoReady = true; const l = $('#ssoLoading'); if (l) l.remove(); };
  frame.addEventListener('load', () => setTimeout(() => {
    if (ssoReady) return;
    const l = $('#ssoLoading');
    if (l) {
      l.classList.add('slow');
      l.innerHTML = '登录界面加载异常？<a href="' + esc(url) + '" target="_blank" rel="noopener">在新窗口打开</a>';
    }
  }, 4000));
  ssoHandler = async event => {
    if (event.origin !== window.location.origin || !frame || event.source !== frame.contentWindow) return;
    const d = event.data || {};
    if (typeof d !== 'object') return;
    const stage = $('#clStage');
    if (d.type === 'SSO_READY') { hideLoading(); return; }
    if (d.type === 'CHALLENGE_REQUIRED' || d.type === 'MAX_SESSIONS' || d.type === 'SSO_DENIED') {
      const msg = { CHALLENGE_REQUIRED: '需要人机验证，请在登录界面完成后重试', MAX_SESSIONS: '登录设备数已达上限，请先在其它设备退出', SSO_DENIED: '已取消授权' }[d.type];
      stage.innerHTML = '<div class="banner warn">' + esc(msg) + '</div>';
      return;
    }
    if (d.type !== 'LOGIN_SUCCESS') return;
    const payload = d.data || {};
    const access = payload.accessToken || d.token || payload.access_token || '';
    const sessionToken = d.sessionToken || payload.session_token || '';
    if (!access && !sessionToken) {
      stage.innerHTML = '<div class="banner err">登录响应缺少 accessToken / session_token，请重试</div>';
      return;
    }
    stopSsoLogin();
    stage.innerHTML = '<div class="banner info">登录成功，正在绑定云端会话并同步数据…</div>';
    try {
      const out = await api('/admin/api/cloud/adopt-token', {
        method: 'POST',
        body: {
          access_token: access,
          refresh_token: payload.refreshToken || payload.refresh_token || '',
          expires_in: payload.expiresIn || payload.expires_in || 0,
          session_token: sessionToken,
          user_agent: navigator.userAgent || '',
          server: (state.cloud && state.cloud.server) || '',
          client: 'model-admin'
        }
      });
      state.cloud = out; updateCloudTopbar();
      closeModal();
      toast('登录成功，云端数据已同步', 'ok');
      navigate(state.page);
    } catch (e) {
      stage.innerHTML = '<div class="banner err">' + esc(e.message) + '</div>';
    }
  };
  window.addEventListener('message', ssoHandler);
}

function showDefaultKeyModal(key) {
  openModal('默认 API Key 已创建',
    '<p class="row"><span class="grow">已创建默认 API Key（仅显示这一次），请复制保存。</span></p>' +
    '<div class="key-reveal"><div class="grow"><code>' + esc(key) + '</code></div><button class="btn primary sm" data-global="copy-revealed">' + icon('copy') + '<span>复制</span></button></div>' +
    '<div class="small muted">调用记录会按 Key 计入「用量统计」。</div>',
    '<button class="btn primary" data-nav="users">前往 Key 管理中心</button>');
  state._revealedKey = key;
}

function bindEvents() {
  $$('.nav-item').forEach(el => el.addEventListener('click', e => {
    if (el.tagName === 'A') e.preventDefault();
    navigate(el.getAttribute('data-page'));
  }));
  $('#btnRefresh').addEventListener('click', () => navigate(state.page));
  $('#btnUpdate').addEventListener('click', async () => {
    const info = await checkUpdate(true);
    if (!info) return;
    // 有新版：打开独立更新页；已是最新：toast 提示即可（反馈更轻，不打扰当前页面）
    if (info.update_available) showUpdateModal(info);
    else toast('当前已是最新版本', 'ok');
  });
  const brandNew = $('#brandNew');
  if (brandNew) brandNew.addEventListener('click', async () => {
    const info = await checkUpdate(true);
    if (info && info.update_available) showUpdateModal(info);
  });
  $('#topAccount').addEventListener('click', () => navigate('account'));
  $('#modalClose').addEventListener('click', closeModal);
  $('#modal').addEventListener('click', e => { if (e.target === $('#modal')) closeModal(); });

  const gateSubmit = async () => {
    const value = $('#gateInput').value || '';
    if (value.length < 6) { $('#gateError').textContent = '管理密码至少 6 位'; return; }
    if (isGateSetup()) {
      const confirm = $('#gateConfirm').value || '';
      if (value !== confirm) { $('#gateError').textContent = '两次输入的密码不一致'; return; }
      try {
        const out = await api('/admin/api/auth/setup', { method: 'POST', body: { password: value } });
        setToken(out.token);
        hideGate();
        navigate(state.page);
        if (out.default_key) showDefaultKeyModal(out.default_key);
        else toast('管理密码已设置', 'ok');
      } catch (e) { $('#gateError').textContent = e.message || '设置失败'; }
      return;
    }
    try {
      const login = await api('/admin/api/auth/login', { method: 'POST', body: { password: value } });
      setToken(login.token);
      $('#gateInput').value = '';
      hideGate();
      navigate(state.page);
      toast('登录成功', 'ok');
    } catch (e) { $('#gateError').textContent = e.message || '密码错误'; }
  };
  $('#gateBtn').addEventListener('click', gateSubmit);
  ['#gateInput', '#gateConfirm'].forEach(sel => $(sel).addEventListener('keydown', e => { if (e.key === 'Enter') gateSubmit(); }));
  installPointerGuards();

  document.addEventListener('click', e => {
    if (e.target.closest('[data-modal-close]')) { closeModal(); return; }
    if (e.target.closest('#cloudNoticeClose')) {
      state.cloudNoticeDismissed = true;
      updateCloudNotice();
      return;
    }
    const nav = e.target.closest('[data-nav]');
    if (nav) {
      closeModal();
      // 支持带标签页/定位字段的跳转（如 data-nav="settings" data-settings-tab="env" → 设置·运行环境）
      const tab = nav.getAttribute('data-settings-tab');
      if (tab) state.settingsTab = tab;
      const focus = nav.getAttribute('data-settings-focus');
      if (focus) state.settingsFocus = focus;
      navigate(nav.getAttribute('data-nav'));
      return;
    }
    const g = e.target.closest('[data-global]');
    if (!g) return;
    const act = g.getAttribute('data-global');
    if (act === 'cloud-login') openCloudLogin();
    else if (act === 'cloud-sync') account.syncCloud();
    else if (act === 'copy-input') {
      const input = g.closest('.copy-box')?.querySelector('input');
      if (input) copyText(input.value, '已复制');
    } else if (act === 'copy-endpoint') {
      // 界面不展示地址；复制时再注入当前来源地址
      const url = g.getAttribute('data-url') || (location.origin.replace(/\/+$/, '') + '/');
      copyText(url, '接口地址已复制');
    } else if (act === 'copy-access-curl') {
      copyText(fillBaseUrl(((state.data.access || {}).snippets || {}).curl_infer || '', location.origin), '示例已复制');
    } else if (act === 'copy-code') {
      // 通用代码示例复制：展示文本保持占位符，复制时替换为当前地址
      const tpl = g.getAttribute('data-copy-text') || '';
      copyText(fillBaseUrl(tpl, location.origin), '示例已复制');
    } else if (act === 'copy-revealed') {
      copyText(state._revealedKey || '', '密钥已复制');
    } else if (act === 'reload') location.reload();
  });
}

async function boot() {
  bindEvents();
  let authStatus = null;
  try { authStatus = await api('/admin/api/auth/status'); }
  catch (e) { console.warn('鉴权状态获取失败', e); }
  if (authStatus && authStatus.setup_required) {
    setToken('');
    showGate('', true);
    return;
  }
  if (!getToken()) { showGate(''); return; }
  let who = null;
  try {
    who = await api('/admin/api/whoami');
    hideGate();
  } catch (e) {
    console.warn('whoami 失败', e);
    if (e.status === 401) { setToken(''); showGate('管理密码无效或已过期，请重新输入'); return; }
  }
  if (who && who.version) $('#brandVersion').textContent = who.version;
  initUpdateNotice();
  checkUpdate();
  startUpdateNotify();
  refreshCloudStatus();
  const urlPage = new URLSearchParams(location.search).get('page');
  const saved = state.nav.page || localStorage.getItem('rs_admin_page');
  if (urlPage && document.querySelector('.nav-item[data-page="' + urlPage + '"]')) state.page = urlPage;
  else if (saved && document.querySelector('.nav-item[data-page="' + saved + '"]')) state.page = saved;
  navigate(state.page);
}

// 模块脚本在 DOM 解析完成后立即执行：先恢复导航折叠状态，避免首帧闪动
initNav();
document.addEventListener('DOMContentLoaded', boot);
