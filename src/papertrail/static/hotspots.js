/** 探索仪表盘只读取公开汇总：时间、数值、分布、变化和支撑论文使用同一快照。 */
import {request} from './api.js';
import {h, button, notify} from './ui.js';
import {showPaperDialog} from './paper-detail.js';

const percent = value => Number.isFinite(value) ? (value * 100).toFixed(1) + '%' : '暂无';
const count = value => Number.isFinite(value) ? value.toLocaleString('zh-CN') : '暂无';
const interval = (a,b) => a === b ? a + '年' : a + '至' + b + '年';

/** 箭头只表达通过可比性检查的占比变化，缺失、小样本和新观察各有文案。 */
export function trendSignal(item, allowed) {
  if (allowed && Number.isFinite(item.delta_pp)) {
    const delta = item.delta_pp;
    return {label: delta === 0 ? '→ 占比持平' : (delta > 0 ? '↑ +' : '↓ ') + delta.toFixed(2) + '个百分点'+(item.growth_status==='newly_observed'?' · 新观察':item.growth_status==='small_sample'?' · 小样本':''),
      kind: delta > 0 ? 'up' : delta < 0 ? 'down' : 'flat'};
  }
  return {label: item.growth_status === 'newly_observed' ? '新观察' :
    item.growth_status === 'small_sample' ? '样本不足' : '— 暂不可比', kind:'unknown'};
}

function metric(label, value, note) {
  return h('div',{class:'hotspot-metric'},h('span',{},label),h('strong',{},value),h('small',{},note));
}

/** 条形图用文字给出精确数值；高度是计数，不把缺测绘成0。键盘聚焦也能读到数值。 */
function volumeChart(rows = []) {
  const maximum = Math.max(1,...rows.filter(r=>r.count!=null).map(r=>r.count));
  return h('section',{class:'hotspot-chart'},h('div',{class:'chart-heading'},h('h3',{},'论文量走势'),h('span',{class:'small muted'},'归组论文数 · 最近至多12期')),
    rows.length ? h('div',{class:'volume-chart',role:'img','aria-label':rows.map(r=>r.label+'：'+(r.count==null?'缺少数据':r.count+'篇')).join('；')},
      rows.map(r=>h('div',{class:'volume-column',tabindex:0,title:r.label+' · '+(r.count==null?'缺少数据':r.count+'篇')},
        h('span',{class:'volume-value'},r.count==null?'—':count(r.count)),
        h('div',{class:'volume-track'},h('div',{class:'volume-bar'+(r.count==null?' missing':''),style:'height:'+(r.count==null?8:Math.max(r.count?3:0,r.count/maximum*100))+'%'})),
        h('small',{},r.label)))) : h('p',{class:'small muted'},'此旧版暂无时间序列，可查看当前分布。'),
    h('p',{class:'chart-caption'},'论文量反映库内收录和归组情况；横线表示缺测，不等于0篇。'));
}

/** 配对条形图呈现前后占比，缺失期不画零；与趋势卡片使用相同分母。 */
function comparisonChart(items,prior,current){
 return h('section',{class:'hotspot-chart comparison-chart'},h('div',{class:'chart-heading'},h('h3',{},'方向占比变化'),h('span',{class:'small muted'},prior+' → '+current+' · 颜色区分历史与本期')),
 h('div',{class:'share-pairs'},items.slice(0,6).map(item=>h('div',{class:'share-pair'},h('strong',{},item.topic.label),h('span',{class:'trend '+trendSignal(item,true).kind},trendSignal(item,true).label),
 h('div',{class:'share-row'},h('small',{},'历史 '+percent(item.previous_share)),h('div',{class:'direction-track'},h('div',{class:'previous-share',style:'width:'+Math.min(100,Math.max(0,(item.previous_share||0)*100))+'%'}))),
 h('div',{class:'share-row'},h('small',{},'本期 '+percent(item.share)),h('div',{class:'direction-track'},h('div',{style:'width:'+Math.min(100,Math.max(0,(item.share||0)*100))+'%'})))))));
}

function distribution(items, data, result, topicLink) {
  const ranked = [...items].sort((a,b)=>b.count-a.count).slice(0,6);
  return h('section',{class:'hotspot-chart'},h('div',{class:'chart-heading'},h('h3',{},'活跃方向分布'),h('span',{class:'small muted'},'前6个方向 · 按论文量')),
    ranked.length ? h('ol',{class:'direction-bars'},ranked.map((item,i)=>h('li',{},
      h('div',{class:'direction-bar-head'},h('span',{class:'rank-number'},String(i+1).padStart(2,'0')),h('strong',{},item.topic.label),item.is_active?h('span',{class:'pill hot'},'活跃方向'):null,h('span',{},count(item.count)+'篇 · '+percent(item.share))),
      h('div',{class:'direction-track'},h('div',{style:'width:'+Math.max(0,Math.min(100,(item.share||0)*100))+'%'})),
      topicLink(data,item.topic,result)))) : h('p',{},'该窗口暂无已归组论文。'));
}

/** 首页结果使用一张统计版；分布图保留全部活跃项，升温筛选只影响下方方向卡片。 */
export function dashboard(data, result, topicLink, order) {
  const monthly=result.period==='month';
  const active=result.items.filter(i=>i.count>0);
  const observed=result.items.filter(i=>i.count>0||i.previous_count>0);
  const rising=active.filter(i=>i.is_rising);
  const visible=order==='growth'?rising:active;
  const span=monthly?result.month_from+'至'+result.month_to:interval(result.year_from,result.year_to);
  const prior=monthly?result.previous_from+'至'+result.previous_to:interval(result.previous_from,result.previous_to);
  const rankedActive=active.filter(i=>i.is_active);
  const reasons=[...(result.comparison_reasons||[])];
  if(data.job.quality?.requires_review&&!reasons.some(x=>x.includes('质量')))reasons.push('本版分组区分度或覆盖存在质量提示');
  const cards=visible.map(item=>{
    const trend=trendSignal(item,result.comparison_allowed);
    const full=!monthly&&data.job.params.year_from===result.year_from&&data.job.params.year_to===result.year_to;
    const books=item.representative_papers??(full?item.topic.representative_papers:[])??[];
    return h('article',{class:'card hotspot-card'},
      h('div',{class:'direction-card-heading'},h('h3',{},item.topic.label),item.is_rising?h('span',{class:'pill hot'},'升温方向'):item.is_active?h('span',{class:'pill hot'},'活跃方向'):null,h('span',{class:'trend '+trend.kind},trend.label)),
      h('div',{class:'direction-numbers'},h('strong',{},result.current_observed===false?'暂无':count(item.count)),h('span',{},'篇 · 占比'+percent(item.share))),
      item.previous_count!=null?h('p',{class:'small muted'},'前期'+count(item.previous_count)+'篇 → 本期'+(result.current_observed===false?'暂无数据':count(item.count)+'篇')+(Number.isFinite(item.count_delta)?'（'+(item.count_delta>0?'+':'')+count(item.count_delta)+'篇）':'')):null,
      h('ul',{class:'direction-papers'},books.slice(0,2).map(p=>h('li',{},button(p.title,async()=>{try{await showPaperDialog(p);}catch(e){notify(e.message,true);}},'quiet')))),
      topicLink(data,item.topic,{...result,sort:order}));
  });
  return h('div',{class:'hotspot-results'},
    h('div',{class:'hotspot-context'},h('strong',{},span),h('span',{class:'small muted'},data.series.name),h('span',{class:'scope-tag'},result.selection_complete?'所选库内范围':'样本分析'+(Number.isFinite(result.input_count)?' · '+count(result.input_count)+'篇输入':'')),h('span',{class:'small muted'},result.comparison_allowed?'对照 '+prior:'同一分析版暂无可用历史数据')),
    h('div',{class:'hotspot-metrics'},metric('本期归组论文',result.current_observed===false?'暂无数据':count(result.usable_count)+'篇',monthly?'按可靠月份计数':'按冻结发表年份计数'),
      metric('活跃研究方向',String(rankedActive.length)+'个','本期有论文的方向共'+active.length+'个'),
      metric(monthly?'可靠月份覆盖':'有效摘要覆盖',percent(monthly?result.date_coverage:result.input_count?result.abstract_count/result.input_count:null),monthly?'占本次分析输入':'占当前窗口输入'),
      metric('占比升温方向',result.comparison_allowed?String(rising.length)+'个':'暂不可比',result.comparison_allowed?(result.comparison_limited?'库内参考变化 · 存在质量提示':'同一模型与口径下的变化'):'尚无可用历史数据')),
    result.comparison_allowed&&reasons.length?h('p',{class:'notice trend-notice'},'参考趋势：'+reasons.join('；')+'。数值反映库内变化，请结合限制理解。'):null,
    result.comparison_mode==='historical'?h('p',{class:'comparison-gap'},'上一期无完整可用数据，改与'+prior+'比较；相隔'+(result.comparison_gap_months??result.comparison_gap_years??0)+(monthly?'个月的区间间隔':'年的区间间隔')+'，不是连续增长。'):null,
    h('div',{class:'hotspot-visuals'},distribution(active,data,{...result,sort:order},topicLink),volumeChart(result.timeline)),
    result.comparison_allowed?comparisonChart(observed,prior,span):null,
    h('div',{class:'section-heading direction-section'},h('h3',{},order==='growth'?'占比升温方向':'从方向进入论文'),h('span',{class:'small muted'},result.comparison_allowed?'箭头表示占比变化':'当前展示活跃分布，暂无可用历史数据')),
    cards.length?h('div',{class:'direction-cards'},cards.slice(0,6)):h('p',{class:'notice'},order==='growth'?'该范围暂无可排名的升温方向。可切换至活跃方向。':'该窗口暂无可归组论文。'),
    cards.length>6?h('details',{class:'more-directions'},h('summary',{},'查看其余'+(cards.length-6)+'个方向'),h('div',{class:'direction-cards'},cards.slice(6))):null,
    h('details',{class:'hotspot-method'},h('summary',{},'统计依据'+(reasons.length?' · 有限制提示':'')),
      reasons.length?h('p',{},reasons.join('；')):null,
      h('p',{},result.denominator||'占比基于所示窗口的统计论文范围。'),
      result.ranking_rules?h('p',{},'活跃：按本期论文数取前'+result.ranking_rules.active_limit+'且至少'+result.ranking_rules.active_min_count+'篇。升温：两期各至少'+result.ranking_rules.rising_min_count+'篇，且占比增加至少'+result.ranking_rules.rising_min_delta_pp+'个百分点。缺测或未结束的窗口只展示参考变化。'):null,
      monthly?h('p',{},'月份未知'+count(result.unknown_month_count)+'篇；规则排除'+count(result.excluded_count)+'篇。'):h('p',{},'范围内'+count(result.scope_count)+'篇；输入'+count(result.input_count)+'篇；有效摘要'+count(result.abstract_count)+'篇。'),
      h('p',{},'统计快照：'+(result.frozen_at?new Date(result.frozen_at*1000).toLocaleString('zh-CN'):'旧版未登记')),
      h('p',{},result.note||'库内统计不代表全领域覆盖。')));
}

/** 统一紧凑筛选栏；默认立即读最新已发布窗口，筛选变更自动更新，保留手动重试。 */
export async function hotspotPanel(catalog, topicLink, preferences = new URLSearchParams()) {
  const preferred=catalog.default_hotspot;
  const context=catalog.hotspot_context;
  const entries=[...catalog.items];
  if(context){
    const index=entries.findIndex(d=>d.series.id===context.series.id&&d.job.id===context.job.id&&d.job.monthly?.run_id===context.job.monthly?.run_id);
    if(index<0)entries.push(context);
  }
  const monthData=entries.filter(d=>d.job.monthly?.months?.length);
  const yearData=entries.filter(d=>d.job.report?.annual?.years?.length);
  if(!monthData.length&&!yearData.length)return h('section',{class:'panel'},h('h2',{},'热点发现'),h('p',{},'尚无已发布的年度主题汇总。可以先浏览完整系统论文集。'));
  const requestedSeries=preferences.get('series');
  const requestedPeriod=preferences.get('period')||
    (requestedSeries&&!monthData.some(d=>d.series.id===requestedSeries)?'year':null);
  const monthly=monthData.length&&(!yearData.length||(requestedPeriod||preferred?.period)!=='year');
  const mode=h('select',{'aria-label':'热点统计粒度'},monthData.length?h('option',{value:'month',selected:monthly},'月度'):null,yearData.length?h('option',{value:'year',selected:!monthly},'年度'):null);
  const series=h('select',{'aria-label':'热点分析系列'});
  const from=h('select',{'aria-label':'热点开始年份'}),to=h('select',{'aria-label':'热点结束年份'});
  const through=h('select',{'aria-label':'热点结束月份'});
  const width=h('select',{'aria-label':'热点月份窗口'},[1,2,3].map(n=>h('option',{value:n},'最近'+n+'个月')));
  const sort=h('select',{'aria-label':'热点排序'},h('option',{value:'activity'},'活跃方向'),h('option',{value:'growth',selected:preferences.get('sort')==='growth'},'升温方向'));
  const compare=h('select',{'aria-label':'比较历史时期'});
  const slot=h('div',{'aria-live':'polite'});let revision=0;
  const source=()=>mode.value==='month'?monthData:yearData;
  const entryKey=d=>mode.value==='month'?(d.job.monthly?.run_id||d.job.id):d.job.id;
  const matches=(d, spec)=>d.series.id===spec?.series&&
    (!spec.release||d.job.id===spec.release)&&
    (mode.value!=='month'||!spec.stats_run||d.job.monthly?.run_id===spec.stats_run);
  const current=()=>source().find(d=>entryKey(d)===series.value)||source()[0];
  const fromField=h('label',{},'开始年份',from),toField=h('label',{},'结束年份',to),monthField=h('label',{},'结束月份',through),widthField=h('label',{},'统计窗口',width);
  function defaults(restore=false,resetSeries=false){
    if(resetSeries){
      const requested=restore?Object.fromEntries(preferences):null;
      const chosen=source().find(d=>matches(d,requested))
        ||source().find(d=>matches(d,preferred))||source()[0];
      const options=new Map(source().map(d=>[entryKey(d),d]));
      series.replaceChildren(...[...options].map(([key,d])=>h('option',{
        value:key,selected:key===entryKey(chosen)},d.series.name+
        (catalog.items.some(c=>entryKey(c)===key)?'':'（已发布历史版）'))));
      series.value=entryKey(chosen);
    }
    const data=current(),byMonth=mode.value==='month';
    fromField.hidden=toField.hidden=byMonth;monthField.hidden=widthField.hidden=!byMonth;
    if(byMonth){
      const publication=data.job.monthly,months=publication.months;
      through.replaceChildren(...months.map(m=>h('option',{value:m},m)));
      const serverWindow=publication.default_window;
      through.value=restore&&months.includes(preferences.get('month_to'))?preferences.get('month_to'):(serverWindow?.month_to||months.at(-1));
      const wanted=restore?preferences.get('months'):null;
      width.value=['1','2','3'].includes(wanted)?wanted:String(serverWindow?.months||1);
    }else{
      const {year_from:first,year_to:last}=data.job.params;
      const options=()=>Array.from({length:last-first+1},(_,i)=>h('option',{value:first+i},first+i+'年'));
      from.replaceChildren(...options());to.replaceChildren(...options());
      const latest=Math.max(...data.job.report.annual.years.map(r=>r.year));
      const start=Number(preferences.get('from')),end=Number(preferences.get('to'));
      const valid=restore&&preferences.get('series')===data.series.id&&start>=first&&end<=last&&start<=end;
      from.value=String(valid?start:latest);to.value=String(valid?end:latest);
    }
  }
  function comparisons(){
    const byMonth=mode.value==='month',data=current(),chosen=compare.value;
    const earliest=byMonth?new Date(Number(through.value.slice(0,4)),Number(through.value.slice(5))-Number(width.value),1):null;
    const first=byMonth?earliest.getFullYear()+'-'+String(earliest.getMonth()+1).padStart(2,'0'):from.value;
    const available=byMonth?data.job.monthly.months:data.job.report.annual.years.filter(r=>r.input_count!==0).map(r=>String(r.year));
    compare.replaceChildren(h('option',{value:''},'自动：上一期或最近历史'),...available.filter(x=>x<first).map(x=>h('option',{value:x,selected:x===chosen},x)));
  }
  async function load(){
    const token=++revision,data=current(),order=sort.value;
    slot.replaceChildren(h('p',{role:'status'},'正在读取已发布统计…'));
    try{
      const query=mode.value==='month'?{period:'month',series:data.series.id,release:data.job.id,stats_run:data.job.monthly.run_id,month_to:through.value,months:width.value,compare_to:compare.value||'',sort:'activity'}:
        {series:data.series.id,release:data.job.id,year_from:from.value,year_to:to.value,compare_to:compare.value||'',sort:'activity'};
      // 同时保留分布和变化信息，升温排序在至多30个已汇总方向上完成。
      const result=await request('/api/system-hotspots?'+new URLSearchParams(query));
      if(token!==revision)return;
      if(result.status!=='ready'){slot.replaceChildren(h('p',{class:'notice'},result.reason));return;}
      if(order==='growth')result.items.sort((a,b)=>(b.delta_pp??-Infinity)-(a.delta_pp??-Infinity)||b.count-a.count||a.topic.topic_no-b.topic.topic_no);
      slot.replaceChildren(dashboard(data,result,topicLink,order));
    }catch(error){if(token===revision)slot.replaceChildren(h('p',{role:'alert'},error.message),button('重试读取',load,'quiet'));}
  }
  mode.addEventListener('change',()=>{compare.value='';defaults(false,true);comparisons();void load();});
  series.addEventListener('change',()=>{compare.value='';defaults();comparisons();void load();});
  for(const control of [from,to,through,width,sort])control.addEventListener('change',()=>{comparisons();void load();});
  compare.addEventListener('change',()=>{void load();});
  defaults(true,true);comparisons();
  const savedCompare=preferences.get('compare_to');
  if(savedCompare&&[...compare.children].some(option=>option.value===savedCompare))compare.value=savedCompare;
  await load();
  return h('form',{class:'hotspot-dashboard',onSubmit:event=>{event.preventDefault();return load();}},
    h('div',{class:'hotspot-heading'},h('div',{},h('h2',{},'热点发现'),h('p',{},'先看方向与变化，再阅读支撑论文。')),h('span',{class:'small muted'},'已发布统计')),
    h('div',{class:'hotspot-filters'},h('label',{},'统计粒度',mode),h('label',{},'分析系列',series),fromField,toField,monthField,widthField,h('label',{},'发现方式',sort),h('label',{},'比较历史',compare),h('button',{type:'submit',class:'quiet'},'更新视图')),slot);
}
