const assert = require('node:assert/strict')
const { test } = require('node:test')
const ts = require('typescript')
const source = require('node:fs').readFileSync('app/utils/projectShowcase.ts', 'utf8')
const context = { exports: {} }
require('node:vm').runInNewContext(ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS } }).outputText, context)
const { projectKind } = context.exports
test('all five legacy projects have editorial kinds, explicit values win and unknown projects remain unclassified', () => {
  for (const slug of ['dev-workflow', 'forge-harness', 'aigc', 'luohao-blog', 'job-application-workbench'])
    assert.ok(projectKind({ slug, kind: '' }))
  assert.equal(projectKind({ slug: 'dev-workflow', kind: 'experiment' }), 'experiment')
  assert.equal(projectKind({ slug: 'constructor' }), undefined)
  assert.equal(projectKind({ slug: 'unknown' }), undefined)
})
