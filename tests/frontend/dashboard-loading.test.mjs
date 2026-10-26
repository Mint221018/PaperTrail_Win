import test from 'node:test';
import assert from 'node:assert/strict';
import {adminPage, pollingDelay, statisticsCaption} from '../../src/papertrail/static/admin.js';

class Element {
  constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.attributes={};this.isConnected=true;}
  setAttribute(key,value){this.attributes[key]=value;if(key==='value')this.value=value;}
  addEventListener(key,handler){this.listeners[key]=handler;}
  append(child){this.children.push(child);}
  replaceChildren(...nodes){this.children=nodes;}
}
const elements=node=>[node,...(node.children||[]).flatMap(elements)];
const text=node=>elements(node).filter(n=>n.tag==='#text').map(n=>n.text).join(' ');
const response=value=>({ok:true,json:async()=>value});
const flush=()=>new Promise(resolve=>setImmediate(resolve));

async function withDom(path,run){
  const old={Node:globalThis.Node,document:globalThis.document,location:globalThis.location,fetch:globalThis.fetch,setTimeout:globalThis.setTimeout};
  const timers=[];
  globalThis.Node=Element;
  globalThis.location={hash:'#'+path};
  globalThis.document={hidden:false,createElement:tag=>new Element(tag),createTextNode:text=>Object.assign(new Element('#text'),{text}),getElementById:()=>({open:false})};
  globalThis.setTimeout=(callback,delay)=>{timers.push({callback,delay});return timers.length;};
  try{await run(timers);}finally{Object.assign(globalThis,old);}
}

test('执行记录框架先显示，重复刷新合并请求且不访问全量概览',async()=>withDom('admin/history',async()=>{
  const calls=[];let release;
  globalThis.fetch=path=>{calls.push(path);return new Promise(resolve=>{release=resolve;});};
  const page=await adminPage('admin/history',{role:'admin'});
  assert.match(text(page),/执行记录/);assert.match(text(page),/正在加载当前页面/);
  const refresh=elements(page).find(n=>n.tag==='button'&&text(n)==='刷新状态');
  const first=refresh.listeners.click(),second=refresh.listeners.click();
  assert.equal(calls.length,1);
  assert.match(calls[0],/^\/api\/admin\/history\?/);
  release(response({items:[],total:0,offset:0,limit:15,has_running:false}));
  await Promise.all([first,second]);await flush();
  assert.equal(calls.some(p=>p.includes('/overview')),false);
  assert.doesNotMatch(text(page),/正在加载当前页面/);
}));

test('数据管理只请求自己的分页接口，不先等待概览或统计',async()=>withDom('admin/data',async()=>{
  const calls=[];
  globalThis.fetch=async path=>{
    calls.push(path);
    return response(path.startsWith('/api/admin/data-papers')?{items:[],total:0}:{items:[],plans:[],paper_count:0,total:0,offset:0});
  };
  const page=await adminPage('admin/data',{role:'admin'});await flush();
  assert.match(text(page),/论文与文件管理/);
  assert.equal(calls.length,2);
  assert.equal(calls.every(p=>p.startsWith('/api/admin/data')),true);
}));

test('后台统计未返回时概览仍可显示论文数量与操作',async()=>withDom('admin',async()=>{
  const calls=[];
  globalThis.fetch=path=>{
    calls.push(path);
    if(path.endsWith('/statistics'))return new Promise(()=>{});
    return Promise.resolve(response({paper_count:123,pending_feedback:0,plans:[],active_tasks:{total:0},has_running:false}));
  };
  const page=await adminPage('admin',{role:'admin'});await flush();
  assert.match(text(page),/123篇/);
  assert.match(text(page),/后台准备/);
  assert.ok(elements(page).some(n=>n.tag==='button'&&text(n)==='刷新状态'));
  assert.deepEqual(calls,['/api/admin/summary','/api/admin/statistics']);
}));

test('隐藏页面停止轮询请求，空闲时降低刷新频率',async()=>withDom('admin/history',async timers=>{
  let calls=0;
  globalThis.fetch=async()=>{calls++;return response({items:[],total:0,offset:0,limit:15,has_running:false});};
  await adminPage('admin/history',{role:'admin'});await flush();
  document.hidden=true;
  await timers[0].callback();
  assert.equal(calls,1);
  assert.equal(timers.at(-1).delay,30000);
  assert.equal(pollingDelay(true),5000);assert.equal(pollingDelay(false),30000);
}));

test('统计未知不显示为零，旧结果标明截至时间及更新状态',()=>{
  assert.match(statisticsCaption({value:null}),/尚无结果/);
  assert.match(statisticsCaption({observed_at:100,refreshing:true}),/正在后台更新/);
  assert.match(statisticsCaption({observed_at:100}),/统计截至/);
});
