// Built Nuxt only. All browser traffic stays on loopback and events are mocked.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createServer } = require('node:net')
const path = require('node:path')
const { chromium } = require('playwright')
const { startFixture } = require('./ui_fixture.cjs')

async function withFrontend(backend, enabled, run) {
  const server = createServer().listen(0, '127.0.0.1')
  await once(server, 'listening')
  const { port } = server.address()
  await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
  const base = 'http://127.0.0.1:' + port
  const env = { ...process.env, NITRO_HOST: '127.0.0.1', NITRO_PORT: String(port), NUXT_BACKEND_BASE: backend }
  if (enabled) env.NUXT_PUBLIC_ANALYTICS_ENABLED = 'true'
  else delete env.NUXT_PUBLIC_ANALYTICS_ENABLED
  const child = spawn(process.execPath, ['.output/server/index.mjs'], {
    cwd: path.resolve(__dirname, '../../frontend'), env, stdio: 'inherit',
  })
  try {
    for (let i = 0; ; i++) {
      if (child.exitCode !== null || i === 80) throw new Error('Built frontend did not start')
      if ((await fetch(base + '/health', { redirect: 'error' }).catch(() => null))?.ok) break
      await new Promise(resolve => setTimeout(resolve, 250))
    }
    await run(base)
  } finally {
    child.kill()
  }
}

async function scenario(browser, base, mode) {
  const ctx = await browser.newContext({ reducedMotion: 'reduce', serviceWorkers: 'block' })
  const events = []
  const errors = []
  const endpoint = base + '/api/v1/analytics/events'
  await ctx.route('**/*', route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin !== base) return route.abort()
    if (url.pathname === '/api/v1/analytics/events') {
      const headers = request.headers()
      if (request.method() !== 'POST' || url.href !== endpoint || headers.referer || headers.cookie)
        errors.push('unexpected method, query, referrer or cookie on event request')
      events.push(request.postDataJSON())
      return route.fulfill({ status: 204 })
    }
    return route.continue()
  })
  await ctx.addInitScript(mode => {
    if (mode === 'dnt') Object.defineProperty(navigator, 'doNotTrack', { value: '1' })
    if (mode === 'gpc') Object.defineProperty(navigator, 'globalPrivacyControl', { value: true })
    if (mode === 'off') localStorage.setItem('makerhao:analytics:off', '1')
    // Exercise the real click handler without opening an external tab.
    document.addEventListener('click', event => {
      if (event.target.closest('a')?.hostname === 'github.com') event.preventDefault()
    })
  }, mode)
  const page = await ctx.newPage()
  page.on('pageerror', error => errors.push(error.message))
  page.setDefaultTimeout(10000)
  const visit = async path => {
    const response = await page.goto(base + path, { waitUntil: 'networkidle' })
    assert.ok(response.ok())
    await page.waitForFunction(() => document.querySelector('#__nuxt')?.__vue_app__?.config.globalProperties.$nuxt?.isHydrating === false)
  }
  const clickGithub = () => page.getByRole('navigation', { name: '页脚导航' }).getByRole('link', { name: 'GitHub' }).click()
  const visitorId = () => page.evaluate(() => localStorage.getItem('makerhao:analytics:daily'))
  try {
    await visit(mode === 'admin' ? '/admin/login' : '/?utm_source=bilibili')
    if (mode === 'quota' || mode === 'blocked') {
      assert.equal(events.length, 1)
      assert.ok(await visitorId())
      await page.evaluate(blocked => {
        const original = Storage.prototype.setItem
        Storage.prototype.setItem = function (key, value) {
          if (key === 'makerhao:analytics:off' && (blocked || this.getItem('makerhao:analytics:daily')))
            throw new DOMException('No space', 'QuotaExceededError')
          return original.call(this, key, value)
        }
      }, mode === 'blocked')
      await page.getByText('访问统计设置', { exact: true }).click()
      await page.getByRole('button', { name: '在此浏览器停用统计' }).click()
      assert.equal(await visitorId(), null)
      if (mode === 'blocked') {
        await page.getByText(/刷新后可能重新启用/).waitFor()
        await clickGithub()
        assert.equal(events.length, 1)
      } else {
        assert.equal(await page.evaluate(() => localStorage.getItem('makerhao:analytics:off')), '1')
        await visit('/')
        assert.equal(events.length, 1)
      }
    } else if (mode !== 'enabled') {
      if (mode !== 'admin') await clickGithub()
      await page.waitForLoadState('networkidle')
      assert.deepEqual(events, [], mode)
      assert.equal(await visitorId(), null, mode)
    } else {
      assert.equal(events.length, 1)
      const { visitor } = events[0]
      assert.match(visitor, /^[0-9a-f]{32}$/)
      const expectEvent = (event, target, source = 'internal') => ({ event, target, source, visitor })
      const nextEvent = action => Promise.all([page.waitForResponse(endpoint), action()])
      await nextEvent(() => page.locator('header a[href="/posts"]:visible').click())
      await page.waitForURL(base + '/posts')
      await page.getByRole('button', { name: '搜索文章' }).click()
      await nextEvent(() => page.getByRole('searchbox', { name: '搜索文章' }).fill('agent PRIVATE_QUERY_SENTINEL'))
      await nextEvent(clickGithub)
      await page.waitForLoadState('networkidle')
      assert.deepEqual(events, [
        expectEvent('view', 'home', 'bilibili'), expectEvent('view', 'posts'),
        expectEvent('search', 'agent'), expectEvent('click', 'github'),
      ])
      await page.getByText('访问统计设置', { exact: true }).click()
      await page.getByRole('button', { name: '在此浏览器停用统计' }).click()
      assert.equal(await visitorId(), null)
      await visit('/')
      assert.equal(events.length, 4, 'opt-out must persist across reloads')
    }
    assert.deepEqual(errors, [], mode)
  } finally {
    await ctx.close()
  }
}

async function dashboard(browser, base) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 980 }, reducedMotion: 'reduce' })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.route('**/api/v1/auth/refresh', r => r.fulfill({ json: { access_token: 'fixture', expires_in: 900, user: { id: 'admin', role: 1, display_name: '演示账户' } } }))
  let mode = 'data'
  await page.route('**/api/v1/admin/analytics**', route => {
    if (mode === 'failed') return route.fulfill({ status: 503, json: {} })
    const size = Number(new URL(route.request().url()).searchParams.get('days'))
    const days = Array.from({ length: size }, (_, i) => ({
      date: new Date(Date.UTC(2026, 11, 17 - size + i)).toISOString().slice(0, 10),
      pv: String(15 + (i * 19) % 37), uv: String(5 + (i * 17) % 10), clicks: '2', searches: '1',
    }))
    return route.fulfill({ json: mode === 'data' ? {
      enabled: true, days,
      sources: [{ key: 'bilibili', count: '85' }, { key: 'direct', count: '46' }],
      pages: [{ key: 'home', count: '78' }, { key: 'post:blog-article-lifecycle', count: '41' }, { key: 'project:forge-harness', count: '12' }],
      targets: [{ key: 'github', count: '14' }], topics: [{ key: 'agent', count: '7' }],
    } : { enabled: mode !== 'disabled', days: [] } })
  })
  await page.goto(base + '/admin/analytics')
  const bars = page.locator('[data-analytics-chart] button')
  await bars.nth(6).waitFor()
  assert.equal(await page.locator('[data-analytics-ranking]').count(), 6)
  await bars.first().click()
  assert.equal(await bars.first().getAttribute('aria-pressed'), 'true')
  if (process.env.MAKERHAO_SHOTS) await page.screenshot({ path: process.env.MAKERHAO_SHOTS + '/report.png', fullPage: true })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByText('近 30 天').click()
  await bars.nth(29).waitFor()
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  for (const [key, text] of [['disabled','流量统计已关闭'],['empty','这段时间还没有访问记录'],['failed','重新加载']]) {
    mode = key
    await page.getByRole('button', { name: '刷新' }).click()
    await page.getByText(text, { exact: true }).waitFor()
  }
  mode = 'data'
  await page.getByRole('button', { name: '重新加载' }).click()
  await bars.nth(29).waitFor()
  assert.deepEqual(errors, [])
  await page.close()
}

async function main() {
  const fixture = await startFixture({ port: 0, about: { contacts: [
    { label: 'GitHub', href: 'https://github.com/fixture', text: '演示账户' },
  ] } })
  const backend = 'http://127.0.0.1:' + fixture.port
  let browser
  try {
    browser = await chromium.launch({ executablePath: process.env.BLOG_E2E_CHROMIUM || undefined })
    await withFrontend(backend, true, async base => {
      await dashboard(browser, base)
      for (const mode of ['enabled', 'admin', 'dnt', 'gpc', 'off', 'quota', 'blocked']) await scenario(browser, base, mode)
    })
    await withFrontend(backend, false, base => scenario(browser, base, 'default'))
    console.log('PASS: attribution, daily visitor, bucketed search, external click, admin exclusions and privacy controls')
  } finally {
    await browser?.close()
    await fixture.close()
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
