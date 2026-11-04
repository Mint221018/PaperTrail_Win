/** 图中收录申请与管理员审核；浏览器只提交意图，不信任客户端书目作为正式入库数据。 */
import {request} from './api.js';
import {h,button,openDialog,notify,externalLink} from './ui.js';
export const admissionState=state=>({pending:'待管理员审核',queued:'已批准，排队中',fetching:'正在获取元数据',processing:'正在检查与发布',waiting_quota:'等待额度恢复',waiting_source:'等待来源恢复',needs_auth:'管理员需检查Key',paused:'管理员已暂停',failed:'处理未完成',missing:'来源未找到唯一记录',needs_review:'资料待核对',complete:'已收录到主库',rejected:'已驳回',cancelled:'已停止或关联论文已回收'}[state]||state);
const listeners=new Set();
export function onAdmissionCreated(fn){listeners.add(fn);return ()=>listeners.delete(fn);}
/** 普通用户申请；管理员也先核对来源，再明确批准，完整保留审核记录。 */
export async function admissionDialog(node){
 try{
  const me=await request('/api/me');if(!me.user){notify('请通过右上角头像登录后申请收录。',true);return;}
  const note=h('textarea',{rows:3,maxlength:1000,'aria-label':'收录申请说明',placeholder:'可选：为什么希望收录这篇论文'});
  const error=h('p',{role:'alert'}),submit=h('button',{type:'submit'},me.user.role==='admin'?'登记并进入审核':'提交收录申请');
  const form=h('form',{class:'form-stack',onSubmit:async event=>{
   event.preventDefault();submit.disabled=true;error.textContent='';
   try{
    const result=await request('/api/admission-requests',{source_id:node.reference_source_id,note:note.value});
    if(result.existing){notify('主库已存在这篇论文，引用图正在关联。');for(const fn of listeners)fn({paper_id:result.paper_id,node});document.getElementById('dialog').close();return;}
    for(const fn of listeners)fn({request:result.request,node});
    form.replaceChildren(h('p',{},result.reused?'已关联现有申请，不会重复入库。':'申请已提交，等待管理员核对。'),h('a',{href:me.user.role==='admin'?'#admin/admissions':'#admissions',class:'text-link',onClick:()=>document.getElementById('dialog').close()},me.user.role==='admin'?'进入收录审核':'查看我的收录申请'),button('留在当前图',()=>document.getElementById('dialog').close(),'quiet'));
   }catch(problem){error.textContent=problem.message;submit.disabled=false;}
  }},h('h3',{},node.title),externalLink('核对来源',node.reference_source_id),h('p',{},'管理员核对后，按标准流程收录书目、摘要与来源已提供的参考文献；缺项会保留，不自动下载PDF，也不会自动加入你的论文集。'),h('label',{},'申请说明（可选）',note),error,submit);
  openDialog('申请收录到主论文库',form);
 }catch(problem){notify(problem.message,true);}
}
let cleanups=new Set();
export function disposeAdmissions(){for(const fn of cleanups)fn();cleanups.clear();}
/** 用户只查看本人订阅；管理员统一审核，页面打开期间低频刷新。 */
export async function admissionPage(admin=false){
 const me=await request('/api/me');if(!me.user)return h('section',{class:'panel'},h('h1',{},'论文收录申请'),h('p',{},'请先通过右上角头像登录。'));
 if(admin&&me.user.role!=='admin')return h('p',{},'需要管理员权限');
 let dead=false,timer=null;const root=h('div');cleanups.add(()=>{dead=true;clearTimeout(timer);});
 async function control(item,action,reason=''){
  try{await request('/api/admission-control',{id:item.id,action,reason});await load();return true;}catch(problem){notify(problem.message,true);return false;}
 }
 function review(item,action){
  const reason=h('textarea',{rows:3,minlength:3,maxlength:1000,required:true,'aria-label':'收录审核理由'}),error=h('p',{role:'alert'});
  openDialog(action==='approve'?'核对并批准收录':'驳回收录申请',h('form',{class:'form-stack',onSubmit:async event=>{event.preventDefault();if(await control(item,action,reason.value))document.getElementById('dialog').close();}},h('h3',{},item.title),externalLink('核对来源',item.source_id),h('p',{},action==='approve'?'将使用批准管理员的Key执行单篇标准入库；已有论文复用，不推进领域日期覆盖。':'请说明拒绝原因，申请人可以查看。'),h('label',{},'审核理由',reason),error,h('button',{type:'submit'},action==='approve'?'批准并排队收录':'确认驳回')));
 }
 async function load(){
  clearTimeout(timer);try{
   const result=await request('/api/admission-requests');if(dead)return;
   root.replaceChildren(h('div',{class:'page-heading'},h('div',{},h('h1',{},admin?'论文收录审核':'我的收录申请'),h('p',{},'申请、审核和执行结果集中查看；同一目标的活动申请合并处理。')),button('刷新',load,'quiet')),admin?h('a',{href:'#admin',class:'text-link'},'返回管理概览'):h('a',{href:'#graph',class:'text-link',hidden:true},''),...result.items.map(item=>h('section',{class:'panel stack'},h('h3',{},item.title),h('p',{},admissionState(item.state)),h('p',{},item.message||item.decision||'等待管理员核对'),item.next_run>Date.now()/1000?h('p',{},'预计下次尝试：'+new Date(item.next_run*1000).toLocaleString('zh-CN')):null,
    ...(item.applicants||[]).map(a=>h('p',{class:'small'},a.username+'：'+(a.note||'未填写说明'))),item.note?h('p',{},'我的说明：'+item.note):null,
    externalLink('查看来源',item.source_id),item.paper_id?h('a',{href:'#graph?paper='+item.paper_id,class:'text-link'},'打开主库论文与引用图'):null,
    h('div',{class:'demo-toolbar'},admin&&item.state==='pending'?button('核对并批准',()=>review(item,'approve')):null,admin&&item.state==='pending'?button('驳回',()=>review(item,'reject'),'quiet'):null,admin&&['queued','fetching','processing','waiting_quota','waiting_source','needs_auth'].includes(item.state)?button('暂停',()=>control(item,'pause'),'quiet'):null,admin&&['paused','failed','missing','needs_review','needs_auth','waiting_source','waiting_quota'].includes(item.state)?button('继续／重试',()=>control(item,'retry')):null,admin&&!['pending','complete','rejected','cancelled'].includes(item.state)?button('停止本次收录',()=>control(item,'cancel'),'quiet'):null),
    h('details',{},h('summary',{},'审核历史'),...item.history.map(row=>h('p',{class:'small'},({approve:'批准',reject:'驳回',pause:'暂停',retry:'重试',cancel:'停止'}[row.action]||row.action)+'：'+row.reason))))));
   if(!result.items.length)root.append(h('p',{},'暂无申请，可从引用图的库外论文节点发起。'));
   if(result.items.some(item=>!['complete','rejected','cancelled'].includes(item.state)))timer=setTimeout(()=>{if(!dead&&root.isConnected)load();},4000);
  }catch(problem){if(!dead)root.replaceChildren(h('p',{role:'alert'},problem.message),button('重试',load));}
 }
 await load();return root;
}

/** 以服务端验证的主库节点替换外部身份，保留当前已展开边，不重置到最初的一层图。 */
export function promoteGraphNode(graph,externalId,paper){
 const nodes=new Map();for(const old of graph.nodes){const node=old.id===externalId?{...paper,seed:old.seed}:old;const previous=nodes.get(node.id);nodes.set(node.id,{...previous,...node,...(node.id===paper.id?paper:{}),seed:!!(previous?.seed||node.seed)});}
 const edges=new Map();for(const old of graph.edges){const source=old.source===externalId?paper.id:old.source,target=old.target===externalId?paper.id:old.target;if(source===target)continue;const id=source+'>'+target;const previous=edges.get(id);edges.set(id,{...old,id,source,target,evidence:[...new Map([...(previous?.evidence||[]),...(old.evidence||[])].map(item=>[JSON.stringify(item),item])).values()]});}
 return {...graph,nodes:[...nodes.values()],edges:[...edges.values()]};
}
