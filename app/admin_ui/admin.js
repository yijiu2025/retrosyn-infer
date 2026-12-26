/* RetroSyn Infer 管理后台（纯原生 JS，无构建） */
(function () {
  'use strict';

  var state = {
    page: 'overview',
    token: localStorage.getItem('rs_admin_token') || '',
    timer: null,
    loading: false,
    data: {},
    nav: {},
    // 各页临时状态
    usagePeriod: 'today',
    jobsFilter: { status: '', kind: '', source: '' },
    jobsExpanded: {},
    logsLevel: '',
    modelsLoadedAt: 0,
    // 自动刷新防抖：相同数据不重绘 DOM，交互进行中也不重绘（避免按钮按不到）
    sig: {},
    pointer: { down: false, lastUp: 0, x: -1, y: -1 },
    pendingPaint: false,
    modelBusy: {},
    loadingKeys: {},
    reqSeq: {},
    docsTab: 'models',
    docsMode: 'search',
    cloud: null,
    cloudDevice: null,
    cloudPollTimer: null,
    curlMode: 'predict'
  };

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var $$ = function (sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); };

  function esc(s) {
    if (s === null || s === undefined) return '';
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function num(v) { var n = Number(v); return isFinite(n) ? n : 0; }
  function fmtInt(n) { n = num(n); return n.toLocaleString('zh-CN'); }
  function fmtNum(n) { n = num(n); return n >= 100 ? n.toFixed(0) : (Math.round(n * 10) / 10).toString(); }
  function fmtMs(ms) {
    ms = num(ms);
    if (ms <= 0) return '—';
    if (ms < 1000) return Math.round(ms) + ' ms';
    if (ms < 60000) return (ms / 1000).toFixed(1) + ' s';
    return (ms / 60000).toFixed(1) + ' min';
  }
  function fmtBytes(b) {
    b = num(b);
    if (b <= 0) return '—';
    var units = ['B', 'KB', 'MB', 'GB', 'TB'];
    var i = 0;
    while (b >= 1024 && i < units.length - 1) { b /= 1024; i++; }
    return (b >= 100 ? b.toFixed(0) : b.toFixed(1)) + ' ' + units[i];
  }
  function fmtPct(v, digits) { v = num(v); return (v * 100).toFixed(digits === undefined ? 1 : digits) + '%'; }
  function fmtTime(ts) {
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    var p = function (x) { return x < 10 ? '0' + x : '' + x; };
    return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }
  function fmtTimeShort(ts) {
    if (!ts) return '—';
    var d = new Date(ts * 1000);
    var p = function (x) { return x < 10 ? '0' + x : '' + x; };
    return p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }
  function fmtAgo(ts) {
    if (!ts) return '—';
    var s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return Math.max(1, Math.floor(s)) + ' 秒前';
    if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
    if (s < 86400) return Math.floor(s / 3600) + ' 小时前';
    return Math.floor(s / 86400) + ' 天前';
  }
  function fmtDuration(sec) {
    sec = num(sec);
    if (!sec) return '—';
    if (sec < 60) return sec.toFixed(1) + ' 秒';
    return Math.floor(sec / 60) + ' 分 ' + Math.round(sec % 60) + ' 秒';
  }

  var MODEL_STATE = {
    ready: { label: '已就绪', cls: 'green', dot: 'green' },
    loading: { label: '加载中', cls: 'blue', dot: 'blue' },
    unloaded: { label: '未加载', cls: '', dot: '' },
    failed: { label: '加载失败', cls: 'red', dot: 'red' },
    unavailable: { label: '未安装', cls: 'orange', dot: 'orange' }
  };
  var JOB_STATUS = {
    queued: { label: '排队中', cls: 'purple' },
    running: { label: '执行中', cls: 'blue' },
    done: { label: '已完成', cls: 'green' },
    failed: { label: '失败', cls: 'red' },
    cancelled: { label: '已取消', cls: '' }
  };
  var PROVIDER_STATUS = {
    disabled: { label: '未启用', cls: '' },
    unconfigured: { label: '待配置', cls: 'orange' },
    connecting: { label: '连接中', cls: 'blue' },
    online: { label: '在线', cls: 'green' },
    unsupported: { label: '后台未支持', cls: 'orange' },
    unauthorized: { label: 'Token 无效', cls: 'red' },
    offline: { label: '离线', cls: 'red' },
    error: { label: '异常', cls: 'red' }
  };

  // ------------------------------------------------------------------ 基础 UI
  function toast(msg, kind) {
    var el = $('#toast');
    el.textContent = msg;
    el.className = 'toast ' + (kind || '');
    el.classList.remove('hidden');
    clearTimeout(toast._t);
    toast._t = setTimeout(function () { el.classList.add('hidden'); }, kind === 'error' ? 4200 : 2400);
  }

  function openModal(title, bodyHtml, footHtml) {
    $('#modalTitle').textContent = title;
    $('#modalBody').innerHTML = bodyHtml;
    $('#modalFoot').innerHTML = footHtml || '<button class="btn" onclick="closeModal()">关闭</button>';
    $('#modal').classList.remove('hidden');
  }
  function closeModal() { $('#modal').classList.add('hidden'); stopCloudPolling(); }
  window.closeModal = closeModal;

  function copyText(text, okMsg) {
    var done = function () { toast(okMsg || '已复制', 'ok'); };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, function () { fallbackCopy(text); done(); });
    } else { fallbackCopy(text); done(); }
  }
  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); } catch (e) {}
    document.body.removeChild(ta);
  }
  window.rsCopy = function (text, msg) { copyText(text, msg); };

  function showDefaultKeyModal(key) {
    openModal('默认 API Key 已创建',
      '<p class="muted" style="margin-top:0">管理后台密码已生效。已自动创建一把默认 API Key（仅展示这一次），请复制并配置到主服务环境变量 <code>RETROSIN_INFER_TOKEN</code>，或在「Key 管理中心」新建其它 Key。</p>' +
      '<div class="key-reveal" style="margin-bottom:10px"><div style="flex:1"><code>' + esc(key) + '</code></div><button class="btn primary sm" onclick="rsCopy(' + JSON.stringify(key).replace(/"/g, '&quot;') + ', \'API Key 已复制\')">复制</button></div>' +
      '<div class="small muted">使用方式：请求头携带 <code>Authorization: Bearer ' + esc(key.slice(0, 12)) + '…</code>；调用记录会按 Key 计入「用量管理」。</div>',
      '<button class="btn primary" onclick="closeModal();rsNav(\'users\')">前往 Key 管理中心</button>');
  }

  // ------------------------------------------------------------------ API
  function showGate(message, setup) {
    state.gateSetup = !!setup;
    $('#gateTitle').textContent = setup ? '首次设置管理密码' : '管理后台登录';
    $('#gateDesc').innerHTML = setup
      ? '管理后台需要密码才能进入。请设置管理密码（至少 6 位），同时会自动生成一把默认 API Key 供前端接入。'
      : '请输入管理密码后进入管理后台；忘记密码可在服务器运行 <code>python scripts/reset-admin-password.py --reset</code> 重设，或设置 <code>RETROSIN_ADMIN_TOKEN</code> 覆盖。';
    $('#gateBtn').textContent = setup ? '设置密码并进入' : '登录';
    $('#gateConfirmRow').classList.toggle('hidden', !setup);
    $('#gateError').textContent = message || '';
    $('#tokenGate').classList.remove('hidden');
    setTimeout(function () { var i = $('#gateInput'); if (i) i.focus(); }, 50);
  }
  function hideGate() { $('#tokenGate').classList.add('hidden'); }

  async function api(path, options) {
    options = options || {};
    var headers = { 'Accept': 'application/json' };
    if (state.token) headers['X-Admin-Token'] = state.token;
    if (options.body !== undefined) headers['Content-Type'] = 'application/json';
    var res;
    try {
      res = await fetch(path, {
        method: options.method || 'GET',
        headers: headers,
        body: options.body === undefined ? undefined : JSON.stringify(options.body)
      });
    } catch (e) {
      throw new Error('无法连接模型服务（' + (e && e.message || e) + '）');
    }
    var text = await res.text();
    var data = null;
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = { error: text }; }
    if (!res.ok) {
      var msg = (data && (data.error || data.message)) || ('请求失败 HTTP ' + res.status);
      if (res.status === 401 && path.indexOf('/admin/api/auth/') < 0 && path.indexOf('/admin/api/whoami') < 0) { showGate(msg); }
      var err = new Error(msg);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  // ------------------------------------------------------------------ 启动
  async function boot() {
    bindEvents();
    var authStatus = null;
    try { authStatus = await api('/admin/api/auth/status'); } catch (e) {}
    if (authStatus && authStatus.setup_required) {
      state.token = '';
      showGate('', true);
      return;
    }
    var who = null;
    try {
      who = await api('/admin/api/whoami');
      if (!state.token) { showGate(''); return; }
      hideGate();
    } catch (e) {
      if (e.status === 401) { showGate('管理密码无效或已过期，请重新输入'); return; }
      // 其它错误也继续尝试渲染（会在页面内显示）
    }
    var versionEl = $('#brandVersion');
    if (versionEl && who && who.version) versionEl.textContent = who.version;
    refreshCloudStatus();
    var urlPage = new URLSearchParams(location.search).get('page');
    if (urlPage && document.querySelector('.nav-item[data-page="' + urlPage + '"]')) state.nav.page = urlPage;
    var saved = state.nav.page || localStorage.getItem('rs_admin_page');
    if (saved && document.querySelector('.nav-item[data-page="' + saved + '"]')) state.page = saved;
    renderNav();
    navigate(state.page);
  }

  function bindEvents() {
    $$('.nav-item').forEach(function (el) {
      el.addEventListener('click', function () { navigate(el.getAttribute('data-page')); });
    });
    $('#btnRefresh').addEventListener('click', function () { loadPage(true); });
    $('#topCloud').addEventListener('click', function () { navigate('account'); });
    $('#gateBtn').addEventListener('click', async function () {
      var value = $('#gateInput').value || '';
      if (value.length < 6) { $('#gateError').textContent = '管理密码至少 6 位'; return; }
      if (state.gateSetup) {
        var confirm = $('#gateConfirm').value || '';
        if (value !== confirm) { $('#gateError').textContent = '两次输入的密码不一致'; return; }
        try {
          var out = await api('/admin/api/auth/setup', { method: 'POST', body: { password: value } });
          state.token = out.token;
          localStorage.setItem('rs_admin_token', out.token);
          hideGate();
          navigate(state.page);
          if (out.default_key) {
            showDefaultKeyModal(out.default_key);
          } else {
            toast('管理密码已设置', 'ok');
          }
        } catch (e) { $('#gateError').textContent = e.message || '设置失败'; }
        return;
      }
      try {
        var login = await api('/admin/api/auth/login', { method: 'POST', body: { password: value } });
        state.token = login.token;
        localStorage.setItem('rs_admin_token', login.token);
        $('#gateInput').value = '';
        hideGate();
        navigate(state.page);
        toast('登录成功', 'ok');
      } catch (e) {
        $('#gateError').textContent = e.message || '密码错误';
      }
    });
    $('#gateInput').addEventListener('keydown', function (e) { if (e.key === 'Enter') $('#gateBtn').click(); });
    $('#gateConfirm').addEventListener('keydown', function (e) { if (e.key === 'Enter') $('#gateBtn').click(); });
    $('#modalClose').addEventListener('click', closeModal);
    $('#modal').addEventListener('click', function (e) { if (e.target === $('#modal')) closeModal(); });
    // 指针按下期间禁止替换内容区 DOM：否则 mousedown/mouseup 落在不同节点，click 会丢失
    document.addEventListener('pointerdown', function () { state.pointer.down = true; }, true);
    document.addEventListener('pointerup', function () {
      state.pointer.down = false;
      state.pointer.lastUp = Date.now();
      setTimeout(applyPendingPaint, 500);
    }, true);
    document.addEventListener('pointercancel', function () {
      state.pointer.down = false;
      state.pointer.lastUp = Date.now();
    }, true);
    document.addEventListener('pointermove', function (e) {
      state.pointer.x = e.clientX;
      state.pointer.y = e.clientY;
    }, true);
    // pendingPaint 的兜底补刷：鼠标若一直停在按钮上，pointerup 的单次补刷会跳过
    setInterval(function () {
      if (state.pendingPaint && canPaint()) applyPendingPaint();
    }, 1200);
  }

  function renderNav() {
    $$('.nav-item').forEach(function (el) {
      el.classList.toggle('active', el.getAttribute('data-page') === state.page);
    });
  }

  var PAGE_TITLES = {
    overview: ['概览', '服务状态 · 模型池 · 今日用量 · 云端账号入口'],
    usage: ['用量统计', '按周期查看调用量、耗时、模型分布与 API Key 用量'],
    models: ['模型管理', '多模型常驻 · 按需加载 · 预加载配置'],
    jobs: ['任务中心', 'predict / search 作业队列与历史'],
    account: ['账号与同步', '登录云端账号 · 自动同步积分与算力贡献 · 节点绑定'],
    provider: ['算力共享', '上报后台共享算力（本地 API 优先，共享为辅）'],
    access: ['接入指南', '三步接入 · 接口速查 · curl / JS / Python 示例'],
    users: ['Key 管理', 'API Key 创建/轮换/停用 · 每日配额 · 使用次数'],
    docs: ['接口文档', '模型清单 · 请求参数 · 返回数据格式 · 错误码 · 接入示例'],
    logs: ['运行日志', '模型生命周期 · 共享算力重连 · 云端同步 · 作业失败原因'],
    settings: ['运行环境', '环境变量（只读） · 运行时生效值 · 数据目录']
  };

  function finishPageSwitch(animate) {
    var topbar = $('.topbar');
    if (topbar) topbar.classList.remove('loading');
    if (!state.switching) return;
    state.switching = false;
    var box = $('#content');
    if (!box || !animate) return;
    // 只在首次进入该页（无缓存）时淡入；缓存命中时不做任何布局/动画等待
    box.classList.add('is-entering');
    clearTimeout(finishPageSwitch._t);
    finishPageSwitch._t = setTimeout(function () { box.classList.remove('is-entering'); }, 180);
  }

  function navigate(page) {
    var changed = page !== state.page;
    state.page = page;
    state.nav.page = page;
    localStorage.setItem('rs_admin_page', page);
    renderNav();
    var t = PAGE_TITLES[page] || [page, ''];
    $('#pageTitle').textContent = t[0];
    $('#pageSub').textContent = t[1];
    if (changed) {
      state.switching = true;
      var topbar = $('.topbar');
      if (topbar) topbar.classList.add('loading');
      var box = $('#content');
      if (box) box.classList.remove('is-entering');
      // 缓存优先：切页当帧就渲染上次数据，且记下已绘制签名，
      // 随后接口返回若数据未变则跳过二次整页重绘（切回「概览」不再卡一下）
      if (state.data[page] !== undefined && box) {
        paintData(page, state.data[page]);
        finishPageSwitch(false);
      } else {
        state.sig[page] = '';
        if (box) box.innerHTML = skeletonHtml();
        finishPageSwitch(true);
      }
    }
    Promise.resolve(loadPage(true)).then(
      function () { finishPageSwitch(false); },
      function () { finishPageSwitch(false); }
    );
  }

  function clearTimer() {
    if (state.timer) { clearTimeout(state.timer); state.timer = null; }
  }

  // 数据签名：完全相同就不碰 DOM（静止页面 0 次重绘），显著减少点击丢失与卡顿
  function sigOf(data) {
    try { return JSON.stringify(data); } catch (e) { return ''; }
  }
  function canPaint() {
    // 只在「按下中 / 刚点完 450ms / 正在编辑表单」时暂缓重绘。
    // 单纯把鼠标停在按钮上（如「取消加载」）不应阻塞刷新，否则模型加载完成后
    // 状态会一直不更新，必须手动刷新网页才显示。
    if (state.pointer.down) return false;
    if (Date.now() - state.pointer.lastUp < 450) return false;
    var active = document.activeElement;
    if (active && active !== document.body && $('#content').contains(active) &&
        ['INPUT', 'SELECT', 'TEXTAREA'].indexOf(active.tagName) >= 0) return false;
    return true;
  }
  function paintData(page, data) {
    if (data && data.models) notifyLoadTransitions(data);
    if (page === 'overview') paintOverview(data);
    else if (page === 'usage') paintUsage(data);
    else if (page === 'models') paintModels(data);
    else if (page === 'provider') paintProvider(data);
    else if (page === 'account') paintAccount(data);
    else if (page === 'access') paintAccess(data);
    else if (page === 'jobs') paintJobs();
    else if (page === 'users') paintUsers(data);
    else if (page === 'docs') paintDocs(data);
    else if (page === 'logs') paintLogs(data);
    else if (page === 'settings') paintSettings(data);
    // 侧栏/顶栏状态：优先用带模型计数的数据，否则沿用最近一次概览缓存，避免切页后状态滞后
    if (data && data.model_counts) updateTopbar(data);
    else if (state.data.overview && state.data.overview.model_counts) updateTopbar(state.data.overview);
    state.sig[page] = sigOf(data);
  }

  // 数据签名与当前已绘制内容一致时跳过整页 DOM 重建（避免切页 40ms 内重绘两遍）
  function renderIfChanged(page, data) {
    if (state.sig[page] === sigOf(data)) return;
    paintData(page, data);
  }
  function skeletonHtml() {
    return '<div class="skeleton"><div class="sk-row tall"></div><div class="grid c4" style="margin:14px 0"><div class="sk-row"></div><div class="sk-row"></div><div class="sk-row"></div><div class="sk-row"></div></div><div class="sk-row w70"></div><div class="sk-row"></div><div class="sk-row w45"></div></div>';
  }
  function applyPendingPaint() {
    if (!state.pendingPaint || !canPaint()) return;
    var page = state.page;
    var data = state.data[page];
    if (!data) return;
    state.sig[page] = sigOf(data);
    state.pendingPaint = false;
    paintData(page, data);
  }

  async function loadPage(showLoading) {
    clearTimer();
    state.pendingPaint = false;
    var page = state.page;
    var box = $('#content');
    var seq = (state.reqSeq[page] || 0) + 1;
    state.reqSeq[page] = seq;
    // 仅在内容区为空（首次启动）时显示骨架占位
    if (showLoading && !state.data[page] && !box.textContent.trim()) box.innerHTML = skeletonHtml();
    try {
      if (page === 'overview') await loadOverview(box, showLoading);
      else if (page === 'usage') await loadUsage(box, showLoading);
      else if (page === 'models') await loadModels(box, showLoading);
      else if (page === 'provider') await loadProvider(box, showLoading);
      else if (page === 'account') await loadAccount(box, showLoading);
      else if (page === 'access') await loadAccess(box, showLoading);
      else if (page === 'jobs') await loadJobs(box, showLoading);
      else if (page === 'users') await loadUsers(box, showLoading);
      else if (page === 'docs') await loadDocs(box, showLoading);
      else if (page === 'logs') await loadLogs(box, showLoading);
      else if (page === 'settings') await loadSettings(box, showLoading);
      if (seq !== state.reqSeq[page] || state.page !== page) return;
    } catch (e) {
      if (seq !== state.reqSeq[page] || state.page !== page) return;
      if (e.status === 401) return;
      box.innerHTML = '<div class="card"><div class="banner err">加载失败：' + esc(e.message) + '</div><button class="btn" onclick="location.reload()">重试</button></div>';
    }
    // 自动刷新（只对实时页面；加载中 1.2s，平时 5~8s，配合数据去重 + 交互保护）
    var anyLoading = ((state.data[page] && state.data[page].models) || []).some(function (m) { return m.state === 'loading'; });
    if (page === 'overview' || page === 'models' || page === 'provider' || page === 'jobs') {
      state.timer = setTimeout(function () { if (state.page === page && !document.hidden) silentRefresh(); }, anyLoading ? 1200 : 5000);
    } else if (page === 'logs') {
      state.timer = setTimeout(function () { if (state.page === page && !document.hidden) silentRefresh(); }, 8000);
    }
  }

  // 静默刷新：数据无变化或用户正在操作时不动 DOM，只在安全时机重绘
  async function silentRefresh() {
    var page = state.page;
    var interval = page === 'logs' ? 8000 : 5000;
    // 模型加载中缩短到 1.2s，进度条、预计剩余时间与就绪状态都能及时看到
    if ((page === 'models' || page === 'overview') && state.data[page] && (state.data[page].models || []).some(function (m) { return m.state === 'loading'; })) interval = 1200;
    var seq = (state.reqSeq[page] || 0) + 1;
    state.reqSeq[page] = seq;
    try {
      var data = null;
      if (page === 'overview') {
        data = await api('/admin/api/overview');
      } else if (page === 'models') {
        data = await api('/admin/api/models');
      } else if (page === 'provider') {
        data = await api('/admin/api/provider');
      } else if (page === 'jobs') {
        var q = state.jobsFilter;
        data = await api('/admin/api/jobs?status=' + encodeURIComponent(q.status) + '&kind=' + encodeURIComponent(q.kind) + '&source=' + encodeURIComponent(q.source));
      } else if (page === 'logs') {
        data = await api('/admin/api/logs?limit=200&level=' + encodeURIComponent(state.logsLevel));
      }
      // 请求期间切页或发起了新请求 → 丢弃过期响应，避免旧数据覆盖新页面
      if (!data || seq !== state.reqSeq[page] || state.page !== page) return;
      state.data[page] = data;
      if (data && data.models) notifyLoadTransitions(data);
      var sig = sigOf(data);
      if (sig !== state.sig[page]) {
        if (canPaint()) {
          state.sig[page] = sig;
          state.pendingPaint = false;
          paintData(page, data);
        } else {
          // 交互期间只原地更新进度/ETA 文本，绝不替换按钮节点
          patchLiveProgress(data);
          state.pendingPaint = true;
        }
      }
      state.timer = setTimeout(function () { if (state.page === page && !document.hidden) silentRefresh(); }, interval);
    } catch (e) {
      // 静默失败，下次重试
      state.timer = setTimeout(function () { if (state.page === page && !document.hidden) silentRefresh(); }, interval);
    }
  }

  function updateTopbar(ov) {
    if (!ov) return;
    var def = ov.default_model || '—';
    $('#topModel').textContent = '默认模型 ' + def;
    var q = ov.queue || { queued: 0, running: 0 };
    $('#topQueue').textContent = '运行 ' + num(q.running) + ' · 排队 ' + num(q.queued);
    var sideStatus = $('#sideStatus');
    var sideDot = $('#sideDot');
    var counts = ov.model_counts || {};
    if (num(counts.loading) > 0) { sideDot.className = 'dot blue'; sideStatus.textContent = '模型加载中（' + counts.loading + '）'; }
    else if (num(counts.loaded) > 0) { sideDot.className = 'dot green'; sideStatus.textContent = '服务在线 · ' + counts.loaded + ' 个模型就绪'; }
    else if (num(counts.failed) > 0) { sideDot.className = 'dot red'; sideStatus.textContent = '有模型加载失败'; }
    else { sideDot.className = 'dot orange'; sideStatus.textContent = '服务在线 · 无就绪模型'; }
    $('#sideBase').textContent = (ov.service && (ov.service.base_url || '')) || '';
  }

  async function refreshCloudStatus() {
    try {
      var next = await api('/admin/api/cloud/status');
      var changed = JSON.stringify(next) !== JSON.stringify(state.cloud);
      state.cloud = next;
      updateCloudTopbar();
      if (changed) {
        state.sig.overview = '';
        state.sig.provider = '';
        state.sig.account = '';
      }
    } catch (e) { /* 云端状态拉取失败不影响本地管理 */ }
    return state.cloud;
  }

  function updateCloudTopbar() {
    var el = $('#topCloud');
    if (!el || !state.cloud) return;
    var c = state.cloud;
    if (c.logged_in) {
      var name = (c.user && (c.user.name || c.user.username || c.user.uid)) || '已登录';
      el.textContent = '☁ ' + name + ' · 已同步';
      el.className = 'pill pill-btn green';
      el.title = '云端账号已连接，点击管理同步与节点绑定';
    } else {
      el.textContent = '未登录 · 仅本地';
      el.className = 'pill pill-btn orange';
      el.title = '未登录云端账号：本地可用，但贡献与积分无法记录；点击进入登录';
    }
  }

  // ------------------------------------------------------------------ 通用片段
  function statePill(stateName) {
    var m = MODEL_STATE[stateName] || { label: stateName || '未知', cls: '' };
    return '<span class="pill ' + m.cls + '"><span class="dot ' + (m.dot || '') + '"></span>' + esc(m.label) + '</span>';
  }
  function jobPill(status) {
    var m = JOB_STATUS[status] || { label: status || '—', cls: '' };
    return '<span class="pill ' + m.cls + '">' + esc(m.label) + '</span>';
  }
  function modelLabel(ov, key) {
    var list = (ov && ov.models) || [];
    for (var i = 0; i < list.length; i++) if (list[i].key === key) return list[i].label || key;
    return key || '—';
  }
  function barChart(items, opts) {
    // items: [{label, value, tip}]；value 最大值为基准
    opts = opts || {};
    var max = 0;
    items.forEach(function (it) { if (num(it.value) > max) max = num(it.value); });
    if (!items.length) return '<div class="empty">暂无数据</div>';
    return '<div class="bars">' + items.map(function (it) {
      var h = max > 0 ? Math.max(2, Math.round(num(it.value) / max * 100)) : 2;
      return '<div class="bar-col" title="' + esc(it.tip || it.label) + '">' +
        '<div class="bar" style="height:' + h + '%"></div>' +
        '<div class="bar-label">' + esc(it.label) + '</div></div>';
    }).join('') + '</div>';
  }
  function hourBars(hours) {
    var max = 0;
    hours.forEach(function (v) { if (v > max) max = v; });
    return '<div class="hour-bars">' + hours.map(function (v, i) {
      var h = max > 0 ? Math.max(2, Math.round(v / max * 100)) : 2;
      return '<div class="hb" style="height:' + h + '%" title="' + i + ':00 · ' + v + ' 次"></div>';
    }).join('') + '</div>' +
      '<div class="small muted" style="display:flex;justify-content:space-between;margin-top:4px"><span>0 时</span><span>6 时</span><span>12 时</span><span>18 时</span><span>23 时</span></div>';
  }
  function fmtEta(sec) {
    var s = Math.max(0, Math.round(num(sec)));
    if (!s) return '即将完成';
    if (s < 60) return '约 ' + s + ' 秒';
    return '约 ' + Math.floor(s / 60) + ' 分 ' + (s % 60) + ' 秒';
  }
  function loadingLabel(m) {
    return (m.phase || '加载中') + ' · ' + num(m.progress).toFixed(0) + '%' +
      (m.eta_seconds ? ' · 预计还需 ' + fmtEta(m.eta_seconds) : '') +
      (m.elapsed ? ' · 已用 ' + num(m.elapsed).toFixed(0) + 's' : '');
  }
  function modelProgress(m) {
    if (m.state === 'loading') {
      return '<div class="progress"><i style="width:' + Math.max(3, Math.min(100, num(m.progress))) + '%"></i></div>' +
        '<div class="small muted live-card-phase" style="margin-top:4px" title="预计时间按历史加载耗时与实时进度估算，非精确值">' + esc(loadingLabel(m)) + '</div>';
    }
    if (m.state === 'failed') {
      return '<div class="progress red"><i style="width:100%"></i></div><div class="small" style="color:var(--red);margin-top:4px">' + esc(m.error || '加载失败') + '</div>';
    }
    return '';
  }
  // 交互期间不重建 DOM，但原地更新进度/阶段/ETA 文本，保证加载过程始终可见
  function patchLiveProgress(data) {
    var models = (data && data.models) || [];
    models.forEach(function (m) {
      var byKey = String(m.key).replace(/[^a-zA-Z0-9_-]/g, '');
      var tr = $('#ovModelPool tr[data-live-key="' + byKey + '"]');
      if (tr) {
        var bar = $('.live-bar i', tr);
        if (bar && m.state === 'loading') bar.style.width = Math.max(3, Math.min(100, num(m.progress))) + '%';
        var ph = $('.live-phase', tr);
        if (ph && m.state === 'loading') ph.textContent = loadingLabel(m);
        var pill = $('.live-pill', tr);
        if (pill) pill.innerHTML = statePill(m.state);
        var sec = $('.live-loadsec', tr);
        if (sec) sec.textContent = m.state === 'ready' ? fmtDuration(m.load_seconds) : (m.state === 'loading' ? num(m.elapsed).toFixed(0) + 's…' : '—');
      }
      var card = $('#mdCards .model-card[data-live-key="' + byKey + '"]');
      if (card) {
        var cbar = $('.progress > i', card);
        if (cbar && m.state === 'loading') cbar.style.width = Math.max(3, Math.min(100, num(m.progress))) + '%';
        var cph = $('.live-card-phase', card);
        if (cph && m.state === 'loading') cph.textContent = loadingLabel(m);
      }
    });
  }
  function notifyLoadTransitions(data) {
    ((data && data.models) || []).forEach(function (m) {
      var prev = state.loadingKeys[m.key];
      if (prev && m.state !== 'loading') {
        if (m.state === 'ready') toast(m.label + ' 已就绪（用时 ' + fmtDuration(m.load_seconds) + '）', 'ok');
        else if (m.state === 'failed') toast(m.label + ' 加载失败：' + (m.error || '未知原因'), 'error');
        delete state.loadingKeys[m.key];
      } else if (m.state === 'loading') {
        state.loadingKeys[m.key] = true;
      }
    });
  }
  function modelMetaLine(m) {
    var parts = [];
    parts.push('<span>目录 <b class="mono">' + esc(m.dirname) + '</b></span>');
    if (m.installed) {
      parts.push('<span>大小 <b>' + fmtBytes(m.size_bytes) + '</b></span>');
      parts.push('<span>预估内存 <b>~' + fmtNum(m.est_memory_gb) + ' GB</b></span>');
      parts.push('<span title="仅供网关在本机内部调用，客户端无需访问此端口">内部端口 <b>' + m.port + '</b>（不对外）</span>');
    }
    return '<div class="model-meta">' + parts.join('') + '</div>';
  }
  function modelExtraLine(m) {
    var parts = [];
    if (m.state === 'ready') {
      parts.push('<span>启动耗时 <b>' + fmtDuration(m.load_seconds) + '</b></span>');
      parts.push('<span>调用耗时 <b>' + (m.last_call_ms ? fmtMs(m.last_call_ms) : '—') + '</b></span>');
      parts.push('<span>已常驻 <b>' + fmtAgo(m.loaded_at) + '</b></span>');
      parts.push('<span>最近使用 <b>' + (m.last_used_at ? fmtAgo(m.last_used_at) : '—') + '</b></span>');
      parts.push('<span>PID <b>' + esc(m.pid || '—') + '</b></span>');
      if (m.inflight) parts.push('<span class="pill blue">执行中 ' + m.inflight + '</span>');
    }
    if (!parts.length) return '';
    return '<div class="model-meta">' + parts.join('') + '</div>';
  }
  var ACT_BUSY_LABEL = {
    load: '加载请求中…', unload: '卸载中…', default: '设置中…', reset: '重置中…'
  };
  function modelActBtn(act, key, label, cls, extraDisabled) {
    var busy = state.modelBusy[key];
    var isThis = busy === act;
    var dis = (busy || extraDisabled) ? ' disabled' : '';
    return '<button class="btn ' + cls + ' sm" data-act="' + act + '" data-key="' + esc(key) + '"' + dis + '>' +
      esc(isThis ? (ACT_BUSY_LABEL[act] || '处理中…') : label) + '</button>';
  }
  function modelCardHtml(m, opts) {
    opts = opts || {};
    var badges = [];
    if (m.default) badges.push('<span class="pill blue">默认</span>');
    if (m.preload) badges.push('<span class="pill purple" title="预加载：网关启动时自动在后台加载并常驻的模型，避免首次调用等待；不预加载的模型需手动加载，未启动时调用会直接报错">预加载</span>');
    if (opts.primary === m.key) badges.push('<span class="pill green" title="按当前 CPU / 内存 / 显存实时评估的首选模型">' + (opts.rec && opts.rec.can_run_now ? '硬件推荐' : '硬件推荐（资源不足）') + '</span>');
    if (opts.available) badges.push('<span class="pill blue" title="已启动，GET /v1/models/available 会返回，可直接通过 model 参数调用">可调用</span>');
    if (opts.rec && !opts.rec.can_run_now && m.installed) {
      badges.push('<span class="pill red" title="' + esc(opts.rec.reason) + '">资源不足</span>');
    }
    var isForward = m.tier === 'forward';
    if (isForward) badges.push('<span class="pill purple">独立进程</span>');
    var actions = '';
    if (m.state === 'unloaded' || m.state === 'failed') {
      actions += modelActBtn('load', m.key, m.state === 'failed' ? '重试加载' : '加载', 'primary', !m.installed);
    }
    if (m.state === 'ready' || m.state === 'loading') {
      actions += modelActBtn('unload', m.key, m.state === 'loading' ? '取消加载' : '卸载', 'danger', false);
    }
    if (m.state === 'failed') {
      actions += modelActBtn('reset', m.key, '重置状态', '', false);
    }
    if (m.installed && !m.default && !isForward) {
      actions += modelActBtn('default', m.key, '设为默认', '', false);
    }
    var loadInfo = '';
    if (m.state === 'ready') loadInfo = '<div class="small muted">' + fmtDuration(m.load_seconds) + ' 加载 · ' + fmtAgo(m.loaded_at) + '常驻</div>';
    return '<div class="model-card ' + esc(m.state) + '" data-live-key="' + esc(m.key.replace(/[^a-zA-Z0-9_-]/g, '')) + '">' +
      '<div class="model-head"><div><div class="model-name">' + esc(m.label) + ' ' + badges.join(' ') + '</div><div class="model-key mono">' + esc(m.key) + '</div></div>' + statePill(m.state) + '</div>' +
      '<div class="model-desc">' + esc(m.desc) + '</div>' +
      modelProgress(m) +
      modelMetaLine(m) + modelExtraLine(m) + loadInfo +
      '<div class="btn-row">' + actions + '</div>' +
      '</div>';
  }

  // ------------------------------------------------------------------ 云端账号 · 接入指南（公共片段）
  function cloudBannerHtml() {
    var c = state.cloud || { logged_in: false };
    if (c.logged_in) {
      var u = c.user || {};
      var name = u.name || u.username || u.uid || '已登录';
      var cred = c.credits || {};
      var contrib = c.contribution || {};
      return '<div class="cloud-hero">' +
        '<div><div class="cloud-hero-title"><span class="pill green">已登录云端</span>' + esc(name) + ' · 共享数据自动同步</div>' +
        '<div class="cloud-hero-desc">算力池 ' + fmtNum(cred.earn_balance) + ' 分 · 购买池 ' + fmtNum(cred.purchased_balance) +
        ' 分 · 贡献积分 ' + fmtNum(contrib.credits) + ' 分 · 完成 ' + fmtInt(contrib.done_jobs) + ' 单' +
        (c.synced_at ? ' · 最近同步 ' + fmtAgo(c.synced_at) : '') +
        (c.last_error ? ' <span style="color:var(--red)">同步提示：' + esc(c.last_error) + '</span>' : '') + '</div></div>' +
        '<div class="cloud-hero-actions"><button class="btn sm" onclick="rsNav(\'account\')">账号与同步</button>' +
        '<button class="btn sm primary" onclick="rsCloudSync()">立即同步</button></div></div>';
    }
    return '<div class="cloud-hero offline">' +
      '<div><div class="cloud-hero-title"><span class="pill orange">仅本地模式</span>未登录云端账号，数据无法记录到云端</div>' +
      '<div class="cloud-hero-desc">本地推理可正常使用；登录后可自动同步积分、算力贡献与节点数据，并把提供算力的收益记入账号。开启「算力共享」前推荐先登录。</div></div>' +
      '<div class="cloud-hero-actions"><button class="btn primary sm" onclick="rsCloudLogin()">登录云端账号</button>' +
      '<button class="btn sm" onclick="rsNav(\'account\')">查看详情</button></div></div>';
  }

  function accessGuideHtml(a) {
    var baseUrl = a.base_url || location.origin;
    var defaultModel = a.default_model || '—';
    var availableModels = (a.models || []).join(' / ') || '无';
    var keyList = a.users || [];
    var keyHintHtml = keyList.length
      ? '<div class="tag-row">' + keyList.map(function (k) {
          return '<span class="pill" title="' + esc(k.name) + '">' + esc(k.name) + ' · ' + esc(k.hint) + '</span>';
        }).join('') + '</div>'
      : '<span class="muted">尚未创建 API Key，请到「Key 管理」新建</span>';
    var curlPredict = 'curl -X POST ' + baseUrl + '/v1/infer \\\n' +
      '  -H "Authorization: Bearer <你的API Key>" \\\n' +
      '  -H "Content-Type: application/json" \\\n' +
      '  -d \'{"mode": "predict", "model": "' + defaultModel + '", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "num_results": 5}\'';
    var curlSearch = 'curl -X POST ' + baseUrl + '/v1/infer \\\n' +
      '  -H "Authorization: Bearer <你的API Key>" \\\n' +
      '  -H "Content-Type: application/json" \\\n' +
      '  -d \'{"mode": "search", "model": "' + defaultModel + '", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "max_routes": 3, "time_limit": 60}\'';
    var endpoints = [
      ['GET', '/v1/models/available', '获取已启动模型（调用前先确认）'],
      ['GET', '/v1/hardware', '实时硬件与模型推荐'],
      ['POST', '/v1/infer', '统一入口：mode=predict / search / feasibility / forward'],
      ['POST', '/v1/predict · /v1/search · /v1/forward', '兼容别名'],
      ['POST', '/v1/jobs', '异步作业提交'],
      ['GET', '/v1/jobs/{id}/events', 'SSE 进度流'],
      ['GET', '/v1/models', '模型列表与状态']
    ];
    var endpointRows = endpoints.map(function (e) {
      return '<div class="endpoint-row"><span class="api-code">' + e[0] + '</span><span class="mono">' + esc(e[1]) + '</span><span class="muted">' + esc(e[2]) + '</span></div>';
    }).join('');
    var snippets = a.snippets || {};
    var titles = {
      curl_infer: 'curl · 统一入口 /v1/infer',
      curl_predict: 'curl · 单步预测 /v1/predict',
      curl_search: 'curl · 多步搜索（默认预设）',
      curl_search_cli: 'curl · 多步搜索（fast 预设 · 上游等价）',
      js_fetch: 'JavaScript fetch',
      python: 'Python requests'
    };
    var snippetBlocks = Object.keys(snippets).map(function (k) {
      return '<div class="card"><div class="card-head"><h3 class="card-title">' + (titles[k] || k) + '</h3><button class="btn sm" data-copy-snip="' + esc(k) + '">复制</button></div><pre>' + esc(snippets[k]) + '</pre></div>';
    }).join('');

    return '<div class="card"><div class="card-head"><h3 class="card-title">接入信息 · 三步完成配置</h3><div class="btn-row">' +
      '<span class="card-sub">配好 Base URL + API Key + 模型名即可像大模型 API 一样调用</span>' +
      '<button class="btn sm ghost" onclick="rsNav(\'docs\')">完整接口文档 →</button></div></div>' +
      '<div class="access-steps">' +
        '<div class="access-step"><div class="access-step-head"><span class="access-step-title"><i class="access-step-num">1</i>Base URL</span><span class="pill blue">本机服务</span></div>' +
          '<div class="access-step-body"><div class="copy-box"><input readonly value="' + esc(baseUrl) + '" onclick="this.select()"><button class="btn sm" onclick="rsCopy(' + JSON.stringify(baseUrl).replace(/"/g, '&quot;') + ')">复制</button></div>' +
          '<span class="muted">填到 RetroSyn 前端「模型设置 → 接口地址」</span></div></div>' +
        '<div class="access-step"><div class="access-step-head"><span class="access-step-title"><i class="access-step-num">2</i>API Key</span><button class="btn sm ghost" onclick="rsNav(\'users\')">Key 管理 →</button></div>' +
          '<div class="access-step-body"><div style="margin-bottom:6px">' + (a.auth_required ? '<span class="pill green">强制鉴权</span> <span class="muted">所有 /v1 请求需带 Bearer Key</span>' : '<span class="pill orange">仅本机免 Key</span> <span class="muted">远程调用需带 Key</span>') + '</div>' + keyHintHtml + '</div></div>' +
        '<div class="access-step"><div class="access-step-head"><span class="access-step-title"><i class="access-step-num">3</i>模型</span><button class="btn sm ghost" onclick="rsNav(\'models\')">模型管理 →</button></div>' +
          '<div class="access-step-body"><div style="margin-bottom:6px"><span class="pill blue">' + esc(defaultModel) + '</span> <span class="muted">默认模型</span></div>' +
          '<div>已启动可调用：<strong>' + esc(availableModels) + '</strong></div>' +
          '<span class="muted">未启动模型直接报错，不自动加载；启动/卸载仅限管理后台</span></div></div>' +
      '</div>' +
      '<details class="access-fold"><summary>接口速查（7 个常用端点）</summary><div class="endpoint-list">' + endpointRows + '</div></details>' +
      '<details class="access-fold" open><summary>curl 快速示例</summary>' +
        '<div class="curl-bar"><div class="doc-tabs">' +
          '<button class="doc-tab active" data-curl-tab="predict">单步预测</button>' +
          '<button class="doc-tab" data-curl-tab="search">多步搜索</button>' +
        '</div><div class="btn-row">' +
          '<button class="btn sm" data-curl-pane="predict" onclick="rsCopy(' + JSON.stringify(curlPredict).replace(/"/g, '&quot;') + ')">复制预测示例</button>' +
          '<button class="btn sm" data-curl-pane="search" style="display:none" onclick="rsCopy(' + JSON.stringify(curlSearch).replace(/"/g, '&quot;') + ')">复制搜索示例</button>' +
        '</div></div>' +
        '<div data-curl-pane="predict"><pre class="docspre">' + esc(curlPredict) + '</pre></div>' +
        '<div data-curl-pane="search" style="display:none"><pre class="docspre">' + esc(curlSearch) + '</pre></div>' +
      '</details></div>' +
      '<div class="grid c2" style="margin-top:14px">' + snippetBlocks + '</div>';
  }

  async function loadAccess() {
    var data = await api('/admin/api/access');
    if (state.page !== 'access') return;
    state.data.access = data;
    renderIfChanged('access', data);
  }

  function paintAccess(data) {
    var box = $('#content');
    if (!box) return;
    if (!$('#acRoot')) {
      box.innerHTML = '<div id="acRoot"></div>';
      var root = $('#acRoot');
      root.addEventListener('click', function (e) {
        var tabBtn = e.target.closest('[data-curl-tab]');
        if (tabBtn) {
          var mode = tabBtn.getAttribute('data-curl-tab');
          root.querySelectorAll('[data-curl-tab]').forEach(function (b) { b.classList.toggle('active', b.getAttribute('data-curl-tab') === mode); });
          root.querySelectorAll('[data-curl-pane]').forEach(function (p) { p.style.display = p.getAttribute('data-curl-pane') === mode ? '' : 'none'; });
          return;
        }
        var btn = e.target.closest('[data-copy-snip]');
        if (!btn) return;
        var key = btn.getAttribute('data-copy-snip');
        var snippets = (state.data.access && state.data.access.snippets) || {};
        copyText(snippets[key] || '', '示例已复制');
      });
    }
    paintZone('#acRoot', accessGuideHtml(data || {}));
  }

  // ------------------------------------------------------------------ 云端账号登录与同步
  function stopCloudPolling() {
    if (state.cloudPollTimer) { clearInterval(state.cloudPollTimer); state.cloudPollTimer = null; }
    if (typeof stopSsoLogin === 'function') stopSsoLogin();
  }

  function renderCloudDeviceStage(out) {
    var start = $('#clStart');
    if (start) { start.disabled = true; start.textContent = '已获取验证码'; }
    var stage = $('#clStage');
    if (!stage) return;
    stage.innerHTML = '<div class="sep"></div>' +
      '<div style="font-size:12.5px;color:var(--text-2)">请在浏览器打开下方地址，登录 RetroSyn 后输入验证码并确认授权（10 分钟内有效）：</div>' +
      '<div class="user-code">' + esc(out.user_code) + '</div>' +
      '<div class="btn-row" style="margin-bottom:10px">' +
        '<a class="btn primary sm" href="' + esc(out.verification_uri) + '" target="_blank" rel="noopener">打开验证页面 ↗</a>' +
        '<button class="btn sm" onclick="rsCopy(' + JSON.stringify(out.verification_uri).replace(/"/g, '&quot;') + ')">复制验证链接</button>' +
      '</div>' +
      '<div id="clStatus" class="small muted">等待授权中…（每 ' + out.interval + ' 秒自动检查）</div>';
  }

  function startCloudPolling(deviceCode, interval) {
    stopCloudPolling();
    var poll = async function () {
      try {
        var out = await api('/admin/api/cloud/device/poll', { method: 'POST', body: { device_code: deviceCode } });
        if (out.status === 'authorized') {
          stopCloudPolling();
          state.cloud = out;
          updateCloudTopbar();
          closeModal();
          toast('已登录 ' + ((out.user && (out.user.name || out.user.username)) || '云端账号') + '，共享数据已同步', 'ok');
          if (state.page === 'account' || state.page === 'overview' || state.page === 'provider') loadPage(false);
          return;
        }
        if (out.status === 'pending' || out.status === 'slow_down') {
          var st = $('#clStatus');
          if (st) st.textContent = '等待授权中…（若提示 slow_down，将放慢检查频率）';
          return;
        }
        stopCloudPolling();
        var s = $('#clStatus');
        if (s) s.innerHTML = '<span style="color:var(--red)">' + esc(out.message || '授权失败') + '</span>';
        var start = $('#clStart');
        if (start) { start.disabled = false; start.textContent = '重新获取验证码'; }
      } catch (e) {
        stopCloudPolling();
        var s2 = $('#clStatus');
        if (s2) s2.innerHTML = '<span style="color:var(--red)">' + esc(e.message) + '</span>';
      }
    };
    state.cloudPollTimer = setInterval(poll, Math.max(3, interval) * 1000);
  }

  var _ssoHandler = null;
  function stopSsoLogin() {
    if (_ssoHandler) { window.removeEventListener('message', _ssoHandler); _ssoHandler = null; }
  }

  function openCloudLogin() {
    stopCloudPolling();
    stopSsoLogin();
    var clientId = (state.cloud && state.cloud.client_id) || 'retrosyn';
    var url = '/auth/mini-login?client_id=' + encodeURIComponent(clientId) +
      '&appName=' + encodeURIComponent('RetroSyn') + '&lang=zh_cn&rnd=' + Date.now();
    openModal('登录云端账号 · OAuth 2.1 统一登录',
      '<div class="banner info"><div>此处直接加载通用 oauth21 登录界面（邮箱验证码 / 账号密码 / 授权确认），本地不自建登录表单。登录成功后自动同步积分与算力贡献，不签发管理后台会话、不做换签。</div></div>' +
      '<div class="sso-wrap"><div id="ssoLoading" class="sso-loading">正在加载统一登录界面…</div>' +
      '<iframe id="ssoFrame" class="sso-frame" src="' + esc(url) + '" title="OAuth 2.1 统一登录"></iframe></div>' +
      '<div id="clStage"></div>',
      '<button class="btn" id="clDeviceBtn">改用设备码授权</button><button class="btn" onclick="closeModal()">取消</button>');
    var frame = $('#ssoFrame');
    var hideLoading = function () { var l = $('#ssoLoading'); if (l) l.style.display = 'none'; };
    frame.addEventListener('load', function () { setTimeout(hideLoading, 3000); });
    _ssoHandler = async function (event) {
      // 同源 iframe：严格校验 origin + event.source，防止其它窗口伪造登录结果
      if (event.origin !== window.location.origin) return;
      if (!frame || event.source !== frame.contentWindow) return;
      var d = event.data || {};
      if (typeof d !== 'object') return;
      var stage = $('#clStage');
      if (d.type === 'SSO_READY') { hideLoading(); return; }
      if (d.type === 'CHALLENGE_REQUIRED') {
        stage.innerHTML = '<div class="banner warn" style="margin-top:10px">需要人机验证，请在登录界面完成验证后重试。</div>';
        return;
      }
      if (d.type === 'MAX_SESSIONS') {
        stage.innerHTML = '<div class="banner err" style="margin-top:10px">登录设备数已达上限，请先在其它设备退出。</div>';
        return;
      }
      if (d.type === 'SSO_DENIED') {
        stage.innerHTML = '<div class="banner warn" style="margin-top:10px">已取消授权，可重新登录。</div>';
        return;
      }
      if (d.type !== 'LOGIN_SUCCESS') return;
      var payload = d.data || {};
      var access = payload.accessToken || d.token || payload.access_token || '';
      var refresh = payload.refreshToken || payload.refresh_token || '';
      var expires = payload.expiresIn || payload.expires_in || 0;
      if (!access) {
        stage.innerHTML = '<div class="banner err" style="margin-top:10px">登录响应缺少 accessToken，请重试。</div>';
        return;
      }
      stopSsoLogin();
      stage.innerHTML = '<div class="banner info" style="margin-top:10px">登录成功，正在同步云端数据…</div>';
      try {
        var out = await api('/admin/api/cloud/adopt-token', {
          method: 'POST',
          body: {
            access_token: access,
            refresh_token: refresh,
            expires_in: expires,
            server: (state.cloud && state.cloud.server) || ''
          }
        });
        state.cloud = out; updateCloudTopbar();
        closeModal();
        toast('登录成功，云端数据已同步', 'ok');
        loadPage(false);
      } catch (e) {
        stage.innerHTML = '<div class="banner err" style="margin-top:10px">' + esc(e.message) + '</div>';
      }
    };
    window.addEventListener('message', _ssoHandler);
    $('#clDeviceBtn').addEventListener('click', function () { stopSsoLogin(); openCloudDeviceLogin(); });
  }
  window.rsCloudLogin = openCloudLogin;

  function openCloudDeviceLogin() {
    stopCloudPolling();
    var server = (state.cloud && state.cloud.server) || '';
    openModal('设备码授权 · 登录云端账号',
      '<div class="field"><label>云端服务器地址</label><input id="clServer" type="text" value="' + esc(server) + '" placeholder="http://主机:5005">' +
      '<div class="hint">适合无密码输入的场景；在浏览器打开验证页并输入验证码完成授权</div></div>' +
      '<div class="btn-row"><button class="btn primary" id="clStart">获取登录验证码</button>' +
      '<button class="btn" id="clPwdBtn">改用统一登录界面</button></div>' +
      '<div id="clStage"></div>',
      '<button class="btn" onclick="closeModal()">取消</button>');
    $('#clPwdBtn').addEventListener('click', openCloudLogin);
    $('#clStart').addEventListener('click', async function () {
      var btn = $('#clStart');
      btn.disabled = true; btn.textContent = '获取中…';
      try {
        var out = await api('/admin/api/cloud/device/start', { method: 'POST', body: { server: $('#clServer').value.trim() } });
        state.cloudDevice = out;
        renderCloudDeviceStage(out);
        startCloudPolling(out.device_code, out.interval || 5);
      } catch (e) {
        $('#clStage').innerHTML = '<div class="banner err" style="margin-top:10px">' + esc(e.message) + '</div>';
        btn.disabled = false; btn.textContent = '重新获取验证码';
      }
    });
  }
  window.rsCloudDeviceLogin = openCloudDeviceLogin;

  async function syncCloud() {
    try {
      var c = await api('/admin/api/cloud/sync', { method: 'POST' });
      state.cloud = c; updateCloudTopbar();
      toast('云端数据已同步', 'ok');
      if (state.page === 'account' || state.page === 'overview') loadPage(false);
    } catch (e) { toast(e.message, 'error'); }
  }
  window.rsCloudSync = syncCloud;

  async function refreshCloudEndpoint() {
    try {
      var out = await api('/admin/api/cloud/endpoint/refresh', { method: 'POST' });
      state.cloud = out.status;
      updateCloudTopbar();
      toast('已检查最新云端地址：' + state.cloud.server, 'ok');
      loadPage(false);
    } catch (e) { toast(e.message, 'error'); }
  }
  window.rsCloudRefreshEndpoint = refreshCloudEndpoint;

  async function useAutoCloudServer() {
    try {
      state.cloud = await api('/admin/api/cloud/server/auto', { method: 'POST' });
      updateCloudTopbar();
      toast('已恢复自动获取最新云端地址：' + state.cloud.server, 'ok');
      loadPage(false);
    } catch (e) { toast(e.message, 'error'); }
  }
  window.rsCloudAutoServer = useAutoCloudServer;

  async function bindCloudNode() {
    try {
      var out = await api('/admin/api/cloud/node/bind', { method: 'POST' });
      if (!out.ok) { toast(out.message || '节点绑定失败：请先登录并开启共享算力', 'error'); return; }
      toast('已自动绑定云端算力节点令牌', 'ok');
      await refreshCloudStatus();
      loadPage(false);
    } catch (e) { toast(e.message, 'error'); }
  }
  window.rsCloudBindNode = bindCloudNode;

  async function toggleCloudAutoSync() {
    try {
      var c = await api('/admin/api/cloud/auto-sync', { method: 'POST', body: { enabled: !(state.cloud && state.cloud.auto_sync) } });
      state.cloud = c; updateCloudTopbar();
      toast(c.auto_sync ? '已开启自动同步' : '已关闭自动同步', 'ok');
      loadPage(false);
    } catch (e) { toast(e.message, 'error'); }
  }
  window.rsCloudAutoSync = toggleCloudAutoSync;

  function logoutCloud() {
    openModal('退出云端账号',
      '<p style="margin-top:0">退出后本机管理页将切换为<strong>仅本地模式</strong>：云端同步停止，自动绑定的节点令牌会失效，贡献与积分不再记录。</p>' +
      '<p class="muted" style="margin-bottom:0">本地模型推理与 API Key 不受影响。</p>',
      '<button class="btn" onclick="closeModal()">取消</button><button class="btn danger" id="clConfirmOut">确认退出</button>');
    $('#clConfirmOut').addEventListener('click', async function () {
      try {
        var c = await api('/admin/api/cloud/logout', { method: 'POST' });
        state.cloud = c; updateCloudTopbar();
        closeModal();
        toast('已退出云端账号', 'ok');
        loadPage(false);
      } catch (e) { toast(e.message, 'error'); }
    });
  }
  window.rsCloudLogout = logoutCloud;

  // ------------------------------------------------------------------ 账号与同步
  async function loadAccount() {
    var c = await api('/admin/api/cloud/status');
    state.cloud = c;
    updateCloudTopbar();
    if (state.page !== 'account') return;
    state.data.account = c;
    renderIfChanged('account', c);
  }

  function paintAccount(c) {
    var box = $('#content');
    if (!box) return;
    c = c || { logged_in: false };
    var u = c.user || {};
    var cred = c.credits || {};
    var contrib = c.contribution || {};
    var html = '';
    if (!c.logged_in) {
      var ep = c.endpoint || {};
      var autoTag = ep.auto ? '<span class="pill green">自动获取最新地址</span>' : '<span class="pill orange">手动指定</span>';
      html = cloudBannerHtml() +
        '<div class="grid c2">' +
          '<div class="card"><div class="card-head"><h3 class="card-title">登录云端账号</h3><span class="card-sub">通用 OAuth 2.1 登录界面，一次登录长期同步</span></div>' +
            '<div class="banner info" style="margin-bottom:12px"><div>点击下方按钮加载统一的 oauth21 登录界面（邮箱验证码 / 账号密码 / 授权确认），本地不自建表单；登录后令牌仅保存本机 SQLite。</div></div>' +
            '<div class="btn-row"><button class="btn primary" id="acLoginBtn">打开统一登录界面</button>' +
              '<button class="btn sm" id="acDeviceBtn">设备码授权</button></div>' +
            '<div class="sep"></div>' +
            '<div class="kv small"><span class="k">云端地址</span><span>' + autoTag + ' <code>' + esc(c.server || '') + '</code><div class="hint">来源：' + esc(ep.source || '本地缓存') + '，每 5 分钟自动检查更新</div></span>' +
            '<span class="k">地址维护</span><span><div class="btn-row"><button class="btn sm" id="acRefreshEp">↻ 立即检查最新地址</button>' +
              (ep.auto ? '' : '<button class="btn sm" id="acAutoEp">恢复自动获取</button>') + '</div>' +
              '<div class="copy-box" style="margin-top:8px"><input id="acServer" type="text" value="' + esc(c.server || c.default_server || '') + '" placeholder="http://主机:5005"><button class="btn sm" id="acSaveServer">手动指定</button></div>' +
              '<div class="hint">自动获取时，换服务器只需更新固定公开配置文件，所有节点自动切换；手动指定后不再自动跟随</div></span></div>' +
          '</div>' +
          '<div class="card"><div class="card-head"><h3 class="card-title">不登录会怎样？</h3></div>' +
            '<div class="kv small">' +
              '<span class="k">本地推理</span><span><span class="pill green">正常可用</span> 模型加载、预测/搜索、API Key、用量统计全部保留在本机</span>' +
              '<span class="k">云端记录</span><span><span class="pill orange">无法记录</span> 算力贡献、积分收益、节点在线状态不会上报到服务器</span>' +
              '<span class="k">算力共享</span><span>可以开启，但<strong>强烈建议先登录</strong>：否则接单产生的贡献与积分不会归属任何账号</span>' +
              '<span class="k">数据安全</span><span>令牌仅存本机 SQLite，不写入浏览器；退出即停止自动同步与结算</span>' +
            '</div>' +
          '</div>' +
        '</div>';
    } else {
      var name = u.name || u.username || u.uid || '云端用户';
      var initial = String(name).slice(0, 1).toUpperCase();
      var providers = contrib.providers || [];
      var recent = contrib.recent || [];
      var recentRows = recent.length ? recent.map(function (r) {
        return '<tr><td class="small muted">' + esc(r.createdAt || r.created_at || '') + '</td><td>' + esc(r.status || '') + '</td><td>' + esc(r.model || r.kind || '') + '</td><td class="num">' + esc(r.credits || 0) + '</td><td>' + esc(r.error || r.note || '') + '</td></tr>';
      }).join('') : '<tr><td colspan="5"><div class="empty">暂无贡献记录</div></td></tr>';
      html =
        '<div class="cloud-hero">' +
          '<div class="cloud-user"><div class="cloud-avatar">' + esc(initial) + '</div><div>' +
            '<div class="cloud-name">' + esc(name) + ' <span class="pill green">已登录</span> <span class="pill ' + (c.auto_sync ? 'blue' : '') + '">' + (c.auto_sync ? '自动同步中' : '手动同步') + '</span></div>' +
            '<div class="cloud-sub">' + esc(u.email || u.uid || '') + ' · 服务器 ' + esc(c.server) + ' · 最近同步 ' + fmtAgo(c.synced_at) + '</div>' +
          '</div></div>' +
          '<div class="cloud-hero-actions">' +
            '<button class="btn primary sm" id="acSync">↻ 立即同步</button>' +
            '<button class="btn sm" id="acAutoSync">' + (c.auto_sync ? '关闭自动同步' : '开启自动同步') + '</button>' +
            '<button class="btn danger sm" id="acLogout">退出登录</button>' +
          '</div>' +
        '</div>' +
        (c.last_error ? '<div class="banner warn">' + esc(c.last_error) + '</div>' : '') +
        '<div class="grid c4" style="margin-bottom:16px">' +
          '<div class="stat"><div class="stat-label">积分总余额</div><div class="stat-big">' + fmtNum(num(cred.earn_balance) + num(cred.purchased_balance)) + '<small>分</small></div><div class="stat-foot"><span>算力池 <b>' + fmtNum(cred.earn_balance) + '</b></span><span>购买池 <b>' + fmtNum(cred.purchased_balance) + '</b></span></div></div>' +
          '<div class="stat"><div class="stat-label">累计贡献积分</div><div class="stat-big">' + fmtNum(contrib.credits) + '<small>分</small></div><div class="stat-foot"><span>已完成 <b>' + fmtInt(contrib.done_jobs) + '</b> 单</span><span>可疑 <b>' + fmtInt(contrib.suspicious_jobs) + '</b></span></div></div>' +
          '<div class="stat"><div class="stat-label">在线共享节点</div><div class="stat-big">' + fmtInt(contrib.online_providers) + '<small>个</small></div><div class="stat-foot"><span>共享模型 <b>' + esc((contrib.shared_models || []).join(' / ') || '—') + '</b></span></div></div>' +
          '<div class="stat"><div class="stat-label">本机节点绑定</div><div class="stat-big" style="font-size:18px">' +
            (c.provider_bound ? '<span class="pill green">' + (c.provider_bound_mode === 'managed' ? '自动绑定' : '手动配置') + '</span>' : '<span class="pill orange">未绑定</span>') +
            '</div><div class="stat-foot"><span>节点 <b>' + esc(c.node_name || '—') + '</b></span></div></div>' +
        '</div>' +
        '<div class="card"><div class="card-head"><h3 class="card-title">节点令牌与共享算力</h3><div class="btn-row">' +
          '<button class="btn sm primary" id="acBindNode">自动绑定 / 修复节点令牌</button>' +
          '<button class="btn sm" id="acRefreshEp">↻ 检查最新地址</button>' +
          '<button class="btn sm" onclick="rsNav(\'provider\')">前往算力共享 →</button></div></div>' +
          '<div class="kv small"><span class="k">云端地址</span><span>' + (c.endpoint && c.endpoint.auto ? '<span class="pill green">自动获取</span>' : '<span class="pill orange">手动指定</span>') + ' <span class="mono">' + esc(c.server) + '</span> <span class="muted">来源 ' + esc((c.endpoint && c.endpoint.source) || '本地缓存') + '</span></span>' +
          '<span class="k">节点 ID</span><span class="mono">' + esc(c.node_public_id || '尚未自动签发') + '</span>' +
          '<span class="k">绑定方式</span><span>' + (c.provider_bound_mode === 'managed' ? '由当前账号自动签发，贡献自动计入积分' : (c.provider_bound_mode === 'manual' ? '手动填写的 Provider Token' : '未绑定；开启共享算力时会自动签发')) + '</span>' +
          '<span class="k">云端节点</span><span>' + (providers.length ? providers.map(function (p) { return '<span class="pill ' + (p.status === 'online' ? 'green' : '') + '">' + esc(p.name || p.publicId) + ' · ' + esc(p.status || 'offline') + '</span>'; }).join(' ') : '<span class="muted">暂无节点</span>') + '</span>' +
          '<span class="k">同步说明</span><span>每 60 秒自动同步一次账户与贡献；开启共享算力后自动绑定节点令牌并立即重连</span></div></div>' +
        '<div class="card"><div class="card-head"><h3 class="card-title">最近算力贡献</h3><span class="card-sub">来自服务器贡献账本</span></div>' +
          '<div class="table-wrap"><table class="tbl"><thead><tr><th>时间</th><th>状态</th><th>模型 / 类型</th><th class="num">积分</th><th>备注</th></tr></thead><tbody>' + recentRows + '</tbody></table></div></div>';

      setTimeout(function () {
        var b1 = $('#acSync'); if (b1) b1.addEventListener('click', syncCloud);
        var b2 = $('#acAutoSync'); if (b2) b2.addEventListener('click', toggleCloudAutoSync);
        var b3 = $('#acLogout'); if (b3) b3.addEventListener('click', logoutCloud);
        var b4 = $('#acBindNode'); if (b4) b4.addEventListener('click', bindCloudNode);
        var b5 = $('#acRefreshEp'); if (b5) b5.addEventListener('click', refreshCloudEndpoint);
      }, 0);
      box.innerHTML = html;
      return;
    }
    box.innerHTML = html;
      setTimeout(function () {
        var btn = $('#acLoginBtn'); if (btn) btn.addEventListener('click', openCloudLogin);
        var db = $('#acDeviceBtn'); if (db) db.addEventListener('click', openCloudDeviceLogin);
        var rf = $('#acRefreshEp'); if (rf) rf.addEventListener('click', refreshCloudEndpoint);
        var ae = $('#acAutoEp'); if (ae) ae.addEventListener('click', useAutoCloudServer);
        var sv = $('#acSaveServer');
      if (sv) sv.addEventListener('click', async function () {
        try {
          state.cloud = await api('/admin/api/cloud/server', { method: 'POST', body: { url: $('#acServer').value.trim() } });
          updateCloudTopbar();
          toast('服务器地址已保存', 'ok');
          loadPage(false);
        } catch (e) { toast(e.message, 'error'); }
      });
    }, 0);
  }

  // ------------------------------------------------------------------ 概览
  async function loadOverview(box, showLoading) {
    var data = await api('/admin/api/overview');
    if (state.page !== 'overview') return;
    state.data.overview = data;
    renderIfChanged('overview', data);
  }

  // 分区绘制：各区块独立哈希，硬件实时数值变动时只更新硬件卡，不重建整页 DOM
  function paintZone(sel, html) {
    var el = $(sel);
    if (!el) return;
    var sig = hashStr(html);
    if (el.dataset.sig === sig) return;
    el.innerHTML = html;
    el.dataset.sig = sig;
  }

  function paintOverview(ov) {
    var root = $('#ovRoot');
    if (!root) {
      var box = $('#content');
      if (!box) return;
      box.innerHTML = '<div id="ovRoot"><div id="ovStats"></div><div id="ovAccount"></div><div id="ovHw"></div><div id="ovPool"></div><div id="ovCharts"></div></div>';
      root = $('#ovRoot');
      bindOverviewActions();
    }
    var ut = ov.usage_today || {};
    var counts = ov.model_counts || {};
    var svc = ov.service || {};
    var prov = ov.provider || {};
    var provStat = PROVIDER_STATUS[prov.status] || { label: prov.status, cls: '' };
    var weekDaily = ov.usage_week_daily || [];
    var todayStr = new Date().toISOString().slice(0, 10);
    var weekBars = weekDaily.slice(-7).map(function (d) {
      return { label: d.day.slice(5), value: d.count, tip: d.day + '：' + d.count + ' 次' };
    });

    var cards = '' +
      '<div class="grid c4" style="margin-bottom:16px">' +
        '<div class="stat"><div class="stat-label"><span class="dot green"></span>服务与模型池</div>' +
          '<div class="stat-big">' + num(counts.loaded) + '<small>/ ' + (ov.models || []).length + ' 就绪</small></div>' +
          '<div class="stat-foot"><span>加载中 <b>' + num(counts.loading) + '</b></span><span>失败 <b>' + num(counts.failed) + '</b></span><span>未安装 <b>' + num((ov.models || []).filter(function (m) { return !m.installed; }).length) + '</b></span></div></div>' +
        '<div class="stat"><div class="stat-label">今日请求</div>' +
          '<div class="stat-big">' + fmtInt(ut.total) + '<small>次</small></div>' +
          '<div class="stat-foot"><span>成功 <b>' + fmtInt(ut.done) + '</b></span><span>失败 <b>' + fmtInt(ut.failed) + '</b></span><span>成功率 <b>' + fmtPct(ut.success_rate) + '</b></span></div>' +
          '<div class="stat-top-right"><span class="pill">' + (prov.online ? '共享在线' : '仅本地') + '</span></div></div>' +
        '<div class="stat"><div class="stat-label">平均耗时（今日）</div>' +
          '<div class="stat-big">' + fmtMs(ut.avg_ms) + '</div>' +
          '<div class="stat-foot"><span>P95 <b>' + fmtMs(ut.p95_ms) + '</b></span><span>平均排队 <b>' + fmtMs(ut.avg_queue_ms) + '</b></span></div></div>' +
        '<div class="stat"><div class="stat-label">共享算力</div>' +
          '<div class="stat-big" style="font-size:20px">' + (prov.enabled ? esc(provStat.label) : '未启用') + '</div>' +
          '<div class="stat-foot"><span>今日接单 <b>' + num((ov.access || {}).today_requests) + '</b></span><span>节点 <b>' + esc(prov.node_name || '—') + '</b></span></div></div>' +
      '</div>';

    // 模型池列表
    var modelRows = (ov.models || []).map(function (m) {
      var bar = m.state === 'loading'
        ? '<div class="progress live-bar" style="width:140px;display:inline-block;vertical-align:middle"><i style="width:' + Math.max(3, Math.min(100, num(m.progress))) + '%"></i></div> <span class="small muted live-phase" title="预计时间按历史加载耗时与实时进度估算，非精确值">' + esc(loadingLabel(m)) + '</span>'
        : (m.state === 'failed' ? '<span class="small" style="color:var(--red)">' + esc(m.error || '失败') + '</span>' : (m.state === 'ready' ? '<div class="progress green" style="width:140px;display:inline-block;vertical-align:middle"><i style="width:100%"></i></div> <span class="small muted">已常驻</span>' : '<span class="small muted">—</span>'));
      var actions = '';
      if (m.state === 'unloaded' || m.state === 'failed') actions += '<button class="btn sm primary" data-ov-act="load" data-key="' + esc(m.key) + '"' + (m.installed ? '' : ' disabled') + '>加载</button>';
      if (m.state === 'ready' || m.state === 'loading') actions += '<button class="btn sm danger" data-ov-act="unload" data-key="' + esc(m.key) + '">' + (m.state === 'loading' ? '取消' : '卸载') + '</button>';
      if (m.installed && !m.default && m.tier !== 'forward') actions += '<button class="btn sm" data-ov-act="default" data-key="' + esc(m.key) + '">设为默认</button>';
      if (m.state === 'failed') actions += '<button class="btn sm" data-ov-act="reset" data-key="' + esc(m.key) + '">重置</button>';
      return '<tr data-live-key="' + esc(m.key.replace(/[^a-zA-Z0-9_-]/g, '')) + '"><td><div style="font-weight:600">' + esc(m.label) + (m.default ? ' <span class="pill blue">默认</span>' : '') + (m.preload ? ' <span class="pill purple" title="网关启动时自动加载并常驻">预加载</span>' : '') + '</div><div class="small muted mono">' + esc(m.key) + '</div></td>' +
        '<td class="live-pill">' + statePill(m.state) + '</td>' +
        '<td>' + bar + '</td>' +
        '<td class="num live-loadsec">' + (m.state === 'ready' ? fmtDuration(m.load_seconds) : (m.state === 'loading' ? num(m.elapsed).toFixed(0) + 's…' : '—')) + '</td>' +
        '<td class="num">' + (m.last_call_ms ? fmtMs(m.last_call_ms) : '—') + '</td>' +
        '<td class="nowrap small muted">' + (m.last_used_at ? fmtAgo(m.last_used_at) : '—') + '</td>' +
        '<td class="nowrap">' + (actions || '<span class="small muted">—</span>') + '</td></tr>';
    }).join('');

    // 最近请求
    var recent = [];
    // 概览里不另外拉 recent；用量今日里也没带。用 by_model 展示分布
    var byModel = ov.by_model_today || [];
    var byModelHtml = byModel.length
      ? byModel.map(function (r) {
          return '<div style="margin-bottom:10px"><div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:3px"><span>' + esc(r.key) + ' <span class="muted">（' + r.count + ' 次 · 成功率 ' + fmtPct(r.success_rate) + ' · 均耗 ' + fmtMs(r.avg_ms) + '）</span></span><span class="muted">' + fmtPct(r.share) + '</span></div><div class="meter"><i style="width:' + Math.max(2, Math.round(r.share * 100)) + '%"></i></div></div>';
        }).join('')
      : '<div class="empty">今日暂无请求</div>';

    paintZone('#ovStats', cards);
    paintZone('#ovAccount', cloudBannerHtml());
    paintZone('#ovHw', hardwarePanelHtml(ov));
    paintZone('#ovPool',
      '<div class="card"><div class="card-head"><h3 class="card-title">模型池</h3><div class="btn-row"><span class="card-sub">默认模型：' + esc(ov.default_model || '—') + ' · 启动耗时 / 调用耗时</span><button class="btn sm" onclick="rsNav(\'models\')">模型管理</button></div></div>' +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>模型</th><th>状态</th><th>进度 / 预计剩余</th><th class="num">启动耗时</th><th class="num">调用耗时</th><th>最近使用</th><th>操作</th></tr></thead><tbody id="ovModelPool">' + modelRows + '</tbody></table></div></div>');
    paintZone('#ovCharts',
      '<div class="grid c2">' +
        '<div class="card"><div class="card-head"><h3 class="card-title">今日模型分布</h3><button class="btn sm ghost" onclick="rsNav(\'usage\')">用量管理 →</button></div>' + byModelHtml + '</div>' +
        '<div class="card"><div class="card-head"><h3 class="card-title">近 7 日请求</h3><span class="card-sub">共 ' + fmtInt((ov.usage_week_totals || {}).total) + ' 次</span></div>' + barChart(weekBars) + '</div>' +
      '</div>');
  }

  function bindOverviewActions() {
    var root = $('#ovRoot');
    if (!root || root.dataset.bound) return;
    root.dataset.bound = '1';
    // 事件委托只绑一次：内容区重绘不会丢失点击监听
    root.addEventListener('click', async function (e) {
      var btn = e.target.closest('[data-ov-act]');
      if (!btn) return;
      var act = btn.getAttribute('data-ov-act');
      var key = btn.getAttribute('data-key');
      if (state.modelBusy[key]) return;
      state.modelBusy[key] = act;
      btn.disabled = true;
      btn.textContent = '处理中…';
      try {
        if (act === 'load') {
          var ovOut = await api('/admin/api/models/' + encodeURIComponent(key) + '/load', { method: 'POST', body: {} });
          var ovEvicted = (ovOut && ovOut.evicted) || [];
          toast('已开始加载 ' + key + (ovEvicted.length ? '；常驻上限已满，已自动卸载 ' + ovEvicted.join('、') : ''), 'ok');
        } else if (act === 'unload') {
          await api('/admin/api/models/' + encodeURIComponent(key) + '/unload', { method: 'POST' });
          toast('已卸载 ' + key, 'ok');
        } else if (act === 'default') {
          await api('/admin/api/models/' + encodeURIComponent(key) + '/default', { method: 'POST' });
          toast('默认模型已设为 ' + key, 'ok');
        } else if (act === 'reset') {
          await api('/admin/api/models/' + encodeURIComponent(key) + '/reset', { method: 'POST' });
          toast('已重置 ' + key, 'ok');
        }
        await loadPage(false);
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        delete state.modelBusy[key];
      }
    });
  }

  // ------------------------------------------------------------------ 用量管理
  async function loadUsage(box, showLoading) {
    var data = await api('/admin/api/usage?period=' + encodeURIComponent(state.usagePeriod));
    if (state.page !== 'usage') return;
    state.data.usage = data;
    renderIfChanged('usage', data);
  }

  function paintUsage(data) {
    var box = $('#content');
    var t = data.totals || {};
    var periods = [['hour', '近 1 小时'], ['today', '今日'], ['7d', '7 天'], ['30d', '30 天']];
    var periodHtml = '<div class="btn-row" style="margin-bottom:14px">' + periods.map(function (p) {
      return '<button class="btn sm ' + (state.usagePeriod === p[0] ? 'primary' : '') + '" data-period="' + p[0] + '">' + p[1] + '</button>';
    }).join('') + '<span class="small muted" style="margin-left:8px">累计历史请求 ' + fmtInt(t.all_time) + ' 次</span></div>';

    var cards = '<div class="grid c4" style="margin-bottom:16px">' +
      '<div class="stat"><div class="stat-label">请求总量</div><div class="stat-big">' + fmtInt(t.total) + '<small>次</small></div><div class="stat-foot"><span>成功 <b>' + fmtInt(t.done) + '</b></span><span>失败 <b>' + fmtInt(t.failed) + '</b></span><span>取消 <b>' + fmtInt(t.cancelled) + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">成功率</div><div class="stat-big">' + fmtPct(t.success_rate) + '</div><div class="stat-foot"><span>失败率 <b>' + (t.total ? fmtPct(t.failed / t.total) : '0.0%') + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">平均耗时</div><div class="stat-big">' + fmtMs(t.avg_ms) + '</div><div class="stat-foot"><span>平均排队 <b>' + fmtMs(t.avg_queue_ms) + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">P95 耗时</div><div class="stat-big">' + fmtMs(t.p95_ms) + '</div><div class="stat-foot"><span>95% 请求快于此值</span></div></div>' +
      '</div>';

    var daily = data.daily || [];
    var dailyHtml = daily.length
      ? barChart(daily.slice(-30).map(function (d) { return { label: d.day.slice(5), value: d.count, tip: d.day + '：' + d.count + ' 次，平均 ' + fmtMs(d.avg_ms) }; }))
      : '<div class="empty">今日暂无数据</div>';

    var byModel = data.by_model || [];
    var byModelRows = byModel.length ? byModel.map(function (r) {
      return '<tr><td><b>' + esc(r.key) + '</b></td><td class="num">' + fmtInt(r.count) + '</td><td class="num">' + fmtInt(r.done) + '</td><td class="num">' + fmtInt(r.failed) + '</td><td class="num">' + fmtPct(r.success_rate) + '</td><td class="num">' + fmtMs(r.avg_ms) + '</td><td style="width:160px"><div style="display:flex;align-items:center;gap:8px"><div class="meter" style="flex:1"><i style="width:' + Math.max(2, Math.round(r.share * 100)) + '%"></i></div><span class="small muted">' + fmtPct(r.share) + '</span></div></td></tr>';
    }).join('') : '<tr><td colspan="7"><div class="empty">暂无数据</div></td></tr>';
    var byModelHtml = byModel.length ? byModel.map(function (r) {
      return '<div style="margin-bottom:10px"><div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:3px"><span>' + esc(r.key) + ' <span class="muted">· ' + r.count + ' 次</span></span><span class="muted">' + fmtPct(r.share) + '</span></div><div class="meter"><i style="width:' + Math.max(2, Math.round(r.share * 100)) + '%"></i></div></div>';
    }).join('') : '<div class="empty">暂无数据</div>';

    function groupTable(title, rows) {
      rows = rows || [];
      return '<div class="card"><div class="card-head"><h3 class="card-title">' + title + '</h3></div>' +
        (rows.length ? rows.map(function (r) {
          return '<div style="margin-bottom:10px"><div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:3px"><span>' + esc(r.key) + ' <span class="muted">· ' + r.count + ' 次 · 成功率 ' + fmtPct(r.success_rate) + '</span></span><span class="muted">' + fmtPct(r.share) + '</span></div><div class="meter' + (r.key === 'community' ? ' orange' : '') + '"><i style="width:' + Math.max(2, Math.round(r.share * 100)) + '%"></i></div></div>';
        }).join('') : '<div class="empty">暂无数据</div>') + '</div>';
    }

    var byUser = data.by_user || [];
    var users = data.users || [];
    var showByUser = byUser.length ? byUser : null;
    var userBarsHtml = '';
    if (showByUser) {
      userBarsHtml = showByUser.map(function (r) {
        var quota = num(r.quota);
        var pct = quota > 0 ? Math.min(100, Math.round(num(r.count) / quota * 100)) : 100;
        return '<div style="margin-bottom:12px"><div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:3px"><span><b>' + esc(r.key) + '</b> <span class="muted">' + (r.hint ? esc(r.hint) + ' · ' : '') + r.count + ' 次 · 成功 ' + r.done + ' · 失败 ' + r.failed + '</span></span><span class="muted">' + (quota > 0 ? num(r.count) + ' / ' + quota : fmtPct(r.share)) + '</span></div><div class="meter green"><i style="width:' + Math.max(2, pct) + '%"></i></div></div>';
      }).join('');
    } else {
      userBarsHtml = users.length ? users.map(function (u) {
        var quota = num(u.quotaDaily);
        var pct = quota > 0 ? Math.min(100, Math.round(num(u.todayCount) / quota * 100)) : (u.todayCount > 0 ? 100 : 0);
        return '<div style="margin-bottom:12px"><div style="display:flex;justify-content:space-between;font-size:12.5px;margin-bottom:3px"><span><b>' + esc(u.name) + '</b> <span class="muted mono">' + esc(u.keyHint) + '</span>' + (u.disabled ? ' <span class="pill red">已停用</span>' : '') + '</span><span class="muted">' + (quota > 0 ? u.todayCount + ' / ' + quota : u.todayCount + ' 次（不限）') + '</span></div><div class="meter green"><i style="width:' + Math.max(2, pct) + '%"></i></div></div>';
      }).join('') : '<div class="empty">尚未创建 API Key；匿名本地调用记为 local</div>';
    }

    var byKey = data.by_key || [];
    var byKeyRows = byKey.length ? byKey.map(function (k) {
      var quota = num(k.quota_daily);
      return '<tr><td><b>' + esc(k.name) + '</b>' + (k.disabled ? ' <span class="pill red">已停用</span>' : '') + '<div class="small muted mono">' + esc(k.hint || '') + '</div></td>' +
        '<td class="num">' + fmtInt(k.period_count) + '</td>' +
        '<td class="num">' + fmtInt(k.today_count) + (quota > 0 ? ' / ' + quota : '') + '</td>' +
        '<td class="num">' + fmtInt(k.total_count) + '</td>' +
        '<td class="num">' + fmtInt(k.total_done) + '</td>' +
        '<td class="nowrap small muted">' + (k.last_used_at ? fmtAgo(k.last_used_at) : '—') + '</td></tr>';
    }).join('') : '<tr><td colspan="6"><div class="empty">尚未创建 API Key</div></td></tr>';

    var recent = data.recent || [];
    var recentRows = recent.length ? recent.map(function (r) {
      return '<tr><td class="nowrap small muted">' + fmtTime(r.ts) + '</td><td>' + esc(r.user || 'local') + '</td><td>' + esc(r.model || '—') + '</td><td>' + esc(r.kind) + '</td><td><span class="pill ' + (r.source === 'community' ? 'purple' : (r.source === 'sync' ? 'blue' : '')) + '">' + esc(r.source) + '</span></td><td>' + jobPill(r.status) + '</td><td class="num">' + fmtMs(r.duration_ms) + '</td><td class="small" style="color:var(--red)">' + esc(r.error || '') + '</td></tr>';
    }).join('') : '<tr><td colspan="8"><div class="empty">暂无请求记录</div></td></tr>';

    box.innerHTML = periodHtml + cards +
      '<div class="card"><div class="card-head"><h3 class="card-title">每日请求趋势</h3><span class="card-sub">' + (daily.length ? daily.length + ' 天' : '暂无数据') + '</span></div>' + dailyHtml + '</div>' +
      '<div class="grid c2">' +
        '<div class="card"><div class="card-head"><h3 class="card-title">按模型分布</h3></div>' + byModelHtml + '</div>' +
        '<div class="card"><div class="card-head"><h3 class="card-title">24 小时分布</h3><span class="card-sub">当前周期</span></div>' + hourBars(data.by_hour || []) + '</div>' +
      '</div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">模型明细</h3></div><div class="table-wrap"><table class="tbl"><thead><tr><th>模型</th><th class="num">请求</th><th class="num">成功</th><th class="num">失败</th><th class="num">成功率</th><th class="num">平均耗时</th><th>占比</th></tr></thead><tbody>' + byModelRows + '</tbody></table></div></div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">Key 使用次数（按 API Key 统计）</h3><button class="btn sm ghost" onclick="rsNav(\'users\')">Key 管理中心 →</button></div>' +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>API Key</th><th class="num">当前周期</th><th class="num">今日</th><th class="num">累计调用</th><th class="num">累计成功</th><th>最近使用</th></tr></thead><tbody>' + byKeyRows + '</tbody></table></div></div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">按调用方分布</h3></div>' + userBarsHtml + '</div>' +
      '<div class="grid c2">' +
        groupTable('按类型', data.by_kind) +
        groupTable('按来源（sync/api=本地 · community=共享算力）', data.by_source) +
      '</div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">最近请求</h3></div><div class="table-wrap"><table class="tbl"><thead><tr><th>时间</th><th>用户</th><th>模型</th><th>类型</th><th>来源</th><th>状态</th><th class="num">耗时</th><th>错误</th></tr></thead><tbody>' + recentRows + '</tbody></table></div></div>';

    $$('[data-period]', box).forEach(function (btn) {
      btn.addEventListener('click', function () { state.usagePeriod = btn.getAttribute('data-period'); loadUsage(box, true); });
    });
  }

  // ------------------------------------------------------------------ 模型管理
  // 一次挂载容器 + 事件委托 + 卡片/配置分区局部更新：
  // 避免静默刷新重建按钮导致事件丢失、输入框被清空、点击时 DOM 被替换
  function hashStr(s) {
    var h = 2166136261;
    for (var i = 0; i < s.length; i++) {
      h ^= s.charCodeAt(i);
      h = (h * 16777619) >>> 0;
    }
    return String(h >>> 0);
  }

  function hardwarePanelHtml(data) {
    var dev = data.hardware || {};
    var cpu = dev.cpu || {};
    var mem = dev.memory || {};
    var gpu = dev.gpu;
    var recs = data.recommendations || [];
    var primary = data.recommended_primary || '';
    var recHtml = recs.map(function (r) {
      var cls = r.can_run_now ? 'green' : (r.can_run_idle ? 'blue' : 'red');
      var tag = r.key === primary ? ' · 推荐首选' : (r.tier === 'forward' ? ' · 独立正向' : '');
      return '<div class="log-row"><span class="pill ' + cls + '">' + esc(r.key) + tag + '</span>' +
        '<span style="flex:1">' + esc(r.reason) + '</span>' +
        '<span class="small muted mono">内存 ' + r.est_ram_gb + 'G / 显存 ' + r.est_vram_gb + 'G</span></div>';
    }).join('');
    return '<div class="card"><div class="card-head"><h3 class="card-title">设备硬件与实时推荐模型</h3>' +
      '<span class="card-sub">实时探测 CPU / 内存 / 显存 · 每 5 秒刷新 · 启动前硬守卫，不足不启动</span></div>' +
      '<div class="grid c4" style="margin-bottom:12px">' +
        '<div class="stat"><div class="stat-label">CPU</div><div class="stat-big" style="font-size:20px">' + num(cpu.cores) + '<small>核</small></div><div class="stat-foot"><span>' + esc(cpu.model || '未知') + '</span></div></div>' +
        '<div class="stat"><div class="stat-label">系统内存（实时）</div><div class="stat-big" style="font-size:20px">' + num(mem.total_gb) + '<small>GB</small></div><div class="stat-foot"><span>可用 <b>' + num(mem.available_gb) + 'GB</b></span><span>占用 ' + num(mem.percent) + '%</span></div></div>' +
        '<div class="stat"><div class="stat-label">显卡 / 空闲显存（实时）</div><div class="stat-big" style="font-size:18px">' + esc(gpu ? gpu.name : '未检测到') + '</div><div class="stat-foot"><span>' + (gpu ? '总 ' + Math.round(gpu.memory_total_mb / 1024) + 'G · 空闲 ' + Math.round(gpu.memory_free_mb / 1024) + 'G' : 'CUDA 推理不可用') + '</span></div></div>' +
        '<div class="stat"><div class="stat-label">推荐首选 / 已启动可调用</div><div class="stat-big" style="font-size:18px">' + esc(primary || '无可用模型') + '</div><div class="stat-foot"><span>' + esc((data.available_models || []).join(' / ') || '无') + '</span></div></div>' +
      '</div>' + recHtml + '</div>';
  }
  function renderHardwarePanel(data) {
    var panel = $('#mdHardware');
    if (!panel) return;
    var html = hardwarePanelHtml(data);
    var sig = hashStr(html);
    if (panel.dataset.sig !== sig) {
      panel.innerHTML = html;
      panel.dataset.sig = sig;
    }
  }

  function renderModelsCards(data) {
    var cards = $('#mdCards');
    if (!cards) return;
    var recByKey = {};
    (data.recommendations || []).forEach(function (r) { recByKey[r.key] = r; });
    var html = (data.models || []).map(function (m) {
      return modelCardHtml(m, { rec: recByKey[m.key], primary: data.recommended_primary, available: (data.available_models || []).indexOf(m.key) >= 0 });
    }).join('');
    var sig = hashStr(html);
    if (cards.dataset.sig !== sig) {
      cards.innerHTML = html;
      cards.dataset.sig = sig;
    }
  }

  function renderModelsConfig(data, force) {
    var cfg = $('#mdConfig');
    if (!cfg) return;
    var models = data.models || [];
    var s = data.settings || {};
    var preload = s.preload_models || [];
    var preloadItems = ['all', 'none'].concat(data.model_keys || ['uspto50k', 'pistachio', 'uspto_full']);
    var seen = {};
    preloadItems = preloadItems.filter(function (k) { if (seen[k]) return false; seen[k] = true; return true; });
    var preloadOn = function (k) {
      if (k === 'all') return preload.indexOf('all') >= 0;
      if (k === 'none') return !preload.length;
      return preload.indexOf(k) >= 0;
    };
    var preloadHtml = preloadItems.map(function (k) {
      var label = k === 'all' ? '全部已安装' : (k === 'none' ? '不预加载' : k);
      return '<label class="check-pill ' + (preloadOn(k) ? 'on' : '') + '" data-preload="' + esc(k) + '"><input type="checkbox" ' + (preloadOn(k) ? 'checked' : '') + '>' + esc(label) + '</label>';
    }).join('');
    var localKeys = s.local_models || [];
    var localHtml = (data.model_keys || ['uspto50k', 'pistachio', 'uspto_full']).map(function (k) {
      var on = localKeys.indexOf(k) >= 0;
      return '<label class="check-pill ' + (on ? 'on' : '') + '" data-localmodel="' + esc(k) + '"><input type="checkbox" ' + (on ? 'checked' : '') + '>' + esc(k) + '</label>';
    }).join('');
    var html =
      '<div class="card"><div class="card-head"><h3 class="card-title">模型服务配置</h3><span class="card-sub">修改后立即保存，重启后仍然生效</span></div>' +
        '<div class="grid c2">' +
          '<div class="field"><label>启动时预加载</label><div class="check-list" id="mdPreload">' + preloadHtml + '</div><div class="hint">预加载 = 网关启动时自动在后台加载并常驻所选模型，避免首次调用等待加载；未预加载的模型需在后台手动点「加载」，未启动时调用会直接报错。四个模型全驻需足够内存与显存，不足时资源守卫会拒绝启动。修改后重启服务生效。</div></div>' +
          '<div>' +
            '<div class="field"><label>默认模型</label><select id="mdDefault">' + models.map(function (m) { return '<option value="' + esc(m.key) + '" ' + (m.default ? 'selected' : '') + '>' + esc(m.label) + '（' + esc(m.key) + '）' + (m.installed ? '' : ' · 未安装') + '</option>'; }).join('') + '</select><div class="hint">请求未带 <code>model</code> 参数时使用（须已启动）</div></div>' +
            '<div class="field"><div style="margin-top:4px"><label class="switch"><input type="checkbox" id="mdLazy" ' + (s.lazy_load ? 'checked' : '') + '><span class="track"></span><span>懒加载（默认关闭）：请求未启动模型时自动加载</span></label></div><div class="hint">关闭时未启动模型直接报错，调用方需先 GET /v1/models/available 获取已启动模型</div></div>' +
          '</div>' +
        '</div>' +
        '<div class="grid c3">' +
          '<div class="field"><label>最大常驻逆合成模型数</label><input type="number" id="mdMaxResident" min="1" max="5" value="' + num(s.max_resident) + '"><div class="hint">默认 3（三个逆合成模型可同时常驻，独立正向进程不占名额）；超过后自动卸载最久未用且空闲的非默认模型</div></div>' +
          '<div class="field"><label>空闲卸载（秒，0=不卸载）</label><input type="number" id="mdIdle" min="0" max="86400" value="' + num(s.idle_unload_s) + '"><div class="hint">避免频繁重载可保持 0</div></div>' +
          '<div class="field"><label>严格内存守卫</label><div style="margin-top:8px"><label class="switch"><input type="checkbox" id="mdGuard" ' + (s.memory_guard ? 'checked' : '') + '><span class="track"></span><span>加载前预判内存与显存（含安全余量）</span></label></div></div>' +
        '</div>' +
        '<div class="sep"></div>' +
        '<div class="grid c2">' +
          '<div class="field"><label>本机可调用模型白名单（GET /v1/models/available）</label><div class="check-list" id="mdLocalModels">' + localHtml + '</div><div class="hint">不勾选 = 全部四个模型；接口只返回其中<strong>已启动</strong>的模型，未启动模型调用直接报错</div></div>' +
          '<div class="field"><label>调用权限</label><div style="margin-top:4px"><label class="switch"><input type="checkbox" id="mdAllowSwitch" ' + (s.allow_model_switch ? 'checked' : '') + '><span class="track"></span><span>允许调用方用 model 参数选择已启动模型（默认开启）</span></label></div><div class="hint">开启时可在 available 返回的已启动模型间自由选择（当前指派：<code>' + esc(data.assigned_model || '') + '</code>）；关闭时只能用指派模型。加载/卸载始终仅限管理后台</div></div>' +
        '</div>' +
        '<div class="btn-row"><button class="btn primary" id="mdSave">保存配置</button><button class="btn" id="mdReloadSettings">还原为当前配置</button></div>' +
      '</div>';
    var sig = hashStr(html);
    if (!force && cfg.dataset.sig === sig) return;
    // 用户正在编辑配置表单时不覆盖，避免输入丢失与按钮按不到
    var active = document.activeElement;
    if (!force && active && active !== document.body && cfg.contains(active)) return;
    cfg.innerHTML = html;
    cfg.dataset.sig = sig;
  }

  function paintModels(data) {
    var box = $('#content');
    if (!$('#mdRoot')) {
      box.innerHTML = '<div id="mdRoot"><div id="mdHardware" style="margin-bottom:16px"></div><div class="grid c3" id="mdCards" style="margin-bottom:16px"></div><div id="mdConfig"></div></div>';
      bindModelsEvents();
    }
    renderHardwarePanel(data);
    renderModelsCards(data);
    renderModelsConfig(data, false);
  }

  function bindModelsEvents() {
    var root = $('#mdRoot');
    if (!root || root.dataset.bound) return;
    root.dataset.bound = '1';
    root.addEventListener('click', async function (e) {
      var pill = e.target.closest('[data-preload], [data-localmodel]');
      if (pill) {
        e.preventDefault();
        var cb = pill.querySelector('input');
        cb.checked = !cb.checked;
        pill.classList.toggle('on', cb.checked);
        return;
      }
      if (e.target.closest('#mdReloadSettings')) {
        var cfg = $('#mdConfig'); if (cfg) cfg.dataset.sig = '';
        loadPage(false);
        return;
      }
      if (e.target.closest('#mdSave')) {
        var preload = [];
        $$('#mdPreload .check-pill').forEach(function (p) {
          if (p.querySelector('input').checked) preload.push(p.getAttribute('data-preload'));
        });
        if (preload.indexOf('all') >= 0) preload = ['all'];
        else if (preload.indexOf('none') >= 0) preload = ['none'];
        var localModels = [];
        $$('#mdLocalModels .check-pill').forEach(function (p) {
          if (p.querySelector('input').checked) localModels.push(p.getAttribute('data-localmodel'));
        });
        var payload = {
          preload_models: preload,
          default_model: $('#mdDefault').value,
          lazy_load: $('#mdLazy').checked,
          max_resident: Math.max(1, Math.min(5, num($('#mdMaxResident').value) || 2)),
          idle_unload_s: Math.max(0, num($('#mdIdle').value)),
          memory_guard: $('#mdGuard').checked,
          local_models: localModels,
          allow_model_switch: !!($('#mdAllowSwitch') && $('#mdAllowSwitch').checked)
        };
        try {
          await api('/admin/api/settings', { method: 'PUT', body: payload });
          toast('配置已保存', 'ok');
          await loadPage(false);
        } catch (err) { toast(err.message, 'error'); }
        return;
      }
      var btn = e.target.closest('[data-act]');
      if (!btn) return;
      var act = btn.getAttribute('data-act');
      var key = btn.getAttribute('data-key');
      if (state.modelBusy[key]) return;
      state.modelBusy[key] = act;
      renderModelsCards(state.data.models || { models: [] });
      try {
        if (act === 'load') {
          var out = await api('/admin/api/models/' + encodeURIComponent(key) + '/load', { method: 'POST', body: {} });
          var evicted = (out && out.evicted) || [];
          toast('已开始加载 ' + key + (evicted.length ? '；常驻上限已满，已自动卸载 ' + evicted.join('、') : '（后台执行，进度见卡片）'), 'ok');
        } else if (act === 'unload') {
          await api('/admin/api/models/' + encodeURIComponent(key) + '/unload', { method: 'POST' });
          toast('已卸载 ' + key, 'ok');
        } else if (act === 'default') {
          await api('/admin/api/models/' + encodeURIComponent(key) + '/default', { method: 'POST' });
          toast('默认模型已设为 ' + key, 'ok');
        } else if (act === 'reset') {
          await api('/admin/api/models/' + encodeURIComponent(key) + '/reset', { method: 'POST' });
          toast('已重置 ' + key, 'ok');
        }
        await loadPage(false);
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        delete state.modelBusy[key];
        if (state.page === 'models' && state.data.models) renderModelsCards(state.data.models);
      }
    });
  }

  async function loadModels(box, showLoading) {
    var data = await api('/admin/api/models');
    if (state.page !== 'models') return;
    state.data.models = data;
    renderIfChanged('models', data);
  }

  // ------------------------------------------------------------------ 算力共享
  function paintProvider(data) {
    var box = $('#content');
    if (!$('#pvRoot')) {
      box.innerHTML = '<div id="pvRoot"></div>';
      bindProviderEvents();
    }
    var root = $('#pvRoot');
    var st = PROVIDER_STATUS[data.status] || { label: data.status, cls: '' };
    var stats = data.stats || {};
    var today = data.community_today || {};
    var recent = data.recent || [];
    var active = data.active || [];
    var settingsModels = ['uspto50k', 'pistachio', 'uspto_full'];

    var banner = '';
    if (data.status === 'unsupported') {
      banner = '<div class="banner warn"><div><b>后台暂未开放算力节点接口（/api/retrosyn/v1/provider/* 返回 404）。</b><br>模型侧会按 5→10→20→40→60 秒自动退避重试，不影响本地 API 使用；后台补齐接口后会自动连上，或点击「立即重连」。</div></div>';
    } else if (data.status === 'unauthorized') {
      banner = '<div class="banner err"><div><b>Provider Token 无效或无权限（401/403）。</b><br>请在后台申请算力节点 Token 后，在下方「Provider Token」中填入并保存。</div></div>';
    } else if (data.status === 'offline') {
      banner = '<div class="banner warn"><div><b>无法连接后台服务器。</b><br>请检查服务器地址、网络与防火墙；自动退避重试中（当前退避 ' + num(data.backoff_s) + ' 秒）。</div></div>';
    } else if (data.status === 'unconfigured') {
      banner = '<div class="banner info"><div>' + esc(data.message || '请填写后台地址与 Provider Token') + '</div></div>';
    }

    var activeHtml = active.length ? active.map(function (j) {
      return '<tr><td class="mono small">' + esc(j.provider_job_id) + '</td><td>' + esc(j.kind) + '</td><td>' + esc(j.model) + '</td><td>' + jobPill(j.status) + '</td><td>' + esc((j.progress || {}).phase || '') + ' ' + num((j.progress || {}).percent) + '%</td></tr>';
    }).join('') : '<tr><td colspan="5"><div class="empty">当前没有执行中的社区任务</div></td></tr>';

    var recentHtml = recent.length ? recent.slice().reverse().map(function (r) {
      return '<div class="log-row"><span class="log-time">' + fmtTime(r.ts) + '</span><span class="lvl ' + (r.type === 'error' ? 'error' : (r.type === 'warn' ? 'warn' : 'info')) + '">' + esc(r.type) + '</span><span style="flex:1">' + esc(r.message) + '</span></div>';
    }).join('') : '<div class="empty">暂无记录</div>';

    var modelChecks = settingsModels.map(function (k) {
      var on = (data.models || []).length ? (data.models || []).indexOf(k) >= 0 : false;
      return '<label class="check-pill ' + (on ? 'on' : '') + '" data-pmodel="' + k + '"><input type="checkbox" ' + (on ? 'checked' : '') + '>' + k + '</label>';
    }).join('');

    var cloud = state.cloud || {};
    var cloudBanner = cloud.logged_in
      ? '<div class="banner info"><div><b>已登录云端账号：' + esc((cloud.user && (cloud.user.name || cloud.user.username)) || '') + '</b> · 共享算力贡献与积分会自动同步到云端；开启共享时自动绑定归属该账号的节点令牌。<button class="btn sm ghost" onclick="rsNav(\'account\')">账号与同步 →</button></div></div>'
      : '<div class="cloud-hero offline"><div><div class="cloud-hero-title"><span class="pill orange">推荐开启登录</span>未登录时无法记录算力贡献与积分</div>' +
        '<div class="cloud-hero-desc">本地推理不受影响；但提供算力产生的任务与积分无法归属账号、无法记账。登录后可自动同步共享数据并自动签发节点令牌。</div></div>' +
        '<div class="cloud-hero-actions"><button class="btn primary sm" onclick="rsCloudLogin()">登录云端账号</button><button class="btn sm" onclick="rsNav(\'account\')">了解详情</button></div></div>';
    var html = cloudBanner + banner +
      '<div class="grid c4" style="margin-bottom:16px">' +
        '<div class="stat"><div class="stat-label">连接状态</div><div class="stat-big" style="font-size:20px"><span class="pill ' + st.cls + '" style="font-size:13px">' + esc(st.label) + '</span></div><div class="stat-foot" style="margin-top:6px">' + esc(data.message || '') + '</div></div>' +
        '<div class="stat"><div class="stat-label">后台服务器</div><div class="stat-big" style="font-size:15px;word-break:break-all">' + esc(data.server || '未配置') + '</div><div class="stat-foot"><span>节点 <b>' + esc(data.node_name || '—') + '</b></span></div></div>' +
        '<div class="stat"><div class="stat-label">最近心跳 / 接单</div><div class="stat-big" style="font-size:18px">' + (data.last_heartbeat_at ? fmtAgo(data.last_heartbeat_at) : '—') + '</div><div class="stat-foot"><span>接单 <b>' + (data.last_claim_at ? fmtAgo(data.last_claim_at) : '—') + '</b></span><span>可接单 <b>' + (data.accepting ? '是' : '否') + '</b></span></div></div>' +
        '<div class="stat"><div class="stat-label">今日社区任务</div><div class="stat-big">' + num(today.claimed) + '<small>接单</small></div><div class="stat-foot"><span>完成 <b>' + num(today.done) + '</b></span><span>失败 <b>' + num(today.failed) + '</b></span></div></div>' +
      '</div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">共享算力配置</h3><div class="btn-row">' +
        '<button class="btn primary" id="pvSave">保存并重连</button>' +
        '<button class="btn" id="pvReconnect">立即重连</button>' +
        '<button class="btn" id="pvPause">' + (data.paused ? '恢复接单' : '暂停接单') + '</button>' +
      '</div></div>' +
        '<div class="grid c2">' +
          '<div>' +
            '<div class="field"><div style="margin-top:4px"><label class="switch"><input type="checkbox" id="pvEnabled" ' + (data.enabled ? 'checked' : '') + '><span class="track"></span><span>启用共享算力（向后台上报并领取社区任务）</span></label></div><div class="hint">关闭 = 纯本地自用；开启后也只在上报、领取、空闲时才接单，本地请求随时优先</div></div>' +
            '<div class="field"><label>后台服务器地址</label><input type="text" id="pvServer" placeholder="http://1.2.3.4:3000" value="' + esc(data.server || '') + '"><div class="hint">填后台根地址（不含 /api），模型侧会请求 <code>/api/retrosyn/v1/provider/*</code></div></div>' +
            '<div class="field"><label>Provider Token</label><input type="password" id="pvToken" placeholder="' + (data.token_set ? '已设置（留空不修改）' : '后台下发的节点令牌') + '" autocomplete="off"><div class="hint">留空表示保持当前 Token 不变</div></div>' +
          '</div>' +
          '<div>' +
            '<div class="field"><label>节点名称</label><input type="text" id="pvNode" value="' + esc(data.node_name || '') + '"><div class="hint">后台展示名，默认主机名</div></div>' +
            '<div class="field"><div style="margin-top:4px"><label class="switch"><input type="checkbox" id="pvIdleOnly" ' + (data.idle_only ? 'checked' : '') + '><span class="track"></span><span>仅空闲时接单（本地有作业/加载中不接单）</span></label></div></div>' +
            '<div class="field"><label>注册上报的模型（不选 = 按硬件推荐自动注册）</label><div class="check-list" id="pvModels">' + modelChecks + '</div><div class="hint">只上报已安装且硬件可运行的模型；后台按注册信息配置调度</div></div>' +
            '<div class="field"><label>社区任务并发上限</label><input type="number" id="pvMax" min="1" max="4" value="' + num(data.max_concurrency) + '"><div class="hint">建议 1（单 GPU 串行）</div></div>' +
          '</div>' +
        '</div>' +
        '<div class="sep"></div>' +
        '<div class="kv small"><span class="k">协议</span><span><code>POST {server}/api/retrosyn/v1/provider/register | heartbeat | claim | jobs/{{id}}/progress | result | fail | release</code></span>' +
        '<span class="k">今日统计</span><span>接单 ' + num(stats.claimed) + ' · 完成 ' + num(stats.done) + ' · 失败 ' + num(stats.failed) + ' · 释放 ' + num(stats.released) + ' · 上报失败 ' + num(stats.report_failed) + '</span></div>' +
      '</div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">执行中的社区任务</h3><span class="card-sub">' + active.length + ' 个</span></div><div class="table-wrap"><table class="tbl"><thead><tr><th>后台 Job ID</th><th>类型</th><th>模型</th><th>状态</th><th>进度</th></tr></thead><tbody>' + activeHtml + '</tbody></table></div></div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">共享连接记录</h3></div>' + recentHtml + '</div>';

    var sig = hashStr(html);
    if (root.dataset.sig === sig) return;
    var active = document.activeElement;
    var editing = active && active !== document.body && root.contains(active) && ['INPUT', 'SELECT', 'TEXTAREA'].indexOf(active.tagName) >= 0;
    if (editing) return;
    root.innerHTML = html;
    root.dataset.sig = sig;
  }

  function bindProviderEvents() {
    var root = $('#pvRoot');
    if (!root || root.dataset.bound) return;
    root.dataset.bound = '1';
    root.addEventListener('click', async function (e) {
      var pill = e.target.closest('[data-pmodel]');
      if (pill) {
        e.preventDefault();
        var cb = pill.querySelector('input');
        cb.checked = !cb.checked;
        pill.classList.toggle('on', cb.checked);
        return;
      }
      if (e.target.closest('#pvSave')) {
        var models = [];
        $$('#pvModels .check-pill').forEach(function (p) { if (p.querySelector('input').checked) models.push(p.getAttribute('data-pmodel')); });
        var payload = {
          provider_enabled: $('#pvEnabled').checked,
          provider_server: $('#pvServer').value.trim(),
          provider_idle_only: $('#pvIdleOnly').checked,
          provider_models: models,
          provider_max_concurrency: Math.max(1, Math.min(4, num($('#pvMax').value) || 1)),
          node_name: $('#pvNode').value.trim()
        };
        var token = $('#pvToken').value.trim();
        if (token) payload.provider_token = token;
        var doSave = async function () {
          try {
            await api('/admin/api/settings', { method: 'PUT', body: payload });
            toast('已保存，正在重连后台…', 'ok');
            $('#pvToken').value = '';
            setTimeout(function () { if (state.page === 'provider') loadPage(false); }, 1200);
          } catch (err) { toast(err.message, 'error'); }
        };
        if (payload.provider_enabled && !(state.cloud && state.cloud.logged_in) && !token) {
          openModal('推荐先登录云端账号',
            '<p style="margin-top:0">你正在开启「算力共享」，但当前<strong>未登录云端账号</strong>且未手动填写节点令牌。</p>' +
            '<p class="muted">不登录也能启动本地节点，但社区任务贡献、积分收益与节点数据<strong>无法记录到云端</strong>。推荐先登录后再开启。</p>',
            '<button class="btn" onclick="closeModal()">取消</button>' +
            '<button class="btn" id="pvSaveAnyway">仍然仅本地启用</button>' +
            '<button class="btn primary" id="pvLoginFirst">先登录云端账号</button>');
          $('#pvLoginFirst').addEventListener('click', function () { closeModal(); openCloudLogin(); });
          $('#pvSaveAnyway').addEventListener('click', function () { closeModal(); doSave(); });
          return;
        }
        await doSave();
        return;
      }
      if (e.target.closest('#pvReconnect')) {
        try {
          await api('/admin/api/provider/reconnect', { method: 'POST' });
          toast('已触发重连', 'ok');
          await loadPage(false);
        } catch (err) { toast(err.message, 'error'); }
        return;
      }
      if (e.target.closest('#pvPause')) {
        var paused = !!(state.data.provider && state.data.provider.paused);
        try {
          await api('/admin/api/provider/pause', { method: 'POST', body: { paused: !paused } });
          toast(!paused ? '已暂停接单' : '已恢复接单', 'ok');
          await loadPage(false);
        } catch (err) { toast(err.message, 'error'); }
      }
    });
  }

  async function loadProvider(box, showLoading) {
    if (!state.cloud) await refreshCloudStatus();
    var data = await api('/admin/api/provider');
    if (state.page !== 'provider') return;
    state.data.provider = data;
    renderIfChanged('provider', data);
  }

  // ------------------------------------------------------------------ 任务中心
  function paintJobs() {
    var data = state.data.jobs;
    if (!data) return;
    var box = $('#content');
    if (!$('#jbRoot')) {
      // 任务中心此前从未创建 #jbRoot，导致 paintJobs 直接 return（页面打不开）
      box.innerHTML = '<div id="jbRoot"></div>';
      state._jobsFiltersKey = null;
      bindJobEvents();
    }
    var root = $('#jbRoot');
    var jobs = data.jobs || [];
    var q = data.queue || {};
    var filters = state.jobsFilter;
    var qs = 'status=' + encodeURIComponent(filters.status) + '&kind=' + encodeURIComponent(filters.kind) + '&source=' + encodeURIComponent(filters.source);
    var rows = jobs.length ? jobs.map(function (j) {
      var progress = j.progress || {};
      var actions = '';
      if (j.status === 'queued' || j.status === 'running') actions += '<button class="btn sm danger" data-jact="cancel" data-id="' + esc(j.job_id) + '">取消</button> ';
      actions += '<button class="btn sm" data-jact="detail" data-id="' + esc(j.job_id) + '">详情</button>';
      return '<tr><td class="mono small">' + esc(j.job_id) + '</td><td>' + esc(j.kind) + '</td><td>' + esc(j.model) + '</td><td><span class="pill ' + (j.source === 'community' ? 'purple' : '') + '">' + esc(j.source) + '</span></td><td>' + jobPill(j.status) + '</td><td class="small muted">' + esc(progress.phase || '') + ' ' + (j.status === 'running' ? num(progress.elapsed_s).toFixed(0) + 's' : '') + '</td><td class="num small">' + (j.finished_at && j.started_at ? fmtMs((j.finished_at - j.started_at) * 1000) : '—') + '</td><td class="num small">' + (j.load_seconds ? fmtDuration(j.load_seconds) : '—') + '</td><td class="nowrap small muted">' + fmtTime(j.created_at) + '</td><td class="nowrap">' + actions + '</td></tr>';
    }).join('') : '<tr><td colspan="10"><div class="empty">暂无作业</div></td></tr>';

    var html = '<div class="card"><div class="card-head"><h3 class="card-title">任务队列</h3><div class="btn-row">' +
      '<span class="pill blue">执行中 ' + num(q.running) + '</span><span class="pill purple">排队 ' + num(q.queued) + '</span>' +
      '<select id="jbStatus" style="width:110px"><option value="">全部状态</option>' + ['queued', 'running', 'done', 'failed', 'cancelled'].map(function (s) { return '<option value="' + s + '" ' + (filters.status === s ? 'selected' : '') + '>' + (JOB_STATUS[s] ? JOB_STATUS[s].label : s) + '</option>'; }).join('') + '</select>' +
      '<select id="jbKind" style="width:120px"><option value="">全部类型</option><option value="predict" ' + (filters.kind === 'predict' ? 'selected' : '') + '>predict</option><option value="search" ' + (filters.kind === 'search' ? 'selected' : '') + '>search</option><option value="feasibility" ' + (filters.kind === 'feasibility' ? 'selected' : '') + '>feasibility</option><option value="forward" ' + (filters.kind === 'forward' ? 'selected' : '') + '>forward</option></select>' +
      '<select id="jbSource" style="width:130px"><option value="">全部来源</option>' + ['sync', 'api', 'community'].map(function (s) { return '<option value="' + s + '" ' + (filters.source === s ? 'selected' : '') + '>' + s + '</option>'; }).join('') + '</select>' +
      '<button class="btn sm" id="jbApply">筛选</button></div></div>' +
      '<div class="table-wrap"><table class="tbl"><thead><tr><th>Job ID</th><th>类型</th><th>模型</th><th>来源</th><th>状态</th><th>进度</th><th class="num">调用耗时</th><th class="num">启动耗时</th><th>创建时间</th><th>操作</th></tr></thead><tbody>' + rows + '</tbody></table></div></div>';
    // 首次或筛选条件变化才重建骨架；平时只更新 tbody 与计数，筛选下拉不会被打断
    if (state._jobsFiltersKey !== qs) {
      root.innerHTML = html;
      state._jobsFiltersKey = qs;
    } else {
      var tbody = root.querySelector('.table-wrap tbody');
      var rowsSig = hashStr(rows);
      if (tbody && tbody.dataset.sig !== rowsSig) {
        tbody.innerHTML = rows;
        tbody.dataset.sig = rowsSig;
      }
      var counts = root.querySelector('.btn-row .pill.blue'); if (counts) counts.textContent = '执行中 ' + num(q.running);
      var counts2 = root.querySelector('.btn-row .pill.purple'); if (counts2) counts2.textContent = '排队 ' + num(q.queued);
    }
  }

  function bindJobEvents() {
    var root = $('#jbRoot');
    if (!root || root.dataset.bound) return;
    root.dataset.bound = '1';
    root.addEventListener('click', async function (e) {
      var btn = e.target.closest('[data-jact]');
      if (!btn) {
        if (e.target.closest('#jbApply')) {
          state.jobsFilter = { status: $('#jbStatus').value, kind: $('#jbKind').value, source: $('#jbSource').value };
          state._jobsFiltersKey = null;
          loadJobs($('#content'), false);
        }
        return;
      }
      var act = btn.getAttribute('data-jact');
      var id = btn.getAttribute('data-id');
      btn.disabled = true;
      try {
        if (act === 'cancel') {
          await api('/admin/api/jobs/' + encodeURIComponent(id) + '/cancel', { method: 'POST' });
          toast('已请求取消', 'ok');
          state._jobsFiltersKey = null;
          await loadJobs($('#content'), false);
        } else if (act === 'detail') {
          var detail = await api('/admin/api/jobs/' + encodeURIComponent(id));
          openModal('作业详情 · ' + id.slice(0, 12), '<pre>' + esc(JSON.stringify(detail, null, 2)) + '</pre>', '<button class="btn" onclick="closeModal()">关闭</button>');
          btn.disabled = false;
        }
      } catch (err) { toast(err.message, 'error'); btn.disabled = false; }
    });
  }

  async function loadJobs(box, showLoading) {
    var q = state.jobsFilter;
    var data = await api('/admin/api/jobs?status=' + encodeURIComponent(q.status) + '&kind=' + encodeURIComponent(q.kind) + '&source=' + encodeURIComponent(q.source));
    if (state.page !== 'jobs') return;
    state.data.jobs = data;
    renderIfChanged('jobs', data);
  }

  // ------------------------------------------------------------------ Key 管理中心
  async function loadUsers(box, showLoading) {
    var data = await api('/admin/api/users');
    if (state.page !== 'users') return;
    state.data.users = data;
    renderIfChanged('users', data);
  }

  function paintUsers(data) {
    var box = $('#content');
    var users = data.users || [];
    var stats = data.stats || {};
    var rows = users.length ? users.map(function (u) {
      var quota = num(u.quotaDaily);
      var pct = quota > 0 ? Math.min(100, Math.round(num(u.todayCount) / quota * 100)) : (u.todayCount > 0 ? 100 : 0);
      return '<tr><td><div style="font-weight:600">' + esc(u.name) + '</div><div class="small muted mono">' + esc(u.keyHint) + '</div></td>' +
        '<td>' + (u.role === 'admin' ? '<span class="pill purple">管理员</span>' : '<span class="pill">普通</span>') + '</td>' +
        '<td>' + (u.disabled ? '<span class="pill red">已停用</span>' : '<span class="pill green">可用</span>') + '</td>' +
        '<td class="num">' + (quota > 0 ? quota : '不限') + '</td>' +
        '<td style="min-width:120px"><div class="small" style="margin-bottom:3px">' + num(u.todayCount) + (quota > 0 ? ' / ' + quota : '') + ' 次</div><div class="meter' + (u.disabled ? ' orange' : ' green') + '"><i style="width:' + Math.max(2, pct) + '%"></i></div></td>' +
        '<td class="num">' + fmtInt(u.totalCount) + '</td>' +
        '<td class="num">' + fmtInt(u.todayDone) + '</td>' +
        '<td class="nowrap small muted">' + (u.lastUsedAt ? fmtAgo(u.lastUsedAt) : '—') + '</td>' +
        '<td class="nowrap"><button class="btn sm" data-uact="rotate" data-id="' + u.id + '">轮换</button> <button class="btn sm" data-uact="toggle" data-id="' + u.id + '" data-disabled="' + (u.disabled ? '1' : '0') + '">' + (u.disabled ? '启用' : '停用') + '</button> <button class="btn sm" data-uact="quota" data-id="' + u.id + '" data-quota="' + quota + '">配额</button> <button class="btn sm danger" data-uact="delete" data-id="' + u.id + '" data-name="' + esc(u.name) + '">删除</button></td></tr>';
    }).join('') : '<tr><td colspan="9"><div class="empty">还没有 API Key —— 点击「新建 API Key」创建后，前端/后端用 <code>Authorization: Bearer sk-rs-…</code> 调用</div></td></tr>';

    var reveal = state._revealedKey ? '<div class="key-reveal"><div style="flex:1"><div class="small muted" style="margin-bottom:4px">新密钥（仅展示一次，请立即复制保存）</div><code>' + esc(state._revealedKey) + '</code></div><button class="btn primary sm" onclick="rsCopy(' + JSON.stringify(state._revealedKey).replace(/"/g, '&quot;') + ', \'密钥已复制\')">复制</button><button class="btn sm ghost" id="keyRevealedClose">收起</button></div>' : '';
    var keyRequired = data.api_key_required !== false;
    var auth = data.auth_status || {};

    box.innerHTML = '<div class="grid c4" style="margin-bottom:16px">' +
      '<div class="stat"><div class="stat-label">API Key 总数</div><div class="stat-big">' + num(stats.total) + '<small>个</small></div><div class="stat-foot"><span>可用 <b>' + num(stats.active) + '</b></span><span>停用 <b>' + num(stats.disabled) + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">今日调用次数</div><div class="stat-big">' + fmtInt(stats.today_requests) + '<small>次</small></div><div class="stat-foot"><span>成功 <b>' + fmtInt(stats.today_done) + '</b></span><span>累计 <b>' + fmtInt(stats.total_requests) + '</b></span></div></div>' +
      '<div class="stat"><div class="stat-label">访问鉴权</div><div class="stat-big" style="font-size:18px">' + (keyRequired ? '<span class="pill green">强制 API Key</span>' : '<span class="pill orange">本机免 Key</span>') + '</div><div class="stat-foot"><button class="btn sm" id="toggleKeyRequired">' + (keyRequired ? '临时关闭（不推荐）' : '开启强制 Key') + '</button></div></div>' +
      '<div class="stat"><div class="stat-label">后台登录密码</div><div class="stat-big" style="font-size:18px"><span class="pill ' + (auth.password_configured ? 'green' : 'orange') + '">' + (auth.password_configured ? '已设置' : '未设置') + '</span></div><div class="stat-foot"><button class="btn sm" id="changeAdminPwd">修改管理密码</button></div></div>' +
      '</div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">Key 管理中心</h3><div class="btn-row"><button class="btn ghost sm" onclick="rsNav(\'usage\')">查看用量明细 →</button><button class="btn primary" id="uNew">＋ 新建 API Key</button></div></div>' + reveal +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>名称 / 密钥</th><th>角色</th><th>状态</th><th class="num">每日配额</th><th>今日用量</th><th class="num">累计请求</th><th class="num">今日成功</th><th>最近使用</th><th>操作</th></tr></thead><tbody>' + rows + '</tbody></table></div></div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">接入说明</h3></div><div class="small muted" style="line-height:1.9">' +
        '<div>1. 主服务把默认 Key 填入 <code>RETROSIN_INFER_TOKEN</code>，请求会带 <code>Authorization: Bearer &lt;API Key&gt;</code>，所有 <code>/v1</code> 调用都记录到对应 Key 的使用次数。</div>' +
        '<div>2. 支持 <code>X-API-Key</code> 头；服务令牌（环境变量 <code>RETROSIN_INFER_TOKEN</code>）也可直接调用但不计入单个 Key。</div>' +
        '<div>3. 轮换密钥后旧 Key 立即失效；停用 Key 后调用返回 <code>403 KEY_DISABLED</code>；每日配额用完返回 <code>429 QUOTA_EXCEEDED</code>。</div>' +
        (data.service_token_set ? '<div>4. 环境变量 <code>RETROSIN_INFER_TOKEN</code> 当前已设置，可直接作为服务令牌使用。</div>' : '') +
      '</div></div>';

    if ($('#keyRevealedClose')) $('#keyRevealedClose').addEventListener('click', function () { state._revealedKey = ''; paintUsers(state.data.users); });
    $('#uNew').addEventListener('click', function () { openNewUserModal(); });
    $('#toggleKeyRequired').addEventListener('click', async function () {
      if (!keyRequired && !confirm('开启后所有 /v1 请求（含本机）必须带有效 API Key，确定继续？')) return;
      if (keyRequired && !confirm('关闭后本机回环可匿名调用 /v1，且调用不计入任何 Key。确定临时关闭？')) return;
      try {
        await api('/admin/api/settings', { method: 'PUT', body: { api_key_required: !keyRequired } });
        toast(keyRequired ? '已关闭强制 API Key（仅本机免 Key）' : '已开启强制 API Key', 'ok');
        await loadUsers(box, false);
      } catch (err) { toast(err.message, 'error'); }
    });
    $('#changeAdminPwd').addEventListener('click', function () { openChangePwdModal(); });
    $$('[data-uact]', box).forEach(function (btn) {
      btn.addEventListener('click', async function () {
        var act = btn.getAttribute('data-uact');
        var id = btn.getAttribute('data-id');
        try {
          if (act === 'rotate') {
            if (!confirm('轮换后旧密钥立即失效，确定继续？')) return;
            var out = await api('/admin/api/users/' + id + '/rotate', { method: 'POST' });
            state._revealedKey = out.key;
            toast('已轮换，旧密钥已失效', 'ok');
            await loadUsers(box, false);
          } else if (act === 'toggle') {
            var disabled = btn.getAttribute('data-disabled') === '1';
            await api('/admin/api/users/' + id, { method: 'PATCH', body: { disabled: !disabled } });
            toast(disabled ? '已启用' : '已停用', 'ok');
            await loadUsers(box, false);
          } else if (act === 'quota') {
            var cur = btn.getAttribute('data-quota');
            var val = prompt('每日请求配额（0 = 不限）：', cur || '0');
            if (val === null) return;
            var q = Math.max(0, Math.floor(num(val)));
            await api('/admin/api/users/' + id, { method: 'PATCH', body: { quota_daily: q } });
            toast('配额已更新', 'ok');
            await loadUsers(box, false);
          } else if (act === 'delete') {
            var name = btn.getAttribute('data-name');
            if (!confirm('删除「' + name + '」的 API Key？使用该 Key 的调用将立即失败。')) return;
            await api('/admin/api/users/' + id, { method: 'DELETE' });
            toast('已删除', 'ok');
            await loadUsers(box, false);
          }
        } catch (err) { toast(err.message, 'error'); }
      });
    });
  }

  function openNewUserModal() {
    openModal('新建 API Key',
      '<div class="field"><label>名称（用于识别调用来源）</label><input type="text" id="nuName" placeholder="例如：实验室前端 / 同事-张三" maxlength="60"></div>' +
      '<div class="field"><label>每日请求配额（0 = 不限）</label><input type="number" id="nuQuota" min="0" value="0"></div>' +
      '<div class="field"><label class="switch"><input type="checkbox" id="nuAdmin"><span class="track"></span><span>管理员角色（仅展示标记）</span></label></div>',
      '<button class="btn" onclick="closeModal()">取消</button><button class="btn primary" id="nuCreate">创建</button>');
    $('#nuCreate').addEventListener('click', async function () {
      var name = ($('#nuName').value || '').trim();
      if (!name) { toast('请输入名称', 'error'); return; }
      try {
        var out = await api('/admin/api/users', { method: 'POST', body: { name: name, quota_daily: Math.max(0, Math.floor(num($('#nuQuota').value))), role: $('#nuAdmin').checked ? 'admin' : 'user' } });
        state._revealedKey = out.key;
        closeModal();
        toast('已创建 API Key，请立即复制保存', 'ok');
        await loadUsers($('#content'), false);
      } catch (err) { toast(err.message, 'error'); }
    });
  }

  function openChangePwdModal() {
    openModal('修改管理后台密码',
      '<div class="field"><label>当前密码</label><input type="password" id="cpOld" autocomplete="current-password"></div>' +
      '<div class="field"><label>新密码（至少 6 位）</label><input type="password" id="cpNew" autocomplete="new-password"></div>' +
      '<div class="field"><label>确认新密码</label><input type="password" id="cpNew2" autocomplete="new-password"></div>',
      '<button class="btn" onclick="closeModal()">取消</button><button class="btn primary" id="cpSave">保存并重新登录</button>');
    $('#cpSave').addEventListener('click', async function () {
      var oldPwd = $('#cpOld').value || '';
      var newPwd = $('#cpNew').value || '';
      if (newPwd.length < 6) { toast('新密码至少 6 位', 'error'); return; }
      if (newPwd !== ($('#cpNew2').value || '')) { toast('两次输入的新密码不一致', 'error'); return; }
      try {
        var out = await api('/admin/api/auth/password', { method: 'POST', body: { old_password: oldPwd, new_password: newPwd } });
        state.token = out.token;
        localStorage.setItem('rs_admin_token', out.token);
        closeModal();
        toast('密码已更新，旧会话已失效', 'ok');
      } catch (err) { toast(err.message, 'error'); }
    });
  }

  // ------------------------------------------------------------------ 接口文档
  var DOC_TABS = [
    ['models', '模型清单'],
    ['params', '请求参数'],
    ['response', '返回格式'],
    ['endpoints', '端点总览'],
    ['errors', '错误码'],
    ['snippets', '代码示例'],
    ['cli', 'CLI 引擎']
  ];

  function docModeTabs(active, attr) {
    return '<div class="btn-row" style="margin-bottom:12px">' +
      ['predict', 'search', 'feasibility', 'forward'].map(function (m) {
        var names = { predict: 'predict · 单步预测', search: 'search · 多步搜索', feasibility: 'feasibility · 可行性评分', forward: 'forward · 正向预测' };
        return '<button class="btn sm ' + (m === active ? 'primary' : '') + '" data-' + attr + '="' + m + '">' + names[m] + '</button>';
      }).join('') + '</div>';
  }

  function docPre(text, copyAttr, copyVal) {
    var btn = copyAttr ? '<button class="btn sm" data-' + copyAttr + '="' + esc(copyVal) + '">复制</button>' : '';
    return '<div style="position:relative"><pre class="docspre">' + esc(text) + '</pre>' +
      (btn ? '<div style="position:absolute;right:10px;top:8px">' + btn + '</div>' : '') + '</div>';
  }

  function docParamCell(p) {
    if (p.enum && p.enum.length) return '枚举：' + p.enum.join(' / ');
    if (p.type === 'bool') return 'true / false';
    if (p.min !== undefined && p.min !== null) return p.min + ' ~ ' + p.max + (p.type === 'float' ? '（浮点）' : '');
    if (p.type === 'str_list') return '字符串数组或点号分隔 SMILES';
    if (p.type === 'steps') return '数组或单条对象';
    return '字符串';
  }

  function docDefaultCell(p) {
    if (p.required) return '<span class="pill red">必填</span>';
    var d = p.default;
    if (d === '' || d === undefined || d === null) return '—';
    if (Array.isArray(d)) return '[]';
    return '<code>' + esc(String(d)) + '</code>';
  }

  function paintDocs(data) {
    var box = $('#content');
    if (!box) return;
    var d = data && data.docs ? data.docs : {};
    if (!$('#docRoot')) {
      box.innerHTML = '<div id="docRoot"><div id="docHead"></div><div id="docNav"></div><div id="docBody"></div></div>';
      var root = $('#docRoot');
      // 事件委托只绑一次：切 Tab / 复制示例均不重绑
      root.addEventListener('click', function (e) {
        var tab = e.target.closest('[data-doc-tab]');
        if (tab) {
          state.docsTab = tab.getAttribute('data-doc-tab');
          paintDocs(state.data.docs || { docs: d });
          return;
        }
        var modeTab = e.target.closest('[data-doc-mode]');
        if (modeTab) {
          state.docsMode = modeTab.getAttribute('data-doc-mode');
          paintDocs(state.data.docs || { docs: d });
          return;
        }
        var copyTextBtn = e.target.closest('[data-doc-copy-text]');
        if (copyTextBtn) {
          copyText(copyTextBtn.getAttribute('data-doc-copy-text') || '', '已复制');
          return;
        }
        var navBtn = e.target.closest('[data-doc-nav]');
        if (navBtn) {
          if (typeof rsNav === 'function') rsNav(navBtn.getAttribute('data-doc-nav'));
          return;
        }
        var copy = e.target.closest('[data-doc-copy]');
        if (copy) {
          var key = copy.getAttribute('data-doc-copy');
          var snips = ((state.data.docs || {}).docs || {}).snippets || {};
          copyText(snips[key] || '', '示例已复制');
        }
      });
    }
    var auth = d.auth || {};
    var models = d.models || [];
    var modes = d.modes || [];
    var snippets = d.snippets || {};
    var activeMode = modes.filter(function (m) { return m.mode === state.docsMode; })[0] || modes[0] || {};
    var v1url = d.v1_url || '';
    var authOn = !!auth.required;

    paintZone('#docHead',
      '<div class="api-hero">' +
      '<div class="api-hero-head">' +
      '<div class="api-hero-id">' +
      '<div class="api-hero-icon">RS</div>' +
      '<div><h2 class="api-hero-title">API 使用文档</h2>' +
      '<div class="api-hero-sub">统一推理网关 · 像配置大模型 API 一样接入</div></div>' +
      '</div>' +
      '<div class="api-hero-badges">' +
      '<span class="pill blue">' + esc(d.protocol || 'RSIP v1') + ' · v' + esc(d.version || '') + '</span>' +
      '<span class="pill ' + (authOn ? 'green' : 'orange') + '"><i class="dot"></i>' + (authOn ? 'API Key 鉴权已开启' : '免鉴权') + '</span>' +
      '</div>' +
      '</div>' +
      '<div class="api-endpoint">' +
      '<div class="api-endpoint-label"><span>Base URL</span><span class="api-endpoint-hint">所有业务接口的统一前缀</span></div>' +
      '<div class="api-endpoint-row">' +
      '<div class="api-endpoint-url mono" title="' + esc(v1url) + '">' + esc(v1url) + '</div>' +
      '<div class="btn-row">' +
      '<button class="btn sm" data-doc-copy-text="' + esc(v1url) + '">复制地址</button>' +
      '<button class="btn sm primary" data-doc-copy="curl_infer">复制 cURL 示例</button>' +
      '</div>' +
      '</div>' +
      '</div>' +
      '<div class="api-facts">' +
      '<div class="api-fact">' +
      '<div class="api-fact-label">鉴权方式</div>' +
      '<div class="api-fact-value mono">' + esc(auth.header || '无需鉴权') + '</div>' +
      '<div class="api-fact-sub mono">或 ' + esc(auth.alt_header || '—') + '</div>' +
      '</div>' +
      '<div class="api-fact">' +
      '<div class="api-fact-label">默认模型</div>' +
      '<div class="api-fact-value"><code class="api-code">' + esc(d.default_model || '—') + '</code></div>' +
      '<div class="api-fact-sub">允许调用方切换：' + (d.allow_model_switch ? '是' : '否') + '</div>' +
      '</div>' +
      '<div class="api-fact api-fact--wide">' +
      '<div class="api-fact-label">当前设备</div>' +
      '<div class="api-fact-value small">' + esc(d.device_summary || '—') + '</div>' +
      '</div>' +
      '</div>' +
      '<div class="api-note">' +
      '<span class="api-note-ico">i</span>' +
      '<span>所有业务接口均为 JSON；鉴权 Key 在 <button class="link-btn" data-doc-nav="users">Key 管理中心</button> 创建，调用次数按 Key 计入 <button class="link-btn" data-doc-nav="usage">用量管理</button>。FastAPI OpenAPI 原始文档见 <a href="/docs" target="_blank" rel="noopener">/docs</a>。</span>' +
      '</div>' +
      '</div>');

    paintZone('#docNav',
      '<div class="doc-tabs">' + DOC_TABS.map(function (t) {
        return '<button class="doc-tab ' + (state.docsTab === t[0] ? 'active' : '') + '" data-doc-tab="' + t[0] + '">' + t[1] + '</button>';
      }).join('') + '</div>');

    var body = '';
    if (state.docsTab === 'models') {
      body = '<div class="card"><div class="card-head"><h3 class="card-title">模型清单与能力边界</h3><span class="card-sub">内存/显存为峰值估算，加载前会按当前空闲资源做守卫</span></div>' +
        '<div class="grid c2">' + models.map(function (m) {
          var stateCls = m.state === 'ready' ? 'green' : (m.state === 'loading' ? 'blue' : (m.installed ? '' : 'orange'));
          var stateLabel = m.state === 'ready' ? '已就绪' : (m.state === 'loading' ? '加载中' : (m.installed ? '未加载' : '未安装'));
          return '<div class="model-card ' + (m.state === 'ready' ? 'ready' : '') + '">' +
            '<div class="model-head"><div class="model-name">' + esc(m.label) +
            (m.is_default ? ' <span class="pill blue">默认</span>' : '') +
            (m.recommended ? ' <span class="pill green">硬件推荐</span>' : '') +
            '</div><span class="pill ' + stateCls + '">' + stateLabel + '</span></div>' +
            '<div class="model-meta"><span>key：<code>' + esc(m.key) + '</code></span><span>类型：' + (m.tier === 'forward' ? '正向模型' : '逆向模型') + '</span></div>' +
            '<div class="model-desc">' + esc(m.desc) + '</div>' +
            '<div class="model-meta"><span>峰值内存 <b>' + m.est_memory_gb + ' GB</b></span><span>峰值显存 <b>' + m.est_vram_gb + ' GB</b></span><span>首次加载 <b>约 ' + m.est_load_s + ' s</b></span><span>能力档 <b>' + m.capability + '</b></span></div>' +
            '<div class="model-meta"><span>支持模式：<b>' + m.modes.join(' / ') + '</b></span><span>CLI 搜索：<b>' + (m.cli_supported ? '支持' : '不支持') + '</b></span></div>' +
            '<div class="small muted">目录：<code>' + esc(m.dirname) + '</code>' + (m.hardware_reason ? ' · ' + esc(m.hardware_reason) : '') + '</div>' +
            (m.load_seconds ? '<div class="small muted">最近一次加载耗时：' + m.load_seconds + ' s</div>' : '') +
            '</div>';
        }).join('') + '</div></div>';
    } else if (state.docsTab === 'params') {
      body = '<div class="card"><div class="card-head"><h3 class="card-title">统一推理请求参数</h3><span class="card-sub">POST ' + esc(d.v1_url || '/v1') + '/infer；不传 mode 时按参数自动判定</span></div>' +
        docModeTabs(state.docsMode, 'doc-mode') +
        '<div class="banner info">当前模式：<b>' + esc(activeMode.title || '') + '</b> · ' + esc(activeMode.desc || '') + ' 适用模型：' + esc(activeMode.default_model || '') + '</div>' +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>字段</th><th>类型</th><th>默认值</th><th>取值约束</th><th>说明</th></tr></thead><tbody>' +
        (activeMode.params || []).map(function (p) {
          return '<tr><td class="mono"><b>' + esc(p.name) + '</b></td><td class="mono small">' + esc(p.type) + '</td><td>' + docDefaultCell(p) + '</td><td class="small">' + esc(docParamCell(p)) + '</td><td>' + esc(p.desc) + '</td></tr>';
        }).join('') +
        '</tbody></table></div>' +
        '<div class="sep"></div><div class="small muted">顶层信封字段：<code>model</code>（指定模型 key）、<code>mode</code>、<code>client_request_id</code>（幂等去重）。异步作业用 <code>POST /v1/jobs</code>：<code>{kind, params, model?, client_request_id?}</code>，其中 <code>params</code> 即上表字段。</div>' +
        '</div>';
    } else if (state.docsTab === 'response') {
      var env = d.envelope || {};
      body = '<div class="card"><div class="card-head"><h3 class="card-title">统一响应信封</h3><span class="card-sub">/v1/infer、/v1/predict、/v1/search、/v1/forward 共用</span></div>' +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>字段</th><th>说明</th></tr></thead><tbody>' +
        Object.keys(env.sync || {}).map(function (k) { return '<tr><td class="mono"><b>' + esc(k) + '</b></td><td>' + esc(env.sync[k]) + '</td></tr>'; }).join('') +
        '</tbody></table></div></div>' +
        '<div class="card" style="margin-top:14px"><div class="card-head"><h3 class="card-title">result 数据格式</h3><span class="card-sub">按 mode 区分</span></div>' +
        docModeTabs(state.docsMode, 'doc-mode') +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>字段</th><th>说明</th></tr></thead><tbody>' +
        Object.keys(activeMode.result_schema || {}).map(function (k) { return '<tr><td class="mono"><b>' + esc(k) + '</b></td><td>' + esc(activeMode.result_schema[k]) + '</td></tr>'; }).join('') +
        '</tbody></table></div>' +
        '<div class="sep"></div><div class="small" style="margin-bottom:6px"><b>返回示例</b></div>' +
        docPre(JSON.stringify(activeMode.example_response || {}, null, 2)) +
        '<div class="sep"></div><div class="small" style="margin-bottom:6px"><b>对应的请求示例</b></div>' +
        docPre(JSON.stringify(activeMode.example_request || {}, null, 2)) +
        '</div>' +
        '<div class="card" style="margin-top:14px"><div class="card-head"><h3 class="card-title">异步作业与 SSE</h3></div>' +
        '<div class="grid c2"><div><div class="small" style="margin-bottom:6px"><b>POST /v1/jobs 返回</b></div>' + docPre(JSON.stringify(env.async_submit || {}, null, 2)) + '</div>' +
        '<div><div class="small" style="margin-bottom:6px"><b>GET /v1/jobs/{id} 快照字段</b></div>' + docPre(JSON.stringify(env.job_snapshot || {}, null, 2)) + '</div></div>' +
        '<div class="small muted" style="margin-top:10px">SSE：<code>GET /v1/jobs/{job_id}/events</code> 依次推送 <code>snapshot</code> / <code>progress</code> / <code>log</code> / <code>done|failed|cancelled</code>；重连带 <code>Last-Event-ID</code> 断点续传。</div>' +
        '</div>';
    } else if (state.docsTab === 'endpoints') {
      body = '<div class="card"><div class="card-head"><h3 class="card-title">全部 HTTP 端点</h3><span class="card-sub">' + esc(d.base_url || '') + ' 为服务根地址</span></div>' +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>方法</th><th>路径</th><th>API Key</th><th>说明</th></tr></thead><tbody>' +
        (d.endpoints || []).map(function (ep) {
          return '<tr><td class="mono"><span class="pill ' + (ep.method === 'POST' ? 'purple' : 'blue') + '">' + ep.method + '</span></td><td class="mono"><b>' + esc(ep.path) + '</b></td><td>' + esc(ep.auth) + '</td><td>' + esc(ep.desc) + '</td></tr>';
        }).join('') + '</tbody></table></div></div>';
    } else if (state.docsTab === 'errors') {
      body = '<div class="card"><div class="card-head"><h3 class="card-title">错误码</h3><span class="card-sub">错误响应统一为 <code>{ok:false, error, message, code}</code></span></div>' +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>HTTP / code</th><th>含义与处理建议</th></tr></thead><tbody>' +
        (d.error_codes || []).map(function (er) { return '<tr><td class="mono nowrap">' + esc(er.code) + '</td><td>' + esc(er.desc) + '</td></tr>'; }).join('') +
        '</tbody></table></div></div>';
    } else if (state.docsTab === 'snippets') {
      var titles = { curl_infer: 'curl · 统一入口 /v1/infer', curl_predict: 'curl · 单步预测 /v1/predict', curl_search: 'curl · 多步搜索（默认预设）', curl_search_cli: 'curl · 多步搜索（fast 预设 · 上游等价）', js_fetch: 'JavaScript fetch', python: 'Python requests' };
      body = '<div class="grid c2">' + Object.keys(snippets).map(function (k) {
        return '<div class="card"><div class="card-head"><h3 class="card-title">' + (titles[k] || k) + '</h3><button class="btn sm" data-doc-copy="' + k + '">复制</button></div>' + docPre(snippets[k]) + '</div>';
      }).join('') + '</div>';
    } else if (state.docsTab === 'cli') {
      body = '<div class="card"><div class="card-head"><h3 class="card-title">多步搜索预设 · preset</h3><span class="card-sub">统一 /v1/infer 与常驻 worker，显式参数覆盖预设；search_backend 为旧别名</span></div>' +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>预设</th><th>策略</th><th>特点</th></tr></thead><tbody>' +
        '<tr><td class="mono"><code>fast</code></td><td>上游 CLI 等价（默认）</td><td><code>retro_star + constant</code>、<code>prevent_repeat_mol_in_trees=true</code>；秒级、零落盘</td></tr>' +
        '<tr><td class="mono"><code>balanced</code></td><td>复杂度启发式</td><td><code>retro_star + complexity</code>，预算有限时更容易走通单条分支</td></tr>' +
        '<tr><td class="mono"><code>broad</code></td><td>广度优先</td><td><code>bfs</code>，覆盖更全但模型调用预算消耗更快</td></tr>' +
        '<tr><td class="mono"><code>verified</code></td><td>正向过滤</td><td>在 <code>fast</code> 基础上启用独立正向模型过滤，返回 <code>acceptance_rate</code></td></tr>' +
        '<tr><td class="mono"><code>mcts</code></td><td>蒙特卡洛树（上游 MCTSConfig）</td><td><code>MolSetMCTS + MolSetGraph</code>，节点为待分解分子集合、边挂反应，P-UCB 逐条模拟展开；复用逆向模型作 policy</td></tr>' +
        '<tr><td class="mono"><code>pdvn</code></td><td>双价值树（上游 PDVNConfig）</td><td><code>PDVN_MCTS + AndOrGraph</code>，可合成性/成本双价值 + <code>c_dead</code> 死胡同惩罚</td></tr>' +
        '<tr><td class="mono"><code>search_backend</code></td><td>兼容别名</td><td><code>cli → fast</code>、<code>resident → balanced</code>，不再区分进程或引擎</td></tr>' +
        '</tbody></table></div><div class="sep"></div>' +
        '<div class="small" style="margin-bottom:8px"><b>使用须知</b></div><ul class="small muted" style="margin:0;padding-left:18px;line-height:1.8">' +
        (d.cli_notes || []).map(function (n) { return '<li>' + esc(n) + '</li>'; }).join('') + '</ul>' +
        '<div class="sep"></div><div class="small" style="margin-bottom:6px"><b>fast 预设请求示例</b></div>' +
        docPre((snippets || {}).curl_search_cli || '', 'doc-copy', 'curl_search_cli') +
        '</div>' +
        '<div class="card" style="margin-top:14px"><div class="card-head"><h3 class="card-title">参数来源对照 · 上游 vs 服务层</h3><span class="card-sub">哪些是 syntheseus / retrochimera CLI 原生配置，哪些是本服务扩展</span></div>' +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>本服务参数</th><th>上游对应字段</th><th>来源</th><th>说明</th></tr></thead><tbody>' +
        (d.upstream_param_map || []).map(function (m) {
          var cls = m.kind === '上游映射' ? 'green' : (m.kind === '服务层扩展' ? 'purple' : 'blue');
          return '<tr><td class="mono"><b>' + esc(m.param) + '</b></td><td class="mono small">' + esc(m.upstream) + '</td><td><span class="pill ' + cls + '">' + esc(m.kind) + '</span></td><td class="small">' + esc(m.note) + '</td></tr>';
        }).join('') +
        '</tbody></table></div></div>';
    }
    paintZone('#docBody', body);
  }

  async function loadDocs(box, showLoading) {
    var data = await api('/admin/api/docs');
    if (state.page !== 'docs') return;
    state.data.docs = { docs: data };
    renderIfChanged('docs', state.data.docs);
  }

  // ------------------------------------------------------------------ 日志
  function paintLogs(data) {
    var box = $('#content');
    var logs = data.logs || [];
    var levels = [['', '全部'], ['info', 'INFO'], ['warn', 'WARN'], ['error', 'ERROR']];
    var filterHtml = '<div class="btn-row" style="margin-bottom:12px">' + levels.map(function (l) {
      return '<button class="btn sm ' + (state.logsLevel === l[0] ? 'primary' : '') + '" data-lvl="' + l[0] + '">' + l[1] + '</button>';
    }).join('') + '<span class="small muted" style="margin-left:8px">共 ' + logs.length + ' 条（最多保留最近 2000 条）</span></div>';
    var rows = logs.length ? logs.map(function (l) {
      var cls = l.level === 'error' ? 'error' : (l.level === 'warn' ? 'warn' : 'info');
      return '<div class="log-row"><span class="log-time">' + fmtTime(l.ts) + '</span><span class="lvl ' + cls + '">' + esc(l.level.toUpperCase()) + '</span><span class="log-src">' + esc(l.source) + '</span><span style="flex:1;word-break:break-word">' + esc(l.message) + '</span></div>';
    }).join('') : '<div class="empty">暂无日志</div>';
    box.innerHTML = '<div class="card"><div class="card-head"><h3 class="card-title">系统日志</h3><button class="btn sm danger" id="lgClear">清空日志</button></div>' + filterHtml + rows + '</div>';
    $$('[data-lvl]', box).forEach(function (btn) {
      btn.addEventListener('click', function () { state.logsLevel = btn.getAttribute('data-lvl'); loadLogs(box, true); });
    });
    $('#lgClear').addEventListener('click', async function () {
      if (!confirm('确定清空所有系统日志？')) return;
      try { await api('/admin/api/logs', { method: 'DELETE' }); toast('已清空', 'ok'); await loadLogs(box, false); } catch (err) { toast(err.message, 'error'); }
    });
  }

  async function loadLogs(box, showLoading) {
    var data = await api('/admin/api/logs?limit=200&level=' + encodeURIComponent(state.logsLevel));
    if (state.page !== 'logs') return;
    state.data.logs = data;
    renderIfChanged('logs', data);
  }

  // ------------------------------------------------------------------ 运行环境（只读）
  async function loadSettings(box, showLoading) {
    var data = await api('/admin/api/settings');
    if (state.page !== 'settings') return;
    state.data.settings = { settings: data };
    renderIfChanged('settings', state.data.settings);
  }

  function paintSettings(data) {
    var box = $('#content');
    if (!box) return;
    if (!$('#stRoot')) {
      box.innerHTML = '<div id="stRoot"><div id="stEnv"></div><div id="stRuntime"></div></div>';
    }
    var s = (data && data.settings) || {};
    var env = s.env || {};
    var envRows = Object.keys(env).map(function (k) {
      return '<tr><td class="mono small">' + esc(k) + '</td><td class="mono small">' + esc(env[k]) + '</td></tr>';
    }).join('');

    paintZone('#stEnv',
      '<div class="card"><div class="card-head"><h3 class="card-title">运行环境（只读）</h3><span class="card-sub">修改请编辑 model-backend/.env 后重启服务</span></div>' +
        '<div class="table-wrap"><table class="tbl"><thead><tr><th>环境变量</th><th>当前值</th></tr></thead><tbody>' + envRows + '</tbody></table></div>' +
        '<div class="sep"></div><div class="kv small"><span class="k">平台</span><span>' + esc((s.platform || {}).os) + ' · Python ' + esc((s.platform || {}).python) + ' · CPU ' + num((s.platform || {}).cpu_count) + ' 核</span>' +
        '<span class="k">主机名</span><span>' + esc(s.hostname) + '</span>' +
        '<span class="k">SQLite</span><span class="mono">' + esc(s.db_path) + '</span>' +
        '<span class="k">数据目录说明</span><span><code>infer.sqlite3</code> 用量/用户/配置/日志 · <code>state/</code> 模型 worker 状态 · <code>logs/</code> worker 输出日志</span></div></div>');
    paintZone('#stRuntime',
      '<div class="card"><div class="card-head"><h3 class="card-title">运行时设置（当前生效值）</h3><button class="btn sm ghost" onclick="rsNav(\'models\')">去修改</button></div>' +
        '<div class="kv small">' + Object.keys(s.settings || {}).filter(function (k) { return k.indexOf('_masked') < 0 && k.indexOf('_set') < 0 && k !== 'env_overrides'; }).map(function (k) {
          var v = s.settings[k];
          if (typeof v === 'boolean') v = v ? '开启' : '关闭';
          else if (Array.isArray(v)) v = v.length ? v.join(', ') : '（空）';
          return '<span class="k mono">' + esc(k) + '</span><span>' + esc(v) + '</span>';
        }).join('') + '</div></div>');
  }

  window.rsNav = function (page) { navigate(page); };

  document.addEventListener('DOMContentLoaded', boot);
})();
