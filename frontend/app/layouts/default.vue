<script setup lang="ts">
// Site skeleton: sticky translucent nav with a flat sitemap (no dropdowns —
// 分类/标签/归档 are reachable from the 文章 page) and the identity area
// (theme toggle + login/avatar). The theme class is applied before hydration
// by the inline script registered in app.vue; the login session is restored
// client-side by ensureSession, so SSR renders logged-out and the header
// swaps to the avatar after hydration.
const cardRoot = ref<HTMLElement | null>(null)
useCardSpotlight(cardRoot)
const { init } = useTheme()
const { ensureSession } = useAuth()
const { public: publicConfig } = useRuntimeConfig()

onMounted(() => {
  init()
  // Restores an existing refresh-cookie session (admin or reader) for the
  // public header. Anonymous visitors short-circuit at the BFF with 204.
  ensureSession({ probe: true })
})

const analytics = useNuxtApp().$siteAnalytics
const analyticsOff = useState('analytics-off', () => true)
const analyticsStorageFailed = useState('analytics-storage-failed', () => false)
const profile = await useAboutProfile()
provide('site-profile', profile)
const route = useRoute()
watch(() => route.path, () => { void profile.refresh() })
const articleDetail = computed(() => route.name === 'posts-slug')

// Flat top-level nav; 收藏 lives in the account area.
// Keep taxonomy links directly available in a horizontally scrollable row.
const navLinks = [
  { to: '/', label: '首页' },
  { to: '/moments', label: '动态' },
  { to: '/posts', label: '文章' },
  { to: '/series', label: '系列' },
  { to: '/projects', label: '作品集' },
  { to: '/about', label: '关于' },
]
const mobileLinks = [
  ...navLinks,
  { to: '/categories', label: '分类' },
  { to: '/tags', label: '标签' },
  { to: '/archives', label: '归档' },
]

function keepMobileLinkVisible(event: FocusEvent) {
  if (event.currentTarget instanceof HTMLElement)
    event.currentTarget.scrollIntoView({ block: 'nearest', inline: 'nearest' })
}

function isActive(to: string) {
  if (to === '/')
    return route.path === '/'
  return route.path === to || route.path.startsWith(`${to}/`)
}
</script>

<template>
  <div data-home-shell class="flex min-h-screen flex-col site-shell antialiased transition-colors duration-[var(--motion-standard)]">
    <a href="#main-content" class="skip-link">跳到主要内容</a>
    <header :data-home-shell-layer="route.path === '/' ? 'nav' : undefined" class="sticky top-0 z-40 border-b site-header backdrop-blur">
      <div class="site-nav-container flex items-center justify-between py-3">
        <NuxtLink to="/" class="text-lg font-bold tracking-tight">
          Maker<span class="text-[var(--accent)]">Hao</span>
        </NuxtLink>
        <nav class="hidden items-center gap-6 text-sm sm:flex">
          <NuxtLink
            v-for="link in navLinks"
            :key="link.to"
            :to="link.to"
            class="rounded-full px-3 py-1.5 transition-colors hover:bg-[var(--surface-hover)]"
            :class="isActive(link.to)
              ? 'site-nav-active'
              : 'text-[var(--text-muted)]'"
            :aria-current="isActive(link.to) ? 'page' : undefined"
          >
            {{ link.label }}
          </NuxtLink>
        </nav>
        <div class="flex items-center gap-2">
          <ThemeToggle />
          <UserMenu />
        </div>
      </div>
      <nav aria-label="移动端主导航" class="flex items-center justify-between gap-0.5 overflow-x-auto border-t border-[var(--border-default)] px-3 text-[13px] sm:hidden">
        <NuxtLink
          v-for="link in mobileLinks"
          :key="link.to"
          :to="link.to"
          class="inline-flex min-h-11 shrink-0 items-center whitespace-nowrap rounded-lg px-1.5 transition-colors"
          :class="isActive(link.to)
            ? 'site-nav-active'
            : 'text-[var(--text-muted)]'"
          :aria-current="isActive(link.to) ? 'page' : undefined"
          @focus="keepMobileLinkVisible"
        >
          {{ link.label }}
        </NuxtLink>
      </nav>
    </header>

    <main id="main-content" ref="cardRoot" tabindex="-1" class="site-main site-content-container flex-1" :class="{ 'py-6 sm:py-10': articleDetail, 'py-10': !route.meta.immersiveAbout && !articleDetail }">
      <slot />
    </main>

    <footer :data-home-shell-layer="route.path === '/' ? 'footer' : undefined" class="site-footer border-t py-8 text-center text-sm">
      <SocialLinks label="页脚导航" class="mb-2 justify-center" />
      <ClientOnly v-if="String(publicConfig.analyticsEnabled) === 'true'">
        <details class="mx-auto mb-4 max-w-sm px-4 text-xs leading-6">
          <summary class="cursor-pointer">访问统计设置</summary>
          <p>本站按日汇总访问、来源、外链点击与搜索主题，使用每日更换的浏览器随机标识估算访客数，汇总保留 30 天。</p>
          <p v-if="analytics.privacy">已遵循浏览器的隐私设置，停止统计。</p>
          <template v-else-if="analyticsStorageFailed">
            <p role="alert">本页已停止统计。浏览器无法保存设置，刷新后可能重新启用。</p>
            <button class="text-[var(--accent)]" @click="analytics.toggle">重新保存停用设置</button>
          </template>
          <button v-else class="text-[var(--accent)]" @click="analytics.toggle">{{ analyticsOff ? '在此浏览器启用统计' : '在此浏览器停用统计' }}</button>
        </details>
      </ClientOnly>
      <p>© MakerHao · Go &amp; Nuxt 驱动</p>
      <a
        v-if="publicConfig.icpNumber"
        href="https://beian.miit.gov.cn/"
        class="mt-2 inline-block transition-colors hover:text-[var(--accent)]"
        target="_blank"
        rel="noopener"
      >{{ publicConfig.icpNumber }}</a>
    </footer>
    <ClientOnly>
      <FloatingChat v-if="!route.path.startsWith('/admin')" :mascot-src="publicConfig.chatMascotSrc || undefined" />
    </ClientOnly>
  </div>
</template>
