<script setup lang="ts">
definePageMeta({ layout: 'admin', middleware: 'admin-auth' })
useHead({ title: '创作者工作台' })
const { user, authFetch } = useAuth()
const stages = ['灵感', '创作中', '待发布', '已发布']
const platforms = ['B站', '视频号', '抖音', '小红书', '公众号', '官网']
function blank() {
  return { id: crypto.randomUUID(), title: '', notes: '', stage: '灵感', platform: 'B站', script: '', assets: '', link: '', date: '', review: '', suggestion: '' }
}
type Topic = ReturnType<typeof blank>
const topics = ref<Topic[]>([])
const selected = ref('')
const active = computed(() => topics.value.find(t => t.id === selected.value))
const busy = ref(false)
const message = ref('')
const storageNotice = ref('')
let key = ''
let snapshot = ''
let blocked = false
const conflict = ref(false)
function parse(raw: string): Topic[] {
  const data = JSON.parse(raw)
  if (!Array.isArray(data) || data.some(t => !t || Object.keys(blank()).some(k => typeof t[k] !== 'string')
    || !stages.includes(t.stage) || !platforms.includes(t.platform))) throw new Error('invalid backup')
  return data
}
// Web Lock requests may be cancelled by a reload. Keep a per-tab recovery
// copy without writing outside the shared lock or replacing a newer draft.
function preservePending() {
  if (!key || (blocked && !conflict.value) || user.value?.role !== 1 || key !== 'makerhao:creator:' + user.value.id) return
  const draft = JSON.stringify(topics.value)
  if (draft === snapshot) return
  try {
    sessionStorage.setItem(key + ':pending', JSON.stringify({ base: conflict.value ? null : snapshot, draft }))
  }
  catch { storageNotice.value = '无法暂存草稿，请先导出备份。' }
}
function save() {
  const owner = key
  if (!owner) return
  if (!navigator.locks) return persist()
  void navigator.locks.request(owner, () => {
    if (key === owner) persist()
  }).catch(() => {
    if (key === owner) storageNotice.value = '无法锁定草稿，请先导出备份。'
  })
}
function persist() {
  if (!key || !user.value || key !== 'makerhao:creator:' + user.value.id) return
  try {
    if (blocked) return
    if ((localStorage.getItem(key) ?? '[]') !== snapshot) {
      conflict.value = true
      blocked = true
      storageNotice.value = '另一标签已更新，已暂停覆盖。请先导出本页备份。'
      preservePending()
      return
    }
    const raw = JSON.stringify(topics.value)
    localStorage.setItem(key, raw)
    snapshot = raw
    try { sessionStorage.removeItem(key + ':pending') }
    catch { /* Shared storage already contains the saved draft. */ }
    storageNotice.value = ''
  }
  catch { storageNotice.value = '无法写入浏览器，请先导出备份。' }
}
function load() {
  key = ''
  topics.value = []
  selected.value = ''
  message.value = ''
  blocked = false
  conflict.value = false
  const account = user.value
  if (!account || account.role !== 1) return
  try {
    key = 'makerhao:creator:' + account.id
    snapshot = localStorage.getItem(key) ?? '[]'
    topics.value = parse(snapshot)
    storageNotice.value = ''
    let pending: string | null = null
    try { pending = sessionStorage.getItem(key + ':pending') }
    catch { /* Keep the shared copy available when tab storage is blocked. */ }
    if (pending) {
      const { base, draft } = JSON.parse(pending)
      if (draft !== snapshot) {
        topics.value = parse(draft)
        if (base !== snapshot) {
          blocked = true
          conflict.value = true
          storageNotice.value = '另一标签已更新。本页恢复了未保存的草稿，请先导出备份。'
        }
      }
    }
    selected.value = topics.value[0]?.id ?? ''
  }
  catch { blocked = true; storageNotice.value = '无法读取原记录，已暂停覆盖。' }
}
function discardPending() {
  if (!conflict.value || !window.confirm('确认放弃本页未保存的草稿？请先导出备份。')) return
  try {
    sessionStorage.removeItem(key + ':pending')
    load()
  }
  catch { storageNotice.value = '无法移除暂存记录，请先导出备份。' }
}
onMounted(() => {
  load()
  window.addEventListener('pagehide', preservePending)
})
onBeforeUnmount(() => window.removeEventListener('pagehide', preservePending))
watch(() => user.value?.id, load, { flush: 'sync' })
watch(topics, save, { deep: true })
function add() {
  const topic = blank()
  topics.value.unshift(topic)
  selected.value = topic.id
}
function backup() {
  const url = URL.createObjectURL(new Blob([JSON.stringify(topics.value, null, 2)], { type: 'application/json' }))
  const a = document.createElement('a')
  a.href = url
  a.download = 'makerhao-creator.json'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
async function restore(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  const owner = key
  try {
    if (file.size > 5_000_000 && !window.confirm('备份超过 5 MB，可能超出浏览器存储空间。仍要载入并在本页编辑吗？')) return
    const items = parse(await file.text()).map(t => ({ ...t, id: crypto.randomUUID() }))
    if (!owner || owner !== key) return
    topics.value.unshift(...items)
    selected.value = items[0]?.id ?? selected.value
    message.value = '已追加 ' + items.length + ' 个选题，原记录保留。'
  }
  catch { message.value = '请选择有效的工作台 JSON 备份。' }
}
async function generate() {
  const t = active.value
  if (!t || busy.value || !user.value) return
  const owner = user.value.id
  const { title, platform, notes } = t
  busy.value = true
  message.value = ''
  try {
    const r = await authFetch<{ draft: string }>('/api/v1/admin/creator/draft', {
      method: 'POST', expectedUserId: owner, body: { title, platform, notes }, retry: 0, timeout: 60000,
    })
    if (owner === user.value?.id && t.title === title && t.notes === notes && t.platform === platform) t.suggestion = r.draft
    else message.value = '选题或账号已经变化，未采用本次结果。'
  }
  catch { message.value = '未能生成草稿，请检查模型配置、额度或网络。原稿已保留。' }
  finally { busy.value = false }
}
</script>

<template>
  <div class="studio space-y-5">
    <header class="flex flex-wrap items-center gap-3">
      <h1 class="mr-auto text-xl font-semibold">创作者工作台</h1>
      <button @click="backup">导出备份</button>
      <label class="import">追加导入<input class="sr-only" type="file" accept=".json" @change="restore"></label>
      <button class="primary" @click="add">＋ 新选题</button>
    </header>
    <p class="text-sm text-[var(--text-muted)]">草稿仅保存在当前浏览器，按账号区分。状态仅用于记录，不会对外发布。清除浏览器数据前请导出备份。</p>
    <p v-if="storageNotice" role="alert">{{ storageNotice }}</p>
    <button v-if="conflict" @click="discardPending">放弃本页草稿并读取最新记录</button>
    <p v-if="message" role="status">{{ message }}</p>
    <div class="grid gap-6 md:grid-cols-[15rem_minmax(0,1fr)]">
      <aside class="space-y-2">
        <button v-for="t in topics" :key="t.id" :aria-pressed="selected === t.id" class="w-full text-left" @click="selected = t.id; message = ''">
          <small class="block text-[var(--text-muted)]">{{ t.platform }} · {{ t.stage }}</small>{{ t.title || '未命名选题' }}
        </button>
      </aside>
      <section v-if="active" :key="active.id" class="grid min-w-0 gap-4">
        <label>标题<input v-model="active.title" maxlength="160" placeholder="这次想解决什么问题？"></label>
        <div class="grid grid-cols-2 gap-3">
          <label>进度<select v-model="active.stage"><option v-for="s in stages" :key="s">{{ s }}</option></select></label>
          <label>平台<select v-model="active.platform"><option v-for="s in platforms" :key="s">{{ s }}</option></select></label>
        </div>
        <label>素材与事实<textarea v-model="active.notes" rows="4" maxlength="6000" placeholder="真实经历、可公开的数据和结论" /></label>
        <div class="space-y-3 rounded-xl bg-[var(--surface-hover)] p-4">
          <p>将标题、平台、素材与事实发送到已配置的模型，可能产生费用。请先脱敏并核实输出。</p>
          <button :disabled="busy || !active.title.trim() || !active.notes.trim()" @click="generate">{{ busy ? '生成中…' : '生成 AI 草稿' }}</button>
          <template v-if="active.suggestion">
            <label>AI 建议<textarea v-model="active.suggestion" rows="7" /></label>
            <button @click="active.script = [active.script, active.suggestion].filter(Boolean).join('\n\n')">追加到原稿</button>
          </template>
        </div>
        <label>脚本、分镜与发布文案<textarea v-model="active.script" rows="9" /></label>
        <label>素材索引<input v-model="active.assets" placeholder="文件名或素材目录"></label>
        <label>发布链接<input v-model="active.link" placeholder="https://"></label>
        <label>发布日期<input v-model="active.date" type="date"></label>
        <label>数据与复盘<textarea v-model="active.review" rows="3" /></label>
      </section>
      <div v-else class="py-16 text-center"><h2 class="mb-4 text-lg">记下第一个灵感</h2><p>点击「新选题」，或追加导入已有创作记录。</p></div>
    </div>
  </div>
</template>

<style scoped>
.studio { font-size: .875rem; line-height: 1.7; }
button,.import,input:not([type=file]),textarea,select { border: 1px solid var(--border-default); border-radius: .7rem; padding: .65rem .9rem; background: var(--surface-panel); overflow-wrap: anywhere; }
input:not([type=file]),textarea,select { display: block; width: 100%; margin-top: .35rem; }
button,.import { cursor: pointer; }
button[aria-pressed=true],button:hover,.import:focus-within { border-color: var(--accent); }
.primary { background: var(--accent); color: var(--on-accent); }
button:disabled { opacity: .55; cursor: wait; }
</style>
