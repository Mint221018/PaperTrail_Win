/** 引用图的只读展示投影。隐藏不是删边，所有关系仍保留在已载入数据及列表中。 */
export function projectGraph(graph,{selected=null,focus=false,direction='both',budget=60}={}){
  const nodes=graph.nodes||[],edges=graph.edges||[],degree=new Map(nodes.map(n=>[n.id,0]));
  for(const e of edges){degree.set(e.source,(degree.get(e.source)||0)+1);degree.set(e.target,(degree.get(e.target)||0)+1);}
  const neighbors=new Set(selected?[selected]:[]);
  for(const e of edges){if(e.source===selected&&direction!=='incoming')neighbors.add(e.target);if(e.target===selected&&direction!=='outgoing')neighbors.add(e.source);}
  const candidates=focus&&selected?nodes.filter(n=>neighbors.has(n.id)):nodes;
  const ordered=[...candidates].sort((a,b)=>Number(b.id===selected)-Number(a.id===selected)||Number(Boolean(b.seed))-Number(Boolean(a.seed))||(degree.get(b.id)||0)-(degree.get(a.id)||0)||a.id.localeCompare(b.id));
  // 聚焦双向时交替保留两侧，避免高出度论文再次挤掉所有引用者。
  let ranked=ordered;
  if(focus&&selected&&direction==='both'){
    const incoming=new Set(edges.filter(e=>e.target===selected).map(e=>e.source));
    const left=ordered.filter(n=>n.id!==selected&&incoming.has(n.id)),right=ordered.filter(n=>n.id!==selected&&!incoming.has(n.id));
    ranked=ordered.filter(n=>n.id===selected);while(left.length||right.length){if(left.length)ranked.push(left.shift());if(right.length)ranked.push(right.shift());}
  }
  const visible=ranked.slice(0,budget),ids=new Set(visible.map(n=>n.id));
  return {nodes:visible,edges:edges.filter(e=>ids.has(e.source)&&ids.has(e.target)&&(!focus||!selected||(direction!=='incoming'&&e.source===selected)||(direction!=='outgoing'&&e.target===selected))),degree,hiddenNodes:nodes.length-visible.length,hiddenEdges:edges.length-edges.filter(e=>ids.has(e.source)&&ids.has(e.target)).length};
}

/** 引用者在左、中心居中、参考文献在右；每列最多6个横向分列，不把长题名挤成一行。 */
export function directionalPositions(graph,root){
  const incoming=new Set(graph.edges.filter(e=>e.target===root).map(e=>e.source));
  const columns=[graph.nodes.filter(n=>n.id!==root&&incoming.has(n.id)),graph.nodes.filter(n=>n.id!==root&&!incoming.has(n.id))];
  const positions={[root]:{x:0,y:0}};
  columns.forEach((group,side)=>group.forEach((n,i)=>{positions[n.id]={x:(side?1:-1)*(280+Math.floor(i/6)*210),y:(i%6-Math.min(group.length,6)/2+.5)*115};}));
  return positions;
}

/** 以已有发表年份分列；同年并列，未知年份另列，不推断时间或引用。 */
export function timelinePositions(graph){
  const years=[...new Set(graph.nodes.map(n=>Number.isInteger(n.year)?n.year:null))].sort((a,b)=>a===null?1:b===null?-1:a-b),positions={};
  let x=0;
  for(const year of years){const group=graph.nodes.filter(n=>(Number.isInteger(n.year)?n.year:null)===year);group.forEach((n,row)=>{positions[n.id]={x:x+Math.floor(row/10)*210,y:(row%10)*115};});x+=Math.max(1,Math.ceil(group.length/10))*210+110;}

  return positions;
}
