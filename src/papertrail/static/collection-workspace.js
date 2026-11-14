/** 真实论文集工作区：所有写入经服务端鉴权和修订校验，演示历史不进入此模块。 */
import {api} from './api.js';
import {h, button, openDialog, notify} from './ui.js';
import {collectionNotes} from './prototype-storage.js';
import {saveHistoryDialog, workspaceChangesDialog} from './collection-history.js';

export function selectedVersionLabel(paper) {
  if (!paper.selected_version_info) return '未固定文件版本';
  return paper.selected_version_info.label + (paper.selected_version_registered ? '' : '（登记已移除，保留原选择）');
}

/** 保存失败时保留用户输入；并发冲突由用户核对后刷新，不静默覆盖新数据。 */
function editor(title, fields, operation, onSaved, message, extras=[]) {
  const error = h('p', {class:'error-text', role:'alert', 'aria-live':'polite'});
  const submit = h('button', {type:'submit'}, '保存整理');
  const refresh = button('关闭并刷新工作区', async()=>{ document.getElementById('dialog').close(); await onSaved(); }, 'quiet');
  refresh.hidden = true;
  const form = h('form', {class:'form-stack', onSubmit:async event=>{
    event.preventDefault(); submit.disabled=true; error.textContent='';
    try {
      await operation(); document.getElementById('dialog').close(); await onSaved(); notify(message);
    } catch (problem) {
      error.textContent=problem.message; refresh.hidden=problem.status!==409;
    } finally { submit.disabled=false; }
  }}, ...fields, ...extras, error, h('div',{class:'dialog-actions'},submit,refresh));
  openDialog(title,form);
  return form;
}

export function editCollectionDialog(collection, onSaved) {
  const name=h('input',{name:'name',value:collection.name,required:true,maxlength:100});
  const question=h('textarea',{name:'question',rows:3,maxlength:4000},collection.question||'');
  const scope=h('textarea',{name:'scope',rows:2,maxlength:2000},collection.scope||'');
  const description=h('textarea',{name:'description',rows:5,maxlength:1000},collection.description||'');
  const draftPreview=h('div',{class:'stack',hidden:true});
  // Keep the generated draft separate until the user explicitly applies it.
  // Typing during the request or a failed generation must preserve edits.
  const generationStatus=h('p',{class:'small muted',role:'status'});
  const generate=button('用 DeepSeek 生成草稿',async()=>{
    if (generate.disabled) return;
    generate.disabled=true;
    draftPreview.hidden=true;
    generationStatus.textContent='正在根据当前分支论文生成简介…';
    try {
      const result=await api.generateCollectionDescription({
        collection_id:collection.id, expected_revision:collection.revision,
      });
      draftPreview.replaceChildren(h('p',{class:'collection-description'},result.description),
        button('使用草稿',()=>{
          description.value=result.description;
          draftPreview.hidden=true;
          generationStatus.textContent='草稿已填入，可继续编辑后保存。';
          description.focus();
        },'quiet'));
      draftPreview.hidden=false;
      generationStatus.textContent='草稿依据 '+result.sample_count+' / '+result.paper_count+' 篇论文。';
    } catch (error) {
      generationStatus.textContent=error.message;
    } finally {
      generate.disabled=false;
    }
  },'quiet');
  generate.disabled=collection.paper_count===0;
  const legacy=button('从此浏览器旧备注填入（需自行核对归属）',()=>{
    const notes=collectionNotes(collection.id);
    if (typeof notes.question!=='string' && typeof notes.scope!=='string') return notify('此浏览器没有该编号的旧备注。',true);
    question.value=typeof notes.question==='string'?notes.question:'';
    scope.value=typeof notes.scope==='string'?notes.scope:'';
    notify('仅填入表单，尚未保存。旧备注没有账号归属记录，请核对后保存。');
  },'quiet');
  return editor('编辑研究信息',[
    h('label',{},'论文集名称',name),h('label',{},'论文集简介',description),
    h('div',{class:'stack'},
      h('div',{class:'card-actions'},generate),
      h('p',{class:'small muted'},collection.paper_count===0
        ?'加入论文后可生成草稿。'
        :'生成时会向 DeepSeek 发送最多 12 篇论文的题名和可用摘要。'),
      generationStatus,draftPreview),
    h('label',{},'研究问题',question),h('label',{},'范围条件',scope),
  ],()=>api.editCollection({collection_id:collection.id,expected_revision:collection.revision,name:name.value,
    question:question.value,scope:scope.value,description:description.value}),onSaved,'研究信息已保存。',[legacy]);
}

/** 成员资格由加入/移出决定；版本仅表示固定某个已登记文件，不能伪造缺失版本。 */
export function editEntryDialog(collection, paper, onSaved) {
  const reason=h('textarea',{name:'reason',rows:3,maxlength:2000,
    placeholder:'例如：与研究问题的关系、阅读要点；可以不填写'},paper.entry_reason||'');
  const choices=[...(paper.version_options||[])];
  if (paper.selected_version_info && !choices.some(v=>v.id===paper.selected_version)) choices.push(paper.selected_version_info);
  // 没有选项时直接解释原因；不展示只有“未指定”的无效下拉框。
  const version=choices.length ? h('select',{'aria-label':'固定文件版本（可选）'},
    h('option',{value:'',selected:!paper.selected_version},'不固定具体文件版本'),
    ...choices.map(v=>h('option',{value:v.id,selected:v.id===paper.selected_version},v.label))) : null;
  const fields=version ? [h('label',{},'固定文件版本（可选）',version),
    h('p',{class:'small muted'},'只列出已登记的文件版本。需要记录本次研究所用文件时再选择；不固定也能保留论文。文件是否仍可打开，请在论文详情中查看。')] : [
    h('div',{class:'notice'},'暂无可选文件版本：目前没有已登记的原文文件。可以先整理论文信息，不影响加入论文集；原文情况可在论文详情查看。')];
  return editor('整理条目',[
    h('h3',{},paper.title),h('label',{},'备注（可选）',reason),...fields,
  ],()=>api.editEntry({collection_id:collection.id,paper_id:paper.paper_id,expected_revision:collection.revision,
    reason:reason.value,selected_version:version ? (version.value||null) : null}),onSaved,'条目整理已保存。');
}

/** Confirm against a server preview. If another tab changes the collection, review it again. */
export async function deleteCollectionDialog(collection, onDeleted) {
  const preview = await api.collectionDeletePreview(collection.id);
  const error = h('p', {role:'alert', class:'error-text'});
  const cancel = button('取消', () => document.getElementById('dialog').close(), 'quiet');
  cancel.setAttribute('autofocus', '');
  const reload = button('重新核对', async () => {
    try { await deleteCollectionDialog(collection, onDeleted); }
    catch (problem) { error.textContent = problem.message; }
  }, 'quiet');
  reload.hidden = true;
  const submit = h('button', {type:'submit', class:'danger'}, '删除论文集');
  const form = h('form', {class:'form-stack', onSubmit:async event => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    error.textContent = '';
    try {
      await api.deleteCollection({collection_id:preview.id, preview_token:preview.preview_token});
    } catch (problem) {
      error.textContent = problem.message;
      reload.hidden = problem.status !== 409;
      submit.disabled = problem.status === 409;
      return;
    }
    document.getElementById('dialog').close();
    await onDeleted(preview.id);
  }},
  h('h3', {}, preview.name),
  h('p', {}, '删除后将移除整个论文集，包括各分支、备注、版本选择和历史记录。此操作无法撤销。'),
  h('p', {class:'notice'}, '当前分支 '+preview.paper_count+' 篇 · '+preview.branch_count+' 个分支 · '+preview.history_count+' 条历史'),
  h('p', {class:'small muted'}, '论文与原文仍可在公共库中查找。'),error,
  h('div', {class:'dialog-actions'}, cancel, reload, submit));
  openDialog('删除论文集', form);
}

/** 所有论文集页保留返回入口，与继续检索、导出并列。 */
export function collectionNavigation({onBack, onSearch, onExport, onReferences}) {
  return h('div',{class:'demo-toolbar'},button('返回我的论文集',onBack,'quiet'),
    onSearch ? button('继续检索论文',onSearch,'quiet') : null,button('导出研究资料',onExport),onReferences?button('补齐本集合引用资料',onReferences,'quiet'):null);
}

export function removeEntryDialog(collection, paper, onSaved) {
  const error=h('p',{role:'alert',class:'error-text'});
  const submit=button('确认从论文集移出',async()=>{
    submit.disabled=true;
    try {
      await api.editEntry({collection_id:collection.id,paper_id:paper.paper_id,action:'remove',expected_revision:collection.revision});
      document.getElementById('dialog').close();await onSaved();notify('已从此论文集移出，公共论文与原文保留。');
    } catch(problem){error.textContent=problem.message;}finally{submit.disabled=false;}
  });
  openDialog('从论文集移出',h('div',{class:'form-stack'},h('h3',{},paper.title),
    h('p',{},'只移除此集合的关联、备注和版本选择，不会删除公共论文、原文或其他人的收藏。'),error,submit));
}

/** 仅渲染服务端当前页，页头和条目共享一个修订；所有动作成功后重新读取。 */
export function workspacePanel(result, {onSaved, onPage, renderPaper}) {
  const c=result.collection;
  const previous=button('上一页',()=>onPage(Math.max(0,result.offset-result.limit)),'quiet'); previous.disabled=result.offset===0;
  const next=button('下一页',()=>onPage(result.offset+result.limit),'quiet');next.disabled=result.offset+result.items.length>=result.total;
  return h('div',{class:'stack'},
    h('section',{class:'panel stack'},h('div',{class:'section-heading'},h('h2',{},'当前整理 · '+result.total+'个条目'),
      h('div',{class:'history-actions'},button('保存论文集历史',()=>saveHistoryDialog(c,onSaved)),button('查看待保存改动',async()=>{try{await workspaceChangesDialog(c,onSaved);}catch(error){notify(error.message,true);}},'quiet'))),
      h('p',{class:'small muted'},'整理修订#'+c.revision+'；修改会自动保存在本机。点击“保存论文集历史”记录一个研究阶段，之后可比较或恢复。'),
      h('p',{class:'small muted'},'加入论文集即为集合成员；可以添加备注或移出。“移出”只解除此集合的关联。')),
    ...result.items.map(p=>h('section',{class:'panel'},renderPaper(p),
      h('p',{class:'small'},'文件版本：'+selectedVersionLabel(p)),
      p.entry_reason ? h('p',{class:'small'},'备注：'+p.entry_reason) : null,
      h('div',{class:'card-actions'},button('整理条目',()=>editEntryDialog(c,p,onSaved),'quiet'),
        button('从论文集移出',()=>removeEntryDialog(c,p,onSaved),'quiet')))),
    !result.items.length?h('section',{class:'panel'},h('p',{},result.total?'本页没有条目，请返回上一页。':'还没有加入论文，可以继续检索后加入。')):null,
    h('div',{class:'card-actions'},previous,h('span',{},'共'+result.total+'篇 · 本页'+result.items.length+'篇'),next));
}
