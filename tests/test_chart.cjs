// Run with node --test tests/test_chart.cjs and @napi-rs/canvas installed.
const {test}=require('node:test')
const assert=require('node:assert/strict')
const {readFileSync}=require('node:fs')
const {join}=require('node:path')
const vm=require('node:vm')
const {createCanvas,Path2D}=require('@napi-rs/canvas')
const html=readFileSync(join(__dirname,'..','dashboard.html'),'utf8')
const script=new vm.Script(html.match(/const keys=.*$/m)[0]+'\n'+html.match(/const clock=.*$/m)[0]+'\n'+
 html.slice(html.indexOf('function draw('),html.indexOf('window.onresize'))+'\ndraw()')
function render(width,hours,light,hidden,points){
 const css=html.match(light?/:root\.light\{([^}]+)\}/:/:root\{([^}]+)\}/)[1]
 const palette=Object.fromEntries([...css.matchAll(/(--[a-z-]+):(#[0-9a-f]{6})/g)].map(([,k,v])=>[k,v]))
 const c=createCanvas(width,246)
 c.clientWidth=width;c.clientHeight=246
 c.getBoundingClientRect=()=>({left:0})
 const tip={}
 script.runInNewContext({Path2D,devicePixelRatio:1,$:s=>s==='.chart'?c:tip,
  getComputedStyle:()=>({getPropertyValue:s=>palette[s]}),hours,d:{window:120},
  hidden:new Set(hidden),points,light,document:{createElement:()=>createCanvas(1,1)},
  names:()=>['CPU','RAM','Disk'],fmt:String,stamp:String})
 return c
}
const samples=Array.from({length:61},(_,i)=>({t:i*2,cpu:i===3?100:10,ram:i===5?95:32,disk:i===7?85:18}))
for(const [width,hours,light] of [[1060,0,false],[355,0,true],[1060,1,true],[355,24,false]]){
 test('Local fades after spikes, width '+width+' range '+hours,()=>{
  const x=width===355?210:610
  const pixel=(c,y)=>c.getContext('2d').getImageData(x,y,1,1).data
  for(const [index,height] of [10,32,18].entries()){
   const c=render(width,hours,light,[0,1,2].filter(i=>i!==index),samples)
   const top=213-height*2
   const near=pixel(c,top+4),far=pixel(c,top+height*1.5)
   assert.ok(near[3]>far[3] && near[3]>20)
   assert.equal(near.indexOf(Math.max(...near.slice(0,3))),[1,2,0][index])
   assert.equal(pixel(c,top-7)[3],0)
   c.onpointermove({clientX:x})
   c.onpointermove({clientX:x+40})
   assert.deepEqual(pixel(c,top+4),near)
  }
  const combined=render(width,hours,light,[],samples)
  const noCpu=render(width,hours,light,[0],samples)
  assert.ok(pixel(combined,197)[1]>pixel(noCpu,197)[1])
  if(hours===0){
   const gap=render(width,0,light,[],samples.filter(p=>p.t<40||p.t>90))
   assert.equal(pixel(gap,197)[3],0)
  }
 })
}
