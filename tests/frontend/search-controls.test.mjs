import test from 'node:test';
import assert from 'node:assert/strict';
import {highlighted} from '../../src/papertrail/static/search-highlight.js';
import {searchFilters,searchControls,searchPageOptions,searchBackendNotice,sortLabel} from '../../src/papertrail/static/search-controls.js';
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
 const saved={Node:globalThis.Node,document:globalThis.document,fetch:globalThis.fetch};const dialog=new Element('dialog'),toast=new Element('toast');
 globalThis.Node=Element;globalThis.document={createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('#text'),{text:String(t)}),getElementById:id=>id==='dialog'?dialog:toast};
 try{await run({dialog,toast});}finally{Object.assign(globalThis,saved);}
}


test('旧年份链接规范化，新的范围与排序可保留在路由',()=>{
 const f=searchFilters(new URLSearchParams('q=graph&year=2025&field=title&sort=cited'));
 assert.equal(f.year_from,'2025');assert.equal(f.year_to,'2025');assert.equal(f.field,'title');assert.equal(f.sort,'cited');assert.equal('year' in f,false);
});
test('年份来自实际数据，提交范围、字段和排序时回第一页',async()=>setup(async()=>{
 let sent;const f=searchFilters(new URLSearchParams('q=graph'));
 const form=searchControls(f,{available_years:[{year:2025},{year:2024}],sort:'relevance',facets:[]},v=>{sent=v;});
 assert.equal(input(form,'结果排序').value,'');
 const years=all(input(form,'开始年份')).filter(x=>x.tag==='option').map(x=>x.value);
 assert.deepEqual(years,['','2025','2024']);
 input(form,'开始年份').value='2024';input(form,'结束年份').value='2025';input(form,'检索范围').value='author';input(form,'结果排序').value='cited';
 form.listeners.submit({preventDefault(){}});assert.equal(sent.year_from,'2024');assert.equal(sent.year_to,'2025');assert.equal(sent.sort,'cited');assert.equal(sent.field,'author');assert.equal(sent.offset,0);
 assert.match(text(form),/未知排在已观测的0次之后/);assert.match(sortLabel('relevance'),/词面/);
}));
test('清空筛选不残留旧年份或条件',async()=>setup(async()=>{
 let sent;const f=searchFilters(new URLSearchParams('q=graph&year=2025&ccf=A'));
 const form=searchControls(f,{facets:[]},v=>{sent=v;});await button(form,'清空筛选').listeners.click();
 assert.ok(Object.values(sent).every(v=>v===''));assert.equal(sent.year_from,'');assert.equal(sent.year_to,'');
}));


test('更多筛选默认折叠，带有效条件的链接自动展开',async()=>setup(async()=>{
 const clean=searchControls(searchFilters(new URLSearchParams()),{facets:[]},()=>{});
 const advanced=all(clean).find(n=>n.tag==='details'&&text(n).includes('更多筛选'));
 assert.equal('open' in advanced.attributes,false);
 const active=searchControls(searchFilters(new URLSearchParams('ccf=A')),{facets:[]},()=>{});
 assert.equal(all(active).find(n=>n.tag==='details'&&text(n).includes('更多筛选')).attributes.open,true);
}));

test('生效筛选可见且单独移除只重置该项和页码，匹配任一时高级条件展开',async()=>setup(async()=>{
 let sent;const form=searchControls(searchFilters(new URLSearchParams('year_from=2025&ccf=unconfirmed&match=any')),{facets:[]},v=>sent=v);
 assert.match(text(form),/无已确认等级/);assert.match(text(form),/任一关键词/);
 await button(form,'起年：2025 ×').listeners.click();assert.deepEqual(sent,{year_from:'',offset:0});
 assert.equal(all(form).find(n=>n.tag==='details'&&text(n).includes('更多筛选')).attributes.open,true);
}));

test('显式引擎随查询提交，未配置时禁用OpenSearch',async()=>setup(async()=>{
 let sent;
 const filters=searchFilters(new URLSearchParams('q=model&ccf=B&backend=opensearch&page_backend=sqlite'));
 assert.equal(filters.backend,'opensearch');
 assert.equal('page_backend' in filters,false);
 const form=searchControls(filters,{search_backend_configured:true},value=>{sent=value;});
 const select=input(form,'搜索引擎');
 assert.equal(select.value,'opensearch');
 select.value='sqlite';
 form.listeners.submit({preventDefault(){}});
 assert.equal(sent.backend,'sqlite');
 assert.equal(sent.q,'model');
 assert.equal(sent.ccf,'B');
 assert.equal(sent.offset,0);
 const defaultForm=searchControls(searchFilters(new URLSearchParams()),{},()=>{});
 const unavailable=all(input(defaultForm,'搜索引擎')).find(node=>node.value==='opensearch');
 assert.equal(unavailable.attributes.disabled,true);
}));

test('临时回退跟随分页，保留用户选定的引擎',()=>{
 assert.deepEqual(searchPageOptions({backend_fallback:'deep_page'},20),{offset:20,page_backend:'sqlite'});
 assert.deepEqual(searchPageOptions({backend_fallback:'doi'},20),{offset:20,page_backend:''});
 assert.deepEqual(searchPageOptions({result_backend:'opensearch'},20),{offset:20,page_backend:'opensearch'});
 assert.match(searchBackendNotice({backend_fallback:'index_pending'}),/索引尚未建好或正在同步/);
});

test('缺失高亮时仍显示题名，已有高亮保留',async()=>setup(async()=>{
 assert.equal(highlighted([{text:'',match:false}],'Mach-Mind-4-Flash Technical Report'),'Mach-Mind-4-Flash Technical Report');
 const parts=highlighted([{text:'Model',match:true},{text:' Training',match:false}], 'Fallback');
 assert.equal(parts[0].tag,'mark');
 assert.equal(text(parts[0]),'Model');
 assert.equal(parts[1],' Training');
}));
