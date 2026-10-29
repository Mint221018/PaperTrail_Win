/** 已发布年度汇总的轻量查询；切换年份不启动训练，旧响应不能覆盖新选择。 */
import {request} from './api.js';
import {h,button,notify} from './ui.js';
const percent=value=>value==null?'暂无':(value*100).toFixed(1)+'%';
const states={not_comparable:'暂不可比',small_sample:'本组样本不足',newly_observed:'前期未观察到，不计算增幅'};

export async function hotspotPanel(catalog,onExplore) {
  const available=catalog.items.filter(d=>d.job.report?.annual);
  if(!available.length)return h('section',{class:'panel'},h('h2',{},'热点统计'),h('p',{},'尚无已发布的年度主题汇总。请管理员在“系统论文集”生成并发布新版；旧主题仍可查看。'));
  const series=h('select',{'aria-label':'热点分析系列'},...available.map(d=>h('option',{value:d.series.id},d.series.name)));
  const from=h('select',{'aria-label':'热点开始年份'}),to=h('select',{'aria-label':'热点结束年份'});
  const sort=h('select',{'aria-label':'热点排序'},h('option',{value:'activity'},'按论文量'),h('option',{value:'growth'},'按占比变化'));
  const slot=h('div',{'aria-live':'polite'});let revision=0;
  const current=()=>available.find(d=>d.series.id===series.value)||available[0];
  const defaults=()=>{const d=current(),latest=Math.max(...d.job.report.annual.years.map(r=>r.year));
    const options=()=>Array.from({length:d.job.params.year_to-d.job.params.year_from+1},(_,i)=>{const year=d.job.params.year_from+i;return h('option',{value:year,selected:year===latest},year+'年');});
    from.replaceChildren(...options());to.replaceChildren(...options());from.value=String(latest);to.value=String(latest);};
  const load=async()=>{
    const version=++revision,d=current(),order=sort.value;slot.replaceChildren(h('p',{},'正在读取已发布统计…'));
    try{
      const result=await request('/api/system-hotspots?'+new URLSearchParams({series:d.series.id,release:d.job.id,year_from:from.value,year_to:to.value,sort:order}));
      if(version!==revision)return;
      if(result.status!=='ready'){slot.replaceChildren(h('p',{class:'notice'},result.reason));return;}
      const rows=result.items.map((item,index)=>h('tr',{},h('td',{},order==='growth'&&item.delta_pp==null?'未排名':String(index+1)),h('td',{},item.topic.label),h('td',{},item.count+'篇'),h('td',{},percent(item.share)),
        h('td',{},item.delta_pp==null?(states[item.growth_status]||'暂无'):(item.delta_pp>=0?'+':'')+item.delta_pp.toFixed(2)+'个百分点'),
        h('td',{},button('查看完整主题论文集',async()=>{try{await onExplore(d,item.topic);}catch(e){notify(e.message,true);}},'quiet'))));
      slot.replaceChildren(h('p',{},`统计区间：${result.year_from}年至${result.year_to}年；对照区间：${result.previous_from}年至${result.previous_to}年。`),
        h('p',{},`范围内${result.scope_count??'未知'}篇，本次输入${result.input_count}篇，参与归组${result.usable_count}篇，未参与${result.input_count-result.usable_count}篇；有效摘要${result.abstract_count}篇。`),
        h('p',{class:'small muted'},(result.selection_complete?'本次已选入该窗口的全部库内范围。':'本次可能只代表所选样本，不能据此推断全库比例。')+result.denominator+'；主题论文集入口包含该模型全部年份，加入前可勾选论文。'),
        h('p',{class:'notice'},result.comparison_allowed?'前后窗口已核对，变化以占比百分点表示，论文量与占比均供库内方向探索。':'仅展示库内活跃分布，暂不给增长排名：'+result.comparison_reasons.join('；')),
        h('p',{class:'small muted'},'管理员覆盖核对依据：'+(result.coverage_review?.note||'尚未确认')),
        h('div',{class:'table-scroll'},h('table',{class:'hotspot-table'},h('thead',{},h('tr',{},...['排序','主题','论文量','归组论文占比','占比变化','依据'].map(t=>h('th',{scope:'col'},t)))),h('tbody',{},...rows))),
        h('details',{},h('summary',{},'查看逐年论文量与统计依据'),
          ...result.items.map(item=>h('p',{},item.topic.label+'：'+item.annual.map(y=>y.year+'年'+y.count+'篇').join('；'))),
          h('p',{},'分析版：'+result.release+'；冻结于'+new Date(result.frozen_at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})),
          h('p',{},'增长核对每组前后至少'+result.min_topic_count+'篇；前期为0只标记未观察到，不计算无限增长。'),h('p',{},result.note)));
    }catch(error){if(version===revision)slot.replaceChildren(h('p',{role:'alert'},error.message),button('重试读取',load,'quiet'));}
  };
  series.addEventListener('change',()=>{defaults();void load();});
  const form=h('form',{class:'panel form-stack',onSubmit:e=>{e.preventDefault();void load();}},h('h2',{},'热点统计与方向探索'),
    h('p',{},'按同一分析模型的论文量和占比寻找库内活跃方向。年份变化不等于前沿突破，统计不涵盖尚未收录的论文。'),
    h('div',{class:'search-filter-grid'},h('label',{},'分析系列',series),h('label',{},'开始年份',from),h('label',{},'结束年份',to),h('label',{},'排序',sort)),h('button',{type:'submit'},'查看所选区间'),slot);
  defaults();await load();return form;
}
