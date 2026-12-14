const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const {join}=require('node:path')
const vm=require('node:vm')
const html=readFileSync(join(__dirname,'..','dashboard.html'),'utf8')
const script=new vm.Script(['t','esc','button'].map(k=>html.match(new RegExp('^const '+k+'=.*$','m'))[0]).join('\n')+
 '\n'+html.slice(html.indexOf('function eventList('),html.indexOf('async function loadEvents'))+'\neventCard')
for(const fa of [false,true]){
 test('Dated preview and controls '+(fa?'fa':'en'),()=>{
  const card=script.runInNewContext({fa})
  const events=Array.from({length:25},(_,i)=>({kind:'alert',t:i<5?172800:86400,info:'<test>'}))
  const data={events:events.slice(0,10),page:0,pages:3,total:61,offset:0,snapshot:61}
  const preview=card(data,'alerts')
  assert.equal(preview.match(/class="log-row"/g).length,10)
  assert.equal(preview.match(/class="log-day"/g).length,2)
  assert.ok(preview.includes(fa?'نمایش همه':'Show all'))
  assert.ok(!preview.includes('<test>'))
  assert.ok(!card({...data,total:10},'alerts').includes('data-do="events-1"'))
  const full=card({...data,events,page:2,offset:25},'security')
  assert.equal(full.match(/class="log-row"/g).length,25)
  for(const n of [0,1,3])assert.ok(full.includes('data-do="events-'+n+'"'))
  assert.match(full,/value="2" selected/)
 })
}
