// Run against synthetic data only. No panel or external network needed.
const {chromium}=require('playwright-core')
const assert=require('node:assert/strict')
const html=require('node:fs').readFileSync('dashboard.html','utf8').replaceAll('__SERVERCORE_VERSION__',require('node:fs').readFileSync('VERSION','utf8').trim())
const history=Array.from({length:60},(_,i)=>({t:3600-i*2,cpu:40+20*Math.sin(i),ram:68,disk:50})).reverse()
const status={...history.at(-1),history,age:1,cores:4,uptime:18000,hostname:'sample-host',os:'Ubuntu 24.04 LTS',country:'DE',
 ram_total:4,ram_used:2.72,disk_total:80,disk_used:40,disk_free:40,hardware:{model:'Virtual Processor',available:1.28,
 cores:{0:34,1:54,2:40,3:32},load:[1,2,1],pressure:{cpu:2,memory:0,io:0},wait:{steal:0},
 net:[{name:'eth0',rx:120000,tx:42000,received:1e9,sent:2e9,errors:0,drops:0}],
 devices:[{name:'sda',read:1000,write:250000,iops:20,latency:1,busy:15}]}}
async function main(){
 const browser=await chromium.launch({channel:'chrome',headless:true})
 try{
  const page=await browser.newPage()
  const errors=[]
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*',route=>{
   const url=new URL(route.request().url())
   if(url.pathname==='/')return route.fulfill({contentType:'text/html',body:html})
   const json=url.pathname.endsWith('/status')?status:url.pathname.endsWith('/preferences')?
    {prefs:{cpu_limit:85,ram_limit:90,disk_limit:90},unread:1,total:1,snapshot:1,page:0,pages:1,offset:0,events:[{t:3600,kind:'notice',info:'Sample',source:'cpu',seen:0}]}:url.pathname.endsWith('/read-alerts')?{unread:0}:url.pathname.endsWith('/traffic')?{rx:2048,tx:1024,seconds:120}:url.pathname.endsWith('/explore')?
    {stats:{},points:[]}:{branch:{checked:1,available:false},release:{available:false}}
   return route.fulfill({json})
  })
  await page.goto('https://monitor.test/')
  for(const lang of ['fa','en'])for(const theme of ['dark','light']){
   await page.evaluate(([lang,theme])=>{
    localStorage.setItem('sc-lang',lang)
    localStorage.setItem('sc-v2-theme',theme)
   },[lang,theme])
   await page.reload()
   await page.waitForSelector('.dial')
   for(const width of [320,390,768,1440]){
    await page.setViewportSize({width,height:900})
    if(process.env.CAPTURE && theme==="dark" && (width===390 || (width===1440 && lang==="en"))){
     await page.evaluate(()=>document.fonts.ready)
     await page.waitForTimeout(500)
     await page.screenshot({path:`shots/${lang}-${width}.jpg`,quality:88,animations:"disabled"})
    }
    const result=await page.evaluate(()=>({
     lang:document.documentElement.lang,light:document.documentElement.classList.contains('light'),
     overflow:document.documentElement.scrollWidth-innerWidth,
     dials:document.querySelectorAll('.dial strong').length,
     clipped:[...document.querySelectorAll('.dial strong,.pressure button,.metric')].filter(e=>e.scrollWidth>e.clientWidth+2).map(e=>e.className)
    }))
    console.log(lang,theme,width,result)
    assert.deepEqual(result,{lang,light:theme==='light',overflow:0,dials:3,clipped:[]})
   }
  }
  await page.setViewportSize({width:390,height:900})
  await page.click('[data-do="examine"]')
  await page.click('[data-zoom="4"]')
  assert.equal(await page.inputValue('#position'),'45')
  await page.click('[data-do="close"]')
  await page.click('[data-do="diagnose"]')
  await page.waitForSelector('#sheet h2')
  await page.click('[data-do="close"]')
  await page.click('[data-do="traffic-24"]')
  await page.waitForSelector('.totals')
  assert.match(await page.innerText('.totals'),/2.00 KiB/)
  await page.click('[data-do="close"]')
  await page.click('[data-do="pane-equipment"]')
  await page.waitForSelector('.specs')
  assert.match(await page.innerText('#view'),/RSS/)
  await page.click('[data-do="pane-pulse"]')
  await page.click('[data-do="layout"]')
  await page.uncheck('[data-panel="traffic"]')
  await page.click('[data-do="save-panels"]')
  await page.waitForSelector('.flow',{state:'detached'})
  await page.reload()
  await page.waitForSelector('.dial')
  assert.equal(await page.locator('.flow').count(),0)
  await page.click('[data-do="inspect-memory"]')
  await page.waitForSelector('#metric-select')
  assert.equal(await page.locator('#metric-select option:checked').innerText(),'RAM PSI')
  await page.evaluate(()=>location.hash='alerts')
  await page.waitForSelector('.log-row[data-new]')
  assert.equal(await page.locator('.log-row a').getAttribute('href'),'#history?metric=cpu')
  await page.click('[data-do="read-alerts"]')
  await page.waitForSelector('.mark-read',{state:'detached'})
  assert.equal(await page.locator('.log-row[data-new]').count(),0)
  assert.deepEqual(errors,[])
 }finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
