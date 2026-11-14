import test from 'node:test';
import assert from 'node:assert/strict';
import {editCollectionDialog,editEntryDialog,removeEntryDialog,workspacePanel,selectedVersionLabel,collectionNavigation} from '../../src/papertrail/static/collection-workspace.js';

class Element {
  constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.attributes={};this.value='';this.hidden=false;}
  setAttribute(k,v){this.attributes[k]=v;if(k==='value')this.value=String(v);}
  addEventListener(k,v){this.listeners[k]=v;}
  append(child){this.children.push(child);if(this.tag==='textarea'&&child.tag==='#text')this.value+=child.text;if(this.tag==='select'&&child.tag==='option'&&(this.children.length===1||'selected' in child.attributes))this.value=child.value;}
  replaceChildren(...values){this.children=values;}
  showModal(){this.open=true;}
  close(){this.open=false;}
  focus(){}
}
const all=node=>[node,...(node.children||[]).flatMap(all)];
const text=node=>all(node).filter(n=>n.tag==='#text').map(n=>n.text).join(' ');
const find=(root,label)=>all(root).find(n=>n.tag==='button'&&text(n)===label);
const c={id:7,name:'安全 <研究>',question:'问题',scope:'范围',revision:4};
const p={paper_id:'p1',title:'Paper <script>',entry_status:'included',entry_reason:'证据',selected_version:'v2',selected_version_registered:true,
 selected_version_info:{id:'v2',label:'arXiv · v2'},version_options:[{id:'v2',label:'arXiv · v2'}]};
async function setup(run){
 const saved={Node:globalThis.Node,document:globalThis.document,fetch:globalThis.fetch,localStorage:globalThis.localStorage};
 const dialog=new Element('dialog'),toast=new Element('toast');let reads=0;
 globalThis.Node=Element;
 globalThis.document={createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('#text'),{text:String(t)}),getElementById:id=>id==='dialog'?dialog:toast};
 globalThis.localStorage={getItem:()=>{reads++;return JSON.stringify({7:{question:'旧问题',scope:'旧范围'}});}};
 try{await run({dialog,toast,reads:()=>reads});}finally{Object.assign(globalThis,saved);}
}

test('研究信息服务端保存，旧浏览器备注只在明确点击后填入',async()=>setup(async({dialog,reads})=>{
 const calls=[];globalThis.fetch=async(path,options)=>{calls.push({path,data:JSON.parse(options.body)});return {ok:true,json:async()=>({saved:true})};};
 let refreshed=0;editCollectionDialog(c,()=>refreshed++);assert.equal(reads(),0);
 await find(dialog,'从此浏览器旧备注填入（需自行核对归属）').listeners.click();assert.equal(reads(),1);assert.equal(calls.length,0);
 await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});
 assert.equal(calls[0].path,'/api/collection-workspace');assert.equal(calls[0].data.expected_revision,4);
 assert.equal(calls[0].data.question,'旧问题');assert.equal(calls[0].data.scope,'旧范围');assert.equal(refreshed,1);
}));

test('409保留输入并提示刷新，不伪装保存成功',async()=>setup(async({dialog})=>{
 globalThis.fetch=async()=>({ok:false,status:409,json:async()=>({error:'已发生变化',code:'workspace_conflict'})});
 editCollectionDialog(c,()=>{throw Error('不得自动刷新');});
 const form=all(dialog).find(n=>n.tag==='form');await form.listeners.submit({preventDefault(){}});
 assert.equal(dialog.open,true);assert.equal(all(dialog).find(n=>n.attributes.role==='alert').textContent,'已发生变化');
 assert.equal(find(dialog,'关闭并刷新工作区').hidden,false);assert.equal(all(dialog).find(n=>n.attributes.name==='question').value,'问题');
}));

test('条目仅提交可选备注与真实版本ID，不再提交筛选状态',async()=>setup(async({dialog})=>{
 let payload;globalThis.fetch=async(path,options)=>{payload=JSON.parse(options.body);return{ok:true,json:async()=>({saved:true})};};
 editEntryDialog(c,p,()=>{});await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});
 assert.equal(payload.selected_version,'v2');assert.equal('status' in payload,false);assert.equal(all(dialog).some(n=>n.attributes['aria-label']==='条目筛选状态'),false);assert.equal(payload.reason,'证据');
 assert.equal(selectedVersionLabel({}), '未固定文件版本');
 assert.match(selectedVersionLabel({...p,selected_version_registered:false}),/登记已移除/);
}));

test('移出需要显式确认，动作携带修订且不请求公共删除接口',async()=>setup(async({dialog})=>{
 const paths=[];globalThis.fetch=async(path,options)=>{paths.push([path,JSON.parse(options.body)]);return{ok:true,json:async()=>({saved:true})};};
 removeEntryDialog(c,p,()=>{});assert.equal(paths.length,0);
 await find(dialog,'确认从论文集移出').listeners.click();assert.deepEqual(paths[0],[ '/api/collection-entry',
 {collection_id:7,paper_id:'p1',action:'remove',expected_revision:4}]);
}));

test('工作区仅渲染本页，翻页保留集合上下文，不把外部题名当HTML',async()=>setup(async()=>{
 let offset;const page=workspacePanel({collection:c,items:[p],total:21,offset:0,limit:20},{onSaved(){},onPage:v=>offset=v,renderPaper:v=>new Element(v.title)});
 assert.equal(find(page,'上一页').disabled,true);assert.equal(find(page,'下一页').disabled,false);
 find(page,'下一页').listeners.click();assert.equal(offset,20);assert.match(text(page),/加入论文集即为集合成员/);assert.doesNotMatch(text(page),/待筛选|暂不纳入|处理理由/);
 assert.equal(all(page).filter(n=>n.tag==='Paper <script>').length,1);
}));


test('没有登记文件时不展示空下拉框，空备注也能保存',async()=>setup(async({dialog})=>{
 let payload;globalThis.fetch=async(path,options)=>{payload=JSON.parse(options.body);return{ok:true,json:async()=>({saved:true})};};
 editEntryDialog(c,{paper_id:'p2',title:'只有元数据',entry_reason:'',version_options:[]},()=>{});
 assert.equal(all(dialog).filter(n=>n.tag==='select').length,0);assert.match(text(dialog),/暂无可选文件版本/);
 await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});
 assert.equal(payload.reason,'');assert.equal(payload.selected_version,null);assert.equal('status' in payload,false);
}));

test('已经固定但登记被移除时保留原选项，保存备注不丢失版本',async()=>setup(async({dialog})=>{
 let payload;globalThis.fetch=async(path,options)=>{payload=JSON.parse(options.body);return{ok:true,json:async()=>({saved:true})};};
 editEntryDialog(c,{...p,version_options:[],selected_version_registered:false},()=>{});
 await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});assert.equal(payload.selected_version,'v2');
}));

test('论文集页可返回列表、继续检索或导出',async()=>setup(async()=>{
 const actions=[];const bar=collectionNavigation({onBack:()=>actions.push('collections'),onSearch:()=>actions.push('search'),onExport:()=>actions.push('export')});
 find(bar,'返回我的论文集').listeners.click();find(bar,'继续检索论文').listeners.click();find(bar,'导出研究资料').listeners.click();
 assert.deepEqual(actions,['collections','search','export']);
 const demo=collectionNavigation({onBack(){},onExport(){}});assert.ok(find(demo,'返回我的论文集'));assert.equal(find(demo,'继续检索论文'),undefined);
}));

test('DeepSeek 草稿先预览，可继续编辑后才保存',async()=>setup(async({dialog})=>{
 const calls=[];
 globalThis.fetch=async(path,options)=>{
   calls.push([path,JSON.parse(options.body)]);
   return {ok:true,json:async()=>({description:'AI 初稿',sample_count:4,paper_count:7})};
 };
 editCollectionDialog({...c,description:'已有简介',paper_count:7},()=>{});
 const input=all(dialog).find(n=>n.attributes.name==='description');
 await find(dialog,'用 DeepSeek 生成草稿').listeners.click();
 assert.equal(input.value,'已有简介');
 assert.deepEqual(calls,[['/api/collection-description/generate',{collection_id:7,expected_revision:4}]]);
 await find(dialog,'使用草稿').listeners.click();
 assert.equal(input.value,'AI 初稿');
 input.value='核对后的简介';
 await all(dialog).find(n=>n.tag==='form').listeners.submit({preventDefault(){}});
 assert.equal(calls[1][1].description,'核对后的简介');
}));
