<script setup lang="ts">
</script>

<template>
  <aside class="about-wechat-card wechat-card" aria-label="微信联系与公众号">
    <WechatFollow />
  </aside>
</template>

<style scoped>
.about-wechat-card {
  max-width: 760px;
  margin: 0 auto 3.5rem;
  padding: 0 24px;
}
.wechat-card :deep(section) { flex-direction: column; align-items: stretch; padding: 1rem 1.25rem; }
.wechat-card :deep(h2) { font-size: 14px; line-height: 1.6; }
.wechat-card :deep(p), .wechat-card :deep(button) { font-size: 13px; line-height: 1.7; }
.wechat-card :deep(button) { white-space: normal; }
@media (max-width: 640px) {
  .about-wechat-card { padding-inline: 0; margin-bottom: 2.5rem; }
}
@media (min-width: 1360px) {
  .about-wechat-card {
    position: fixed;
    top: 9rem;
    left: calc(50% + 404px);
    width: 12.5rem;
    max-width: none;
    margin: 0;
    padding: 0;
    max-height: calc(100dvh - 11rem);
    overflow-y: auto;
    z-index: 20;
  }
  .wechat-card :deep(section) { padding: 1rem; }
}
</style>
