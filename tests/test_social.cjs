const {test} = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

for (const [page, selector] of [['dashboard.html','a.social'], ['index.html','a.social-link']]) {
  test(page + ' keeps the panel open for social links', () => {
    const html = fs.readFileSync(path.join(__dirname, '..', page), 'utf8')
    const source = html.match(/function openSocialTab[^]*?\n\}/)[0]
    const calls = []
    const click = vm.runInNewContext(source + '\nopenSocialTab', {
      window: {open(...args) { calls.push(args); return null }}
    })
    for (const href of ['https://github.com/Amiri04NG/servercore','https://t.me/Amiri04Bot']) {
      const anchor = html.match(/<a\s[^>]*>/g).find(tag => tag.includes('href="' + href + '"'))
      assert.match(anchor, /target="_blank"/)
      assert.ok(anchor.includes('class="' + selector.slice(2) + '"'))
      let prevented = 0
      const event = {button: 0, target: {closest: s => s === selector ? {href} : null},
        preventDefault() { prevented++ }}
      click(event)
      assert.deepEqual(calls.splice(0), [[href, '_blank', 'noopener,noreferrer']])
      for (const override of [{ctrlKey:true},{metaKey:true},{button:1},{shiftKey:true},
        {altKey:true},{defaultPrevented:true},{target:{closest:()=>null}}]) {
        click({...event, ...override})
      }
      assert.equal(prevented, 1)
      assert.equal(calls.length, 0)
    }
  })
}
