<script setup>
import { computed, ref } from 'vue';
import { withBase } from 'vitepress';

function pageLink(path) { return withBase(path.endsWith('/') ? path : path + '.html'); }

const categories = [
  { id: 'all', label: '全部' },
  { id: 'architecture', label: '架构设计' },
  { id: 'api', label: '接口实践' },
  { id: 'reliability', label: '可靠性' },
  { id: 'guide', label: '上手指南' }
];
const active = ref('all');

const articles = [
  {
    link: '/articles/one-folder-design',
    cat: 'architecture', catLabel: '架构设计',
    date: '2026-12-18', read: '8 分钟',
    title: '单文件夹设计：零 .env 的本地模型服务是怎样炼成的',
    excerpt: '不写一行环境变量、不维护配置文件模板。仓库只带代码与脚本，runtime / data / models 全部在首次运行时自动生成，再由管理后台统一托管。',
    tags: ['零配置', '便携 Python', '安装器']
  },
  {
    link: '/articles/single-post-gateway',
    cat: 'api', catLabel: '接口实践',
    date: '2026-12-21', read: '10 分钟',
    title: '一个 POST 走天下：统一推理网关的路由、鉴权与错误信封',
    excerpt: '为什么把 predict / infer / forward / feasibility / chem / jobs 全部收口到 POST /？拆解 action 路由、两种 API Key 头、统一 ok/error 信封与 SSE 进度流。',
    tags: ['RSIP v1', 'FastAPI', '错误码']
  },
  {
    link: '/articles/memory-guard-models',
    cat: 'reliability', catLabel: '可靠性',
    date: '2026-12-24', read: '9 分钟',
    title: '多模型常驻与内存守卫：如何不让一个大模型拖垮宿主机',
    excerpt: '4 个权重各住独立 worker 进程，启动前先按实时可用内存与显存算账。lazy_load、max_resident 与 503 拒绝策略背后的取舍。',
    tags: ['Worker 隔离', '内存守卫', '规则缓存']
  },
  {
    link: '/articles/first-retrosynthesis-call',
    cat: 'guide', catLabel: '上手指南',
    date: '2026-12-27', read: '7 分钟',
    title: '从零完成第一次逆合成调用：安装、下载权重、加载与 curl',
    excerpt: '照着做就能在本地看到阿司匹林的候选前体与多步合成路线，并顺手掌握 403 / 503 / 400 三类常见错误的排查顺序。',
    tags: ['快速开始', 'uspto50k', 'curl']
  }
];

const shown = computed(() => active.value === 'all' ? articles : articles.filter(a => a.cat === active.value));
const counts = computed(() => {
  const map = { all: articles.length };
  for (const a of articles) map[a.cat] = (map[a.cat] || 0) + 1;
  return map;
});
</script>

<template>
  <main class="ai">
    <header class="ai-head">
      <div class="ai-wrap">
        <nav class="ai-crumb" aria-label="面包屑"><a :href="pageLink('/')">首页</a><span>/</span><span>文章</span></nav>
        <h1>工程文章</h1>
        <p>把项目里的设计取舍写清楚：为什么这样拆进程、为什么只有一个接口、以及如何在本机稳稳跑起一份逆合成模型。</p>
        <div class="ai-filters" role="tablist" aria-label="文章分类">
          <button v-for="c in categories" :key="c.id" type="button" role="tab" :aria-selected="active === c.id"
            class="ai-chip" :class="{ active: active === c.id }" @click="active = c.id">
            {{ c.label }}<span>{{ counts[c.id] || 0 }}</span>
          </button>
        </div>
      </div>
    </header>
    <section class="ai-body">
      <div class="ai-wrap">
        <div class="ai-grid" :class="{ single: shown.length === 1 }">
          <a v-for="a in shown" :key="a.link" class="ai-card" :href="pageLink(a.link)">
            <div class="ai-card-top"><span class="ai-cat" :data-cat="a.cat">{{ a.catLabel }}</span><span class="ai-date">{{ a.date }}</span></div>
            <h2>{{ a.title }}</h2>
            <p>{{ a.excerpt }}</p>
            <div class="ai-card-foot">
              <div class="ai-tags"><span v-for="t in a.tags" :key="t">{{ t }}</span></div>
              <span class="ai-more">阅读 {{ a.read }} <b aria-hidden="true">→</b></span>
            </div>
          </a>
        </div>
        <div class="ai-sub">
          <span>更多工程记录在仓库 <code>docs/engineering/</code> 目录，随版本发布同步更新。</span>
          <a :href="pageLink('/guide/introduction')">先看项目简介 →</a>
        </div>
      </div>
    </section>
  </main>
</template>

<style scoped>
.ai { color: var(--vp-c-text-1); }
.ai-wrap { width: 100%; max-width: 1180px; margin: 0 auto; padding: 0 24px; }
.ai-head { position: relative; overflow: hidden; padding: 46px 0 34px; background: radial-gradient(720px 260px at 88% 0%, rgba(99, 102, 241, .18), transparent 70%), var(--vp-c-bg-soft); border-bottom: 1px solid var(--vp-c-divider); }
.ai-crumb { display: flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--vp-c-text-3); }
.ai-crumb a { color: var(--vp-c-text-2); text-decoration: none; }
.ai-crumb a:hover { color: var(--vp-c-brand-1); }
.ai-head h1 { margin: 16px 0 0; font-size: clamp(28px, 3vw, 38px); line-height: 1.15; letter-spacing: -.03em; font-weight: 740; }
.ai-head p { margin: 12px 0 0; max-width: 660px; font-size: 14.5px; line-height: 1.75; color: var(--vp-c-text-2); }
.ai-filters { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 22px; }
.ai-chip { display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--vp-c-divider); background: var(--vp-c-bg); color: var(--vp-c-text-2); font-size: 13px; font-weight: 550; padding: 7px 12px; border-radius: 999px; cursor: pointer; transition: all .16s ease; }
.ai-chip span { font-size: 11px; color: var(--vp-c-text-3); }
.ai-chip:hover { border-color: var(--vp-c-brand-3); color: var(--vp-c-brand-1); }
.ai-chip.active { background: var(--vp-c-brand-1); border-color: var(--vp-c-brand-1); color: #fff; }
.ai-chip.active span { color: rgba(255, 255, 255, .8); }
.ai-body { padding: 34px 0 64px; }
.ai-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }
.ai-grid.single { grid-template-columns: minmax(0, 1fr); }
.ai-card { display: flex; flex-direction: column; padding: 22px 22px 18px; border-radius: 16px; border: 1px solid var(--vp-c-divider); background: var(--vp-c-bg); text-decoration: none !important; color: var(--vp-c-text-1) !important; transition: transform .18s ease, border-color .18s ease, box-shadow .18s ease; }
.ai-card:hover { transform: translateY(-3px); border-color: rgba(99, 102, 241, .45); box-shadow: var(--rp-shadow); }
.ai-card-top { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.ai-cat { font-size: 11.5px; font-weight: 650; padding: 3px 8px; border-radius: 6px; background: rgba(99, 102, 241, .12); color: var(--vp-c-brand-1); }
.ai-cat[data-cat='reliability'] { background: rgba(16, 185, 129, .13); color: #059669; }
.ai-cat[data-cat='guide'] { background: rgba(245, 158, 11, .14); color: #b45309; }
.ai-cat[data-cat='api'] { background: rgba(14, 165, 233, .14); color: #0369a1; }
.dark .ai-cat[data-cat='reliability'] { color: #6ee7b7; }
.dark .ai-cat[data-cat='guide'] { color: #fcd34d; }
.dark .ai-cat[data-cat='api'] { color: #7dd3fc; }
.ai-date { font-size: 12px; color: var(--vp-c-text-3); font-family: var(--vp-font-family-mono); }
.ai-card h2 { margin: 14px 0 0; font-size: 18px; line-height: 1.42; letter-spacing: -.015em; font-weight: 680; }
.ai-card p { margin: 9px 0 0; font-size: 13.5px; line-height: 1.72; color: var(--vp-c-text-2); flex: 1; }
.ai-card-foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; margin-top: 16px; padding-top: 13px; border-top: 1px dashed var(--vp-c-divider); }
.ai-tags { display: flex; flex-wrap: wrap; gap: 6px; }
.ai-tags span { font-size: 11px; padding: 3px 7px; border-radius: 6px; background: var(--vp-c-bg-soft); color: var(--vp-c-text-2); }
.ai-more { font-size: 12.5px; font-weight: 600; color: var(--vp-c-brand-1); white-space: nowrap; }
.ai-more b { display: inline-block; font-weight: 600; transition: transform .16s ease; }
.ai-card:hover .ai-more b { transform: translateX(3px); }
.ai-sub { display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px 16px; margin-top: 26px; padding-top: 18px; border-top: 1px solid var(--vp-c-divider); font-size: 13px; color: var(--vp-c-text-3); }
.ai-sub code { font-family: var(--vp-font-family-mono); font-size: .92em; }
.ai-sub a { color: var(--vp-c-brand-1); text-decoration: none; font-weight: 560; }
.ai-sub a:hover { text-decoration: underline; }
@media (max-width: 780px) {
  .ai-grid { grid-template-columns: 1fr; }
  .ai-head { padding: 32px 0 24px; }
  .ai-body { padding: 24px 0 48px; }
}
@media (max-width: 560px) {
  .ai-wrap { padding: 0 16px; }
  .ai-card { padding: 18px 16px 15px; }
  .ai-card h2 { font-size: 16.5px; }
}
</style>

