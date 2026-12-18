<script setup lang="ts">
import type { AuthUser } from '~/composables/useAuth'

const props = defineProps<{ user: AuthUser, isNewAccount: boolean }>()
const { requestVerification } = useAccountEmail()

const verificationPending = ref(false)
const verificationNotice = ref<{ kind: 'ok' | 'err', text: string } | null>(null)

async function resendVerification() {
  if (verificationPending.value || props.user.email_verified) return
  verificationPending.value = true
  verificationNotice.value = null
  try {
    await requestVerification()
    verificationNotice.value = { kind: 'ok', text: '请求已接收；若邮件投递可用，请检查邮箱中的验证链接。' }
  }
  catch (err) {
    const reason = accountEmailReason(err)
    const status = accountEmailStatus(err)
    const text = status === 429 || ['AUTH_EMAIL_REQUEST_COOLDOWN', 'AUTH_EMAIL_TOO_MANY_ATTEMPTS'].includes(reason)
      ? '请求过于频繁，请稍后重试。'
      : reason === 'AUTH_MAIL_NOT_CONFIGURED'
        ? '邮件服务尚未配置，请稍后再试。'
        : reason === 'AUTH_EMAIL_DELIVERY_FAILED'
          ? '邮件投递失败，可稍后重试。'
          : '验证请求暂时无法处理，请稍后重试。'
    verificationNotice.value = { kind: 'err', text }
  }
  finally { verificationPending.value = false }
}
</script>

<template>
  <section id="email" class="settings-card settings-edit-card" aria-label="邮箱验证">
    <div class="settings-section-heading settings-divider"><h2 class="font-semibold">邮箱验证</h2><p class="settings-muted mt-1 text-sm">查看当前邮箱的验证状态。</p></div>
    <div class="settings-email-row">
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-3"><p class="break-all text-sm">{{ user.email }}</p><span class="settings-badge" :class="user.email_verified ? 'settings-verified' : 'settings-unverified'">{{ user.email_verified ? '已验证' : '待验证' }}</span></div>
        <p v-if="!user.email_verified" class="settings-muted mt-3 text-sm"><template v-if="isNewAccount">账号已创建。</template>验证邮箱有助于找回密码，当前不会限制登录、评论或其他功能。</p>
      </div>
      <button v-if="!user.email_verified" type="button" :disabled="verificationPending" class="settings-secondary" @click="resendVerification">{{ verificationPending ? '提交中…' : '发送验证请求' }}</button>
    </div>
    <p v-if="verificationNotice" role="status" class="mt-4 text-sm" :class="verificationNotice.kind === 'ok' ? 'text-[var(--status-success)]' : 'text-[var(--status-error)]'">{{ verificationNotice.text }}</p>
  </section>
</template>
