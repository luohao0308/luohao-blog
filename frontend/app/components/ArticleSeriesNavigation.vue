<script setup lang="ts">
import { articleSeries } from '~/data/articleSeries'
import type { SeriesNavPosition } from '~/utils/articleNavigation'

const props = defineProps<{ slug: string, positions: SeriesNavPosition[], failed: boolean }>()
const emit = defineEmits<{ retry: [] }>()
const hasMembership = computed(() => articleSeries.some(series => series.articleSlugs.includes(props.slug)))
</script>

<template>
  <section v-if="hasMembership && (failed || positions.length)" aria-label="系列阅读" class="space-y-4 rounded-xl border border-[var(--border-default)] p-5">
    <p v-if="failed" role="alert" class="text-sm text-[var(--text-muted)]">
      系列导航暂时无法加载。
      <button type="button" class="min-h-11 px-2 text-[var(--accent)] underline" @click="emit('retry')">重新加载</button>
    </p>
    <div v-for="item in failed ? [] : positions" :key="item.seriesSlug" class="space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <NuxtLink :to="`/series/${item.seriesSlug}`" class="inline-flex min-h-11 items-center text-sm font-medium text-[var(--accent)]">{{ item.seriesTitle }} →</NuxtLink>
        <span class="text-xs text-[var(--text-muted)]">第 {{ item.index + 1 }} / {{ item.total }} 篇</span>
      </div>
      <nav aria-label="系列前后篇" class="grid gap-4 sm:grid-cols-2">
        <NuxtLink v-if="item.previous" :to="`/posts/${encodeURIComponent(item.previous.slug)}`" class="min-w-0 space-y-1 py-2 hover:text-[var(--accent)]">
          <span class="text-xs text-[var(--text-muted)]">← 系列上一篇</span><p class="break-words text-sm leading-7">{{ item.previous.title }}</p>
        </NuxtLink>
        <NuxtLink v-if="item.next" :to="`/posts/${encodeURIComponent(item.next.slug)}`" class="min-w-0 space-y-1 py-2 hover:text-[var(--accent)] sm:col-start-2">
          <span class="text-xs text-[var(--text-muted)]">系列下一篇 →</span><p class="break-words text-sm leading-7">{{ item.next.title }}</p>
        </NuxtLink>
      </nav>
    </div>
  </section>
</template>
