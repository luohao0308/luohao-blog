const { test } = require('node:test')
const assert = require('node:assert/strict')
const { readFileSync } = require('node:fs')
const vm = require('node:vm')
const ts = require('typescript')
const source = readFileSync('app/composables/usePortfolio.ts', 'utf8').replaceAll('import.meta.client','false')
const context = { exports: {}, URL }
vm.runInNewContext(ts.transpileModule(source,{ compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText,context)
const { publicContacts } = context.exports
test('contacts retain editor order, filter hidden or unsafe destinations and support local QR only', () => {
  const qr_code = '/v1/assets/media/' + 'b'.repeat(32) + '.png'
  const original = { label: '邮箱', text: '联系我', href: 'mailto:hello@example.com' }
  const qr = { label: '扫码', text: '阅读', href: '', qr_code }
  const values = [qr, {...original, hidden: true}, {...original,href:'javascript:alert(1)'}, {...qr,qr_code:'https://example.org/code.png'},original]
  assert.deepEqual(Array.from(publicContacts(values), c=>c.label), ['扫码','邮箱'])
  assert.equal(publicContacts([]).length,0)
  assert.equal(publicContacts([{...original, href:'mailto:a@b.com%0ABcc:c@d.com'}]).length,0)
  assert.equal(publicContacts([{...original, href:'https://bob:pass@example.org'}]).length,0)
  assert.equal(publicContacts([{...original, qr_code:'//evil.invalid/q'}])[0].qr_code,'')
})
