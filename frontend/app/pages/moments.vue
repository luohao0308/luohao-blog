<script setup lang="ts">
import type { MomentPage } from '~/composables/useMoments'
usePageSeo({ title: '动态', description: '罗浩的开发记录、产品更新与日常想法。' })
const size = 10
const { data, error, refresh } = await useMoments(size)
const loading = ref(false)
const failed = ref(false)
const seen = new Set<string>()
async function more() {
  const token = data.value?.next_page_token
  if (!token || loading.value) return
  loading.value = true
  failed.value = false
  try {
    const page = await $fetch<MomentPage>('/api/v1/moments/list', { query: { page_token: token, page_size: size }, cache: 'no-store', timeout: 8000, retry: 0 })
    if (page.next_page_token && (page.next_page_token === token || seen.has(page.next_page_token))) throw new Error('重复分页')
    const rows = new Map(data.value?.moments.map(item => [item.id, item]))
    for (const item of page.moments ?? []) if (item.published) rows.set(item.id, item)
    seen.add(token)
    data.value = { moments: [...rows.values()], next_page_token: page.next_page_token }
  }
  catch { failed.value = true }
  finally { loading.value = false }
}
</script>

<template>
  <div class="mx-auto max-w-3xl space-y-6">
    <header class="space-y-2">
      <h1 class="browse-title">动态</h1>
      <p class="text-sm text-[var(--text-muted)]">开发记录、产品更新和一些日常想法。</p>
    </header>
    <p v-if="error" role="alert">动态暂时无法加载。<button class="home-text-link" @click="refresh()">重新加载</button></p>
    <MomentList v-else-if="data?.moments.length" :items="data.moments" />
    <p v-else class="text-sm text-[var(--text-muted)]">暂时没有公开动态。</p>
    <p v-if="failed" role="alert">加载失败，已保留当前内容。</p>
    <button v-if="data?.next_page_token" class="detail-button" :disabled="loading" @click="more">{{ loading ? '加载中…' : failed ? '重新加载' : '加载更多' }}</button>
  </div>
</template>
