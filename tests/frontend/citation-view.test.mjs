import test from 'node:test';
import assert from 'node:assert/strict';
import {projectGraph,directionalPositions,timelinePositions} from '../../src/papertrail/static/citation-view.js';
const nodes=Array.from({length:140},(_,i)=>({id:String(i),seed:i===0,year:i<110?2023:2026}));
const edges=nodes.slice(1).map((n,i)=>({id:n.id,source:i<100?'0':n.id,target:i<100?n.id:'0'}));
const graph={nodes,edges};
test('密集图投影不修改已加载数据，概览数量有界且边端点完整',()=>{
 const view=projectGraph(graph);assert.equal(view.nodes.length,60);assert.equal(graph.nodes.length,140);const ids=new Set(view.nodes.map(n=>n.id));assert.ok(view.edges.every(e=>ids.has(e.source)&&ids.has(e.target)));assert.equal(view.hiddenNodes,80);
});
test('双向聚焦为两侧留位置，单方向只展示中心的直接引用边',()=>{
 const both=projectGraph(graph,{selected:'0',focus:true,budget:20});assert.ok(both.edges.some(e=>e.target==='0'));assert.ok(both.edges.some(e=>e.source==='0'));
 for(const direction of ['incoming','outgoing']){const value=projectGraph(graph,{selected:'0',focus:true,direction,budget:20});assert.equal(value.nodes.length,20);assert.ok(value.edges.every(e=>direction==='incoming'?e.target==='0':e.source==='0'));}
});
test('搜索到概览以外节点仍可纳入显示；隐藏不会删除真实关系',()=>{
 const value=projectGraph(graph,{selected:'139'});assert.equal(value.nodes[0].id,'139');assert.equal(graph.edges.length,139);
});
test('方向布局两侧分开，密集同年布局与后续年份不重叠',()=>{
 const view=projectGraph(graph,{selected:'0',focus:true,budget:60});const positions=directionalPositions(view,'0');assert.equal(positions['0'].x,0);for(const e of view.edges)assert.ok(e.source==='0'?positions[e.target].x>0:positions[e.source].x<0);
 const timeline=timelinePositions(graph);assert.ok(Math.max(...nodes.filter(n=>n.year===2023).map(n=>timeline[n.id].x))<Math.min(...nodes.filter(n=>n.year===2026).map(n=>timeline[n.id].x)));assert.equal(new Set(Object.values(timeline).map(p=>p.x+':'+p.y)).size,140);
});

import cytoscape from '../../src/papertrail/static/vendor/cytoscape.esm.min.mjs';
test('真实绘图库支持聚焦邻居集合与节点位置保留',()=>{const cy=cytoscape({headless:true,elements:[{data:{id:'a'}},{data:{id:'b'}},{data:{id:'c'}},{data:{id:'ab',source:'a',target:'b'}}]});assert.equal(cy.getElementById('a').closedNeighborhood().nodes().length,2);cy.getElementById('a').position({x:42,y:24});assert.deepEqual(cy.getElementById('a').position(),{x:42,y:24});cy.destroy();});
