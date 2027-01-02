/* 概览：运行态势 → 设备资源 → 模型池 → 用量趋势 → 服务 / 账号（只读摘要，操作收敛到各管理页） */
import { $, esc, num, fmtInt, fmtNum, fmtPct, fmtMs, fmtAgo, fmtTime, loadingLabel, icon } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, paintZone } from '../core/state.js';
import { PROVIDER_STATUS, statePill, barChart, barItem } from '../core/ui.js';

export async function load() {
  const data = await api('/admin/api/overview');
  if (state.page !== 'overview') return;
  state.data.overview = data;
  renderIfChanged('overview', data);
}
/* 静默刷新：只取数不落库不重画，由 state.silentRefresh 统一做签名比对、输入中延迟绘制 */
export async function silent() {
  const data = await api('/admin/api/overview');
  return state.page === 'overview' ? data : null;
}

function fmtUptime(sec) {
  sec = Math.max(0, num(sec));
  if (sec < 60) return Math.round(sec) + ' 秒';
  if (sec < 3600) return Math.floor(sec / 60) + ' 分钟';
  if (sec < 86400) return Math.floor(sec / 3600) + ' 小时 ' + Math.floor((sec % 3600) / 60) + ' 分';
  return Math.floor(sec / 86400) + ' 天 ' + Math.floor((sec % 86400) / 3600) + ' 小时';
}

/* 单个资源格：标签 + 右上角状态 / 大数值 + 计量条 + 底部说明 */
function resCell(o) {
  const hasPct = typeof o.pct === 'number' && isFinite(o.pct);
  const pct = hasPct ? Math.max(0, Math.min(100, o.pct)) : 0;
  const cls = hasPct ? (pct >= 85 ? 'orange' : (pct >= 60 ? '' : 'green')) : '';
  return '<div class="res-cell">' +
    '<div class="res-head"><span class="res-label">' + icon(o.icon) + esc(o.label) + '</span>' + (o.tag || '') + '</div>' +
    '<div class="res-big">' + o.big + (o.unit ? '<small>' + o.unit + '</small>' : '') + '</div>' +
    (hasPct ? '<div class="meter ' + cls + '" role="img" aria-label="' + esc(o.label) + ' 占用 ' + Math.round(pct) + '%"><i style="width:' + pct.toFixed(1) + '%"></i></div>' : '') +
    '<div class="res-foot">' + o.foot + '</div></div>';
}

export function paint(ov) {
  if (!$('#ovRoot')) {
    $('#content').innerHTML = '<div id="ovRoot"><div id="ovStats"></div><div id="ovRes"></div><div id="ovPool"></div><div id="ovCharts"></div><div id="ovMeta"></div></div>';
  }
  const ut = ov.usage_today || {}, counts = ov.model_counts || {}, prov = ov.provider || {};
  const svc = ov.service || {}, q = ov.queue || {};
  const provStat = PROVIDER_STATUS[prov.status] || { label: prov.status, cls: '' };
  const weekBars = (ov.usage_week_daily || []).slice(-7).map(d => ({ label: d.day.slice(5), value: d.count, tip: d.day + '：' + d.count + ' 次' }));
  const dotCls = num(counts.failed) > 0 ? 'red' : (num(counts.loading) > 0 ? 'blue' : (num(counts.loaded) > 0 ? 'green' : 'orange'));

  /* 1. 运行态势：4 项核心指标 */
  const cards = '<div class="stats-strip">' +
    '<div class="stat"><div class="stat-label"><span class="dot ' + dotCls + '"></span>服务与模型池</div><div class="stat-big">' + num(counts.loaded) + '<small>/ ' + (ov.models || []).length + ' 就绪</small></div>' +
      '<div class="stat-foot"><span>加载中 <b>' + num(counts.loading) + '</b></span><span>失败 <b>' + num(counts.failed) + '</b></span><span>未安装 <b>' + num((ov.models || []).filter(m => !m.installed).length) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">今日请求</div><div class="stat-big">' + fmtInt(ut.total) + '<small>次</small></div>' +
      '<div class="stat-foot"><span>成功 <b>' + fmtInt(ut.done) + '</b></span><span>失败 <b>' + fmtInt(ut.failed) + '</b></span><span>成功率 <b>' + fmtPct(ut.success_rate) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">平均耗时（今日）</div><div class="stat-big">' + fmtMs(ut.avg_ms) + '</div>' +
      '<div class="stat-foot"><span>P95 <b>' + fmtMs(ut.p95_ms) + '</b></span><span>平均排队 <b>' + fmtMs(ut.avg_queue_ms) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">共享算力</div><div class="stat-big">' + (prov.enabled ? esc(provStat.label) : '未启用') + '</div>' +
      '<div class="stat-foot"><span>节点 <b>' + esc(prov.node_name || '—') + '</b></span><span class="pill ' + (prov.online ? 'green' : '') + '">' + (prov.online ? '在线' : '仅本地') + '</span>' +
      (prov.enabled ? '<span class="pill ' + (prov.busy_state === 'busy' ? 'orange' : (prov.accepting ? 'green' : '')) + '">' + (prov.busy_state === 'busy' ? ('繁忙' + (prov.accepting_reason ? ' · ' + esc(prov.accepting_reason) : '')) : (prov.accepting ? '接单中' : '不接单')) + '</span>' : '') + '</div></div>' +
    '</div>';

  /* 2. 设备资源：CPU / 内存 / 显存 / 模型盘 四格并列，内存·显存·磁盘带实时占用条 */
  const hw = ov.hardware || {}, cpu = hw.cpu || {}, mem = hw.memory || {}, gpu = hw.gpu || null;
  const disk = (hw.disk && hw.disk.models) || {};
  const gpuTotalGb = gpu && num(gpu.memory_total_mb) ? num(gpu.memory_total_mb) / 1024 : 0;
  const gpuUsedGb = gpu && num(gpu.memory_total_mb) ? num(gpu.memory_used_mb) / 1024 : 0;
  const gpuPct = gpuTotalGb ? gpuUsedGb / gpuTotalGb * 100 : NaN;
  const gpuShort = gpu ? (String(gpu.name || '').replace(/^NVIDIA(\s+GeForce)?\s+/i, '') || gpu.name) : '';
  const diskTotal = num(disk.total_gb), diskFree = num(disk.free_gb), diskUsed = Math.max(0, diskTotal - diskFree);
  const diskPct = diskTotal > 0 ? diskUsed / diskTotal * 100 : NaN;
  const resCards =
    resCell({
      icon: 'cpu', label: 'CPU',
      tag: cpu.sufficient ? '<span class="pill green">满足推理</span>' : '<span class="pill orange">核数偏低</span>',
      big: num(cpu.cores) || '—', unit: ' 核',
      foot: '<span class="res-ellip" title="' + esc(cpu.model || '') + '">' + esc(cpu.model || '未知型号') + '</span>',
    }) +
    resCell({
      icon: 'mem', label: '内存',
      tag: '<span class="res-pct">' + num(mem.percent).toFixed(0) + '%</span>',
      big: num(mem.used_gb).toFixed(1), unit: ' / ' + num(mem.total_gb).toFixed(1) + ' GB', pct: num(mem.percent),
      foot: '可用 <b>' + num(mem.available_gb).toFixed(1) + ' GB</b> · 已用 <b>' + num(mem.used_gb).toFixed(1) + ' GB</b>',
    }) +
    (gpu ? resCell({
      icon: 'gpu', label: '显存',
      tag: '<span class="res-pct">' + gpuPct.toFixed(0) + '%</span>',
      big: gpuUsedGb.toFixed(1), unit: ' / ' + (gpuTotalGb >= 10 ? gpuTotalGb.toFixed(0) : gpuTotalGb.toFixed(1)) + ' GB', pct: gpuPct,
      foot: '<span class="res-ellip" title="' + esc(gpu.name || '') + '">' + esc(gpuShort) + '</span> · 温度 <b>' + num(gpu.temperature) + '°C</b> · 利用率 <b>' + num(gpu.utilization) + '%</b>',
    }) : resCell({
      icon: 'gpu', label: '显存', tag: '<span class="pill">无 GPU</span>',
      big: '未检测到', foot: '未检测到可用 GPU · 将使用 CPU 推理',
    })) +
    (diskTotal > 0 ? resCell({
      icon: 'disk', label: '模型盘',
      tag: '<span class="res-pct">' + diskPct.toFixed(0) + '%</span>',
      big: diskUsed.toFixed(1), unit: ' / ' + diskTotal.toFixed(1) + ' GB', pct: diskPct,
      foot: '可用 <b>' + diskFree.toFixed(1) + ' GB</b> · <span class="res-ellip" title="' + esc(disk.path || '') + '">' + esc(disk.path || '模型目录') + '</span>',
    }) : resCell({
      icon: 'disk', label: '模型盘', tag: '', big: '—', foot: '模型目录不可用',
    }));
  const resHtml = '<div class="card"><div class="card-head"><div><h3 class="card-title">设备资源</h3>' +
    '<div class="card-sub">' + esc(hw.hostname || '本机') + (cpu.os ? ' · ' + esc(cpu.os) : '') + ' · 内存 / 显存 / 磁盘为实时占用</div></div></div>' +
    '<div class="res-grid">' + resCards + '</div></div>';

  /* 3. 模型池：资源需求 + 进行中任务，推荐首选与队列放进副标题 */
  const recByKey = {};
  (ov.recommendations || []).forEach(r => { recByKey[r.key] = r; });
  const modelRows = (ov.models || []).map(m => {
    let progress = '—';
    if (m.state === 'loading') progress = '<progress class="progress-inline" value="' + Math.max(3, Math.min(100, num(m.progress))) + '" max="100"></progress> <span class="small muted live-phase">' + esc(loadingLabel(m)) + '</span>';
    else if (m.state === 'ready') progress = '<progress class="green progress-inline" value="100" max="100"></progress> <span class="small muted">已常驻</span>';
    else if (m.state === 'failed') progress = '<span class="small err-text">' + esc(m.error || '失败') + '</span>';
    const rec = recByKey[m.key];
    const need = rec
      ? '<span class="nw">内存 <b>' + num(rec.est_ram_gb) + ' G</b></span> · <span class="nw">显存 <b>' + num(rec.est_vram_gb) + ' G</b></span>'
      : (m.est_memory_gb ? '<span class="nw">内存 <b>≈ ' + num(m.est_memory_gb) + ' G</b></span>' : '—');
    const inflight = num(m.inflight);
    const lastCall = [m.last_call_ms ? fmtMs(m.last_call_ms) : '', m.last_used_at ? fmtAgo(m.last_used_at) : ''].filter(Boolean).join(' · ') || '—';
    return '<tr data-live-key="' + esc(String(m.key).replace(/[^a-zA-Z0-9_-]/g, '')) + '"><td class="cell-main"><div>' + esc(m.label) +
      (m.default ? ' <span class="pill blue">默认</span>' : '') + (m.preload ? ' <span class="pill purple">预加载</span>' : '') +
      '</div><div class="small muted mono">' + esc(m.key) + '</div></td>' +
      '<td class="live-pill" data-label="状态"><span class="row">' + statePill(m.state) + (inflight > 0 ? '<span class="pill blue">进行中 ' + inflight + '</span>' : '') + '</span></td>' +
      '<td data-label="进度">' + progress + '</td>' +
      '<td class="small" data-label="资源需求"><span>' + need + '</span></td>' +
      '<td class="small muted" data-label="最近调用"><span>' + lastCall + '</span></td></tr>';
  }).join('');
  const recPrimary = ov.recommended_primary || '';
  const poolSub = (recPrimary ? '推荐首选 <b class="mono">' + esc(recPrimary) + '</b> · ' : '') +
    '运行 <b>' + num(q.running) + '</b> · 排队 <b>' + num(q.queued) + '</b>';
  const poolHtml = '<div class="card"><div class="card-head"><div><h3 class="card-title">模型池</h3><div class="card-sub">' + poolSub + '</div></div>' +
    '<button class="btn sm" data-nav="models">模型管理 ' + icon('arrow') + '</button></div>' +
    '<div class="table-wrap"><table class="tbl resp ov-pool"><thead><tr><th>模型</th><th>状态</th><th>进度</th><th>资源需求</th><th>最近调用</th></tr></thead><tbody id="ovModelPool">' + modelRows + '</tbody></table></div></div>';

  /* 4. 用量趋势：今日模型分布 | 近 7 日请求 */
  const byModel = ov.by_model_today || [];
  const weekTotals = ov.usage_week_totals || {};
  const byModelHtml = byModel.length
    ? byModel.map(r => barItem(r.key, r.count + ' 次 · 成功率 ' + fmtPct(r.success_rate) + ' · 均耗 ' + fmtMs(r.avg_ms), r.share)).join('')
    : '<div class="empty empty-hint"><div class="empty-title">今日暂无请求</div><div class="small">调用接口或提交作业后，这里按模型展示请求占比、成功率与平均耗时</div>' +
      (num(weekTotals.total) > 0 ? '<div class="empty-sub">近 7 日共 <b>' + fmtInt(weekTotals.total) + '</b> 次 · 日均 <b>' + fmtNum(num(weekTotals.total) / 7) + '</b> 次</div>' : '') + '</div>';
  const chartsHtml = '<div class="grid c2">' +
    '<div class="card"><div class="card-head"><h3 class="card-title">今日模型分布</h3><button class="btn sm ghost" data-nav="usage">用量统计 ' + icon('arrow') + '</button></div>' + byModelHtml + '</div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">近 7 日请求</h3><span class="card-sub">共 ' + fmtInt((ov.usage_week_totals || {}).total) + ' 次</span></div>' + barChart(weekBars) + '</div></div>';

  /* 5. 服务信息 | 账号与云端：把原先夹在中间的账号行收进底部元信息区 */
  const baseUrl = svc.base_url || ((svc.host || '127.0.0.1') + ':' + (svc.port || '8001'));
  const uptime = svc.started_at ? fmtUptime(Date.now() / 1000 - num(svc.started_at)) : '';
  const addrList = (Array.isArray(svc.access_urls) && svc.access_urls.length)
    ? svc.access_urls
    : [{ url: baseUrl, label: '当前访问', kind: 'current' }];
  const addrHtml = '<span class="ov-addrs">' + addrList.map(a => {
    const kind = a.kind || '';
    const pillCls = kind === 'lan' ? (a.virtual ? '' : 'green') : (kind === 'local' ? 'blue' : '');
    return '<span class="ov-addr" title="' + esc(a.url) + '">' +
      '<span class="pill ' + pillCls + '">' + esc(a.label || '地址') + '</span>' +
      '<span class="mono ov-url">' + esc(a.url) + '</span></span>';
  }).join('') +
    (!svc.lan_enabled ? '<span class="ov-addr-note">仅本机可访问 · <button class="link-btn" data-nav="settings" data-settings-tab="app" data-settings-focus="HOST">开启局域网</button></span>' : '') +
    '</span>';
  const svcHtml = '<div class="card"><div class="card-head"><div><h3 class="card-title">服务信息</h3><div class="card-sub">' +
    (svc.lan_enabled ? '本机推理网关 · 局域网可访问' : '本机推理网关 · 仅本机可访问') + '</div></div>' +
    '<div class="btn-row"><button class="btn sm ghost" data-nav="settings" data-settings-tab="app" data-settings-focus="HOST">接口设置</button>' +
    '<button class="btn sm ghost" data-nav="docs">接口文档 ' + icon('arrow') + '</button></div></div>' +
    '<div class="kv ov-kv cols2 small">' +
      '<span class="k">访问地址</span>' + addrHtml +
      '<span class="k">版本</span><span>v' + esc(svc.version || '—') + (svc.protocol_version ? ' · 协议 v' + esc(svc.protocol_version) : '') + '</span>' +
      '<span class="k">运行时长</span><span' + (svc.started_at ? ' title="' + esc('启动于 ' + fmtTime(svc.started_at)) + '"' : '') + '>' + (uptime ? '已运行 ' + esc(uptime) : '—') + '</span>' +
      '<span class="k">默认模型</span><span>' + (ov.default_model ? '<span class="pill blue">' + esc(ov.default_model) + '</span>' : '<span class="muted">未设置</span>') + '</span>' +
      '<span class="k">接口鉴权</span><span>' + (svc.auth_required ? '<span class="pill orange">API Key 强制</span>' : '<span class="pill green">本机免 Key</span>') + '</span>' +
    '</div></div>';
  const c = state.cloud || {};
  let acctHtml;
  if (c.logged_in) {
    const u = c.user || {}, cred = c.credits || {}, contrib = c.contribution || {};
    const name = u.name || u.username || u.nickname || u.displayName || u.email || '云端用户';
    const earn = cred.earnBalance != null ? cred.earnBalance : cred.earn_balance;
    const bought = cred.purchasedBalance != null ? cred.purchasedBalance : cred.purchased_balance;
    acctHtml = '<div class="card"><div class="card-head"><div><h3 class="card-title">账号与云端</h3>' +
      '<div class="card-sub">上次同步 ' + fmtAgo(c.synced_at) + ' · ' + (c.auto_sync ? '自动同步已开启' : '手动同步') + '</div></div>' +
      '<div class="btn-row"><button class="btn sm" data-nav="account">账号与同步</button><button class="btn primary sm" data-global="cloud-sync">立即同步</button></div></div>' +
      '<div class="ov-acct-user"><span class="ov-avatar">' + esc(String(name).slice(0, 1).toUpperCase()) + '</span>' +
      '<div class="ov-acct-id"><div class="ov-acct-name">' + esc(name) + ' <span class="pill green">已登录</span></div>' +
      '<div class="small muted">' + esc(u.email || (u.uid ? 'UID ' + u.uid : '云端账号')) + '</div></div></div>' +
      '<div class="ov-credits">' +
        '<div class="ov-credit"><span class="ov-credit-k">算力池</span><b class="ov-credit-v">' + fmtNum(earn) + '</b><span class="ov-credit-u">分</span></div>' +
        '<div class="ov-credit"><span class="ov-credit-k">购买池</span><b class="ov-credit-v">' + fmtNum(bought) + '</b><span class="ov-credit-u">分</span></div>' +
        '<div class="ov-credit"><span class="ov-credit-k">累计贡献</span><b class="ov-credit-v">' + fmtNum(contrib.credits) + '</b><span class="ov-credit-u">分</span></div>' +
      '</div></div>';
  } else {
    acctHtml = '<div class="card"><div class="card-head"><div><h3 class="card-title">账号与云端</h3><div class="card-sub">未登录时仅本机模式，积分与贡献不同步</div></div>' +
      '<div class="btn-row"><button class="btn sm" data-nav="account">账号与同步</button><button class="btn primary sm" data-global="cloud-login">登录云端账号</button></div></div>' +
      '<div class="ov-acct-user"><span class="ov-avatar off">' + icon('account') + '</span>' +
      '<div class="ov-acct-id"><div class="ov-acct-name">未登录 <span class="pill orange">仅本地</span></div>' +
      '<div class="small muted">本地推理与 Key 正常可用；登录后可同步积分与贡献。</div></div></div></div>';
  }
  const metaHtml = '<div class="grid c2">' + svcHtml + acctHtml + '</div>';

  paintZone('#ovStats', cards);
  paintZone('#ovRes', resHtml);
  paintZone('#ovPool', poolHtml);
  paintZone('#ovCharts', chartsHtml);
  paintZone('#ovMeta', metaHtml);
}
