<script setup lang="ts">
import type { ArticleHeading } from '~/utils/article'
import { readingAssetHtml } from '~/utils/reading'
const props = defineProps<{ html: string, headings: ArticleHeading[] }>()
const renderedHtml = computed(() => readingAssetHtml(props.html))
const body = ref<HTMLElement | null>(null)
const preview = ref<{ src: string, alt: string } | null>(null)
const contentRoot = ref<HTMLElement | null>(null)
const inlineToc = ref<HTMLDetailsElement | null>(null)
const activeHeadingId = ref('')
function selectHeading(id: string) {
  activeHeadingId.value = id
  inlineToc.value?.removeAttribute('open')
}
let headerObserver: ResizeObserver | undefined
let cleanups: Array<() => void> = []
function cleanup() {
  cleanups.forEach(fn => fn())
  cleanups = []
  preview.value = null
}
function setupScrollSpy() {
  if (!body.value || !props.headings.length) {
    activeHeadingId.value = ''
    return
  }
  const elements = props.headings
    .map(item => document.getElementById(item.id))
    .filter((el): el is HTMLElement => Boolean(el))
  if (!elements.length) {
    activeHeadingId.value = props.headings[0]?.id ?? ''
    return
  }
  let rafId = 0
  const computeActive = () => {
    rafId = 0
    const rawOffset = contentRoot.value ? Number.parseFloat(getComputedStyle(contentRoot.value).getPropertyValue('--article-anchor-offset')) : 96
    const threshold = (Number.isFinite(rawOffset) ? rawOffset : 96) + 28
    let current = elements[0]!.id
    for (const el of elements) {
      if (el.getBoundingClientRect().top <= threshold) current = el.id
      else break
    }
    activeHeadingId.value = current
  }
  const schedule = () => {
    if (!rafId) rafId = requestAnimationFrame(computeActive)
  }
  computeActive()
  window.addEventListener('scroll', schedule, { passive: true })
  window.addEventListener('resize', schedule, { passive: true })
  cleanups.push(() => {
    if (rafId) cancelAnimationFrame(rafId)
    window.removeEventListener('scroll', schedule)
    window.removeEventListener('resize', schedule)
  })
}
function enhance() {
  if (!body.value) return
  for (const pre of body.value.querySelectorAll('pre')) {
    const code = pre.querySelector('code')
    if (!code) continue
    const toolbar = document.createElement('div')
    toolbar.className = 'code-toolbar'
    const language = document.createElement('span')
    language.textContent = code.className.match(/language-([\w+-]+)/)?.[1] || code.getAttribute('data-lang') || code.closest('[data-code-language]')?.getAttribute('data-code-language') || '代码'
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'code-copy'
    button.textContent = '复制代码'
    button.setAttribute('aria-live', 'polite')
    toolbar.append(language, button)
    pre.before(toolbar)
    let timer: ReturnType<typeof setTimeout> | undefined
    let active = true
    button.onclick = async () => {
      clearTimeout(timer)
      button.disabled = true
      try {
        await navigator.clipboard.writeText(code.textContent ?? '')
        if (active) button.textContent = '已复制'
      }
      catch { if (active) button.textContent = '复制失败，重试' }
      finally {
        if (active) {
          button.disabled = false
          timer = setTimeout(() => { button.textContent = '复制代码' }, 3000)
        }
      }
    }
    cleanups.push(() => { active = false; clearTimeout(timer); toolbar.remove() })
  }
  for (const image of body.value.querySelectorAll('img')) {
    if (image.closest('button')) continue
    const link = image.closest('a')
    // Keep editorial links to pages, but turn standalone links to image files into previews.
    if (link && (link.children.length !== 1 || link.firstElementChild !== image || link.textContent?.trim()
      || !/^https?:$/.test(link.protocol) || !(/\.(?:avif|gif|jpe?g|png|svg|webp)$/i.test(link.pathname) || link.href === image.src))) continue
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'image-preview-trigger'
    button.setAttribute('aria-label', `放大图片：${image.alt || '正文图片'}`)
    const original = link ?? image
    original.replaceWith(button)
    button.append(image)
    button.onclick = () => { preview.value = { src: image.currentSrc || image.src, alt: image.alt } }
    cleanups.push(() => {
      if (link) link.append(image)
      button.replaceWith(original)
    })
  }
  setupScrollSpy()
}
onMounted(() => {
  enhance()
  const header = document.querySelector('.site-header')
  if (header) {
    const updateOffset = () => contentRoot.value?.style.setProperty('--article-anchor-offset', `${header.getBoundingClientRect().height + 20}px`)
    updateOffset()
    headerObserver = new ResizeObserver(updateOffset)
    headerObserver.observe(header)
  }
})
watch(() => props.html, async () => { cleanup(); await nextTick(); enhance() }, { flush: 'pre' })
onBeforeUnmount(() => { cleanup(); headerObserver?.disconnect() })
</script>

<template>
  <div ref="contentRoot" class="article-content flex min-w-0 flex-col gap-5">
    <template v-if="headings.length">
      <details ref="inlineToc" class="article-toc-inline rounded-xl border border-[var(--border-default)] bg-[var(--surface-panel)]">
        <summary class="flex min-h-11 cursor-pointer list-none items-center justify-between gap-3 px-3.5 py-2 text-xs font-medium text-[var(--text-muted)] select-none">
          <span>文章目录 · {{ headings.length }} 节</span>
          <span class="article-toc-chevron text-[11px]" aria-hidden="true">▾</span>
        </summary>
        <nav aria-label="移动端文章目录" class="border-t border-[var(--border-default)] px-3.5 py-2.5">
          <ol class="space-y-1 text-sm">
            <li v-for="heading in headings" :key="heading.id" :class="heading.level === 3 ? 'pl-3' : ''">
              <a
                :href="`#${heading.id}`"
                class="article-toc-link block break-words rounded-md px-2 py-1.5"
                :class="{ 'is-active': activeHeadingId === heading.id }"
                :aria-current="activeHeadingId === heading.id ? 'location' : undefined"
                @click="selectHeading(heading.id)"
              >{{ heading.text }}</a>
            </li>
          </ol>
        </nav>
      </details>
      <nav aria-label="文章目录" class="article-toc-docked rounded-xl border border-[var(--border-default)] bg-[var(--surface-panel)] p-3.5 shadow-xs">
        <p class="px-2 text-xs font-semibold tracking-wide text-[var(--text-muted)]">本文目录</p>
        <ol class="mt-2.5 space-y-1 text-[13px] leading-snug">
          <li v-for="heading in headings" :key="heading.id" :class="heading.level === 3 ? 'pl-2.5' : ''">
            <a
              :href="`#${heading.id}`"
              class="article-toc-link block break-words border-l-2 border-transparent px-2.5 py-1 transition-colors"
              :class="{ 'is-active': activeHeadingId === heading.id }"
              :aria-current="activeHeadingId === heading.id ? 'location' : undefined"
              @click="selectHeading(heading.id)"
            >{{ heading.text }}</a>
          </li>
        </ol>
      </nav>
    </template>
    <!-- eslint-disable-next-line vue/no-v-html -- trusted backend-rendered HTML, preserving existing heading IDs -->
    <div ref="body" class="markdown-body min-w-0 space-y-4" v-html="renderedHtml" />
    <ArticleLightbox v-if="preview" :src="preview.src" :alt="preview.alt" @close="preview = null" />
  </div>
</template>

<style>
/* Native hash navigation retains URL/history and honors heading scroll margins. */
html:has(.article-content) { scroll-behavior: smooth; }
@media (prefers-reduced-motion: reduce) {
  html:has(.article-content) { scroll-behavior: auto !important; }
}
.article-toc-docked a, .article-toc-inline a { -webkit-tap-highlight-color: transparent; }
.article-toc-inline > summary::-webkit-details-marker { display: none; }
.article-toc-inline[open] .article-toc-chevron { transform: rotate(180deg); }
.article-toc-link { color: var(--text-muted); text-decoration: none; }
.article-toc-link:hover { color: var(--text-primary); background: var(--surface-hover); }
.article-toc-link.is-active {
  color: var(--accent);
  font-weight: 600;
  border-left-color: var(--accent);
  background: color-mix(in srgb, var(--surface-accent) 55%, transparent);
}

.article-toc-docked { display: none; }
/* A 720px reading column leaves comfortable margin for a 200px sticky directory from 1280px up. */
@media (min-width: 1280px) {
  .article-toc-inline { display: none; }
  .article-content .article-toc-docked {
    display: block;
    position: fixed;
    top: var(--article-anchor-offset, 6rem);
    right: max(1.25rem, calc((100vw - 720px) / 2 - 224px));
    width: 200px;
    max-height: calc(100dvh - var(--article-anchor-offset, 6rem) - 2rem);
    overflow-y: auto;
  }
}

.article-content .markdown-body h2, .article-content .markdown-body h3 { scroll-margin-top: var(--article-anchor-offset, 14rem); }
.markdown-body .code-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 1rem; padding: 0.25rem 0.75rem; margin-bottom: -1px; border: 1px solid var(--border-default); border-radius: 0.625rem 0.625rem 0 0; background: var(--surface-code-header); color: var(--text-muted); font-size: 0.75rem; font-weight: 500; }
.markdown-body .code-toolbar > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.markdown-body .code-copy { flex-shrink: 0; min-height: 44px; padding: 0.5rem; color: var(--accent); cursor: pointer; }
.markdown-body .code-copy:disabled { opacity: 0.6; cursor: wait; }
.markdown-body .code-toolbar + pre { margin-top: 0; border-top-left-radius: 0; border-top-right-radius: 0; }
.markdown-body .image-preview-trigger { display: block; max-width: 100%; cursor: zoom-in; border-radius: var(--radius-control); }
</style>
