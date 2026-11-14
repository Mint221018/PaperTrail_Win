/** 研究分支界面：分支切换保留整理，合并先预览、逐项核对，再确认写入。 */
import {api} from './api.js';
import {h,button,openDialog,notify} from './ui.js';

const replace=(node,...children)=>node.replaceChildren(...children.flat().filter(x=>x!==null&&x!==undefined&&x!==false));
const stage=c=>c?'K'+c.number:'尚无保存阶段';
const labels={note:'备注',version:'文件版本',membership:'移出与修改',question:'研究问题',scope:'范围条件',origin:'来源说明',description:'论文集简介'};
function action(label,operation,kind='quiet') {
  const node=button(label,async()=>{node.disabled=true;try{await operation();}catch(e){notify(e.message,true);}finally{node.disabled=false;}},kind);return node;
}
function close(){document.getElementById('dialog').close();}

/** 同一意图重试复用token，修改输入则换token；409保留输入并提供显式刷新。 */
function writeDialog(title,c,fields,build,onSaved,submitLabel,success) {
  const error=h('p',{role:'alert',class:'error-text'}),submit=h('button',{type:'submit'},submitLabel);
  const refresh=action('关闭并刷新',async()=>{close();await onSaved();});refresh.hidden=true;
  let intentKey='',token='';
  const form=h('form',{class:'form-stack',onSubmit:async e=>{
    e.preventDefault();submit.disabled=true;error.textContent='';
    try{
      const operation=build(),key=JSON.stringify(operation.data);
      if(key!==intentKey){intentKey=key;token=crypto.randomUUID();}
      await operation.send({...operation.data,collection_id:c.id,expected_revision:c.revision,request_token:token});
      close();await onSaved();notify(success);
    }catch(problem){error.textContent=problem.message;refresh.hidden=problem.status!==409;}
    finally{submit.disabled=false;}
  }},...fields,error,h('div',{class:'history-actions'},submit,refresh));openDialog(title,form);return form;
}

export async function createBranchDialog(collection,commit,onSaved) {
  if(!commit){const data=await api.history(collection.id);collection=data.collection;commit=data.head;}
  if(!commit)throw Error('请先保存第一个研究阶段，再从该阶段建立分支。');
  const name=h('input',{name:'branch_name',required:true,maxlength:60,placeholder:'例如：方法改进、应用验证'});
  const checkout=h('input',{type:'checkbox',name:'checkout',checked:true});
  return writeDialog('从'+stage(commit)+'新建研究分支',collection,[
    h('p',{},'起点：'+stage(commit)+' · '+commit.message+'。分支独立保存论文、备注、文件版本和研究说明；论文集名称共用。'),
    h('label',{},'分支名称',name),h('label',{class:'branch-checkbox'},checkout,'创建后立即切换'),
    h('p',{class:'small muted'},'切换时当前尚未保存为历史的整理会自动保留在原分支，不会带到新分支。'),
  ],()=>({send:api.createBranch,data:{name:name.value,commit_id:commit.id,checkout:checkout.checked}}),onSaved,'创建研究分支','研究分支已创建。');
}

function switchDialog(c,b,onSaved) {
  return writeDialog('切换到「'+b.name+'」',c,[
    h('p',{},'目标分支：'+b.name+' · '+stage(b.head)+' · '+b.paper_count+'篇。'),
    h('p',{},'当前分支尚未保存为历史的整理会自动保留，切回时可继续。切换不会删除任何历史或公共论文。'),
  ],()=>({send:api.switchBranch,data:{branch_id:b.id}}),onSaved,'确认切换','研究分支已切换。');
}

/** 删除前从服务器读取真实范围；名称确认不能替代修订和预览指纹核对。 */
export async function deleteBranchDialog(c,b,onSaved) {
  const data=await api.branchDeletePreview(c.id,b.id);c=data.collection;
  const confirmation=h('input',{name:'confirmation_name',required:true,autocomplete:'off','aria-label':'输入要删除的分支名称'});
  return writeDialog('删除研究分支「'+data.branch.name+'」',c,[
    h('p',{},'将移除这个分支的入口和'+data.paper_count+'篇论文的分支整理，不删除公共论文、PDF或其他分支。'),
    data.has_unsaved_changes?h('p',{class:'notice'},'此分支有未保存到历史的整理，删除后这些笔记和成员变动无法找回。请先切回保存或合并需要保留的内容。'):null,
    h('p',{},'已保存阶段和已合并历史保留。'+(data.exclusive_stages?'其中'+data.exclusive_stages+'个阶段尚未被其他分支包含；删除后将不再通过此分支浏览。':'')),
    h('label',{},'输入完整名称「'+data.branch.name+'」确认',confirmation),
  ],()=>({send:api.deleteBranch,data:{branch_id:data.branch.id,preview_token:data.preview_token,confirmation_name:confirmation.value}}),onSaved,'确认删除分支','研究分支已删除，公共论文和已有历史保持不变。');
}

export async function branchesDialog(c,onSaved) {
  const data=await api.branches(c.id);c=data.collection;
  openDialog('管理研究分支',h('div',{class:'stack'},
    h('p',{},'当前：'+c.active_branch_name+'。各分支的当前整理和保存位置独立，尚未提交的整理也会保留。'),
    action('从当前保存阶段新建分支',()=>createBranchDialog(c,null,onSaved)),
    ...data.items.map(b=>h('section',{class:'history-entry'},h('h3',{},b.name+(b.active?'（当前）':'')),
      h('p',{},stage(b.head)+' · '+b.paper_count+'篇'+(b.has_draft_changes?' · 有尚未保存到历史的整理':'')),
      b.missing_count?h('p',{class:'notice'},b.missing_count+'篇公共论文已移除，需先恢复公共数据才能切换。'):null,
      h('div',{class:'history-actions'},
        b.active?null:action('切换到「'+b.name+'」',()=>switchDialog(c,b,onSaved)),
        b.is_main?h('span',{class:'small muted'},'主分支，不能删除'):
          b.active?h('span',{class:'small muted'},'删除前请先切换到主线或其他分支'):
          action('删除「'+b.name+'」',()=>deleteBranchDialog(c,b,onSaved)))))));
}

export function branchToolbar(c,onSaved) {
  return h('section',{class:'panel branch-toolbar'},h('div',{},h('strong',{},'当前研究分支：'+(c.active_branch_name||'主线')),
    h('p',{class:'small muted'},'切换可保留各自整理；保存阶段后可以合并研究成果。')),
    h('div',{class:'history-actions'},action('管理研究分支',()=>branchesDialog(c,onSaved)),action('合并其他分支',()=>mergeDialog(c,onSaved))));
}

function conflictValue(field,value) {
  if(field==='version')return value?.[1]?.label||'未固定文件版本';
  if(field==='membership')return value===null?'已移出论文':'保留论文；备注：'+(value.note||'未填写')+'；文件版本：'+(value.version?.[1]?.label||'未固定');
  return value===null||value===undefined||value===''?'未填写':String(value);
}

/** 合并向导的所有翻页与最终核对均只读；只有最后的确认按钮才调用写入接口。 */
export async function mergeDialog(collection,onSaved) {
  const directory=await api.branches(collection.id);collection=directory.collection;
  const body=h('div',{class:'stack branch-merge'});openDialog('合并研究分支',body);
  const other=directory.items.filter(b=>!b.active);
  if(!other.length){replace(body,h('p',{},'目前只有一个分支。先从已保存阶段新建分支，整理并保存后再合并。'));return body;}
  const source=h('select',{'aria-label':'合入的研究分支'},h('option',{value:''},'选择一个分支'),
    ...other.map(b=>h('option',{value:b.id,disabled:!b.head||b.has_draft_changes},b.name+' · '+stage(b.head)+(b.has_draft_changes?'（请先切换并保存）':''))));
  const selectError=h('p',{role:'alert',class:'error-text'});
  let first=null,resolutions={},currentOffset=0,sequence=0,mergeMessage=null,mergeToken='',mergeIntent='';
  const refreshAction=()=>action('重新预览（重选冲突）',async()=>{resolutions={};await preview(0,true);});
  const summary=data=>h('div',{class:'stack'},h('p',{},'将「'+data.source.name+'」合入「'+data.collection.active_branch_name+'」。共同起点：'+stage(data.base)+'；当前：'+stage(data.ours)+'；来源：'+stage(data.theirs)+'。'),
    h('p',{},'预计新增'+data.counts.added+'篇，移出'+data.counts.removed+'篇，修改'+data.counts.modified+'篇；合并后'+data.result_count+'篇。'),
    h('p',{class:'small muted'},'公共书目采用当前有效信息，不作为分支冲突；保存过的旧书目仍保留。'));
  const preview=async(offset=0,reset=false)=>{
    const request=++sequence;
    try{
      const data=await api.mergePreview(collection.id,source.value,offset);
      if(request!==sequence)return;
      if(!reset&&first&&data.preview_token!==first.preview_token)throw Object.assign(Error('分支已变化，请重新预览；原整理未被覆盖。'),{status:409});
      if(reset||!first)first=data;
      currentOffset=offset;paintConflicts(data);
    }catch(e){replace(body,h('p',{role:'alert',class:'error-text'},e.message),refreshAction());}
  };
  const conflictNode=c=>{
    const select=h('select',{'aria-label':'冲突选择：'+c.title+'／'+(labels[c.field]||c.field)},
      h('option',{value:'',selected:!resolutions[c.id]},'请选择处理方式'),
      ...[['ours','采用当前分支'],['theirs','采用合入分支'],['base','采用共同起点'],...(c.custom_allowed?[['custom','自行填写']]:[])].map(([value,label])=>h('option',{value,selected:resolutions[c.id]?.choice===value},label)));
    const maximum={question:4000,scope:2000,origin:1000,description:1000}[c.field]||2000;
    const custom=h('textarea',{rows:3,maxlength:maximum,'aria-label':'自定义：'+c.title+'／'+(labels[c.field]||c.field)},resolutions[c.id]?.value||'');custom.hidden=select.value!=='custom';
    const remember=()=>{if(!select.value)delete resolutions[c.id];else resolutions[c.id]={choice:select.value,...(select.value==='custom'?{value:custom.value}:{})};custom.hidden=select.value!=='custom';};
    select.addEventListener('change',remember);custom.addEventListener('input',remember);
    return h('section',{class:'history-entry'},h('h3',{},c.title+' · '+(labels[c.field]||c.field)),
      h('div',{class:'merge-values'},...['base','ours','theirs'].map((side,index)=>h('div',{},h('strong',{},['共同起点','当前分支','合入分支'][index]),h('p',{},conflictValue(c.field,c[side]))))),
      h('label',{},'处理方式',select),custom);
  };
  const paintConflicts=data=>{
    const error=h('p',{role:'alert',class:'error-text'});
    const previous=action('上一页冲突',()=>preview(Math.max(0,currentOffset-data.limit)));previous.disabled=currentOffset===0;
    const next=action('下一页冲突',()=>preview(currentOffset+data.limit));next.disabled=currentOffset+data.conflicts.length>=data.conflict_count;
    replace(body,summary(data),data.mode==='up_to_date'?h('p',{class:'notice'},'该分支的保存历史已经合入，无需重复操作。'):null,
      h('p',{},'需要核对'+data.conflict_count+'项冲突。备注与版本分开处理；移出与另一侧修改冲突时选择保留哪一侧。冲突选择前的数量以最终预览为准。'),
      ...data.conflicts.map(conflictNode),
      data.conflict_count?h('div',{class:'history-actions'},previous,h('span',{},'本页'+data.conflicts.length+'项，共'+data.conflict_count+'项'),next):h('p',{},'没有冲突，可预览最终结果。'),
      error,data.mode==='up_to_date'?button('关闭',close,'quiet'):action('预览最终合并结果',async()=>{
        if(Object.keys(resolutions).length<data.conflict_count){error.textContent='还有'+(data.conflict_count-Object.keys(resolutions).length)+'项冲突未选择，请逐页核对。';return;}
        const payload={collection_id:data.collection.id,expected_revision:first.collection.revision,source_branch_id:data.source.id,preview_token:first.preview_token,resolutions:JSON.parse(JSON.stringify(resolutions))};
        try{const checked=await api.checkMerge(payload);paintFinal(checked,payload);}catch(e){error.textContent=e.message;if(e.status===409)body.append(refreshAction());}
      },''));
  };
  const paintFinal=(data,payload)=>{
    const note=h('textarea',{rows:2,maxlength:500,required:true,name:'merge_message'},mergeMessage??('合并「'+data.source.name+'」到「'+data.collection.active_branch_name+'」'));
    note.addEventListener('input',()=>{mergeMessage=note.value;});
    const error=h('p',{role:'alert',class:'error-text'});
    const confirm=action('确认合并',async()=>{
      error.textContent='';
      const intent={...payload,message:note.value};const key=JSON.stringify(intent);if(key!==mergeIntent){mergeIntent=key;mergeToken=crypto.randomUUID();}
      try{
        const result=await api.mergeBranches({...intent,request_token:mergeToken});close();await onSaved();
        notify(result.mode==='fast_forward'?'已快进到'+stage(result.commit)+'，原有历史保留。':result.changed?'已合并为'+stage(result.commit)+(result.preserved?'，合并前整理已自动保护。':'。'):'该分支已合入，无需重复操作。');
      }catch(e){error.textContent=e.message;if(e.status===409)body.append(refreshAction());}
    },'');confirm.disabled=data.missing_count>0;
    const previous=action('上一页结果',async()=>paintFinal(await api.checkMerge({...payload,offset:Math.max(0,data.offset-data.limit)}),payload));previous.disabled=data.offset===0;
    const next=action('下一页结果',async()=>paintFinal(await api.checkMerge({...payload,offset:data.offset+data.limit}),payload));next.disabled=data.offset+data.changes.length>=data.change_total;
    replace(body,h('h3',{},'确认最终合并结果'),summary(data),
      h('p',{},data.mode==='fast_forward'?'可直接前进到合入分支的最新保存阶段（快进），不重复制造提交。':'将生成保留两个来源的合并记录；来源分支继续保留。'),
      data.will_preserve_current?h('p',{class:'notice'},'当前还有未保存的整理，将先自动保存为保护阶段，再写入合并结果。'):null,
      data.missing_count?h('p',{class:'notice'},'结果中有'+data.missing_count+'篇公共论文已移除，请先恢复公共数据；本次尚未写入。'):null,
      ...data.profile_changes.map(x=>h('p',{},x.label+'：'+(x.before||'未填写')+' → '+(x.after||'未填写'))),
      ...data.changes.map(p=>h('section',{class:'history-entry'},h('h3',{},({added:'新增',removed:'移出',modified:'修改'}[p.kind])+'：'+p.title),
        ...(p.fields||[]).filter(f=>f==='note'||f==='version').map(f=>h('p',{},labels[f]+'：'+(p.before?.[f]||'未填写')+' → '+(p.after?.[f]||'未填写'))))),
      h('div',{class:'history-actions'},previous,h('span',{},'共'+data.change_total+'条成员变化'),next),
      h('label',{},'合并说明',note),error,h('div',{class:'history-actions'},button('返回冲突选择',()=>preview(currentOffset),'quiet'),confirm));
  };
  replace(body,h('p',{},'当前分支：「'+collection.active_branch_name+'」。仅合入另一个分支已保存的阶段。'),
    h('label',{},'合入的研究分支',source),h('p',{class:'small muted'},'如果分支还有未保存为历史的整理，请先切换并保存，再回来合并。'),selectError,
    action('开始预览合并',async()=>{if(!source.value){selectError.textContent='请选择一个已保存阶段的分支。';return;}resolutions={};await preview(0,true);},''));
  return body;
}
