/** 图展示预算与遍历：只读本地邻接接口，绝不隐式创建来源抓取任务。 */
export const GRAPH_CAP=300;
/** 合并规范身份与来源依据；保留原起点标记，不让后续邻居查询把它覆盖。 */
export function mergeGraph(current,incoming,cap=GRAPH_CAP){
 const nodes=new Map(current.nodes.map(n=>[n.id,n]));let clipped=Boolean(current.client_clipped);
 for(const n of incoming.nodes){const old=nodes.get(n.id);if(old||nodes.size<cap)nodes.set(n.id,{...n,seed:Boolean(old?.seed||n.seed)});else clipped=true;}
 const edges=new Map(current.edges.map(e=>[e.id,e]));
 for(const edge of incoming.edges){
  if(!nodes.has(edge.source)||!nodes.has(edge.target)){clipped=true;continue;}
  const previous=edges.get(edge.id),evidence=new Map([...(previous?.evidence||[]),...(edge.evidence||[])].map(v=>[JSON.stringify([v.target_source_id,v.observed_at,v.provider]),v]));
  edges.set(edge.id,{...edge,evidence:[...evidence.values()]});
 }
 return {...incoming,nodes:[...nodes.values()],edges:[...edges.values()],client_clipped:clipped};
}
/** 广度优先，按方向独立翻页；环、重复点击、分页无进展和巨大连通分量均有界。 */
export async function expandGraph(base,read,{roots=base.nodes,direction='both',cap=GRAPH_CAP,maxRequests=1200,recursive=true,cancelled=()=>false,progress=()=>{}}={}){
 let graph={...base,client_clipped:false},calls=0,processed=0,limited=false;const queue=[...roots],seen=new Set();
 while(queue.length&&!cancelled()){
  const node=queue.shift();if(seen.has(node.id))continue;seen.add(node.id);
  for(const way of direction==='both'?['outgoing','incoming']:[direction]){
   let offset=0;
   while(!cancelled()){
    if(calls>=maxRequests){limited=true;break;}
    const page=await read(node,way,offset);calls++;if(cancelled())break;
    graph=mergeGraph(graph,page,cap);progress({graph,calls,processed,pending:queue.length});
    if(graph.client_clipped){limited=true;break;}
    if(recursive)for(const next of graph.nodes)if(!seen.has(next.id)&&!queue.some(n=>n.id===next.id))queue.push(next);
    const next=page.pages?.[way]?.next_offset;
    if(next==null)break;
    if(!Number.isInteger(next)||next<=offset)throw Error('引用分页未向前推进，已停止展开；已展示结果保留。');
    offset=next;
   }
   if(limited||cancelled())break;
  }
  processed++;if(limited)break;
 }
 return {graph,calls,processed,limited:limited||Boolean(graph.client_clipped),stopped:cancelled()};
}
/** 固定卡片包住标题；布局按实际节点尺寸留白，避免长题名跨节点叠放。 */
export function graphLayout(name='cose',nodeCount=100){
 const side=Math.max(450,Math.ceil(Math.sqrt(nodeCount))*(nodeCount<=12?180:350));
 return name==='breadthfirst'?{name,directed:true,animate:false,spacingFactor:1.3,avoidOverlap:true,nodeDimensionsIncludeLabels:true,padding:35}:{name:'cose',boundingBox:{x1:0,y1:0,w:side,h:side},animate:false,randomize:true,nodeRepulsion:()=>500000,idealEdgeLength:()=>120,nodeOverlap:25,componentSpacing:100,numIter:800,padding:35,nodeDimensionsIncludeLabels:true};
}
