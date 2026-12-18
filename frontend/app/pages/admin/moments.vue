<script setup lang="ts">
import { NButton, NTag, useMessage } from 'naive-ui'
import type { Moment, MomentPage } from '~/composables/useMoments'

definePageMeta({ layout: 'admin', middleware: 'admin-auth' })
useHead({ title: '动态管理' })

const { authFetch } = useAuth()
const { uploadImage } = useAdminMedia()
const message = useMessage()
const endpoint = '/api/v1/admin/moments'
const { data: articles, error: articleError, refresh: retryArticles } = await usePublishedArticles()
const { data: projects, error: projectError, refresh: retryProjects } = await usePublicProjects()

const rows = ref<Moment[]>([])
const tokens = ref([''])
const next = ref('')
const loading = ref(false)
const failed = ref(false)
const saving = ref(false)
const uploading = ref(false)
const busy = computed(() => saving.value || uploading.value || loading.value)
const editor = ref<HTMLTextAreaElement>()
const picker = ref<HTMLInputElement>()
const editing = ref<Moment>()
const draft = ref(fields())
const baseline = ref(JSON.stringify(draft.value))
const dirty = computed(() => JSON.stringify(draft.value) !== baseline.value)
const length = computed(() => Array.from(draft.value.content).length)

function fields(item?: Moment) {
  return {
    content: item?.content ?? '',
    images: [...(item?.images ?? [])],
    link_url: item?.link_url ?? '',
    article_slug: item?.article_slug ?? '',
    project_slug: item?.project_slug ?? '',
  }
}

async function load(path: string[]) {
  if (loading.value) return
  loading.value = true
  failed.value = false
  try {
    const page = await authFetch<MomentPage>(endpoint + '/list', {
      query: { page_size: 10, page_token: path.at(-1) || undefined },
      cache: 'no-store',
    })
    rows.value = page.moments ?? []
    tokens.value = path
    next.value = page.next_page_token ?? ''
  }
  catch { failed.value = true }
  finally { loading.value = false }
}

function confirmLeave() {
  return !(dirty.value || uploading.value || saving.value) || window.confirm('动态尚未保存，确定放弃修改吗？')
}
onBeforeRouteLeave(confirmLeave)
function beforeUnload(event: BeforeUnloadEvent) {
  if (dirty.value || uploading.value || saving.value) {
    event.preventDefault()
    event.returnValue = ''
  }
}
onMounted(() => {
  window.addEventListener('beforeunload', beforeUnload)
  void load([''])
})
onBeforeUnmount(() => window.removeEventListener('beforeunload', beforeUnload))

function reset(item?: Moment) {
  editing.value = item
  draft.value = fields(item)
  baseline.value = JSON.stringify(draft.value)
}
function edit(item?: Moment) {
  if (busy.value || !confirmLeave()) return
  reset(item)
  editor.value?.focus()
}

async function addImages(event: Event) {
  const input = event.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = ''
  if (!files.length || busy.value) return
  if (files.length + draft.value.images.length > 9) return message.warning('最多上传 9 张图片')
  if (files.some(file => !ADMIN_MEDIA_TYPES.includes(file.type) || file.size > ADMIN_MEDIA_MAX_SOURCE_BYTES))
    return message.warning('仅支持每张不超过 2 MB 的 JPG、PNG 或 WebP 图片')
  uploading.value = true
  try {
    for (const file of files) {
      const path = await uploadImage(file)
      if (!draft.value.images.includes(path)) draft.value.images.push(path)
    }
  }
  catch (error) { message.error(adminMediaError(error)) }
  finally { uploading.value = false }
}

async function save(published: boolean, row?: Moment) {
  if (busy.value || (row && (dirty.value || failed.value))) return
  const item = row ?? editing.value
  const data = row ? fields(row) : draft.value
  const content = data.content.trim()
  const link_url = data.link_url.trim()
  if (!content || Array.from(data.content).length > 2000) return message.warning('请输入 1 至 2000 字的动态正文')
  if (link_url && !safePortfolioHref(link_url)) return message.warning('外部链接仅支持 http 或 https 地址')
  saving.value = true
  try {
    await authFetch<Moment>(item ? endpoint + '/' + encodeURIComponent(item.id) : endpoint, {
      method: item ? 'PUT' : 'POST',
      body: { ...data, content, link_url, published, etag: item?.etag },
    })
    if (!row || item?.id === editing.value?.id) reset()
    message.success(published ? (item?.published ? '动态已更新' : '动态已发布') : (item?.published ? '动态已下架' : '草稿已保存'))
    await load([''])
  }
  catch (error) {
    if ((error as { status?: number }).status === 409) {
      message.warning('动态已被修改，当前输入已保留。请对照最新内容后重新编辑。')
      await load([''])
    }
    else message.error('未能确认保存结果，已保留输入。请刷新列表核对后再试。')
  }
  finally { saving.value = false }
}
</script>

<template>
  <div class="space-y-6">
    <h1 class="text-xl font-semibold">动态管理</h1>
    <section class="space-y-4 rounded-xl border border-[var(--border-default)] p-4 sm:p-6">
      <div class="flex items-center justify-between">
        <h2 class="font-medium">{{ editing ? '编辑动态' : '新动态' }}</h2>
        <span class="text-xs" :class="length > 2000 ? 'text-red-500' : 'text-[var(--text-muted)]'">{{ length }} / 2000</span>
      </div>
      <textarea ref="editor" v-model="draft.content" data-testid="moment-content" aria-label="动态正文" rows="5" placeholder="今天做了什么？" :disabled="saving" />
      <div class="flex flex-wrap items-center gap-3">
        <div v-for="(image, index) in draft.images" :key="image" class="relative">
          <img :src="assetUrl(image)" :alt="`图片 ${index + 1}`" class="size-20 rounded-lg object-cover">
          <button type="button" class="absolute top-0 right-0 size-7 rounded-full bg-black/70 text-white" :aria-label="`移除图片 ${index + 1}`" :disabled="busy" @click="draft.images.splice(index, 1)">×</button>
        </div>
        <input ref="picker" type="file" multiple data-testid="moment-images" class="hidden" accept="image/jpeg,image/png,image/webp" @change="addImages">
        <NButton size="small" :loading="uploading" :disabled="busy || draft.images.length >= 9" @click="picker?.click()">添加图片 {{ draft.images.length }}/9</NButton>
        <span class="text-xs text-[var(--text-muted)]">上传图片可通过公开地址访问，包括草稿中的图片。</span>
      </div>
      <div class="grid gap-4 text-sm md:grid-cols-3">
        <label>外部链接<input v-model="draft.link_url" data-testid="moment-url" type="url" placeholder="https://" :disabled="saving"></label>
        <label>关联文章
          <select v-model="draft.article_slug" data-testid="moment-article" :disabled="saving">
            <option value="">不关联</option>
            <option v-if="draft.article_slug && !articles?.some(a => a.slug === draft.article_slug)" :value="draft.article_slug">暂不可用 · {{ draft.article_slug }}</option>
            <option v-for="article in articles" :key="article.slug" :value="article.slug">{{ article.title }}</option>
          </select>
        </label>
        <label>关联作品
          <select v-model="draft.project_slug" data-testid="moment-project" :disabled="saving">
            <option value="">不关联</option>
            <option v-if="draft.project_slug && !projects?.some(p => p.slug === draft.project_slug)" :value="draft.project_slug">暂不可用 · {{ draft.project_slug }}</option>
            <option v-for="project in projects" :key="project.slug" :value="project.slug">{{ project.name }}</option>
          </select>
        </label>
      </div>
      <div v-if="articleError || projectError" role="alert" class="flex flex-wrap items-center gap-3">
        <NButton v-if="articleError" size="small" @click="retryArticles()">重新加载文章</NButton>
        <NButton v-if="projectError" size="small" @click="retryProjects()">重新加载作品</NButton>
      </div>
      <div class="flex flex-wrap justify-end gap-3">
        <NButton v-if="editing || dirty" :disabled="busy" @click="edit()">取消</NButton>
        <NButton v-if="!editing?.published" :disabled="busy" @click="save(false)">保存草稿</NButton>
        <NButton type="primary" :disabled="busy" @click="save(true)">{{ editing?.published ? '保存修改' : '发布动态' }}</NButton>
      </div>
    </section>
    <section class="space-y-3">
      <div class="flex items-center justify-between">
        <h2 class="font-medium">全部动态</h2>
        <NButton size="small" :disabled="busy" @click="load([''])">刷新列表</NButton>
      </div>
      <p v-if="failed" role="alert">动态加载失败，请刷新列表。</p>
      <p v-else-if="loading" role="status">正在加载…</p>
      <p v-else-if="!rows.length" class="text-sm text-[var(--text-muted)]">暂无动态。</p>
      <article v-for="row in rows" :key="row.id" data-moment-row class="space-y-2 border-b border-[var(--border-default)] py-4">
        <div class="flex items-center gap-3">
          <NTag size="small" :type="row.published ? 'success' : 'default'">{{ row.published ? '已发布' : '草稿' }}</NTag>
          <span class="text-xs text-[var(--text-muted)]">{{ formatDate(row.updated_at) }} · {{ row.images?.length ?? 0 }} 张图片</span>
        </div>
        <p class="line-clamp-3 whitespace-pre-wrap [overflow-wrap:anywhere]">{{ row.content }}</p>
        <div class="flex justify-end gap-2">
          <NButton size="small" :disabled="busy" @click="edit(row)">编辑</NButton>
          <NButton size="small" :disabled="busy || dirty || failed" :type="row.published ? 'warning' : 'primary'" @click="save(!row.published, row)">{{ row.published ? '下架' : '发布' }}</NButton>
        </div>
      </article>
      <div v-if="tokens.length > 1 || next" class="flex items-center justify-center gap-3">
        <NButton size="small" :disabled="busy || tokens.length <= 1" @click="load(tokens.slice(0, -1))">上一页</NButton>
        <span class="text-sm">第 {{ tokens.length }} 页</span>
        <NButton size="small" :disabled="busy || !next" @click="load([...tokens, next])">下一页</NButton>
      </div>
    </section>
  </div>
</template>

<style scoped>
label { min-width: 0; }
textarea, select, input[type=url] { display: block; width: 100%; min-width: 0; margin-top: .4rem; padding: .625rem .75rem; border: 1px solid var(--border-default); border-radius: 8px; background: var(--surface-page); color: var(--text-primary); font-size: .875rem; }
textarea { resize: vertical; line-height: 1.8; }
</style>
