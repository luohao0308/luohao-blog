const { test } = require('node:test')
const assert = require('node:assert/strict')
const ts = require('typescript')
const context = { exports: {}, URL }
require('node:vm').runInNewContext(ts.transpileModule(require('node:fs').readFileSync('app/utils/siteAnalytics.ts', 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText, context)
const { pageBucket, sourceBucket, topicBucket, visitorDay } = context.exports
test('only public paths contribute page keys', () => {
  for (const path of ['/admin','/admin/posts','/login','/settings','/preview/secret','/collections','/reset-password','/posts/unsafe%20slug'])
    assert.equal(pageBucket(path), '')
  assert.equal(pageBucket('/posts/article-cas'), 'post:article-cas')
  assert.equal(pageBucket('/projects/demo'), 'project:demo')
  assert.equal(pageBucket('/tags/test'), 'other')
})
test('analytics reduces input to allowed categories and rolls over at Shanghai midnight', () => {
  assert.equal(sourceBucket('bilibili', '', ''), 'bilibili')
  assert.equal(sourceBucket('secret-data', 'https://notgithub.com/test', ''), 'other')
  assert.equal(sourceBucket('', 'https://www.bilibili.com/video/xyz', ''), 'bilibili')
  assert.equal(topicBucket('test@example.invalid'), 'other')
  assert.equal(topicBucket('AI Agent 工具'), 'agent')
  assert.equal(visitorDay(Date.parse('2026-12-16T16:00:00Z')), '2026-12-17')
})
