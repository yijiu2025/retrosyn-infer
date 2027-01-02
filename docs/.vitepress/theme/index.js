import { h } from 'vue';
import DefaultTheme from 'vitepress/theme';
import HomeLanding from './components/HomeLanding.vue';
import ArticleIndex from './components/ArticleIndex.vue';
import ReadingProgress from './components/ReadingProgress.vue';
import './custom.css';

export default {
  extends: DefaultTheme,
  Layout() {
    return h(DefaultTheme.Layout, null, {
      'layout-top': () => h(ReadingProgress)
    });
  },
  enhanceApp({ app }) {
    app.component('HomeLanding', HomeLanding);
    app.component('ArticleIndex', ArticleIndex);
  }
};
