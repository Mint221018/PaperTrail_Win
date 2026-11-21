/** 数据生命周期界面：盘点、确认、执行与永久清理分别呈现，始终使用服务端清单。 */
import {h,button,notify,openDialog,adminTable,pill} from './ui.js';
import {request} from './api.js';

export const lifecycleState=value=>({scanning:'盘点中，尚未删除',preview:'等待确认',queued:'等待执行',moving:'回收文件中',metadata:'清理数据库关联',compacting:'整理数据库空间',trashed:'已移至回收站',restore_queue:'等待恢复',restoring:'恢复中',restore_cleaning:'恢复已完成，清理快照中',restored:'已恢复',purge_queue:'等待永久清理',purging:'永久清理中',purged:'已永久清理',failed:'操作中断，可检查重试'}[value]||value);
export const sizeText=value=>{let n=Number(value||0),i=0;const units=['B','KiB','MiB','GiB','TiB'];while(n>=1024&&i<units.length-1){n/=1024;i++;}return n.toFixed(i?1:0)+units[i];};
const kindText=value=>({fulltext:'论文文件与提取文本',raw:'原始数据',ingest:'采集批次',derived:'整理结果',admin:'更新归档',pilot:'批处理缓存',enrichment:'资料补全',discovery:'发现批次',retired:'历史试验数据',backups:'旧备份',reports:'报告',quality:'质量检查',processed:'Spark处理结果',library:'论文库归档'}[value]||value);
const ask=async fn=>{try{await fn();}catch(error){notify(error.message,true);}};

export async function deleteTaskDialog(key,refresh) {
  try {
    const data=await request('/api/admin/task-delete-preview?key='+encodeURIComponent(key));
    const input=h('input',{'aria-label':'确认删除任务',placeholder:'输入“删除任务”',autocomplete:'off'});
    openDialog('删除任务记录',h('div',{class:'stack'},h('p',{},data.note),h('p',{},'共影响'+data.count+'个关联任务：'+data.tasks.map(t=>t.kind+'#'+t.id).join('、')),
      h('label',{},'确认文字',input),button('停止并删除任务',()=>ask(async()=>{
        if(input.value!=='删除任务')throw new Error('请输入“删除任务”，论文和文件会保留。');
        await request('/api/admin/task-delete',{key,confirmation:input.value,preview_hash:data.preview_hash});document.getElementById('dialog').close();location.hash='#admin/data';await refresh();notify('已排队；后台取得工作锁后停止任务，论文数据保留。');
      }),'danger')));
  } catch(error){notify(error.message,true);}
}

export async function lifecycleDialog(id,refresh,offset=0,retainedOffset=0) {
  try {
    const data=await request('/api/admin/data-detail?id='+encodeURIComponent(id)+'&offset='+offset+'&limit=50&retained_offset='+retainedOffset);
    const s=data.summary;
    const input=h('input',{'aria-label':'确认数据操作',placeholder:data.state==='preview'?'输入“删除数据”':'输入“永久清理”',autocomplete:'off'});
    const action=(label,name,confirmation=false)=>button(label,()=>ask(async()=>{
      const expected=name==='confirm'?'删除数据':name==='purge'?'永久清理':'';
      if(confirmation&&input.value!==expected)throw new Error('请输入“'+expected+'”。');
      await request('/api/admin/data-action',{id,action:name,confirmation:confirmation?input.value:''});document.getElementById('dialog').close();await refresh();notify('操作已排队，可在数据管理页查看逐项进度。');
    }),name==='purge'||name==='confirm'?'danger':'quiet');
    openDialog('数据操作 · '+lifecycleState(data.state),h('div',{class:'stack'},
      h('p',{},s.note||'原始数据、文件和查询库分别记录进度。'),
      h('p',{},'论文'+(s.papers??'不变')+'篇；'+(s.pending_pages||0)+'页分页缓存；本地文件'+sizeText(s.local_bytes)+'；HDFS'+sizeText(s.hdfs_bytes)+'；文件或目录'+(s.files??0)+'个。'),
      s.database_bytes?h('p',{},'查询数据库目前占'+sizeText(s.database_bytes)+'；删除前会保存临时恢复快照，永久清理时一并移除。'):null,
      s.branch_draft_entries?h('p',{class:'notice'},'另涉及'+s.branch_draft_entries+'个非活动研究分支的整理条目，私人备注及版本依据保留；公共论文回收后，需先恢复公共数据才能切换到该分支。'):null,
      s.history_entries?h('p',{class:'notice'},'涉及'+s.history_entries+'个论文集历史条目：保存时的书目和备注保留；原文可被回收。公共论文移除后，需先恢复公共数据才能将旧历史恢复到当前整理。'):null,
      s.protected_collections?h('p',{class:'notice'},'涉及'+s.protected_collections+'个个人集合条目。'+(s.allow_collections?'已明确选择同步移除条目，空集合定义保留。':'当前受到保护，请重新预览并明确选择是否移除条目。')):null,
      data.error?h('p',{class:'notice'},data.error):null,
      data.state==='preview'?h('p',{},'确认后会停止采集并关闭自动更新，先保存私有元数据快照，再逐项回收文件。仅清理清单所列位置。'):null,
      data.state==='trashed'?h('p',{},'恢复不会自动启动采集。永久清理将删除回收文件和恢复快照，不可撤销。'):null,
      ['preview','trashed'].includes(data.state)&&data.kind!=='task'?h('label',{},'确认文字',input):null,
      h('div',{class:'paper-reading-actions'},data.state==='preview'?action('确认删除，移至回收站','confirm',true):null,data.state==='preview'?action('放弃预览','discard'):null,
        data.state==='trashed'?action('恢复','restore'):null,data.state==='trashed'&&data.kind!=='task'?action('永久清理','purge',true):null,
        data.state==='failed'?action('重试失败步骤','retry'):null,data.state==='failed'&&data.action!=='purge'?action('回滚并恢复','restore'):null,
        button('刷新此操作',()=>lifecycleDialog(id,refresh,offset),'quiet')),
      h('h3',{},'文件清单（第'+(data.file_total?offset+1:0)+'至'+Math.min(offset+data.files.length,data.file_total)+'项，共'+data.file_total+'项）'),
      adminTable('文件清单',[['位置与资源'],['大小与状态','status']],data.files.map(file=>[
        [h('strong',{},(file.backend==='hdfs'?'HDFS · ':'本地 · ')+kindText(file.kind)),h('p',{class:'storage-path'},file.path)],
        [sizeText(file.bytes),h('p',{class:'admin-secondary'},({pending:'待处理',moving:'正在回收，可恢复',restoring:'正在恢复',unchanged:'原文件保留',moved:'已回收',missing:'原位置不存在',restored:'已恢复',purged:'已永久清理'}[file.state]||file.state))],
      ]),'无待处理文件。'),
      h('div',{class:'paper-reading-actions'},offset>0?button('上一页文件',()=>lifecycleDialog(id,refresh,Math.max(0,offset-50)),'quiet'):null,offset+data.files.length<data.file_total?button('下一页文件',()=>lifecycleDialog(id,refresh,offset+50),'quiet'):null),
      h('details',{},h('summary',{},'保留的共享/未确认资源（共'+(data.retained_total??s.retained_total??0)+'项）'),...(data.retained||s.retained||[]).map(item=>h('p',{class:'storage-path'},item.path+'：'+item.reason)),h('div',{class:'paper-reading-actions'},retainedOffset>0?button('上一页保留项',()=>lifecycleDialog(id,refresh,offset,Math.max(0,retainedOffset-50)),'quiet'):null,retainedOffset+(data.retained||[]).length<(data.retained_total||0)?button('下一页保留项',()=>lifecycleDialog(id,refresh,offset,retainedOffset+50),'quiet'):null)),
      h('details',{},h('summary',{},'执行记录'),...(data.events||[]).map(event=>h('p',{},event.message)))));
  } catch(error){notify(error.message,true);}
}

export async function dataManagement(refresh,filters={}) {
  // 概览与论文页互不依赖，同时读取，避免翻页串行等待两个接口。
  const [data,paperData]=await Promise.all([
    request('/api/admin/data?offset='+(filters.offset||0)+'&limit=20'),
    request('/api/admin/data-papers?q='+encodeURIComponent(filters.q||'')+'&offset='+(filters.paperOffset||0)+'&limit=20')
  ]);
  const chosen=filters.selected||(filters.selected=new Set());
  const selectionTitle=h('h2',{},'选择论文（已选'+chosen.size+'篇）');
  const scope=h('select',{'aria-label':'删除数据范围'},h('option',{value:'all'},'整个论文库及关联文件'),
    h('option',{value:'plan',disabled:!data.plans.length},'指定收录范围'),h('option',{value:'papers'},'勾选论文'));
  const plan=h('select',{'aria-label':'要清理的收录范围',onChange:event=>{filters.planId=event.target.value;}},
    data.plans.map(p=>h('option',{value:p.id,selected:String(p.id)===filters.planId},'范围#'+p.id+' · '+p.start_day+'起 · '+p.papers+'篇')));
  const planField=h('label',{},'收录范围',plan);
  const toggleOption=(key,label,defaultValue=false)=>h('input',{type:'checkbox',checked:filters[key]??defaultValue,'aria-label':label,
    onChange:event=>{filters[key]=event.target.checked;}});
  const history=toggleOption('includeHistory','包含历史试验数据和旧备份',true);
  const reference=toggleOption('includeReference','包含DBLP基础目录');
  const collections=toggleOption('allowCollections','允许移除个人集合条目');
  const allOptions=h('div',{class:'admin-choice-list'},
    h('label',{class:'checkbox-line'},history,'包含历史试验数据和旧备份'),
    h('label',{class:'checkbox-line'},reference,'包含DBLP基础目录'));
  scope.value=filters.scope||(chosen.size?'papers':'all');
  function showScope(){
    filters.scope=scope.value;
    planField.hidden=scope.value!=='plan';
    allOptions.hidden=scope.value!=='all';
  }
  showScope();
  scope.addEventListener('change',showScope);

  const query=h('input',{'aria-label':'搜索待删除论文',value:filters.q||'',placeholder:'题名或摘要关键词'});
  const search=h('form',{class:'admin-inline-actions admin-data-search',onSubmit:async event=>{
    event.preventDefault();filters.q=query.value;filters.paperOffset=0;await refresh();
  }}, query,h('button',{type:'submit'},'搜索论文'));
  const rows=paperData.items.map(paper=>[
    h('input',{type:'checkbox',checked:chosen.has(paper.paper_id),'aria-label':'选择删除 '+paper.title,onChange:event=>{
      if(event.target.checked)chosen.add(paper.paper_id);else chosen.delete(paper.paper_id);
      scope.value='papers';showScope();selectionTitle.textContent='选择论文（已选'+chosen.size+'篇）';
    }}),
    [h('strong',{},paper.title),h('p',{class:'admin-secondary admin-narrow'},paper.year||'年份暂缺')],
    paper.year||'年份暂缺',
  ]);
  const preview=button('先盘点并生成删除预览',()=>ask(async()=>{
    const selected=scope.value||'all';
    if(selected==='papers'&&!chosen.size)throw new Error('请先勾选要删除的论文');
    preview.disabled=true;
    try{
      await request('/api/admin/data-preview',{scope:selected,plan_id:Number(plan.value),paper_ids:[...chosen],
        include_history:history.checked,include_reference:reference.checked,allow_collections:collections.checked});
      await refresh();notify('正在后台盘点；尚未删除。完成后打开预览确认。');
    }finally{preview.disabled=false;}
  }),data.blocked?'quiet':'');
  const list=h('section',{class:'admin-card'},
    h('header',{class:'admin-card-header'},selectionTitle,search),
    adminTable('待盘点论文',[['选择','check'],['论文'],['年份','time']],rows,'没有匹配的论文。'),
    h('div',{class:'admin-pager admin-footer-note'},h('span',{},'共'+paperData.total+'篇 · 跨页保留勾选'),
      h('div',{class:'admin-inline-actions'},
        filters.paperOffset>0?button('上一页论文',async()=>{filters.paperOffset=Math.max(0,filters.paperOffset-20);await refresh();},'quiet'):null,
        (filters.paperOffset||0)+rows.length<paperData.total?button('下一页论文',async()=>{filters.paperOffset=(filters.paperOffset||0)+20;await refresh();},'quiet'):null)));
  const action=h('section',{class:'admin-card admin-data-preview'},h('h2',{},'删除预览'),
    h('p',{class:'admin-secondary'},'先盘点关联资源，确认清单后才移至回收站。'),
    h('div',{class:'admin-fields'},h('label',{},'操作范围',scope),planField),
    h('details',{class:'admin-disclosure'},h('summary',{},'共享资源与个人集合选项'),allOptions,
      h('label',{class:'checkbox-line'},collections,'允许移除个人集合条目（集合名称保留）'),
      h('p',{},'按范围清理会保留其他范围仍使用的论文及共享资源。未登记归属的历史数据可按论文选择。')),
    h('div',{class:'admin-inline-actions'},preview));
  const records=data.items.map(job=>[
    [h('strong',{},(job.kind==='task'?'任务记录':'论文数据')+' · '+job.id.slice(0,8)),
      h('p',{class:'admin-secondary'},job.kind==='task'?'关联任务 '+(job.summary.tasks??'待盘点')+' 个':
        ({all:'整个论文库',plan:'指定收录范围',papers:'勾选论文'}[job.summary.scope]||'盘点中')+' · 论文 '+(job.summary.papers??'待盘点')+' 篇'),
      job.summary.note?h('p',{class:'admin-secondary admin-row-summary'},job.summary.note):null,
      job.error?h('p',{class:'error-text'},job.error):null,
      h('p',{class:'admin-secondary admin-narrow'},new Date(job.created*1000).toLocaleString('zh-CN'))],
    pill(lifecycleState(job.state)),
    new Date(job.created*1000).toLocaleString('zh-CN'),
    button('查看清单与操作',()=>lifecycleDialog(job.id,refresh),'quiet'),
  ]);
  return [
    h('section',{class:'admin-card'},
      h('header',{class:'admin-card-header'},h('h2',{},'论文与文件管理'),h('span',{class:'admin-secondary'},'当前 '+data.paper_count+' 篇')),
      data.blocked?h('p',{class:'notice'},'数据管理正在执行或等待恢复；采集和论文读写暂时停止。'):null,
      h('details',{class:'admin-disclosure'},h('summary',{},'清理范围与回收说明'),
        h('p',{},'删除任务记录保留论文。数据删除按清单处理 SQLite、原始响应、HDFS/Spark 归档、arXiv/正式版和提取文本。'),
        h('p',{},'回收站保留文件和恢复快照。永久清理后释放对应空间。完整清空时，已有回收记录仍需分别操作。'))),
    h('div',{class:'admin-data-layout'},list,action),
    h('section',{class:'admin-card'},h('h2',{},'数据操作与回收站'),
      adminTable('数据操作与回收站',[['操作范围'],['状态','status'],['创建时间','time'],['操作','action']],records,'尚无数据管理操作。'),
      data.offset>0||data.offset+data.items.length<data.total?h('div',{class:'admin-pager'},
        data.offset>0?button('上一页操作',async()=>{filters.offset=Math.max(0,data.offset-20);await refresh();},'quiet'):null,
        data.offset+data.items.length<data.total?button('下一页操作',async()=>{filters.offset=data.offset+20;await refresh();},'quiet'):null):null),
  ];
}
