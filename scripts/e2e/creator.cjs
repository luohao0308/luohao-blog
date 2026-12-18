const assert = require('node:assert/strict')
module.exports = async function checkCreator(browser, base) {
  const page = await browser.newPage({
    viewport: { width: 1280, height: 900 },
    reducedMotion: 'reduce',
  })
  page.setDefaultTimeout(9000)
  let owner = 'one'
  let calls = 0
  await page.route('**/api/v1/auth/refresh', (r) =>
    r.fulfill({
      json: {
        access_token: 'fixture',
        expires_in: 900,
        user: { id: owner, role: 1, display_name: '测试作者' },
      },
    }),
  )
  await page.route('**/api/v1/admin/creator/draft', (r) => {
    assert.deepEqual(Object.keys(r.request().postDataJSON()).sort(), [
      'notes',
      'platform',
      'title',
    ])
    calls++
    return calls === 1
      ? r.fulfill({ status: 503, json: {} })
      : r.fulfill({ json: { draft: '示例分镜' } })
  })
  const button = (name) => page.getByRole('button', { name, exact: true })
  await page.goto(base + '/admin/creator', { waitUntil: 'networkidle' })
  await button('＋ 新选题').click()
  await page.getByLabel('标题', { exact: true }).fill('双窗口编辑')
  await page.getByLabel('素材与事实', { exact: true }).fill('版本检查')
  const script = page.getByLabel('脚本、分镜与发布文案')
  await script.fill('我的初稿')
  await page.getByLabel('进度').selectOption('创作中')
  await button('生成 AI 草稿').click()
  await page.getByText(/未能生成草稿/).waitFor()
  assert.equal(await script.inputValue(), '我的初稿')
  await button('生成 AI 草稿').click()
  // Hold the write lock until navigation destroys this document. A refresh
  // must not silently discard edits that are queued behind it.
  await page.evaluate(() => new Promise(resolve => {
    void navigator.locks.request('makerhao:creator:one', () => {
      resolve()
      return new Promise(() => {})
    })
  }))
  await button('追加到原稿').click()
  await page.reload({ waitUntil: 'networkidle' })
  assert.equal(await script.inputValue(), '我的初稿\n\n示例分镜')
  await page.waitForFunction(() => {
    const saved = JSON.parse(localStorage.getItem('makerhao:creator:one') || '[]')
    return saved[0]?.script === '我的初稿\n\n示例分镜' && !sessionStorage.getItem('makerhao:creator:one:pending')
  })
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    button('导出备份').click(),
  ])
  // Another tab has saved a different draft. Keep both versions across reloads.
  await page.evaluate(() => {
    const key = 'makerhao:creator:one'
    const draft = localStorage.getItem(key)
    const newer = JSON.parse(draft)
    newer[0].script = '另一个窗口'
    localStorage.setItem(key, JSON.stringify(newer))
    sessionStorage.setItem(key + ':pending', JSON.stringify({ base: '[]', draft }))
  })
  for (let reload = 0; reload < 2; reload++) {
    await page.reload({ waitUntil: 'networkidle' })
    assert.equal(await script.inputValue(), '我的初稿\n\n示例分镜')
    assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('makerhao:creator:one'))[0].script), '另一个窗口')
  }
  page.once('dialog', dialog => dialog.accept())
  await button('放弃本页草稿并读取最新记录').click()
  assert.equal(await script.inputValue(), '另一个窗口')
  owner = 'two'
  await page.reload({ waitUntil: 'networkidle' })
  assert.equal(await script.count(), 0)
  await page.locator('input[type=file]').setInputFiles(await download.path())
  await script.waitFor()
  assert.equal(await page.getByLabel('进度').inputValue(), '创作中')
  assert.equal(calls, 2)
  const backup = JSON.parse(require('node:fs').readFileSync(await download.path(), 'utf8'))
  backup[0].review = '文'.repeat(1700000)
  page.once('dialog', dialog => dialog.accept())
  await page.locator('input[type=file]').setInputFiles({
    name: 'large.json', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(backup)),
  })
  await page.waitForFunction(() => [...document.querySelectorAll('textarea')].some(t => t.value.length === 1700000))
  if (process.env.MAKERHAO_SHOTS)
    await page.screenshot({
      path: process.env.MAKERHAO_SHOTS + '/creator.png',
      fullPage: true,
    })
  for (const width of [390, 1280]) {
    await page.setViewportSize({ width, height: 900 })
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    )
    await page.goto(base + '/lab', { waitUntil: 'networkidle' })
    await button('保存 A').click()
    await button('保存 B').click()
    await page.getByText(/版本冲突。/).waitFor()
    const db = page.getByRole('region', { name: '模拟数据库' })
    assert.match(await db.innerText(), /请求重试/)
    if (process.env.MAKERHAO_SHOTS)
      await page.screenshot({
        path: process.env.MAKERHAO_SHOTS + '/lab-' + width + '.png',
        fullPage: true,
      })
    await page.getByRole('checkbox').uncheck()
    await button('保存 A').click()
    await button('保存 B').click()
    assert.doesNotMatch(await db.innerText(), /请求重试/)
    assert.ok(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    )
  }
  await page.close()
  console.log(
    'PASS: creator drafts, AI failure and append, backup, owner isolation, lab',
  )
}
