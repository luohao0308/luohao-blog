// Local built Nuxt + read-only SSR fixture. Admin mutations stay in this process.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { createServer } = require('node:net')
const { once } = require('node:events')
const path = require('node:path')
const { chromium } = require('playwright')
const { startFixture, pixelPng } = require('./ui_fixture.cjs')

async function availablePort() {
  const server = createServer().listen(0, '127.0.0.1')
  await once(server, 'listening')
  const { port } = server.address()
  await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
  return port
}

const photo = '/v1/assets/media/' + 'a'.repeat(32) + '.png'
const date = '2026-12-16T04:00:00Z'
const button = (scope, name) => scope.getByRole('button', { name, exact: true })

async function editMoments(page, base, moments) {
  await page.route('**/api/v1/auth/refresh', route => route.fulfill({
    json: { access_token: 'fixture', expires_in: 900, user: { id: 'fixture', role: 1, display_name: '测试' } },
  }))
  await page.route('**/api/v1/admin/media/images', route => route.fulfill({ json: { url: photo } }))
  let failNextWrite = true
  await page.route('**/api/v1/admin/moments**', route => {
    const req = route.request()
    const url = new URL(req.url())
    if (req.headers().authorization !== 'Bearer fixture') return route.fulfill({ status: 403 })
    if (req.method() === 'GET' && url.pathname.endsWith('/list')) {
      const offset = Number(url.searchParams.get('page_token') || 0)
      const end = offset + Number(url.searchParams.get('page_size'))
      return route.fulfill({ json: { moments: moments.slice(offset, end), next_page_token: end < moments.length ? String(end) : '' } })
    }
    if (failNextWrite) {
      failNextWrite = false
      return route.fulfill({ status: 503, json: {} })
    }
    let item
    if (req.method() === 'POST' && url.pathname.endsWith('/moments')) {
      item = { id: 'new', created_at: date }
      moments.unshift(item)
    } else if (req.method() === 'PUT') {
      item = moments.find(m => url.pathname.endsWith('/' + m.id))
    }
    if (!item) return route.fulfill({ status: 404 })
    if (req.method() === 'PUT') assert.equal(req.postDataJSON().etag, item.etag)
    Object.assign(item, req.postDataJSON(), { updated_at: date, etag: (item.etag || 'version') + '-' })
    item.published_at = item.published ? date : ''
    return route.fulfill({ json: item })
  })
  await page.goto(base + '/admin/moments')
  const rows = page.locator('[data-moment-row]')
  await rows.first().waitFor()
  const content = page.getByTestId('moment-content')
  await content.fill('尚未公开的测试动态')
  await page.getByTestId('moment-images').setInputFiles({ name: 'photo.png', mimeType: 'image/png', buffer: pixelPng })
  await page.getByAltText('图片 1').waitFor()
  await page.getByTestId('moment-url').fill('https://example.org/demo')
  await page.getByTestId('moment-article').selectOption('fixture-article')
  await page.getByTestId('moment-project').selectOption('fixture-project')
  await button(page, '保存草稿').click()
  await page.getByText(/已保留输入/).waitFor()
  assert.equal(await content.inputValue(), '尚未公开的测试动态')
  assert.equal(moments.length, 11)
  await button(page, '保存草稿').click()
  const first = rows.filter({ hasText: '尚未公开的测试动态' })
  await first.waitFor()
  assert.equal(moments[0].published, false)
  assert.deepEqual(moments[0].images, [photo])
  for (const url of ['/', '/moments']) {
    const response = await fetch(base + url)
    assert.ok(response.ok)
    assert.doesNotMatch(await response.text(), /尚未公开的测试动态/)
  }
  await button(page, '下一页').click()
  await rows.filter({ hasText: '旧动态 11' }).waitFor()
  assert.equal(await rows.count(), 2)
  await button(page, '上一页').click()
  await button(first, '发布').click()
  await button(first, '下架').waitFor()
  assert.equal(moments[0].published, true)
  await button(first, '编辑').click()
  await content.fill('更新后的公开动态')
  await button(page, '保存修改').click()
  await rows.filter({ hasText: '更新后的公开动态' }).waitFor()
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
}

async function main() {
  const port = await availablePort()
  const base = 'http://127.0.0.1:' + port
  const moments = Array.from({ length: 11 }, (_, i) => ({
    id: String(i + 1), content: '旧动态 ' + (i + 1), images: [], published: true,
    created_at: date, updated_at: date, published_at: date,
  }))
  const fixture = await startFixture({ port: 0, moments, projects: [
    { name: '示例作品', slug: 'fixture-project', published: true, stack: [], kind: 'experiment', stage: 'active', demo_url: 'https://example.org/video', description: '说明' },
    { name: '旧作品', slug: 'dev-workflow', published: true, stack: [], description: '旧版', demo_url: 'https://example.org/video' },
    { name: '未公开作品', slug: 'private-video', published: false, stack: [], description: '未发布', demo_url: 'https://example.org/private' },
  ] })
  const frontend = spawn(process.execPath, ['.output/server/index.mjs'], {
    cwd: path.resolve(__dirname, '../../frontend'),
    env: { ...process.env, NITRO_HOST: '127.0.0.1', NITRO_PORT: String(port), NUXT_BACKEND_BASE: 'http://127.0.0.1:' + fixture.port },
    stdio: 'inherit',
  })
  let browser
  try {
    for (let attempt = 0; ; attempt++) {
      if (frontend.exitCode !== null || attempt === 80) throw new Error('Built frontend did not start')
      const response = await fetch(base + '/health').catch(() => null)
      if (response?.ok) break
      await new Promise(resolve => setTimeout(resolve, 250))
    }
    browser = await chromium.launch({ executablePath: process.env.BLOG_E2E_CHROMIUM || undefined })
    const errors = []
    const pageFor = async width => {
      const page = await browser.newPage({ reducedMotion: 'reduce', viewport: { width, height: 844 } })
      page.on('pageerror', e => errors.push(e.message))
      await page.route('**/api' + photo, route => route.fulfill({ contentType: 'image/png', body: pixelPng }))
      return page
    }
    const admin = await pageFor(390)
    await editMoments(admin, base, moments)
    for (const width of [1440, 390]) {
      const page = await pageFor(width)
      for (const url of ['/', '/moments']) {
        const response = await page.goto(base + url, { waitUntil: 'networkidle' })
        assert.ok(response.ok())
        assert.match(await response.text(), /更新后的公开动态/)
        const entries = page.locator('[data-moment-id]')
        assert.equal(await entries.count(), url === '/' ? 3 : 10)
        const entry = entries.first()
        assert.equal(await entry.getAttribute('data-moment-id'), 'new')
        assert.deepEqual(await entry.locator('a').evaluateAll(nodes => nodes.map(node => node.getAttribute('href'))),
          ['/posts/fixture-article', '/projects/fixture-project', 'https://example.org/demo'])
        assert.equal(await entry.locator('img').getAttribute('src'), '/api' + photo)
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      }
      await button(page, '加载更多').click()
      await page.locator('[data-moment-id="11"]').waitFor()
      assert.equal(await page.locator('[data-moment-id]').count(), 12)
      assert.equal(await button(page, '加载更多').count(), 0)
      await page.goto(base + '/projects', { waitUntil: 'networkidle' })
      assert.equal(await page.locator('[data-project-card]').count(), 2)
      await page.locator('main a[href="/videos"]').click()
      await page.waitForURL('**/videos')
      await page.locator('main [data-action="demo"]').first().waitFor()
      assert.equal(await page.locator('main [data-action="demo"]').count(), 1)
      assert.equal(await page.locator('main [data-action="demo"]').getAttribute('href'), 'https://example.org/video')
      assert.ok(await page.locator('main a[href="/projects/fixture-project"]').count())
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      await page.goto(base + '/projects', { waitUntil: 'networkidle' })
      await page.getByRole('button', { name: '技术实验', exact: true }).click()
      assert.equal(await page.locator('[data-project-card]').count(), 1)
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      await page.goto(base + '/projects/fixture-project', { waitUntil: 'networkidle' })
      assert.equal(await page.getByRole('link', { name: /观看演示/ }).getAttribute('href'), 'https://example.org/video')
      assert.match(await page.getByRole('region', { name: '项目动态' }).innerText(), /更新后的公开动态/)
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      await page.close()
    }
    const row = admin.locator('[data-moment-row]').filter({ hasText: '更新后的公开动态' })
    await button(row, '下架').click()
    await button(row, '发布').waitFor()
    assert.equal(moments[0].published, false)
    for (const url of ['/', '/moments']) {
      const response = await fetch(base + url)
      assert.ok(response.ok)
      assert.doesNotMatch(await response.text(), /更新后的公开动态/)
    }
    assert.deepEqual(errors, [])
    console.log('PASS: moment draft retention, media, public links, pagination, publish/edit/unpublish and responsive SSR')
  } finally {
    try { await browser?.close() }
    finally { frontend.kill(); await fixture.close() }
  }
}

main().catch(error => { console.error(error); process.exitCode = 1 })
