<script setup lang="ts">
// Personal settings: client-side session guard, account overview, and accessible
// tab container delegating profile, email verification, and password forms.
import SettingsEmailPanel from '~/components/settings/SettingsEmailPanel.vue'
import SettingsProfilePanel from '~/components/settings/SettingsProfilePanel.vue'
import SettingsSecurityPanel from '~/components/settings/SettingsSecurityPanel.vue'

useHead({ title: '个人设置' })

const route = useRoute()
const { user, ensureSession } = useAuth()

const settingsTabs = [
  { id: 'profile', label: '个人资料' },
  { id: 'email', label: '邮箱验证' },
  { id: 'security', label: '账号安全' },
] as const
type SettingsTab = typeof settingsTabs[number]['id']
const activeTab = ref<SettingsTab>('profile')
const tabList = ref<HTMLElement | null>(null)

// Keep the existing admin password link and direct email links usable.
watch(() => [route.hash, route.query.new_account] as const, ([hash, newAccount]) => {
  activeTab.value = hash === '#password' ? 'security' : hash === '#email' || (!hash && newAccount === '1') ? 'email' : 'profile'
}, { immediate: true })

function selectTab(tab: SettingsTab) {
  activeTab.value = tab
  nextTick(() => {
    tabList.value?.querySelector<HTMLElement>(`#settings-tab-${tab}`)
      ?.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' })
  })
}

function onTabKeydown(event: KeyboardEvent, index: number) {
  let next: number
  switch (event.key) {
    case 'ArrowRight': next = (index + 1) % settingsTabs.length; break
    case 'ArrowLeft': next = (index - 1 + settingsTabs.length) % settingsTabs.length; break
    case 'Home': next = 0; break
    case 'End': next = settingsTabs.length - 1; break
    default: return
  }
  event.preventDefault()
  const tab = settingsTabs[next]!
  selectTab(tab.id)
  nextTick(() => tabList.value?.querySelector<HTMLElement>(`#settings-tab-${tab.id}`)?.focus({ preventScroll: true }))
}

const ready = ref(false)
onMounted(async () => {
  await ensureSession()
  if (!user.value) {
    navigateTo('/login?redirect=%2Fsettings', { replace: true })
    return
  }
  ready.value = true
})

const avatarSrc = computed(() => (user.value?.avatar_url ? assetUrl(user.value.avatar_url) : ''))
</script>

<template>
  <div class="settings-page">
    <template v-if="ready && user">
      <header class="settings-heading">
        <h1 class="text-3xl font-semibold tracking-tight">个人设置</h1>
        <p class="settings-muted mt-2 text-sm">管理你的个人资料与账号安全。</p>
      </header>

      <section class="settings-summary settings-card" aria-label="账号概览">
        <img v-if="avatarSrc" :src="avatarSrc" alt="当前账号头像" class="settings-summary-avatar rounded-full object-cover">
        <span v-else class="settings-summary-avatar settings-avatar" aria-hidden="true">{{ (user.display_name || user.email).trim().charAt(0).toUpperCase() }}</span>
        <div class="settings-identity min-w-0">
          <h2 class="break-words text-sm font-semibold">{{ user.display_name }}</h2>
          <p class="settings-muted break-all text-xs">{{ user.email }}</p>
        </div>
        <span class="settings-badge settings-summary-badge" :class="user.email_verified ? 'settings-verified' : 'settings-unverified'">{{ user.email_verified ? '邮箱已验证' : '邮箱待验证' }}</span>
      </section>

      <div ref="tabList" class="settings-tabs" role="tablist" aria-label="设置分组">
        <button
          v-for="(tab, index) in settingsTabs" :id="`settings-tab-${tab.id}`" :key="tab.id"
          type="button" role="tab" :aria-selected="activeTab === tab.id"
          :aria-controls="`settings-panel-${tab.id}`" :tabindex="activeTab === tab.id ? 0 : -1"
          @click="selectTab(tab.id)" @keydown="onTabKeydown($event, index)"
        >{{ tab.label }}</button>
      </div>

      <!-- Keep panels mounted so switching groups preserves edits and selected files. -->
      <div v-show="activeTab === 'profile'" id="settings-panel-profile" role="tabpanel" aria-labelledby="settings-tab-profile">
        <SettingsProfilePanel :user="user" :avatar-src="avatarSrc" />
      </div>

      <div v-show="activeTab === 'email'" id="settings-panel-email" role="tabpanel" aria-labelledby="settings-tab-email">
        <SettingsEmailPanel :user="user" :is-new-account="route.query.new_account === '1'" />
      </div>

      <div v-show="activeTab === 'security'" id="settings-panel-security" role="tabpanel" aria-labelledby="settings-tab-security">
        <SettingsSecurityPanel />
      </div>
    </template>
    <div v-else class="space-y-4" aria-hidden="true">
      <div class="h-8 w-40 animate-pulse rounded-xl bg-[var(--surface-hover)]" />
      <div class="h-24 animate-pulse rounded-xl bg-[var(--surface-hover)]" />
      <div class="h-64 animate-pulse rounded-xl bg-[var(--surface-hover)]" />
    </div>
  </div>
</template>

<style scoped>
.settings-page { width: 100%; min-width: 0; }
.settings-heading { margin-bottom: 28px; }
.settings-page :deep(.settings-muted) { color: var(--text-muted); }
.settings-page :deep(.settings-hint) { font-size: 12px; color: var(--text-muted); }
.settings-page :deep(.settings-card) { min-width: 0; border: 1px solid var(--border-default); border-radius: var(--radius-panel); background: var(--surface-panel); }
.settings-summary { display: flex; align-items: center; gap: 14px; padding: 18px 22px; margin-bottom: 26px; }
.settings-summary-avatar { width: 48px; height: 48px; flex-shrink: 0; }
.settings-page :deep(.settings-avatar) { display: grid; place-items: center; border-radius: 50%; background: var(--surface-hover); color: var(--accent); font-weight: 600; }
.settings-summary .settings-avatar { font-size: 21px; }
.settings-summary-badge { margin-left: auto; flex-shrink: 0; }
.settings-page :deep(.settings-badge) { display: inline-block; padding: 4px 11px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.settings-page :deep(.settings-unverified) { background: var(--status-warning-surface); color: var(--status-warning); }
.settings-page :deep(.settings-verified) { background: var(--mint-surface); color: var(--mint-text); }
.settings-tabs { display: flex; gap: 28px; overflow-x: auto; overscroll-behavior-x: contain; scrollbar-width: thin; margin-bottom: 26px; border-bottom: 1px solid var(--border-default); padding: 4px 4px 0; }
.settings-tabs button { position: relative; flex-shrink: 0; min-height: 44px; padding: 10px 0 13px; font-size: 14px; white-space: nowrap; color: var(--text-muted); }
.settings-tabs button[aria-selected='true'] { color: var(--accent); font-weight: 600; }
.settings-tabs button[aria-selected='true']::after { content: ''; position: absolute; left: 0; right: 0; bottom: 0; height: 2px; background: var(--accent); }
.settings-page :deep(.settings-profile-grid) { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 20px; }
.settings-page :deep(.settings-edit-card) { padding: 24px; }
.settings-page :deep(.settings-section-heading) { margin-bottom: 22px; }
.settings-page :deep(.settings-divider) { padding-bottom: 18px; border-bottom: 1px solid var(--border-default); }
.settings-page :deep(.settings-avatar-row) { display: flex; align-items: flex-start; gap: 20px; }
.settings-page :deep(.settings-avatar-buttons) { display: flex; flex-wrap: wrap; gap: 8px; }
.settings-page :deep(.settings-avatar-buttons button) { padding-left: 13px; padding-right: 13px; }
.settings-page :deep(.settings-secondary) { min-height: 44px; padding: 9px 17px; border: 1px solid var(--border-strong); border-radius: var(--radius-control); color: var(--text-primary); background: var(--surface-input); white-space: nowrap; }
.settings-page :deep(.settings-secondary:hover) { border-color: var(--accent); color: var(--accent); }
.settings-page :deep(.settings-secondary:disabled) { opacity: 0.55; cursor: not-allowed; }
.settings-page :deep(.settings-email-row) { display: flex; align-items: center; justify-content: space-between; gap: 20px; }
.settings-page :deep(.settings-password-form) { max-width: 460px; }
@media (max-width: 640px) {
  .settings-heading h1 { font-size: 26px; }
  .settings-summary { display: grid; grid-template-columns: 48px minmax(0, 1fr); gap: 8px 12px; padding: 16px; margin-bottom: 22px; }
  .settings-summary-avatar { grid-row: 1 / 3; align-self: start; }
  .settings-summary-badge { grid-column: 2; justify-self: start; margin: 0; }
  .settings-tabs { gap: 26px; margin-bottom: 20px; }
  .settings-page :deep(.settings-profile-grid) { grid-template-columns: minmax(0, 1fr); gap: 16px; }
  .settings-page :deep(.settings-edit-card) { padding: 20px; }
  .settings-page :deep(.settings-avatar-row) { gap: 16px; }
  .settings-page :deep(.settings-avatar-buttons) { flex-direction: column; }
  .settings-page :deep(.settings-name-save), .settings-page :deep(.settings-password-form button) { width: 100%; }
  .settings-page :deep(.settings-email-row) { align-items: flex-start; flex-direction: column; gap: 18px; }
  .settings-page :deep(.settings-password-form) { max-width: none; }
}
</style>
