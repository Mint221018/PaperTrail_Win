/** Git式分页提交图：只连接真实双亲；恢复来源是注释，不伪造回退边。 */
import {h,button} from './ui.js';
export function historyLayout(commits,branches=[]) {
 const lanes=new Map(),key=c=>c.created_branch_id||c.created_branch_name||'主线';
 for(const b of branches)if(commits.some(c=>key(c)===b.id))lanes.set(b.id,lanes.size);
 for(const c of commits)if(!lanes.has(key(c)))lanes.set(key(c),lanes.size);
 const nodes=commits.map((c,i)=>({...c,x:24+32*lanes.get(key(c)),y:42+i*86})),lookup=new Map(nodes.map(c=>[c.id,c]));
 const edges=[];
 for(const c of nodes)for(const [id,kind] of [[c.parent_id,'parent'],[c.merge_parent_id,'merge']])if(id)edges.push({from:c.id,to:id,kind,visible:lookup.has(id),x1:c.x,y1:c.y,x2:lookup.get(id)?.x,y2:lookup.get(id)?.y});
 return {nodes,edges,width:Math.max(64,lanes.size*32+24),height:Math.max(100,nodes.length*86)};
}
function svg(tag,attrs){
 const n=document.createElementNS?document.createElementNS('http://www.w3.org/2000/svg',tag):document.createElement(tag);
 for(const [k,v] of Object.entries(attrs))n.setAttribute(k,String(v));return n;
}
/** 原生行按钮支持键盘，选中只更新详情，所有写操作仍经过原有确认。 */
export function historyGraph(result,onSelect){
 const model=historyLayout(result.items,result.branches||[]),buttons=new Map(),circles=new Map();
 function choose(c){for(const [id,b] of buttons)b.setAttribute('aria-pressed',String(id===c.id));for(const [id,n] of circles){n.setAttribute('fill',id===c.id?'#285b54':'white');n.setAttribute('r',id===c.id?7:5);}onSelect(c);}
 const drawing=svg('svg',{class:'history-rails',width:model.width,height:model.height,'aria-hidden':'true'});
 for(const e of model.edges){const d=e.visible?(e.x1===e.x2?`M${e.x1},${e.y1} V${e.y2}`:`M${e.x1},${e.y1} C${e.x1},${e.y1+30} ${e.x2},${e.y2-30} ${e.x2},${e.y2}`):`M${e.x1},${e.y1} v28`;
 drawing.append(svg('path',{d,class:'history-edge-'+e.kind,fill:'none',stroke:e.kind==='merge'?'#658b9c':'#6c8a7e','stroke-width':2,...(!e.visible?{'stroke-dasharray':'3 3'}:{})}));}
 const rows=model.nodes.map(c=>{
 const circle=svg('circle',{cx:c.x,cy:c.y,r:5,stroke:'#285b54','stroke-width':2,fill:'white'});circle.setAttribute('style','pointer-events:all;cursor:pointer');circle.addEventListener('click',()=>choose(c));circles.set(c.id,circle);drawing.append(circle);
 const n=button('',()=>choose(c),'history-node');n.setAttribute('aria-label','选择K'+c.number+'：'+c.message);n.setAttribute('style','margin-left:'+model.width+'px;width:calc(100% - '+model.width+'px);height:86px');
 n.append(h('div',{class:'history-node-title'},h('strong',{},'K'+c.number),h('span',{},c.message)));
 n.append(h('div',{class:'history-node-meta'},h('span',{},new Date(c.created).toLocaleString('zh-CN',{hour12:false})),h('span',{},c.item_count+'篇'),(result.branches||[]).filter(b=>b.head_id===c.id).map(b=>h('span',{class:'branch-tag'},b.name+(b.id===result.collection.active_branch_id?' · HEAD':''))),c.merge_parent_id?h('span',{},'合并'):null,c.restored_from?h('span',{},'恢复记录'):null));buttons.set(c.id,n);return n;});
 const pane=h('div',{class:'history-graph-scroll'},h('div',{class:'history-graph-log',style:'min-width:'+(model.width+260)+'px;height:'+model.height+'px'},drawing,...rows));
 const selected=result.items.find(c=>c.id===result.head?.id)||result.items[0];if(selected)choose(selected);return pane;
}
