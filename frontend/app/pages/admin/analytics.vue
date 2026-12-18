<script setup lang="ts">
definePageMeta({ layout: 'admin', middleware: 'admin-auth' })
useHead({ title: '流量分析' })

type Count = string | number
interface Day { date: string, pv: Count, uv: Count, clicks: Count, searches: Count }
interface Entry { key: string, count: Count }
interface Report {
  enabled: boolean
  days: Day[]
  sources: Entry[]
  pages: Entry[]
  targets: Entry[]
  topics: Entry[]
}

const { authFetch } = useAuth()
const range = ref(7)
const report = ref<Report>()
const loading = ref(true)
const failed = ref(false)
const selected = ref('')
const format = new Intl.NumberFormat('zh-CN')
const sources = { direct: '直接访问', internal: '站内跳转', github: 'GitHub', bilibili: '哔哩哔哩', douyin: '抖音', wechat: '微信', xiaohongshu: '小红书', search: '搜索引擎', other: '其他来源' }
const pages = { home: '首页', posts: '文章列表', projects: '作品集', about: '关于', moments: '动态', series: '系列', other: '其他页面' }
const targets = { github: 'GitHub', mail: '邮件', demo: '演示视频', live: '在线体验', social: '社交平台', other: '其他链接' }
const topics = { ai: 'AI', agent: 'Agent', go: 'Go', python: 'Python', database: '数据库', frontend: '前端', other: '其他主题' }

function count(value: Count) {
  const n = Number(value)
  return Number.isFinite(n) && n > 0 ? n : 0
}

const days = computed(() => [...(report.value?.days ?? [])].sort((a, b) => a.date.localeCompare(b.date)))
const current = computed(() => days.value.find(day => day.date === selected.value) ?? days.value.at(-1))
const maximum = computed(() => Math.max(1, ...days.value.flatMap(day => [count(day.pv), count(day.uv)])))
const metrics = computed(() => {
  const sum = (field: 'pv' | 'clicks' | 'searches') => days.value.reduce((n, d) => n + count(d[field]), 0)
  return [
    { label: '浏览量 PV', value: sum('pv') },
    { label: '单日访客峰值 UV', value: Math.max(0, ...days.value.map(day => count(day.uv))) },
    { label: '外链点击', value: sum('clicks') },
    { label: '站内搜索', value: sum('searches') },
  ]
})

function ranking(title: string, entries: Entry[] = [], labels: Record<string, string> = {}, prefix = '') {
  const items = entries.filter(item => count(item.count) && (prefix ? item.key.startsWith(prefix) : !item.key.includes(':')))
    .map(item => ({
      key: item.key,
      label: Object.hasOwn(labels, item.key) ? labels[item.key] : item.key.slice(prefix.length),
      value: count(item.count),
    }))
    .sort((a, b) => b.value - a.value)
  return { title, items, max: items[0]?.value ?? 1 }
}
const rankings = computed(() => [
  ranking('访问来源', report.value?.sources, sources),
  ranking('页面浏览', report.value?.pages, pages),
  ranking('热门文章', report.value?.pages, {}, 'post:'),
  ranking('热门作品', report.value?.pages, {}, 'project:'),
  ranking('外链去向', report.value?.targets, targets),
  ranking('搜索主题', report.value?.topics, topics),
])
const hasData = computed(() => metrics.value.some(item => item.value) || rankings.value.some(group => group.items.length))

async function load(period: number) {
  loading.value = true
  failed.value = false
  range.value = period
  selected.value = ''
  try {
    report.value = await authFetch<Report>('/api/v1/admin/analytics', {
      query: { days: period }, cache: 'no-store', retry: 0, timeout: 10000,
    })
  }
  catch { failed.value = true }
  finally { loading.value = false }
}
onMounted(() => load(range.value))
</script>

<template>
  <div class="analytics space-y-5">
    <header class="flex flex-wrap items-center justify-between gap-3">
      <h1 class="text-xl font-semibold">流量分析</h1>
      <div class="flex gap-2">
        <button v-for="period in [7, 30]" :key="period" class="control" :aria-pressed="range === period" :disabled="loading" @click="load(period)">近 {{ period }} 天</button>
        <button class="control" :disabled="loading" @click="load(range)">刷新</button>
      </div>
    </header>

    <p v-if="loading" class="panel" role="status">正在加载统计数据…</p>
    <div v-else-if="failed" class="panel flex flex-wrap items-center gap-4" role="alert">
      统计数据暂时无法加载。<button class="control" @click="load(range)">重新加载</button>
    </div>
    <p v-else-if="!report?.enabled" class="panel" role="status">流量统计已关闭</p>
    <p v-else-if="!hasData" class="panel" role="status">这段时间还没有访问记录</p>

    <template v-else>
      <dl class="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <div v-for="item in metrics" :key="item.label" class="panel">
          <dt>{{ item.label }}</dt>
          <dd class="mt-1 text-2xl font-semibold tracking-tight">{{ format.format(item.value) }}</dd>
        </div>
      </dl>
      <section v-if="current" class="panel space-y-4" data-analytics-chart aria-label="每日访问趋势">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h2>访问趋势</h2>
          <p class="muted">访客按日去重，跨日可能重复。</p>
        </div>
        <p class="flex flex-wrap items-center gap-x-4 gap-y-1" aria-live="polite">
          <strong>{{ current.date }}</strong>
          <span><i class="pv" />浏览 {{ format.format(count(current.pv)) }}</span>
          <span><i class="uv" />访客 {{ format.format(count(current.uv)) }}</span>
          <span class="muted">点击 {{ format.format(count(current.clicks)) }}</span>
          <span class="muted">搜索 {{ format.format(count(current.searches)) }}</span>
        </p>
        <div class="plot">
          <button
            v-for="day in days" :key="day.date" class="column"
            :aria-label="`${day.date} 浏览 ${count(day.pv)} 访客 ${count(day.uv)}`"
            :aria-pressed="day.date === current.date"
            @click="selected = day.date" @focus="selected = day.date"
          >
            <span class="pv" :style="{ height: count(day.pv) / maximum * 100 + '%' }" />
            <span class="uv" :style="{ height: count(day.uv) / maximum * 100 + '%' }" />
          </button>
        </div>
        <div class="muted flex justify-between text-xs">
          <span>{{ days[0]?.date }}</span><span>选择日期查看</span><span>{{ days.at(-1)?.date }}</span>
        </div>
      </section>
      <div class="grid gap-4 md:grid-cols-2">
        <section v-for="group in rankings" :key="group.title" class="panel min-w-0" data-analytics-ranking>
          <h2 class="mb-3">{{ group.title }}</h2>
          <p v-if="!group.items.length" class="muted">暂无数据</p>
          <ol v-else class="max-h-64 space-y-3 overflow-y-auto pr-1">
            <li v-for="item in group.items" :key="item.key">
              <div class="flex items-baseline justify-between gap-3">
                <span>{{ item.label }}</span><strong>{{ format.format(item.value) }}</strong>
              </div>
              <div class="track"><div :style="{ width: item.value / group.max * 100 + '%' }" /></div>
            </li>
          </ol>
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped>
.analytics { font-size: .875rem; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.panel, .control { background: var(--surface-panel); border: 1px solid var(--border-default); border-radius: var(--radius-panel); padding: clamp(.875rem, 2vw, 1.25rem); }
.control { padding: .5rem .75rem; cursor: pointer; }
.control[aria-pressed=true] { background: var(--accent); color: var(--on-accent); border-color: var(--accent); }
.control:disabled { cursor: wait; }
h2, strong { font-weight: 600; }
.muted, dt { color: var(--text-muted); font-size: .8125rem; }
.plot { display: flex; height: 10rem; border-block: 1px solid var(--border-default); background: linear-gradient(var(--border-default) 1px, transparent 1px) center / 100% 50%; }
.column { display: flex; flex: 1; justify-content: center; align-items: end; min-width: 0; cursor: pointer; }
.column:hover, .column[aria-pressed=true], .control:not([aria-pressed=true]):hover { background: var(--surface-hover); }
.column span { width: 38%; max-width: 1.25rem; border-radius: 3px 3px 0 0; }
.pv, .track > div { background: var(--accent); }
.uv { background: var(--mint-text); }
i { display: inline-block; width: .55rem; height: .55rem; margin-right: .35rem; border-radius: 50%; }
.track { margin-top: .35rem; background: var(--surface-accent); }
.track, .track > div { height: 4px; border-radius: 4px; }
@media (max-width: 480px) { dt { font-size: .75rem; } }
</style>
