/** 用户按需引用补全：明确范围与上限，任务关闭网页后仍由服务端继续。 */
import {request} from './api.js';
import {h,button,openDialog,notify} from './ui.js';
export const citationState=state=>({queued:'排队中',working:'正在补全',waiting_quota:'等待额度恢复',waiting_source:'等待来源或归档恢复',needs_auth:'需要检查数据源Key',paused:'已暂停',limited:'达到处理上限',failed:'处理未完成',archiving:'正在归档',complete:'已完成',completed_with_gaps:'已完成，有资料缺项',cancelled:'已取消'}[state]||state);
const createdListeners=new Set();
/** 图页订阅任务创建；返回true表示已在当前页接管进度展示。 */
export function onCitationCreated(listener){createdListeners.add(listener);return ()=>createdListeners.delete(listener);}
const input=(label,value,min,max)=>h('input',{type:'number',value,min,max,required:true,'aria-label':label});
/** 表单仅创建持久任务；普通用户可操作，凭据始终属于任务发起者。 */
export async function citationTaskDialog(target){
  try{
    const me=await request('/api/me');if(!me.user){notify('请先通过右上角头像登录，再补齐引用资料。',true);return;}
    const collection=target.collection||null,incoming=target.direction==='incoming';
    const yearFrom=input('引用者开始年份',target.year||2020,1900,new Date().getFullYear()),yearTo=input('引用者结束年份',new Date().getFullYear(),1900,new Date().getFullYear());
    const depth=input('追溯层数',1,1,5),years=input('向前追溯年数',5,0,100);
    const nodes=input('最多处理论文数',collection?Math.max(5000,collection.paper_count||0):1000,1,10000);
    const edges=input('最多处理引用关系',10000,1,100000);
    const crossref=h('input',{type:'checkbox',checked:true,'aria-label':'Crossref补漏'});
    const error=h('p',{role:'alert',class:'error-text'}),submit=h('button',{type:'submit'},'开始补齐引用');
    const form=h('form',{class:'form-stack',onSubmit:async event=>{
      event.preventDefault();submit.disabled=true;error.textContent='';
      try{
        const payload={...(target.collection_id?{collection_id:target.collection_id,expected_branch_id:collection?.active_branch_id,expected_branch_generation:collection?.branch_generation}:target.paper_id?{paper_id:target.paper_id}:{source_id:target.source_id}),direction:incoming?'incoming':'outgoing',...(incoming?{year_from:Number(yearFrom.value),year_to:Number(yearTo.value)}:{}),depth:collection?1:Number(depth.value),lookback:collection?0:Number(years.value),max_nodes:Number(nodes.value),max_edges:Number(edges.value),crossref:!incoming&&crossref.checked};
        const result=await request('/api/citation-jobs',payload);
        let stay=false;for(const listener of createdListeners){try{stay=listener({job:result.job,target})||stay;}catch(problem){notify('任务已创建，图页订阅未启动；可从任务列表查看。',true);}}
        if(stay){document.getElementById('dialog').close();return;}
        form.replaceChildren(h('p',{},(result.reused?'已复用现有任务。':'引用补全已排队。')+'起点、范围与进度已保存在服务端，关闭页面仍可继续。'),h('p',{class:'small muted'},'结果统一保存到公共引用目录，不会自动加入个人集合。完成后刷新引用图即可查看。'),h('a',{href:'#citation-jobs?id='+result.job.id,class:'text-link',onClick:()=>document.getElementById('dialog').close()},'查看进度与结果 →'),button('返回当前页面',()=>document.getElementById('dialog').close(),'quiet'));
      }catch(problem){error.textContent=problem.message;submit.disabled=false;}
    }},h('h3',{},collection?collection.name:target.title||'选定论文'),
      h('p',{},collection?'对当前分支的全部成员补一层引用，不随图上的年份筛选或分页变化。创建后冻结成员清单。':incoming?'第一层是引用这篇论文的后续论文；第二层是继续引用这些后续论文的论文。':'从这篇论文引用的文献向前追溯。第一层是它引用的论文，第二层是这些论文的参考文献。'),
      collection?null:h('label',{},incoming?'向后追踪层数':'追溯层数',depth),collection?null:incoming?h('div',{class:'form-stack'},h('label',{},'引用者开始年份',yearFrom),h('label',{},'引用者结束年份',yearTo)):h('label',{},'向前追溯几年（0表示不限制年份）',years),
      collection?null:incoming?h('p',{class:'small muted'},'每一层均按所选发表年份查询OpenAlex引用者。来源可能漏收，结果不等于全部被引次数；不使用Crossref反查。'):h('p',{class:'small muted'},'以起点论文的发表年份为基准。更早文献的已发现引用仍保存，但不继续抓它的参考文献；年份未知时不越过边界。'),
      h('details',{},h('summary',{},'处理上限与来源补漏'),h('label',{},incoming?'最多处理论文数（含引用者书目）':'最多处理论文数（含被引论文书目）',nodes),h('label',{},'最多处理引用关系',edges),incoming?null:h('label',{},crossref,'OpenAlex缺项时按可靠DOI使用Crossref补漏')),
      h('p',{class:'small muted'},'只补引用与必要题名、作者、年份等信息，不默认下载PDF。已取得资料复用；额度受限时保存进度并等待恢复。达到上限会暂停，可提高上限继续。'),error,submit);
    openDialog(collection?'补齐本集合引用资料':incoming?'补齐引用它的论文':'补齐它引用的论文',form);
  }catch(problem){notify(problem.message,true);}
}
let cleanups=new Set();
export function disposeCitationTasks(){for(const cleanup of cleanups)cleanup();cleanups.clear();}
const terminal=state=>['complete','completed_with_gaps','cancelled'].includes(state);
export function citationJobControls(state) {
  const controls = [];
  if (!terminal(state) && !['paused','failed','limited','needs_auth'].includes(state)) controls.push('pause');
  if (['paused','failed','needs_auth'].includes(state)) controls.push('resume');
  if (state === 'limited') controls.push('limits');
  if (['failed','completed_with_gaps'].includes(state)) controls.push('retry');
  if (!terminal(state)) controls.push('cancel');
  return controls;
}
export const citationItemState = state => ({
  pending:'待处理',working:'处理中',complete:'已处理',reused:'已复用',missing:'来源缺项',
  missing_year:'年份待核对',needs_review:'身份待核对',failed:'未完成'
}[state] || state);

function countText(job){return '起点'+job.roots+'篇 · 已处理'+job.visited+'/'+job.params.max_nodes+'个论文节点 · 关系处理'+job.seen_edges+'/'+job.params.max_edges+'条 · 新增'+job.new_edges+'条来源关系登记';}
/** 只轮询用户已打开的任务页；离开页面即释放定时器，不自动创建抓取任务。 */
export async function citationJobsPage(params){
  const me=await request('/api/me');if(!me.user)return h('section',{class:'panel'},h('h1',{},'引用补全任务'),h('p',{},'请先登录查看和管理自己的引用补全任务。'),h('a',{href:'#account'},'前往登录'));
  let dead=false,timer=null;const root=h('div'),selected=params.get('id'),offset=Number(params.get('offset'))||0;
  const cleanup=()=>{dead=true;clearTimeout(timer);};cleanups.add(cleanup);
  async function change(job,action,extra={}){
    try{await request('/api/citation-jobs/control',{id:job.id,action,...extra});await load();return true;}catch(problem){notify(problem.message,true);return false;}
  }
  function raiseLimits(job){
    const nodes=input('提高论文上限',Math.min(10000,Math.max(job.params.max_nodes+1,job.params.max_nodes*2)),job.params.max_nodes,10000);
    const edges=input('提高关系上限',Math.min(100000,Math.max(job.params.max_edges+1,job.params.max_edges*2)),job.params.max_edges,100000);
    openDialog('提高上限并继续',h('form',{class:'form-stack',onSubmit:async event=>{event.preventDefault();if(await change(job,'resume',{max_nodes:Number(nodes.value),max_edges:Number(edges.value)}))document.getElementById('dialog').close();}},h('label',{},'最多处理论文数',nodes),h('label',{},'最多处理引用关系',edges),h('p',{},'只继续未完成项；系统上限为10000个处理节点、100000条处理关系。更大范围可分集合或从单篇分步补全。'),h('button',{type:'submit'},'保存上限并继续')));
  }
  function card(job){
    const controls = citationJobControls(job.state);
    return h('section',{class:'panel stack'},h('h3',{},job.label),h('p',{},citationState(job.state)+' · 发起者：'+job.owner),h('p',{class:'small muted'},countText(job)),
      h('p',{},job.message||'按既有缓存和来源可用情况补齐'),job.result?.verified?h('p',{class:'small muted'},'HDFS归档与Spark读回核验完成；本次归档包含'+(job.result.canonical_edges??0)+'条去重引用关系。'):null,job.next_run>Date.now()/1000?h('p',{class:'small'},'预计下次尝试：'+new Date(job.next_run*1000).toLocaleString('zh-CN')):null,
      h('p',{class:'small muted'},(job.params.direction==='incoming'?'引用它的论文 · '+job.params.year_from+'—'+job.params.year_to+'年 · ':'它引用的论文 · ')+'最多'+job.params.depth+'层；'+(job.params.direction==='incoming'?'按所选年份查询':job.params.lookback?'以起点年份向前'+job.params.lookback+'年':'不限制年份')+'。已发现关系保留，边界限制继续展开。'),
      h('div',{class:'demo-toolbar'},h('a',{href:'#citation-jobs?id='+job.id,class:'text-link'},'查看逐项结果'),
        controls.includes('pause')?button('暂停',()=>change(job,'pause'),'quiet'):null,
        controls.includes('resume')?button('继续未完成项',()=>change(job,'resume')):null,
        controls.includes('limits')?button('提高上限并继续',()=>raiseLimits(job)):null,
        controls.includes('retry')?button('重试失败与缺项',()=>change(job,'retry'),'quiet'):null,
        controls.includes('cancel')?button('取消任务',()=>change(job,'cancel'),'quiet'):null,
        job.collection_id?h('a',{href:'#collection/'+job.collection_id+'?tab=graph',class:'text-link'},'查看集合引用图'):null));
  }
  async function load(){
    clearTimeout(timer);
    try{
      const result=selected?await request('/api/citation-job?'+new URLSearchParams({id:selected,offset})):await request('/api/citation-jobs');if(dead)return;
      const jobs=selected?[result.job]:result.items;
      root.replaceChildren(...[h('div',{class:'page-heading'},h('div',{},h('h1',{},'引用补全任务'),h('p',{},'查看范围、已保存结果和等待原因；图上的资料由所有论文集共享。')),button('刷新',load,'quiet')),
        selected?h('a',{href:'#citation-jobs',class:'text-link'},'返回任务列表'):null,...jobs.map(card),jobs.length?null:h('p',{},'尚无任务。可从论文详情或论文集发起引用补全。')].filter(node=>node!=null));
      if(selected){
        root.append(h('section',{class:'panel'},h('h2',{},'逐项结果'),...result.items.map(item=>h('article',{class:'citation-task-item'},h('strong',{},item.title),h('p',{class:'small muted'},(item.depth?'第'+item.depth+'层'+(result.job.params.direction==='incoming'?'引用者':'参考文献'):'起点论文')+' · '+(item.phase==='incoming'?'寻找引用它的论文':item.phase==='relations'?'引用关系':'必要书目')+' · '+citationItemState(item.state)),h('p',{},item.reason||''),h('a',{href:'#graph?'+new URLSearchParams(item.paper_id?{paper:item.paper_id}:{source:item.source_id}),class:'text-link'},'查看这篇论文的引用图'))),
          h('div',{class:'demo-toolbar'},offset? h('a',{href:'#citation-jobs?id='+selected+'&offset='+Math.max(0,offset-50)},'上一页'):null,offset+result.items.length<result.job.total?h('a',{href:'#citation-jobs?id='+selected+'&offset='+(offset+50)},'下一页'):null)));
      }
      if(jobs.some(job=>!terminal(job.state)))timer=setTimeout(()=>{if(root.isConnected&&!dead)load();},2500);
    }catch(problem){if(!dead)root.replaceChildren(h('p',{role:'alert'},problem.message),button('重试',load));}
  }
  await load();return root;
}
