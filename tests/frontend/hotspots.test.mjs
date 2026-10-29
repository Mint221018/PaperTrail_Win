import test from 'node:test';
import assert from 'node:assert/strict';
import {hotspotPanel} from '../../src/papertrail/static/hotspots.js';
class Element {
 constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.attributes={};this.value='';this.hidden=false;this.checked=false;}
 setAttribute(k,v){this.attributes[k]=v;if(k==='value')this.value=String(v);if(k==='checked')this.checked=true;}
 addEventListener(k,v){this.listeners[k]=v;}
 append(child){this.children.push(child);if(this.tag==='textarea'&&child.tag==='#text')this.value+=child.text;if(this.tag==='select'&&child.tag==='option'&&(this.children.length===1||'selected' in child.attributes))this.value=child.value;}
 replaceChildren(...v){this.children=v;}showModal(){this.open=true;}close(){this.open=false;}
}
const all=n=>[n,...(n.children||[]).filter(Boolean).flatMap(all)];
const text=n=>all(n).filter(x=>x.tag==='#text').map(x=>x.text).join(' ');
const button=(root,label)=>all(root).find(x=>x.tag==='button'&&text(x)===label);
const input=(root,label)=>all(root).find(x=>x.attributes['aria-label']===label||x.attributes.name===label);

const response=x=>({ok:true,json:async()=>x});
async function setup(run){
 const saved={Node:globalThis.Node,document:globalThis.document,fetch:globalThis.fetch,location:globalThis.location};const dialog=new Element('dialog'),toast=new Element('toast');
 globalThis.location={hash:""};globalThis.Node=Element;globalThis.document={createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('#text'),{text:String(t)}),getElementById:id=>id==='dialog'?dialog:toast};
 try{await run({dialog,toast});}finally{Object.assign(globalThis,saved);}
}


const data={series:{id:'series',name:'固定主题'},job:{id:'release',params:{year_from:2024,year_to:2025},report:{annual:{years:[{year:2024},{year:2025}]}}}};
const result={status:'ready',year_from:2025,year_to:2025,previous_from:2024,previous_to:2024,input_count:40,usable_count:40,abstract_count:30,comparison_allowed:false,comparison_reasons:['管理员尚未确认各年度收录范围可比'],denominator:'归组论文',coverage_review:{},release:'release',frozen_at:1,min_topic_count:5,note:'库内分析',items:[{topic:{label:'Graph <script>',topic_no:0},count:20,share:.5,delta_pp:null,growth_status:'not_comparable',annual:[{year:2025,count:20}]}]};

test('旧分析缺年度汇总时不请求或伪造热点',async()=>setup(async()=>{
 globalThis.fetch=()=>{throw Error('不能请求');};
 const node=await hotspotPanel({items:[]},()=>{});assert.match(text(node),/尚无.*年度主题汇总/);
}));
test('默认最新冻结年份，变化不伪造零，主题名按文本展示',async()=>setup(async()=>{
 const urls=[];let explored=null;globalThis.fetch=async url=>{urls.push(url);return response(result);};
 const node=await hotspotPanel({items:[data]},(d,t)=>{explored=t;});
 assert.match(urls[0],/year_from=2025/);assert.match(text(node),/40篇/);assert.match(text(node),/50.0%/);assert.match(text(node),/暂不可比/);
 assert.match(text(node),/Graph <script>/);assert.ok(!all(node).some(n=>n.tag==='script'));
 await button(node,'查看完整主题论文集').listeners.click();assert.equal(explored.topic_no,0);
 input(node,'热点开始年份').value='2024';await node.listeners.submit({preventDefault(){}});await new Promise(resolve=>setTimeout(resolve,0));assert.match(urls.at(-1),/year_from=2024/);
 input(node,'热点排序').value='growth';await node.listeners.submit({preventDefault(){}});await new Promise(resolve=>setTimeout(resolve,0));assert.match(text(node),/未排名/);
}));
test('可比统计显示百分点，读取失败有重试入口',async()=>setup(async()=>{
 globalThis.fetch=async()=>response({...result,comparison_allowed:true,items:[{...result.items[0],delta_pp:10,growth_status:'comparable'}]});
 const node=await hotspotPanel({items:[data]},()=>{});assert.match(text(node),/\+10.00个百分点/);
 globalThis.fetch=async()=>{throw Error('服务暂不可用');};await node.listeners.submit({preventDefault(){}});await new Promise(resolve=>setTimeout(resolve,0));
 assert.match(text(node),/服务暂不可用/);assert.ok(button(node,'重试读取'));
}));
