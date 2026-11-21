import {projectGraph,directionalPositions,timelinePositions} from './citation-view.js';
import {admissionDialog,onAdmissionCreated,admissionState,promoteGraphNode} from './admission.js';
import {watchCitationJob,refreshCitationNeighborhood} from './citation-live.js';
import {citationTaskDialog,onCitationCreated,citationState} from './citation-tasks.js';
/** 真实局部引用图：有界邻接展开，服务器分页，列表与图共享同一份数据。 */
import {request,api} from './api.js';
import {h,button,externalLink,notify} from './ui.js';
import {showPaperDialog} from './paper-detail.js';
const live=new Set();
/** 路由离开时释放Canvas、布局和尺寸监听，防止反复打开后泄漏。 */
export function disposeGraphs(){for(const dispose of live)dispose();live.clear();}
import {mergeGraph,expandGraph,graphLayout,GRAPH_CAP} from './citation-expand.js';
export {mergeGraph} from './citation-expand.js';
const endpoint=filters=>'/api/citation-graph?'+new URLSearchParams(Object.fromEntries(Object.entries(filters).filter(([,v])=>v!==''&&v!=null)));
const select=(label,options)=>h('select',{'aria-label':label},...options.map(([value,text])=>h('option',{value},text)));
/** 先读取真实数据；绘图库加载失败仍提供完整的本次结果列表和重试入口。 */
export async function citationPanel(initial, isCurrent=()=>true, {compact=false, readPaper=showPaperDialog}={}){
  let filters={limit:50,direction:'both',...initial};
  let data=await request(endpoint(filters));
  // A late response must not attach graph listeners after the route was disposed.
  if(!isCurrent())return null;
  let cy=null,observer=null,dead=false,sequence=0,busy=false,liveRefreshing=false;
  const collectionContext=data.collection;
  const focus=h('input',{type:'checkbox','aria-label':'只看选中论文的一层关系'});
  const viewDirection=select('聚焦关系方向',[['both','引用与被引'],['outgoing','它引用的'],['incoming','引用它的']]);
  const viewBudget=select('画布显示数量',[['60','精选60篇'],['120','最多120篇'],['500','全部已载入（最多500篇）']]);
  const viewStatus=h('p',{class:'small muted citation-view-summary',role:'status'});
  const autoNames=h('input',{type:'checkbox',checked:true,'aria-label':'缩小时收起论文名'});
  for(const control of [focus,viewDirection,viewBudget])control.addEventListener('change',()=>{if(focus.checked&&!selected){notify('请先点击图或列表中的一篇论文。');focus.checked=false;}draw();});
  autoNames.addEventListener('change',()=>draw(true));
  const showNames=h('input',{type:'checkbox',checked:true,'aria-label':'显示论文名'});
  const findNode=h('input',{type:'search',placeholder:'在当前图中查找论文名或作者','aria-label':'查找图中论文'});
  const matches=h('div',{class:'citation-find-results'}),liveStatus=h('div',{class:'citation-live-status','aria-live':'polite'});
  const watchers=new Map();let selected=initial.collection_id?null:data.nodes.find(n=>n.seed)?.id||null;let drawSequence=0;
  const admissionStops=[];
  showNames.addEventListener('change',()=>{draw(true);});
  findNode.addEventListener('input',()=>searchNodes());
  const layoutMode=select('图布局',[['cose','力导向布局'],['directional','引用方向布局'],['timeline','发表年份布局'],['breadthfirst','分层布局']]);
  layoutMode.value=initial.collection_id?'cose':'directional';
  const capSelect=select('图节点上限',[['100','100篇'],['300','300篇'],['500','500篇']]);capSelect.value=String(GRAPH_CAP);
  const expansion=h('p',{role:'status',class:'small muted citation-expand-status'});
  const stopExpand=button('停止展开',()=>{sequence++;busy=false;stopExpand.disabled=true;paint();expansion.textContent='已停止；已展示关系保留。';},'quiet');stopExpand.disabled=true;
  layoutMode.addEventListener('change',()=>draw());
  const canvas=h('div',{class:'citation-canvas',role:'img','aria-label':'论文引用图，箭头指向被引用论文'});
  const status=h('p',{role:'status',class:'small muted citation-load-status'}),error=h('p',{role:'alert',class:'error-text'});
  const detail=h('section',{class:'citation-detail panel','aria-label':'选中论文'}),list=h('div',{class:'citation-list'}),pages=h('div',{class:'demo-toolbar citation-pages'});
  const direction=select('引用方向',[['both','双向关系'],['outgoing','它引用的论文'],['incoming','本库中引用它的论文']]);
  const first=h('input',{type:'number',min:1900,maxlength:4,placeholder:'不限起年','aria-label':'关系图开始年份'});
  const last=h('input',{type:'number',min:1900,maxlength:4,placeholder:'不限止年','aria-label':'关系图结束年份'});

  const unsubscribe=onCitationCreated(({job,target})=>{const match=target.collection_id?String(target.collection_id)===String(initial.collection_id):data.nodes.some(n=>target.paper_id?n.paper_id===target.paper_id:n.reference_source_id===target.source_id)||target.paper_id===initial.paper_id||target.source_id===initial.source_id;if(!match)return false;follow(job,target);return true;});
  const unsubscribeAdmission=onAdmissionCreated(({request:application,paper_id,node})=>{
    if(!data.nodes.some(n=>n.id===node.id)&&!(data.isolated_items||[]).some(n=>n.id===node.id))return;
    const line=h('p');liveStatus.append(line);let stopped=false,timer=null;
    const stop=()=>{stopped=true;clearTimeout(timer);};admissionStops.push(stop);
    async function poll(){
      try{
        const result=application?await request('/api/admission-request?id='+application.id):{request:{state:'complete',paper_id}};if(dead||stopped)return;
        const item=result.request;line.textContent='收录申请：'+admissionState(item.state)+(item.message?' · '+item.message:'');
        if(item.state==='complete'){
          if(busy||liveRefreshing){timer=setTimeout(poll,4000);return;}
          const token=sequence;const value=await request(endpoint({paper_id:item.paper_id,limit:2,direction:'outgoing'}));if(dead||stopped)return;if(token!==sequence||busy||liveRefreshing){timer=setTimeout(poll,4000);return;}const paper=value.nodes.find(n=>n.paper_id===item.paper_id);if(!paper)throw Error('主库论文尚未可读');data=promoteGraphNode(data,node.id,paper);if(selected===node.id)selected=paper.id;paint(true);if(selected===paper.id)inspect(paper);return;
        }
        if(['rejected','cancelled'].includes(item.state))return;
      }catch(problem){if(!dead&&!stopped)line.textContent='收录状态暂不可用，稍后重试';}
      if(!dead&&!stopped)timer=setTimeout(poll,4000);
    }
    void poll();
  });
  const cleanup=()=>{unsubscribeAdmission();for(const stop of admissionStops)stop();unsubscribe();for(const watch of watchers.values())watch.stop();dead=true;sequence++;cy?.destroy();cy=null;observer?.disconnect();};live.add(cleanup);
  async function load(next,append=false){
    const token=++sequence;busy=false;stopExpand.disabled=true;expansion.textContent='';error.textContent='';status.textContent='正在读取引用关系…';
    try{
      const value=await request(endpoint(next));if(dead||token!==sequence)return;
      data=append?{...mergeGraph(data,value,Number(capSelect.value)),pages:{...data.pages,...value.pages}}:value;filters=next;if(!append){selected=null;focus.checked=false;}paint(append);
    }catch(problem){if(!dead&&token===sequence){error.textContent=problem.message;status.textContent='读取未成功，保留上一次结果。';}}
  }
  async function expandNodes(roots,recursive,way=direction.value){
    const keepView=focus.checked&&selected===roots[0]?.id&&viewDirection.value===way;
    if(busy)return;if(data.nodes.length>Number(capSelect.value)){notify('当前节点数超过所选上限，请选择更大的上限或重置视图。',true);return;}busy=true;stopExpand.disabled=false;error.textContent='';const token=++sequence;
    const cap=Number(capSelect.value),base={...data,nodes:[...data.nodes,...(data.isolated_items||[]).slice(0,Math.max(0,cap-data.nodes.length))],isolated_items:[]};
    expansion.textContent='正在展开已入库引用关系…';
    try{
      const result=await expandGraph(base,(node,way,offset)=>request(endpoint({...(node.paper_id?{paper_id:node.paper_id}:{source_id:node.reference_source_id}),direction:way,year_from:first.value,year_to:last.value,offset,limit:100})),{roots,recursive,direction:way,cap,maxRequests:cap*4,cancelled:()=>dead||token!==sequence,progress:part=>{if(token!==sequence||dead)return;data=part.graph;expansion.textContent='已读取'+part.calls+'批；当前'+data.nodes.length+'篇论文。';}});
      if(dead||token!==sequence)return;data={...result.graph,pages:{}};if(!recursive&&roots[0]){selected=roots[0].id;focus.checked=true;viewDirection.value=way;}paint(keepView);
      expansion.textContent=(result.limited?'达到本次'+cap+'节点或'+(cap*4)+'批读取预算；可提高节点上限或从单篇继续。':recursive?'当前可达且符合条件的已入库关系已展开。':'已展开该节点的已入库邻居。')+' 共'+data.nodes.length+'篇、'+data.edges.length+'条关系；未抓取外部来源。';
    }catch(problem){if(!dead&&token===sequence){paint();error.textContent=problem.message;}}
    finally{if(token===sequence){busy=false;stopExpand.disabled=true;}}
  }
  /** 刷新只读本地发布结果；不改变路由、不重复建任务，也不修改集合成员。 */
  function follow(job,target){
    if(watchers.has(job.id))return;
    if(job.params?.direction==='incoming'&&direction.value==='outgoing')direction.value='both';
    const line=h('p'),link=h('a',{href:'#citation-jobs?id='+job.id,class:'text-link'},'任务详情'),item=h('div',{},line,link);liveStatus.append(item);
    const entry={stop:()=>{}};watchers.set(job.id,entry);
    entry.stop=watchCitationJob(job.id,{read:id=>request('/api/citation-job?id='+encodeURIComponent(id)),status:(current,problem)=>{line.textContent=problem?'进度暂时读取失败，稍后重试：'+problem.message:citationState(current.state)+' · '+current.new_edges+'条新增关系'+(current.message?' · '+current.message:'')+(current.next_run>Date.now()/1000?' · 下次尝试：'+new Date(current.next_run*1000).toLocaleString('zh-CN'):'');},refresh:async current=>{
      if(dead)return false;if(busy||liveRefreshing)return false;liveRefreshing=true;
      try{
      const token=sequence;
      if(initial.collection_id&&data.scope==='collection_relations'){
        const value=await request(endpoint(filters));if(dead||token!==sequence||busy)return false;data=value;paint(true);return true;
      }
      const root=data.nodes.find(n=>target.paper_id?n.paper_id===target.paper_id:n.reference_source_id===target.source_id)||data.nodes.find(n=>n.seed);
      if(!root)return true;
      const cap=Number(capSelect.value);
      const result=await refreshCitationNeighborhood(data,(node,way,offset)=>request(endpoint({...(node.paper_id?{paper_id:node.paper_id}:{source_id:node.reference_source_id}),direction:way,year_from:first.value,year_to:last.value,offset,limit:100})),{root,direction:current.params?.direction||job.params?.direction||direction.value,cap,cancelled:()=>dead||token!==sequence||busy});
      if(dead||token!==sequence||busy)return false;data={...result.graph,pages:{}};paint(true);
      expansion.textContent='已重新读取该论文的一层'+(job.params?.direction==='incoming'?'引用者':job.params?.direction==='outgoing'?'参考文献':'引用关系')+'；本次任务新增'+(current.new_edges??0)+'条关系。退出重进会回到默认首屏，展开层次不会自动保存。'+(result.limited?'已达到展示预算，可提高上限或从单篇继续。':'')+'自动更新不会下载PDF或改变集合成员。';return true;
      }finally{liveRefreshing=false;}
    }});
  }
  function selectFromList(node, center=false){
    inspect(node);
    if(center){
      const element=cy?.getElementById(node.id);
      if(element?.length)cy.animate({center:{eles:element}},{duration:250});
    }
    // 列表可能已经滚到画布下方，显式选择时让所选论文卡进入视口。
    if(compact)detail.scrollIntoView({block:'nearest'});
  }
  function nodeButton(node, center=false){
    return button(node.title,()=>selectFromList(node,center),'quiet citation-node-link');
  }
  function searchNodes(){
    const term=findNode.value.trim().toLocaleLowerCase();
    if(!term){matches.replaceChildren();return;}
    const found=[...data.nodes,...(data.isolated_items||[])].filter(n=>[n.title,...(n.authors||[])].join(' ').toLocaleLowerCase().includes(term));
    matches.replaceChildren(h('p',{class:'small muted'},'当前已载入范围找到'+found.length+'篇'+(found.length>20?'，先显示20篇':'')),...found.slice(0,20).map(n=>nodeButton(n,true)));
  }
  async function adopt(node, slot){
    try{
      const collections=(await api.collections()).items;
      if(dead||selected!==node.id||!detail.contains(slot))return;
      if(!collections.length)throw Error('请先在“我的论文集”创建论文集，再加入论文。');
      const target=select('加入哪个论文集',collections.map(c=>[c.id,c.name+' · '+(c.active_branch_name||'主线')]));
      const add=button('确认加入',async()=>{
        add.disabled=true;
        try{
          const collection=collections.find(c=>String(c.id)===target.value);
          await api.addPaper(collection.id,node.paper_id,collection);
          notify('已加入所选论文集。');
        }catch(problem){notify(problem.message,true);}
        finally{add.disabled=false;}
      });
      slot.replaceChildren(h('label',{},'目标论文集',target),add);
    }catch(problem){if(!dead)notify(problem.status===401?'请先通过右上角头像登录，再加入论文集。':problem.message,true);}
  }
  function inspect(node,redraw=true){
    if(selected!==node.id)detail.scrollTop=0;
    selected=node.id;
    const inLibrary=node.kind==='paper';
    const target=inLibrary?{paper_id:node.paper_id}:{source_id:node.reference_source_id};
    const collectionForm=h('div',{class:'form-stack citation-collection-form'});
    const edges=data.edges.filter(e=>e.source===node.id||e.target===node.id);
    const outgoing=edges.filter(e=>e.source===node.id).length;
    const openActions=[
      inLibrary?button('查看详情',()=>readPaper(node),'quiet'):null,
      inLibrary?button('加入我的论文集',()=>adopt(node,collectionForm)):button('申请收录到主库',()=>admissionDialog(node)),
    ];
    const viewActions=[
      button('展开这篇论文',()=>expandNodes([node],false),'quiet'),
      button('聚焦这篇论文',()=>{focus.checked=true;viewDirection.value='both';draw();},'quiet'),
      button('展开它引用的',()=>expandNodes([node],false,'outgoing'),'quiet'),
      button('展开引用它的',()=>expandNodes([node],false,'incoming'),'quiet'),
    ];
    const fetchActions=['outgoing','incoming'].map(way=>button(
      way==='incoming'?'补齐引用它的论文':'补齐它引用的论文',
      ()=>citationTaskDialog({...target,title:node.title,year:node.year,direction:way}),'quiet'));
    const actions=compact
      ? [openActions,viewActions,fetchActions].map(group=>h('div',{class:'citation-detail-actions'},group))
      : [h('div',{class:'demo-toolbar'},openActions,viewActions,fetchActions)];
    detail.replaceChildren(
      h('h3',{},node.title),
      h('p',{class:'small muted'},[node.year||'年份暂缺',node.venue||'发表信息暂缺',inLibrary?'本库论文':node.identity_status==='needs_review'?'身份待核对':'库外参考文献'].join(' · ')),
      h('p',{},(node.authors||[]).slice(0,4).join('、')||'作者信息暂缺'),
      ...actions,collectionForm,externalLink('查看来源',node.source_record_id),
      h('h4',{},'当前图中的引用关系'),
      h('p',{class:'small muted'},'已载入：它引用'+outgoing+'篇；引用它的'+(edges.length-outgoing)+'篇。最多展示30条来源依据。'),
      ...edges.slice(0,30).map(edge=>h('details',{},
        h('summary',{},(data.nodes.find(n=>n.id===edge.source)?.title||'论文')+' → '+(data.nodes.find(n=>n.id===edge.target)?.title||'论文')),
        ...edge.evidence.map(value=>h('p',{class:'small'},'目标来源标识：'+value.target_source_id+'；观测时间：'+(value.observed_at||'未记录'))))));
    if(redraw&&(focus.checked||!cy?.getElementById(node.id).length))draw();else highlight();
  }
  function highlight(){
    if(!cy)return;
    cy.elements().removeClass('chosen neighbor dimmed');cy.nodes().removeStyle('min-zoomed-font-size font-size text-max-width');
    if(!selected)return;
    const node=cy.getElementById(selected);if(!node.length)return;
    cy.elements().addClass('dimmed');node.closedNeighborhood().removeClass('dimmed').addClass('neighbor');node.addClass('chosen');activeLabel(node);
  }
  function activeLabel(node){if(showNames.checked)node.style({'min-zoomed-font-size':0,'font-size':14/cy.zoom(),'text-max-width':180/cy.zoom()});}
  async function draw(preserve=false){
    if(dead||!canvas.isConnected||!data.edges.length)return;
    const drawToken=++drawSequence;
    try{
      const {default:cytoscape}=await import('./vendor/cytoscape.esm.min.mjs');if(dead||drawToken!==drawSequence)return;
      const view=projectGraph(data,{selected,focus:focus.checked,direction:viewDirection.value,budget:Number(viewBudget.value)});
      viewStatus.textContent='画布显示'+view.nodes.length+'/'+data.nodes.length+'篇已载入论文、'+view.edges.length+'/'+data.edges.length+'条关系'+(view.hiddenNodes?'；其余已载入论文仍可搜索或从列表选择':'')+(focus.checked?'。正在聚焦选中论文；恢复总览可返回。':'。点击节点高亮一层关系，缩放或拖动查看。');
      const anchor=selected||(!initial.collection_id?view.nodes.find(n=>n.seed)?.id:null);
      const arranged=layoutMode.value==='timeline'?timelinePositions(view):(layoutMode.value==='directional'||focus.checked)&&anchor?directionalPositions(view,anchor):null;
      const old=preserve&&cy?{zoom:cy.zoom(),pan:cy.pan(),positions:new Map(cy.nodes().map(n=>[n.id(),n.position()]))}:null;
      const positions=!old&&arranged?arranged:Object.fromEntries(view.nodes.map((n,i)=>{const oldPosition=old?.positions.get(n.id);if(oldPosition)return [n.id,oldPosition];if(arranged?.[n.id])return [n.id,arranged[n.id]];const center=old?.positions.get(selected)||{x:0,y:0};return [n.id,{x:center.x+230*Math.cos(i*2.399),y:center.y+230*Math.sin(i*2.399)}];}));
      const layout=arranged||old?{name:'preset',fit:!old,padding:45}:graphLayout(layoutMode.value,view.nodes.length);
      cy?.destroy();
      cy=cytoscape({container:canvas,elements:[...view.nodes.map(n=>({position:positions[n.id],data:{id:n.id,size:26+Math.min(16,Math.log2(1+(view.degree.get(n.id)||0))*3),label:n.title.length>65?n.title.slice(0,65)+'…':n.title,kind:n.kind,seed:n.seed?'yes':'no'}})),...view.edges.map(e=>({data:{id:e.id,source:e.source,target:e.target}}))],
        style:[{selector:'node',style:{label:showNames.checked?'data(label)':'','font-size':12,'font-family':compact?'system-ui, sans-serif':'Songti SC, SimSun, serif','text-wrap':'wrap','text-max-width':145,'text-valign':'bottom','text-halign':'center','text-margin-y':8,'text-background-color':'#fff','text-background-opacity':0.85,'text-background-padding':2,'text-overflow-wrap':'anywhere','min-zoomed-font-size':autoNames.checked?9:0,'background-color':'#fff','border-width':2,'border-color':'#333',shape:'ellipse',width:'data(size)',height:'data(size)'}},
          {selector:'node[kind="external"]',style:{shape:'diamond','border-style':'dashed','background-color':'#eee'}},
          {selector:'node[seed="yes"]',style:{'border-color':'#225f9a','border-width':3}},
          {selector:'edge',style:{width:1.5,'line-color':'#777','target-arrow-color':'#777','target-arrow-shape':'triangle','curve-style':'bezier'}},
          {selector:'.dimmed',style:{opacity:0.12}},
          {selector:'edge.neighbor',style:{width:2.5,'line-color':'#225f9a','target-arrow-color':'#225f9a'}},
          {selector:'node.chosen',style:{label:showNames.checked?'data(label)':'','min-zoomed-font-size':0,'background-color':'#bad6ee','border-color':'#225f9a','z-index':10}}],
        minZoom:.05,maxZoom:3,layout,wheelSensitivity:.25});
      if(old){cy.zoom(old.zoom);cy.pan(old.pan);}highlight();
      cy.on('zoom',()=>{if(selected){const node=cy.getElementById(selected);if(node.length)activeLabel(node);}});
      cy.on('tap',event=>{if(event.target===cy){selected=null;highlight();}});
      cy.on('mouseover','node',event=>{activeLabel(event.target);});
      cy.on('mouseout','node',event=>{if(event.target.id()!==selected)event.target.removeStyle('min-zoomed-font-size font-size text-max-width');});
      cy.on('tap','node',event=>{const node=data.nodes.find(n=>n.id===event.target.id());if(node)inspect(node);});
      cy.on('dbltap','node',event=>{const node=data.nodes.find(n=>n.id===event.target.id());if(node)expandNodes([node],false);});
      observer?.disconnect();if(typeof ResizeObserver!=='undefined'){observer=new ResizeObserver(()=>cy?.resize());observer.observe(canvas);}
    }catch(problem){if(!dead)error.textContent='图形暂时无法显示，请使用下面的论文与关系列表，或点击重新布局重试。';}
  }
  function paint(preserve=false){
    // 集合画布只放有边端点；孤立条目仍可从列表查找，不伪装成有关联。
    if(initial.collection_id){const connected=new Set(data.edges.flatMap(e=>[e.source,e.target]));const isolated=data.nodes.filter(n=>!connected.has(n.id));const listed=new Map([...(data.isolated_items||[]),...isolated].map(n=>[n.id,n]));data={...data,nodes:data.nodes.filter(n=>connected.has(n.id)),isolated_items:[...listed.values()]};}
    const state=['collection_visible_members','collection_relations'].includes(data.scope)?'分支“'+(data.collection?.active_branch_name||'主线')+'”的全集内部关系':initial.collection_id?'已展开，含集合外关联论文':'单篇论文邻居';
    status.textContent=(data.coverage_summary?'集合共'+data.coverage_summary.total+'篇，'+data.coverage_summary.with_references+'篇已有参考文献关系；已确认内部引用'+data.confirmed_internal_edges+'条。':'')+state+'：'+data.nodes.length+'个节点，'+data.edges.length+'条去重关系。'+data.coverage+
      (data.truncated?' 部分关系尚未展示，请继续翻页或选中节点展开。':'')+(data.client_clipped?' 部分节点超出展示上限；可提高节点上限或从单篇继续。':'')+
      (data.hidden_by_year?' 当前批次有'+data.hidden_by_year+'条关系因年份条件隐藏（含年份未知）。':'')+
      (data.identity_conflicts?' 有身份冲突的反向候选未合并。':'')+(data.alias_lookup_limited?' 身份别名较多，当前反向结果可能不完整。':'');
    const current=selected&&(data.nodes.find(n=>n.id===selected)||(data.isolated_items||[]).find(n=>n.id===selected));
    if(current)inspect(current,false);
    else detail.replaceChildren(h('p',{},'缩放查看题名，单击查看完整题名与依据；双击节点展开一层已入库关系。'));
    const nodeList=h('ol',{},...[...data.nodes,...(data.isolated_items||[])].map(n=>h('li',{},nodeButton(n),h('span',{class:'small muted'},' '+(n.year||'年份暂缺')+' · '+(n.kind==='paper'?'本库论文':'库外/待核对')))));
    list.replaceChildren(h('details',{open:data.edges.length===0},h('summary',{},'论文与关系列表（显示'+(data.nodes.length+(data.isolated_items||[]).length)+'篇）'),nodeList,
      ...data.edges.map(e=>h('p',{class:'small'},(data.nodes.find(n=>n.id===e.source)?.title||'论文')+' → '+(data.nodes.find(n=>n.id===e.target)?.title||'论文')))));
    searchNodes();
    pages.replaceChildren();
    for(const [kind,page] of Object.entries(data.pages||{}))if(page.next_offset!==null)pages.append(button(kind==='relations'?'继续查看内部引用':'继续查看'+(kind==='outgoing'?'参考文献':'本库引用者'),()=>load({...filters,...(kind==='relations'?{}:{direction:kind}),offset:page.next_offset},true),'quiet'));
    if(data.scope==='collection_relations'){if(data.isolated_offset>0)pages.append(button('上一页未连通论文',()=>load({...filters,isolated_offset:Math.max(0,data.isolated_offset-100)}),'quiet'));if(data.next_isolated_offset!==null)pages.append(button('下一页未连通论文',()=>load({...filters,isolated_offset:data.next_isolated_offset}),'quiet'));}if(data.collection&&data.scope!=='collection_relations'){const current=Number(data.offset)||0;if(current>0)pages.append(button('上一页成员',()=>load({...initial,limit:50,offset:Math.max(0,current-50)}),'quiet'));if(data.has_next_members)pages.append(button('下一页成员',()=>load({...initial,limit:50,offset:current+50}),'quiet'));}
    canvas.hidden=!data.edges.length;
    if(!data.nodes.length&&!data.isolated_items?.length)detail.replaceChildren(h('p',{},'当前范围没有可显示的论文，请放宽年份或返回论文列表。'));
    else if(!data.edges.length&&(!compact||!current))detail.replaceChildren(h('p',{},data.analysis_complete===false?'当前候选较多，尚未核对全部关系；可以缩小范围后查看。':'当前已采集数据中没有可显示的直接引用。可补齐引用资料，或从下方论文列表选择一篇展开。'));
    if(!data.edges.length){
      cy?.destroy();cy=null;observer?.disconnect();viewStatus.textContent='';
    }else if(typeof requestAnimationFrame==='function')requestAnimationFrame(()=>draw(preserve));
  }
  const form=h('form',{class:'panel search-filter-grid',onSubmit:event=>{event.preventDefault();load({...initial,limit:50,direction:direction.value,year_from:first.value,year_to:last.value});}},
    initial.collection_id?null:h('label',{},'关系方向',direction),h('label',{},'开始年份',first),h('label',{},'结束年份',last),h('button',{type:'submit'},'应用条件'));
  const filterOptions=h('details',{class:compact?'citation-filter-options':'panel citation-filter-options'},h('summary',{},initial.collection_id?'筛选年份':'筛选年份与关系方向'),form);
  const advanced=h('details',{class:compact?'citation-advanced':'panel citation-advanced'},h('summary',{},'布局、显示与批量展开'),
    h('div',{class:'demo-toolbar'},button('全部展开',()=>expandNodes([...data.nodes,...(data.isolated_items||[])],true)),stopExpand,h('label',{},'节点上限',capSelect),h('label',{},'布局',layoutMode),h('label',{},showNames,'显示论文名'),h('label',{},autoNames,'缩小时收起论文名'),button('重新布局',()=>draw(),'quiet')));
  const graphActions=[
    button('重置视图',()=>{first.value='';last.value='';direction.value='both';selected=null;focus.checked=false;load({...initial,limit:50,direction:'both'});},'quiet'),
    button('适合画布',()=>cy?.fit(undefined,40),'quiet'),
  ];
  const taskActions=[
    ...(initial.collection_id
      ? [button('补齐本集合引用资料',()=>citationTaskDialog({collection_id:initial.collection_id,collection:collectionContext}))]
      : ['outgoing','incoming'].map(way=>button(way==='incoming'?'补齐引用它的论文':'补齐它引用的论文',()=>citationTaskDialog({...initial,title:data.nodes.find(n=>n.seed)?.title,year:data.nodes.find(n=>n.seed)?.year,direction:way})))),
    h('a',{href:'#citation-jobs',class:'text-link'},'引用补全任务'),
  ];
  const viewOptions=h('div',{class:compact?'citation-view-controls':'panel citation-view-controls'},
    compact?h('label',{class:'citation-inline-search'},'查找论文',findNode):null,
    h('label',{},focus,'只看选中论文的一层关系'),viewDirection,viewBudget,button('恢复总览',()=>{focus.checked=false;selected=null;draw();},'quiet'),
    initial.collection_id?button('返回集合内部关系',()=>{focus.checked=false;selected=null;load({...initial,limit:50,direction:'both'});},'quiet'):null,
    compact?null:h('label',{class:'citation-inline-search'},'查找论文',findNode),compact?null:viewStatus,matches);
  const legend=data.meaning+' 圆形为本库论文，虚线菱形为库外文献。双击节点展开一层。';
  const layout=h('div',{class:'citation-layout'},canvas,detail);
  const seed=data.nodes.find(node=>node.seed);
  const root=compact?h('div',{class:'citation-panel citation-compact'},
    h('section',{class:'citation-toolbar','aria-label':'引用图操作'},
      h('div',{class:'citation-stage-header'},
        h('h2',{},initial.collection_id?'集合引用关系':seed?.title||'引用关系'),
        h('div',{class:'citation-primary-actions'},taskActions)),
      viewOptions,h('div',{class:'citation-controls'},filterOptions,advanced)),
    h('section',{class:'citation-stage','aria-label':'引用图和节点详情'},
      h('div',{class:'citation-stage-header'},
        h('p',{class:'citation-stage-legend'},legend),h('div',{class:'citation-canvas-actions'},graphActions)),
      status,error,liveStatus,viewStatus,layout,expansion,pages),
    list):
    h('div',{class:'citation-panel'},filterOptions,h('p',{class:'notice'},legend),status,error,
      h('div',{class:'demo-toolbar'},taskActions,graphActions),advanced,viewOptions,liveStatus,layout,expansion,pages,list);
  paint();return root;
}

export function citationTarget(params){
  return params.get('source')?{source_id:params.get('source')}:{paper_id:params.get('paper')||''};
}

export async function citationPage(params,isCurrent){
  const root=await citationPanel(citationTarget(params),isCurrent);
  if(!root)return null;
  return h('div',{},h('div',{class:'page-heading'},h('h1',{},'论文引用关系'),h('a',{href:'#search',class:'text-link'},'返回论文检索')),root);
}
