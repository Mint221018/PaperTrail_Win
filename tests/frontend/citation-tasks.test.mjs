import test from 'node:test';
import assert from 'node:assert/strict';
import {citationTaskDialog,citationJobsPage,disposeCitationTasks} from '../../src/papertrail/static/citation-tasks.js';
import {citationPanel,disposeGraphs} from '../../src/papertrail/static/citation-graph.js';
class Element {
 constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.attributes={};this.value='';this.hidden=false;this.checked=false;}
 setAttribute(k,v){this.attributes[k]=v;if(k==='value')this.value=String(v);if(k==='checked')this.checked=true;}
 addEventListener(k,v){this.listeners[k]=v;}
 append(child){this.children.push(child);if(this.tag==='select'&&child.tag==='option'&&this.children.length===1)this.value=child.value;}
 replaceChildren(...v){this.children=v;}showModal(){this.open=true;}close(){this.open=false;}
}
const all=n=>[n,...(n.children||[]).filter(Boolean).flatMap(all)];
const text=n=>all(n).filter(x=>x.tag==='#text').map(x=>x.text).join(' ');
const button=(root,label)=>all(root).find(x=>x.tag==='button'&&text(x)===label);
const field=(root,label)=>all(root).find(x=>x.attributes['aria-label']===label);
const response=x=>({ok:true,json:async()=>x});
async function setup(run){
 const saved={Node:globalThis.Node,document:globalThis.document,fetch:globalThis.fetch};const dialog=new Element('dialog'),toast=new Element('toast');
 globalThis.Node=Element;globalThis.document={createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('#text'),{text:String(t)}),getElementById:id=>id==='dialog'?dialog:toast};
 try{await run({dialog,toast});}finally{disposeCitationTasks();disposeGraphs();Object.assign(globalThis,saved);}
}
test('未登录不创建引用任务',async()=>setup(async({dialog,toast})=>{
 let calls=0;globalThis.fetch=async()=>{calls++;return response({user:null});};
 await citationTaskDialog({paper_id:'a'});assert.equal(calls,1);assert.equal(dialog.open,undefined);assert.match(toast.textContent,/先.*登录/);
}));
test('集合冻结分支，一层补全不受图分页或年份筛选影响',async()=>setup(async({dialog})=>{
 let sent;globalThis.fetch=async(url,options)=>{if(url==='/api/me')return response({user:{id:1}});sent=JSON.parse(options.body);return response({job:{id:'job'}});};
 await citationTaskDialog({collection_id:2,collection:{name:'方向',active_branch_id:'b',branch_generation:4},year_from:2025,offset:100});
 const form=all(dialog).find(x=>x.tag==='form');await form.listeners.submit({preventDefault(){}});
 assert.equal(sent.collection_id,2);assert.equal(sent.depth,1);assert.equal(sent.lookback,0);assert.equal(sent.expected_branch_id,'b');assert.equal(sent.expected_branch_generation,4);assert.equal(sent.year_from,undefined);assert.match(text(form),/查看进度与结果/);
}));
test('单篇允许选择层数与年份，明确不默认下载PDF',async()=>setup(async({dialog})=>{
 let sent;globalThis.fetch=async(url,options)=>url==='/api/me'?response({user:{id:1}}):(sent=JSON.parse(options.body),response({job:{id:'j'}}));
 await citationTaskDialog({source_id:'https://openalex.org/W2',title:'Earlier'});
 assert.match(text(dialog),/不默认下载PDF/);field(dialog,'追溯层数').value='3';field(dialog,'向前追溯年数').value='10';
 await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});
 assert.equal(sent.depth,3);assert.equal(sent.lookback,10);assert.equal(sent.source_id,'https://openalex.org/W2');
}));
test('任务页显示额度恢复时间和逐项缺失原因',async()=>setup(async()=>{
 globalThis.fetch=async url=>url==='/api/me'?response({user:{id:1}}):response({job:{id:'j',owner:'reader',label:'方向',state:'waiting_quota',message:'来源额度不足',next_run:Date.now()/1000+3600,params:{depth:2,lookback:5,max_nodes:1000,max_edges:10000},roots:1,visited:2,seen_edges:3,new_edges:3,total:2},items:[{title:'Older',source_id:'https://openalex.org/W2',depth:1,phase:'metadata',state:'missing_year',reason:'年份未知'}]});
 const page=await citationJobsPage(new URLSearchParams('id=j'));assert.match(text(page),/等待额度恢复/);assert.match(text(page),/预计下次尝试/);assert.match(text(page),/年份待核对/);assert.ok(button(page,'暂停'));
}));
test('集合没有直接边时隐藏画布并提供可展开论文列表',async()=>setup(async()=>{
 globalThis.fetch=async()=>response({nodes:[],edges:[],collection:{name:'方向'},scope:'collection_relations',coverage_summary:{total:120,with_references:20},confirmed_internal_edges:0,coverage:'全集合核对',analysis_complete:true,isolated_items:[{id:'a',paper_id:'a',kind:'paper',title:'Paper A',year:2025,authors:[]}],isolated_offset:0,next_isolated_offset:100,pages:{relations:{next_offset:null}}});
 const panel=await citationPanel({collection_id:2});assert.equal(all(panel).find(n=>n.className==='citation-canvas').hidden,true);assert.ok(button(panel,'补齐本集合引用资料'));assert.ok(button(panel,'下一页未连通论文'));assert.ok(button(panel,'Paper A'));assert.match(text(panel),/没有可显示的直接引用/);
}));
test('图页接管新建任务后关闭弹窗，不跳转到任务列表',async()=>setup(async({dialog})=>{
 const {onCitationCreated}=await import('../../src/papertrail/static/citation-tasks.js');let received;
 const unsubscribe=onCitationCreated(value=>{received=value;return true;});
 globalThis.fetch=async url=>response(url==='/api/me'?{user:{id:1}}:{job:{id:'new-job'}});
 try{await citationTaskDialog({paper_id:'a'});await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});assert.equal(dialog.open,false);assert.equal(received.job.id,'new-job');assert.equal(received.target.paper_id,'a');}finally{unsubscribe();}
}));
test('图内检索与论文名开关可用，集合列表保留孤立论文',async()=>setup(async()=>{
 globalThis.fetch=async()=>response({nodes:[],edges:[],collection:{name:'方向'},scope:'collection_relations',isolated_items:[{id:'a',paper_id:'a',kind:'paper',title:'Paper A',authors:['Alice']}],pages:{},next_isolated_offset:null});
 const panel=await citationPanel({collection_id:2});assert.equal(field(panel,'显示论文名').checked,true);const find=field(panel,'查找图中论文');find.value='Alice';find.listeners.input();assert.match(text(panel),/找到1篇/);assert.ok(button(panel,'Paper A'));assert.equal(all(panel).find(n=>n.className==='citation-canvas').hidden,true);
}));
test('引用者补全弹框独立选择年份和层数，提交incoming且不使用Crossref',async()=>setup(async({dialog})=>{
 let sent;globalThis.fetch=async(url,options)=>url==='/api/me'?response({user:{id:1}}):(sent=JSON.parse(options.body),response({job:{id:'incoming'}}));
 await citationTaskDialog({paper_id:'a',direction:'incoming',year:2023,title:'Target'});
 assert.match(text(dialog),/补齐引用它的论文/);assert.equal(field(dialog,'向前追溯年数'),undefined);
 field(dialog,'引用者开始年份').value='2024';field(dialog,'引用者结束年份').value='2026';field(dialog,'追溯层数').value='2';
 await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});
 assert.equal(sent.direction,'incoming');assert.equal(sent.year_from,2024);assert.equal(sent.year_to,2026);assert.equal(sent.depth,2);assert.equal(sent.crossref,false);
}));

import {admissionDialog,admissionPage,disposeAdmissions,promoteGraphNode,onAdmissionCreated} from '../../src/papertrail/static/admission.js';
test('未登录不创建收录申请',async()=>setup(async({toast})=>{
 let calls=0;globalThis.fetch=async()=>{calls++;return response({user:null});};await admissionDialog({reference_source_id:'https://openalex.org/W2'});assert.equal(calls,1);assert.match(toast.textContent,/登录/);
}));
test('图中提交申请只传来源与说明，并可订阅当前图状态',async()=>setup(async({dialog})=>{
 let sent,observed;const stop=onAdmissionCreated(value=>{observed=value;});
 globalThis.fetch=async(url,options)=>url==='/api/me'?response({user:{id:1,role:'user'}}):(sent=JSON.parse(options.body),response({request:{id:'r',state:'pending'}}));
 try{await admissionDialog({id:'external:2',reference_source_id:'https://openalex.org/W2',title:'Untrusted title'});field(dialog,'收录申请说明').value='想阅读';await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});assert.equal(sent.source_id,'https://openalex.org/W2');assert.equal(sent.title,undefined);assert.equal(observed.request.id,'r');assert.match(text(dialog),/等待管理员核对/);}finally{stop();}
}));
test('管理员收录审核需要理由，批准仅调用队列接口',async()=>setup(async({dialog})=>{
 let sent;const item={id:'r',title:'Reference',state:'pending',source_id:'https://openalex.org/W2',applicants:[{username:'reader',note:'申请'}],history:[]};
 globalThis.fetch=async(url,options)=>{if(url==='/api/me')return response({user:{id:2,role:'admin'}});if(options?.body){sent=JSON.parse(options.body);return response({request:item});}return response({items:[item]});};
 try{const page=await admissionPage(true);await button(page,'核对并批准').listeners.click();field(dialog,'收录审核理由').value='核对通过';await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});assert.equal(sent.action,'approve');assert.equal(sent.reason,'核对通过');assert.equal(dialog.open,false);}finally{disposeAdmissions();}
}));
test('主库身份提升保留展开关系并消除外部重复点',()=>{
 const graph={nodes:[{id:'external:2',seed:true},{id:'p2'},{id:'p1'}],edges:[{id:'old',source:'p1',target:'external:2',evidence:[]},{id:'other',source:'external:2',target:'p1',evidence:[]}]};
 const result=promoteGraphNode(graph,'external:2',{id:'p2',kind:'paper',paper_id:'p2',title:'Resolved'});assert.equal(result.nodes.length,2);assert.equal(result.nodes.find(n=>n.id==='p2').seed,true);assert.equal(result.nodes.find(n=>n.id==='p2').title,'Resolved');assert.equal(result.edges.length,2);assert.ok(result.edges.every(e=>!e.source.startsWith('external:')&&!e.target.startsWith('external:')));
});
