import test from 'node:test';
import assert from 'node:assert/strict';
import {createBranchDialog,branchesDialog,mergeDialog,branchToolbar,deleteBranchDialog} from '../../src/papertrail/static/collection-branches.js';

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
const c={id:7,name:'研究集',revision:10,active_branch_id:'main',active_branch_name:'主线',branch_generation:2};
const stage={id:'k1',number:1,message:'起点'};
const directory={collection:c,items:[{id:'main',name:'主线',active:true,head:stage,paper_count:2},{id:'branch',name:'方向A',active:false,head:{...stage,id:'k2',number:2},paper_count:2,has_draft_changes:false}]};
const conflict={id:'conflict1',title:'Paper <script>',field:'note',key:'p1',base:'旧备注',ours:'主线意见',theirs:'A意见',custom_allowed:true};
const preview={collection:{...c,revision:11},source:{id:'branch',name:'方向A'},ours:stage,theirs:{...stage,number:2},base:stage,mode:'merge',preview_token:'pin',counts:{added:0,removed:0,modified:1},result_count:2,conflict_count:1,unresolved_count:1,conflicts:[conflict],changes:[],change_total:0,profile_changes:[],missing_count:0,offset:0,limit:20,will_preserve_current:true};
const response=x=>({ok:true,json:async()=>x});
async function setup(run){
 const saved={Node:globalThis.Node,document:globalThis.document,fetch:globalThis.fetch};const dialog=new Element('dialog'),toast=new Element('toast');
 globalThis.Node=Element;globalThis.document={createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('#text'),{text:String(t)}),getElementById:id=>id==='dialog'?dialog:toast};
 try{await run({dialog,toast});}finally{Object.assign(globalThis,saved);}
}
async function openPreview(dialog){await mergeDialog(c,()=>{});input(dialog,'合入的研究分支').value='branch';await button(dialog,'开始预览合并').listeners.click();}

test('创建分支绑定阶段与修订，失败重试保持token，未提交整理保留提示明确',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async(path,options)=>{calls.push({path,data:JSON.parse(options.body)});throw Error('模拟网络中断');};
 await createBranchDialog(c,stage,()=>{});input(dialog,'branch_name').value='新方向';assert.match(text(dialog),/自动保留在原分支/);
 const form=all(dialog).find(x=>x.tag==='form');await form.listeners.submit({preventDefault(){}});await form.listeners.submit({preventDefault(){}});
 assert.equal(calls[0].data.commit_id,'k1');assert.equal(calls[0].data.checkout,true);assert.equal(calls[0].data.expected_revision,10);assert.equal(calls[0].data.request_token,calls[1].data.request_token);
 assert.equal(dialog.open,true);
}));

test('无保存阶段不能伪造起点，管理分支只读打开',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async path=>{calls.push(path);return response(path.startsWith('/api/collection-history')?{collection:c,head:null}:directory);};
 await assert.rejects(()=>createBranchDialog(c,null,()=>{}),/先保存/);
 await branchesDialog(c,()=>{});assert.match(text(dialog),/方向A/);assert.ok(calls.every(x=>typeof x==='string'));assert.ok(button(dialog,'切换到「方向A」'));
}));

test('冲突未处理不能进入最终预览；自定义备注核对后才允许写入',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async(path,options={})=>{calls.push({path,data:options.body&&JSON.parse(options.body)});
 if(path==='/api/collection-branches/check')return response({...preview,unresolved_count:0,conflicts:[{...conflict,resolved:true}]});
 if(path==='/api/collection-branches/merge')return response({changed:true,mode:'merge',commit:{number:4},preserved:{number:3}});
 return response(path.includes('/preview?')?preview:directory);};
 await openPreview(dialog);await button(dialog,'预览最终合并结果').listeners.click();assert.equal(calls.some(x=>x.path.endsWith('/check')),false);
 const select=input(dialog,'冲突选择：Paper <script>／备注');select.value='custom';select.listeners.change();
 const custom=input(dialog,'自定义：Paper <script>／备注');custom.value='综合意见';custom.listeners.input();
 await button(dialog,'预览最终合并结果').listeners.click();assert.equal(calls.some(x=>x.path.endsWith('/merge')),false);assert.match(text(dialog),/自动保存为保护阶段/);
 await button(dialog,'确认合并').listeners.click();const payload=calls.find(x=>x.path.endsWith('/merge')).data;
 assert.equal(payload.expected_revision,11);assert.deepEqual(payload.resolutions,{conflict1:{choice:'custom',value:'综合意见'}});
 assert.equal(payload.preview_token,'pin');assert.equal(dialog.open,false);
}));

test('冲突翻页保留已填选择，新响应换了预览标识则拒绝继续',async()=>setup(async({dialog})=>{
 let changed=false;globalThis.fetch=async path=>{
 if(!path.includes('/preview?'))return response(directory);
 const offset=Number(new URL(path,'http://localhost').searchParams.get('offset'));
 return response({...preview,conflict_count:2,limit:1,offset,preview_token:changed?'new-pin':'pin',conflicts:[offset?{...conflict,id:'conflict2',title:'另一篇'}:conflict]});};
 await openPreview(dialog);let select=input(dialog,'冲突选择：Paper <script>／备注');select.value='ours';select.listeners.change();
 await button(dialog,'下一页冲突').listeners.click();await button(dialog,'上一页冲突').listeners.click();assert.equal(input(dialog,'冲突选择：Paper <script>／备注').value,'ours');
 changed=true;await button(dialog,'下一页冲突').listeners.click();assert.match(text(dialog),/分支已变化/);assert.ok(button(dialog,'重新预览（重选冲突）'));
}));

test('最终确认网络失败可重试且不重复生成请求，409保留界面供重读',async()=>setup(async({dialog})=>{
 const payloads=[];globalThis.fetch=async(path,options={})=>{
 if(path.endsWith('/merge')){payloads.push(JSON.parse(options.body));throw Error('响应丢失');}
 if(path.endsWith('/check'))return response({...preview,conflict_count:0,conflicts:[],unresolved_count:0});
 return response(path.includes('/preview?')?{...preview,conflict_count:0,conflicts:[]}:directory);};
 await openPreview(dialog);await button(dialog,'预览最终合并结果').listeners.click();await button(dialog,'确认合并').listeners.click();await button(dialog,'确认合并').listeners.click();
 assert.equal(payloads[0].request_token,payloads[1].request_token);assert.equal(dialog.open,true);
}));

test('已合入无需重复写入，缺失结果不能确认合并',async()=>setup(async({dialog})=>{
 globalThis.fetch=async path=>response(path.includes('/preview?')?{...preview,mode:'up_to_date',conflict_count:0,conflicts:[]}:directory);
 await openPreview(dialog);assert.match(text(dialog),/已经合入/);assert.equal(button(dialog,'预览最终合并结果'),undefined);
 globalThis.fetch=async path=>response(path.endsWith('/check')?{...preview,conflict_count:0,conflicts:[],missing_count:1}:path.includes('/preview?')?{...preview,conflict_count:0,conflicts:[]}:directory);
 await openPreview(dialog);await button(dialog,'预览最终合并结果').listeners.click();assert.equal(button(dialog,'确认合并').disabled,true);assert.match(text(dialog),/公共论文已移除/);
}));


test('主线及当前分支没有删除按钮，其他分支可进入范围确认',async()=>setup(async({dialog})=>{
 globalThis.fetch=async()=>response({...directory,items:directory.items.map(b=>({...b,is_main:b.id==='main'}))});
 await branchesDialog(c,()=>{});assert.equal(button(dialog,'删除「主线」'),undefined);assert.ok(button(dialog,'删除「方向A」'));
 assert.match(text(dialog),/主分支，不能删除/);
 globalThis.fetch=async()=>response({...directory,items:directory.items.map(b=>({...b,is_main:b.id==='main',active:b.id==='branch'}))});
 await branchesDialog(c,()=>{});assert.equal(button(dialog,'删除「方向A」'),undefined);assert.match(text(dialog),/删除前请先切换/);
}));

test('删除先只读预览，说明未保存笔记与历史边界，确认重试保持token',async()=>setup(async({dialog})=>{
 const calls=[];globalThis.fetch=async(path,options={})=>{calls.push({path,data:options.body&&JSON.parse(options.body)});
 if(options.body)throw Object.assign(Error('分支状态已变化'),{status:409});
 return response({collection:c,branch:{id:'branch',name:'方向A'},paper_count:2,has_unsaved_changes:true,exclusive_stages:1,preview_token:'delete-pin'});};
 await deleteBranchDialog(c,{id:'branch'},()=>{});
 assert.equal(calls.length,1);assert.match(text(dialog),/无法找回/);assert.match(text(dialog),/已保存阶段和已合并历史保留/);
 input(dialog,'confirmation_name').value='方向A';const form=all(dialog).find(x=>x.tag==='form');
 await form.listeners.submit({preventDefault(){}});await form.listeners.submit({preventDefault(){}});
 assert.equal(calls[1].data.preview_token,'delete-pin');assert.equal(calls[1].data.expected_revision,10);
 assert.equal(calls[1].data.request_token,calls[2].data.request_token);assert.equal(calls[1].data.confirmation_name,'方向A');
 assert.equal(dialog.open,true);assert.ok(button(dialog,'关闭并刷新'));
}));
