import {topicAdminPanel} from './topic-admin.js';
import {dataManagement} from './data-management.js';
import {
  updateCenter,
  planSettings
} from './admin-center.js';
import {
  historyPage, taskDialog, taskState, taskTime
} from './admin-history.js';
/** 管理工作台：所有任务、额度和审核状态来自真实接口，未接通来源明确说明。 */
import {
  request
} from './api.js';
import {
  h,
  button,
  notify,
  openDialog,
  externalLink,
  adminTable,
  pill
} from './ui.js';
import {
  coveragePanel,
  enrichmentSourceStatus,metricsPanel
} from './enrichment-panel.js';

export const stateLabel = value => ({
  queued: '排队中',
  fetching: '采集中',
  processing: '检查与发布中',
  waiting_quota: '等待额度恢复',
  waiting_source: '等待来源或请求间隔',
  paused: '管理员已暂停',
  needs_auth: '需要配置认证',
  failed: '待检查后重试',
  complete: '元数据范围已完成',
  completed_with_gaps: '已执行完，仍有缺项'
} [value] || value);
const stamp = value => value ? new Date(value * 1000).toLocaleString('zh-CN', {
  timeZone: 'Asia/Shanghai',
  hour12: false
}) : '尚无记录';
const safe = task => async () => {
  try {
    await task();
  } catch (e) {
    notify(e.message, true);
  }
};
const call = async (path, data) => request('/api/admin/' + path, data);

async function reviewDialog(item, refresh) {
  const result = await call('review-detail?id=' + item.id);
  const f = result.feedback;
  const format = v => typeof v === 'string' ? v : JSON.stringify(v);
  const value = h('textarea', {
    rows: 4,
    'aria-label': '修正内容'
  }, f.field ? format(result.effective[f.field] ?? '') : '');
  if (f.field === 'authors') {
    try {
      value.value = JSON.parse(result.effective.authors).join('、');
    } catch {}
  }
  const reason = h('textarea', {
    rows: 3,
    minlength: 3,
    maxlength: 1000,
    'aria-label': '审核理由'
  });
  const action = h('select', {
      'aria-label': '处理方式'
    },
    f.field ? h('option', {
      value: 'correct'
    }, '确认并修正该字段') : null,
    h('option', {
      value: 'verify'
    }, '记录为待核实'), h('option', {
      value: 'reject'
    }, '驳回并说明理由'));
  const submit = button('保存审核决定', safe(async () => {
    submit.disabled = true;
    try {
      await call('review', {
        id: item.id,
        action: action.value,
        reason: reason.value,
        value: value.value
      });
      document.getElementById('dialog').close();
      await refresh();
      notify('审核结果已保存，原始来源与修改历史保留。');
    } finally {
      submit.disabled = false;
    }
  }));
  openDialog('审核数据反馈#' + item.id, h('div', {
      class: 'form-stack'
    }, h('h3', {}, result.original.title),
    h('p', {}, '用户说明：' + f.note), h('p', {}, '核对依据：' + (f.evidence || '未提供')),
    externalLink('打开原始来源', result.original.source_record_id),
    f.field ? h('p', {}, '来源字段：' + format(result.original[f.field])) : h('p', {}, '身份合并、关系和文件问题需进一步核实，本轮不自动重写身份或删除数据。'),
    f.field ? h('label', {}, '修正内容' + (f.field === 'authors' ? '（作者用、分隔）' : ''), value) : null,
    h('label', {}, '处理方式', action), h('label', {}, '审核理由', reason), ['pending', 'verify'].includes(f.state) ? submit : h('p', {}, '此反馈已经处理：' + f.decision),
    h('h3', {}, '反馈处理历史'), ...(result.reviews || []).map(r => h('p', {
      class: 'small'
    }, stamp(r.created) + ' · ' + ({
      verify: '待核实',
      correct: '修正',
      reject: '驳回'
    } [r.action] || r.action) + '：' + r.reason)),
    h('h3', {}, '此论文的修订历史'), ...result.history.map(r => h('p', {
      class: 'small'
    }, stamp(r.created) + ' · ' + r.field + '：' + r.before_value + ' → ' + r.after_value + '；' + r.reason))));
}

/** 日期只做日历运算；首次起点和回查起点保持与服务端相同规则。 */
export function updateWindow(plan, target) {
  const frontier = new Date((plan.completed_day || plan.start_day) + 'T00:00:00Z');
  if (plan.completed_day) frontier.setUTCDate(frontier.getUTCDate() + 1);
  frontier.setUTCDate(frontier.getUTCDate() - plan.lookback);
  return {
    start: [plan.start_day, frontier.toISOString().slice(0, 10)].sort().at(-1),
    end: target
  };
}

export const pollingDelay = running => running ? 5000 : 30000;
export const statisticsCaption = snapshot => {
  if (!snapshot.observed_at) return snapshot.error || '统计正在后台计算，尚无结果；不表示数量为零。';
  return '统计截至：'+stamp(snapshot.observed_at)+(snapshot.refreshing?'；正在后台更新':'')+
    (snapshot.error?'；'+snapshot.error:'')+'。任务状态与覆盖率统计分别更新。';
};

export const adminGroups = [
  {label:'', links:[{path:'admin', label:'管理概览'}]},
  {label:'论文库', links:[
    {path:'admin/updates', label:'更新中心'}, {path:'admin/history', label:'执行记录'},
    {path:'admin/data', label:'数据管理'},
  ]},
  {label:'内容与审核', links:[
    {path:'admin/topics', label:'系统论文集'}, {path:'admin/reviews', label:'数据审核'},
    {path:'admin/admissions', label:'收录审核'},
  ]},
  {label:'设置', links:[{path:'admin/sources', label:'数据源设置'}]},
];
const adminLinks = adminGroups.flatMap(group => group.links);
const runningTopics = tasks => ['queued','preparing','processing'].reduce((count, key) => count + (tasks?.[key] || 0), 0);
const number = new Intl.NumberFormat('zh-CN').format;

function overviewSections(data, statisticsSlot, refresh) {
  const tasks = data.active_tasks || {};
  const plans = data.plans || [];
  const metrics = [
    {label:'主库论文', value:number(data.paper_count)+'篇', href:'#admin/data', link:'数据管理'},
    {label:'未完成更新与补全', value:number(tasks.total || 0)+'项', href:'#admin/history', link:'执行记录'},
    {label:'进行中的主题分析', value:number(runningTopics(data.topic_tasks))+'项',
      note:number(data.topic_tasks?.ready || 0)+'项待预览发布', href:'#admin/topics', link:'系统论文集'},
    {label:'待处理数据反馈', value:number(data.pending_feedback)+'条', href:'#admin/reviews', link:'数据审核'},
  ];
  const title = (label, href, link) => h('div',{class:'section-heading'},h('h2',{},label),h('a',{href}, link));
  const items = tasks.items || [];
  const tone = {paused:'quiet', failed:'problem', needs_auth:'problem', waiting_quota:'waiting', waiting_source:'waiting'};
  return [
    h('div',{class:'admin-overview-metrics'},metrics.map(item=>h('section',{class:'panel'},
      h('h2',{},item.label),h('strong',{},item.value),item.note?h('small',{},item.note):null,h('a',{href:item.href},item.link)))),
    h('div',{class:'admin-overview-columns'},
      h('section',{class:'panel admin-overview-panel'},title('待处理任务','#admin/updates','更新中心'),
        items.length?h('ul',{class:'admin-overview-task-list'},items.map(task=>h('li',{},
          h('div',{class:'admin-overview-task-name'},h('strong',{},task.name),
            h('span',{class:'activity-state activity-state-'+(tone[task.state]||'active')},taskState(task.state)),
            task.scope?h('p',{class:'small'},task.scope):null,
            task.progress||task.message?h('p',{class:'small'},task.progress||task.message):null,
            h('small',{},'最近更新 '+taskTime(task.updated))),
          button('查看任务',()=>taskDialog(task.key,refresh),'quiet')))):h('p',{class:'muted'},'当前没有未完成的更新或补全任务。'),
        tasks.total>items.length?h('a',{href:'#admin/history'},'查看全部 '+number(tasks.total)+' 项任务'):null),
      h('section',{class:'panel admin-overview-panel'},title('收录计划','#admin/sources','管理研究范围'),
        plans.length?h('dl',{class:'admin-overview-plans'},plans.map(plan=>h('div',{},
          h('dt',{},plan.group_name+' · OpenAlex'),h('dd',{},plan.completed_day?'连续发布至 '+plan.completed_day:'尚无连续发布记录')))):
          h('p',{class:'muted'},'尚未配置更新计划，可在数据源设置选择方向和起始日期。'),
        plans.length?h('p',{class:'small muted'},'连续发布日期按来源和研究范围记录。摘要、引文和原文覆盖率单独统计。'):null)),
    h('section',{class:'panel admin-overview-coverage'},title('数据覆盖与诊断','#admin/sources','数据源状态'),statisticsSlot),
  ];
}

const reportLabels = {
  papers:'检查论文', published_pages:'正式发表页面', open_pdf_candidates:'公开PDF候选',
  downloaded_published:'已取得正式版', unavailable:'当前不可用', no_open_pdf:'未发现公开正式版PDF',
  requested_dois:'查询DOI', downloaded_arxiv:'本地arXiv文件', not_collected:'尚未登记原文',
  checked_records:'已核对书目', recorded_title_differences:'已记录题名差异',
  failed_batches:'失败批次', other_doi_records:'其他DOI记录', needs_review:'待核对候选',
  title_differences_this_run:'本次题名差异',
};

function sourceDetail(source) {
  const budget = source.budget;
  const snapshot = source.snapshot;
  openDialog(source.name+' · 来源状态',h('div',{class:'admin-flow'},
    h('p',{},source.mode),
    budget?h('section',{class:'admin-card'},
      h('h3',{},'访问与额度'),
      h('p',{},budget.credential_label+' · '+(budget.authenticated?'已配置Key，实际有效性以请求为准':'未配置Key，使用普通分页')),
      h('p',{class:'notice'},budget.status_note),
      h('p',{},'最近观测剩余额度 '+(budget.remaining??'未知')+' · '+budget.remaining_note),
      h('p',{},'额度重置 '+stamp(budget.reset_at)+'（北京时间）'),
      h('p',{},'最近观测 '+stamp(budget.observed)+' · 后台请求 '+budget.requests+' 次'),
      h('p',{},'最近响应 '+(budget.http_status?'HTTP '+budget.http_status:'尚无记录')+' · 受限说明 '+(budget.message||'无')),
      h('a',{href:'#account'},'设置我的OpenAlexKey')):null,
    snapshot?h('section',{class:'admin-card'},h('h3',{},'本机快照'),
      h('p',{},(snapshot.snapshot||'未知')+' · '+(snapshot.status||'未知')+' · 获取时间 '+(snapshot.observed||'未知'))):null,
    source.report?h('section',{class:'admin-card'},h('h3',{},'本库观测'),
      h('dl',{class:'admin-source-facts'},Object.entries(source.report).map(([key,value])=>
        h('div',{},h('dt',{},reportLabels[key]||key),h('dd',{},value??'统计中'))))):null));
}

function sourceSections(data, statisticsSlot) {
  const order = ['OpenAlex','DBLP','Crossref','arXiv','公开正式版','DataCite'];
  const sources = [...data.sources].sort((a,b)=>order.indexOf(a.name)-order.indexOf(b.name));
  const operations = enrichmentSourceStatus(data.enrichment?.source_status || data.enrichment?.sources);
  return [
    h('section',{class:'admin-card'},h('header',{class:'admin-card-header'},h('h2',{},'来源状态与额度'),h('a',{href:'#account'},'账户与 API Key')),
      adminTable('来源状态',[['数据源'],['当前状态'],['操作','action-tight']],sources.map(source=>[
        [h('strong',{},source.name),h('p',{class:'admin-secondary'},source.mode)],
        source.budget?[h('strong',{},source.budget.credential_label),
          h('p',{class:'admin-secondary'},'最近观测剩余额度 '+(source.budget.remaining??'未知'))]:
          source.snapshot?[source.snapshot.status||'状态待核对',h('p',{class:'admin-secondary'},source.snapshot.snapshot||'尚无快照')]:
          source.report?'有书目或文件统计':'按设置执行',
        button('查看状态',()=>sourceDetail(source),'quiet'),
      ]),'暂无已配置的数据源。'),
      operations),
    h('section',{class:'admin-card admin-overview-coverage'},h('h2',{},'覆盖率与请求诊断'),statisticsSlot,
      h('details',{class:'admin-disclosure'},h('summary',{},'统计口径与接入范围'),
        h('p',{},'统计来自当前库的采集报告。未记录的状态显示未知。DBLP支持有界发现，Crossref按DOI补全，DataCite用于书目核对。'))),
  ];
}

function feedbackSection(feedback, refresh) {
  const labels = {pending:'待审核', correct:'已修正', verify:'待核实', reject:'已驳回'};
  return h('section',{class:'admin-card'},
    h('header',{class:'admin-card-header'},h('h2',{},'反馈记录'),h('span',{class:'admin-secondary'},'最近 '+feedback.items.length+' 条')),
    adminTable('数据反馈审核',[['论文与说明'],['状态','status'],['提交时间','time'],['操作','action-tight']],feedback.items.map(item=>[
      [h('strong',{},item.title),h('p',{class:'admin-secondary admin-row-summary'},item.username+' · '+item.note),
        h('p',{class:'admin-secondary admin-narrow'},stamp(item.created))],
      pill(labels[item.state]||item.state),stamp(item.created),
      button('查看依据与审核',safe(()=>reviewDialog(item,refresh)),'quiet'),
    ]),'暂无反馈。'),
    h('details',{class:'admin-disclosure'},h('summary',{},'审核与修订说明'),
      h('p',{},'字段纠错保留原始来源、修订版本和理由。身份合并、引用及文件问题可记录为待核实。')));
}

/** 内嵌版由统一导航持有生命周期，现有独立入口仍可运行。 */
export async function adminPage(path, user, {embedded=false, isCurrent=()=>true}={}) {
  if (!user) return h('section', {
    class: 'panel'
  }, h('h1', {}, '请先登录'), h('a', {
    href: '#account'
  }, '前往账户登录'));
  if (user.role !== 'admin') return h('section', {
    class: 'panel'
  }, h('h1', {}, '需要管理员权限'), h('p', {}, '普通用户可在论文详情中提交数据问题。'));
  const page = h('div', {
    class: 'admin-flow'
  });
  let dirty = false;
  const topicFilters = {offset:0};
  const dataFilters = {offset:0,selected:new Set()};
  const historyFilters = {
    offset: 0
  };
  page.addEventListener('input', () => {
    dirty = true;
  });
  page.addEventListener('change', () => {
    dirty = true;
  });
  // 展开表单也算正在操作，轮询不能在用户阅读选项时将它折叠。
  page.addEventListener('toggle', event => {
    if (event.target.tagName === 'DETAILS' && event.target.open) dirty = true;
  }, true);
  let pending = null, sequence = 0, hasRunning = false, sourceStatisticsAt = null;
  let disposed = false, pollingTimer, statisticsTimer;
  const canUpdate = () => !disposed && isCurrent();
  const pageHeader = () => embedded ? [] : [
    h('div',{class:'page-heading'},h('h1',{},adminLinks.find(link=>link.path===path)?.label||'管理员'),
      button('刷新状态',safe(refresh),'quiet')),
    h('nav',{class:'tabs','aria-label':'管理导航'},adminLinks.map(link=>h('a',{
      href:'#'+link.path,class:path===link.path?'active':'', 'aria-current':path===link.path?'page':null,
    },link.label))),
  ];
  const loadStatistics = async (slot, version) => {
    if (!canUpdate() || version !== sequence || !page.isConnected || document.hidden) return;
    try {
      const snapshot = await call('statistics');
      if (!canUpdate() || version !== sequence || !page.isConnected) return;
      const value = snapshot.value;
      slot.replaceChildren(h('p',{class:'small muted'}, statisticsCaption(snapshot)),
        ...(value ? [coveragePanel(value.coverage), metricsPanel(value.metrics)].filter(Boolean) : []));
      if (path === 'admin/sources' && snapshot.observed_at && snapshot.observed_at !== sourceStatisticsAt && !dirty) {
        sourceStatisticsAt = snapshot.observed_at;
        void refresh().catch(()=>{});
      }
      if (snapshot.refreshing || !value) statisticsTimer=setTimeout(()=>loadStatistics(slot,version),2000);
    } catch (error) {
      if(canUpdate()&&version===sequence)slot.replaceChildren(h('p',{class:'notice'},'统计暂未取得；页面操作仍可使用。'));
    }
  };
  const load = async () => {
    const version = ++sequence;
    clearTimeout(statisticsTimer);
    const endpoint = {admin:'summary','admin/updates':'configuration','admin/sources':'sources'}[path];
    const data = endpoint ? await call(endpoint) : {};
    if (!canUpdate()) return;
    hasRunning = Boolean(data.has_running || (path === 'admin' && runningTopics(data.topic_tasks)));
    const statisticsSlot = h('div',{class:'admin-statistics','aria-live':'polite'},h('p',{class:'small muted'},'覆盖率统计正在后台准备，页面操作可正常使用。'));
    const children = pageHeader();
    if (path === 'admin') {
      children.push(...overviewSections(data, statisticsSlot, refresh));
    } else if (path === 'admin/updates') {
      children.push(...updateCenter(data, refresh));
    } else if (path === 'admin/topics') {
      const topics=await topicAdminPanel(refresh,topicFilters);children.push(topics.node);hasRunning=topics.hasRunning;
    } else if (path === 'admin/history') {
      children.push(...await historyPage(historyFilters, refresh));
      hasRunning = Boolean(historyFilters.has_running);
    } else if (path === 'admin/data') {
      children.push(...await dataManagement(refresh,dataFilters));
    } else if (path === 'admin/sources') {
      children.push(...planSettings(data,refresh),...sourceSections(data,statisticsSlot));
    } else {
      const feedback = await call('feedback');
      children.push(feedbackSection(feedback,refresh));
    }
    if (!canUpdate()) return;
    page.replaceChildren(...children.filter(Boolean));
    dirty = false;
    if (path === 'admin' || path === 'admin/sources') void loadStatistics(statisticsSlot, version);
  };
  // 多次刷新共用同一请求；后台统计返回不应覆盖另一轮页面的数据。
  const refresh = () => {
    if (!canUpdate()) return Promise.resolve();
    if (!pending) pending = load().finally(()=>{pending=null;});
    return pending;
  };
  page.replaceChildren(...pageHeader(), h('p',{role:'status'},'正在加载当前页面…'));
  void refresh().catch(error=>{
    if (canUpdate()) page.replaceChildren(...pageHeader(),h('p',{class:'notice',role:'alert'},'页面加载失败：'+error.message));
  }).finally(()=>{if(canUpdate())poll();});
  const poll = () => {
    if (!canUpdate()) return;
    pollingTimer=setTimeout(async () => {
      if (!canUpdate() || !page.isConnected || (location.hash.slice(1).split('?')[0] || 'admin') !== path) return;
      if (!document.hidden && !dirty && !document.getElementById('dialog').open) {
        try {
          await refresh();
        } catch (e) {
          if (canUpdate()) notify('状态刷新失败：' + e.message, true);
        }
      }
      poll();
    }, document.hidden ? 30000 : pollingDelay(hasRunning));
  };
  const dispose = () => {
    disposed = true;
    clearTimeout(pollingTimer);
    clearTimeout(statisticsTimer);
  };
  return embedded ? {node:page, refresh, dispose} : page;
}
