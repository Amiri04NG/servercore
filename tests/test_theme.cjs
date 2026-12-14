const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const {join}=require('node:path')
const vm=require('node:vm')
const page=name=>readFileSync(join(__dirname,'..',name+'.html'),'utf8')
const html=page('dashboard')
function luminance(hex){
 const [r,g,b]=hex.slice(1).match(/../g).map(s=>{
  const c=parseInt(s,16)/255
  return c<=.04045?c/12.92:((c+.055)/1.055)**2.4
 })
 return .2126*r+.7152*g+.0722*b
}
for(const mode of ['light','dark']){
 test(mode+' text, chart and control contrast',()=>{
  const palette={}
  for(const [,selector,body] of html.matchAll(/(:root(?:\.light)?)\{([^}]+)\}/g)){
   if(mode==='dark'&&selector!==':root')continue
   for(const [,key,value] of body.matchAll(/--([\w-]+):(#[0-9a-f]{6})/g))palette[key]=value
  }
  const check=(a,b)=>{
   const [lo,hi]=[luminance(palette[a]),luminance(palette[b])].sort((a,b)=>a-b)
   assert.ok((hi+.05)/(lo+.05)>=4.5,a+' on '+b)
  }
  for(const bg of ['bg','card','panel-top']){
   for(const ink of ['text','muted','paper','green','blue','gold','bad'])check(ink,bg)
  }
  for(const [a,b] of [['green','soft'],['gold','warn'],['text','headrow']])check(a,b)
  assert.equal(luminance(palette.card)>.85,mode==='light')
 })
 test(mode+' is restored before styles on all pages',()=>{
  for(const name of ['dashboard','index','login']){
   const source=page(name)
   const init=source.split('<style>')[0].match(/<script>(.*?)<\/script>/)[1]
   let enabled
   vm.runInNewContext(init,{localStorage:{getItem:k=>k==='sc-v2-theme'?mode:null},
    document:{documentElement:{classList:{toggle:(key,v)=>{enabled=v}}}}})
   assert.equal(enabled,mode==='light')
   assert.match(source,/:root\.light\{\s*color-scheme:light/)
  }
 })
}
test('Switching themes repaints the chart and persists both directions',async()=>{
 const state={light:false,frame(){},draw(){draws++},localStorage:{setItem:(k,v)=>saved[k]=v}}
 let draws=0
 const saved={}
 const action=vm.runInNewContext(html.match(/async function action\(a\)[^]*?\n}/)[0]+'\naction',state)
 for(const mode of ['light','dark']){
  await action('theme')
  assert.equal(saved['sc-v2-theme'],mode)
 }
 assert.equal(draws,2)
})
