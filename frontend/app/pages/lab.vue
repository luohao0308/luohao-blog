<script setup lang="ts">
usePageSeo({ title: '双窗口编辑实验', description: '在浏览器模拟两个窗口同时保存同一篇文章，试试版本号怎样保护修改。' })
const original = { title: '请求', text: '请求需要超时限制。', version: 7 }
const saved = ref({ ...original })
function open(name: string) {
  return { name, ...saved.value, notice: '' }
}
const windows = ref([open('A'), open('B')])
const protect = ref(true)
function save(w: ReturnType<typeof open>) {
  if (protect.value && w.version !== saved.value.version) {
    w.notice = '版本冲突。已保留输入，请先对照当前内容。'
    return
  }
  const stale = w.version !== saved.value.version
  saved.value = { title: w.title, text: w.text, version: saved.value.version + 1 }
  w.version = saved.value.version
  w.notice = stale ? '已覆盖其他窗口的修改。' : '保存成功。'
}
function reset() {
  saved.value = { ...original }
  windows.value = [open('A'), open('B')]
  windows.value[0]!.title = '请求重试'
  windows.value[1]!.text += '超时后先查订单状态。'
}
reset()
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-6">
    <h1 class="browse-title">双窗口编辑实验</h1>
    <p>两个窗口都从第 7 版开始。A 改了标题，B 补了一句话。先保存 A，再保存 B，看看哪个修改能留下来。所有操作仅在本页模拟。</p>
    <div class="flex flex-wrap items-center justify-between gap-3">
      <label><input v-model="protect" type="checkbox" @change="reset"> 启用版本检查（切换后重置）</label>
      <button class="detail-button" @click="reset">重新开始</button>
    </div>
    <div class="grid gap-4 sm:grid-cols-2">
      <section v-for="w in windows" :key="w.name" class="min-w-0 space-y-4 rounded-2xl border border-[var(--border-default)] p-5">
        <h2>窗口 {{ w.name }} · 基于第 {{ w.version }} 版</h2>
        <input v-model="w.title" :aria-label="w.name + ' 标题'" class="ui-field w-full p-3">
        <textarea v-model="w.text" :aria-label="w.name + ' 正文'" rows="3" class="ui-field w-full p-3" />
        <button class="detail-button detail-button-primary" @click="save(w)">保存 {{ w.name }}</button>
        <p role="status" class="text-sm">{{ w.notice }}</p>
      </section>
    </div>
    <section class="space-y-2 rounded-2xl bg-[var(--surface-hover)] p-6 [overflow-wrap:anywhere]" aria-label="模拟数据库">
      <h2 class="text-sm text-[var(--text-muted)]">模拟数据库 · 第 {{ saved.version }} 版</h2>
      <strong class="text-xl">{{ saved.title }}</strong>
      <p>{{ saved.text }}</p>
    </section>
    <NuxtLink class="detail-button" to="/posts/article-cas-revisions-case-study">阅读本站的并发编辑案例 →</NuxtLink>
  </div>
</template>
