/* 用量统计：周期切换、模型/Key/类型/来源真实口径 */
import { $, $$, esc, num, fmtInt, fmtPct, fmtMs, fmtTime, fmtAgo, icon } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged } from '../core/state.js';
import { jobPill, barChart, hourBars, barItem, meterBar, sourcePill, sourceLabel } from '../core/ui.js';

const PERIODS = [['hour', '近 1 小时'], ['today', '今日'], ['7d', '7 天'], ['30d', '30 天']];
const PERIOD_LABEL = Object.fromEntries(PERIODS);

// 快速连续切换周期时只接受最后一次请求的结果，避免旧周期数据覆盖新周期
let loadSeq = 0;

export async function load() {
  const my = ++loadSeq;
  const data = await api('/admin/api/usage?period=' + encodeURIComponent(state.usagePeriod));
  if (state.page !== 'usage' || my !== loadSeq) return;
  state.data.usage = data;
  renderIfChanged('usage', data);
}

/* 静默刷新（SSE 推送 / 兜底轮询）：与手动加载共用 loadSeq 语义，周期已切换则丢弃旧结果 */
export async function silent() {
  const period = state.usagePeriod;
  const data = await api('/admin/api/usage?period=' + encodeURIComponent(period));
  if (state.page !== 'usage' || state.usagePeriod !== period) return null;
  return data;
}

export function paint(data) {
  const box = $('#content'), t = data.totals || {};
  const emptyText = PERIOD_LABEL[state.usagePeriod] + '暂无数据';
  const periodHtml = '<div class="btn-row">' + PERIODS.map(p =>
    '<button class="btn sm ' + (state.usagePeriod === p[0] ? 'primary' : '') + '" data-period="' + p[0] + '">' + p[1] + '</button>'
  ).join('') + '<span class="small muted">累计历史请求 ' + fmtInt(t.all_time) + ' 次</span></div>';

  const cards = '<div class="stats-strip">' +
    '<div class="stat"><div class="stat-label">请求总量</div><div class="stat-big">' + fmtInt(t.total) + '<small>次</small></div><div class="stat-foot"><span>成功 <b>' + fmtInt(t.done) + '</b></span><span>失败 <b>' + fmtInt(t.failed) + '</b></span><span>取消 <b>' + fmtInt(t.cancelled) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">成功率</div><div class="stat-big">' + fmtPct(t.success_rate) + '</div><div class="stat-foot"><span>失败率 <b>' + (t.total ? fmtPct(t.failed / t.total) : '0.0%') + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">平均耗时</div><div class="stat-big">' + fmtMs(t.avg_ms) + '</div><div class="stat-foot"><span>平均排队 <b>' + fmtMs(t.avg_queue_ms) + '</b></span></div></div>' +
    '<div class="stat"><div class="stat-label">P95 耗时</div><div class="stat-big">' + fmtMs(t.p95_ms) + '</div><div class="stat-foot"><span>95% 请求快于此值</span></div></div></div>';

  const daily = data.daily || [];
  const dailyDays = num(data.daily_days) || daily.length;
  const dailyTitle = '近 ' + dailyDays + ' 日请求趋势';
  const dailyHtml = daily.length
    ? barChart(daily.slice(-30).map(d => ({ label: d.day.slice(5), value: d.count, tip: d.day + '：' + d.count + ' 次，平均 ' + fmtMs(d.avg_ms) })))
    : '<div class="empty">' + emptyText + '</div>';

  const byModel = data.by_model || [];
  const byModelRows = byModel.length ? byModel.map(r =>
    '<tr><td class="cell-main"><b>' + esc(r.key) + '</b></td><td class="num" data-label="请求">' + fmtInt(r.count) + '</td><td class="num" data-label="成功">' + fmtInt(r.done) + '</td><td class="num" data-label="失败">' + fmtInt(r.failed) + '</td>' +
    '<td class="num" data-label="成功率">' + fmtPct(r.success_rate) + '</td><td class="num" data-label="平均耗时">' + fmtMs(r.avg_ms) + '</td><td class="w-meter" data-label="占比">' + meterBar(r.share * 100) + '</td></tr>'
  ).join('') : '<tr><td colspan="7"><div class="empty">' + emptyText + '</div></td></tr>';
  const byModelHtml = byModel.length
    ? byModel.map(r => barItem(r.key, r.count + ' 次', r.share)).join('')
    : '<div class="empty">' + emptyText + '</div>';

  const byKey = data.by_key || [];
  const byKeyRows = byKey.length ? byKey.map(k => {
    const quota = num(k.quota_daily);
    return '<tr><td class="cell-main"><b>' + esc(k.name) + '</b>' + (k.disabled ? ' <span class="pill red">已停用</span>' : '') + '<div class="small muted mono">' + esc(k.hint || '') + '</div></td>' +
      '<td class="num" data-label="当前周期">' + fmtInt(k.period_count) + '</td><td class="num" data-label="今日">' + fmtInt(k.today_count) + (quota > 0 ? ' / ' + quota : '') + '</td>' +
      '<td class="num" data-label="累计调用">' + fmtInt(k.total_count) + '</td><td class="num" data-label="累计成功">' + fmtInt(k.total_done) + '</td>' +
      '<td class="small muted" data-label="最近使用">' + (k.last_used_at ? fmtAgo(k.last_used_at) : '—') + '</td></tr>';
  }).join('') : '<tr><td colspan="6"><div class="empty">尚未创建 API Key</div></td></tr>';

  const recent = data.recent || [];
  const recentRows = recent.length ? recent.map(r =>
    '<tr><td class="small muted cell-main">' + fmtTime(r.ts) + '</td><td data-label="用户">' + esc(r.user || 'local') + '</td><td data-label="模型">' + esc(r.model || '—') + '</td><td data-label="类型">' + esc(r.kind) + '</td>' +
    '<td data-label="来源">' + sourcePill(r.source) + '</td>' +
    '<td data-label="状态">' + jobPill(r.status) + '</td><td class="num" data-label="耗时">' + fmtMs(r.duration_ms) + '</td><td class="err-text" data-label="错误">' + esc(r.error || '') + '</td></tr>'
  ).join('') : '<tr><td colspan="8"><div class="empty">' + emptyText + '</div></td></tr>';

  const groupTable = (title, rows, labelFn) => '<div class="card"><div class="card-head"><h3 class="card-title">' + title + '</h3></div>' +
    ((rows || []).length ? rows.map(r => barItem(labelFn ? labelFn(r.key) : r.key, r.count + ' 次 · 成功率 ' + fmtPct(r.success_rate), r.share, r.key === 'community' ? 'orange' : '')).join('') : '<div class="empty">' + emptyText + '</div>') + '</div>';

  box.innerHTML = periodHtml + cards +
    '<div class="card"><div class="card-head"><h3 class="card-title">' + dailyTitle + '</h3><span class="card-sub">统计口径：' + PERIOD_LABEL[state.usagePeriod] + '（趋势含 ' + dailyDays + ' 天，含 0 请求日）</span></div>' + dailyHtml + '</div>' +
    '<div class="grid c2">' +
      '<div class="card"><div class="card-head"><h3 class="card-title">按模型分布</h3></div>' + byModelHtml + '</div>' +
      '<div class="card"><div class="card-head"><h3 class="card-title">24 小时分布</h3><span class="card-sub">当前周期</span></div>' + hourBars(data.by_hour || []) + '</div></div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">模型明细</h3></div><div class="table-wrap"><table class="tbl resp"><thead><tr><th>模型</th><th class="num">请求</th><th class="num">成功</th><th class="num">失败</th><th class="num">成功率</th><th class="num">平均耗时</th><th>占比</th></tr></thead><tbody>' + byModelRows + '</tbody></table></div></div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">Key 使用次数</h3><div class="btn-row">' +
      (num(data.by_key_total) > byKey.length ? '<span class="card-sub">共 ' + fmtInt(data.by_key_total) + ' 个 Key，仅显示最近使用的 ' + byKey.length + ' 个</span>' : '') +
      '<button class="btn sm ghost" data-nav="users">Key 管理 ' + icon('arrow') + '</button></div></div>' +
      '<div class="table-wrap"><table class="tbl resp"><thead><tr><th>API Key</th><th class="num">当前周期</th><th class="num">今日</th><th class="num">累计调用</th><th class="num">累计成功</th><th>最近使用</th></tr></thead><tbody>' + byKeyRows + '</tbody></table></div></div>' +
    '<div class="grid c2">' + groupTable('按类型', data.by_kind) + groupTable('按来源', data.by_source, sourceLabel) + '</div>' +
    '<div class="card"><div class="card-head"><h3 class="card-title">最近请求</h3></div><div class="table-wrap"><table class="tbl resp"><thead><tr><th>时间</th><th>用户</th><th>模型</th><th>类型</th><th>来源</th><th>状态</th><th class="num">耗时</th><th>错误</th></tr></thead><tbody>' + recentRows + '</tbody></table></div></div>';

  $$('[data-period]', box).forEach(btn => btn.addEventListener('click', () => {
    state.usagePeriod = btn.getAttribute('data-period');
    state.sig.usage = '';
    load();
  }));
}
