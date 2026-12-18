declare module '#app' {
  interface NuxtApp {
    $siteAnalytics: { toggle: () => void, privacy: boolean, search: (topic: ReturnType<typeof topicBucket>) => void }
  }
}

export default defineNuxtPlugin((nuxtApp) => {
  const enabled = String(useRuntimeConfig().public.analyticsEnabled) === 'true'
  const router = useRouter()
  const error = useError()
  const disabled = useState('analytics-off', () => true)
  const storageFailed = useState('analytics-storage-failed', () => false)
  const offKey = 'makerhao:analytics:off'
  const idKey = 'makerhao:analytics:daily'
  const privacy = navigator.doNotTrack === '1' || (navigator as Navigator & { globalPrivacyControl?: boolean }).globalPrivacyControl === true
  let previous = ''
  function send(event: 'click' | 'view' | 'search', target: string, source = 'internal') {
    if (!enabled || privacy || disabled.value || error.value || !pageBucket(router.currentRoute.value.path)) return
    try {
      if (localStorage.getItem(offKey) === '1') return
      const day = visitorDay(Date.now())
      const [date, id] = (localStorage.getItem(idKey) || '').split(':')
      const visitor = day === date && id && /^[0-9a-f]{32}$/.test(id) ? id : crypto.randomUUID().replaceAll('-', '')
      if (visitor !== id) localStorage.setItem(idKey, day + ':' + visitor)
      void fetch('/api/v1/analytics/events', {
        method: 'POST', credentials: 'omit', referrerPolicy: 'no-referrer', keepalive: true,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ event, target, source, visitor }),
      }).catch(() => {})
    }
    catch { /* Storage and measurement are optional. */ }
  }
  function view() {
    const { path, query } = router.currentRoute.value
    if (previous === path) return
    const source = previous ? 'internal' : sourceBucket(String(query.utm_source || ''), document.referrer, location.origin)
    previous = path
    const target = pageBucket(path)
    if (target) send('view', target, source)
  }
  function click(event: MouseEvent) {
    const a = event.target instanceof Element && event.target.closest('a')
    if (!a || a.origin === location.origin || !['http:', 'https:', 'mailto:'].includes(a.protocol)) return
    const target = a.dataset.action === 'demo' ? 'demo' : a.dataset.action === 'live' ? 'live'
      : a.protocol === 'mailto:' ? 'mail' : a.hostname === 'github.com' ? 'github' : a.closest('.social-links') ? 'social' : 'other'
    send('click', target)
  }
  function toggle() {
    if (!enabled || privacy) return
    const off = storageFailed.value || !disabled.value
    disabled.value = true
    try {
      if (off) {
        // If the quota is full, remove the longer visitor ID and retry the flag.
        try { localStorage.setItem(offKey, '1') }
        catch {
          localStorage.removeItem(idKey)
          localStorage.setItem(offKey, '1')
        }
        localStorage.removeItem(idKey)
      }
      else localStorage.setItem(offKey, '0')
      disabled.value = off
      storageFailed.value = false
    }
    catch {
      storageFailed.value = true
    }
  }
  if (enabled && !privacy) {
    nuxtApp.hook('app:mounted', () => {
      try { disabled.value = localStorage.getItem(offKey) === '1' }
      catch { storageFailed.value = true; return }
      view()
      nuxtApp.hook('page:finish', view)
      document.addEventListener('click', click, true)
    })
  }
  return { provide: {
    siteAnalytics: { toggle, privacy, search: (topic: ReturnType<typeof topicBucket>) => send('search', topic) },
  } }
})
