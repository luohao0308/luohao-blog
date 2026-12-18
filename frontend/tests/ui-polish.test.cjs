const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { test } = require('node:test')
const ts = require('typescript')

function loadModule(relPath, mocks = {}) {
  const fullPath = path.resolve(__dirname, '..', relPath)
  const source = readFileSync(fullPath, 'utf8')
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText
  const exports = {}
  vm.runInNewContext(compiled, {
    exports,
    document: mocks.document,
    require: (specifier) => {
      if (specifier.startsWith('~/')) {
        return loadModule(`app/${specifier.slice(2)}.ts`, mocks)
      }
      throw new Error(`Unexpected import: ${specifier}`)
    },
  })
  return exports
}

function createRecordingContext() {
  const fills = []
  const strokes = []
  const gradient = () => ({ addColorStop() {} })
  let fillStyle = ''
  let strokeStyle = ''
  const ctx = new Proxy({}, {
    get(_, prop) {
      if (prop === 'fillStyle') return fillStyle
      if (prop === 'strokeStyle') return strokeStyle
      if (prop === 'fill') return () => { if (typeof fillStyle === 'string') fills.push(fillStyle) }
      if (prop === 'stroke') return () => { if (typeof strokeStyle === 'string') strokes.push(strokeStyle) }
      if (prop === 'createLinearGradient' || prop === 'createRadialGradient') return gradient
      return (...args) => {
        for (const arg of args) {
          if (typeof arg === 'number') assert.ok(Number.isFinite(arg), `non-finite ${String(prop)} arg: ${arg}`)
        }
      }
    },
    set(_, prop, value) {
      if (prop === 'fillStyle') fillStyle = value
      if (prop === 'strokeStyle') strokeStyle = value
      return true
    },
  })
  return { ctx, fills, strokes }
}

test('business city renders distinct light and dark palettes and auto-detects html.dark', () => {
  const lightEnv = loadModule('app/utils/backgroundLabCityVariants.ts', {
    document: { documentElement: { classList: { contains: () => false } } },
  })
  const darkEnv = loadModule('app/utils/backgroundLabCityVariants.ts', {
    document: { documentElement: { classList: { contains: cls => cls === 'dark' } } },
  })
  const lightCanvas = createRecordingContext()
  const darkCanvas = createRecordingContext()
  lightEnv.paintBusinessCity(lightCanvas.ctx, 440, 338, 1.5, { x: 0, y: 0, strength: 0 }, undefined, { aircraft: false, layout: 'hero' })
  darkEnv.paintBusinessCity(darkCanvas.ctx, 440, 338, 1.5, { x: 0, y: 0, strength: 0 }, undefined, { aircraft: false, layout: 'hero' })

  assert.ok(lightCanvas.fills.includes('#d6dfcd'), 'light city uses daytime ground slab')
  assert.ok(darkCanvas.fills.includes('#1c2b45'), 'dark city uses twilight slate ground slab')
  assert.ok(darkCanvas.fills.includes('#fcd34d'), 'dark city lights up warm building windows')
  assert.ok(!darkCanvas.fills.includes('#d6dfcd'), 'dark city omits daytime beige slab')
})

test('aircraft follows the production cruise heights on desktop and mobile', () => {
  const { cityAircraftFlight } = loadModule('app/utils/backgroundLabAircraft.ts')
  for (const [width, height, outgoing, returning] of [
    [1440, 700, .19, .285],
    [1440, 900, .19, .285],
    [390, 844, .585, .62],
  ]) {
    for (const [time, direction, altitude] of [[0, 1, outgoing], [38, -1, returning]]) {
      const pose = cityAircraftFlight(width, height, time)
      assert.equal(pose.direction, direction)
      assert.ok(Math.abs(pose.y - height * altitude - Math.sin(time * .14) * 3) < .001)
    }
  }
})

test('UI polish contracts: crisp about reveal, inline mobile TOC, 720px reading column, and clean series SVGs', () => {
  const aboutReveal = readFileSync(path.resolve(__dirname, '../app/components/AboutScrollReveal.vue'), 'utf8')
  assert.doesNotMatch(aboutReveal, /blur\(\d+px\)/, 'about reveal never blurs readable text')

  const articleContent = readFileSync(path.resolve(__dirname, '../app/components/ArticleContent.vue'), 'utf8')
  assert.match(articleContent, /article-toc-inline/)
  assert.match(articleContent, /activeHeadingId/)
  assert.match(articleContent, /var\(--surface-code-header\)/)
  assert.doesNotMatch(articleContent, /article-toc-toggle/, 'mobile fixed bottom-left TOC pill removed')

  const aboutWechat = readFileSync(path.resolve(__dirname, '../app/components/AboutWechatContact.vue'), 'utf8')
  assert.doesNotMatch(aboutWechat, /about-wechat-toggle/, 'mobile fixed WeChat button removed')

  const postDetail = readFileSync(path.resolve(__dirname, '../app/pages/posts/[slug].vue'), 'utf8')
  assert.match(postDetail, /max-w-\[720px\]/)
  assert.doesNotMatch(postDetail, /#3c5d85/)

  const cardsCss = readFileSync(path.resolve(__dirname, '../app/assets/css/content-cards.css'), 'utf8')
  assert.match(cardsCss, /\.media-feed\s*\{\s*display:\s*grid;\s*grid-template-columns:\s*minmax\(0,\s*1fr\)/)
  assert.match(cardsCss, /\.media-feed\.projects-feed\s*\{\s*grid-template-columns:\s*repeat\(3,\s*minmax\(0,\s*1fr\)\)/)

  for (const slug of ['blog-engineering', 'ai-delivery']) {
    const svg = readFileSync(path.resolve(__dirname, `../public/images/series/${slug}.svg`), 'utf8')
    assert.match(svg, /viewBox="0 0 528 298"/)
    assert.doesNotMatch(svg, /72\.8288|79\.1227/, `${slug}.svg omits duplicate giant title path`)
  }
})
