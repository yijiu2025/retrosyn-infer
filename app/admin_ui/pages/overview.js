/* 概览：只读状态 + 模型池摘要（操作统一收敛到「模型管理」） */
import { $, esc, num, fmtInt, fmtPct, fmtMs, fmtAgo, fmtDuration, loadingLabel, icon } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, paintZone } from '../core/state.js';
import { PROVIDER_STATUS, statePill, barChart, barItem, cloudLineHtml } from '../core/ui.js';

export async function load() {
  const data = await api('/admin/api/overview');
  if (state.page !== 'overview') return;
  state.data.overview = data;
  renderIfChanged('overview', data);
}
export const silent = load;

export function paint(ov) {
  if (!$('#ovRoot')) {
    $('#content').innerHTML = '<div id="ovRoot"><div id="ovStats"></div><div id="ovCloud"></div><div id="ovHw"></div><div id="ovPool"></div><div id="ovCharts"></div></div>';
  }
  const ut = ov.usage_today || {}, counts = ov.model_counts || {}, prov = ov.provider || {};
  const provStat = PROVIDER_STATUS[prov.status] || { label: prov.status, cls: '' };
  const weekBars = (ov.usage_week_daily || []).slice(-7).map(d => ({ label: d.day.slice(5), value: d.count, tip: d.day + '：' + d.count + ' 次' }));

  const cards = '<div class="stats-strip">' +
    '<div class="stat"><div class="stat-label"><span class="dot green"></span>服务与模型池</div><div class="stat-big">' + num(counts.loaded) + '<small>/ ' + (ov.models || []).length + ' 就绪</small></div>' +
      '<div class="stat-foot"><span>加载中 <b>' + num(counts.loading) + '</b></span><span>失败 <b>' + num(counts.failed) + '</b></span><span>未安装 <b>' + num((ov.models || []).filter(m => !m.installed).length) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">今日请求</div><div class="stat-big">' + fmtInt(ut.total) + '<small>次</small></div>' +
      '<div class="stat-foot"><span>成功 <b>' + fmtInt(ut.done) + '</b></span><span>失败 <b>' + fmtInt(ut.failed) + '</b></span><span>成功率 <b>' + fmtPct(ut.success_rate) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">平均耗时（今日）</div><div class="stat-big">' + fmtMs(ut.avg_ms) + '</div>' +
      '<div class="stat-foot"><span>P95 <b>' + fmtMs(ut.p95_ms) + '</b></span><span>平均排队 <b>' + fmtMs(ut.avg_queue_ms) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">共享算力</div><div class="stat-big">' + (prov.enabled ? esc(provStat.label) : '未启用') + '</div>' +
      '<div class="stat-foot"><span>节点 <b>' + esc(prov.node_name || '—') + '</b></span><span class="pill ' + (prov.online ? 'green' : '') + '">' + (prov.online ? '在线' : '仅本地') + '</span>' +
      (prov.enabled ? '<span class="pill ' + (prov.busy_state === 'busy' ? 'orange' : (prov.accepting ? 'green' : '')) + '">' + (prov.busy_state === 'busy' ? ('繁忙' + (prov.accepting_reason ? ' · ' + esc(prov.accepting_reason) : '')) : (prov.accepting ? '接单中' : '不接单')) + '</span>' : '') + '</div></div>' +
    '</div>';

  const modelRows = (ov.models || []).map(m => {
    let progress = '—';
    if (m.state === 'loading') progress = '<progress class="progress-inline" value="' + Math.max(3, Math.min(100, num(m.progress))) + '" max="100"></progress> <span class="small muted live-phase">' + esc(loadingLabel(m)) + '</span>';
    else if (m.state === 'ready') progress = '<progress class="green progress-inline" value="100" max="100"></progress> <span class="small muted">已常驻</span>';
    else if (m.state === 'failed') progress = '<span class="small err-text">' + esc(m.error || '失败') + '</span>';
    return '<tr data-live-key="' + esc(String(m.key).replace(/[^a-zA-Z0-9_-]/g, '')) + '"><td><div>' + esc(m.label) +
      (m.default ? ' <span class="pill blue">默认</span>' : '') + (m.preload ? ' <span class="pill purple">预加载</span>' : '') +
      '</div><div class="small muted mono">' + esc(m.key) + '</div></td>' +
      '<td class="live-pill">' + statePill(m.state) + '</td><td>' + progress + '</td>' +
      '<td class="num live-loadsec">' + (m.state === 'ready' ? (m.load_seconds ? fmtDuration(m.load_seconds) : '—') : (m.state === 'loading' ? num(m.elapsed).toFixed(0) + 's…' : '—')) + '</td>' +
      '<td class="num">' + (m.last_call_ms ? fmtMs(m.last_call_ms) : '—') + '</td>' +
      '<td class="small muted">' + (m.last_used_at ? fmtAgo(m.last_used_at) : '—') + '</td></tr>';
  }).join('');

  const byModel = ov.by_model_today || [];
  const byModelHtml = byModel.length
    ? byModel.map(r => barItem(r.key, r.count + ' 次 · 成功率 ' + fmtPct(r.success_rate) + ' · 均耗 ' + fmtMs(r.avg_ms), r.share)).join('')
    : '<div class="empty">今日暂无请求</div>';

  const hw = ov.hardware || {}, mem = hw.memory || {};
  const hwSummary = '<div class="card"><div class="card-head"><h3 class="card-title">本机资源</h3><button class="btn sm ghost" data-nav="models">模型管理 ' + icon('arrow') + '</button></div>' +
    '<div class="kv small"><span class="k">CPU</span><span>' + num(hw.cpu && hw.cpu.cores) + ' 核 · ' + esc((hw.cpu && hw.cpu.model) || '未知') + '</span>' +
    '<span class="k">内存</span><span>' + num(mem.total_gb) + ' GB（可用 ' + num(mem.available_gb) + ' GB）</span>' +
    '<span class="k">显卡</span><span>' + esc((hw.gpu && hw.gpu.name) || '未检测到') + '</span>' +
    '<span class="k">推荐首选</span><span>' + esc(ov.recommended_primary || '无可用模型') + '</span></div></div>';

  paintZone('#ovStats', cards);
  paintZone('#ovCloud', cloudLineHtml(state.cloud));
  paintZone('#ovHw', hwSummary);
  paintZone('#ovPool',
    '<div class="card"><div class="card-head"><h3 class="card-title">模型池</h3><button class="btn sm" data-nav="models">模型管理 ' + icon('arrow') + '</button></div>' +
    '<div class="table-wrap"><table class="tbl"><thead><tr><th>模型</th><th>状态</th><th>进度</th><th class="num">启动耗时</th><th class="num">调用耗时</th><th>最近使用</th></tr></thead><tbody id="ovModelPool">' + modelRows + '</tbody></table></div></div>');
  paintZone('#ovCharts', '<div class="grid c2">' +
    '<div class="card"><div class="card-head"><h3 class="card-title">今日模型分布</h3><button class="btn sm ghost" data-nav="usage">用量统计 ' + icon('arrow') + '</button></div>' + byModelHtml + '</div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">近 7 日请求</h3><span class="card-sub">共 ' + fmtInt((ov.usage_week_totals || {}).total) + ' 次</span></div>' + barChart(weekBars) + '</div></div>');
}
