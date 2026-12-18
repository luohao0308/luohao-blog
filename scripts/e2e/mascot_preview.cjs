// Opt-in check for a local preview with its existing same-origin sprite configured.
const assert = require('node:assert/strict')
const { chromium } = require('playwright')

async function main() {
  const url = new URL(process.env.BLOG_E2E_BASE_URL || 'http://127.0.0.1:14965')
  assert.ok(['127.0.0.1', 'localhost'].includes(url.hostname) && url.protocol === 'http:')
  const browser = await chromium.launch({ executablePath: process.env.BLOG_E2E_CHROMIUM || undefined })
  try {
    for (const width of [1440, 390]) {
      const page = await browser.newPage({ viewport: { width, height: width === 390 ? 844 : 900 }, reducedMotion: 'no-preference' })
      await page.route('**/*', route => {
        const request = route.request()
        return request.method() === 'GET' && new URL(request.url()).origin === url.origin ? route.continue() : route.abort()
      })
      await page.goto(url.origin, { waitUntil: 'domcontentloaded' })
      const pet = page.locator('.floating-chat-trigger.has-mascot canvas')
      await pet.waitFor({ timeout: 15000 })
      const box = await pet.boundingBox()
      assert.equal(Math.round(box.width), width === 390 ? 64 : 80)
      const initial = await pet.evaluate(canvas => canvas.toDataURL())
      await page.waitForFunction(frame => document.querySelector('.floating-chat-trigger canvas')?.toDataURL() !== frame, initial, { timeout: 10000 })
      await page.getByRole('button', { name: '打开小乌' }).click()
      await page.getByRole('dialog').waitFor()
      await page.close()
    }
    console.log('PASS: desktop and mobile mascot visible, animated, opens chat')
  } finally {
    await browser.close()
  }
}
main().catch(error => { console.error(error); process.exitCode = 1 })
