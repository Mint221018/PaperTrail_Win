import {admissionDialog,onAdmissionCreated,admissionState,promoteGraphNode} from './admission.js';
import {watchCitationJob} from './citation-live.js';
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
export async function citationPanel(initial){
  let filters={limit:50,...initial},data=await request(endpoint(filters)),cy=null,observer=null,dead=false,sequence=0,busy=false,liveRefreshing=false;
  const collectionContext=data.collection;
  const showNames=h('input',{type:'checkbox',checked:true,'aria-label':'显示论文名'});
  const findNode=h('input',{type:'search',placeholder:'在当前图中查找论文名或作者','aria-label':'查找图中论文'});
  const matches=h('div',{class:'citation-find-results'}),liveStatus=h('div',{class:'citation-live-status','aria-live':'polite'});
  const watchers=new Map();let selected=null;
  const admissionStops=[];
  showNames.addEventListener('change',()=>{if(cy)cy.style().selector('node').style('label',showNames.checked?'data(label)':'').update();});
  findNode.addEventListener('input',()=>searchNodes());
  const layoutMode=select('图布局',[['cose','力导向布局'],['breadthfirst','分层布局']]);
  const capSelect=select('图节点上限',[['100','100篇'],['300','300篇'],['500','500篇']]);capSelect.value=String(GRAPH_CAP);
  const expansion=h('p',{role:'status',class:'small muted'});
  const stopExpand=button('停止展开',()=>{sequence++;busy=false;stopExpand.disabled=true;paint();expansion.textContent='已停止；已展示关系保留。';},'quiet');stopExpand.disabled=true;
  layoutMode.addEventListener('change',()=>draw());
  const canvas=h('div',{class:'citation-canvas',role:'img','aria-label':'真实论文引用图，箭头指向被引用论文'});
  const status=h('p',{role:'status',class:'small muted'}),error=h('p',{role:'alert',class:'error-text'});
  const detail=h('section',{class:'citation-detail panel'}),list=h('div',{class:'citation-list'}),pages=h('div',{class:'demo-toolbar'});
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
      data=append?mergeGraph(data,value):value;filters=next;paint();
    }catch(problem){if(!dead&&token===sequence){error.textContent=problem.message;status.textContent='读取未成功，保留上一次结果。';}}
  }
  async function expandNodes(roots,recursive){
    if(busy)return;if(data.nodes.length>Number(capSelect.value)){notify('当前节点数超过所选上限，请选择更大的上限或重置视图。',true);return;}busy=true;stopExpand.disabled=false;error.textContent='';const token=++sequence;
    const cap=Number(capSelect.value),base={...data,nodes:[...data.nodes,...(data.isolated_items||[]).slice(0,Math.max(0,cap-data.nodes.length))],isolated_items:[]};
    expansion.textContent='正在展开已入库引用关系…';
    try{
      const result=await expandGraph(base,(node,way,offset)=>request(endpoint({...(node.paper_id?{paper_id:node.paper_id}:{source_id:node.reference_source_id}),direction:way,year_from:first.value,year_to:last.value,offset,limit:100})),{roots,recursive,direction:direction.value,cap,maxRequests:cap*4,cancelled:()=>dead||token!==sequence,progress:part=>{if(token!==sequence||dead)return;data=part.graph;expansion.textContent='已读取'+part.calls+'批；当前'+data.nodes.length+'篇论文。';}});
      if(dead||token!==sequence)return;data=result.graph;paint();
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
    entry.stop=watchCitationJob(job.id,{read:id=>request('/api/citation-job?id='+encodeURIComponent(id)),status:(current,problem)=>{line.textContent=problem?'进度暂时读取失败，稍后重试：'+problem.message:citationState(current.state)+' · '+current.new_edges+'条新增关系'+(current.message?' · '+current.message:'')+(current.next_run>Date.now()/1000?' · 下次尝试：'+new Date(current.next_run*1000).toLocaleString('zh-CN'):'');},refresh:async()=>{
      if(dead)return false;if(busy||liveRefreshing)return false;liveRefreshing=true;
      try{
      const token=sequence;
      if(initial.collection_id&&data.scope==='collection_relations'){
        const value=await request(endpoint(filters));if(dead||token!==sequence||busy)return false;data=value;paint(true);return true;
      }
      const root=data.nodes.find(n=>target.paper_id?n.paper_id===target.paper_id:n.reference_source_id===target.source_id)||data.nodes.find(n=>n.seed);
      if(!root)return true;
      const cap=Number(capSelect.value);
      const result=await expandGraph(data,(node,way,offset)=>request(endpoint({...(node.paper_id?{paper_id:node.paper_id}:{source_id:node.reference_source_id}),direction:way,year_from:first.value,year_to:last.value,offset,limit:100})),{roots:[root],direction:direction.value,cap,maxRequests:cap*4,cancelled:()=>dead||token!==sequence||busy});
      if(dead||token!==sequence||busy)return false;data=result.graph;paint(true);
      expansion.textContent='引用图已随入库结果更新。'+(result.limited?'已达到展示预算，可提高上限或从单篇继续。':'')+'自动更新不会下载PDF或改变集合成员。';return true;
      }finally{liveRefreshing=false;}
    }});
  }
  function searchNodes(){
    const term=findNode.value.trim().toLocaleLowerCase();
    if(!term){matches.replaceChildren();return;}
    const found=[...data.nodes,...(data.isolated_items||[])].filter(n=>[n.title,...(n.authors||[])].join(' ').toLocaleLowerCase().includes(term));
    matches.replaceChildren(h('p',{class:'small muted'},'当前已载入范围找到'+found.length+'篇'+(found.length>20?'，先显示20篇':'')),...found.slice(0,20).map(n=>button(n.title,()=>{inspect(n);const element=cy?.getElementById(n.id);if(element?.length)cy.animate({center:{eles:element},zoom:Math.max(cy.zoom(),1)},{duration:250});},'quiet')));
  }
  async function adopt(node){
    try{
      const collections=(await api.collections()).items;
      if(!collections.length)throw Error('请先在“我的论文集”创建论文集，再加入论文。');
      const target=select('加入哪个论文集',collections.map(c=>[c.id,c.name+' · '+(c.active_branch_name||'主线')]));
      const add=button('确认加入',async()=>{add.disabled=true;try{const c=collections.find(c=>String(c.id)===target.value);await api.addPaper(c.id,node.paper_id,c);notify('已加入所选论文集。');}catch(p){notify(p.message,true);}finally{add.disabled=false;}});
      detail.append(h('div',{class:'form-stack'},h('label',{},'目标论文集',target),add));
    }catch(p){notify(p.status===401?'请先通过右上角头像登录，再加入论文集。':p.message,true);}
  }
  function inspect(node){
    selected=node.id;
    detail.replaceChildren(h('h3',{},node.title),h('p',{class:'small muted'},[node.year||'年份暂缺',node.venue||'发表信息暂缺',node.kind==='paper'?'本库论文':node.identity_status==='needs_review'?'身份待核对':'库外参考文献'].join(' · ')),
      h('p',{},(node.authors||[]).slice(0,4).join('、')||'作者信息暂缺'),
      h('div',{class:'demo-toolbar'},node.kind==='paper'?button('查看详情',()=>showPaperDialog(node),'quiet'):null,button('展开这篇论文',()=>expandNodes([node],false),'quiet'),...['outgoing','incoming'].map(way=>button(way==='incoming'?'补齐引用它的论文':'补齐它引用的论文',()=>citationTaskDialog({...node.paper_id?{paper_id:node.paper_id}:{source_id:node.reference_source_id},title:node.title,year:node.year,direction:way}),'quiet')),node.kind==='paper'?button('加入我的论文集',()=>adopt(node)):h('div',{},button('申请收录到主库',()=>admissionDialog(node)),h('span',{class:'small muted'},'管理员核对后按标准流程收录'))),
      externalLink('查看来源',node.source_record_id),
      h('h4',{},'当前图中的引用关系'),...data.edges.filter(e=>e.source===node.id||e.target===node.id).map(e=>h('details',{},h('summary',{},(data.nodes.find(n=>n.id===e.source)?.title||'论文')+' → '+(data.nodes.find(n=>n.id===e.target)?.title||'论文')),...e.evidence.map(v=>h('p',{class:'small'},'目标来源标识：'+v.target_source_id+'；观测时间：'+(v.observed_at||'未记录'))))));
    cy?.elements().removeClass('chosen');cy?.getElementById(node.id).addClass('chosen');
  }
  async function draw(preserve=false){
    if(dead||!canvas.isConnected||!data.edges.length)return;
    try{
      const {default:cytoscape}=await import('./vendor/cytoscape.esm.min.mjs');if(dead)return;
      const old=preserve&&cy?{zoom:cy.zoom(),pan:cy.pan(),positions:new Map(cy.nodes().map(n=>[n.id(),n.position()]))}:null;
      cy?.destroy();
      cy=cytoscape({container:canvas,elements:[...data.nodes.map(n=>({position:old?.positions.get(n.id),data:{id:n.id,label:n.title.length>65?n.title.slice(0,65)+'…':n.title,kind:n.kind,seed:n.seed?'yes':'no'}})),...data.edges.map(e=>({data:{id:e.id,source:e.source,target:e.target}}))],
        style:[{selector:'node',style:{label:showNames.checked?'data(label)':'','font-size':12,'font-family':'Songti SC, SimSun, serif','text-wrap':'wrap','text-max-width':145,'text-valign':'bottom','text-halign':'center','text-margin-y':8,'text-background-color':'#fff','text-background-opacity':0.85,'text-background-padding':2,'text-overflow-wrap':'anywhere','min-zoomed-font-size':0,'background-color':'#fff','border-width':2,'border-color':'#333',shape:'ellipse',width:26,height:26}},
          {selector:'node[kind="external"]',style:{shape:'diamond','border-style':'dashed','background-color':'#eee'}},
          {selector:'node[seed="yes"]',style:{'border-color':'#225f9a','border-width':3}},
          {selector:'edge',style:{width:1.5,'line-color':'#777','target-arrow-color':'#777','target-arrow-shape':'triangle','curve-style':'bezier'}},
          {selector:'.chosen',style:{'background-color':'#bad6ee','border-color':'#225f9a'}}],
        minZoom:.05,maxZoom:3,layout:graphLayout(layoutMode.value,data.nodes.length),wheelSensitivity:.25});
      if(old){cy.zoom(old.zoom);cy.pan(old.pan);}if(selected)cy.getElementById(selected).addClass('chosen');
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
    if(!preserve||!selected)detail.replaceChildren(h('p',{},'缩放查看题名，单击查看完整题名与依据；双击节点展开一层已入库关系。'));
    const nodeList=h('ol',{},...[...data.nodes,...(data.isolated_items||[])].map(n=>h('li',{},button(n.title,()=>inspect(n),'quiet'),h('span',{class:'small muted'},' '+(n.year||'年份暂缺')+' · '+(n.kind==='paper'?'本库论文':'库外/待核对')))));
    list.replaceChildren(h('details',{open:data.edges.length===0},h('summary',{},'论文与关系列表（显示'+(data.nodes.length+(data.isolated_items||[]).length)+'篇）'),nodeList,
      ...data.edges.map(e=>h('p',{class:'small'},(data.nodes.find(n=>n.id===e.source)?.title||'论文')+' → '+(data.nodes.find(n=>n.id===e.target)?.title||'论文')))));
    searchNodes();
    pages.replaceChildren();
    for(const [kind,page] of Object.entries(data.pages||{}))if(page.next_offset!==null)pages.append(button(kind==='relations'?'继续查看内部引用':'继续查看'+(kind==='outgoing'?'参考文献':'本库引用者'),()=>load({...filters,...(kind==='relations'?{}:{direction:kind}),offset:page.next_offset},false),'quiet'));
    if(data.scope==='collection_relations'){if(data.isolated_offset>0)pages.append(button('上一页未连通论文',()=>load({...filters,isolated_offset:Math.max(0,data.isolated_offset-100)}),'quiet'));if(data.next_isolated_offset!==null)pages.append(button('下一页未连通论文',()=>load({...filters,isolated_offset:data.next_isolated_offset}),'quiet'));}if(data.collection&&data.scope!=='collection_relations'){const current=Number(data.offset)||0;if(current>0)pages.append(button('上一页成员',()=>load({...initial,limit:50,offset:Math.max(0,current-50)}),'quiet'));if(data.has_next_members)pages.append(button('下一页成员',()=>load({...initial,limit:50,offset:current+50}),'quiet'));}
    canvas.hidden=!data.edges.length;
    if(!data.nodes.length&&!data.isolated_items?.length)detail.replaceChildren(h('p',{},'当前范围没有可显示的论文，请放宽年份或返回论文列表。'));
    else if(!data.edges.length)detail.replaceChildren(h('p',{},data.analysis_complete===false?'当前候选较多，尚未核对全部关系；可以缩小范围后查看。':'当前已采集数据中没有可显示的直接引用。可补齐引用资料，或从下方论文列表选择一篇展开。'));
    if(!data.edges.length){cy?.destroy();cy=null;observer?.disconnect();}if(data.edges.length&&typeof requestAnimationFrame==='function')requestAnimationFrame(()=>draw(preserve));
  }
  const form=h('form',{class:'panel search-filter-grid',onSubmit:event=>{event.preventDefault();load({...initial,limit:50,direction:direction.value,year_from:first.value,year_to:last.value});}},
    initial.collection_id?null:h('label',{},'关系方向',direction),h('label',{},'开始年份',first),h('label',{},'结束年份',last),h('button',{type:'submit'},'应用条件'));
  const root=h('div',{class:'citation-panel'},form,h('p',{class:'notice'},data.meaning+' 库外文献使用虚线菱形；蓝色边框表示查询起点。双击节点展开；全部展开只读取已入库关系。'),status,error,
    h('div',{class:'demo-toolbar'},...(initial.collection_id?[button('补齐本集合引用资料',()=>citationTaskDialog({collection_id:initial.collection_id,collection:collectionContext}))]:['outgoing','incoming'].map(way=>button(way==='incoming'?'补齐引用它的论文':'补齐它引用的论文',()=>citationTaskDialog({...initial,title:data.nodes.find(n=>n.seed)?.title,year:data.nodes.find(n=>n.seed)?.year,direction:way})))),h('a',{href:'#citation-jobs',class:'text-link'},'引用补全任务'),button('重置视图',()=>{first.value='';last.value='';direction.value='both';load({...initial,limit:50});},'quiet'),button('全部展开',()=>expandNodes([...data.nodes,...(data.isolated_items||[])],true)),stopExpand,h('label',{},'节点上限',capSelect),h('label',{},'布局',layoutMode),h('label',{},showNames,'显示论文名'),button('重新布局',()=>draw(),'quiet'),button('适合画布',()=>cy?.fit(undefined,40),'quiet')),
    h('div',{class:'panel form-stack'},h('label',{},'在图中查找论文',findNode),matches),liveStatus,h('div',{class:'citation-layout'},canvas,detail),expansion,pages,list);
  paint();return root;
}
export async function citationPage(params){
  const root=await citationPanel(params.get('source')?{source_id:params.get('source')}:{paper_id:params.get('paper')||''});
  return h('div',{},h('div',{class:'page-heading'},h('h1',{},'论文引用关系'),h('a',{href:'#search',class:'text-link'},'返回论文检索')),root);
}
