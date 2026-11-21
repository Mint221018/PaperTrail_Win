import {namingSettingsPanel,namingDialog} from './naming-admin.js';
/** 管理员主题工作台：生成、任务历史、核对命名和版本发布；不在网页内运行算法。 */
import {request} from './api.js';
import {h,button,openDialog,notify,adminTable,pill} from './ui.js';
import {topicPaper,dialogState,restoreDialog} from './topic-ui.js';
import {clusterMap} from './research-charts.js';
const call=(path,data)=>request('/api/admin/topics/'+path,data);
export const analysisState=state=>({queued:'排队中',preparing:'固定分析输入',processing:'HDFS/Spark分析中',ready:'待管理员核对',published:'曾发布',failed:'失败，可重试',cancelled:'已取消',invalidated:'输入已回收，需重生成'}[state]||state);
export const analysisRange=job=>{const p=job.params||{};return p.year_from+'年至'+p.year_to+'年 · '+(p.sample_size?'最多'+p.sample_size+'篇稳定抽样':'所选范围全部论文');};
const stamp=v=>v?new Date(v*1000).toLocaleString('zh-CN',{hour12:false,timeZone:'Asia/Shanghai'}):'尚无记录';
const safe=task=>async()=>{try{await task();}catch(e){notify(e.message,true);}};
const close=()=>document.getElementById('dialog').close();
const option=(value,title,selected=false)=>h('option',{value,selected},title);
const fixedAlgorithm='scibert-107-main-classes-v1';
const algorithms={
  'specter-kmeans-cosine-v1':'SPECTER语义聚类',
  'tfidf-kmeans-cosine-v1':'TF-IDF基础词项',
  'tfidf-phrases-kmeans-cosine-v2':'TF-IDF词项与短语',
  [fixedAlgorithm]:'SciBERT论文主类分类（固定11类）'
};
const clusteringChoice=job=>{
  if(job.params?.algorithm===fixedAlgorithm)return '固定11个主类';
  const requested=job.params?.k;
  if(requested==='auto'){
    const selected=job.report?.k_selection?.selected_k;
    return selected==null?'自动选择组数':'自动选定'+selected+'组';
  }
  return requested==null?'':'手动指定'+requested+'组';
};

/** 对一个固定分析版预览，命名只随首次发布一起提交，不改写已经发布的旧版。 */
export async function topicReview(id,refresh) {
  const data=await call('detail?id='+encodeURIComponent(id));const {job,series}=data;
  const monthly=await monthlyControls(job,refresh);
  const labels=new Map();const error=h('p',{role:'alert',class:'error-text'});
  const report=job.report||{},manifest=job.manifest||{};
  const algorithm=report.algorithm||job.params.algorithm;
  const semantic=algorithm==='specter-kmeans-cosine-v1';
  const fixed=algorithm===fixedAlgorithm;
  const selection=report.k_selection;
  const sampleShare=selection&&report.usable_count
    ?'（占有效论文的'+new Intl.NumberFormat('zh-CN',{style:'percent',maximumFractionDigits:2}).format(selection.sample_size/report.usable_count)+'）':'';
  const reviewNote=h('textarea',{rows:3,maxlength:1000,'aria-label':'人工核对说明'},report.review_note||'');
  const coverage=h('input',{type:'checkbox','aria-label':'确认年度收录范围可比'});
  const coverageNote=h('textarea',{rows:2,maxlength:1000,'aria-label':'年度覆盖核对依据'});
  let token='',intent='';
  const send=async action=>{
    const payload={id:job.id,action,expected_revision:series.revision,...(action==='publish'&&job.state==='ready'?{labels:Object.fromEntries([...labels].map(([n,input])=>[n,input.value])),review_note:reviewNote.value,...(report.annual?{coverage_review:{confirmed:coverage.checked,note:coverageNote.value}}:{})}:{})};
    const key=JSON.stringify(payload);if(key!==intent){intent=key;token=crypto.randomUUID();}
    try{await call('publish',{...payload,request_token:token});close();await refresh();notify(action==='withdraw'?'系统论文集已撤下，私人收藏不变。':'系统论文集已发布；私人收藏不会被自动修改。');}
    catch(e){error.textContent=e.message;}
  };
  const action=(label,kind)=>{const b=button(label,async()=>{b.disabled=true;try{await send(kind);}finally{b.disabled=false;}});return b;};
  const openMembers=t=>button('查看本组全部论文',safe(()=>topicMembers(data,t,refresh)), 'quiet');
  const sections=data.topics.map(t=>{
    const name=h('input',{value:t.label,maxlength:100,required:true,'aria-label':'主题'+(t.topic_no+1)+'名称'});labels.set(String(t.topic_no),name);
    const representatives=t.representative_papers||[];
    return h('section',{class:'admin-card topic-review-card'},
      h('header',{class:'admin-card-header'},h('h3',{},'主题'+(t.topic_no+1)+' · '+t.member_count+'篇'),openMembers(t)),
      job.state==='ready'
        ?h('label',{class:'topic-review-field'},'主题名称',name)
        :h('strong',{},t.label),
      t.summary?h('p',{},t.summary):null,
      t.keywords.length?h('p',{class:'admin-secondary'},'归组关键词 · '+t.keywords.join('、')):null,
      representatives.length?h('details',{class:'admin-disclosure'},
        h('summary',{},'查看代表论文（'+representatives.length+'篇）'),
        h('p',{class:'admin-secondary'},fixed?'按预测主类的得分选择，书目显示当前有效信息。':'按与分组中心的接近程度选择，书目显示当前有效信息。'),
        h('ul',{class:'topic-representatives'},representatives.map(p=>h('li',{},
          button(p.title||'题名待补充',safe(()=>topicPaper(p,'返回分析预览')),'quiet topic-representative'))))):null,
      !fixed&&['ready','published'].includes(job.state)?h('div',{class:'admin-inline-actions'},
        button('AI生成名称与简介',safe(()=>namingDialog(job,t,refresh)),'quiet')):null);
  });
  const metric=(label,value,unit='篇')=>h('div',{},h('dt',{},label),
    h('dd',{},value==null?'待生成':value.toLocaleString('zh-CN')+' '+unit));
  openDialog('核对系统论文集 · '+series.name,h('div',{class:'stack admin-flow topic-review-content'},
    h('section',{class:'admin-card'},
      h('header',{class:'admin-card-header'},h('h3',{},'分析范围'),pill(job.current_publication?'当前公开版本':analysisState(job.state))),
      h('p',{},analysisRange(job)),
      h('dl',{class:'topic-review-metrics'},metric('范围内论文',manifest.scope_total),metric('固定分析输入',manifest.selected_count),
        metric('参与归组',report.usable_count),metric('实际组数',report.k_actual,'组')),
      h('p',{class:'admin-secondary'},[algorithms[algorithm]||algorithm,clusteringChoice(job)].filter(Boolean).join(' · ')),
      h('p',{class:'admin-secondary'},'冻结时间 '+stamp(manifest.frozen_at),
        report.usable_count!==undefined?' · 未参与 '+report.skipped_count+' 篇 · 仅用题名 '+report.title_only_count+' 篇':''),
      h('p',{class:'admin-secondary'},'发布前请核对名称、关键词和代表论文。小样本供核对主题与论文的相关性。')),
    job.quality?.requires_review?h('p',{class:'notice'},job.quality.reasons.join('；')+'。发布需填写人工核对说明。'):null,
    report.small_groups?h('p',{class:'notice'},report.small_groups+'组少于3篇，请重点核对'+(fixed?'。':'；必要时调整分组数重新生成。')):null,
    job.error?h('p',{class:'error-text'},job.error):null,
    clusterMap(data.topics.map(topic=>({topic,count:topic.member_count})),{
      title:fixed?'候选论文主类':'候选主题聚类',openTopic:openMembers,
    }),
    h('details',{class:'admin-card topic-review-card'},h('summary',{},'算法、缺项与保存位置'),h('p',{},fixed
      ?'根据题名与摘要预测论文主类，使用第107轮模型。'
      :(semantic?'SPECTER语义向量':'TF-IDF文本特征')+'＋余弦距离KMeans · 版本 '+(report.algorithm||job.params.algorithm)+'；种子：'+job.params.seed),
      selection?h('p',{},'组数根据'+selection.sample_size+'篇的样本区分度选定'+sampleShare+'。候选得分：'+selection.candidates.map(c=>c.k+'组 '+(c.silhouette==null?'存在过小或空组':Number(c.silhouette).toFixed(3))).join('、')+'。得分接近时取较少组。'):null,
      semantic||fixed?h('p',{},'未参与归组的项目工单 '+(report.excluded_work_orders??'未计算')+' 篇。编码版本 '+(report.encoder?.revision||'待生成')):h('p',{},'有效词不足 '+(report.insufficient_tokens??'未计算')+' 篇，零向量 '+(report.zero_vectors??'未计算')+' 篇。'),
      fixed?null:h('p',{},'轮廓系数：'+(report.silhouette==null?'未计算':Number(report.silhouette).toFixed(3))+'，仅为辅助指标，不能替代人工核对。'),
      h('p',{},'本地：'+(data.storage?.local||'输入尚未冻结')+'；HDFS：'+(data.storage?.hdfs||'尚未上传'))),
    report.annual?h('section',{class:'admin-card topic-review-card'},h('h3',{},'年度热点与覆盖核对'),h('ul',{},...report.annual.years.map(y=>h('li',{},y.year+'年：范围内'+(manifest.year_counts?.[String(y.year)]??'未知')+'篇；输入'+y.input_count+'篇，归组'+y.usable_count+'篇，有效摘要'+y.abstract_count+'篇。'))),h('p',{},'已生成同一模型的年度汇总。可查看库内论文量和占比变化；未结束年份、采集范围和缺测情况随结果说明。'),job.state==='ready'?h('div',{},h('label',{class:'system-paper-choice'},coverage,'我已核对各年度收录范围与口径可比（可暂不确认）'),h('label',{class:'topic-review-field'},'核对依据（确认时至少10字）',coverageNote)):h('p',{},'覆盖核对依据：'+(report.coverage_review?.note||'未确认，前后变化供参考'))):h('p',{class:'notice'},'此旧版无年度汇总；生成并发布新版后可查看热点统计。'),
    monthly,...sections,job.state==='ready'?h('label',{class:'admin-card topic-review-field'},'人工核对说明（有质量提醒时至少10字）',reviewNote):report.review_note?h('p',{},'已记录核对说明：'+report.review_note):null,error,
    ['ready','published'].includes(job.state)?h('div',{class:'admin-inline-actions'},action(job.state==='ready'?'确认发布这一版':'将这一版设为公开版本','publish'),series.published_job?action('撤下本系列公开入口','withdraw'):null):null));
}

async function topicMembers(data,topic,refresh,offset=0,parent=dialogState()) {
  const page=await call('members?'+new URLSearchParams({series:data.series.id,release:data.job.id,topic:topic.topic_no,offset,limit:20}));
  openDialog('主题'+(topic.topic_no+1)+' · '+topic.label,h('div',{class:'stack'},h('p',{},'共'+page.total+'篇，'+((data.job.report?.algorithm||data.job.params.algorithm)===fixedAlgorithm?'按预测主类的得分排序':'按分组接近程度排序')),
    ...page.items.map(p=>h('section',{class:'history-entry'},h('h3',{},p.title),h('p',{},(p.year||'年份待补')+' · '+(p.venue||'发表场所待补')),button('查看论文',safe(()=>topicPaper(p,'返回分析预览')),'quiet'))),
    h('div',{class:'history-actions'},offset?button('上一页',safe(()=>topicMembers(data,topic,refresh,Math.max(0,offset-20),parent)),'quiet'):null,offset+page.items.length<page.total?button('下一页',safe(()=>topicMembers(data,topic,refresh,offset+20,parent)),'quiet'):null),
    button('返回发布预览',()=>restoreDialog(parent),'quiet')));
}

/** Pin a specific public analysis and statistics pair, separate from collection publishing. */
function hotspotDefaultPanel(data,refresh){
  const options=data.options;
  const key=item=>[item.release,item.stats_run||'year'].join(':');
  const describe=item=>item.name+' · '+(item.period==='month'?item.month_to+'止 · '+item.months+'个月':'年度 '+item.year_to+'年')+
    ' · '+(item.stats_run||item.release).slice(0,8);
  const selected=options.find(item=>data.configured&&key(item)===key(data.configured));
  const select=h('select',{'aria-label':'默认热点统计版本'},
    option('','自动选择可用统计',!selected),...options.map(item=>option(key(item),describe(item),item===selected)));
  const error=h('p',{role:'alert',class:'error-text'});
  const submit=h('button',{type:'submit'},'保存默认热点');
  return h('form',{class:'admin-card',onSubmit:async event=>{
    event.preventDefault();submit.disabled=true;error.textContent='';
    try{
      await call('hotspot-default',{selection:options.find(item=>key(item)===select.value)||null,expected:data.configured});
      await refresh();notify('默认热点已更新。');
    }catch(problem){error.textContent=problem.message;}
    finally{submit.disabled=false;}
  }},h('h2',{},'默认热点统计'),
    h('p',{class:'admin-secondary'},data.current?'首页与论文标签正在使用 '+describe(data.current)+(data.current.mode==='fallback'?'（原指定版本不可用，当前为自动回退）':data.current.mode==='pinned'?'（已固定）':'（自动选择）'):'暂无可用的已发布统计。'),
    h('div',{class:'admin-fields'},h('label',{},'统计版本',select),submit),
    h('p',{class:'admin-secondary'},'固定版本后，可在此切换至其他已发布统计。'),error);
}

/** 轻量任务目录与表单；默认300篇，不因打开页面启动训练或采集。 */
export async function topicAdminPanel(refresh,filters={offset:0}) {
  const [settings,history,hotspots]=await Promise.all([call('settings'),call('history?'+new URLSearchParams({offset:filters.offset,limit:10})),call('hotspot-default')]);
  const current=settings.default_year;
  const sample=settings.group_sample;
  const sampleNote=sample
    ?'自动分组按有效论文的'+sample.rate_percent+'%抽样，至少'+sample.minimum.toLocaleString('zh-CN')+'篇，最多'+sample.maximum.toLocaleString('zh-CN')+'篇。不足下限时使用全部有效论文。'
    :'自动分组在样本上比较组数。';
  const series=h('select',{'aria-label':'生成或更新系列'},option('','新建系统论文集系列'),...settings.series.map(s=>option(s.id,s.name+(s.published_job?'（有公开版本）':''))));
  const name=h('input',{value:'本库研究主题',maxlength:100,required:true,'aria-label':'系统系列名称'});
  const from=h('select',{'aria-label':'分析开始年份'},...settings.years.map(y=>option(y.year,y.year+'年（'+y.count+'篇）',y.year===current)));
  const to=h('select',{'aria-label':'分析结束年份'},...settings.years.map(y=>option(y.year,y.year+'年',y.year===current)));
  const scope=h('select',{'aria-label':'分析来源主题'},option('','全部已入库论文'),...settings.topics.map(t=>option(t.value,(t.value==='__missing__'?'来源未分类':t.value)+'（'+t.count+'篇）')));
  const size=h('select',{'aria-label':'分析规模'},option(300,'小样本：最多300篇',true),option(1000,'最多1000篇'),option(0,'所选范围全量（由你手动启动）'));
  const algorithm=h('select',{'aria-label':'主题算法'},...Object.entries(algorithms)
    .filter(([id])=>id!=='specter-kmeans-cosine-v1'||settings.semantic_topics_available)
    .filter(([id])=>id!==fixedAlgorithm||settings.fixed_topics_available)
    .map(([id,label])=>option(id,label)));
  const groupMode=h('select',{'aria-label':'分组方式'},option('auto','自动选择组数'),option('manual','手动指定组数'));
  const groupField=h('label',{},'分组方式',groupMode);
  const k=h('input',{type:'number',min:2,max:30,step:1,value:6,disabled:true,'aria-label':'手动分组数'});
  const countField=h('label',{hidden:true},'分组数（2至30）',k);
  const fixedNote=h('p',{class:'admin-secondary',hidden:true},'按固定的11个主类分组，只展示有论文的主类。');
  const syncGrouping=()=>{
    const fixed=algorithm.value===fixedAlgorithm;
    const manual=!fixed&&groupMode.value==='manual';
    groupMode.disabled=fixed;
    groupField.hidden=fixed;
    fixedNote.hidden=!fixed;
    countField.hidden=!manual;
    k.disabled=!manual;
    k.required=manual;
  };
  groupMode.addEventListener('change',syncGrouping);
  algorithm.addEventListener('change',syncGrouping);
  syncGrouping();
  const error=h('p',{role:'alert',class:'error-text'});let token='',intent='';
  series.addEventListener('change',()=>{const s=settings.series.find(s=>s.id===series.value);name.disabled=Boolean(s);name.value=s?.name||'本库研究主题';});
  const submit=h('button',{type:'submit',disabled:!current},'生成分析任务');
  const form=h('form',{class:'admin-card',onSubmit:async e=>{
    e.preventDefault();submit.disabled=true;error.textContent='';
    const payload={series_id:series.value||null,name:name.value,year_from:Number(from.value),year_to:Number(to.value),source_topic:scope.value,sample_size:Number(size.value),k:algorithm.value===fixedAlgorithm?11:groupMode.value==='manual'?Number(k.value):'auto',algorithm:algorithm.value};
    const key=JSON.stringify(payload);if(key!==intent){intent=key;token=crypto.randomUUID();}
    try{await call('generate',{...payload,request_token:token});await refresh();notify('分析已排队；输入将冻结，完成后请预览并发布。');}
    catch(problem){error.textContent=problem.message;}finally{submit.disabled=!current;}
  }},h('header',{class:'admin-card-header'},h('h2',{},'生成或更新系统论文集'),submit),
    !current?h('p',{class:'notice'},'还没有有效年份的论文，请先完成小规模入库。'):null,
    h('div',{class:'admin-fields admin-topic-fields'},
      h('label',{},'操作对象',series),h('label',{},'系列名称',name),
      h('label',{},'开始年份',from),h('label',{},'结束年份',to),
      h('label',{},'分析规模',size),h('label',{},'主题算法',algorithm),
      groupField,countField),
    fixedNote,
    h('details',{class:'admin-disclosure'},h('summary',{},'来源范围与分析口径'),
      h('div',{class:'admin-fields'},h('label',{},'来源主题',scope)),
      h('p',{},'比较年度变化请选择前后年份，在同一模型中分析。'+sampleNote),
      h('p',{},'SPECTER离线编码题名与摘要，TF-IDF运行更快。缺摘要时可用题名。小样本按稳定论文身份取前N篇，仅用于预览与核对。')),
    error);
  const rows=history.items.map(j=>{
    const control=(action,label)=>{const token=crypto.randomUUID();return button(label,safe(async()=>{await call('control',{id:j.id,action,request_token:token});await refresh();}),'quiet');};
    return [
      [h('strong',{},j.series_name),h('p',{class:'admin-secondary'},analysisRange(j)),
        h('p',{class:'admin-secondary'},[algorithms[j.params?.algorithm],clusteringChoice(j)].filter(Boolean).join(' · ')),
        j.message?h('p',{class:'admin-secondary admin-row-summary'},j.message):null,
        j.error?h('p',{class:'error-text'},j.error):null,
        h('p',{class:'admin-secondary admin-narrow'},stamp(j.updated))],
      [pill(j.current_publication?'当前公开版本':analysisState(j.state)),h('p',{class:'admin-secondary'},'执行 '+j.attempt+' 次')],
      stamp(j.updated),
      h('div',{class:'admin-inline-actions'},button('查看分析与发布预览',safe(()=>topicReview(j.id,refresh)),'quiet'),
        ['queued','preparing','processing'].includes(j.state)?control('cancel','取消分析'):null,
        ['failed','cancelled'].includes(j.state)?control('retry','重试固定输入'):null),
    ];
  });
  const versions=h('section',{class:'admin-card'},
    h('header',{class:'admin-card-header'},h('h2',{},'历史分析与发布结果'),h('span',{class:'admin-secondary'},'共'+history.total+'个任务')),
    adminTable('主题分析记录',[['系列与分析范围'],['状态','status'],['最近更新','time'],['操作','action']],rows,'暂无主题分析记录。'),
    h('p',{class:'admin-secondary'},'确认发布后才替换公开版本。重试使用原输入，新增数据需重新生成。'),
    filters.offset||filters.offset+history.items.length<history.total?h('div',{class:'admin-pager'},
      filters.offset?button('上一页',safe(async()=>{filters.offset=Math.max(0,filters.offset-10);await refresh();}),'quiet'):null,
      filters.offset+history.items.length<history.total?button('下一页',safe(async()=>{filters.offset+=10;await refresh();}),'quiet'):null):null);
  return {hasRunning:Boolean(history.has_running),node:h('div',{class:'admin-flow'},form,versions,
    h('details',{class:'admin-card'},h('summary',{},'辅助命名与默认热点设置'),h('div',{class:'admin-flow'},namingSettingsPanel(),hotspotDefaultPanel(hotspots,refresh))))};
}

/** 统计与聚类分开操作；生成不立即替换公开结果，失败保留旧快照。 */
async function monthlyControls(job,refresh){
  if(job.state!=='published')return h('p',{},'发布系统论文集后，可单独生成月度热点，无需重新聚类。');
  const data=await call('monthly-status?id='+encodeURIComponent(job.id)),task=data.task;
  const state={queued:'排队中',processing:'HDFS/Spark统计中',ready:'已生成，待发布',failed:'失败，可重新生成',cancelled:'已取消'};
  const generate=button(task?.state==='failed'?'重新生成月度统计':'生成月度热点统计',safe(async()=>{generate.disabled=true;try{await call('monthly-control',{id:job.id,action:'generate',request_token:crypto.randomUUID()});await topicReview(job.id,refresh);}finally{generate.disabled=false;}}),'quiet');
  generate.disabled=['queued','processing'].includes(task?.state);
  const report=task?.report;
  const panel=h('section',{class:'admin-card topic-review-card','aria-live':'polite'},h('h3',{},'月度热点统计'),h('p',{},'用本版成员与当前发表日期生成统计快照。核对后可单独发布，再到默认热点统计切换。'),
    task?h('p',{},data.published_run===task.id?'当前公开统计版':state[task.state]||task.state):null,task?.error?h('p',{role:'alert'},task.error):null,
    report?h('p',{},'输入'+report.input_count+'篇；可分月'+Math.round(report.date_coverage*100)+'%；月份未知'+report.unknown_month_count+'篇；规则排除'+report.excluded_count+'篇。覆盖月份：'+(report.months[0]?.month||'暂无')+'至'+(report.months.at(-1)?.month||'暂无')):null,
    h('div',{class:'admin-inline-actions'},generate,['queued','processing'].includes(task?.state)?button('取消这次统计',safe(async()=>{await call('monthly-control',{id:job.id,action:'cancel',run_id:task.id});await topicReview(job.id,refresh);}),'quiet'):null,button('刷新统计状态',safe(()=>topicReview(job.id,refresh)),'quiet'),
      task?.state==='ready'&&data.published_run!==task.id?button('发布这份月度统计',safe(async()=>{await call('monthly-control',{id:job.id,action:'publish',run_id:task.id,expected_run:data.published_run});await topicReview(job.id,refresh);notify('月度统计已发布，可在选题探索查看。');})):null),
    data.published_run?h('p',{},'已有公开月度统计；生成新快照不影响当前公开版。'):null);
  // 只刷新统计区，保留名称、核对说明和弹框滚动位置；关闭或切换弹框即停止。
  if(['queued','processing'].includes(task?.state)) {
    const warning=h('p',{class:'small muted',role:'status'});
    panel.append(warning);
    const poll=async()=>{
      if(!panel.isConnected||!document.getElementById('dialog').open)return;
      try {
        const latest=await monthlyControls(job,refresh);
        if(panel.isConnected&&document.getElementById('dialog').open)panel.replaceWith(latest);
      } catch(error) {
        warning.textContent='状态暂未刷新，将自动重试；也可点击刷新统计状态。';
        setTimeout(poll,3000);
      }
    };
    setTimeout(poll,3000);
  }
  return panel;
}
