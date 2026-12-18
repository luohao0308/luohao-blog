<script setup lang="ts">
const { authFetch, logout } = useAuth()

const oldPassword = ref('')
const newPassword = ref('')
const confirmPassword = ref('')
const passwordSaving = ref(false)
const passwordNotice = ref<{ kind: 'ok' | 'err', text: string } | null>(null)

async function savePassword() {
  if (passwordSaving.value)
    return
  passwordNotice.value = null
  if (!oldPassword.value || !newPassword.value) {
    passwordNotice.value = { kind: 'err', text: '请填写当前密码和新密码' }
    return
  }
  if (newPassword.value.length < 8) {
    passwordNotice.value = { kind: 'err', text: '新密码至少 8 位' }
    return
  }
  if (passwordByteLength(newPassword.value) > PASSWORD_MAX_BYTES) {
    passwordNotice.value = { kind: 'err', text: '新密码过长，请控制在 1024 字节以内' }
    return
  }
  if (newPassword.value !== confirmPassword.value) {
    passwordNotice.value = { kind: 'err', text: '两次输入的新密码不一致' }
    return
  }
  passwordSaving.value = true
  try {
    await authFetch('/api/v1/auth/update-password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: { old_password: oldPassword.value, new_password: newPassword.value },
    })
    await logout().catch(() => {})
    await navigateTo('/login?password_changed=1', { replace: true })
  }
  catch (err) {
    const status = (err as { response?: { status?: number } } | null)?.response?.status
    passwordNotice.value = { kind: 'err', text: status === 401 ? '当前密码不正确' : status === 400 ? '新密码至少 8 位' : '修改失败，请稍后再试' }
  }
  finally {
    passwordSaving.value = false
  }
}

const inputClass = 'ui-field w-full px-3 py-2 text-sm'
const primaryButtonClass = 'ui-button shrink-0 whitespace-nowrap px-5 py-2 text-sm font-medium'
</script>

<template>
  <section id="password" class="settings-card settings-edit-card" aria-label="密码">
    <div class="settings-section-heading settings-divider"><h2 class="font-semibold">修改密码</h2><p class="settings-muted mt-1 text-sm">更新用于登录的密码。</p></div>
    <form class="settings-password-form space-y-4" @submit.prevent="savePassword">
      <div><label for="settings-old-password" class="mb-2 block text-sm font-medium">当前密码</label><input id="settings-old-password" v-model="oldPassword" type="password" autocomplete="current-password" placeholder="当前密码" :class="inputClass"></div>
      <div><label for="settings-new-password" class="mb-2 block text-sm font-medium">新密码（至少 8 位）</label><input id="settings-new-password" v-model="newPassword" type="password" autocomplete="new-password" placeholder="新密码（至少 8 位）" :class="inputClass"></div>
      <div><label for="settings-confirm-password" class="mb-2 block text-sm font-medium">确认新密码</label><input id="settings-confirm-password" v-model="confirmPassword" type="password" autocomplete="new-password" placeholder="确认新密码" :class="inputClass"></div>
      <p class="settings-hint">修改成功后需要重新登录。</p>
      <p v-if="passwordNotice" :class="passwordNotice.kind === 'ok' ? 'text-[var(--status-success)]' : 'text-[var(--status-error)]'" class="text-sm" role="status">{{ passwordNotice.text }}</p>
      <button type="submit" :disabled="passwordSaving" :class="primaryButtonClass">{{ passwordSaving ? '提交中…' : '修改密码' }}</button>
    </form>
  </section>
</template>
