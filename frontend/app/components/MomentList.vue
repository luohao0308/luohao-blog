<script setup lang="ts">
import type { Moment } from '~/composables/useMoments'
defineProps<{ items: Moment[], compact?: boolean, currentProject?: string }>()
const preview = ref<{ src: string, alt: string }>()
function media(item: Moment) {
  return (item.images ?? []).filter(path => /^\/v1\/assets\/media\/[a-f0-9]{32}\.(png|jpg|webp)$/.test(path))
}
</script>

<template>
  <ol class="timeline" :class="{ compact }">
    <li v-for="item in items" :key="item.id" :data-moment-id="item.id">
      <time :datetime="item.published_at">{{ formatDate(item.published_at) }}</time>
      <div class="entry">
        <p>{{ item.content }}</p>
        <div v-if="media(item).length" class="photos">
          <button v-for="(path, index) in media(item)" :key="path" type="button" @click="preview = { src: assetUrl(path), alt: '动态配图 ' + (index + 1) }">
            <img :src="assetUrl(path)" :alt="'动态配图 ' + (index + 1)" loading="lazy">
          </button>
        </div>
        <div v-if="item.article_slug || (item.project_slug && item.project_slug !== currentProject) || safePortfolioHref(item.link_url)" class="links">
          <NuxtLink v-if="item.article_slug" :to="'/posts/' + encodeURIComponent(item.article_slug)">阅读文章 →</NuxtLink>
          <NuxtLink v-if="item.project_slug && item.project_slug !== currentProject" :to="'/projects/' + encodeURIComponent(item.project_slug)">查看作品 →</NuxtLink>
          <a v-if="safePortfolioHref(item.link_url)" :href="safePortfolioHref(item.link_url)" target="_blank" rel="noopener noreferrer">打开链接 ↗</a>
        </div>
      </div>
    </li>
  </ol>
  <ArticleLightbox v-if="preview" :src="preview.src" :alt="preview.alt" @close="preview = undefined" />
</template>

<style scoped>
li { display: grid; grid-template-columns: 7rem minmax(0, 1fr); gap: 1rem; padding: 1.5rem 0; border-top: 1px solid var(--border-default); }
time { font-size: .8rem; line-height: 2; font-variant-numeric: tabular-nums; color: var(--text-muted); }
time::before { content: ''; display: inline-block; background: var(--accent); width: 6px; height: 6px; border-radius: 50%; margin-right: .5rem; vertical-align: middle; }
p { white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.9; }
.compact p { font-size: .875rem; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.photos { margin-top: .9rem; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); max-width: 30rem; gap: .4rem; }
.compact .photos { max-width: 16rem; }
.photos img { width: 100%; aspect-ratio: 1; border-radius: .6rem; object-fit: cover; cursor: zoom-in; }
.links { display: flex; gap: 1rem; flex-wrap: wrap; margin-top: .6rem; font-size: .8125rem; color: var(--accent); }
.links a:hover { text-decoration: underline; }
@media (max-width: 600px) { li { grid-template-columns: minmax(0,1fr); gap: .4rem; padding: 1rem 0; } }
</style>
