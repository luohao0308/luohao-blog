<script setup lang="ts">
defineProps<{ label: string, detailed?: boolean, showLabel?: boolean }>()
const { data, error } = useSiteProfile()
const contacts = computed(() => error.value ? [] : publicContacts(data.value?.contacts ?? []))
</script>

<template>
  <nav v-if="contacts.length" :aria-label="label" class="social-links" :class="{ detailed }">
    <strong v-if="showLabel">{{ label }}</strong>
    <div v-for="(item, index) in contacts" :key="JSON.stringify([item.label, item.href, item.qr_code, index])" class="social-item">
      <a v-if="item.href" :href="item.href" :target="item.href.startsWith('mailto:') ? undefined : '_blank'" rel="noopener noreferrer" :class="{ 'contact-button': detailed }">
        <span>{{ detailed && item.href.startsWith('mailto:') ? '给我发邮件' : detailed && item.label === 'GitHub' ? '访问 GitHub' : item.label }} <span aria-hidden="true">↗</span></span>
        <span v-if="detailed" class="contact-address">{{ item.text }}</span>
      </a>
      <details v-if="item.qr_code">
        <summary :aria-label="item.label + '二维码'">{{ item.href ? '二维码' : item.label + ' · 扫码' }}</summary>
        <img :src="assetUrl(item.qr_code)" :alt="item.label + '二维码'" width="160" height="160" loading="lazy">
        <p>{{ item.text }}</p>
      </details>
    </div>
  </nav>
</template>

<style scoped>
.social-links, .social-item { display: flex; align-items: baseline; flex-wrap: wrap; gap: .25rem 1.25rem; font-size: .8125rem; }
.social-item { max-width: 100%; gap: .5rem; overflow-wrap: anywhere; }
a, summary { display: inline-flex; min-height: 44px; align-items: center; cursor: pointer; }
summary { color: var(--accent); }
a:hover, summary:hover { color: var(--accent-hover); }
details { max-width: 100%; }
img { padding: 6px; background: white; border-radius: 8px; }
.detailed { gap: 1rem; align-items: stretch; }
.detailed .social-item { flex: 1 1 240px; min-width: 0; flex-direction: column; padding: 20px 24px; border: 1px solid var(--border-strong); border-radius: 16px; }
.contact-button { width: 100%; align-items: stretch; gap: 12px; flex-direction: column; font-size: 1rem; font-weight: 500; }
.contact-button > span:first-child { display: flex; justify-content: space-between; }
.contact-address { font-size: .75rem; color: var(--text-muted); font-weight: 400; }
</style>
