import test from 'node:test';
import assert from 'node:assert/strict';
import {namingDialog,namingSettingsPanel,namingState} from '../../src/papertrail/static/naming-admin.js';
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.attributes={};this.value='';this.open=false;this.isConnected=true;}
  setAttribute(k,v){this.attributes[k]=v;if(k==='value')this.value=String(v);}
  getAttribute(k){return this.attributes[k];}
  addEventListener(k,v){this.listeners[k]=v;}
  append(child){this.children.push(child);if(this.tag==='textarea'&&child.tag==='#text')this.value+=child.text;}
  replaceChildren(...children){this.children=children.map(c=>c instanceof Element?c:Object.assign(new Element('#text'),{text:String(c)}));}
  showModal(){this.open=true;}close(){this.open=false;}
  querySelectorAll(){return [];}
}
const all=node=>[node,...(node.children||[]).filter(Boolean).flatMap(all)];
const text=node=>all(node).filter(n=>n.tag==='#text').map(n=>n.text).join(' ');
const button=(node,label)=>all(node).find(n=>n.tag==='button'&&text(n)===label);
const input=(node,label)=>all(node).find(n=>n.attributes['aria-label']===label);
const response=value=>({ok:true,json:async()=>value});
const job={id:'release',state:'published'};
const topic={topic_no:0,label:'graph / retrieval',original_label:'graph / retrieval',summary:''};
const result={status:'ready',suggested_name:'图检索<script>',suggested_summary:'归纳样本中的图检索方法。',evidence_paper_ids:['p1'],review_note:'请人工核对。'};
const task={id:'task',state:'ready',model:'model',attempt:1,usage:{total_tokens:99},result};
const detail={...task,input:{material:{sample_count:1,member_count:20,sampling_description:'Synthetic sample',papers:[{paper_id:'p1',title:'A <script> paper',abstract:null}]}},raw_output:'{}',prompt_version:'v1',fingerprint:'test'};
async function setup(run){
  const saved=Object.fromEntries(['Node','document','fetch','setTimeout'].map(k=>[k,globalThis[k]]));
  const dialog=new Element('dialog'),toast=new Element('toast'),timers=[];
  globalThis.Node=Element;
  globalThis.document={createElement:tag=>new Element(tag),createTextNode:text=>Object.assign(new Element('#text'),{text:String(text)}),getElementById:id=>id==='dialog'?dialog:toast};
  globalThis.setTimeout=fn=>{timers.push(fn);};
  try{await run({dialog,toast,timers});}finally{Object.assign(globalThis,saved);}
}

test('命名设置折叠且不自动调用API；保存清空Key，验证单独手动执行',async()=>setup(async()=>{
  const calls=[];let revision=0;
  globalThis.fetch=async(path,options={})=>{
    const body=options.body&&JSON.parse(options.body);calls.push({path,body});
    if(body){if(path.endsWith('/verify'))return response({message:'连接成功',usage:{total_tokens:3}});revision++;return response({message:'已保存'});}
    return response({configured:revision>0,source:'管理员后台',hint:'••••test',model:'deepseek-flash',revision,
      sampling:{minimum:36,maximum:96,rate_percent:2,abstract_maximum:12,abstract_rate_percent:25}});
  };
  const root=namingSettingsPanel();assert.equal(calls.length,0);root.open=true;await root.listeners.toggle();assert.equal(calls.length,1);
  input(root,'DeepSeek API Key').value='sk-synthetic-test-key';
  const key=input(root,'DeepSeek API Key');await button(root,'保存配置').listeners.click();
  assert.equal(key.value,'');assert.equal(calls[1].body.key,'sk-synthetic-test-key');assert.equal(calls[1].body.expected_revision,0);
  assert.equal(calls.some(c=>c.path.endsWith('/verify')),false);
  await button(root,'测试已保存配置的连接').listeners.click();assert.equal(calls.at(-1).path,'/api/admin/naming/verify');
  assert.match(text(root),/2%抽取题名，至少36篇，最多96篇/);
  assert.match(text(root),/25%.*摘要，最多12篇/);
  assert.match(text(root),/Token/);assert.equal(text(root).includes('sk-synthetic-test-key'),false);
}));

test('建议和论文依据按文本展示，人工编辑后显式发布且不改成员',async()=>setup(async({dialog})=>{
  const calls=[];let publication=null;
  globalThis.fetch=async(path,options={})=>{
    const body=options.body&&JSON.parse(options.body);calls.push({path,body});
    if(path.endsWith('/publish')){publication={revision:1,label:body.label,summary:body.summary};return response({revision:1});}
    return response(path.includes('/detail?')?detail:{items:[task],publication,history:[]});
  };
  await namingDialog(job,topic,()=>{});
  assert.ok(calls.every(c=>!c.body));assert.equal(input(dialog,'建议论文集名称').value,result.suggested_name);
  assert.equal(all(dialog).some(n=>n.tag==='script'),false);assert.equal(all(dialog).some(n=>n.tag==='#text'&&n.text==='null'),false);assert.ok(button(dialog,'A <script> paper'));
  input(dialog,'建议论文集名称').value='人工核对的名称';input(dialog,'建议论文集简介').value='人工核对的简介。';
  await button(dialog,'确认发布名称与简介').listeners.click();
  const sent=calls.find(c=>c.path.endsWith('/publish')).body;
  assert.deepEqual(sent,{id:'task',label:'人工核对的名称',summary:'人工核对的简介。',expected_revision:0});
  assert.equal('paper_ids' in sent,false);
}));

test('后台轮询保留人工输入，关闭弹框后停止；完成后可再生成并继续刷新',async()=>setup(async({dialog,timers})=>{
  const calls=[];let items=[];
  globalThis.fetch=async(path,options={})=>{
    const body=options.body&&JSON.parse(options.body);calls.push({path,body});
    if(path.endsWith('/generate')){items=[{...task,state:'queued',result:null}];return response({task:items[0],reused:false});}
    return response(path.includes('/detail?')?detail:{items,publication:null,history:[]});
  };
  await namingDialog(job,topic,()=>{});
  input(dialog,'建议论文集名称').value='正在编辑';input(dialog,'建议论文集名称').listeners.input();
  await button(dialog,'生成名称与简介').listeners.click();
  items=[task];await timers.shift()();
  assert.equal(input(dialog,'建议论文集名称').value,'正在编辑');
  assert.ok(button(dialog,'查看并采用这次建议'));assert.ok(timers.length>0);
  dialog.close();const count=calls.length;await timers.shift()();assert.equal(calls.length,count);
}));

test('证据不足不能发布，生成失败保留原名称；ready状态不会冒充公开版本',async()=>setup(async({dialog})=>{
  const insufficient={...task,result:{...result,status:'insufficient_evidence',suggested_name:null,suggested_summary:null,evidence_paper_ids:[]}};
  globalThis.fetch=async path=>response(path.includes('/detail?')?{...detail,result:insufficient.result}:{items:[insufficient],publication:null,history:[]});
  await namingDialog({...job,state:'ready'},topic,()=>{});
  assert.equal(input(dialog,'建议论文集名称').value,topic.label);
  assert.equal(button(dialog,'确认名称与简介（随主题公开）').disabled,true);
  assert.match(namingState('waiting'),/等待来源/);
}));
