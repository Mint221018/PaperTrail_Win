/** 真实检索条件：路由可分享/刷新，年份选项来自已发布书目，不硬编码到2026年。 */
import {h,button} from './ui.js';
import {attachSuggestions} from './search-suggestions.js';
import {topicLabel} from './search-presentation.js';
/** 将URLSearchParams规范为表单值，兼容旧单年链接；不在浏览器猜测可用年份。 */
export function searchFilters(params) {
  const filters=Object.fromEntries(['q','year_from','year_to','venue','topic','ccf','field','sort','match'].map(k=>[k,params.get(k)||'']));
  const backend=params.get('backend');
  filters.backend=['sqlite','opensearch'].includes(backend)?backend:'';
  // 旧链接year=2025仍可使用；新表单统一生成范围，避免同一条件有两个来源。
  if(params.get('year')&&!filters.year_from&&!filters.year_to)filters.year_from=filters.year_to=params.get('year');
  return filters;
}
const select=(label,values,current)=>h('select',{'aria-label':label},...values.map(([value,title,disabled])=>
  h('option',{value,disabled,selected:String(value)===String(current)},title)));
/** 桌面表单与兼容页面共用数据源选项和搜索语义。 */
export function searchOptions(filters,result) {
  const years=[...new Set([...(result.available_years||[]).map(y=>String(y.year)),filters.year_from,filters.year_to].filter(Boolean))]
    .sort((a,b)=>Number(b)-Number(a));
  return {
    match:[['all','包含全部关键词'],['any','包含任一关键词']],
    field:[['all','题名、摘要与作者'],['title','仅题名'],['abstract','仅摘要'],['author','仅作者'],['doi','完整DOI']],
    year_from:[['','不限起年'],...years.map(y=>[y,y])],
    year_to:[['','不限止年'],...years.map(y=>[y,y])],
    topic:[['','全部主题'],...(result.facets||[]).map(f=>[f.value,topicLabel(f.label)+'（'+f.count+'）'])],
    ccf:[['','全部等级'],['A','CCF A类'],['B','CCF B类'],['C','CCF C类'],['unconfirmed','无已确认等级（含未匹配/缺信息）']],
    sort:[['','自动（有关键词按相关性）'],['relevance','相关性优先'],['newest','发表年份从新到旧'],['cited','被引次数从高到低']],
    backend:[
      ['','自动'],['sqlite','SQLite（本地索引）'],
      ['opensearch',result.search_backend_configured?'OpenSearch（试用）':'OpenSearch（尚未配置）',!result.search_backend_configured],
    ],
  };
}
/** 用规范条件和服务器统计构建兼容表单，查询与校验仍由服务端完成。 */
export function searchControls(filters,result,navigate) {
  const opts=searchOptions(filters,result);
  const q=h('input',{type:'search',value:filters.q,maxlength:200,placeholder:'多个词用空格，连续短语加双引号；也可粘贴DOI','aria-label':'检索关键词'});
  const match=select('关键词匹配方式',opts.match,filters.match||'all');
  const field=select('检索范围',opts.field,filters.field||'all');
  const from=select('开始年份',opts.year_from,filters.year_from);
  const to=select('结束年份',opts.year_to,filters.year_to);
  const venue=h('input',{value:filters.venue,maxlength:200,placeholder:'期刊或会议名称','aria-label':'发表场所'});
  const topic=select('研究主题分类',opts.topic,filters.topic);
  const ccf=select('CCF等级',opts.ccf,filters.ccf);
  const order=select('结果排序',opts.sort,filters.sort);
  const backend=select('搜索引擎',opts.backend,filters.backend);
  return h('form',{class:'panel search-filters search-workbench',onSubmit:event=>{event.preventDefault();navigate({q:q.value,field:field.value,match:match.value,year_from:from.value,year_to:to.value,venue:venue.value,topic:topic.value,ccf:ccf.value,sort:order.value,backend:backend.value,offset:0});}},
    h('div',{class:'search-query'},h('label',{},'关键词或DOI',q,attachSuggestions(q,'title','search-title-suggestions',()=>backend.value)),h('button',{type:'submit'},'检索论文')),
    h('div',{class:'search-primary-filters'},h('label',{},'开始年份',from),h('label',{},'结束年份',to),h('label',{},'结果排序',order),button('清空筛选',()=>navigate(Object.fromEntries(Object.keys(filters).map(k=>[k,'']))),'quiet')),
    h('details',{class:'search-advanced',open:Boolean((filters.field&&filters.field!=='all')||filters.topic||filters.ccf||filters.venue||filters.match==='any'||filters.backend)},
      h('summary',{},'更多筛选与搜索引擎'),
      h('div',{class:'search-filter-grid'},h('label',{},'关键词匹配',match),h('label',{},'检索范围',field),h('label',{},'研究主题分类',topic),h('label',{},'CCF等级',ccf),
        h('label',{},'发表场所',venue,attachSuggestions(venue,'venue','search-venue-suggestions',()=>backend.value)),h('label',{},'搜索引擎',backend))),
    result.engine==='literal_fallback'&&result.index_status&&!result.index_status.ready
      ?h('p',{class:'notice',role:'status'},'本地索引正在建立或同步，当前使用字面检索。'):null,
        h('details',{},h('summary',{},'检索帮助与排序依据'),h('p',{},'年份范围含起止年，未指定年份表示不限；分类篇数为本库全部已发布论文。'),h('p',{},result.search_method||'词面检索，缺失摘要不等于无关论文。'),h('p',{},'被引次数是来源观测值，未知排在已观测的0次之后，不是本年新增被引，也不能单独代表研究质量。')),
    (result.query_expansion||[]).length ? h('details',{},h('summary',{},'已扩展同义术语'),
      ...result.query_expansion.map(item=>h('p',{},item.term+' → '+
        item.alternatives.map(group=>group.join(' / ')).join(' ＋ ')))):null,
    appliedFilters(filters,navigate));
}
/** 生效条件可逐项移除，提交时由路由保留其它筛选。 */
function appliedFilters(filters,navigate){
 const names={year_from:'起年',year_to:'止年',topic:'主题',ccf:'CCF',venue:'场所',field:'字段',match:'匹配'};
 const values={ccf:{unconfirmed:'无已确认等级'},field:{title:'题名',abstract:'摘要',author:'作者',doi:'DOI'},match:{any:'任一关键词'}};
 const keys=Object.keys(names).filter(k=>filters[k]&&!(k==='field'&&filters[k]==='all')&&!(k==='match'&&filters[k]==='all'));
 return h('div',{class:'applied-filters','aria-label':'已生效筛选'},h('span',{class:'small muted'},keys.length?'已筛选':'当前范围：全部已入库论文'),keys.map(k=>button(names[k]+'：'+(values[k]?.[filters[k]]||(k==='topic'?topicLabel(filters[k]):filters[k]))+' ×',()=>navigate({[k]:'',offset:0}),'filter-chip')));
}
export const sortLabel=(order,engine)=>order==='relevance'&&['fts5_bm25','opensearch_bm25'].includes(engine)?'相关性优先（BM25）':({relevance:'相关性优先（词面匹配）',newest:'发表年份从新到旧',cited:'被引次数从高到低，未知在后'}[order]||'发表年份从新到旧');

const fallbackMessages={
  not_configured:'OpenSearch尚未由管理员启用，本次使用SQLite。',
  doi:'精确DOI查询使用SQLite。',
  literal:'当前查询使用SQLite进行字面匹配。',
  deep_page:'此页超出OpenSearch的分页范围，按SQLite排序显示。',
  continue_sqlite:'继续使用SQLite，保持翻页排序一致。重新检索可恢复选择的引擎。',
  index_pending:'OpenSearch索引尚未建好或正在同步，本次使用SQLite。',
  unavailable:'OpenSearch暂时没有返回完整结果，本次使用SQLite。',
};

/** Keep a fallback confined to pagination. A new search still uses the selected engine. */
export function searchPageOptions(result, offset) {
  const reason=result.backend_fallback;
  if (result.result_backend==='opensearch') return {offset,page_backend:'opensearch'};
  return {offset,page_backend:['deep_page','continue_sqlite','index_pending','unavailable'].includes(reason)?'sqlite':''};
}

export function searchBackendNotice(result) {
  const message=fallbackMessages[result.backend_fallback]||'';
  return result.ranking_restarted?message+' 已从SQLite排序的第一页重新显示。':message;
}
