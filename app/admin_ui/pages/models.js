/* 模型管理：硬件面板、模型卡操作、模型服务配置（唯一模型操作入口） */
import { $, $$, esc, num, hashStr, toast } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, loadPage, paintZone } from '../core/state.js';
import { hardwarePanelHtml, modelCardHtml } from '../core/ui.js';

export async function load() {
  const data = await api('/admin/api/models');
  if (state.page !== 'models') return;
  state.data.models = data;
  renderIfChanged('models', data);
}

function renderCards(data) {
  const cards = $('#mdCards');
  if (!cards) return;
  const recByKey = {};
  (data.recommendations || []).forEach(r => { recByKey[r.key] = r; });
  const html = (data.models || []).map(m => modelCardHtml(m, {
    rec: recByKey[m.key], primary: data.recommended_primary,
    available: (data.available_models || []).includes(m.key),
    busy: state.modelBusy[m.key]
  })).join('');
  const sig = hashStr(html);
  if (cards.dataset.sig !== sig) { cards.innerHTML = html; cards.dataset.sig = sig; }
}

function renderConfig(data, force = false) {
  const cfg = $('#mdConfig');
  if (!cfg) return;
  const s = data.settings || {};
  const keys = data.model_keys || [];
  const preload = s.preload_models || [];
  const preloadOn = k => (k === 'all' ? preload.includes('all') : (k === 'none' ? !preload.length : preload.includes(k)));
  const preloadItems = ['all', 'none'].concat(keys.filter(k => k !== 'all' && k !== 'none'));
  const preloadHtml = preloadItems.map(k => '<label class="check-pill ' + (preloadOn(k) ? 'on' : '') + '" data-preload="' + esc(k) + '"><input type="checkbox" ' + (preloadOn(k) ? 'checked' : '') + '>' + esc(k === 'all' ? '全部已安装' : (k === 'none' ? '不预加载' : k)) + '</label>').join('');
  const localKeys = s.local_models || [];
  const localHtml = keys.map(k => '<label class="check-pill ' + (localKeys.includes(k) ? 'on' : '') + '" data-localmodel="' + esc(k) + '"><input type="checkbox" ' + (localKeys.includes(k) ? 'checked' : '') + '>' + esc(k) + '</label>').join('');

  const html = '<div class="card"><div class="card-head"><h3 class="card-title">模型服务配置</h3><button class="btn" id="mdReloadSettings">还原为当前配置</button></div>' +
    '<div class="grid c2">' +
      '<div class="field"><label>启动时预加载</label><div class="check-list" id="mdPreload">' + preloadHtml + '</div></div>' +
      '<div class="field"><label>默认模型</label><select id="mdDefault">' + (data.models || []).map(m =>
        '<option value="' + esc(m.key) + '" ' + (m.default ? 'selected' : '') + '>' + esc(m.label) + '（' + esc(m.key) + '）' + (m.installed ? '' : ' · 未安装') + '</option>').join('') + '</select></div>' +
    '</div><div class="grid c3">' +
      '<div class="field"><label>最大常驻模型数</label><input type="number" id="mdMaxResident" min="1" max="5" value="' + num(s.max_resident) + '"></div>' +
      '<div class="field"><label>空闲卸载（秒，0=不卸载）</label><input type="number" id="mdIdle" min="0" max="86400" value="' + num(s.idle_unload_s) + '"></div>' +
      '<div class="field"><label>懒加载</label><label class="switch"><input type="checkbox" id="mdLazy" ' + (s.lazy_load ? 'checked' : '') + '><span class="track"></span><span>请求未启动模型时自动加载</span></label></div>' +
    '</div><div class="grid c3">' +
      '<div class="field"><label>严格内存守卫</label><label class="switch"><input type="checkbox" id="mdGuard" ' + (s.memory_guard ? 'checked' : '') + '><span class="track"></span><span>加载前预判内存与显存</span></label></div>' +
      '<div class="field"><label>允许调用方选择模型</label><label class="switch"><input type="checkbox" id="mdAllowSwitch" ' + (s.allow_model_switch ? 'checked' : '') + '><span class="track"></span><span>按 model 参数选择</span></label></div>' +
      '<div class="field"><label>本机可调用模型白名单</label><div class="check-list" id="mdLocalModels">' + localHtml + '</div></div>' +
    '</div><div class="btn-row"><button class="btn primary" id="mdSave">保存配置</button></div></div>';
  const sig = hashStr(html);
  if (!force && cfg.dataset.sig === sig) return;
  const active = document.activeElement;
  if (!force && active && active !== document.body && cfg.contains(active)) return;
  cfg.innerHTML = html;
  cfg.dataset.sig = sig;
}

export function paint(data) {
  if (!$('#mdRoot')) {
    $('#content').innerHTML = '<div id="mdRoot"><div id="mdHardware"></div><div class="grid c3" id="mdCards"></div><div id="mdConfig"></div></div>';
    bindEvents();
  }
  paintZone('#mdHardware', hardwarePanelHtml(data));
  renderCards(data);
  renderConfig(data, false);
}

function bindEvents() {
  const root = $('#mdRoot');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', async e => {
    const pill = e.target.closest('[data-preload], [data-localmodel]');
    if (pill) {
      e.preventDefault();
      const attr = pill.hasAttribute('data-preload') ? 'data-preload' : 'data-localmodel';
      const val = pill.getAttribute(attr);
      // all / none 与具体模型互斥：选中互斥项时清空其余，选中具体项时清掉 all / none
      if (attr === 'data-preload') {
        $$('#mdPreload .check-pill').forEach(p => {
          const k = p.getAttribute('data-preload');
          const on = (k === val) ? !pill.querySelector('input').checked : false;
          p.querySelector('input').checked = on;
          p.classList.toggle('on', on);
        });
      } else {
        const cb = pill.querySelector('input');
        cb.checked = !cb.checked;
        pill.classList.toggle('on', cb.checked);
        ['all', 'none'].forEach(k => {
          const p = $('#mdPreload .check-pill[data-preload="' + k + '"]');
          if (p) { p.querySelector('input').checked = false; p.classList.remove('on'); }
        });
      }
      return;
    }
    if (e.target.closest('#mdReloadSettings')) {
      state.sig.models = '';
      renderConfig(state.data.models || {}, true);
      toast('已还原为当前生效配置', 'ok');
      return;
    }
    if (e.target.closest('#mdSave')) {
      const preload = $$('#mdPreload .check-pill input:checked').map(i => i.closest('.check-pill').getAttribute('data-preload'));
      const localModels = $$('#mdLocalModels .check-pill input:checked').map(i => i.closest('.check-pill').getAttribute('data-localmodel'));
      const payload = {
        preload_models: preload,
        default_model: $('#mdDefault').value,
        lazy_load: $('#mdLazy').checked,
        max_resident: Math.max(1, Math.min(5, num($('#mdMaxResident').value) || 3)),
        idle_unload_s: Math.max(0, num($('#mdIdle').value)),
        memory_guard: $('#mdGuard').checked,
        local_models: localModels,
        allow_model_switch: !!($('#mdAllowSwitch') && $('#mdAllowSwitch').checked)
      };
      try {
        await api('/admin/api/settings', { method: 'PUT', body: payload });
        toast('配置已保存', 'ok');
        state.sig.models = '';
        await loadPage();
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.getAttribute('data-act'), key = btn.getAttribute('data-key');
    if (state.modelBusy[key]) return;
    state.modelBusy[key] = act;
    renderCards(state.data.models || { models: [] });
    try {
      const url = '/admin/api/models/' + encodeURIComponent(key);
      let msg = '';
      if (act === 'load') {
        const out = await api(url + '/load', { method: 'POST', body: {} });
        const evicted = (out && out.evicted) || [];
        msg = '已开始加载 ' + key + (evicted.length ? '；已自动卸载 ' + evicted.join('、') : '');
      } else if (act === 'unload') {
        await api(url + '/unload', { method: 'POST' }); msg = '已卸载 ' + key;
      } else if (act === 'default') {
        await api(url + '/default', { method: 'POST' }); msg = '默认模型已设为 ' + key;
      } else if (act === 'reset') {
        await api(url + '/reset', { method: 'POST' }); msg = '已重置 ' + key;
      }
      toast(msg, 'ok');
      await loadPage();
    } catch (err) { toast(err.message, 'error'); }
    finally {
      delete state.modelBusy[key];
      if (state.page === 'models' && state.data.models) renderCards(state.data.models);
    }
  });
}
