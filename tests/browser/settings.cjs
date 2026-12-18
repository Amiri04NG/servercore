const {chromium}=require('playwright-core')
const assert=require('node:assert/strict')
const html=require('node:fs').readFileSync('index.html','utf8')
async function run(){
 const browser=await chromium.launch({channel:'chrome',headless:true})
 try{
  const page=await browser.newPage()
  const errors=[],actions=[]
  page.setDefaultTimeout(6000)
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*',route=>{
   const request=route.request()
   const path=new URL(request.url()).pathname
   if(path==='/test/settings')return route.fulfill({contentType:'text/html',body:html})
   if(path.endsWith('/manage-access'))actions.push(request.postDataJSON().op)
   const json=path.endsWith('/panel-access')?{domain:'panel.example.org',port:23000,path:'TestPath01',issued:['panel.example.org'],expiry:'2030-01-01'}:
    path.endsWith('/access-job')?{state:'done',expiry:'2030-01-01'}:{}
   return route.fulfill({json})
  })
  for(const lang of ['fa','en']){
   await page.goto('https://monitor.test/test/settings#password')
   await page.evaluate(lang=>localStorage.setItem('sc-lang',lang),lang)
   await page.reload()
   await page.click('#generate')
   assert.equal((await page.inputValue('#newPassword')).length,20)
   assert.equal(await page.inputValue('#newPassword'),await page.inputValue('#confirmPassword'))
   await page.click('#reveal')
   assert.equal(await page.getAttribute('#newPassword','type'),'text')
   await page.fill('#currentPassword','example')
   await page.fill('#confirmPassword','mismatch')
   await page.click('#changePassword')
   await page.waitForSelector('#passwordFeedback.error')
   for(const width of [320,390,768,1440]){
    await page.setViewportSize({width,height:820})
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false)
   }
   await page.click('#tabSSL')
   await page.waitForSelector('#sslState.ok')
   await page.fill('#accessDomain','https://invalid.example.org:443')
   assert.equal(await page.isDisabled('#renewSSL'),true)
   await page.fill('#accessDomain','new.example.org')
   assert.equal(await page.isVisible('#applyAccess'),false)
   await page.click('#renewSSL')
   await page.waitForSelector('#issueFeedback.ok')
   assert.equal(await page.isVisible('#applyAccess'),true)
   assert.equal(await page.innerText('#preview'),'https://new.example.org:23000/TestPath01/')
   await page.click('#advanced summary')
   for(const width of [320,390,768,1440]){
    await page.setViewportSize({width,height:820})
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false)
   }
   await page.fill('#accessPort','100')
   assert.equal(await page.isVisible('#applyAccess'),false)
  }
  assert.deepEqual(actions,['issue','issue'])
  assert.deepEqual(errors,[])
 }finally{await browser.close()}
}
run().catch(e=>{console.error(e);process.exitCode=1})
