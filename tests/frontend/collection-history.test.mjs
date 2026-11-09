import test from 'node:test';
import assert from 'node:assert/strict';
import {saveHistoryDialog,snapshotDialog,compareHistoryDialog,restoreHistoryDialog,historyPanel,workspaceChangesDialog} from '../../src/papertrail/static/collection-history.js';
import {buildBibliography} from '../../src/papertrail/static/bibliography-export.js';

class Element {
 constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.attributes={};this.value='';this.hidden=false;}
 setAttribute(k,v){this.attributes[k]=v;if(k==='value')this.value=String(v);}
 addEventListener(k,v){this.listeners[k]=v;}
 append(child){this.children.push(child);if(this.tag==='textarea'&&child.tag==='#text')this.value+=child.text;if(this.tag==='select'&&child.tag==='option'&&(this.children.length===1||'selected' in child.attributes))this.value=child.value;}
 replaceChildren(...values){this.children=values;}
 showModal(){this.open=true;}close(){this.open=false;}
}
const all=node=>[node,...(node.children||[]).filter(Boolean).flatMap(all)];
const text=node=>all(node).filter(n=>n.tag==='#text').map(n=>n.text).join(' ');
const find=(root,label)=>all(root).find(n=>n.tag==='button'&&text(n)===label);
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const c={id:7,name:'研究集',question:'Q',scope:'AI',revision:4};
const commit={id:'a'.repeat(32),number:1,message:'组会前',created:'2026-10-26T10:00:00Z',item_count:1};
async function setup(run){
 const saved={Node:globalThis.Node,document:globalThis.document,fetch:globalThis.fetch};
 const dialog=new Element('dialog'),toast=new Element('toast');
 globalThis.Node=Element;globalThis.document={createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('#text'),{text:String(t)}),getElementById:id=>id==='dialog'?dialog:toast};
 try{await run({dialog,toast});}finally{Object.assign(globalThis,saved);}
}

test('保存网络失败后重试复用token，说明改动则换token',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async(path,options)=>{calls.push(JSON.parse(options.body));throw Error('网络中断');};
 saveHistoryDialog(c,()=>{});all(dialog).find(n=>n.attributes.name==='message').value='阶段一';
 const form=all(dialog).find(n=>n.tag==='form');await form.listeners.submit({preventDefault(){}});await form.listeners.submit({preventDefault(){}});
 assert.equal(calls[0].request_token,calls[1].request_token);assert.equal(calls[0].expected_revision,4);assert.equal(dialog.open,true);
 all(dialog).find(n=>n.attributes.name==='message').value='改过说明';await form.listeners.submit({preventDefault(){}});
 assert.notEqual(calls[2].request_token,calls[0].request_token);
}));

test('409保留说明，提供刷新入口；无变化结果不冒充新增',async()=>setup(async({dialog,toast})=>{
 globalThis.fetch=async()=>({ok:false,status:409,json:async()=>({error:'工作区变化'})});
 let refresh=0;saveHistoryDialog(c,()=>refresh++);all(dialog).find(n=>n.attributes.name==='message').value='保留输入';
 await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});
 assert.equal(dialog.open,true);assert.equal(find(dialog,'关闭并刷新').hidden,false);assert.equal(refresh,0);
 globalThis.fetch=async()=>({ok:true,json:async()=>({changed:false,commit})});
 await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});assert.match(toast.textContent,/没有变化/);assert.equal(refresh,1);
}));

test('历史详情分页保持快照ID，固定书目和导出入口可用',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async path=>{calls.push(path);const offset=Number(new URL(path,'http://localhost').searchParams.get('offset'));return{ok:true,json:async()=>({collection:c,commit,items:[{title:offset?'末页书目':'保存时题名',year:2025,entry_reason:'旧备注',source_record_id:'https://example.org'}],missing_count:0,total:21,offset,limit:20})};};
 let exported;snapshotDialog(c,commit,x=>exported=x);await flush();assert.match(text(dialog),/保存时题名/);assert.match(text(dialog),/旧备注/);
 await find(dialog,'下一页').listeners.click();await flush();assert.match(text(dialog),/末页书目/);assert.ok(calls[1].includes('offset=20'));assert.ok(calls[1].includes(commit.id));
 await find(dialog,'导出这一版').listeners.click();assert.equal(exported.id,commit.id);assert.ok(all(dialog).every(n=>n!==null));
}));

test('比较展示变化和具体书目字段，选择历史目标发送真实ID',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async path=>{calls.push(path);return{ok:true,json:async()=>({target:{label:'当前整理'},counts:{added:0,removed:0,modified:1},profile_changes:[],items:[{title:'新题名',kind:'modified',fields:['metadata'],metadata_changes:[{field:'title',before:'旧题名',after:'新题名'}]}],offset:0,limit:20,total:1})};};
 const other={...commit,id:'b'.repeat(32),number:2};compareHistoryDialog(c,commit,[commit,other]);await flush();assert.match(text(dialog),/旧题名.*新题名/);
 const select=all(dialog).find(n=>n.tag==='select');select.value=other.id;select.listeners.change();await flush();assert.ok(calls[1].includes('to='+other.id));
}));

test('缺失公共成员时只解释，不能提交半次恢复',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async path=>{calls.push(path);return{ok:true,json:async()=>({missing_count:2})};};
 await restoreHistoryDialog(c,commit,()=>{});assert.match(text(dialog),/先在数据管理中恢复/);assert.equal(find(dialog,'确认保存'),undefined);assert.equal(calls.length,1);
}));

test('恢复预览告知保护记录，写入使用预览时修订和目标ID',async()=>setup(async({dialog})=>{
 let payload;globalThis.fetch=async(path,options)=>{if(!options.method)return{ok:true,json:async()=>({collection:{...c,revision:8},counts:{added:0,removed:1,modified:0},will_preserve_current:true})};payload=JSON.parse(options.body);return{ok:true,json:async()=>({changed:true,commit:{...commit,number:3},preserved:{...commit,number:2}})};};
 await restoreHistoryDialog(c,commit,()=>{});assert.match(text(dialog),/先自动保存/);
 await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});assert.equal(payload.expected_revision,8);assert.equal(payload.commit_id,commit.id);
}));

test('历史清单保留备注，CSV防公式、BibTeX结构转义仍生效',()=>{
 const collection={name:'研究集',scope:'AI',snapshot:commit.id,items:[{paper_id:'p',title:'保存时题名',entry_reason:'=危险前缀',version:'arXiv · v2'}]};
 const csv=buildBibliography(collection,'csv');assert.match(csv.content,/备注/);assert.match(csv.content,/'=危险前缀/);assert.match(csv.content,/保存时题名/);
 assert.match(buildBibliography(collection,'bib').content,/备注：=危险前缀/);
});


test('首次保存前的改动入口说明完整范围，不伪造提交',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async path=>{calls.push(path);return{ok:true,json:async()=>({collection:{...c,paper_count:2},head:null,items:[]})};};
 await workspaceChangesDialog(c,()=>{});assert.match(text(dialog),/当前2篇论文/);assert.ok(find(dialog,'保存第一个研究阶段'));assert.equal(calls.length,1);
}));

test('Git图只连真实双亲，恢复不伪装成回退，分页外父节点留续线',async()=>{
 const {historyLayout}=await import('../../src/papertrail/static/history-graph.js');
 const model=historyLayout([{id:'c',number:3,created_branch_id:'main',parent_id:'a',merge_parent_id:'b',restored_from:'old'},{id:'b',number:2,created_branch_id:'side',parent_id:'a'},{id:'a',number:1,created_branch_id:'main',parent_id:'outside'}]);
 assert.equal(model.edges.length,4);assert.equal(model.edges.filter(e=>e.visible).length,3);assert.equal(model.edges.some(e=>e.to==='old'),false);assert.notEqual(model.nodes[0].x,model.nodes[1].x);
});
test('选择历史节点保留五项操作，导出绑定选中版本，范围和分页保持入口',async()=>setup(async()=>{
 const old={...commit,id:'old',number:1},latest={...commit,id:'new',number:2,parent_id:'old',parent_number:1,message:'新阶段'};
 let exported,scope,page;
 const panel=historyPanel({collection:c,head:latest,items:[latest,old],branches:[],scope:'all',total:21,offset:0,limit:20},{onSaved(){},onWorkspace(){},onExport:x=>exported=x,onScope:x=>scope=x,onPage:x=>page=x});
 for(const name of ['查看保存内容','比较变化','从此阶段建分支','恢复为新历史','导出这一版'])assert.ok(find(panel,name));
 const nodes=all(panel).filter(n=>n.attributes.class==='history-node'||n.className==='history-node');
 await nodes[1].listeners.click();await find(panel,'导出这一版').listeners.click();assert.equal(exported.id,'old');
 const select=all(panel).find(n=>n.attributes['aria-label']==='历史图范围');select.value='active';select.listeners.change();assert.equal(scope,'active');await find(panel,'下一页').listeners.click();assert.equal(page,20);
}));
