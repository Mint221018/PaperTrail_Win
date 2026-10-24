import test from 'node:test';
import assert from 'node:assert/strict';
import {dataManagement,lifecycleDialog,deleteTaskDialog,sizeText} from '../../src/papertrail/static/data-management.js';
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.attributes={};}
  setAttribute(key,value){this.attributes[key]=value;if(key==='value')this.value=value;if(key==='checked')this.checked=true;}
  addEventListener(key,handler){this.listeners[key]=handler;}
  append(child){this.children.push(child);}
}
const flatten=node=>[node,...(node.children||[]).flatMap(flatten)];
let dialogContent=[];
function dom(){globalThis.Node=Element;const dialog={replaceChildren(...nodes){dialogContent=nodes;},showModal(){},close(){}};globalThis.document={createElement:tag=>new Element(tag),createTextNode:text=>Object.assign(new Element('#text'),{text}),getElementById:()=>dialog};}
const texts=nodes=>nodes.flatMap(flatten).filter(n=>n.tag==='#text').map(n=>n.text).join(' ');
const buttonBy=(nodes,name)=>nodes.flatMap(flatten).find(n=>n.tag==='button'&&n.children.some(c=>c.text===name));

test('数据页只读加载，不自动删除；盘点按钮只创建预览',async()=>{
  dom();const previous=globalThis.fetch,calls=[];
  globalThis.fetch=async(path,options)=>{calls.push([path,options?.body?JSON.parse(options.body):null]);return {ok:true,json:async()=>path.startsWith('/api/admin/data-papers')?{items:[],total:0}:path==='/api/admin/data-preview'?{id:'sample'}:{items:[],plans:[],paper_count:0,total:0,offset:0,limit:20}};};
  try{
    const nodes=await dataManagement(async()=>{},{});
    assert.equal(calls.filter(c=>c[1]).length,0);
    await buttonBy(nodes,'先盘点并生成删除预览').listeners.click();
    assert.equal(calls.filter(c=>c[1]).length,1);
    assert.equal(calls.at(-1)[0],'/api/admin/data-preview');
    assert.match(texts(nodes),/原始响应.*HDFS\/Spark.*arXiv/);
  }finally{globalThis.fetch=previous;}
});

test('确认文字不匹配不发送删除；匹配后才确认已有清单',async()=>{
  dom();const previous=globalThis.fetch,calls=[];
  globalThis.fetch=async(path,options)=>{calls.push([path,options?.body?JSON.parse(options.body):null]);return {ok:true,json:async()=>({id:'op',kind:'data',state:'preview',summary:{papers:2},files:[],file_total:0,events:[]})};};
  try{
    await lifecycleDialog('op',async()=>{});
    await buttonBy(dialogContent,'确认删除，移至回收站').listeners.click();
    assert.equal(calls.filter(c=>c[1]).length,0);
    dialogContent.flatMap(flatten).find(n=>n.attributes['aria-label']==='确认数据操作').value='删除数据';
    await buttonBy(dialogContent,'确认删除，移至回收站').listeners.click();
    assert.deepEqual(calls.at(-1),['/api/admin/data-action',{id:'op',action:'confirm',confirmation:'删除数据'}]);
  }finally{globalThis.fetch=previous;}
});

test('任务回收仅有恢复，不提供误导性的文件永久清理',async()=>{
  dom();const previous=globalThis.fetch;
  globalThis.fetch=async()=>({ok:true,json:async()=>({kind:'task',state:'trashed',summary:{tasks:2,note:'论文文件保留'},files:[],file_total:0,events:[]})});
  try{await lifecycleDialog('task',async()=>{});assert.ok(buttonBy(dialogContent,'恢复'));assert.equal(buttonBy(dialogContent,'永久清理'),undefined);}finally{globalThis.fetch=previous;}
});

test('单独删除任务预览说明关联范围，未经输入确认不操作',async()=>{
  dom();const previous=globalThis.fetch,calls=[];
  globalThis.fetch=async(path,options)=>{calls.push([path,options]);return {ok:true,json:async()=>({count:2,note:'论文和PDF保留',tasks:[{kind:'sync',id:1},{kind:'enrichment',id:2}]})};};
  try{await deleteTaskDialog('sync:1',async()=>{});assert.match(texts(dialogContent),/共影响2个/);await buttonBy(dialogContent,'停止并删除任务').listeners.click();assert.equal(calls.length,1);}finally{globalThis.fetch=previous;}
});

test('大小显示为逻辑字节的统一单位',()=>{assert.equal(sizeText(1024),'1.0KiB');assert.equal(sizeText(1024**3),'1.0GiB');});
