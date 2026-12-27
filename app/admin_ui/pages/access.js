/* 接入指南：三步配置 + 最小示例 */
import { $ } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged } from '../core/state.js';
import { accessGuideHtml } from '../core/ui.js';

export async function load() {
  const data = await api('/admin/api/access');
  if (state.page !== 'access') return;
  state.data.access = data;
  renderIfChanged('access', data);
}
export function paint(data) {
  $('#content').innerHTML = accessGuideHtml(data || {});
}
