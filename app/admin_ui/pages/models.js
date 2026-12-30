/* 模型管理：设备硬件、模型表（单表横向排列）、模型服务配置（唯一模型加载与管理入口；权重安装见「安装模型」页） */
import { $, $$, esc, num, hashStr, toast, icon } from '../core/util.js';
import { api } from '../core/api.js';
import { state, renderIfChanged, loadPage, paintZone } from '../core/state.js';
import { hardwarePanelHtml, modelTableHtml } from '../core/ui.js';

/* /admin/api/models 不返回 model_keys（只有 /admin/api/settings 有）。这里拉一次 settings 取全量 key，
 * 之后 silent() 的新数据也复用它；cfgKeys() 再按 data.model_keys → 该缓存 → data.models 顺序兜底 */
let _modelKeys = [];

export async function load() {
  const [data, settings] = await Promise.all([
    api('/admin/api/models'),
    api('/admin/api/settings').catch(() => null)
  ]);
  if (state.page !== 'models') return;
  const list = (settings && Array.isArray(settings.model_keys) && settings.model_keys.length)
    ? settings.model_keys
    : (data.model_keys || []);
  if (list.length) _modelKeys = list.slice();
  state.data.models = data;
  renderIfChanged('models', data);
}

/* 页面静默刷新：返回最新模型状态（后台轮询按 data.models 的加载进度就地刷新表格行） */
export async function silent() {
  const data = await api('/admin/api/models');
  return data;
}

/* 离开页面：断开配置卡保存条的 IntersectionObserver */
export function teardown() {
  if (_cfgObserver) { try { _cfgObserver.disconnect(); } catch (e) {} _cfgObserver = null; }
}

/* ---------- 模型表 ---------- */
function renderTable(data) {
  const box = $('#mdTbl');
  if (!box) return;
  const recByKey = {};
  (data.recommendations || []).forEach(r => { recByKey[r.key] = r; });
  const html = modelTableHtml(data.models || [], {
    recByKey, primary: data.recommended_primary,
    available: data.available_models || [],
    busy: state.modelBusy
  });
  const sig = hashStr(html);
  if (box.dataset.sig !== sig) { box.innerHTML = html; box.dataset.sig = sig; }
}

/* ---------- 模型服务配置 ---------- */
/* 配置项可用模型 key：data.model_keys → load() 缓存的 settings.model_keys → data.models 推导 */
function cfgKeys(data) {
  const raw = (data && data.model_keys) || (data && data.settings && data.settings.model_keys) || _modelKeys || [];
  const list = (Array.isArray(raw) ? raw : []).filter(k => k && k !== 'all' && k !== 'none');
  if (list.length) return list;
  return ((data && data.models) || []).map(m => m.key).filter(Boolean);
}

/* 注意：空数组 = 后端默认语义（预加载为空 → 不预加载），不能擅自改写 */
function cfgState(data) {
  const s = data.settings || {};
  const preload = Array.isArray(s.preload_models) ? s.preload_models.filter(Boolean) : [];
  return {
    raw_preload: preload,
    preload_all: preload.includes('all'),
    preload_none: preload.includes('none') || !preload.length,
    preload_keys: preload.filter(k => k !== 'all' && k !== 'none'),
    max_resident: Math.max(1, Math.min(5, num(s.max_resident) || 3)),
    idle_unload_s: Math.max(0, num(s.idle_unload_s) || 0),
    lazy_load: !!s.lazy_load,
    memory_guard: !!s.memory_guard,
    allow_model_switch: !!s.allow_model_switch
  };
}

function modelByKey(data, key) {
  return ((data && data.models) || []).find(m => m.key === key) || null;
}

function modelLabel(data, key) {
  const m = modelByKey(data, key);
  return m ? m.label : key;
}

function modelTitle(data, key) {
  const m = modelByKey(data, key);
  return m ? ((m.label || key) + (m.desc ? '：' + m.desc : '')) : key;
}

const IDLE_RANGE_MAX = 86400;
function idleHintText(sec, lazyOn) {
  if (sec > 0) {
    return '空闲超过 ' + sec + ' 秒后自动卸载（默认模型同样适用）；已联动开启懒加载，下次请求会自动重新加载';
  }
  return lazyOn
    ? '关闭自动卸载：模型常驻直到手动卸载或超出常驻上限'
    : '关闭自动卸载：模型常驻直到手动卸载或超出常驻上限。空闲卸载依赖懒加载，开启懒加载后才能设置空闲卸载';
}

/** 懒加载 + 空闲卸载是绑定关系：空闲卸载 > 0 时懒加载必须开启；懒加载关闭时空闲卸载归 0 */
function lazyHintText(lazyOn, idle) {
  if (lazyOn) {
    return idle > 0
      ? '已开启：请求未启动但已安装且硬件可运行的模型时，入队后自动加载再执行（同步与异步作业均支持）。与空闲卸载联动：空闲 ' + idle + ' 秒后自动卸载，下次请求自动加载。'
      : '已开启：请求未启动但已安装且硬件可运行的模型时，入队后自动加载再执行（同步与异步作业均支持）。';
  }
  return '已关闭：请求未加载模型时直接报错（403 / 503），且空闲卸载同步关闭。开启后才能设置空闲卸载。';
}

/** 模型当前状态是否属于「可被懒加载按需启动」（与后端 access.lazy_models 规则一致：已安装且硬件可运行、当前未加载） */
function isLazyLoadable(m, recByKey) {
  if (!m || !m.installed) return false;
  if (m.state === 'ready' || m.state === 'loading' || m.state === 'failed' || m.state === 'unloading') return false;
  const r = (recByKey && recByKey[m.key]) || null;
  return !!(r && (r.can_run_idle || r.can_run_now));
}

function faultTag(m) {
  if (!m) return '';
  if (!m.installed) return '<span class="wl-tag">未安装</span>';
  if (m.state === 'failed') return '<span class="wl-tag failed">加载失败</span>';
  if (m.state === 'unloading') return '<span class="wl-tag">卸载中</span>';
  return '';
}

/* ① 启动时预加载：分段模式（指定模型 / 全部已安装 / 不预加载）+ 模型选择列表 */
function preloadSegHtml(st, data) {
  const models = data.models || [];
  const installed = models.filter(m => m.installed);
  const mode = st.preload_all ? 'all' : (st.preload_none ? 'none' : 'pick');
  const seg = (val, label, extra) =>
    '<button type="button" class="cfg-seg-btn ' + (mode === val ? 'active' : '') + '" data-preload-mode="' + val + '" aria-pressed="' + (mode === val ? 'true' : 'false') + '">' +
    label + (extra ? '<small>' + extra + '</small>' : '') + '</button>';
  let box;
  if (mode === 'all') {
    box = '<div class="cfg-hint">服务重启后将依次预加载全部已安装模型：<b>' +
      (installed.length ? esc(installed.map(m => m.label).join('、')) : '暂无已安装模型') +
      '</b>。实际常驻数量仍受②的最大常驻上限与内存守卫约束。</div>';
  } else if (mode === 'none') {
    box = '<div class="cfg-hint">服务启动后不自动加载任何模型；首次调用前请在②下方模型列表手动加载。</div>';
  } else {
    const keys = cfgKeys(data);
    if (!keys.length) {
      box = '<div class="cfg-model-list"><span class="cfg-empty">暂无可用模型</span></div>';
    } else {
      box = '<div class="cfg-model-list" id="mdPreload">' + keys.map(k => {
        const m = modelByKey(data, k);
        const checked = st.preload_keys.includes(k);
        const disabled = !m || !m.installed;
        return '<div class="cfg-model">' +
          '<label class="check-pill ' + (checked ? 'on' : '') + (disabled ? ' wl-disabled' : '') + '" data-preload="' + esc(k) + '" title="' +
            esc(modelTitle(data, k) + (disabled ? '（未安装权重，无法预加载）' : '')) + '">' +
            '<input type="checkbox" ' + (checked ? 'checked' : '') + '>' +
            '<span>' + esc(modelLabel(data, k)) + '</span> <span class="mono">' + esc(k) + '</span></label>' +
          (m && !m.installed ? '<span class="wl-tag">未安装</span>' : '') +
        '</div>';
      }).join('') + '</div>' +
      '<div class="cfg-hint" id="mdPreloadHint"' + (st.preload_keys.length ? ' hidden' : '') + '>尚未选择模型：保存后将视为「不预加载」。</div>';
    }
  }
  return '<div class="cfg-preload-top">' +
      '<div class="cfg-seg" role="group" aria-label="启动预加载策略">' +
        seg('pick', '指定模型') + seg('all', '全部已安装') + seg('none', '不预加载') +
      '</div>' +
      '<div class="cfg-hint">服务重启后生效；按所选顺序加载，受下方常驻上限与内存守卫约束。</div>' +
    '</div>' + box;
}

/** 懒加载开启时，可被按需自动加载的模型（与后端 access.lazy_models 规则一致） */
function lazyLoadableKeys(data) {
  if (!data) return [];
  if (!cfgState(data).lazy_load) return [];
  const rec = {};
  (data.recommendations || []).forEach(r => { rec[r.key] = r; });
  return (data.models || []).filter(m => isLazyLoadable(m, rec)).map(m => m.key);
}

/* 实际可调用：已就绪 + （懒加载开启时）可懒加载启动的模型，用不同样式区分 */
function availHtml(available, lazy) {
  const ready = available || [];
  const lazyList = (lazy || []).filter(k => !ready.includes(k));
  const all = ready.concat(lazyList);
  const labelTitle = lazyList.length
    ? '已登记且可被本地调用方调用的模型：已加载就绪（实心）+ 懒加载开启时可按需自动加载（虚线）'
    : '已登记且当前已加载就绪、可被本地调用方调用的模型';
  return '<span class="wl-eff-label" title="' + esc(labelTitle) + '">实际可调用</span>' +
    (all.length
      ? all.map(k => '<span class="wl-chip mono' + (ready.includes(k) ? '' : ' wl-chip-lazy') + '" title="' +
          esc(ready.includes(k) ? '已加载就绪' : '支持懒加载：请求时自动加载后再执行') + '">' + esc(k) + (ready.includes(k) ? '' : ' · 懒加载') + '</span>').join('')
      : '<span class="wl-eff-none">无</span>');
}

function renderConfig(data, force = false) {
  const cfg = $('#mdConfig');
  if (!cfg) return;
  const st = cfgState(data);
  const keys = cfgKeys(data);
  const models = data.models || [];
  const idle = st.idle_unload_s;
  const available = data.available_models || [];
  const readyCount = available.length;
  const state_ready = readyCount > 0;
  const lazyList = lazyLoadableKeys(data);

  const html =
    '<div class="card md-cfg" id="mdCfgCard">' +
      '<div class="card-head">' +
        '<div><h3 class="card-title">' + icon('settings') + ' 模型服务配置</h3>' +
          '<div class="card-sub">修改后点击「保存配置」生效；只影响之后的加载 / 调用决策，不会重启或卸载正在运行的模型。</div></div>' +
        '<button class="btn sm" id="mdReloadSettings" title="放弃未保存的修改，恢复为当前生效的配置">' + icon('refresh') + '<span>还原为当前配置</span></button>' +
      '</div>' +

      '<div class="cfg-func" id="mdFnPreload">' +
        '<div class="cfg-func-head"><span class="cfg-step-no">1</span><span class="cfg-func-title">启动时预加载</span>' +
          '<span class="cfg-func-sub">服务启动时自动加载哪些模型</span></div>' +
        preloadSegHtml(st, data) +
      '</div>' +

      '<div class="cfg-func" id="mdFnRes">' +
        '<div class="cfg-func-head"><span class="cfg-step-no">2</span><span class="cfg-func-title">常驻与资源</span>' +
          '<span class="cfg-func-sub">控制同时常驻的模型数量与空闲回收，避免内存 / 显存超限</span></div>' +
        '<div class="cfg-res-grid">' +
          '<div class="cfg-cell">' +
            '<label class="cfg-label" for="mdMaxResident"><span>最大常驻逆合成模型数</span><span class="cfg-range">1 – 5</span></label>' +
            '<div class="cfg-ctl"><input type="number" id="mdMaxResident" min="1" max="5" step="1" inputmode="numeric" value="' + st.max_resident + '"></div>' +
            '<div class="field-hint">超过上限时自动卸载最久未使用的模型；独立正向进程不占名额。</div>' +
          '</div>' +
          '<div class="cfg-cell">' +
            '<label class="cfg-label" for="mdIdle"><span>空闲卸载（秒）</span><span class="cfg-range">0 – ' + IDLE_RANGE_MAX + '</span></label>' +
            '<div class="cfg-ctl"><input type="number" id="mdIdle" min="0" max="' + IDLE_RANGE_MAX + '" step="30" inputmode="numeric" value="' + idle + '"' + (st.lazy_load ? '' : ' disabled title="空闲卸载依赖懒加载：请先开启懒加载"') + '></div>' +
            '<div class="field-hint" id="mdIdleHint">' + idleHintText(idle, st.lazy_load) + '</div>' +
          '</div>' +
          '<div class="cfg-cell">' +
            '<div class="cfg-label"><span>严格内存守卫</span></div>' +
            '<div class="cfg-ctl">' +
              '<label class="cfg-switch-row" title="开启时按裸峰值 + 安全余量严格校验；关闭仍会硬拦超出裸峰值的加载">' +
                '<input type="checkbox" id="mdGuard" ' + (st.memory_guard ? 'checked' : '') + '>' +
                '<span class="track"></span><span>加载前预判内存与显存</span>' +
                '<span class="cfg-switch-state">' + (st.memory_guard ? '严格' : '宽松') + '</span>' +
              '</label>' +
            '</div>' +
            '<div class="field-hint">开启时按裸峰值 + 安全余量严格校验；关闭仍会硬拦超出裸峰值的加载。</div>' +
          '</div>' +
        '</div>' +
      '</div>' +

      '<div class="cfg-func" id="mdFnPolicy">' +
        '<div class="cfg-func-head"><span class="cfg-step-no">3</span><span class="cfg-func-title">调用策略</span>' +
          '<span class="cfg-func-sub">决定请求如何选模型、未加载的模型是否自动加载</span></div>' +
        '<div class="cfg-policy-grid">' +
          '<div class="cfg-cell">' +
            '<div class="cfg-label"><span>模型选择</span></div>' +
            '<div class="cfg-ctl">' +
              '<label class="cfg-switch-row" title="开启后调用方可用 model 参数在可用模型间切换；关闭后只能使用默认模型">' +
                '<input type="checkbox" id="mdAllowSwitch" ' + (st.allow_model_switch ? 'checked' : '') + '>' +
                '<span class="track"></span><span>允许调用方按 <code>model</code> 参数选择模型</span>' +
                '<span class="cfg-switch-state">' + (st.allow_model_switch ? '允许' : '仅默认') + '</span>' +
              '</label>' +
            '</div>' +
            '<div class="field-hint">开启后可在可用模型间切换（<span id="mdSwitchLazyTip">' + (st.lazy_load ? '含懒加载开启时可按需自动加载的模型' : '当前仅已加载模型，未加载模型直接报错') + '</span>）。关闭后所有请求只使用默认模型 <b class="mono" id="mdDefaultName">' +
              esc(data.default_model || data.settings && data.settings.default_model || '—') + '</b>（在下方模型列表行内「设为默认」）。</div>' +
          '</div>' +
          '<div class="cfg-cell">' +
            '<div class="cfg-label"><span>未加载模型</span></div>' +
            '<div class="cfg-ctl">' +
              '<label class="cfg-switch-row" title="开启后：请求未启动但已安装且硬件可运行的模型时，入队后自动加载再执行；关闭后请求未加载模型直接报错">' +
                '<input type="checkbox" id="mdLazy" ' + (st.lazy_load ? 'checked' : '') + '>' +
                '<span class="track"></span><span>懒加载：请求未加载模型时自动加载</span>' +
                '<span class="cfg-switch-state">' + (st.lazy_load ? '自动加载' : '直接报错') + '</span>' +
              '</label>' +
            '</div>' +
            '<div class="field-hint" id="mdLazyHint">' + lazyHintText(st.lazy_load, idle) + '</div>' +
          '</div>' +
        '</div>' +
      '</div>' +

      '<div class="cfg-func" id="mdFnLocal">' +
        '<div class="cfg-func-head"><span class="cfg-step-no">4</span><span class="cfg-func-title">当前可调用模型</span>' +
          '<span class="cfg-func-sub">由已加载状态与懒加载自动决定</span></div>' +
        '<div class="wl-status ' + (state_ready ? 'set' : 'empty') + '" id="mdLocalSummary">' +
          '<div class="wl-status-main">' +
            '<div class="wl-status-title">' + (state_ready ? '已就绪 <span class="wl-status-tag">' + readyCount + ' 个</span>' : '当前无已加载模型 <span class="wl-status-tag">待机</span>') + '</div>' +
            '<div class="wl-status-desc">' +
              (state_ready
                ? '已加载且可调用的模型如下；未加载的模型在懒加载开启时可按需自动加载。'
                : (st.lazy_load
                  ? '当前没有已加载模型；懒加载已开启，本地请求支持懒加载的模型时会自动加载后执行。'
                  : '当前没有已加载模型，且懒加载已关闭：本地调用会直接报错，请在下方模型列表手动加载。')) +
            '</div>' +
          '</div>' +
          '<div class="wl-status-eff" id="mdAvail">' + availHtml(available, lazyList) + '</div>' +
        '</div>' +
        '<div class="cfg-hint" id="mdLocalHint">可调用范围由「模型加载 + 懒加载 + 允许切换」决定：已加载模型直接可调用' +
          (st.lazy_load
            ? '；<b>懒加载已开启</b>，支持懒加载启动的模型会在请求执行前自动加载。'
            : '；开启懒加载后，支持懒加载的模型可按需自动加载。') +
          '仅在③「调用策略」允许切换时才支持按参数选择不同模型。</div>' +
      '</div>' +

      '<div class="cfg-foot">' +
        '<div class="cfg-foot-info" id="mdSavedTip">' +
          '<span class="md-saved-dot"></span><span class="small muted">当前生效：' + savedSummaryHtml(st) + '</span>' +
        '</div>' +
        '<div class="cfg-foot-info cfg-foot-dirty" id="mdDirtyTip">有未保存的修改，点击「保存配置」后生效</div>' +
        '<div class="btn-row"><button class="btn primary" id="mdSave" disabled>' + icon('check') + '<span>保存配置</span></button></div>' +
      '</div>' +
    '</div>';
  const sig = hashStr(html);
  if (!force && cfg.dataset.sig === sig) return;
  const active = document.activeElement;
  if (!force && active && active !== document.body && cfg.contains(active)) return;
  cfg.innerHTML = html;
  cfg.dataset.sig = sig;
  bindCfgSticky();
  refreshWhitelistUi(data);
  syncConfigDirty();
}

function savedSummaryHtml(st) {
  const preload = st.preload_all ? '全部已安装' : (st.preload_none ? '不预加载' : (st.preload_keys.length ? st.preload_keys.join('、') : '不预加载'));
  return '预加载 <b>' + esc(preload) + '</b> · 最大常驻 <b>' + st.max_resident + '</b> · 空闲卸载 <b>' + (st.idle_unload_s ? st.idle_unload_s + ' 秒' : '关闭') + '</b> · 内存守卫 <b>' + (st.memory_guard ? '严格' : '宽松') + '</b> · 模型切换 <b>' + (st.allow_model_switch ? '允许' : '仅默认') + '</b> · 懒加载 <b>' + (st.lazy_load ? '开' : '关') + '</b>';
}

/* 保存条仅在配置卡处于视口内时吸底（见 admin.css .md-cfg.in-view .cfg-foot） */
let _cfgObserver = null;
function bindCfgSticky() {
  const card = $('#mdCfgCard');
  if (!card) return;
  if (_cfgObserver) { try { _cfgObserver.disconnect(); } catch (e) {} _cfgObserver = null; }
  if (typeof IntersectionObserver !== 'function') { card.classList.add('in-view'); return; }
  _cfgObserver = new IntersectionObserver(entries => {
    entries.forEach(en => card.classList.toggle('in-view', en.isIntersecting));
  }, { threshold: 0 });
  _cfgObserver.observe(card);
}

/* 收集当前表单 → 与已保存值比较（用于「保存配置」按钮的启用与改动提示）
 * 默认模型不在本卡内编辑（由模型列表行内「设为默认」承担），因此不进入 draft/payload */
function readConfigDraft() {
  const modeBtn = $('#mdCfgCard [data-preload-mode].active');
  const mode = modeBtn ? modeBtn.getAttribute('data-preload-mode') : 'pick';
  let preload;
  if (mode === 'all') preload = ['all'];
  else if (mode === 'none') preload = ['none'];
  else {
    preload = $$('#mdPreload .check-pill input:checked').map(i => i.closest('.check-pill').getAttribute('data-preload'));
    // 指定模型但一个都没勾：提交 none（语义同为不预加载），避免传空数组回退到后端默认
    if (!preload.length) preload = ['none'];
  }
  const lazyEl = $('#mdLazy');
  const idleEl = $('#mdIdle');
  let lazyOn = !!(lazyEl && lazyEl.checked);
  let idleVal = Math.max(0, Math.min(IDLE_RANGE_MAX, Math.floor(num(idleEl && idleEl.value) || 0)));
  if (idleVal > 0) lazyOn = true;
  if (!lazyOn) idleVal = 0;
  return {
    preload_models: preload,
    lazy_load: lazyOn,
    max_resident: Math.max(1, Math.min(5, num($('#mdMaxResident') && $('#mdMaxResident').value) || 3)),
    idle_unload_s: idleVal,
    memory_guard: !!($('#mdGuard') && $('#mdGuard').checked),
    allow_model_switch: !!($('#mdAllowSwitch') && $('#mdAllowSwitch').checked)
  };
}

function setPillChecked(pill, on) {
  if (!pill) return;
  const cb = pill.querySelector('input');
  if (cb) cb.checked = on;
  pill.classList.toggle('on', on);
}

/* 可调用模型状态（只读）：由已加载 + 懒加载决定，不再有独立白名单 */
function refreshWhitelistUi(data) {
  data = data || state.data.models;
  const card = $('#mdCfgCard');
  if (!card || !data) return;
  const available = data.available_models || [];
  const lazyList = lazyLoadableKeys(data);
  const sum = $('#mdLocalSummary');
  if (sum) {
    const readyCount = available.length;
    sum.classList.toggle('set', readyCount > 0);
    sum.classList.toggle('empty', readyCount === 0);
    sum.innerHTML =
      '<div class="wl-status-main">' +
        '<div class="wl-status-title">' + (readyCount ? '已就绪 <span class="wl-status-tag">' + readyCount + ' 个</span>' : '当前无已加载模型 <span class="wl-status-tag">待机</span>') + '</div>' +
        '<div class="wl-status-desc">' +
          (readyCount
            ? '已加载且可调用的模型如下；未加载的模型在懒加载开启时可按需自动加载。'
            : (cfgState(data).lazy_load
              ? '当前没有已加载模型；懒加载已开启，本地请求支持懒加载的模型时会自动加载后执行。'
              : '当前没有已加载模型，且懒加载已关闭：本地调用会直接报错，请在下方模型列表手动加载。')) +
        '</div>' +
      '</div>' +
      '<div class="wl-status-eff" id="mdAvail">' + availHtml(available, lazyList) + '</div>';
  }
  const hint = $('#mdLocalHint');
  if (hint) {
    hint.innerHTML = '可调用范围由「模型加载 + 懒加载 + 允许切换」决定：已加载模型直接可调用' +
      (cfgState(data).lazy_load
        ? '；<b>懒加载已开启</b>，支持懒加载启动的模型会在请求执行前自动加载。'
        : '；开启懒加载后，支持懒加载的模型可按需自动加载。') +
      '仅在③「调用策略」允许切换时才支持按参数选择不同模型。';
  }
}

/* ---------- 配置改动检测：有改动才提示并启用保存 ---------- */
function cfgIsDirty() {
  const data = state.data.models;
  if (!data) return false;
  const saved = cfgState(data);
  const draft = readConfigDraft();
  const savedNorm = {
    preload_models: saved.raw_preload.length ? saved.raw_preload : ['none'],
    lazy_load: saved.lazy_load,
    max_resident: saved.max_resident,
    idle_unload_s: saved.lazy_load ? saved.idle_unload_s : 0,
    memory_guard: saved.memory_guard,
    allow_model_switch: saved.allow_model_switch
  };
  return JSON.stringify(savedNorm) !== JSON.stringify(draft);
}

function syncConfigDirty() {
  const card = $('#mdCfgCard');
  if (!card) return;
  const dirty = cfgIsDirty();
  card.classList.toggle('dirty', dirty);
  const saveBtn = $('#mdSave');
  if (saveBtn) saveBtn.disabled = !dirty;
  const tip = $('#mdDirtyTip');
  if (tip) tip.textContent = dirty ? '有未保存的修改，点击「保存配置」后生效' : '';
}

/* ---------- 顶部安装引导条：把“下载 / 导入权重”统一指向「安装模型」页，并提示未安装数量 ---------- */
function syncInstallBar(data) {
  const models = (data.models || []);
  const missing = models.filter(m => !m.installed);
  const bar = $('#mdInstallBar');
  if (bar) {
    const sub = $('#mdInstallSub');
    if (sub) {
      const text = !models.length
        ? '在线下载官方模型或导入 zip 压缩包都在「安装模型」页完成；本页负责加载模型与配置推理服务。'
        : (missing.length
          ? '还有 ' + missing.length + ' / ' + models.length + ' 个模型未安装权重（' +
            missing.map(m => m.key).join('、') + '）。在线下载 / zip 导入都在「安装模型」页完成；本页负责加载模型与配置推理服务。'
          : '全部 ' + models.length + ' 个模型权重已安装。新增或更新权重请前往「安装模型」页。');
      if (sub.textContent !== text) sub.textContent = text;
    }
    bar.classList.toggle('install-bar-missing', missing.length > 0);
  }
  // 同步侧栏「安装模型」未安装角标（让未安装数量在任何页面都一目了然）
  const badge = $('#navInstallBadge');
  if (badge && models.length) {
    if (missing.length > 0) {
      badge.textContent = String(missing.length);
      badge.classList.add('on');
      badge.title = '还有 ' + missing.length + ' 个模型权重未安装';
    } else {
      badge.textContent = '';
      badge.classList.remove('on');
      badge.title = '';
    }
  }
}

/* 表格标题右侧摘要：已就绪 / 加载中 / 失败 / 未安装 */
function syncTableSummary(data) {
  const el = $('#mdTblSummary');
  if (!el) return;
  const ms = data.models || [];
  const ready = ms.filter(m => m.state === 'ready').length;
  const loading = ms.filter(m => m.state === 'loading').length;
  const failed = ms.filter(m => m.state === 'failed').length;
  const missing = ms.filter(m => !m.installed).length;
  const parts = ['<span class="md-sum"><b>' + ready + '</b> 就绪</span>'];
  if (loading) parts.push('<span class="md-sum blue"><b>' + loading + '</b> 加载中</span>');
  if (failed) parts.push('<span class="md-sum red"><b>' + failed + '</b> 失败</span>');
  if (missing) parts.push('<span class="md-sum orange"><b>' + missing + '</b> 未安装</span>');
  const html = parts.join('<span class="md-sum-sep">·</span>');
  if (el.innerHTML !== html) el.innerHTML = html;
}

export function paint(data) {
  if (!$('#mdRoot')) {
    $('#content').innerHTML = '<div id="mdRoot"><div id="mdHardware"></div>' +
      '<div class="card" id="mdInstallBar"><div class="row-between">' +
      '<div class="card-head-left"><div class="card-title">' + icon('download') + ' 安装模型权重</div>' +
      '<div class="card-sub" id="mdInstallSub"></div></div>' +
      '<div class="btn-row"><button class="btn sm primary" data-nav="install">前往安装模型 ' + icon('arrow') + '</button></div>' +
      '</div></div>' +
      '<div class="card md-models"><div class="card-head"><div><h3 class="card-title">' + icon('models') + ' 模型列表</h3>' +
      '<div class="card-sub">按行横向对比各模型；加载 / 卸载 / 设为默认等操作在行内完成</div></div>' +
      '<span class="md-summary" id="mdTblSummary"></span></div>' +
      '<div id="mdTbl"></div></div>' +
      '<div id="mdConfig"></div></div>';
    bindEvents();
  }
  paintZone('#mdHardware', hardwarePanelHtml(data));
  renderTable(data);
  renderConfig(data, false);
  syncInstallBar(data);
  syncTableSummary(data);
  refreshWhitelistUi(data);
  syncConfigDirty();
}

/* 空闲卸载 / 懒加载强绑定：统一刷新联动控件（状态字、提示与禁用态） */
function syncLazyIdleUi() {
  const lazyEl = $('#mdLazy');
  const idleEl = $('#mdIdle');
  if (!lazyEl || !idleEl) return;
  let lazyOn = !!lazyEl.checked;
  let idleVal = Math.max(0, Math.min(IDLE_RANGE_MAX, Math.floor(num(idleEl.value) || 0)));
  if (!lazyOn) {
    // 懒加载关闭 → 空闲卸载归 0 并禁用（空闲卸载依赖懒加载）
    idleEl.value = '0';
    idleVal = 0;
    idleEl.disabled = true;
    idleEl.title = '空闲卸载依赖懒加载：请先开启懒加载';
  } else {
    idleEl.disabled = false;
    idleEl.title = '';
  }
  const lazyRow = lazyEl.closest('.cfg-switch-row');
  const lazyState = lazyRow && lazyRow.querySelector('.cfg-switch-state');
  if (lazyState) lazyState.textContent = lazyOn ? '自动加载' : '直接报错';
  const idleHint = $('#mdIdleHint');
  if (idleHint) idleHint.textContent = idleHintText(idleVal, lazyOn);
  const lazyHint = $('#mdLazyHint');
  if (lazyHint) lazyHint.textContent = lazyHintText(lazyOn, idleVal);
  const swTip = $('#mdSwitchLazyTip');
  if (swTip) swTip.textContent = lazyOn ? '含懒加载开启时可按需自动加载的模型' : '当前仅已加载模型，未加载模型直接报错';
  const localHint = $('#mdLocalHint');
  if (localHint) {
    localHint.innerHTML = '可调用范围由「模型加载 + 懒加载 + 允许切换」决定：已加载模型直接可调用' +
      (lazyOn
        ? '；<b>懒加载已开启</b>，支持懒加载启动的模型会在请求执行前自动加载。'
        : '；开启懒加载后，支持懒加载的模型可按需自动加载。') +
      '仅在③「调用策略」允许切换时才支持按参数选择不同模型。';
  }
}

function bindEvents() {
  const root = $('#mdRoot');
  if (!root || root.dataset.bound) return;
  root.dataset.bound = '1';
  root.addEventListener('click', async e => {
    /* ---- 模型服务配置 ---- */
    const modeBtn = e.target.closest('[data-preload-mode]');
    if (modeBtn) {
      const val = modeBtn.getAttribute('data-preload-mode');
      const data = state.data.models || {};
      const prev = readConfigDraft();
      // 先用当前勾选状态构造新 state 重绘预加载区；切换模式不应丢失已选模型（切到 pick 时尽量保留）
      const st = cfgState(data);
      if (val === 'all') { st.preload_all = true; st.preload_none = false; st.preload_keys = []; }
      else if (val === 'none') { st.preload_all = false; st.preload_none = true; st.preload_keys = []; }
      else {
        st.preload_all = false; st.preload_none = false;
        st.preload_keys = prev.preload_models.filter(k => k !== 'all' && k !== 'none');
        if (!st.preload_keys.length) {
          // 从「全部已安装 / 不预加载」切回「指定模型」：默认勾选当前默认模型（若已安装）
          const def = data.default_model || data.settings && data.settings.default_model;
          if (def && modelByKey(data, def)) st.preload_keys = [def];
        }
      }
      const fn = $('#mdFnPreload');
      if (fn) {
        const head = fn.querySelector('.cfg-func-head').outerHTML;
        fn.innerHTML = head + preloadSegHtml(st, data);
      }
      syncConfigDirty();
      return;
    }
    const pill = e.target.closest('[data-preload]');
    if (pill) {
      e.preventDefault();
      if (pill.classList.contains('wl-disabled')) { toast('该模型尚未安装权重，无法预加载', 'warn'); return; }
      setPillChecked(pill, !pill.querySelector('input').checked);
      const hint = $('#mdPreloadHint');
      if (hint) hint.hidden = !!$$('#mdPreload .check-pill input:checked').length;
      syncConfigDirty();
      return;
    }
    if (e.target.closest('#mdReloadSettings')) {
      state.sig.models = '';
      const ae0 = document.activeElement;
      if (ae0 && ae0 !== document.body) ae0.blur();
      renderConfig(state.data.models || {}, true);
      refreshWhitelistUi();
      syncConfigDirty();
      toast('已还原为当前生效配置', 'ok');
      return;
    }
    if (e.target.closest('#mdSave')) {
      if (!cfgIsDirty()) { toast('配置没有变化', ''); return; }
      const payload = readConfigDraft();
      try {
        await api('/admin/api/settings', { method: 'PUT', body: payload });
        // 用保存成功的值更新本地基线，再由 loadPage() 拉取后端真实状态覆盖。
        // 否则后端把 ['none'] 归一成 [] 后静默刷新签名不变、不重绘，draft(none) 与 saved(空→none) 永远不一致，保存条收不起来。
        const cur = state.data.models || {};
        cur.settings = Object.assign({}, cur.settings || {}, {
          preload_models: payload.preload_models,
          lazy_load: payload.lazy_load,
          max_resident: payload.max_resident,
          idle_unload_s: payload.idle_unload_s,
          memory_guard: payload.memory_guard,
          allow_model_switch: payload.allow_model_switch
        });
        state.sig.models = '';
        toast('配置已保存', 'ok');
        // 点击保存后焦点仍落在 #mdSave 上，renderConfig 会因「焦点在卡内」跳过重绘，导致「当前生效」摘要不更新
        const ae = document.activeElement;
        if (ae && ae !== document.body && $('#mdCfgCard') && $('#mdCfgCard').contains(ae)) ae.blur();
        await loadPage();
      } catch (err) { toast(err.message, 'error'); }
      return;
    }
    /* ---- 模型表行内操作 ---- */
    const btn = e.target.closest('[data-act]');
    if (!btn) return;
    const act = btn.getAttribute('data-act'), key = btn.getAttribute('data-key');
    if (state.modelBusy[key]) return;
    state.modelBusy[key] = act;
    renderTable(state.data.models || { models: [] });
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
      if (state.page === 'models' && state.data.models) renderTable(state.data.models);
      refreshWhitelistUi();
      syncConfigDirty();
    }
  });
  // 表单输入/切换：实时更新改动提示与控件联动（空闲卸载 > 0 必须开懒加载；关懒加载把空闲卸载归 0）
  root.addEventListener('input', e => {
    if (e.target && e.target.id === 'mdIdle') {
      const v = Math.max(0, Math.min(IDLE_RANGE_MAX, Math.floor(num(e.target.value) || 0)));
      const lazyEl = $('#mdLazy');
      if (v > 0 && lazyEl && !lazyEl.checked) {
        // 输入了正数空闲卸载秒数 → 自动开启懒加载并刷新状态
        lazyEl.checked = true;
        syncLazyIdleUi();
        refreshWhitelistUi();
      } else {
        const lazyOn = !!(lazyEl && lazyEl.checked);
        const hint = $('#mdIdleHint');
        if (hint) hint.textContent = idleHintText(v, lazyOn);
        const lh = $('#mdLazyHint');
        if (lh) lh.textContent = lazyHintText(lazyOn, v);
      }
    }
    if (e.target && e.target.closest && e.target.closest('#mdCfgCard')) syncConfigDirty();
  });
  root.addEventListener('change', e => {
    const el = e.target;
    if (el && el.closest && el.closest('#mdCfgCard')) {
      if (el.id === 'mdGuard' || el.id === 'mdLazy' || el.id === 'mdAllowSwitch') {
        const row = el.closest('.cfg-switch-row');
        const stateEl = row && row.querySelector('.cfg-switch-state');
        if (stateEl) {
          if (el.id === 'mdGuard') stateEl.textContent = el.checked ? '严格' : '宽松';
          else if (el.id === 'mdLazy') stateEl.textContent = el.checked ? '自动加载' : '直接报错';
          else stateEl.textContent = el.checked ? '允许' : '仅默认';
        }
      }
      if (el.id === 'mdLazy') {
        const idleEl = $('#mdIdle');
        if (idleEl && !el.checked) idleEl.value = '0';
        syncLazyIdleUi();
        refreshWhitelistUi();
      }
      syncConfigDirty();
    }
  });
  // 初始同步联动控件（懒加载关闭时空闲卸载禁用并归 0）
  syncLazyIdleUi();
}
