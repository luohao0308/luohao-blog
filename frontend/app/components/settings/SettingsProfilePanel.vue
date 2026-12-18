<script setup lang="ts">
import type { AuthUser } from '~/composables/useAuth'

const props = defineProps<{ user: AuthUser, avatarSrc: string }>()
const { authFetch, setUser } = useAuth()

const fileInput = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const previewUrl = ref('')
const uploading = ref(false)
const avatarNotice = ref<{ kind: 'ok' | 'err', text: string } | null>(null)

const MAX_AVATAR_BYTES = 2 * 1024 * 1024

onBeforeUnmount(() => {
  if (previewUrl.value)
    URL.revokeObjectURL(previewUrl.value)
})

function onFileChange(event: Event) {
  if (uploading.value)
    return
  avatarNotice.value = null
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file)
    return
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type)) {
    avatarNotice.value = { kind: 'err', text: '请选择 jpg / png / webp 图片' }
    return
  }
  if (previewUrl.value)
    URL.revokeObjectURL(previewUrl.value)
  selectedFile.value = file
  previewUrl.value = URL.createObjectURL(file)
}

function selectFile() {
  fileInput.value?.click()
}

// Downscale to a 512px square-bounded image and return raw bytes as base64.
// webp keeps photos small and preserves alpha; toBlob falls back to the
// source format when webp is unavailable.
function downscale(file: File, max = 512): Promise<string> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file)
    const img = new Image()
    img.onload = () => {
      URL.revokeObjectURL(url)
      const scale = Math.min(1, max / Math.max(img.width, img.height))
      const w = Math.max(1, Math.round(img.width * scale))
      const h = Math.max(1, Math.round(img.height * scale))
      const canvas = document.createElement('canvas')
      canvas.width = w
      canvas.height = h
      const ctx = canvas.getContext('2d')
      if (!ctx) {
        reject(new Error('canvas unavailable'))
        return
      }
      ctx.drawImage(img, 0, 0, w, h)
      const handleBlob = (blob: Blob | null) => {
        if (!blob) {
          reject(new Error('encode failed'))
          return
        }
        if (blob.size > MAX_AVATAR_BYTES) {
          reject(new Error('encoded image still exceeds 2MiB'))
          return
        }
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '')
        reader.onerror = () => reject(new Error('read failed'))
        reader.readAsDataURL(blob)
      }
      canvas.toBlob((blob) => {
        if (blob) {
          handleBlob(blob)
          return
        }
        canvas.toBlob(handleBlob, file.type === 'image/png' ? 'image/png' : 'image/jpeg', 0.85)
      }, 'image/webp', 0.85)
    }
    img.onerror = () => {
      URL.revokeObjectURL(url)
      reject(new Error('not an image'))
    }
    img.src = url
  })
}

function mapAvatarError(err: unknown): string {
  const status = (err as { response?: { status?: number } } | null)?.response?.status
  if (status === 400)
    return '图片不符合要求：仅支持 jpg/png/webp，且不超过 2MB'
  if (status === 401)
    return '登录状态已失效，请重新登录'
  return '上传失败，请稍后再试'
}

async function uploadAvatar() {
  if (!selectedFile.value || uploading.value)
    return
  avatarNotice.value = null
  uploading.value = true
  try {
    const data = await downscale(selectedFile.value)
    const updated = await authFetch<AuthUser>('/api/v1/user/avatar', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: { data },
    })
    if (!updated?.avatar_url)
      throw new Error('invalid avatar response')
    setUser(updated)
    avatarNotice.value = { kind: 'ok', text: '头像已更新' }
    selectedFile.value = null
    if (previewUrl.value) {
      URL.revokeObjectURL(previewUrl.value)
      previewUrl.value = ''
    }
  }
  catch (err) {
    avatarNotice.value = { kind: 'err', text: (err as Error)?.message?.includes('2MiB')
      ? '压缩后仍超过 2MB，请换一张小一点的图片'
      : mapAvatarError(err) }
  }
  finally {
    uploading.value = false
  }
}

const displayName = ref('')
const nameSaving = ref(false)
const nameNotice = ref<{ kind: 'ok' | 'err', text: string } | null>(null)

watch(() => props.user.display_name, (name) => {
  displayName.value = name ?? ''
}, { immediate: true })

async function saveDisplayName() {
  if (nameSaving.value)
    return
  nameNotice.value = null
  const name = displayName.value.trim()
  if (!name || name.length > 32) {
    nameNotice.value = { kind: 'err', text: '昵称需为 1-32 个字' }
    return
  }
  nameSaving.value = true
  try {
    const updated = await authFetch<AuthUser>('/api/v1/user/profile', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: { display_name: name },
    })
    if (updated)
      setUser(updated)
    nameNotice.value = { kind: 'ok', text: '昵称已更新' }
  }
  catch (err) {
    const status = (err as { response?: { status?: number } } | null)?.response?.status
    nameNotice.value = { kind: 'err', text: status === 400 ? '昵称需为 1-32 个字' : status === 401 ? '登录状态已失效，请重新登录' : '保存失败，请稍后再试' }
  }
  finally {
    nameSaving.value = false
  }
}

const inputClass = 'ui-field w-full px-3 py-2 text-sm'
const primaryButtonClass = 'ui-button shrink-0 whitespace-nowrap px-5 py-2 text-sm font-medium'
</script>

<template>
  <div class="settings-profile-grid">
    <section class="settings-card settings-edit-card" aria-label="头像">
      <div class="settings-section-heading"><h2 class="font-semibold">头像</h2><p class="settings-muted mt-1 text-sm">为评论与互动设置一张头像。</p></div>
      <div class="settings-avatar-row">
        <img v-if="previewUrl || avatarSrc" :src="previewUrl || avatarSrc" alt="头像预览" class="h-16 w-16 shrink-0 rounded-full object-cover">
        <span v-else class="settings-avatar h-16 w-16 shrink-0 text-2xl" aria-hidden="true">{{ (user.display_name || user.email).trim().charAt(0).toUpperCase() }}</span>
        <div class="min-w-0 flex-1">
          <div class="settings-avatar-buttons">
            <button type="button" :disabled="uploading" class="settings-secondary" @click="selectFile">选择图片</button>
            <button type="button" :disabled="!selectedFile || uploading" :class="primaryButtonClass" @click="uploadAvatar">{{ uploading ? '上传中…' : '上传新头像' }}</button>
          </div>
          <p class="settings-hint mt-3">支持 JPG、PNG 或 WebP · 自动压缩至 512px · 最大 2MB</p>
        </div>
      </div>
      <input ref="fileInput" type="file" accept="image/jpeg,image/png,image/webp" :disabled="uploading" class="hidden" @change="onFileChange">
      <p v-if="avatarNotice" :class="avatarNotice.kind === 'ok' ? 'text-[var(--status-success)]' : 'text-[var(--status-error)]'" class="mt-4 text-sm" role="status">{{ avatarNotice.text }}</p>
    </section>

    <section class="settings-card settings-edit-card" aria-label="昵称">
      <div class="settings-section-heading"><h2 class="font-semibold">昵称</h2><p class="settings-muted mt-1 text-sm">让其他读者认识你。</p></div>
      <form @submit.prevent="saveDisplayName">
        <label for="settings-display-name" class="mb-2 block text-sm font-medium">昵称</label>
        <input id="settings-display-name" v-model="displayName" type="text" maxlength="32" autocomplete="nickname" :class="inputClass">
        <button type="submit" :disabled="nameSaving || displayName.trim() === user.display_name" :class="[primaryButtonClass, 'settings-name-save mt-5']">{{ nameSaving ? '保存中…' : '保存昵称' }}</button>
      </form>
      <p class="settings-hint mt-3">昵称会显示在评论区与右上角菜单。</p>
      <p v-if="nameNotice" :class="nameNotice.kind === 'ok' ? 'text-[var(--status-success)]' : 'text-[var(--status-error)]'" class="mt-4 text-sm" role="status">{{ nameNotice.text }}</p>
    </section>
  </div>
</template>
