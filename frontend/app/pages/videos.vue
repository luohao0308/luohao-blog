<script setup lang="ts">
import { projectImages } from '~/data/editorial'
import { projectArticleSlugs } from '~/data/projectArticles'

usePageSeo({ title: '视频', description: '观看罗浩的产品演示，了解项目背景和实现过程。' })
const [{ data: projects, status, error, refresh }, { data: articles, error: articleError, refresh: retryArticles }] = await Promise.all([
  usePublicProjects(),
  usePublishedArticles(),
])

const videos = computed(() => {
  const seen = new Set<string>()
  return (projects.value ?? []).flatMap((project) => {
    const href = safePortfolioHref(project.demo_url)
    if (!project.published || !href) return []
    const key = new URL(href).href
    if (seen.has(key)) return []
    seen.add(key)
    const slugs = Object.hasOwn(projectArticleSlugs, project.slug) ? projectArticleSlugs[project.slug] : undefined
    return [{
      project,
      href,
      cover: assetUrl(project.cover_url) || projectImages[project.slug]?.src,
      related: (articles.value ?? []).filter(article => article.status === 2 && slugs?.includes(article.slug)),
    }]
  })
})
const failedImages = ref(new Set<string>())
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-6">
    <header class="space-y-2">
      <h1 class="browse-title">视频</h1>
      <p class="text-sm text-[var(--text-muted)]">看产品怎样运行，也看看它们是怎么做出来的。</p>
    </header>
    <p v-if="error" role="alert">
      视频暂时无法加载。<button type="button" class="detail-button" @click="refresh()">重新加载</button>
    </p>
    <p v-else-if="status === 'pending'" role="status">正在加载视频…</p>
    <div v-else-if="!videos.length" class="space-y-5 border-t border-[var(--border-default)] py-12">
      <p class="text-[var(--text-muted)]">还没有公开的视频，可以先看看作品和开发记录。</p>
      <NuxtLink to="/projects" class="detail-button">浏览作品集 →</NuxtLink>
    </div>
    <template v-else>
      <p v-if="articleError" role="alert">
        相关文章暂时无法加载。<button type="button" class="detail-button" @click="retryArticles()">重试加载文章</button>
      </p>
      <article
        v-for="{ project, href, cover, related } in videos" :key="project.slug"
        class="grid items-start gap-5 border-t border-[var(--border-default)] py-6 sm:grid-cols-[40%_minmax(0,1fr)] sm:gap-8"
      >
        <a
          :href="href" data-action="demo" target="_blank" rel="noopener noreferrer"
          :aria-label="'观看视频 · ' + project.name"
          class="group relative flex aspect-video items-end overflow-hidden rounded-xl bg-[var(--surface-accent)] p-3 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--accent)]"
        >
          <img
            v-if="cover && !failedImages.has(cover)" :src="cover" alt="" loading="lazy" decoding="async"
            class="absolute inset-0 size-full object-cover" @error="failedImages.add(cover)"
          >
          <span class="relative flex items-center gap-2 rounded-full bg-black/80 px-4 py-2 text-xs font-medium text-white group-hover:bg-black">
            <svg aria-hidden="true" width="12" height="12" viewBox="0 0 12 12" fill="currentColor"><path d="M2 1v10l9-5z" /></svg>
            观看视频 ↗
          </span>
        </a>
        <div class="min-w-0 [overflow-wrap:anywhere]">
          <h2 class="text-xl font-semibold">{{ project.name }}</h2>
          <p class="mt-2 text-sm leading-7 text-[var(--text-muted)]">{{ project.summary }}</p>
          <NuxtLink :to="'/projects/' + encodeURIComponent(project.slug)" class="inline-flex min-h-11 items-center text-sm text-[var(--accent)] hover:underline">查看作品 →</NuxtLink>
          <div v-if="related.length" class="mt-2">
            <h3 class="mb-1 text-xs text-[var(--text-muted)]">相关文章</h3>
            <ul>
              <li v-for="article in related" :key="article.slug">
                <NuxtLink :to="'/posts/' + encodeURIComponent(article.slug)" class="block py-2 text-sm leading-6 hover:text-[var(--accent)]">{{ article.title }}</NuxtLink>
              </li>
            </ul>
          </div>
        </div>
      </article>
    </template>
  </div>
</template>
