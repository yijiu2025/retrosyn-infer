<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue';
import { useData, useRoute } from 'vitepress';

const { frontmatter, page } = useData();
const route = useRoute();
const show = ref(false);
const progress = ref(0);
let ticking = false;

function localizeCopyButtons() {
  document.querySelectorAll('button.copy').forEach(btn => {
    if (btn.getAttribute('title') !== '复制代码') {
      btn.setAttribute('title', '复制代码');
      btn.setAttribute('aria-label', '复制代码');
    }
  });
}

function isDocPage() {
  if (frontmatter.value.layout && frontmatter.value.layout !== 'doc') return false;
  return !!document.querySelector('.VPDoc .vp-doc');
}

function update() {
  ticking = false;
  show.value = isDocPage();
  if (!show.value) { progress.value = 0; return; }
  const doc = document.querySelector('.VPDoc .vp-doc');
  const start = doc.getBoundingClientRect().top + window.scrollY - 96;
  const total = Math.max(1, doc.offsetHeight - window.innerHeight + 180);
  const p = Math.min(1, Math.max(0, (window.scrollY - start) / total));
  progress.value = Math.round(p * 1000) / 10;
}

function onScroll() {
  if (ticking) return;
  ticking = true;
  requestAnimationFrame(update);
}

let mo = null;

onMounted(() => {
  update();
  localizeCopyButtons();
  mo = new MutationObserver(() => localizeCopyButtons());
  mo.observe(document.body, { childList: true, subtree: true });
  window.addEventListener('scroll', onScroll, { passive: true });
  window.addEventListener('resize', onScroll, { passive: true });
});
onBeforeUnmount(() => {
  if (mo) mo.disconnect();
  window.removeEventListener('scroll', onScroll);
  window.removeEventListener('resize', onScroll);
});
</script>

<template>
  <div v-if="show" class="rp-track" aria-hidden="true">
    <div class="rp-bar" :style="{ width: progress + '%' }"></div>
  </div>
</template>
