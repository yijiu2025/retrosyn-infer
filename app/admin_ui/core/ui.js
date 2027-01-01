/* 公共片段：状态标识、模型卡片、云端状态行、图表、三步接入 */
import { esc, num, fmtInt, fmtNum, fmtPct, fmtMs, fmtBytes, fmtDuration, fmtAgo, fmtEta, loadingLabel, icon, SNIPPET_TITLES } from './util.js';

export const PAGE_TITLES = {
  overview: '概览', usage: '用量统计', models: '模型管理', install: '安装模型', jobs: '任务中心',
  account: '账号与同步', provider: '算力共享', access: '接入指南', users: 'Key 管理',
  docs: '接口文档', debug: '模型调试', logs: '运行日志', settings: '系统设置', about: '关于'
};
export const MODEL_STATE = {
  ready: { label: '已就绪', cls: 'green', dot: 'green' },
  loading: { label: '加载中', cls: 'blue', dot: 'blue' },
  unloaded: { label: '未加载', cls: '', dot: '' },
  failed: { label: '加载失败', cls: 'red', dot: 'red' },
  unavailable: { label: '未安装', cls: 'orange', dot: 'orange' }
};
export const JOB_STATUS = {
  queued: { label: '排队中', cls: 'purple' }, running: { label: '执行中', cls: 'blue' },
  done: { label: '已完成', cls: 'green' }, failed: { label: '失败', cls: 'red' },
  cancelled: { label: '已取消', cls: '' }
};
export const PROVIDER_STATUS = {
  disabled: { label: '未启用', cls: '' }, unconfigured: { label: '待配置', cls: 'orange' },
  connecting: { label: '连接中', cls: 'blue' }, online: { label: '在线', cls: 'green' },
  unsupported: { label: '后台未支持', cls: 'orange' }, unauthorized: { label: 'Token 无效', cls: 'red' },
  offline: { label: '离线', cls: 'red' }, error: { label: '异常', cls: 'red' }
};
export const ACT_BUSY_LABEL = { load: '加载请求中…', unload: '卸载中…', default: '设置中…', reset: '重置中…' };

/* 任务/用量「来源」中文语义（后端取值：sync / api / community）：
 * - sync = 同步调用 POST /（/v1/infer 等）阻塞执行完即返回
 * - api  = 异步作业 POST action=jobs 提交，排队后执行
 * - community = 共享算力接到的社区任务 */
export const SOURCE_LABEL = {
  sync: '同步调用',
  api: '异步作业',
  community: '社区任务',
  admin: '调试调用',
  local: '本机调用',
};
export const SOURCE_HINT = {
  sync: '直接 POST 接口，同步等待结果返回',
  api: '用 action=jobs 提交，排队后异步执行',
  community: '开启共享算力后从云端领取的社区任务',
  admin: '管理后台「模型调试」页直接发起的测试调用',
};
export function sourceLabel(source) {
  const k = String(source || '').toLowerCase();
  return SOURCE_LABEL[k] || (source ? String(source) : '—');
}
export function sourcePill(source) {
  const k = String(source || '').toLowerCase();
  const cls = k === 'community' ? 'purple' : (k === 'sync' ? 'blue' : (k === 'api' ? '' : ''));
  const hint = SOURCE_HINT[k] || '';
  return '<span class="pill ' + cls + '"' + (hint ? ' title="' + esc(hint) + '"' : '') + '>' + esc(sourceLabel(source)) + '</span>';
}

const levelClass = pct => Math.max(1, Math.min(10, Math.ceil(num(pct) / 10))) || 1;

export function statePill(stateName) {
  const m = MODEL_STATE[stateName] || { label: stateName || '未知', cls: '' };
  return '<span class="pill ' + m.cls + '"><span class="dot ' + (m.dot || '') + '"></span>' + esc(m.label) + '</span>';
}
export function jobPill(status) {
  const m = JOB_STATUS[status] || { label: status || '—', cls: '' };
  return '<span class="pill ' + m.cls + '">' + esc(m.label) + '</span>';
}
export function meterBar(pct, cls = '') {
  return '<progress class="' + cls + '" value="' + Math.max(0, Math.min(100, num(pct))) + '" max="100"></progress>';
}
export function barChart(items) {
  if (!items.length) return '<div class="empty">暂无数据</div>';
  let max = 0;
  items.forEach(it => { if (num(it.value) > max) max = num(it.value); });
  const showVal = items.length <= 10;
  return '<div class="bars">' + items.map(it => {
    const h = levelClass(max > 0 ? num(it.value) / max * 100 : 0);
    const label = showVal ? '<b>' + fmtInt(it.value) + '</b> ' + esc(it.label) : esc(it.label);
    return '<div class="bar-col" title="' + esc(it.tip || it.label) + '"><div class="bar h' + h + (num(it.value) ? '' : ' zero') + '"></div><div class="bar-label">' + label + '</div></div>';
  }).join('') + '</div>';
}
export function hourBars(hours) {
  let max = 0;
  hours.forEach(v => { if (v > max) max = v; });
  return '<div class="hour-bars">' + hours.map((v, i) =>
    '<div class="hb h' + levelClass(max > 0 ? v / max * 100 : 0) + '" title="' + i + ':00 · ' + v + ' 次"></div>'
  ).join('') + '</div><div class="hour-axis"><span>0 时</span><span>6 时</span><span>12 时</span><span>18 时</span><span>23 时</span></div>';
}
export function barItem(label, detail, pct, cls = '') {
  return '<div class="bar-item"><div class="bar-item-head"><span>' + esc(label) + (detail ? ' <span class="muted">' + esc(detail) + '</span>' : '') +
    '</span><span class="muted">' + fmtPct(pct) + '</span></div>' + meterBar(Math.max(2, num(pct) * 100), cls) + '</div>';
}

/* 运行环境异常（缺 PyTorch / 依赖不完整）时的跳转入口：直达「系统设置 → 运行环境」修复页。
 * data-settings-tab 由 core/app.js 的全局点击处理识别，导航前先切到对应标签页。 */
export function envFixBtn(label) {
  return '<button class="btn sm" data-nav="settings" data-settings-tab="env">' + esc(label || '修复运行环境') + ' ' + icon('arrow') + '</button>';
}
export function modelActBtn(act, key, label, cls, busy, extraDisabled) {
  const dis = (busy || extraDisabled) ? ' disabled' : '';
  const text = busy === act ? (ACT_BUSY_LABEL[act] || '处理中…') : label;
  return '<button class="btn ' + cls + ' sm" data-act="' + act + '" data-key="' + esc(key) + '"' + dis + '>' + esc(text) + '</button>';
}
/* 模型列表：单表横向排列（每行一个模型），保留状态 / 进度 / 资源 / 运行指标 / 操作。
 * 已安装模型在上、未安装模型分组在下；加载进度由 core/state.js 的 patchLiveProgress() 就地刷新。 */
function modelRowHtml(m, opts = {}) {
  const r = (opts.recByKey || {})[m.key] || null;
  const avail = opts.available || [];
  const busy = (opts.busy && opts.busy[m.key]) || '';
  const badges = [];
  if (m.default) badges.push('<span class="pill blue">默认</span>');
  if (m.preload) badges.push('<span class="pill purple">预加载</span>');
  if (opts.primary === m.key) badges.push('<span class="pill green">硬件推荐</span>');
  if (avail.includes(m.key)) badges.push('<span class="pill blue">可调用</span>');
  if (r && !r.can_run_now && m.installed) badges.push('<span class="pill red">' + (r.env_issue ? '环境缺失' : '资源不足') + '</span>');
  if (m.tier === 'forward') badges.push('<span class="pill purple">独立进程</span>');

  let actions = '';
  if (m.state === 'unloaded' || m.state === 'failed') actions += modelActBtn('load', m.key, m.state === 'failed' ? '重试加载' : '加载', 'primary', busy, !m.installed);
  if (m.state === 'ready' || m.state === 'loading') actions += modelActBtn('unload', m.key, m.state === 'loading' ? '取消加载' : '卸载', 'danger', busy, false);
  if (m.state === 'failed') actions += modelActBtn('reset', m.key, '重置状态', '', busy, false);
  if (m.installed && !m.default && m.tier !== 'forward') actions += modelActBtn('default', m.key, '设为默认', '', busy, false);
  if (!m.installed) actions += '<button class="btn sm" data-nav="install">安装权重 ' + icon('arrow') + '</button>';
  if (r && r.env_issue && m.installed) actions += envFixBtn('修复环境');
  if (!actions) actions = '<span class="small muted">—</span>';

  let stateCell = statePill(m.state);
  if (m.state === 'loading') {
    stateCell += '<div class="md-prog-wrap"><progress class="md-prog" value="' + Math.max(3, Math.min(100, num(m.progress))) + '" max="100"></progress></div>';
  } else if (m.state === 'failed') {
    stateCell += '<div class="md-prog-wrap"><progress class="md-prog red" value="100" max="100"></progress></div>';
  }

  let resCell;
  if (m.installed) {
    resCell = '<div class="md-cell-line"><span>大小 <b>' + fmtBytes(m.size_bytes) + '</b></span></div>' +
      '<div class="md-cell-line"><span>预估内存 <b>~' + fmtNum(m.est_memory_gb) + ' GB</b></span></div>' +
      '<div class="md-cell-line"><span class="mono">端口 ' + esc(m.port) + '</span></div>';
  } else {
    resCell = '<div class="small muted">权重未安装</div><div class="md-sub">下载或导入后即可加载</div>';
  }

  let runCell = '<span class="small muted">—</span>';
  if (m.state === 'ready') {
    runCell = '<div class="md-cell-line"><span>启动 <b>' + fmtDuration(m.load_seconds) + '</b></span><span>调用 <b>' + (m.last_call_ms ? fmtMs(m.last_call_ms) : '—') + '</b></span></div>' +
      '<div class="md-cell-line"><span>已常驻 <b>' + fmtAgo(m.loaded_at) + '</b></span><span>PID <b>' + esc(m.pid || '—') + '</b></span></div>' +
      (m.inflight ? '<div class="md-cell-line"><span class="pill blue">执行中 ' + m.inflight + '</span></div>' : '');
  } else if (m.state === 'loading') {
    runCell = '<div class="live-phase small muted" title="按历史加载耗时与实时进度估算">' + esc(loadingLabel(m)) + '</div>' +
      (m.eta_basis ? '<div class="md-sub">估算依据：' + esc(m.eta_basis) + '</div>' : '');
  } else if (m.state === 'failed') {
    runCell = '<div class="small err-text">' + esc(m.error || '加载失败') + '</div>' +
      (r && r.env_issue ? '<div class="md-sub">' + envFixBtn('前往修复运行环境') + '</div>' : '');
  } else if (m.state === 'unloaded') {
    runCell = '<span class="small muted">已安装，未加载</span>';
  }

  const liveKey = String(m.key).replace(/[^a-zA-Z0-9_-]/g, '');
  return '<tr class="md-row md-row-' + esc(m.state) + '" data-live-key="' + esc(liveKey) + '">' +
    '<td><div class="md-name"><span>' + esc(m.label) + '</span>' + badges.join('') + '</div>' +
      '<div class="md-sub"><span class="mono">' + esc(m.key) + '</span> · <span class="mono">' + esc(m.dirname) + '</span></div>' +
      '<div class="md-desc" title="' + esc(m.desc) + '">' + esc(m.desc) + '</div></td>' +
    '<td>' + stateCell + '</td>' +
    '<td>' + resCell + '</td>' +
    '<td>' + runCell + '</td>' +
    '<td><div class="md-actions">' + actions + '</div></td></tr>';
}

export function modelTableHtml(models, opts = {}) {
  const list = models || [];
  const installed = list.filter(m => m.installed);
  const missing = list.filter(m => !m.installed);
  if (!list.length) return '<div class="empty">暂无模型</div>';
  const rows = installed.map(m => modelRowHtml(m, opts)).join('');
  const missRows = missing.length
    ? '<tbody><tr class="md-sec-row"><td colspan="5"><span class="md-sec-title">未安装权重</span><span class="pill orange">' + missing.length + '</span>' +
      '<span class="md-sec-note">前往「安装模型」在线下载或导入 zip 压缩包，装好后回到本页加载</span></td></tr>' +
      missing.map(m => modelRowHtml(m, opts)).join('') + '</tbody>'
    : '';
  return '<div class="table-wrap"><table class="tbl md-tbl"><thead><tr>' +
    '<th>模型</th><th class="md-col-state">状态</th><th class="md-col-res">资源占用</th><th class="md-col-run">运行指标</th><th class="md-col-act">操作</th>' +
    '</tr></thead><tbody>' + rows + '</tbody>' + missRows + '</table></div>';
}

export function hardwarePanelHtml(data) {
  const dev = data.hardware || {}, cpu = dev.cpu || {}, mem = dev.memory || {}, gpu = dev.gpu;
  const recs = data.recommendations || [], primary = data.recommended_primary || '';
  return '<div class="card"><div class="card-head"><h3 class="card-title">设备硬件与实时推荐模型</h3>' +
    '<span class="card-sub">启动前按空闲资源硬守卫，不足不启动</span></div>' +
    '<div class="grid c2 hw-grid">' +
      '<div class="stat"><div class="stat-label">CPU</div><div class="stat-big">' + num(cpu.cores) + '<small>核</small></div><div class="stat-foot"><span>' + esc(cpu.model || '未知') + '</span></div></div>' +
      '<div class="stat"><div class="stat-label">系统内存</div><div class="stat-big">' + num(mem.total_gb) + '<small>GB</small></div><div class="stat-foot"><span>可用 <b>' + num(mem.available_gb) + 'GB</b></span><span>占用 ' + num(mem.percent) + '%</span></div></div>' +
      '<div class="stat"><div class="stat-label">显卡 / 空闲显存</div><div class="stat-big">' + esc(gpu ? gpu.name : '未检测到') + '</div><div class="stat-foot"><span>' + (gpu ? '总 ' + Math.round(gpu.memory_total_mb / 1024) + 'G · 空闲 ' + Math.round(gpu.memory_free_mb / 1024) + 'G' : 'CUDA 推理不可用') + '</span></div></div>' +
      '<div class="stat"><div class="stat-label">推荐首选 / 可调用</div><div class="stat-big">' + esc(primary || '无可用模型') + '</div><div class="stat-foot"><span>' + esc((data.available_models || []).join(' / ') || '无') + '</span></div></div>' +
      (data.lazy_models && data.lazy_models.length ? '<div class="stat"><div class="stat-label">可懒加载</div><div class="stat-big">' + esc(data.lazy_models.join(' / ')) + '</div><div class="stat-foot"><span>懒加载已开启：请求时自动加载后再执行</span></div></div>' : '') +
    '</div><div class="sep"></div>' +
    recs.map(r => '<div class="log-row"><span class="pill ' + (r.can_run_now ? 'green' : (r.can_run_idle ? 'blue' : 'red')) + '">' + esc(r.key) +
      (r.key === primary ? ' · 推荐首选' : (r.tier === 'forward' ? ' · 独立正向' : '')) + '</span>' +
      '<span class="grow">' + esc(r.reason) + '</span><span class="small muted mono">内存 ' + r.est_ram_gb + 'G / 显存 ' + r.est_vram_gb + 'G</span></div>').join('') +
    '</div>';
}

/* 统一云端状态行：账号页用 detail=true；未登录提示由顶栏置顶提醒（#cloudNotice）统一承担，这里只返回空串避免重复横幅 */
export function cloudLineHtml(cloud, detail = false) {
  const c = cloud || { logged_in: false };
  if (!c.logged_in) return '';
  const u = c.user || {}, cred = c.credits || {}, contrib = c.contribution || {};
  const name = u.name || u.username || u.uid || '已登录';
  return '<div class="cloud-line"><div class="row">' + icon('cloud') +
    '<span class="pill green">已登录</span><span>' + esc(name) + ' · 算力池 ' + fmtNum(cred.earn_balance) +
    ' 分 · 购买池 ' + fmtNum(cred.purchased_balance) + ' 分 · 贡献 ' + fmtNum(contrib.credits) + ' 分</span></div>' +
    (detail ? '' : '<div class="btn-row"><button class="btn sm" data-nav="account">账号与同步</button>' +
      '<button class="btn primary sm" data-global="cloud-sync">立即同步</button></div>') + '</div>';
}

/* 三步接入：只保留配置所需信息 + 一个最小示例，详细端点与示例归「接口文档」。
 * 第 ① 步展示本地接入地址（当前访问来源），复制时直接复制该地址。 */
export function accessGuideHtml(a) {
  const rawUrl = a.endpoint_url || a.base_url || '';
  const origin = (typeof location !== 'undefined' && location.origin) || '';
  const baseUrl = (rawUrl && rawUrl !== '{base_url}' ? rawUrl : origin).replace(/\/+$/, '');
  const endpointUrl = baseUrl ? baseUrl + '/' : '';
  const keyList = a.users || [];
  const curl = ((a.snippets || {}).curl_infer || '').replace(/\{base_url\}\/?/g, endpointUrl || '/');
  return '<div class="card"><div class="card-head"><h3 class="card-title">三步接入</h3>' +
    '<button class="btn sm ghost" data-nav="docs">完整接口文档 ' + icon('arrow') + '</button></div>' +
    '<div class="access-steps">' +
      '<div class="group"><div class="access-step-title"><i class="access-step-num">1</i>统一接口地址</div>' +
        '<div class="copy-box"><code class="endpoint-chip" title="' + esc(endpointUrl || 'POST /') + '">' +
        '<span class="endpoint-method">POST</span>' +
        (endpointUrl ? '<span class="endpoint-url-text">' + esc(endpointUrl) + '</span>' : '<span>/</span>') + '</code>' +
        '<button class="btn sm" data-global="copy-endpoint"' + (endpointUrl ? ' data-url="' + esc(endpointUrl) + '"' : '') + '>' + icon('copy') + '<span>复制</span></button></div>' +
        '<div class="small muted">本地接入地址 · 所有能力共用一个入口，用 action 区分</div></div>' +
      '<div class="group"><div class="access-step-title"><i class="access-step-num">2</i>API Key</div>' +
        '<div class="btn-row"><span class="pill ' + (a.auth_required ? 'green' : 'orange') + '">' + (a.auth_required ? '强制鉴权' : '仅本机免 Key') + '</span>' +
        '<button class="btn sm ghost" data-nav="users">Key 管理 ' + icon('arrow') + '</button></div>' +
        '<div class="access-keys">' + (keyList.length ? keyList.slice(0, 3).map(k => '<div class="access-key" title="' + esc(k.name) + '"><span class="access-key-name">' + esc(k.name) + '</span><code>' + esc(k.hint) + '</code></div>').join('') : '<span class="small muted">尚未创建 API Key</span>') + '</div></div>' +
      '<div class="group"><div class="access-step-title"><i class="access-step-num">3</i>模型</div>' +
        '<div class="row"><span class="pill blue">' + esc(a.default_model || '—') + '</span><button class="btn sm ghost" data-nav="models">模型管理 ' + icon('arrow') + '</button></div>' +
        (a.models && a.models.length ? '<div class="access-models">' + a.models.map(m => '<span class="pill">' + esc(m) + '</span>').join('') + '</div>' : '<div class="small muted">尚无已加载模型</div>') +
        (a.lazy_models && a.lazy_models.length ? '<div class="small muted">懒加载可自动启动：' + esc(a.lazy_models.join(' / ')) + '</div>' : '') +
      '</div>' +
    '</div><div class="sep"></div>' +
    '<div class="row-between"><h3 class="card-title">最小请求示例</h3><button class="btn sm" data-global="copy-access-curl">' + icon('copy') + '<span>复制</span></button></div>' +
    '<pre class="docspre">' + esc(curl) + '</pre></div>';
}
