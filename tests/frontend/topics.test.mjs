import test from 'node:test';
import assert from 'node:assert/strict';
import {publishedThemes,systemCollectionPage,systemRange} from '../../src/papertrail/static/system-collections.js';
import {topicAdminPanel,topicReview,analysisState} from '../../src/papertrail/static/topic-admin.js';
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

const topic={topic_no:0,label:'Graph <script>',keywords:['graph','retrieval'],member_count:21,representative_papers:[{paper_id:'p1',title:'Graph Algorithms',year:2025}]};
const job={id:'release',state:'ready',params:{year_from:2025,year_to:2025,sample_size:300,k:2,seed:39,algorithm:'tfidf-kmeans-cosine-v1'},manifest:{selected_count:30,scope_total:200,frozen_at:1},report:{usable_count:30,skipped_count:0,title_only_count:5,silhouette:0.01},quality:{requires_review:true,reasons:['分组区分度偏低']}};
const series={id:'series',name:'候选主题',revision:3,published_job:null,published:1};
const detail={job,series,topics:[topic]};
const workParams = new URLSearchParams('series=series&release=release&topic=0&year_from=2025&year_to=2025');
const workPage = payload => ({job,series,topic,topic_no:0,year_from:2025,year_to:2025,...payload});
const member=(id,title)=>({paper_id:id,title,year:2025,venue:'Example'});
const collection={id:7,name:'私人集合',revision:11,active_branch_id:'branch',active_branch_name:'主线',branch_generation:2};

test('没有发布结果明确说明，不回退到手工热点或伪造主题',async()=>setup(async()=>{
 let calls=0;globalThis.fetch=async()=>{calls++;return response({items:[]});};
 const page=await publishedThemes();assert.match(text(page),/尚未发布/);assert.match(text(page),/发布年度主题汇总/);assert.equal(calls,1);
}));

test('公开主题展示固定年份与抽样范围，外部名称只作为文本',async()=>setup(async()=>{
 globalThis.fetch=async()=>response({items:[detail]});const page=await publishedThemes();
 assert.match(text(page),/2025年至2025年/);assert.match(text(page),/30篇输入/);assert.match(text(page),/抽样分析/);assert.match(text(page),/Graph <script>/);
 assert.equal(all(page).some(n=>n.tag==='script'),false);assert.match(systemRange(job),/2025/);
}));

test('热点卡片打开固定发布版的统计年份，而非整组年份',async()=>setup(async()=>{
 const annual={years:[{year:2024},{year:2025}]};
 const release={...detail,job:{...job,params:{...job.params,year_from:2024},
   manifest:{...job.manifest,frozen_member_years:true},report:{annual}}};
 globalThis.fetch=async path=>response(path==='/api/system-collections'?{items:[release]}:{
   status:'ready',year_from:2025,year_to:2025,usable_count:5,input_count:5,abstract_count:4,
   comparison_reasons:[],items:[{topic,count:5,share:1,annual:[]}]
 });
 const page=await publishedThemes();
 const href=all(page).find(n=>n.tag==='a'&&text(n)==='查看该时段论文').attributes.href;
 const params=new URLSearchParams(href.split('?')[1]);
 assert.equal(params.get('series'),'series');
 assert.equal(params.get('release'),'release');
 assert.equal(params.get('year_from'),'2025');
 assert.equal(params.get('year_to'),'2025');
}));
test('系统成员翻页保留选择，新建并加入一个原子请求，失败重试复用token',async()=>setup(async({dialog})=>{
 const requests=[];globalThis.fetch=async(path,options={})=>{
  if(options.body){requests.push(JSON.parse(options.body));throw Error('响应中断');}
  if(path==='/api/me')return response({user:{id:1}});
  if(path==='/api/collections')return response({items:[]});
  const offset=Number(new URL(path,'http://localhost').searchParams.get('offset'));
  return response(workPage({total:21,items:[member(offset?'p21':'p1',offset?'Other Paper':'Graph Paper')]}));};
 const page=await systemCollectionPage(workParams);
 input(page,'选择：Graph Paper').listeners.change({target:{checked:true}});
 await button(page,'下一页').listeners.click();assert.equal(all(page).find(n=>n.tag==='p'&&n.textContent==='已选1篇').textContent,'已选1篇');
 input(page,'选择：Other Paper').listeners.change({target:{checked:true}});
 await button(page,'加入已选论文').listeners.click();const form=all(dialog).find(n=>n.tag==='form');
 await form.listeners.submit({preventDefault(){}});await form.listeners.submit({preventDefault(){}});
 assert.equal(requests[0].release,'release');assert.equal(requests[0].year_from,2025);assert.equal(requests[0].year_to,2025);assert.deepEqual(requests[0].paper_ids,['p1','p21']);assert.ok(requests[0].new_collection);
 assert.equal(requests[0].request_token,requests[1].request_token);assert.equal(dialog.open,true);
}));

test('加入已有集合绑定活动分支及修订，未登录不发送加入请求',async()=>setup(async({dialog,toast})=>{
 const calls=[];let logged=false;globalThis.fetch=async(path,options={})=>{if(options.body){calls.push(JSON.parse(options.body));throw Error('原分支已切换');}
  if(path==='/api/me')return response({user:logged?{id:1}:null});if(path==='/api/collections')return response({items:[collection]});return response(workPage({total:1,items:[member('p1','Graph Paper')]}));};
 const page=await systemCollectionPage(workParams);await button(page,'加入本时间范围全部论文').listeners.click();assert.match(toast.textContent,/先.*登录/);assert.equal(calls.length,0);
 logged=true;await button(page,'加入本时间范围全部论文').listeners.click();input(dialog,'加入的个人论文集').value='7';
 const form=all(dialog).find(n=>n.tag==='form');await form.listeners.submit({preventDefault(){}});
 assert.equal(calls[0].expected_revision,11);assert.equal(calls[0].expected_branch_id,'branch');assert.equal(calls[0].expected_branch_generation,2);assert.equal(calls[0].paper_ids,null);
}));

test('管理员打开页面不启动任务，默认小样本，表单失败后仍可重试',async()=>setup(async()=>{
 const calls=[];globalThis.fetch=async(path,options={})=>{calls.push({path,body:options.body&&JSON.parse(options.body)});
  if(options.body)throw Error('网络中断');if(path.endsWith('hotspot-default'))return response({options:[]});return response(path.endsWith('settings')?{default_year:2025,years:[{year:2025,count:300}],topics:[],series:[]}:{items:[],total:0,has_running:true});};
 const panel=await topicAdminPanel(()=>{});assert.equal(calls.length,3);assert.ok(calls.every(c=>!c.body));assert.equal(panel.hasRunning,true);
 const form=all(panel.node).find(n=>n.tag==='form'&&input(n,'分析规模'));assert.equal(input(form,'分析规模').value,'300');
 await form.listeners.submit({preventDefault(){}});await form.listeners.submit({preventDefault(){}});
 assert.equal(calls[3].body.year_from,2025);assert.equal(calls[3].body.sample_size,300);assert.equal(calls[3].body.k,'auto');assert.equal(calls[3].body.request_token,calls[4].body.request_token);
}));

test('管理员必须先打开预览，修改命名与核对说明绑定同一发布意图',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async(path,options={})=>{if(options.body){calls.push(JSON.parse(options.body));throw Object.assign(Error('发布状态变化'),{status:409});}return response(detail);};
 await topicReview(job.id,()=>{});assert.equal(calls.length,0);assert.match(text(dialog),/分组区分度偏低/);
 input(dialog,'主题1名称').value='人工核对名称';input(dialog,'人工核对说明').value='已经逐组核对代表论文，仅作为候选方向发布。';
 await button(dialog,'确认发布这一版').listeners.click();await button(dialog,'确认发布这一版').listeners.click();
 assert.equal(calls[0].expected_revision,3);assert.equal(calls[0].labels['0'],'人工核对名称');assert.match(calls[0].review_note,/逐组核对/);assert.equal(calls[0].request_token,calls[1].request_token);
 assert.equal(dialog.open,true);assert.equal(input(dialog,'主题1名称').value,'人工核对名称');
}));

test('查看整组后返回保留未发布命名及审核说明',async()=>setup(async({dialog})=>{
 globalThis.fetch=async path=>response(path.includes('/members?')?{total:1,items:[member('p1','Example')]}:detail);
 await topicReview(job.id,()=>{});input(dialog,'主题1名称').value='保留这个名称';input(dialog,'人工核对说明').value='保留这段审核说明';
 await button(dialog,'查看本组全部论文').listeners.click();await button(dialog,'返回发布预览').listeners.click();
 assert.equal(input(dialog,'主题1名称').value,'保留这个名称');assert.equal(input(dialog,'人工核对说明').value,'保留这段审核说明');
}));

test('不可误把ready当作已发布，失败及失效状态有明确中文',()=>{
 assert.equal(analysisState('ready'),'待管理员核对');assert.match(analysisState('invalidated'),/需重生成/);assert.match(analysisState('failed'),/重试/);
});

test('月度论文页冻结月份并只收藏对应月份，整段收藏绑定统计快照',async()=>setup(async({dialog})=>{
 const requests=[];globalThis.fetch=async(url,options)=>{
   if(url.startsWith('/api/system-collection?'))return response(workPage({stats_run:'month-release',months:1,month_from:'2025-07',month_to:'2025-07',total:1,items:[{...member('p1','July paper'),analysis_month:'2025-07'}]}));
   if(url==='/api/me')return response({user:{id:1}});
   if(url==='/api/collections')return response({items:[collection]});
   if(url==='/api/system-collections/adopt'){requests.push(JSON.parse(options.body));return response({added:1,already_present:0,collection});}
   throw Error(url);
 };
 const params=new URLSearchParams('series=series&release=release&topic=0&stats_run=month-release&month_to=2025-07&months=1');
 const page=await systemCollectionPage(params);assert.match(text(page),/2025-07至2025-07/);
 const bulk=button(page,'加入本时间范围全部论文');assert.equal(bulk.disabled,false);await bulk.listeners.click();
 const form=all(dialog).find(n=>n.tag==='form');await form.listeners.submit({preventDefault(){}});
 assert.equal(requests[0].stats_run,'month-release');assert.equal(requests[0].month_to,'2025-07');assert.equal(requests[0].months,1);assert.equal(requests[0].paper_ids,null);
}));

test('月度排队自动刷新局部状态，完成后停止，关闭弹框后不再请求',async()=>setup(async({dialog})=>{
 const originalTimer=globalThis.setTimeout,timers=[];
 globalThis.setTimeout=callback=>{timers.push(callback);return timers.length;};
 let statusCalls=0,phase=0;
 globalThis.fetch=async path=>{
   if(path.includes('monthly-status')){statusCalls++;return response({task:{id:'stats',state:['queued','processing','ready'][phase++]},published_run:null});}
   return response({...detail,job:{...job,state:'published'}});
 };
 const connectPanel=()=>{
   const panel=all(dialog).find(n=>n.tag==='section'&&text(n).includes('月度热点统计'));
   panel.isConnected=true;
   panel.replaceWith=fresh=>{
     const parent=all(dialog).find(n=>n.children?.includes(panel));
     parent.children[parent.children.indexOf(panel)]=fresh;
     panel.isConnected=false;connectPanel();
   };
 };
 try {
   await topicReview(job.id,()=>{});connectPanel();
   const originalContent=dialog.children[1];originalContent.scrollTop=240;
   assert.equal(timers.length,1);await timers.shift()();
   assert.match(text(dialog),/HDFS\/Spark统计中/);assert.equal(dialog.children[1],originalContent);
   assert.equal(originalContent.scrollTop,240);await timers.shift()();
   assert.match(text(dialog),/已生成，待发布/);assert.equal(timers.length,0);assert.equal(statusCalls,3);
   phase=0;await topicReview(job.id,()=>{});connectPanel();dialog.close();await timers.shift()();
   assert.equal(statusCalls,4);
 } finally {globalThis.setTimeout=originalTimer;}
}));

test('已配置SPECTER时生成表单默认提交语义算法',async()=>setup(async()=>{
 const calls=[];
 globalThis.fetch=async(path,options={})=>{
  if(options.body){calls.push(JSON.parse(options.body));throw Error('响应中断');}
  if(path.endsWith('hotspot-default'))return response({options:[]});
  return response(path.endsWith('settings')?{
   default_year:2026,years:[{year:2026,count:300}],topics:[],series:[],
   semantic_topics_available:true
  }:{items:[],total:0,has_running:false});
 };
 const panel=await topicAdminPanel(()=>{});
 const form=all(panel.node).find(n=>n.tag==='form'&&input(n,'分析规模'));
 const algorithm=input(form,'主题算法'), mode=input(form,'分组方式'), count=input(form,'手动分组数');
 assert.deepEqual(algorithm.children.map(x=>x.value),[
  'specter-kmeans-cosine-v1','tfidf-kmeans-cosine-v1','tfidf-phrases-kmeans-cosine-v2'
 ]);
 assert.equal(algorithm.value,'specter-kmeans-cosine-v1');
 assert.equal(mode.value,'auto');
 await form.listeners.submit({preventDefault(){}});
 assert.equal(calls[0].algorithm,'specter-kmeans-cosine-v1');
 assert.equal(calls[0].k,'auto');
 algorithm.value='tfidf-phrases-kmeans-cosine-v2';
 mode.value='manual';mode.listeners.change();count.value='12';
 assert.equal(count.disabled,false);assert.equal(count.required,true);
 await form.listeners.submit({preventDefault(){}});
 assert.equal(calls[1].algorithm,'tfidf-phrases-kmeans-cosine-v2');
 assert.equal(calls[1].k,12);
 mode.value='auto';mode.listeners.change();
 assert.equal(count.disabled,true);assert.equal(count.required,false);
 await form.listeners.submit({preventDefault(){}});
 assert.equal(calls[2].k,'auto');
}));

test('固定主类使用现有生成表单并锁定分组数',async()=>setup(async()=>{
 const calls=[];
 globalThis.fetch=async(path,options={})=>{
  if(options.body){calls.push(JSON.parse(options.body));throw Error('响应中断');}
  if(path.endsWith('hotspot-default'))return response({options:[]});
  return response(path.endsWith('settings')?{
   default_year:2026,years:[{year:2026,count:300}],topics:[],series:[],
   fixed_topics_available:true
  }:{items:[],total:0,has_running:false});
 };
 const panel=await topicAdminPanel(()=>{});
 const form=all(panel.node).find(n=>n.tag==='form'&&input(n,'分析规模'));
 const algorithm=input(form,'主题算法'), mode=input(form,'分组方式'), count=input(form,'手动分组数');
 const fixed='scibert-107-main-classes-v1';
 assert.ok(algorithm.children.some(option=>option.value===fixed));
 mode.value='manual';mode.listeners.change();
 algorithm.value=fixed;algorithm.listeners.change();
 assert.equal(mode.disabled,true);
 assert.equal(count.disabled,true);
 await form.listeners.submit({preventDefault(){}});
 assert.deepEqual([calls[0].algorithm,calls[0].k],[fixed,11]);
 algorithm.value='tfidf-kmeans-cosine-v1';algorithm.listeners.change();
 assert.equal(mode.disabled,false);
 assert.equal(count.disabled,false);
}));

test('固定主类预览显示实际组数并保留人工核对入口',async()=>setup(async({dialog})=>{
 const algorithm='scibert-107-main-classes-v1';
 const topics=[topic,{...topic,topic_no:1,label:'算法与理论',member_count:9}];
 globalThis.fetch=async path=>response(path.includes('/members?')
  ?{total:1,items:[member('p1','Example')]}
  :{...detail,topics,job:{...job,params:{...job.params,k:11,algorithm},report:{...job.report,algorithm,k_actual:2}}});
 await topicReview(job.id,()=>{});
 assert.match(text(dialog),/固定11个主类/);
 assert.match(text(dialog),/实际组数\s+2\s*组/);
 assert.match(text(dialog),/按预测主类的得分选择/);
 const cards=all(dialog).filter(n=>n.tag==='section'&&n.className==='admin-card topic-review-card');
 assert.equal(cards.length,2);
 assert.equal(button(dialog,'AI生成名称与简介'),undefined);
 assert.ok(input(dialog,'人工核对说明'));
 await button(cards[0],'查看本组全部论文').listeners.click();
 assert.match(text(dialog),/按预测主类的得分排序/);
}));

test('分析预览显示自动选定的组数、样本依据和实际组数',async()=>setup(async({dialog})=>{
 globalThis.fetch=async()=>response({...detail,job:{...job,params:{...job.params,k:'auto'},
  report:{...job.report,k_actual:2,k_selection:{sample_size:30,selected_k:3,candidates:[
   {k:2,silhouette:0.15},{k:3,silhouette:0.33},{k:4,silhouette:null}
  ]}}}});
 await topicReview(job.id,()=>{});
 assert.match(text(dialog),/自动选定3组/);
 assert.match(text(dialog),/实际组数\s+2\s*组/);
 assert.match(text(dialog),/30篇的样本区分度/);
 assert.match(text(dialog),/4组 存在过小或空组/);
}));

test('管理员切换默认热点提交固定分析版、统计版和先前配置',async()=>setup(async()=>{
 const active={series:'s1',release:'r1',stats_run:'m1',name:'最新热点',period:'month',month_to:'2026-10',months:3};
 const other={series:'s2',release:'r2',period:'year',name:'历史主题',year_to:2023};
 const previous={series:'s1',release:'r1',stats_run:'m1',period:'month'};
 let sent;
 globalThis.fetch=async(path,options={})=>{
  if(options.body){sent=JSON.parse(options.body);return response({});}
  if(path.endsWith('hotspot-default'))return response({options:[active,other],configured:previous,current:{...active,mode:'pinned'}});
  return response(path.endsWith('settings')?{years:[],topics:[],series:[]}:{items:[],total:0});
 };
 const panel=await topicAdminPanel(()=>{});
 const form=all(panel.node).find(n=>n.tag==='form'&&input(n,'默认热点统计版本'));
 input(form,'默认热点统计版本').value='r2:year';
 await form.listeners.submit({preventDefault(){}});
 assert.deepEqual(sent,{selection:other,expected:previous});
}));
