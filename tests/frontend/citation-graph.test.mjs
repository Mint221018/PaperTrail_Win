import test from 'node:test';
import assert from 'node:assert/strict';
import {mergeGraph} from '../../src/papertrail/static/citation-graph.js';
import {highlighted} from '../../src/papertrail/static/search-highlight.js';
test('引用图合并去重且边端点必须存在，节点有硬上限',()=>{
 const a={nodes:[{id:'a'},{id:'b'}],edges:[{id:'a>b',source:'a',target:'b'}]};
 const b={nodes:[{id:'b'},{id:'c'},{id:'d'}],edges:[{id:'b>c',source:'b',target:'c'},{id:'c>d',source:'c',target:'d'}]};
 const value=mergeGraph(a,b,3);assert.equal(value.nodes.length,3);assert.equal(value.edges.length,2);assert.equal(value.client_clipped,true);
 assert.deepEqual(new Set(value.nodes.map(n=>n.id)),new Set(['a','b','c']));
});
test('无命中片段时高亮函数使用原文，不生成HTML',()=>{
 assert.equal(highlighted(null,'<script>alert(1)</script>'),'<script>alert(1)</script>');
});

test('分批展开保留同一引用的全部来源依据',()=>{
 const base={nodes:[{id:'a'},{id:'b'}],edges:[{id:'a>b',source:'a',target:'b',evidence:[{target_source_id:'openalex',observed_at:'first'}]}]};
 const next={nodes:base.nodes,edges:[{id:'a>b',source:'a',target:'b',evidence:[{target_source_id:'doi',observed_at:'second'}]}]};
 assert.equal(mergeGraph(base,next).edges[0].evidence.length,2);
 assert.equal(mergeGraph(mergeGraph(base,next),next).edges[0].evidence.length,2);
});

import {expandGraph,graphLayout} from '../../src/papertrail/static/citation-expand.js';
const node=id=>({id,paper_id:id,title:'Paper '+id});
const page=(a,b,next=null)=>({nodes:[node(a),node(b)],edges:[{id:a+'>'+b,source:a,target:b,evidence:[]}],pages:{outgoing:{next_offset:next}}});
test('全部展开逐层遍历并去除循环，按方向翻页',async()=>{
 const calls=[];const result=await expandGraph({nodes:[node('a')],edges:[]},async(n,d,o)=>{calls.push([n.id,d,o]);return n.id==='a'?page('a',o?'c':'b',o?null:1):page(n.id,'a');},{direction:'outgoing'});
 assert.equal(result.graph.nodes.length,3);assert.equal(result.calls,4);assert.equal(result.limited,false);assert.deepEqual(calls,[['a','outgoing',0],['a','outgoing',1],['b','outgoing',0],['c','outgoing',0]]);
});
test('单节点展开只展开一层，双向分别读取',async()=>{
 let reads=0;const result=await expandGraph({nodes:[node('a')],edges:[]},async()=>{reads++;return page('a','b');},{recursive:false});assert.equal(reads,2);assert.equal(result.graph.nodes.length,2);
});
test('达到节点预算明确停止，不无限遍历',async()=>{
 const result=await expandGraph({nodes:[node('a')],edges:[]},async n=>page(n.id,n.id+'1'),{direction:'outgoing',cap:3});assert.equal(result.limited,true);assert.equal(result.graph.nodes.length,3);assert.equal(result.calls,3);
});
test('取消后丢弃迟到响应；分页无进展不能死循环',async()=>{
 let stop=false;const result=await expandGraph({nodes:[node('a')],edges:[]},async()=>{stop=true;return page('a','b');},{cancelled:()=>stop});assert.equal(result.graph.nodes.length,1);assert.equal(result.stopped,true);
 await assert.rejects(()=>expandGraph({nodes:[node('a')],edges:[]},async()=>page('a','b',0),{direction:'outgoing'}),/分页未向前/);
});
test('满预算仍能读取已有节点间的关系，默认布局使用卡片尺寸',async()=>{
 const result=await expandGraph({nodes:[node('a'),node('b')],edges:[]},async()=>page('a','b'),{direction:'outgoing',cap:2});assert.equal(result.graph.edges.length,1);assert.equal(result.limited,false);assert.equal(graphLayout().name,'cose');assert.equal(graphLayout().nodeDimensionsIncludeLabels,true);assert.equal(graphLayout('breadthfirst').nodeDimensionsIncludeLabels,true);
});
test('读取批次有硬预算，巨大邻接分页能够停止',async()=>{
 const value=await expandGraph({nodes:[node('a')],edges:[]},async(n,d,o)=>page('a','b',o+1),{direction:'outgoing',maxRequests:2});assert.equal(value.calls,2);assert.equal(value.limited,true);
});

import {watchCitationJob} from '../../src/papertrail/static/citation-live.js';
const flush=async()=>{for(let i=0;i<8;i++)await Promise.resolve();};
test('任务轮询等待已发布变化并在完成后停止',async()=>{
 let tick,reads=0,refreshes=0;const jobs=[{state:'working',visited:1,new_edges:1,seen_edges:1,updated:1},{state:'complete',visited:2,new_edges:2,seen_edges:2,updated:2}];
 watchCitationJob('j',{read:async()=>({job:jobs[reads++]}),refresh:async()=>{refreshes++;},status:()=>{},schedule:fn=>{tick=fn;return 1;}});await flush();assert.equal(refreshes,1);await tick();assert.equal(refreshes,2);assert.equal(reads,2);
});
test('离开图页后迟到任务响应不刷新页面',async()=>{
 let finish,refreshed=false;const stop=watchCitationJob('j',{read:()=>new Promise(resolve=>{finish=resolve;}),refresh:async()=>{refreshed=true;},status:()=>{}});stop();finish({job:{state:'complete'}});await flush();assert.equal(refreshed,false);
});
test('用户交互繁忙时不会吞掉任务最终刷新',async()=>{
 let tick,refreshes=0;watchCitationJob('j',{read:async()=>({job:{state:'complete',new_edges:2}}),refresh:async()=>++refreshes===1?false:true,status:()=>{},schedule:fn=>{tick=fn;return 1;}});await flush();assert.equal(refreshes,1);await tick();assert.equal(refreshes,2);
});

import {refreshCitationNeighborhood} from '../../src/papertrail/static/citation-live.js';
test('补全后的自动刷新只查询目标一层，不递归扩展已有参考文献',async()=>{
 const base=page('a','b');const calls=[];
 const value=await refreshCitationNeighborhood(base,async(n,way,offset)=>{calls.push([n.id,way,offset]);return n.id==='a'?page('a','b'):page('b','unrequested-grandchild');},{root:node('a')});
 assert.deepEqual(calls,[['a','outgoing',0],['a','incoming',0]]);
 assert.deepEqual(new Set(value.graph.nodes.map(n=>n.id)),new Set(['a','b']));
 assert.equal(value.graph.edges.length,1);
});
test('引用者补全新增为零时不把旧参考文献展开成新成果，分页只限目标引用者',async()=>{
 const base=page('a','b');let reads=0;
 const unchanged=await refreshCitationNeighborhood(base,async(n,way)=>{reads++;assert.equal(n.id,'a');assert.equal(way,'incoming');return {nodes:[node('a')],edges:[],pages:{incoming:{next_offset:null}}};},{root:node('a'),direction:'incoming'});
 assert.equal(reads,1);assert.equal(unchanged.graph.edges.length,1);assert.equal(unchanged.graph.nodes.length,2);
 const calls=[];const withIncoming=await refreshCitationNeighborhood(base,async(n,way,offset)=>{calls.push([n.id,way,offset]);return {nodes:[node('a'),node('c'+offset)],edges:[{id:'c'+offset+'>a',source:'c'+offset,target:'a'}],pages:{incoming:{next_offset:offset?null:1}}};},{root:node('a'),direction:'incoming'});
 assert.deepEqual(calls,[['a','incoming',0],['a','incoming',1]]);assert.equal(withIncoming.graph.edges.length,3);
});
