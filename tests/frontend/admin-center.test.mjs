import test from 'node:test';
import assert from 'node:assert/strict';
import {updateCenter,startAction} from '../../src/papertrail/static/admin-center.js';
import {resultText,historyPage} from '../../src/papertrail/static/admin-history.js';
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.listeners={};this.attributes={};}
  setAttribute(key,value){this.attributes[key]=value;if(key==='value')this.value=value;}
  addEventListener(key,handler){this.listeners[key]=handler;}
  append(child){this.children.push(child);}
}
const elements=node=>[node,...(node.children||[]).flatMap(elements)];
function dom(){globalThis.Node=Element;globalThis.document={createElement:tag=>new Element(tag),createTextNode:text=>Object.assign(new Element('#text'),{text}),getElementById:()=>({})};}
test('更新中心常用动作只有更新与补齐，历史工具保持折叠且不自行启动',()=>{
  dom();let calls=0;globalThis.fetch=async()=>{calls++;throw new Error('不应请求');};
  const all=updateCenter({plans:[],groups:{},paper_count:0,preferences:['references'],yesterday:'2026-10-22'},async()=>{}).flatMap(elements);
  const buttons=all.filter(node=>node.tag==='button');
  assert.equal(buttons.filter(node=>node.children.some(child=>child.text==='更新最新论文')).length,1);
  assert.equal(buttons.filter(node=>node.children.some(child=>child.text==='补齐缺失资料')).length,1);
  assert.equal(calls,0);
  const tools=all.find(node=>node.tag==='details' && node.children.some(c=>c.tag==='summary' && c.children.some(t=>t.text?.includes('扩充工具'))));
  assert.equal(tools.attributes.open,undefined);
});
test('一键操作直接使用固定范围接口并跳转执行记录，不弹第二次启动确认',async()=>{
  dom();const previous=globalThis.fetch;const calls=[];globalThis.location={hash:''};
  globalThis.fetch=async(path,options)=>{calls.push([path,JSON.parse(options.body)]);return {ok:true,json:async()=>({key:'run:1',reused:false})};};
  try {await startAction('enrich',async()=>{});assert.deepEqual(calls,[['/api/admin/actions',{action:'enrich'}]]);assert.equal(location.hash,'#admin/history');}finally{globalThis.fetch=previous;}
});
test('历史未记录新增数不会显示为零，复用与缺项分别解释',()=>{
  const text=resultText({counts:{added:null,reused:30,missing:2}});
  assert.match(text,/新增数量未单独留存/);assert.match(text,/复用30项/);assert.match(text,/缺项2项/);assert.doesNotMatch(text,/新增0篇/);
});

test('执行记录筛选把来源和状态一起保存，翻页刷新仍沿用筛选',async()=>{
  dom();const previous=globalThis.fetch;const calls=[];
  globalThis.fetch=async path=>{calls.push(path);return {ok:true,json:async()=>({items:[],total:0,offset:0,limit:15})};};
  try {
    const filters={};let refreshed=0;
    const all=(await historyPage(filters,async()=>{refreshed++;})).flatMap(elements);
    all.find(n=>n.attributes['aria-label']==='来源或步骤').value='crossref';
    all.find(n=>n.attributes['aria-label']==='任务状态').value='paused';
    all.find(n=>n.attributes['aria-label']==='任务类型').value='';
    await all.find(n=>n.tag==='form').listeners.submit({preventDefault(){}});
    assert.equal(filters.source,'crossref');assert.equal(filters.state,'paused');assert.equal(refreshed,1);
    await historyPage(filters,async()=>{});assert.match(calls[1],/source=crossref/);
  }finally{globalThis.fetch=previous;}
});

test('空库直接提供全部计算机范围和起始年份，提交一次即可建库', async()=>{
  dom();globalThis.location={hash:''};const calls=[];
  const previous=globalThis.fetch;
  globalThis.fetch=async(path,options)=>{calls.push([path,JSON.parse(options.body)]);return {ok:true,json:async()=>({key:'sync:1',reused:false})};};
  try {
    const all=updateCenter({plans:[],groups:{'-1':'计算机相关（含次要主题）',0:'全部计算机',1702:'人工智能',1709:'人机交互'},paper_count:0,preferences:[],yesterday:'2026-10-22'},async()=>{}).flatMap(elements);
    const scope=all.find(n=>n.attributes['aria-label']==='建库研究范围');
    assert.equal(scope.children.length,4);scope.value='-1';
    all.find(n=>n.attributes['aria-label']==='起始年份').value='2020';
    all.find(n=>n.attributes['aria-label']==='历史入库完成后每日更新').checked=true;
    const form=all.find(n=>n.tag==='form' && elements(n).some(e=>e===scope));
    await form.listeners.submit({preventDefault(){}});
    assert.deepEqual(calls,[['/api/admin/establish',{group_id:-1,start_year:2020,sources:[],automatic:true}]]);
    assert.equal(location.hash,'#admin/history');
  } finally {globalThis.fetch=previous;}
});

test('日期可靠性提示不把来源元旦日期当成已核实日',async()=>{
  const {dateQualityCaption}=await import('../../src/papertrail/static/paper-detail.js');
  assert.match(dateQualityCaption({source_date:'2020-01-01',date_status:'possible_year_placeholder'}),/仅有年份精度/);
  assert.match(dateQualityCaption({}),/尚未独立核实/);
});

test('逐批记录按25条翻页，展示真实新增与归档位置',async()=>{
  dom();let content;
  const dialog={replaceChildren(...nodes){content=nodes;},showModal(){},close(){}};
  globalThis.document.getElementById=()=>dialog;
  const {batchDialog}=await import('../../src/papertrail/static/admin-history.js');
  const previous=globalThis.fetch,calls=[];
  globalThis.fetch=async path=>{calls.push(path);return {ok:true,json:async()=>({total:26,offset:0,limit:25,items:Array.from({length:25},(_,n)=>({id:n+1,day:'2020-01-01',state:'published',record_count:1000,page_count:10,result:{added:3,updated:997,local_raw:'data/ingest/openalex/test/raw',batch:'hdfs://host/papertrail/test'}}))})};};
  try {
    await batchDialog(7);
    let all=content.flatMap(elements);
    assert.match(all.filter(n=>n.tag==='#text').map(n=>n.text).join(' '),/单批入库不表示整段日期已抓取完整/);
    await all.find(n=>n.tag==='button'&&n.children.some(c=>c.text==='下一页')).listeners.click();
    assert.match(calls[1],/job=7&offset=25&limit=25/);
  } finally {globalThis.fetch=previous;}
});


test('发表日期按年份月份及明确元旦日期显示，不给年份补月日',async()=>{
  const {dateQualityCaption}=await import('../../src/papertrail/static/paper-detail.js');
  const year=dateQualityCaption({date_precision:'year',display_date:'2023年',source_date:'2023-01-01'});
  assert.match(year,/2023年/); assert.doesNotMatch(year,/01-01|1月1日/);
  assert.match(dateQualityCaption({date_precision:'month',display_date:'2023年6月'}),/具体日期未提供/);
  assert.match(dateQualityCaption({date_precision:'day',display_date:'2023年1月1日'}),/2023年1月1日/);
});

test('身份冲突独立解释，不把正常发布记成失败',()=>{
  const text=resultText({state:'complete',counts:{added:3,identity_conflicts:1}});
  assert.match(text,/新增3篇/);assert.match(text,/身份冲突1条，已隔离待核对/);
  assert.doesNotMatch(text,/失败/);
});
test('批次内可核对冲突两版题名，外部内容只作为文本展示',async()=>{
  dom();let content;
  const dialog={replaceChildren(...nodes){content=nodes;},showModal(){},close(){}};
  globalThis.document.getElementById=()=>dialog;
  const {batchDialog}=await import('../../src/papertrail/static/admin-history.js');
  const previous=globalThis.fetch;
  globalThis.fetch=async()=>({ok:true,json:async()=>({total:1,offset:0,limit:25,items:[{
    id:1,day:'2023-01-01',record_count:3,page_count:1,state:'published',
    result:{added:2,updated:0,quarantined:1,identity_conflicts:1,screening:{accept:2,exclude:0,review:1},
      identity_reviews:[{incoming_title:'<script>not executed</script>',source_id:'https://openalex.org/W1',
        incoming_doi:'10.1000/conflict',reason:'相同DOI题名不同',existing_papers:[{title:'库中另一篇论文',source_record_id:'https://openalex.org/W2'}]}]
    }
  }]})});
  try{
    await batchDialog(1);
    const all=content.flatMap(elements),text=all.filter(n=>n.tag==='#text').map(n=>n.text).join(' ');
    assert.match(text,/身份冲突1条/);assert.match(text,/库中另一篇论文/);
    assert.match(text,/<script>not executed<\/script>/);assert.equal(all.some(n=>n.tag==='script'),false);
    assert.equal(all.find(n=>n.tag==='details').attributes.open,undefined);
  }finally{globalThis.fetch=previous;}
});
