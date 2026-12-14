const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const {join}=require('node:path')
const vm=require('node:vm')
const html=readFileSync(join(__dirname,'..','dashboard.html'),'utf8')
const script=new vm.Script(html.match(/let notificationFocus=false\nfunction openRoute\(\)[^]*?\n}/)[0]+'\nopenRoute()')
for(const [query,hours,hidden] of [['metric=cpu',1,[1,2]],['metric=ram',1,[0,2]],['hours=24',24,[]]]){
 test('Notification history link '+query,()=>{
  const context={location:{hash:'#history?'+query},keys:['cpu','ram','disk'],URLSearchParams,
   history:{replaceState(a,b,hash){context.location.hash=hash}},render:()=>context.location.hash}
  assert.equal(script.runInNewContext(context),'#history')
  assert.equal(context.hours,hours)
  assert.deepEqual([...context.hidden],hidden)
 })
}
test('Bot credentials and preferences save independently before sending a test',async()=>{
 const fields={'#uid':{value:'12',defaultValue:'1'},'#token':{value:'fake',closest:()=>({firstChild:{}})},
               '#pref-panel_link':{checked:true},'#pref-logout':{checked:true}}
 const calls=[]
 const context={page:'alerts',limits:{panel_link:false,logout:false},$:s=>fields[s],
  toast:()=>{},t:s=>s,api:async name=>calls.push(name),v2:async(name,data)=>data}
 const action=vm.runInNewContext(html.match(/async function action\(a\)[^]*?\n}/)[0]+'\naction',context)
 await action('test')
 assert.deepEqual(calls,[])
 await action('telegram')
 assert.equal(fields['#token'].value,'')
 await action('test')
 assert.deepEqual(calls,['config'])
 await action('save')
 assert.equal(context.limits.logout,true)
 await action('test')
 assert.deepEqual(calls,['config','test'])
})
