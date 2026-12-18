<script setup lang="ts">
const projectsRoot = ref<HTMLElement | null>(null)
useArticleReveal(projectsRoot)
const selectedKind = ref<ProjectKind | ''>('')
const selectedStack = ref('全部')
const query = ref('')
const { data, status, error, refresh } = await usePublicProjects()
const projects = computed(() => data.value ?? [])
const stacks = computed(() => ['全部', ...new Set(projects.value.flatMap(project => project.stack ?? []))])
const kinds = computed(() => Object.keys(projectKinds).filter(key => projects.value.some(project => projectKind(project) === key)) as ProjectKind[])
const visibleProjects = computed(() => projects.value.filter(project => {
  const text = `${project.name} ${project.summary ?? ''} ${project.description ?? ''} ${(project.stack ?? []).join(' ')} ${project.role ?? ''}`.toLocaleLowerCase()
  return (!selectedKind.value || projectKind(project) === selectedKind.value)
    && (selectedStack.value === '全部' || (project.stack ?? []).includes(selectedStack.value))
    && text.includes(query.value.trim().toLocaleLowerCase())
}))

usePageSeo({ title: '作品集', description: '罗浩的独立产品、开源项目、技术实验与商业实践。' })
</script>

<template>
  <div ref="projectsRoot" class="space-y-6">
    <InlineSearch v-model="query" label="搜索作品集" class="browse-search">
      <template #actions>
        <NuxtLink to="/collections" class="inline-flex min-h-11 items-center gap-1.5 whitespace-nowrap rounded-full px-3 text-sm text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--accent)]">
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" class="size-4">
            <path d="M6 4.5h12v16l-6-4-6 4z" stroke-linejoin="round" />
          </svg>
          我的收藏
        </NuxtLink>
      </template>
      <template #heading><h1 class="browse-title shrink-0">作品集</h1></template>
      <template v-if="stacks.length > 1" #filters>
        <nav aria-label="项目技术栈筛选" class="flex flex-wrap gap-2">
          <button
            v-for="stack in stacks"
            :key="stack"
            type="button"
            :aria-pressed="selectedStack === stack"
            class="max-w-full break-words rounded-full px-3.5 py-1.5 text-xs transition-colors"
            :class="selectedStack === stack ? 'bg-[var(--accent)] text-[var(--on-accent)]' : 'bg-[var(--surface-panel)] border border-[var(--border-default)] text-[var(--text-muted)] hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]'"
            @click="selectedStack = stack"
          >
            {{ stack }}
          </button>
        </nav>
      </template>
    </InlineSearch>
    <nav v-if="projects.length" aria-label="作品类型" class="flex flex-wrap gap-2">
      <button
        v-for="kind in (['', ...kinds] as const)" :key="kind" type="button"
        :aria-pressed="selectedKind === kind"
        class="min-h-10 rounded-full border border-[var(--border-default)] px-4 text-sm"
        :class="{ 'bg-[var(--accent)] text-[var(--on-accent)]': selectedKind === kind }"
        @click="selectedKind = kind"
      >
        {{ kind ? projectKinds[kind] : '全部类型' }}
      </button>
      <NuxtLink v-if="projects.some(item => safePortfolioHref(item.demo_url))" to="/videos" class="ml-auto inline-flex min-h-10 items-center text-sm text-[var(--accent)]">观看视频 ↗</NuxtLink>
    </nav>
    <div v-if="query.trim() || selectedStack !== '全部'" class="flex flex-wrap gap-2 text-xs" aria-label="当前筛选">
      <button v-if="query.trim()" type="button" class="max-w-full break-words rounded-full border border-[var(--border-default)] bg-[var(--surface-panel)] px-3 py-1.5 text-[var(--text-muted)]" :aria-label="`清除搜索：${query.trim()}`" @click="query = ''">搜索：{{ query.trim() }} ×</button>
      <button v-if="selectedStack !== '全部'" type="button" class="max-w-full break-words rounded-full border border-[var(--border-default)] bg-[var(--surface-panel)] px-3 py-1.5 text-[var(--text-muted)]" :aria-label="`清除技术栈：${selectedStack}`" @click="selectedStack = '全部'">技术栈：{{ selectedStack }} ×</button>
    </div>
    <p v-if="!error && status !== 'pending'" role="status" class="text-xs text-[var(--text-muted)]">{{ visibleProjects.length }} 个项目</p>

    <div v-if="error" role="alert" class="space-y-3 py-16 text-center">
      <p class="text-sm text-[var(--text-muted)]">作品集暂时无法加载。</p>
      <button type="button" class="text-sm text-[var(--accent)] underline" @click="refresh()">重新加载</button>
    </div>
    <p v-else-if="status === 'pending'" role="status" class="py-16 text-center text-sm text-[var(--text-muted)]">正在加载作品集…</p>
    <div v-else-if="visibleProjects.length" class="media-feed projects-feed">
      <ProjectCard v-for="project in visibleProjects" :key="project.slug" :project="project" data-article-reveal />
    </div>
    <p v-else class="py-16 text-center text-sm text-[var(--text-muted)]">{{ projects.length ? '暂无匹配项目。' : '暂无项目。' }}</p>
  </div>
</template>
