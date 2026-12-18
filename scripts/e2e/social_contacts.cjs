const assert = require('node:assert/strict')
const { pixelPng } = require('./ui_fixture.cjs')

module.exports = async function checkSocialContacts(browser, base, about, slug) {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, reducedMotion: 'reduce' })
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  const qr = '/v1/assets/media/' + 'a'.repeat(32) + '.png'
  const profile = { etag: 'first', name: '罗浩', headline: '', profile_image: '', intro: '', current_focus: '', skills: [], timeline: [], representative_links: [],
    contacts: [{ label: '示例', text: '公开主页', href: 'https://example.org/' }, { label: '未公开', text: '隐藏', href: 'https://example.org/hidden', hidden: true }] }
  await page.route('**/api/v1/auth/refresh', route => route.fulfill({ json: { access_token: 'fixture', expires_in: 900, user: { id: 'fixture', role: 1, display_name: '测试' } } }))
  await page.route('**/api/v1/admin/about*', route => {
    if (route.request().method() === 'PUT') {
      assert.equal(new URL(route.request().url()).searchParams.get('replace_contacts'), 'true')
      assert.equal(route.request().postDataJSON().etag, profile.etag)
      Object.assign(profile, route.request().postDataJSON(), { etag: 'second' })
      Object.assign(about, profile, { contacts: profile.contacts.filter(c => !c.hidden) })
    }
    return route.fulfill({ json: profile })
  })
  await page.route('**/api/v1/admin/media/images', route => route.fulfill({ json: { url: qr } }))
  await page.route('**/api' + qr, route => route.fulfill({ contentType: 'image/png', body: pixelPng }))
  await page.goto(base + '/admin/about')
  const rows = page.locator('[data-social-row]')
  await page.getByText('新增联系方式', { exact: true }).click()
  const added = rows.nth(2)
  assert.equal(await added.getByRole('checkbox').isChecked(), false)
  await added.getByPlaceholder('平台名称').fill('视频平台')
  await added.getByPlaceholder('显示文字').fill('示例账号')
  await added.locator('input[type=file]').setInputFiles({ name: 'qr.png', mimeType: 'image/png', buffer: pixelPng })
  await added.getByAltText('二维码预览').waitFor()
  await added.getByRole('checkbox').check()
  await added.getByText('上移').click()
  await rows.nth(1).getByText('上移').click()
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await page.getByText('关于页已保存').waitFor()
  await page.reload()
  assert.equal(await rows.first().getByPlaceholder('平台名称').inputValue(), '视频平台')
  assert.equal(await rows.last().getByRole('checkbox').isChecked(), false)
  assert.equal(profile.contacts[0].qr_code, qr)
  for (const [path, label] of [['/', '作者联系方式'], ['/about', '联系罗浩'], ['/posts/' + slug, '关注罗浩']]) {
    const res = await page.goto(base + path, { waitUntil: 'networkidle' })
    assert.ok(!(await res.text()).includes('example.org/hidden'))
    for (const name of [label, '页脚导航']) {
      const nav = page.getByRole('navigation', { name, exact: true })
      assert.equal(await nav.locator('.social-item').count(), 2)
      await nav.locator('.social-item').first().locator('summary').click()
      await nav.getByAltText('视频平台二维码').waitFor()
      assert.equal(await nav.locator('a').getAttribute('href'), 'https://example.org/')
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    }
  }
  assert.deepEqual(errors, [])
  await page.close()
  console.log('PASS: social editing, QR upload, order, visibility, four public placements')
}
