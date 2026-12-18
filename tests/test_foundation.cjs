const {test}=require('node:test')
const assert=require('node:assert/strict')
const vm=require('node:vm')
const html=require('node:fs').readFileSync(require('node:path').join(__dirname,'..','dashboard.html'),'utf8')
const script=html.split('<script>').at(-1).split('</script>')[0].replace('openRoute().then(()=>checkVersion())','')
function dashboard(lang){
 const classList={contains(){return false},toggle(){},add(){},remove(){}}
 const view={classList,insertAdjacentHTML(pos,s){this.innerHTML=s+this.innerHTML}}
 const document={documentElement:{classList,setAttribute(){}},addEventListener(){},
  querySelector:s=>s==='#view'?view:s==='.chart'||s==='#lost'?null:{}}
 const ctx=vm.createContext({document,window:{},setInterval(){},clearTimeout,location:{hash:''},URLSearchParams,Intl,
  localStorage:{getItem(){return lang}},fetch:async url=>({ok:true,json:async()=>url.includes('status?')?
   {t:3600,hostname:'test-host',hardware:{model:'<sample>',free:1,available:2},age:8,history:[],cpu:92,ram:30,disk:50,uptime:120,cores:4}:
   url.includes('explore?')?{stats:{},points:[]}:{prefs:{cpu_limit:90,ram_limit:90,disk_limit:90}}})})
 vm.runInContext(script,ctx)
 return {view,ctx}
}
for(const lang of ['fa','en'])test('Live dashboard and interrupted refresh '+lang,async()=>{
 const {view,ctx}=dashboard(lang)
 await ctx.render()
 assert.match(view.innerHTML,/test-host/)
 assert.match(view.innerHTML,/&lt;sample&gt;/)
 assert.match(view.innerHTML,lang==='fa'?/با تأخیر/:/Delayed/)
 assert.match(view.innerHTML,/metric over/)
 await ctx.action('drill-ram')
 assert.equal(vm.runInContext('fieldKey',ctx),'ram')
 assert.match(view.innerHTML,/metric-select/)
 await ctx.action('pane-equipment')
 assert.match(view.innerHTML,lang==='fa'?/رم در دسترس/:/Available RAM/)
 ctx.fetch=async()=>{throw Error('offline')}
 await ctx.render(true)
 assert.match(view.innerHTML,/test-host/)
 assert.match(view.innerHTML,/id="lost"/)
})

test('Peak window, unavailable pressure and customizable live panels',async()=>{
 const {view,ctx}=dashboard('en')
 await ctx.render()
 assert.doesNotMatch(view.innerHTML,/NaN|undefined/)
 const run=source=>vm.runInContext(source,ctx)
 run("series=[{t:3539,cpu:99},{t:3550,cpu:80},{t:3600,cpu:22}]")
 assert.match(run('metrics()'),/80\.0%/)
 assert.doesNotMatch(run('metrics()'),/99\.0%/)
 assert.equal(run('pressureStrip()').match(/—/g).length,4)
 run("omitted.add('history')")
 assert.doesNotMatch(run('livePanels()'),/history-card/)
 await ctx.action('inspect-memory')
 assert.equal(run('fieldKey'),'memory')
 assert.match(view.innerHTML,/metric-select/)
})
