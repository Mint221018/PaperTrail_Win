/** 系统论文集AI命名：后台设置、异步状态、可编辑候选及明确发布；刷新不自动付费。 */
import {request} from './api.js';
import {h,button,openDialog,notify} from './ui.js';
import {dialogState,restoreDialog,topicPaper} from './topic-ui.js';
const call=(path,data)=>request('/api/admin/naming/'+path,data);
const safe=task=>async()=>{try{await task();}catch(error){notify(error.message,true);}};
const sampleNote=policy=>policy
  ?'按本组的'+policy.rate_percent+'%抽取题名，至少'+policy.minimum+'篇，最多'+policy.maximum+'篇。不足下限时取全部。约'+policy.abstract_rate_percent+'%的样本附有效摘要，最多'+policy.abstract_maximum+'篇。'
  :'将向DeepSeek发送抽取的题名与部分有效摘要。';
const stamp=n=>n?new Date(n*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'—';
export const namingState=state=>({queued:'排队中',processing:'正在生成',waiting:'等待来源恢复',ready:'已生成，待人工核对',failed:'生成失败',cancelled:'已取消'}[state]||state);

/** 设置折叠区仅在展开时读取；保存不进行付费调用，测试连接由管理员手动触发。 */
export function namingSettingsPanel(){
  const slot=h('div',{class:'admin-flow'}),root=h('details',{class:'admin-card'},h('summary',{},'DeepSeek命名设置'),slot);
  let loaded=false;
  const load=async()=>{
    const settings=await call('settings');
    const key=h('input',{type:'password',autocomplete:'off',maxlength:512,'aria-label':'DeepSeek API Key',placeholder:settings.configured?'已配置，留空保留当前Key':'输入你的DeepSeekKey'});
    const model=h('input',{value:settings.model,maxlength:100,'aria-label':'DeepSeek模型名称'});
    const message=h('p',{role:'status'});
    let busy=false;
    const act=action=>safe(async()=>{
      if(busy)return;busy=true;const secret=key.value.trim();key.value='';
      try{
        const result=await call(action==='verify'?'verify':'settings',action==='verify'?{}:{action,model:model.value,key:secret,expected_revision:settings.revision});
        if(action==='verify')message.textContent=result.message+(result.usage?'；本次消耗'+(result.usage.total_tokens??'未知')+'Token':'');
        else{await load();notify(result.message);}
      }finally{busy=false;}
    });
    slot.replaceChildren(h('p',{class:'admin-secondary'},'当前来源 '+settings.source+(settings.hint?' · '+settings.hint:'')),
      h('div',{class:'admin-fields'},h('label',{},'API Key',key),h('label',{},'模型名称',model)),
      h('div',{class:'admin-inline-actions'},button('保存配置',act('save')),button('测试已保存配置的连接',act('verify'),'quiet'),button('移除后台Key',act('remove'),'quiet')),message,
      h('p',{class:'admin-secondary'},'测试连接会消耗少量Token。'),
      h('details',{class:'admin-disclosure'},h('summary',{},'使用范围与配置优先级'),
        h('p',{},'用于系统论文集的名称和简介。Key加密保存在本机。后台配置优先于 .env，移除后台Key后回退到环境变量。'),
        h('p',{},sampleNote(settings.sampling))));
  };
  root.addEventListener('toggle',safe(async()=>{if(root.open&&!loaded){await load();loaded=true;}}));
  return root;
}

/** 独立弹框避免覆盖原有发布表单；轮询只替换状态，不覆盖管理员正在编辑的文本。 */
export async function namingDialog(job,topic,refresh){
  const parent=dialogState();
  const query=new URLSearchParams({job_id:job.id,topic_no:topic.topic_no});
  let data=await call('status?'+query),selected=null,published=data.publication;
  let token=crypto.randomUUID(),pending=false,dirty=false;
  const name=h('input',{value:published?.label||topic.label,maxlength:100,'aria-label':'建议论文集名称'});
  const summary=h('textarea',{rows:5,maxlength:1000,'aria-label':'建议论文集简介'},published?.summary||topic.summary||'');
  const changed=()=>{dirty=true;};name.addEventListener('input',changed);summary.addEventListener('input',changed);
  const status=h('div',{class:'stack','aria-live':'polite'}),basis=h('div',{class:'stack'}),error=h('p',{role:'alert'}),tasks=h('div',{class:'stack'});
  const publish=button(job.state==='ready'?'确认名称与简介（随主题公开）':'确认发布名称与简介',safe(async()=>{
    if(!selected||selected.state!=='ready'||selected.result?.status==='insufficient_evidence'||pending)return;pending=true;publish.disabled=true;
    try{
      const result=await call('publish',{id:selected.id,label:name.value,summary:summary.value,expected_revision:published?.revision||0});
      published={revision:result.revision,label:name.value,summary:summary.value};dirty=false;
      notify('名称与简介已发布；成员、引用和热点统计不变。');await reload();
    }finally{pending=false;publish.disabled=!selected||selected.state!=='ready'||selected.result?.status==='insufficient_evidence';}
  }));
  publish.disabled=true;
  const inspect=async (task,adopt=true)=>{
    const detail=await call('detail?id='+task.id),result=detail.result;
    selected=task;dirty=false;
    if(adopt&&result?.suggested_name)name.value=result.suggested_name;
    if(adopt&&result?.suggested_summary)summary.value=result.suggested_summary;
    publish.disabled=task.state!=='ready'||!result||result.status==='insufficient_evidence';
    const material=detail.input.material;
    basis.replaceChildren(h('p',{class:result?.status==='needs_review'?'notice':'small muted'},result?.review_note||'请核对名称与简介后再发布。'),
      h('p',{},'本次使用'+material.sample_count+'/'+material.member_count+'篇。'+
        (material.abstract_count==null?'':material.abstract_count+'篇附摘要，'+(material.sample_count-material.abstract_count)+'篇仅提供题名。')+
        material.sampling_description),
      h('h4',{},'支撑命名的论文'),...(result?.evidence_paper_ids||[]).map(id=>{
        const paper=material.papers.find(p=>p.paper_id===id);
        return button(paper.title,safe(()=>topicPaper(paper,'返回命名审核')),'quiet');
      }),
      h('details',{},h('summary',{},'查看输入、提示词与原始结果'),h('pre',{class:'naming-evidence'},JSON.stringify({model:detail.model,prompt_version:detail.prompt_version,fingerprint:detail.fingerprint,usage:detail.usage,input:detail.input,raw_output:detail.raw_output},null,2))));
  };
  const generate=force=>safe(async()=>{
    if(pending)return;pending=true;
    try{
      const value=await call('generate',{job_id:job.id,topic_no:topic.topic_no,request_token:token,force});
      token=crypto.randomUUID();await reload();
      if(value.task.state==='ready')await inspect(value.task);
      else notify(value.reused?'已有任务，将继续等待结果。':'已加入后台命名队列。');
    }finally{pending=false;}
  });
  const normal=button('生成名称与简介',generate(false));
  const again=button('重新生成（再次调用API）',generate(true),'quiet');
  const activeStates=['queued','processing','waiting'];
  function paint(){
    const active=data.items.find(t=>activeStates.includes(t.state));
    normal.disabled=again.disabled=Boolean(active);
    status.replaceChildren(...[h('p',{},active?namingState(active.state)+(active.next_run?'；预计继续：'+stamp(active.next_run):''):'没有正在执行的命名任务'),
      active?button('取消命名任务',safe(async()=>{await call('cancel',{id:active.id});await reload();}),'quiet'):null].filter(Boolean));
    tasks.replaceChildren(h('h4',{},'最近执行记录'),...data.items.map(t=>h('section',{class:'history-entry'},
      h('p',{},stamp(t.created)+' · '+namingState(t.state)+' · '+t.model+' · 尝试'+t.attempt+'次'),
      t.error?h('p',{class:'notice'},t.error):null,h('p',{class:'small muted'},'Token用量：'+(t.usage.total_tokens??'尚无用量记录')),
      ['ready','failed'].includes(t.state)?button(t.state==='ready'?'查看并采用这次建议':'查看本次输入与结果',safe(()=>inspect(t)),'quiet'):null)),
      h('details',{},h('summary',{},'名称与简介发布历史'),...data.history.map(v=>h('p',{},'第'+v.revision+'版 · '+stamp(v.created)+' · '+v.label+'：'+v.summary))));
  }
  async function reload(){data=await call('status?'+query);paint();}
  paint();
  const root=h('div',{class:'stack naming-review'},h('p',{},'原始聚类名称：'+(topic.original_label||topic.label)),
    h('p',{},sampleNote(data.sampling)+' 样本发送给DeepSeek，建议由管理员确认后发布。'),
    h('div',{class:'history-actions'},normal,again,button('刷新命名状态',safe(reload),'quiet')),status,
    h('label',{},'论文集名称（可编辑）',name),h('label',{},'论文集简介（可编辑）',summary),basis,publish,error,tasks,
    button('返回分析预览',safe(async()=>{
      if(!published){restoreDialog(parent);return;}
      // 发布后重新读取名称，恢复原表单的其他未保存输入，避免旧名称覆盖新展示版。
      const fields=[...parent.flatMap(n=>[...n.querySelectorAll('input,textarea,select')])].map(n=>({label:n.getAttribute('aria-label'),value:n.value,checked:n.checked}));
      const {topicReview}=await import('./topic-admin.js');await topicReview(job.id,refresh);
      for(const field of fields){
        if(!field.label||field.label==='主题'+(topic.topic_no+1)+'名称')continue;
        const input=[...document.getElementById('dialog').querySelectorAll('input,textarea,select')].find(n=>n.getAttribute('aria-label')===field.label);
        if(input){input.value=field.value;input.checked=field.checked;}
      }
    }),'quiet'));
  openDialog('生成并核对名称与简介',root);
  const completed=data.items.find(t=>t.state==='ready');if(completed)await inspect(completed,!published);
  const poll=async()=>{
    if(!root.isConnected||!document.getElementById('dialog').open)return;
    try{
      await reload();
      error.textContent='';
      const latest=data.items.find(t=>t.state==='ready');
      if(latest&&!dirty&&!selected)await inspect(latest);
    }catch(e){error.textContent='状态暂未刷新；可手动刷新，将自动重试。';}
    if(root.isConnected)setTimeout(poll,2500);
  };
  // 仅弹框打开时轮询本地状态；不调用模型，不因完成一次任务而停止后续任务刷新。
  setTimeout(poll,2500);
}
