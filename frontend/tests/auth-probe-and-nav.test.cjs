const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { test } = require('node:test')
const ts = require('typescript')

function loadModule(relPath, globals = {}) {
  const source = readFileSync(path.resolve(__dirname, relPath), 'utf8').replaceAll('import.meta.server', 'false')
  const transpiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText
  const exports = {}
  const module = { exports }
  vm.runInNewContext(transpiled, { module, exports, require, URL, URLSearchParams, Headers, ...globals })
  return module.exports
}

test('BFF auth probe helper short-circuits anonymous probes with 204 and rewrites refresh cookie path', () => {
  const bff = loadModule('../app/utils/bffAuthProbe.ts')
  assert.equal(bff.hasRefreshCredential('', ''), false)
  assert.equal(bff.hasRefreshCredential('theme=dark; other=1', ''), false)
  assert.equal(bff.hasRefreshCredential('foo=1; refresh_token=opaque123; bar=2', ''), true)
  assert.equal(bff.hasRefreshCredential('', 'opaque-header'), true)

  const rewritten = bff.rewriteAuthSetCookie('refresh_token=abc; Path=/v1/auth; HttpOnly; SameSite=Lax')
  assert.equal(rewritten, 'refresh_token=abc; Path=/api/v1/auth; HttpOnly; SameSite=Lax')
})

test('BFF session probe preserves the shared cookie on rejected refresh', async () => {
  const responses = []
  const handler = loadModule('../server/api/[...path].ts', {
    require: () => loadModule('../app/utils/bffAuthProbe.ts'),
    defineEventHandler: callback => callback,
    useRuntimeConfig: () => ({ backendBase: 'http://unused.test' }),
    getHeader: (event, name) => event.requestHeaders[name],
    setResponseStatus: (event, status) => { event.status = status },
    appendResponseHeader: (event, name, value) => event.responseHeaders.append(name, value),
    setResponseHeader: (event, name, value) => event.responseHeaders.set(name, value),
    fetch: async () => {
      assert.ok(responses.length, 'a probe without credentials should skip the refresh request')
      return responses.shift()
    },
  }).default
  function event(cookie) {
    return {
      method: 'POST',
      path: '/api/v1/auth/refresh',
      requestHeaders: { 'x-auth-probe': '1', cookie },
      responseHeaders: new Headers(),
    }
  }

  const anonymous = event('theme=dark')
  assert.equal(await handler(anonymous), null)
  assert.equal(anonymous.status, 204)
  assert.equal(anonymous.responseHeaders.has('set-cookie'), false)

  responses.push(new Response('{}', {
    status: 200,
    headers: { 'set-cookie': 'refresh_token=replacement; Path=/v1/auth; HttpOnly' },
  }))
  const refreshed = event('refresh_token=previous')
  assert.equal(await handler(refreshed), '{}')
  assert.equal(refreshed.status, 200)
  assert.equal(refreshed.responseHeaders.get('set-cookie'), 'refresh_token=replacement; Path=/api/v1/auth; HttpOnly')

  responses.push(new Response(null, {
    status: 401,
    headers: { 'set-cookie': 'refresh_token=; Path=/v1/auth; Max-Age=0; HttpOnly' },
  }))
  const expired = event('refresh_token=previous')
  assert.equal(await handler(expired), null)
  assert.equal(expired.status, 204)
  assert.equal(expired.responseHeaders.has('set-cookie'), false)
})

test('public layout ensureSession({ probe: true }) sends X-Auth-Probe while mandatory auth gates omit it', async () => {
  const calls = []
  const state = { value: { id: 'stale', email: 'a@b.c', display_name: 'A', role: 1 } }
  const auth = loadModule('../app/composables/useAuth.ts', {
    useState: () => state,
    $fetch: async (url, opts) => {
      calls.push({ url, opts })
      if (opts.headers['X-Auth-Probe'] === '1') return undefined
      return { access_token: 'tok', token_type: 'Bearer', expires_in: 900, user: { id: 'admin', email: 'a@b.c', display_name: 'Admin', role: 1 } }
    },
  })
  const session = auth.useAuth()
  await session.ensureSession({ probe: true })
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/api/v1/auth/refresh')
  assert.equal(calls[0].opts.headers['X-Auth-Probe'], '1')
  assert.equal(state.value, null)

  await session.ensureSession()
  assert.equal(calls.length, 2)
  assert.equal(calls[1].opts.headers['X-Auth-Probe'], undefined)
  assert.equal(state.value?.id, 'admin')
})

test('computeArticleDetailNavigation extracts only lightweight adjacent and series links', () => {
  const nav = loadModule('../app/utils/articleNavigation.ts')
  const articles = [
    { slug: 'newest', title: '最新文章', status: 2, content_md: 'x'.repeat(5000) },
    { slug: 'ent-m2m-edge-case-study', title: 'Ent 案例', status: 2, content_md: 'y'.repeat(5000) },
    { slug: 'mysql-varchar-191-case-study', title: 'MySQL 案例', status: 2, content_md: 'z'.repeat(5000) },
  ]
  const seriesList = [
    {
      slug: 'blog-engineering',
      title: '博客工程实践',
      articleSlugs: ['fullstack-smoke-pitfalls', 'ent-m2m-edge-case-study', 'mysql-varchar-191-case-study'],
    },
  ]
  const result = nav.computeArticleDetailNavigation(articles, seriesList, 'ent-m2m-edge-case-study')
  assert.deepEqual(JSON.parse(JSON.stringify(result.newer)), { slug: 'newest', title: '最新文章' })
  assert.deepEqual(JSON.parse(JSON.stringify(result.older)), { slug: 'mysql-varchar-191-case-study', title: 'MySQL 案例' })
  assert.equal(result.series.length, 1)
  assert.equal(result.series[0].seriesSlug, 'blog-engineering')
  assert.equal(result.series[0].index, 0)
  assert.equal(result.series[0].total, 2)
  assert.equal(result.series[0].previous, undefined)
  assert.deepEqual(JSON.parse(JSON.stringify(result.series[0].next)), { slug: 'mysql-varchar-191-case-study', title: 'MySQL 案例' })
  assert.ok(!JSON.stringify(result).includes('xxxx'), 'navigation payload never carries article bodies')
})
