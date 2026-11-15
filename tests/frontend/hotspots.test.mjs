import test from 'node:test';
import assert from 'node:assert/strict';
import {hotspotPanel} from '../../src/papertrail/static/hotspots.js';
class Element {
 constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.attributes={};this.value='';this.hidden=false;this.checked=false;}
 setAttribute(k,v){this.attributes[k]=v;if(k==='value')this.value=String(v);if(k==='checked')this.checked=true;}
 addEventListener(k,v){this.listeners[k]=v;}
 append(child){this.children.push(child);if(this.tag==='textarea'&&child.tag==='#text')this.value+=child.text;if(this.tag==='select'&&child.tag==='option'&&(this.children.length===1||'selected' in child.attributes))this.value=child.value;}
 // Native replaceChildren converts non-node arguments, including null, to text.
 replaceChildren(...nodes){this.children=nodes.map(node=>node instanceof Element ? node : document.createTextNode(String(node)));}
 showModal(){this.open=true;}close(){this.open=false;}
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
 const needsReview={...data,job:{...data.job,quality:{requires_review:true}}};
 const node=await hotspotPanel({items:[needsReview]},(d,t,r)=>{explored={topic:t,first:r.year_from};});
 assert.match(text(node),/质量提示/);
 assert.doesNotMatch(text(node),/\bnull\b/);
 assert.match(urls[0],/year_from=2025/);assert.match(text(node),/40篇/);assert.match(text(node),/50.0%/);
 assert.match(text(node),/Graph <script>/);assert.ok(!all(node).some(n=>n.tag==='script'));
 assert.equal(explored.topic.topic_no,0);assert.equal(explored.first,2025);
 input(node,'热点开始年份').value='2024';await node.listeners.submit({preventDefault(){}});await new Promise(resolve=>setTimeout(resolve,0));assert.match(urls.at(-1),/year_from=2024/);
 input(node,'热点排序').value='growth';await node.listeners.submit({preventDefault(){}});await new Promise(resolve=>setTimeout(resolve,0));assert.match(text(node),/暂无可排名的升温方向/);
}));
test('可比统计显示百分点，读取失败有重试入口',async()=>setup(async()=>{
 globalThis.fetch=async()=>response({...result,comparison_allowed:true,items:[{...result.items[0],delta_pp:10,growth_status:'comparable'}]});
 const node=await hotspotPanel({items:[data]},()=>{});input(node,'热点排序').value='growth';await node.listeners.submit({preventDefault(){}});assert.match(text(node),/\+10.00个百分点/);
 globalThis.fetch=async()=>{throw Error('服务暂不可用');};await node.listeners.submit({preventDefault(){}});await new Promise(resolve=>setTimeout(resolve,0));
 assert.match(text(node),/服务暂不可用/);assert.ok(button(node,'重试读取'));
}));

test('月度选择使用冻结统计版，窗口切换且没有null或全年代表回退',async()=>setup(async()=>{
 const catalog={items:[{...data,job:{...data.job,monthly:{run_id:'monthly-release',months:['2025-06','2025-07']}}}]};
 const urls=[];let clicked;
 globalThis.fetch=async url=>{urls.push(url);return response({status:'ready',period:'month',month_from:'2025-07',month_to:'2025-07',previous_from:'2025-06',previous_to:'2025-06',months:1,stats_run:'monthly-release',usable_count:20,date_coverage:.9,unknown_month_count:2,excluded_count:1,comparison_allowed:false,comparison_reasons:['主题质量提醒'],items:[{topic:{label:'网络安全',topic_no:0},count:20,share:.4,delta_pp:null,representative_papers:[{paper_id:'p1',title:'IoT论文'}]}],frozen_at:1,note:'库内统计'});};
 const root=await hotspotPanel(catalog,(d,t,r)=>{clicked=r;return document.createElement('a');});
 assert.match(urls[0],/period=month/);assert.match(urls[0],/stats_run=monthly-release/);assert.match(text(root),/2025-07/);assert.match(text(root),/40.0%/);assert.doesNotMatch(text(root),/\bnull\b/);assert.equal(clicked.stats_run,'monthly-release');
 input(root,'热点月份窗口').value='3';const form=all(root).find(n=>n.tag==='form');await form.listeners.submit({preventDefault(){}});assert.match(urls.at(-1),/months=3/);
}));

test('趋势箭头只用于可比占比，零增长和新观察不伪造升温',async()=>{
 const {trendSignal}=await import('../../src/papertrail/static/hotspots.js');
 assert.match(trendSignal({growth_status:'comparable',delta_pp:2.5},true).label,/↑ \+2.50个百分点/);
 assert.match(trendSignal({growth_status:'comparable',delta_pp:-2.5},true).label,/↓ -2.50/);
 assert.match(trendSignal({growth_status:'comparable',delta_pp:0},true).label,/持平/);
 assert.equal(trendSignal({growth_status:'comparable',delta_pp:5},false).kind,'unknown');
 assert.equal(trendSignal({growth_status:'newly_observed',delta_pp:null},true).label,'新观察');
});

test('仪表盘展示指标、分布与连续缺测轴，升温模式仍保留全部方向分布',async()=>setup(async()=>{
 const {dashboard}=await import('../../src/papertrail/static/hotspots.js');
 const output=dashboard(data,{...result,timeline:[{label:'2024',count:20},{label:'2025',count:null}],comparison_allowed:true,items:[
   {...result.items[0],delta_pp:5,growth_status:'comparable',is_rising:true,is_active:true},
   {...result.items[0],topic:{topic_no:1,label:'下降方向'},delta_pp:-5,growth_status:'comparable'}]},()=>document.createElement('a'),'growth');
 assert.match(text(output),/本期归组论文/);assert.match(text(output),/活跃方向分布/);assert.match(text(output),/论文量走势/);assert.match(text(output),/下降方向/);
 const chart=all(output).find(n=>n.className==='research-grid');assert.match(chart.attributes['aria-label'],/2025：缺少数据/);
 const cards=all(output).filter(n=>n.tag==='article');assert.equal(cards.length,1);assert.match(text(cards[0]),/↑/);
 assert.doesNotMatch(text(output),/\bnull\b|NaN|Infinity/);
}));

test('周期图悬停、聚焦与点击显示精确数据，占比区分零与缺测',async()=>setup(async()=>{
 const {researchTrends,periodSeries}=await import('../../src/papertrail/static/research-charts.js');
 const rows=[
   {label:'2025-01',count:80,population:100,topic_counts:{0:40}},
   {label:'2025-02',count:null,population:null,topic_counts:null},
   {label:'2025-03',count:20,population:70,topic_counts:{}},
   {label:'2025-04',count:40,population:100,topic_counts:{0:30},partial:true},
 ];
 const node=researchTrends(rows,[{topic_no:0,label:'检索研究'}],true);
 const readout=()=>all(node).find(n=>n.className==='research-readout');
 input(node,'2025-01：80篇').listeners.pointerenter();
 assert.match(text(readout()),/2025-01.*80篇/);
 input(node,'2025-02：缺少数据').listeners.focus();
 assert.match(text(readout()),/2025-02.*缺少数据/);
 button(node,'方向占比').listeners.click();
 input(node,'2025-04：30.0%').listeners.click();
 assert.match(text(readout()),/2025-04.*本期未结束.*30.0%.*占比分母 100.*参考/);
 assert.deepEqual(periodSeries(rows,0).map(r=>r.value),[.4,null,0,.3]);
}));

test('聚类图按成员量分配面积，选小主题后保留论文入口',async()=>setup(async()=>{
 const {clusterMap,clusterTiles}=await import('../../src/papertrail/static/research-charts.js');
 const groups=[{topic:{topic_no:1,label:'大组'},count:75},{topic:{topic_no:2,label:'小组'},count:25}];
 const tiles=clusterTiles(groups);
 assert.deepEqual(tiles.map(t=>t.width*t.height/10000),[.75,.25]);
 const chart=clusterMap(groups,{openTopic:topic=>Object.assign(document.createElement('a'),{topic:topic.topic_no})});
 const select=input(chart,'选择聚类主题');
 select.value='1';select.listeners.change();
 assert.match(text(chart),/小组 25篇 25.0%/);
 assert.equal(all(chart).find(n=>n.tag==='a').topic,2);
}));

test('质量提示保留参考箭头与配对图，不再隐藏可计算变化',async()=>setup(async()=>{
 const {dashboard}=await import('../../src/papertrail/static/hotspots.js');
 const node=dashboard(data,{...result,comparison_allowed:true,comparison_limited:true,comparison_reasons:['主题区分度偏低'],items:[{...result.items[0],delta_pp:2,previous_share:.48,previous_count:24,count_delta:-4,growth_status:'small_sample'}]},()=>document.createElement('a'),'growth');
 assert.match(text(node),/↑ \+2.00/);assert.match(text(node),/方向占比变化/);assert.match(text(node),/参考趋势/);assert.match(text(node),/暂无可排名的升温方向/);
}));
test('手动历史比较传递同一快照和选定月份',async()=>setup(async()=>{
 const catalog={items:[{...data,job:{...data.job,monthly:{run_id:'m',months:['2025-05','2025-06','2025-07']}}}]};const urls=[];
 globalThis.fetch=async url=>{urls.push(url);return response({...result,period:'month',month_from:'2025-07',month_to:'2025-07',previous_from:'2025-06',previous_to:'2025-06'});};
 const panel=await hotspotPanel(catalog,()=>document.createElement('a'));input(panel,'比较历史时期').value='2025-05';await input(panel,'比较历史时期').listeners.change();await new Promise(r=>setTimeout(r,0));
 assert.match(urls.at(-1),/compare_to=2025-05/);assert.match(urls.at(-1),/stats_run=m/);
}));

test('默认版本与历史统计快照可共存，首页按指定快照发请求',async()=>setup(async()=>{
 const current={...data,job:{...data.job,id:'new-model',monthly:{run_id:'new-stats',months:['2025-05','2025-06','2025-07'],default_window:{month_to:'2025-07',months:3}}}};
 const historical={...current,job:{...current.job,id:'old-model',monthly:{...current.job.monthly,run_id:'old-stats'}}};
 const catalog={items:[current],hotspot_context:historical,default_hotspot:{series:current.series.id,release:'old-model',stats_run:'old-stats',period:'month'}};
 const urls=[];
 globalThis.fetch=async url=>{urls.push(new URLSearchParams(url.split('?')[1]));return response({status:'needs_dates'});};
 const panel=await hotspotPanel(catalog,()=>null);
 assert.equal(urls[0].get('release'),'old-model');
 assert.equal(urls[0].get('stats_run'),'old-stats');
 assert.equal(urls[0].get('months'),'3');
 const picker=input(panel,'热点分析系列');picker.value='new-stats';
 picker.listeners.change();
 await new Promise(resolve=>setTimeout(resolve,0));
 assert.equal(urls.at(-1).get('stats_run'),'new-stats');
}));
