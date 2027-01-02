import { defineConfig } from 'vitepress';

/**
 * 文档站导航 / 侧边栏的唯一来源 —— 改目录先改这里
 *
 * 站点部署在 GitHub Pages 项目子路径 /retrosyn-infer/ 下：
 *  - 站内链接由 VitePress 自动补 base；
 *  - head 里的资源路径是原样输出的，必须用 BASE 拼接（否则部署后 404）。
 *  - 本地 `npm run docs:dev` 走 `/`；CI 构建用 DOCS_BASE=/retrosyn-infer/。
 */

const BASE = process.env.DOCS_BASE || '/';

if (!/^\/[\w./-]*$/.test(BASE) || BASE.includes(':')) {
  throw new Error(
    `DOCS_BASE 必须是站点绝对路径（形如 /retrosyn-infer/），当前为 "${BASE}"。\n` +
      'Windows 本地构建若被 MSYS 改写成盘符路径，请加 MSYS_NO_PATHCONV=1 前缀。'
  );
}

const guide = [
  { text: '项目简介', link: '/guide/introduction' },
  { text: '快速开始', link: '/guide/quick-start' },
  { text: '安装与启动（Windows）', link: '/guide/install-windows' },
  { text: '安装与启动（Linux / macOS）', link: '/guide/install-linux-macos' },
  { text: '放入模型权重', link: '/guide/models' },
  { text: '管理后台', link: '/guide/admin' },
  { text: 'Docker 部署', link: '/guide/docker' },
  { text: 'GPU 加速与换装', link: '/guide/gpu' }
];

const reference = [
  { text: '推理接口（POST /）', link: '/reference/api' },
  { text: '模型清单与资源需求', link: '/reference/models' },
  { text: '配置与数据目录', link: '/reference/config' },
  { text: 'FAQ 常见问题', link: '/reference/faq' }
];

const engineering = [
  { text: '镜像发布与双库推送', link: '/engineering/docker-publish' },
  { text: '版本与发版', link: '/engineering/release' },
  { text: '目录结构与开发', link: '/engineering/development' },
  { text: '安全策略', link: '/engineering/security' },
  { text: '极致工程化重构总设计', link: '/engineering/master-refactor-design' }
];

const articles = [
  { text: '文章中心', link: '/articles/' },
  { text: '单文件夹设计哲学', link: '/articles/one-folder-design' },
  { text: '统一 POST 网关', link: '/articles/single-post-gateway' },
  { text: '多模型常驻与内存守卫', link: '/articles/memory-guard-models' },
  { text: '第一次逆合成调用', link: '/articles/first-retrosynthesis-call' }
];

export default defineConfig({
  lang: 'zh-CN',
  title: 'retrosyn-infer',
  description: 'RetroSyn 本地逆合成模型服务：单文件夹、零 .env、统一 POST / 接口，Windows / Linux / macOS / Docker 全平台',

  head: [
    ['link', { rel: 'icon', type: 'image/svg+xml', href: `${BASE}logo.svg` }],
    ['meta', { name: 'theme-color', content: '#4f46e5' }],
    ['meta', { property: 'og:type', content: 'website' }],
    ['meta', { property: 'og:title', content: 'retrosyn-infer · 本地逆合成模型服务' }],
    ['meta', { property: 'og:description', content: '单文件夹、零 .env、统一 POST / 接口，Windows / Linux / macOS / Docker 全平台' }]
  ],

  // 仓库内部说明文档与开发报告不进入站点（也不进入搜索索引）
  srcExclude: [
    'README.md',
    'DOCKER.md',
    'LINUX-MACOS-INSTALL.md',
    'installer-fixes-*.md',
    'huggingface-*.md',
    'engineering/admin-console-*.md',
    'engineering/model-load-optimization-analysis.md'
  ],

  // GitHub Pages 项目站点挂在 /retrosyn-infer/ 子路径下
  base: BASE,
  cleanUrls: false,

  // docs/ 目录里的仓库内文档（DOCKER.md、README.md 等）用仓库相对路径指向
  // 代码 / 兄弟文档（如 ../docker/entrypoint.sh、../CONTRIBUTING.md），这些文件不进站点，
  // 这里忽略此类仓库内相对链接的校验；站内页面链接仍然严格检查。
  ignoreDeadLinks: [/\.\.\//],

  lastUpdated: true,

  themeConfig: {
    nav: [
      { text: '指南', link: '/guide/introduction', activeMatch: '/guide/' },
      { text: '参考', link: '/reference/api', activeMatch: '/reference/' },
      { text: '文章', link: '/articles/', activeMatch: '/articles/' },
      { text: '工程', link: '/engineering/docker-publish', activeMatch: '/engineering/' },
      {
        text: '相关链接',
        items: [
          { text: 'GitHub', link: 'https://github.com/yijiu2025/retrosyn-infer' },
          { text: 'Docker Hub 镜像', link: 'https://hub.docker.com/r/qirly/retrosyn-infer' },
          { text: '赞助支持', link: '/payment' }
        ]
      }
    ],

    sidebar: {
      '/guide/': [{ text: '指南', items: guide }],
      '/reference/': [{ text: '参考', items: reference }],
      '/articles/': [{ text: '工程文章', items: articles }],
      '/engineering/': [{ text: '工程', items: engineering }]
    },

    socialLinks: [{ icon: 'github', link: 'https://github.com/yijiu2025/retrosyn-infer' }],

    search: {
      provider: 'local',
      options: {
        translations: {
          button: { buttonText: '搜索文档', buttonAriaLabel: '搜索文档' },
          modal: {
            noResultsText: '没有找到结果',
            resetButtonTitle: '清除查询',
            footer: { selectText: '选择', navigateText: '切换', closeText: '关闭' }
          }
        }
      }
    },

    outline: { level: [2, 3], label: '本页目录' },
    docFooter: { prev: '上一篇', next: '下一篇' },
    lastUpdatedText: '最后更新',
    returnToTopLabel: '回到顶部',
    sidebarMenuLabel: '目录',

    footer: {
      message: '基于 MIT 许可发布 · 赞助完全自愿',
      copyright: 'Copyright © 2026 yijiu2025'
    }
  }
});
