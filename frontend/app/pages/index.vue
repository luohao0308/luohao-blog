<script setup lang="ts">
import { computed } from 'vue'
import AboutAircraftOverlay from '~/components/AboutAircraftOverlay.vue'
import { useHomepageArticles } from '~/composables/useArticles'

const homeRoot = ref<HTMLElement | null>(null)
const { playing, skip } = useHomeEntrance(homeRoot)

usePageSeo({ title: '罗浩 · 独立开发者', description: DEFAULT_SEO_DESCRIPTION })

const { data: about } = useSiteProfile()
const [{ data: recent }, { data: homepageArticles, status: articleStatus, error: articlesError, refresh: refreshArticles }, { data: allProjects, error: projectsError, refresh: refreshProjects }] = await Promise.all([
  useMoments(3),
  useHomepageArticles(),
  usePublicProjects(),
])
const homeArticles = computed(() => homepageArticles.value?.latest ?? [])
const hasVideos = computed(() => allProjects.value?.some(project => safePortfolioHref(project.demo_url)))
const featuredProjects = computed(() => {
  const projects = allProjects.value ?? []
  const featured = projects.filter(project => project.featured)
  return (featured.length ? featured : projects).slice(0, 4)
})
const homeProjects = computed(() => featuredProjects.value.slice(0, 2))
const otherProjects = computed(() => featuredProjects.value.slice(2))
</script>

<template>
  <div ref="homeRoot" class="home-page" data-home-root :data-home-motion="playing ? 'playing' : 'idle'">
    <ClientOnly><AboutAircraftOverlay :playing="true" :reset-token="0" :show-controls="false" /></ClientOnly>
    <section class="home-hero" data-home-layer data-home-hero aria-labelledby="home-heading">
      <div class="home-intro">
        <h1 id="home-heading">你好，我是<span>罗浩。</span><br>用 AI 和代码，<br>把想法变成产品。</h1>
        <p class="home-description">独立开发者，关注 AI Agent、后端工程与开源实践。</p>
        <div class="home-actions">
          <NuxtLink to="/projects" class="ui-button home-primary">探索作品 <span aria-hidden="true">↗</span></NuxtLink>
          <NuxtLink to="/about" class="home-secondary">认识我 <span aria-hidden="true">↗</span></NuxtLink>
        </div>
        <SocialLinks label="作者联系方式" class="home-socials" />
      </div>
      <HomeVisual :playing="true" :reset-token="0" />
    </section>

    <section v-if="about?.current_focus?.trim()" class="home-focus" data-home-layer="subtle">
      <h2>最近在做什么</h2>
      <p>{{ about.current_focus }}</p>
    </section>

    <section class="home-section" data-home-layer="subtle" aria-label="主推项目">
      <div class="home-section-heading">
        <div class="flex flex-wrap items-center gap-x-4">
          <h2>精选项目</h2>
          <NuxtLink v-if="hasVideos" to="/videos" class="home-text-link">观看视频 ↗</NuxtLink>
        </div>
        <NuxtLink to="/projects" class="home-text-link">全部项目 <span aria-hidden="true">↗</span></NuxtLink>
      </div>
      <div v-if="homeProjects.length" class="home-projects"><div v-for="project in homeProjects" :key="project.slug" class="home-card-shell" data-home-card><ProjectCard :project="project" /></div></div>
      <div v-if="otherProjects.length" class="home-project-links">
        <NuxtLink v-for="project in otherProjects" :key="project.slug" :to="`/projects/${encodeURIComponent(project.slug)}`">
          <span>{{ project.name }} <span aria-hidden="true">↗</span></span>
          <p>{{ project.summary }}</p>
        </NuxtLink>
      </div>
      <div v-if="projectsError" role="alert" class="home-empty">精选项目暂时无法加载。<button type="button" class="ml-2 underline" @click="refreshProjects()">重新加载</button></div>
      <p v-else-if="!homeProjects.length" class="home-empty">暂无项目。</p>
    </section>

    <section v-if="recent?.moments.length" class="home-section" aria-label="最近动态" data-home-layer>
      <div class="home-section-heading">
        <h2>最近动态</h2>
        <NuxtLink to="/moments" class="home-text-link">全部动态 ↗</NuxtLink>
      </div>
      <MomentList :items="recent.moments" compact />
    </section>

    <section v-if="homepageArticles?.featured.length" class="home-section" data-home-layer aria-label="精选文章">
      <div class="home-section-heading"><h2>精选文章</h2></div>
      <div class="home-project-links">
        <NuxtLink v-for="article in homepageArticles.featured" :key="article.slug" :to="`/posts/${encodeURIComponent(article.slug)}`">
          <span>{{ article.title }} <span aria-hidden="true">↗</span></span>
        </NuxtLink>
      </div>
    </section>

    <section class="home-section" data-home-layer aria-label="最新文章">
      <div class="home-section-heading">
        <div><h2>最新文章</h2></div>
        <NuxtLink to="/posts" class="home-text-link">全部文章 <span aria-hidden="true">↗</span></NuxtLink>
      </div>
      <div v-if="articlesError" role="alert" class="home-empty">文章暂时加载失败。<button type="button" class="ml-2 underline" @click="refreshArticles()">重新加载</button></div>
      <p v-else-if="articleStatus === 'pending'" role="status" class="home-empty">正在加载文章…</p>
      <div v-else-if="homeArticles.length" class="home-articles">
        <div v-for="article in homeArticles" :key="article.id" class="home-card-shell" data-home-card><ArticleCard :article="article" /></div>
      </div>
      <p v-else class="home-empty">暂无文章。</p>
    </section>

    <div class="home-follow">
      <NuxtLink to="/lab" class="home-text-link">双窗口实验 ↗</NuxtLink>
      <NuxtLink to="/posts" class="home-text-link">阅读文章 <span aria-hidden="true">↗</span></NuxtLink>
      <NuxtLink to="/about#contact" class="home-text-link">保持联系 <span aria-hidden="true">↗</span></NuxtLink>
    </div>

    <Teleport to="body">
      <button v-if="playing" data-home-skip type="button" class="home-skip" @click="skip">跳过开场 <span aria-hidden="true">→</span></button>
    </Teleport>
  </div>
</template>

<style scoped>
/* Keep the flight visible over the city, subdued across the introduction. */
@media (min-width: 641px) {
  :global([data-home-flight] canvas) {
    mask-image: linear-gradient(to right, black max(0px, 50% - 480px), rgb(0 0 0 / 10%) max(16px, 50% - 420px), rgb(0 0 0 / 10%) 47%, black 53%);
  }
}
.home-page { max-width: 840px; margin-inline: auto; perspective: 1600px; }
.home-hero { display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, .95fr); align-items: center; gap: 2rem; padding: 1.8rem 0 1.6rem; }
.home-intro { min-width: 0; transform-style: preserve-3d; }
.home-intro h1 { margin: 1rem 0; font-size: clamp(1.9rem, 3vw, 2.6rem); line-height: 1.4; font-weight: 600; letter-spacing: -.055em; color: var(--text-primary); }
.home-intro h1 span { color: var(--accent); }
.home-description { color: var(--text-muted); font-size: .8125rem; line-height: 2; }
.home-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 1.4rem; margin-top: 1.2rem; }
.home-primary { gap: 1.3rem; padding: .5rem 1rem; font-size: .75rem; }
.home-secondary, .home-text-link { display: inline-flex; align-items: center; gap: .6rem; min-height: 44px; font-size: .75rem; }
.home-secondary, .home-text-link { color: var(--accent); }
.home-socials { display: flex; flex-wrap: wrap; gap: 1.3rem; margin-top: .6rem; color: var(--text-muted); }
.home-secondary:hover, .home-text-link:hover { color: var(--accent-hover); }
.home-focus { display: flex; align-items: baseline; gap: 1.5rem; border-block: 1px solid var(--border-default); padding: 1.1rem 0; font-size: .8125rem; line-height: 1.85; }
.home-focus h2 { flex: none; font-weight: 600; }
.home-focus h2::before { content: ''; display: inline-block; width: 7px; height: 7px; margin-right: .6rem; border-radius: 50%; background: #20aa85; }
.home-focus p { color: var(--text-muted); overflow-wrap: anywhere; }
.home-follow { display: flex; justify-content: space-between; border-top: 1px solid var(--border-default); margin-top: 2rem; padding-top: .7rem; }
.home-section { padding-top: 2rem; }
.home-section-heading { display: flex; align-items: center; justify-content: space-between; gap: 1rem; margin-bottom: .85rem; }

.home-section-heading h2 { font-size: 1rem; font-weight: 550; letter-spacing: -.035em; }

.home-card-shell { display: flex; min-width: 0; border-radius: var(--radius-panel); transform-origin: 50% 70%; }

.home-card-shell > :deep(.editorial-card) { flex: 1; }
.home-projects { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }

.home-project-links { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 1.6rem; margin-top: .4rem; }
.home-project-links > a { min-width: 0; padding: 1rem 0; border-bottom: 1px solid var(--border-default); }
.home-project-links > a > span { display: flex; align-items: center; justify-content: space-between; gap: 1rem; font-size: .8125rem; font-weight: 550; }
.home-project-links p { margin-top: .3rem; font-size: .6875rem; line-height: 1.9; color: var(--text-muted); }
.home-articles { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.home-project-links a:hover { color: var(--accent); }

.home-empty { padding: 2.5rem 0; color: var(--text-muted); font-size: .875rem; }
.home-skip { position: fixed; right: 1.4rem; bottom: max(6.5rem, calc(var(--floating-chat-clearance, 5.75rem) + .75rem)); z-index: 70; display: inline-flex; align-items: center; gap: 1.2rem; min-height: 44px; padding: .6rem 1rem; border: 1px solid var(--border-strong); border-radius: var(--radius-control); background: var(--surface-overlay); color: var(--text-primary); box-shadow: 0 8px 25px rgb(31 55 92 / 12%); font-size: .8125rem; }
@media (max-width: 900px) { .home-hero { gap: 1.2rem; } .home-articles { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 640px) {
  .home-projects { grid-template-columns: minmax(0, 1fr); }
  .home-hero { grid-template-columns: minmax(0, 1fr); padding: 1.1rem 0 1.5rem; gap: 1rem; }
  .home-intro h1 { font-size: clamp(1.8rem, 7.5vw, 2.2rem); margin: 1rem 0; }
  .home-focus { display: grid; gap: .3rem; }
  .home-description { font-size: .8125rem; }
  .home-section { padding-top: 2rem; }
  .home-section-heading h2 { font-size: 1rem; }
  .home-project-links { grid-template-columns: minmax(0, 1fr); gap: 0; }
  .home-articles { grid-template-columns: minmax(0, 1fr); }
  .home-skip { right: .8rem; bottom: max(6rem, calc(var(--floating-chat-clearance, 5.25rem) + .75rem)); }
}
</style>
