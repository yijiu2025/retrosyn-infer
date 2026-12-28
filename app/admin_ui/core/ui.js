/* 公共片段：状态标识、模型卡片、云端状态行、图表、三步接入 */
import { esc, num, fmtInt, fmtNum, fmtPct, fmtMs, fmtBytes, fmtDuration, fmtAgo, fmtEta, loadingLabel, icon, SNIPPET_TITLES } from './util.js';

export const PAGE_TITLES = {
  overview: '概览', usage: '用量统计', models: '模型管理', jobs: '任务中心',
  account: '账号与同步', provider: '算力共享', access: '接入指南', users: 'Key 管理',
  docs: '接口文档', logs: '运行日志', settings: '设置与运行环境'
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

export function modelActBtn(act, key, label, cls, busy, extraDisabled) {
  const dis = (busy || extraDisabled) ? ' disabled' : '';
  const text = busy === act ? (ACT_BUSY_LABEL[act] || '处理中…') : label;
  return '<button class="btn ' + cls + ' sm" data-act="' + act + '" data-key="' + esc(key) + '"' + dis + '>' + esc(text) + '</button>';
}
export function modelCardHtml(m, opts = {}) {
  const badges = [];
  if (m.default) badges.push('<span class="pill blue">默认</span>');
  if (m.preload) badges.push('<span class="pill purple">预加载</span>');
  if (opts.primary === m.key) badges.push('<span class="pill green">硬件推荐</span>');
  if (opts.available) badges.push('<span class="pill blue">可调用</span>');
  if (opts.rec && !opts.rec.can_run_now && m.installed) badges.push('<span class="pill red">资源不足</span>');
  if (m.tier === 'forward') badges.push('<span class="pill purple">独立进程</span>');

  const busy = opts.busy || '';
  let actions = '';
  if (m.state === 'unloaded' || m.state === 'failed') actions += modelActBtn('load', m.key, m.state === 'failed' ? '重试加载' : '加载', 'primary', busy, !m.installed);
  if (m.state === 'ready' || m.state === 'loading') actions += modelActBtn('unload', m.key, m.state === 'loading' ? '取消加载' : '卸载', 'danger', busy, false);
  if (m.state === 'failed') actions += modelActBtn('reset', m.key, '重置状态', '', busy, false);
  if (m.installed && !m.default && m.tier !== 'forward') actions += modelActBtn('default', m.key, '设为默认', '', busy, false);

  let progress = '';
  if (m.state === 'loading') {
    progress = '<progress value="' + Math.max(3, Math.min(100, num(m.progress))) + '" max="100"></progress>' +
      '<div class="model-phase" title="按历史加载耗时与实时进度估算">' + esc(loadingLabel(m)) + '</div>';
  } else if (m.state === 'failed') {
    progress = '<progress class="red" value="100" max="100"></progress><div class="model-phase err">' + esc(m.error || '加载失败') + '</div>';
  }
  const meta = ['<span>目录 <b class="mono">' + esc(m.dirname) + '</b></span>'];
  if (m.installed) {
    meta.push('<span>大小 <b>' + fmtBytes(m.size_bytes) + '</b></span>');
    meta.push('<span>预估内存 <b>~' + fmtNum(m.est_memory_gb) + ' GB</b></span>');
    meta.push('<span title="仅供网关本机内部调用">内部端口 <b>' + m.port + '</b></span>');
  }
  let extra = '';
  let hint = '';
  if (!m.installed) {
    hint = '<div class="model-phase">未找到权重目录：点本页上方「导入模型」直接导入模型 zip（无需命令行），' +
      '或把模型包解压到 <b class="mono">' + esc(m.dirname) +
      '</b>（放在「运行环境 · 模型权重目录」下），或在应用目录执行 ' +
      '<span class="mono">python scripts/download_model.py --model ' + esc(m.key) + '</span>；' +
      '导入或放好后刷新本页即可加载。</div>';
  }
  if (m.state === 'ready') {
    extra = '<div class="model-meta"><span>启动耗时 <b>' + fmtDuration(m.load_seconds) + '</b></span>' +
      '<span>调用耗时 <b>' + (m.last_call_ms ? fmtMs(m.last_call_ms) : '—') + '</b></span>' +
      '<span>已常驻 <b>' + fmtAgo(m.loaded_at) + '</b></span><span>PID <b>' + esc(m.pid || '—') + '</b></span>' +
      (m.inflight ? '<span class="pill blue">执行中 ' + m.inflight + '</span>' : '') + '</div>';
  }
  return '<div class="model-card ' + esc(m.state) + '" data-live-key="' + esc(String(m.key).replace(/[^a-zA-Z0-9_-]/g, '')) + '">' +
    '<div class="model-head"><div><div class="model-name">' + esc(m.label) + ' ' + badges.join(' ') + '</div>' +
    '<div class="model-key mono">' + esc(m.key) + '</div></div>' + statePill(m.state) + '</div>' +
    '<div class="model-desc">' + esc(m.desc) + '</div>' + progress + hint +
    '<div class="model-meta">' + meta.join('') + '</div>' + extra +
    '<div class="btn-row">' + actions + '</div></div>';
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
    '</div><div class="sep"></div>' +
    recs.map(r => '<div class="log-row"><span class="pill ' + (r.can_run_now ? 'green' : (r.can_run_idle ? 'blue' : 'red')) + '">' + esc(r.key) +
      (r.key === primary ? ' · 推荐首选' : (r.tier === 'forward' ? ' · 独立正向' : '')) + '</span>' +
      '<span class="grow">' + esc(r.reason) + '</span><span class="small muted mono">内存 ' + r.est_ram_gb + 'G / 显存 ' + r.est_vram_gb + 'G</span></div>').join('') +
    '</div>';
}

/* 统一云端状态行：概览 / 账号 / 算力共享共用，避免重复横幅 */
export function cloudLineHtml(cloud, detail = false) {
  const c = cloud || { logged_in: false };
  if (!c.logged_in) {
    return '<div class="cloud-line offline"><div class="row">' + icon('cloud') +
      '<span class="pill orange">仅本地模式</span><span>本地推理可用，贡献与积分无法记录到云端</span></div>' +
      '<div class="btn-row"><button class="btn primary sm" data-global="cloud-login">登录云端账号</button>' +
      (detail ? '' : '<button class="btn sm" data-nav="account">账号与同步</button>') + '</div></div>';
  }
  const u = c.user || {}, cred = c.credits || {}, contrib = c.contribution || {};
  const name = u.name || u.username || u.uid || '已登录';
  return '<div class="cloud-line"><div class="row">' + icon('cloud') +
    '<span class="pill green">已登录</span><span>' + esc(name) + ' · 算力池 ' + fmtNum(cred.earn_balance) +
    ' 分 · 购买池 ' + fmtNum(cred.purchased_balance) + ' 分 · 贡献 ' + fmtNum(contrib.credits) + ' 分</span></div>' +
    (detail ? '' : '<div class="btn-row"><button class="btn sm" data-nav="account">账号与同步</button>' +
      '<button class="btn primary sm" data-global="cloud-sync">立即同步</button></div>') + '</div>';
}

/* 三步接入：只保留配置所需信息 + 一个最小示例，详细端点与示例归「接口文档」 */
export function accessGuideHtml(a) {
  const baseUrl = a.endpoint_url || a.base_url || location.origin;
  const keyList = a.users || [];
  const curl = (a.snippets || {}).curl_infer || '';
  return '<div class="card"><div class="card-head"><h3 class="card-title">三步接入</h3>' +
    '<button class="btn sm ghost" data-nav="docs">完整接口文档 ' + icon('arrow') + '</button></div>' +
    '<div class="access-steps">' +
      '<div class="group"><div class="access-step-title"><i class="access-step-num">1</i>统一接口地址</div>' +
        '<div class="copy-box"><input readonly value="' + esc(baseUrl) + '" data-copy-input><button class="btn sm" data-global="copy-input">' + icon('copy') + '复制</button></div></div>' +
      '<div class="group"><div class="access-step-title"><i class="access-step-num">2</i>API Key</div>' +
        '<div class="btn-row"><span class="pill ' + (a.auth_required ? 'green' : 'orange') + '">' + (a.auth_required ? '强制鉴权' : '仅本机免 Key') + '</span>' +
        '<button class="btn sm ghost" data-nav="users">Key 管理 ' + icon('arrow') + '</button></div>' +
        '<div class="row">' + (keyList.length ? keyList.slice(0, 3).map(k => '<span class="pill" title="' + esc(k.name) + '">' + esc(k.name) + ' · ' + esc(k.hint) + '</span>').join('') : '<span class="small muted">尚未创建 API Key</span>') + '</div></div>' +
      '<div class="group"><div class="access-step-title"><i class="access-step-num">3</i>模型</div>' +
        '<div class="row"><span class="pill blue">' + esc(a.default_model || '—') + '</span><button class="btn sm ghost" data-nav="models">模型管理 ' + icon('arrow') + '</button></div>' +
        '<div class="small muted">已启动可调用：' + esc((a.models || []).join(' / ') || '无') + '</div></div>' +
    '</div><div class="sep"></div>' +
    '<div class="row-between"><h3 class="card-title">最小请求示例</h3><button class="btn sm" data-global="copy-access-curl">' + icon('copy') + '复制</button></div>' +
    '<pre class="docspre">' + esc(curl) + '</pre></div>';
}
