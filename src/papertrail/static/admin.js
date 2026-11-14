import {topicAdminPanel} from './topic-admin.js';
import {dataManagement} from './data-management.js';
import {
  updateCenter,
  planSettings
} from './admin-center.js';
import {
  historyPage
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
  externalLink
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
const textDay = value => value ? value + '结束' : '尚未完成任何日期';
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

export async function adminPage(path, user) {
  if (!user) return h('section', {
    class: 'panel'
  }, h('h1', {}, '请先登录'), h('a', {
    href: '#account'
  }, '前往账户登录'));
  if (user.role !== 'admin') return h('section', {
    class: 'panel'
  }, h('h1', {}, '需要管理员权限'), h('p', {}, '普通用户可在论文详情中提交数据问题。'));
  const page = h('div', {
    class: 'stack'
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
  const pageHeader = () => {
    const nav = h('nav', {
      class: 'tabs',
      'aria-label': '管理导航'
    }, ...Object.entries({
      admin: '管理概览',
      'admin/updates': '更新中心',
      'admin/history': '执行记录',
      'admin/topics': '系统论文集',
      'admin/data': '数据管理',
      'admin/sources': '数据源设置',
      'admin/reviews': '数据审核',
      'admin/admissions':'收录审核'
    }).map(([key, label]) => h('a', {
      href: '#' + key,
      class: path === key ? 'active' : '',
      'aria-current': path === key ? 'page' : null
    }, label)));
    return [h('div', {
      class: 'page-heading'
    }, h('div', {}, h('h1', {}, ({
      admin: '管理概览',
      'admin/updates': '更新中心',
      'admin/history': '执行记录',
      'admin/topics': '系统论文集',
      'admin/data': '数据管理',
      'admin/sources': '数据源设置',
      'admin/reviews': '数据审核',
      'admin/admissions':'收录审核'
    })[path] || '管理员'), h('p', {}, '任务状态实时读取；覆盖率由后台更新')), button('刷新状态', safe(refresh), 'quiet')), nav];
  };
  const loadStatistics = async (slot, version) => {
    if (version !== sequence || !page.isConnected || document.hidden) return;
    try {
      const snapshot = await call('statistics');
      if (version !== sequence || !page.isConnected) return;
      const value = snapshot.value;
      slot.replaceChildren(h('p',{class:'small muted'}, statisticsCaption(snapshot)),
        ...(value ? [coveragePanel(value.coverage), metricsPanel(value.metrics)] : []));
      if (path === 'admin/sources' && snapshot.observed_at && snapshot.observed_at !== sourceStatisticsAt && !dirty) {
        sourceStatisticsAt = snapshot.observed_at;
        void refresh().catch(()=>{});
      }
      if (snapshot.refreshing || !value) setTimeout(()=>loadStatistics(slot,version),2000);
    } catch (error) {
      if(version===sequence)slot.replaceChildren(h('p',{class:'notice'},'统计暂未取得；页面操作仍可使用。'));
    }
  };
  const load = async () => {
    const version = ++sequence;
    const endpoint = {admin:'summary','admin/updates':'configuration','admin/sources':'sources'}[path];
    const data = endpoint ? await call(endpoint) : {};
    hasRunning = Boolean(data.has_running);
    const statisticsSlot = h('section',{class:'panel','aria-live':'polite'},h('p',{},'覆盖率统计正在后台准备，页面操作可正常使用。'));
    const children = pageHeader();
    if (path === 'admin') {
      children.push(h('div', {
          class: 'grid3'
        }, ...[
          ['当前论文', data.paper_count + '篇'],
          ['待审核反馈', data.pending_feedback + '条'],
          ['数据更新未完成任务', (data.active_tasks?.total || 0) + '个']
        ].map(([title, value]) => h('section', {
          class: 'panel'
        }, h('h3', {}, title), h('p', {
          class: 'metric'
        }, value)))),
        h('div', {
          class: 'notice'
        }, '各来源独立记录进度；完成到某天表示既定范围已处理，不代表所有论文都有摘要或全文。'),
        h('p', {}, `主题分析：${['queued','preparing','processing'].reduce((n,key)=>n+(data.topic_tasks?.[key]||0),0)}个进行中，${data.topic_tasks?.ready||0}个待预览发布。`, h('a',{href:'#admin/topics'},'打开系统论文集')),
        statisticsSlot,
        ...data.plans.map(p => h('section', {
          class: 'panel'
        }, h('h3', {}, p.group_name + ' · OpenAlex'), h('p', {}, '连续发布至：' + textDay(p.completed_day)))),
        data.plans.length ? null : h('p', {}, '尚未配置更新计划，请先到“数据源设置”选择方向和起始日期。'));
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
      children.push(...planSettings(data, refresh), h('h2', {}, '来源状态与额度'));
      children.push(...data.sources.sort((a, b) => ['OpenAlex', 'DBLP', 'Crossref', 'arXiv', '公开正式版', 'DataCite'].indexOf(a.name) - ['OpenAlex', 'DBLP', 'Crossref', 'arXiv', '公开正式版', 'DataCite'].indexOf(b.name)).map(s => h('section', {
            class: 'panel stack'
          }, h('h2', {}, s.name), h('p', {}, s.mode),
          s.budget ? h('div', {
              class: 'stack'
            }, h('p', {}, '你发起新任务的访问方式：' + s.budget.credential_label + '；' + (s.budget.authenticated ? '已配置Key，实际有效性以请求为准' : '未配置Key；使用普通分页，单日超过10000条需Key')),
            h('p', {
              class: 'notice'
            }, s.budget.status_note), h('a', {
              href: '#account'
            }, '设置我的OpenAlexKey'), h('p', {}, '最近观测剩余额度：' + (s.budget.remaining ?? '未知') + '；' + s.budget.remaining_note), h('p', {}, '来源报告的额度重置时间（北京时间）：' + stamp(s.budget.reset_at)),
            h('p', {}, '最近额度观测：' + stamp(s.budget.observed) + '；后台累计发起' + s.budget.requests + '次请求'), h('p', {}, '最近响应状态：' + (s.budget.http_status ? 'HTTP' + s.budget.http_status : '尚无记录（旧观测可能未保存）')), h('p', {}, '最近受限说明：' + (s.budget.message || '无'))) : null,
          s.snapshot ? h('p', {}, '本机快照：' + (s.snapshot.snapshot || '未知') + '；状态：' + (s.snapshot.status || '未知') + '；获取时间：' + (s.snapshot.observed || '未知')) : null,
          s.name === 'OpenAlex' ? h('div', {}, ...data.plans.map(p => h('p', {}, p.group_name + '：连续发布至' + textDay(p.completed_day)))) : null,
          s.report ? h('dl', {
            class: 'source-facts'
          }, ...Object.entries(s.report).map(([k, v]) => h('div', {}, h('dt', {}, ({
            papers: '检查论文',
            published_pages: '正式发表页面',
            open_pdf_candidates: '公开PDF候选',
            downloaded_published: '已取得正式版',
            unavailable: '当前不可用',
            no_open_pdf: '未发现公开正式版PDF',
            requested_dois: '查询DOI',
            downloaded_arxiv: '本地arXiv文件',
            not_collected: '尚未登记原文',
            checked_records: '已核对书目',
            recorded_title_differences: '已记录题名差异',
            failed_batches: '失败批次',
            other_doi_records: '其他DOI记录',
            needs_review: '待核对候选',
            title_differences_this_run: '本次题名差异'
          })[k] || k), h('dd', {}, v ?? '统计中')))) : null)),
        enrichmentSourceStatus(data.enrichment?.source_status || data.enrichment?.sources), statisticsSlot,
        h('p', {
          class: 'muted'
        }, '历史数量来自当前库保存的采集报告；未记录的状态保持未知，不能当作零失败。'),
        h('section', {
            class: 'panel'
          }, h('h2', {}, '后续接入范围'),
          h('p', {}, 'DBLP已接入有界独立发现，快照范围与在线访问限制分别显示。Crossref按DOI补全已接入。DataCite沿用已有书目核对能力；实际执行情况以补全任务记录为准。')));
    } else {
      const feedback = await call('feedback');
      children.push(h('p', {}, '审核会保留原始来源和理由。字段纠错已接通；身份合并、引用及文件问题可记录待核实。'),
        ...feedback.items.map(f => h('section', {
            class: 'panel stack'
          }, h('h3', {}, f.title), h('p', {}, f.username + '：' + f.note),
          h('p', {}, '状态：' + ({
            pending: '待审核',
            correct: '已修正',
            verify: '待核实',
            reject: '已驳回'
          } [f.state] || f.state)), button('查看依据与审核', safe(() => reviewDialog(f, refresh)), 'quiet'))), feedback.items.length ? null : h('p', {}, '暂无反馈。'));
    }
    page.replaceChildren(...children.filter(Boolean));
    dirty = false;
    if (path === 'admin' || path === 'admin/sources') void loadStatistics(statisticsSlot, version);
  };
  // 多次刷新共用同一请求；后台统计返回不应覆盖另一轮页面的数据。
  const refresh = () => {
    if (!pending) pending = load().finally(()=>{pending=null;});
    return pending;
  };
  page.replaceChildren(...pageHeader(), h('p',{role:'status'},'正在加载当前页面…'));
  void refresh().catch(error=>{
    page.replaceChildren(...pageHeader(),h('p',{class:'notice'},'页面加载失败：'+error.message));
  }).finally(()=>poll());
  const poll = () => setTimeout(async () => {
    if (!page.isConnected || (location.hash.slice(1).split('?')[0] || 'admin') !== path) return;
    if (!document.hidden && !dirty && !document.getElementById('dialog').open) {
      try {
        await refresh();
      } catch (e) {
        notify('状态刷新失败：' + e.message, true);
      }
    }
    poll();
  }, document.hidden ? 30000 : pollingDelay(hasRunning));
  return page;
}
