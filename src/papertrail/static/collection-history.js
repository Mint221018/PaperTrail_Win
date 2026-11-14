/** 真实论文集历史：服务端固定书目；界面只组织保存、比较、恢复与导出，不生成示例历史。 */
import {api} from './api.js';
import {h,button,openDialog,notify,externalLink} from './ui.js';
import {historyGraph} from './history-graph.js';
import {createBranchDialog} from './collection-branches.js';

const number = c => 'K'+c.number;
const time = value => new Date(value).toLocaleString('zh-CN',{hour12:false});
const message = error => error?.message || '操作失败，请稍后重试';
// 原生replaceChildren会把null转为可见文字；统一过滤可选节点。
const replace=(node,...children)=>node.replaceChildren(...children.flat().filter(x=>x!==null&&x!==undefined&&x!==false));
const fieldNames={note:'备注',version:'文件版本',metadata:'书目信息',title:'题名',authors:'作者',year:'年份',publication_date:'发表日期',doi:'DOI',venue:'发表场所',abstract:'摘要',topic:'主题',source_record_id:'来源链接'};
const value = item => item===null || item===undefined || item==='' ? '未填写' : typeof item==='string'?item:JSON.stringify(item);

/** 一次按钮操作避免重复点击；网络失败保留页面，真实冲突由表单明确提示。 */
function action(label, operation, kind='quiet') {
  const node=button(label,async()=>{
    node.disabled=true;
    try{await operation();}catch(error){notify(message(error),true);}finally{node.disabled=false;}
  },kind);
  return node;
}

/** 意图相同的重试复用token；用户改变输入时使用新token，不把重试变成重复提交。 */
function writeForm(title,collection,fields,build,onSaved,submitLabel='确认保存') {
  const error=h('p',{role:'alert',class:'error-text'});
  const submit=h('button',{type:'submit'},submitLabel);
  const refresh=action('关闭并刷新',async()=>{document.getElementById('dialog').close();await onSaved();});refresh.hidden=true;
  let previous='',token='';
  const form=h('form',{class:'form-stack',onSubmit:async event=>{
    event.preventDefault();submit.disabled=true;error.textContent='';
    try{
      const intent=build();const key=JSON.stringify(intent.data);
      if(key!==previous){token=crypto.randomUUID();previous=key;}
      const result=await intent.send({...intent.data,collection_id:collection.id,expected_revision:collection.revision,request_token:token});
      document.getElementById('dialog').close();await onSaved();
      notify(result.changed ? (result.preserved?'已先保存恢复前的整理，再生成'+number(result.commit)+'。':'已保存'+number(result.commit)+'。') : '内容没有变化，无需新增历史。');
    }catch(problem){error.textContent=message(problem);refresh.hidden=problem.status!==409;}
    finally{submit.disabled=false;}
  }},...fields,error,h('div',{class:'dialog-actions'},submit,refresh));
  openDialog(title,form);return form;
}

/** 借鉴Git的status：按需比较最近保存与当前整理，避免每次打开集合都全量计算。 */
export async function workspaceChangesDialog(collection,onSaved) {
  const result=await api.history(collection.id);
  if(result.head)return compareHistoryDialog(result.collection,result.head,result.items);
  openDialog('首次保存前的整理',h('div',{class:'stack'},
    h('p',{},'尚未保存历史。第一次保存会记录当前'+result.collection.paper_count+'篇论文、备注、文件版本和研究信息。'),
    button('保存第一个研究阶段',()=>saveHistoryDialog(result.collection,onSaved))));
}

export function saveHistoryDialog(collection,onSaved) {
  const note=h('textarea',{name:'message',rows:2,maxlength:500,required:true,placeholder:'例如：组会前整理，确认核心参考论文'});
  return writeForm('保存论文集历史',collection,[
    h('p',{},'将当前成员、备注、选定文件版本、研究信息和此刻书目固定为一条历史；内容不变时不重复保存。'),
    h('label',{},'本次保存说明',note),
    h('p',{class:'small muted'},'日常修改已自动保存在当前整理。这里记录研究阶段成果，不复制论文PDF。'),
  ],()=>({data:{message:note.value},send:api.saveHistory}),onSaved);
}

/** 同一弹窗内分页/切换对象；较慢旧响应不覆盖后发请求，关闭弹窗不会重开。 */
function pagedDialog(title,load,paint) {
  const body=h('div',{class:'stack'});openDialog(title,body);let sequence=0;
  const refresh=async(offset=0)=>{
    const current=++sequence;replace(body,h('p',{},'正在读取…'));
    try{const data=await load(offset);if(current===sequence)replace(body,...paint(data,refresh));}
    catch(error){if(current===sequence)replace(body,h('p',{role:'alert',class:'error-text'},message(error)),action('重试',()=>refresh(offset)));}
  };
  refresh();return body;
}

function pager(data,onPage) {
  const prev=action('上一页',()=>onPage(Math.max(0,data.offset-data.limit)));prev.disabled=data.offset===0;
  const next=action('下一页',()=>onPage(data.offset+data.limit));next.disabled=data.offset+data.items.length>=data.total;
  return h('div',{class:'card-actions history-actions'},prev,h('span',{},'共'+data.total+'条'),next);
}

export function snapshotDialog(collection,commit,onExport) {
  return pagedDialog(number(commit)+' · 保存内容',offset=>api.historySnapshot(collection.id,commit.id,offset),(data,refresh)=>[
    h('p',{},data.commit.message+' · '+time(data.commit.created)),
    data.collection.description?h('p',{class:'collection-description'},'论文集简介：'+data.collection.description):null,
    h('p',{},'研究问题：'+(data.collection.question||'未填写')),
    h('p',{},'范围：'+(data.collection.scope||'未填写')),
    h('p',{class:'small muted'},'以下是保存时的书目与备注；公开来源后续更正不会改变这里。文件可能已被回收。'),
    data.missing_count?h('p',{class:'notice'},data.missing_count+'篇已不在公共库，历史仍可查看和导出；恢复整理前需先恢复公共数据。'):null,
    ...data.items.map(p=>h('section',{class:'history-entry'},h('h3',{},p.title),
      h('p',{class:'small muted'},[p.year,p.venue].filter(Boolean).join(' · ')),
      h('p',{},'备注：'+(p.entry_reason||'未填写')),
      h('p',{},'文件版本：'+(p.selected_version_info?.label||'未固定文件版本')),
      h('details',{},h('summary',{},'保存时的书目信息'),h('p',{},'作者：'+value(p.authors)),
        h('p',{},'DOI：'+value(p.doi)),h('p',{},'摘要：'+(p.abstract||'未获取')),
        externalLink('保存时的来源',p.source_record_id)))),
    !data.items.length?h('p',{},'此版保存的是空论文集。'):null,
    pager(data,refresh),
    action('导出这一版',()=>onExport(commit)),
  ]);
}

export function compareHistoryDialog(collection,commit,commits=[]) {
  let to='current';
  const choices=h('select',{'aria-label':'比较对象'},h('option',{value:'current'},'当前整理'),
    ...commits.filter(c=>c.id!==commit.id).map(c=>h('option',{value:c.id},number(c)+'：'+c.message)));
  const body=h('div');openDialog('比较'+number(commit)+'的变化',h('div',{class:'stack'},h('label',{},'比较到',choices),body));let sequence=0;
  const refresh=async(offset=0)=>{
    const current=++sequence;replace(body,h('p',{},'正在比较…'));
    try{
      const data=await api.compareHistory(collection.id,commit.id,to,offset);
      if(current!==sequence)return;
      replace(body,
        h('p',{},number(commit)+' → '+data.target.label+'：新增'+data.counts.added+'篇，移出'+data.counts.removed+'篇，修改'+data.counts.modified+'篇。'),
        ...data.profile_changes.map(p=>h('p',{},p.label+'：'+value(p.before)+' → '+value(p.after))),
        ...data.items.map(p=>h('section',{class:'history-entry'},h('h3',{},({added:'新增',removed:'移出',modified:'修改'}[p.kind])+'：'+p.title),
          ...p.fields.map(field=>field==='metadata'?h('details',{},h('summary',{},'书目信息变化'),
            ...(p.metadata_changes||[]).map(x=>h('p',{},(fieldNames[x.field]||x.field)+'：'+value(x.before)+' → '+value(x.after)))):
            h('p',{},fieldNames[field]+'：'+value(p.before?.[field])+' → '+value(p.after?.[field]))))),
        !data.total&&!data.profile_changes.length?h('p',{},'没有变化。'):null,pager(data,refresh));
    }catch(error){if(current===sequence)replace(body,h('p',{role:'alert',class:'error-text'},message(error)),action('重试',()=>refresh(offset)));}
  };
  choices.addEventListener('change',()=>{to=choices.value;refresh();});refresh();return body;
}

export async function restoreHistoryDialog(collection,commit,onSaved) {
  const data=await api.restoreHistoryPreview(collection.id,commit.id);
  if(data.missing_count){
    openDialog('暂时无法恢复'+number(commit),h('div',{},h('p',{class:'notice'},data.missing_count+'篇论文已从公共库移除。历史内容仍可查看和导出，请先在数据管理中恢复公共数据。')));return;
  }
  const note=h('textarea',{name:'message',rows:2,maxlength:500,required:true},('恢复到'+number(commit)+'：'+commit.message).slice(0,500));
  return writeForm('将'+number(commit)+'恢复为新历史',data.collection,[
    h('p',{},'将新增'+data.counts.added+'篇、移出'+data.counts.removed+'篇、修改'+data.counts.modified+'篇。'+(data.profile_changed?'研究信息也会恢复。':'')),
    data.will_preserve_current?h('p',{class:'notice'},'当前还有未保存的内容，将先自动保存为一条保护记录，再生成恢复记录。'):null,
    data.metadata_differences?h('p',{class:'small muted'},'另有'+data.metadata_differences+'篇的公共书目与历史不同，这些更正不会被恢复操作覆盖；请在历史中查阅当时书目。'):null,
    data.no_change?h('p',{class:'notice'},'目标与当前成员、备注和版本相同，无需恢复；公共书目不回滚。'):null,
    h('p',{},'旧历史保留。恢复只调整个人论文集；公共书目、原文和其他人的集合不会回滚。历史书目仍按当时保存的内容展示。'),
    h('label',{},'恢复说明',note),
  ],()=>({data:{commit_id:commit.id,message:note.value},send:api.restoreHistory}),onSaved,'确认恢复为新历史');
}

export function historyPanel(result,{onSaved,onPage,onExport,onWorkspace,onScope}) {
 const c=result.collection,details=h('aside',{class:'panel history-selection','aria-live':'polite'});
 const choose=commit=>{
 const outside=[commit.parent_id,commit.merge_parent_id].filter(id=>id&&!result.items.some(c=>c.id===id));
 const restored=result.items.find(x=>x.id===commit.restored_from);
 replace(details,h('span',{class:'eyebrow'},'选中阶段'),h('h3',{},number(commit)+' · '+commit.message),h('p',{class:'small muted'},time(commit.created)+' · '+commit.item_count+'篇'),h('p',{},'创建分支：'+(commit.created_branch_name||'主线')),
 commit.parent_id?h('p',{},'父阶段：K'+commit.parent_number+(commit.merge_parent_id?'、K'+commit.merge_parent_number+'（合并）':'')):h('p',{},'起始阶段'),
 commit.restored_from?h('p',{},'恢复自'+(restored?number(restored):'其他历史阶段')+'；原历史仍保留。'):null,
 outside.length?h('p',{class:'small muted'},'部分父阶段在本页外，可翻页查看；虚线表示关系延续。'):null,
 h('div',{class:'history-selected-actions'},action('查看保存内容',()=>snapshotDialog(c,commit,onExport)),action('比较变化',()=>compareHistoryDialog(c,commit,result.items)),action('从此阶段建分支',()=>createBranchDialog(c,commit,onSaved)),action('恢复为新历史',()=>restoreHistoryDialog(c,commit,onSaved)),action('导出这一版',()=>onExport(commit))));
 };
 const scope=h('select',{'aria-label':'历史图范围'},h('option',{value:'all',selected:result.scope==='all'},'全部分支'),h('option',{value:'active',selected:result.scope!=='all'},'仅当前分支'));scope.addEventListener('change',()=>onScope?.(scope.value));
 const graph=result.items.length?historyGraph(result,choose):h('p',{class:'empty'},'还没有保存阶段。保存当前整理后，这里会出现第一个节点。');
 return h('div',{class:'history-workspace'},h('section',{class:'panel history-overview'},h('div',{},h('h2',{},'论文集历史'),h('p',{},'当前分支：'+(c.active_branch_name||'主线')+' · '+(result.head?'HEAD '+number(result.head):'尚无保存阶段')),h('p',{class:'small muted'},result.has_workspace_changes?'有尚未保存的整理改动。':'当前整理已保存；保存时也会固定最新书目信息。')),
 h('div',{class:'history-actions'},button('保存当前整理为历史',()=>saveHistoryDialog(c,onSaved)),button('返回论文列表',onWorkspace,'quiet'))),
 h('section',{class:'panel history-graph-panel'},h('div',{class:'history-graph-toolbar'},h('label',{},'显示范围',scope),h('span',{class:'small muted'},'上新下旧 · 实线为父阶段/合并 · 虚线延续到本页外')),h('div',{class:'history-graph-layout'},graph,result.items.length?details:null),pager(result,onPage)));
}
