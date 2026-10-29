import {hotspotPanel} from './hotspots.js';
/** 用户选题入口：读取管理员已发布主题，固定分析版后选取加入私人研究空间。 */
import {request,api} from './api.js';
import {h,button,openDialog,notify} from './ui.js';
import {topicPaper} from './topic-ui.js';
const safe=task=>async()=>{try{await task();}catch(e){notify(e.message,true);}};
const close=()=>document.getElementById('dialog').close();
export const systemRange=job=>{const p=job.params||{},m=job.manifest||{};return p.year_from+'年至'+p.year_to+'年 · '+(m.selected_count??'未知')+'篇输入 · '+(p.sample_size?'抽样分析':'所选范围全量分析');};

async function adoptDialog(data,topic,selected,refresh) {
  const me=await request('/api/me');if(!me.user)throw Error('请先通过右上角登录，再加入自己的论文集。');
  const collections=(await api.collections()).items;
  const target=h('select',{'aria-label':'加入的个人论文集'},h('option',{value:'new'},'新建个人论文集'),...collections.map(c=>h('option',{value:c.id},c.name+' · '+c.active_branch_name)));
  const name=h('input',{value:(topic.label+'文献整理').slice(0,100),maxlength:100,required:true,'aria-label':'新的个人论文集名称'});
  target.addEventListener('change',()=>{name.disabled=target.value!=='new';});
  const error=h('p',{role:'alert',class:'error-text'});const submit=h('button',{type:'submit'},'确认加入');let intent='',token='';
  const form=h('form',{class:'form-stack',onSubmit:async e=>{
    e.preventDefault();submit.disabled=true;error.textContent='';
    const c=collections.find(c=>String(c.id)===target.value);
    const payload={series_id:data.series.id,release:data.job.id,topic_no:topic.topic_no,paper_ids:selected,
      ...(c?{collection_id:c.id,expected_revision:c.revision,expected_branch_id:c.active_branch_id,expected_branch_generation:c.branch_generation}:{new_collection:{name:name.value,scope:systemRange(data.job),question:''}})};
    const key=JSON.stringify(payload);if(key!==intent){intent=key;token=crypto.randomUUID();}
    try{const result=await request('/api/system-collections/adopt',{...payload,request_token:token});close();notify('新增'+result.added+'篇，已有'+result.already_present+'篇保留原备注。');location.hash='collection/'+result.collection.id;}
    catch(problem){error.textContent=problem.message;}finally{submit.disabled=false;}
  }},h('p',{},'加入'+(selected?selected.length+'篇已选论文':'整组'+topic.member_count+'篇论文')+'。私人集合与系统后续更新独立，已有备注和文件版本不会覆盖。'),h('label',{},'目标论文集',target),h('label',{},'新论文集名称',name),error,submit);
  openDialog('加入我的论文集',form);
}

export async function systemMembers(data,topic,offset=0,selected=new Set()) {
  const page=await request('/api/system-collection?'+new URLSearchParams({series:data.series.id,release:data.job.id,topic:topic.topic_no,offset,limit:20}));
  const counter=h('p',{},'已选'+selected.size+'篇');
  const rows=page.items.map(p=>{
    const check=h('input',{type:'checkbox',checked:selected.has(p.paper_id),'aria-label':'选择：'+p.title,onChange:e=>{if(e.target.checked){if(selected.size>=500){e.target.checked=false;notify('一次最多选择500篇；也可直接加入整组。',true);return;}selected.add(p.paper_id);}else selected.delete(p.paper_id);counter.textContent='已选'+selected.size+'篇';}});
    return h('section',{class:'history-entry'},h('label',{class:'system-paper-choice'},check,h('strong',{},p.title)),h('p',{class:'small muted'},(p.year||'年份待补')+' · '+(p.venue||'场所待补')),button('查看详情',safe(()=>topicPaper(p,'返回系统论文集')),'quiet'));
  });
  const choose=button('加入已选论文',safe(async()=>{if(!selected.size)throw Error('请先选择论文');await adoptDialog(data,topic,[...selected]);}));
  const all=button('将整组加入我的论文集',safe(()=>adoptDialog(data,topic,null)));all.disabled=topic.member_count>10000;
  openDialog(topic.label+' · 系统论文集',h('div',{class:'stack'},h('p',{},systemRange(data.job)+'；本组'+page.total+'篇。'),h('p',{},'关键词：'+topic.keywords.join('、')),h('p',{class:'small muted'},'归组依据为该分析版冻结文本，书目展示当前有效信息；分组接近程度不是论文质量排名。'),
    counter,h('div',{class:'history-actions'},choose,all),topic.member_count>10000?h('p',{class:'notice'},'整组超过个人集合10000篇上限，请分批选取。'):null,...rows,
    h('div',{class:'history-actions'},offset?button('上一页',safe(()=>systemMembers(data,topic,Math.max(0,offset-20),selected)),'quiet'):null,h('span',{},'本页'+page.items.length+'篇／共'+page.total+'篇'),offset+page.items.length<page.total?button('下一页',safe(()=>systemMembers(data,topic,offset+20,selected)),'quiet'):null)));
}

/** 首页仅使用已发布分析；没有结果时给明确入口，不能回退到手工热点示例。 */
export async function publishedThemes() {
  const catalog=await request('/api/system-collections');
  const hotspots=await hotspotPanel(catalog,(data,topic)=>systemMembers(data,topic));
  if(!catalog.items.length)return h('section',{class:'panel'},h('h2',{},'研究主题与系统论文集'),h('p',{},'管理员尚未发布主题分析。可以先检索已有论文；管理员可在“系统论文集”中生成、核对并发布。'),h('p',{class:'small muted'},'发布年度主题汇总后可按年份查看热点统计。'));
  return h('section',{class:'stack'},hotspots,h('h2',{},'研究主题与系统论文集'),h('p',{},'以下为管理员核对发布的主题归纳，可查看论文依据并选取加入个人研究。热点区间与覆盖限制见上方统计。'),
    ...catalog.items.map(data=>h('section',{class:'stack'},h('h3',{},data.series.name),h('p',{},systemRange(data.job)+'；发布于'+new Date(data.series.published*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})),
      data.job.quality?.requires_review?h('p',{class:'notice'},'该版有需人工核对的分组。审核说明：'+(data.job.report?.review_note||'待补充')):null,
      h('div',{class:'grid3'},...data.topics.map(t=>h('article',{class:'card'},h('h3',{},t.label),h('p',{},t.member_count+'篇 · 关键词：'+t.keywords.join('、')),
        ...(t.representative_papers||[]).slice(0,3).map(p=>h('p',{class:'small'},p.title)),
        button('查看论文并加入我的集合',safe(()=>systemMembers(data,t)),'quiet')))))));
}
