/** 补全工作台：将逐来源任务与完整率分开说明，缺失并不等于论文没有该内容。 */
import {
  request
} from './api.js';
import {
  h,
  button,
  pill,
  notify,
  openDialog,
  adminTable
} from './ui.js';

export const enrichmentSources = [{
  id: 'crossref',
  name: 'Crossref出版登记与引用',
  description: '按精确DOI补充出版信息及原始参考文献，不覆盖已有丰富字段'
}, {
  id: 'arxiv',
  name: 'arXiv预印本',
  description: '匹配预印本、下载公开PDF并提取文字'
}, {
  id: 'references',
  name: '参考文献书目',
  description: '补全OpenAlex已有引用关系的题名、作者与年份'
}, {
  id: 'published',
  name: '公开正式版',
  description: '检查正式发表入口，获取允许公开访问的PDF'
}, ];
export const stageLabel = stage => ({
  crossref: 'Crossref出版登记与引用',
  dblp: 'DBLP发现',
  arxiv: 'arXiv预印本',
  references: '引用关系登记',
  titles: '共享书目题名',
  published: '公开正式版',
  archive: 'HDFS归档与Spark检查',
} [stage] || stage || '尚未开始');
export const enrichmentStateLabel = state => ({
  queued: '排队继续',
  pending: '等待执行',
  working: '正在处理',
  running: '正在处理',
  fetching: '正在获取',
  processing: '正在检查与归档',
  waiting_quota: '等待额度恢复',
  waiting_source: '等待来源恢复',
  waiting_rate_limit: '等待请求间隔',
  paused: '管理员已暂停',
  needs_auth: '需要检查认证',
  failed: '执行失败，可重试',
  complete: '已完成',
  completed_with_gaps: '已执行完，仍有缺项',
  not_collected: '尚未安排',
  unattempted: '尚未安排',
  not_found: '未找到匹配内容',
  missing: '仍有信息待补全',
  unavailable: '当前不可用',
  needs_review: '需要人工核对',
  skipped: '本次无需重复获取',
} [state] || state || '尚无状态');
const call = (path, data) => request('/api/admin/' + path, data);
const stamp = value => value ? new Date(value * 1000).toLocaleString('zh-CN', {
  timeZone: 'Asia/Shanghai',
  hour12: false
}) : '尚无记录';
const safe = task => async () => {
  try {
    await task();
  } catch (error) {
    notify(error.message, true);
  }
};

/** 兼容旧计划的JSON字段；空数组始终表示只收集元数据，不能自动改成下载任务。 */
export function selectedSources(value) {
  if (typeof value === 'string') {
    try {
      value = JSON.parse(value);
    } catch {
      return [];
    }
  }
  if (!Array.isArray(value)) return [];
  return enrichmentSources.filter(source => value.includes(source.id)).map(source => source.id);
}
export function sourceSummary(sources) {
  const selected = selectedSources(sources);
  return selected.length ? selected.map(stageLabel).join('、') : '仅元数据，不自动下载或补全书目';
}

/** 每个控件维护自己的选择，避免定时刷新或别处表单串改任务范围。 */
export function sourceChoices(sources = ['arxiv', 'references', 'published']) {
  const initial = selectedSources(sources);
  const choices = enrichmentSources.map(source => ({
    source,
    input: h('input', {
      type: 'checkbox',
      checked: initial.includes(source.id),
      value: source.id
    })
  }));
  const node = h('fieldset', {
      class: 'source-choices'
    }, h('legend', {}, '允许使用的补全来源'),
    ...choices.map(({
      source,
      input
    }) => h('label', {
        class: 'source-choice'
      }, input,
      h('span', {}, h('strong', {}, source.name), h('small', {}, source.description)))));
  return {
    node,
    value: () => choices.filter(choice => choice.input.checked).map(choice => choice.source.id)
  };
}

/** 无分母的书目题名只展示条数；不将未知覆盖率算成0%或100%。 */
export function coverageValues(coverage = {}) {
  const total = Number(coverage.papers || 0);
  const row = (key, title, suffix, ratio = false) => {
    const n = coverage[key];
    return {
      title,
      value: n == null ? '尚无统计' : n + suffix,
      note: ratio && n != null && total > 0 ? '占入库论文' + Math.round(n / total * 100) + '%' : ''
    };
  };
  return [row('abstracts', '有摘要', '篇', true), row('reference_papers', '有来源引用关系', '篇', true),
    row('reference_titles', '已取得题名的参考文献', '条'), row('arxiv_downloaded', '本地arXiv版本', '篇', true),
    row('published_downloaded', '本地公开正式版', '篇', true), row('unattempted_arxiv', '尚未检查arXiv', '篇')
  ];
}
export function coveragePanel(coverage) {
  if (!coverage) return null;
  return h('section', {
      class: 'panel stack'
    }, h('h2', {}, '当前数据完整情况'),
    h('p', {
      class: 'small muted'
    }, '统计范围：当前入库' + (coverage.papers || 0) + '篇。任务执行完与内容齐全分别统计；没有来源引用关系不表示原文没有参考文献。'),
    h('div', {
      class: 'coverage-grid'
    }, ...coverageValues(coverage).map(row => h('div', {}, h('span', {
        class: 'small muted'
      }, row.title),
      h('strong', {}, row.value), row.note ? h('small', {}, row.note) : null))));
}

export function enrichmentControls(state, failed = 0) {
  if (state === 'failed') return [{
    action: 'retry_failed',
    label: '重试归档'
  }];
  if (state === 'paused' || state === 'needs_auth') return [{
    action: 'resume',
    label: '继续补全'
  }];
  if (state === 'complete' || state === 'completed_with_gaps') return failed > 0 ? [{
    action: 'retry_failed',
    label: '仅重试失败项'
  }] : [];
  return [{
    action: 'pause',
    label: '暂停补全'
  }];
}

function stageCounts(counts = {}, sources = []) {
  const stages = [...selectedSources(sources), ...(counts.titles ? ['titles'] : [])];
  const countLabel = (stage, state) => {
    if (stage === 'crossref') return state === 'complete' ? '登记已保存' : enrichmentStateLabel(state);
    if (state === 'complete') return stage === 'titles' ? '题名处理完成' : stage === 'references' ? '关系已保存' : '本地文件可用';
    if (state === 'missing') return ['references','titles'].includes(stage) ? '尚有书目缺项' : stage === 'published' ? '未发现公开PDF' : '缺少明确arXiv标识';
    return enrichmentStateLabel(state);
  };
  return h('ol', {
    class: 'enrichment-stages'
  }, ...stages.map(stage => {
    const values = counts[stage] || {};
    return h('li', {}, h('strong', {}, stageLabel(stage)), h('span', {
        class: 'small muted'
      },
      Object.entries(values).filter(([, n]) => n > 0).map(([state, n]) => countLabel(stage, state) + ' ' + n).join('；') || '尚无处理记录'));
  }));
}

/** 独立书目与论文按不同分母展示；同一文献被多篇引用只计一个目标。 */
export function bibliographyProgress(job) {
  const b=job.bibliography;
  if(!b)return null;
  if(!b.unique_targets && ((job.counts?.crossref?.pending||0)+(job.counts?.references?.pending||0)>0)) return h('p',{class:'small muted'},'引用关系仍在登记，独立书目总量尚未固定；已取得的旧书目继续保留。');
  const methods=b.methods||{};
  return h('section',{class:'stack'},h('h3',{},'参考文献题名进度'),
    h('p',{},'独立书目'+b.unique_targets+'条；已有题名'+b.resolved+'条；待处理'+b.pending+'条。'),
    h('p',{class:'small muted'},'本地复用'+(methods.local||0)+'条；共享OpenAlex结果'+(methods.openalex||0)+'条；Crossref补漏'+(methods.crossref||0)+'条。'),
    h('p',{class:'small muted'},'本次未返回'+b.not_returned+'条；精确查询404未找到'+b.not_found+'条；来源未给题名'+b.missing_title+'条；身份待核对'+(b.needs_review||0)+'条；失败待重试'+b.failed+'条；暂时失败等待重试'+(b.retrying||0)+'条。缺项不表示原文没有参考文献。'),
    h('p',{class:'small muted'},'先保存原始引用，再全批去重、本地复用和批量查询；仅统计有可靠DOI或OpenAlex标识的书目，无标识原始引文仍保留；书目可能随核对合并，阶段完成不等于资料齐全。'));
}

export function metricsPanel(rows=[],timings=[]) {
  return h('details',{},h('summary',{},'查看请求效率与阶段耗时'),
    h('p',{class:'small muted'},'仅统计升级后实际观测；HTTP成功不代表字段齐全。来源额度、请求次数和论文数量不是同一单位。'),
    ...rows.map(m=>h('article',{class:'task-item'},h('strong',{},({openalex:'OpenAlex',crossref:'Crossref',arxiv:'arXiv'}[m.source]||m.source)),
      h('p',{},'在线请求'+m.requests+'次；HTTP成功率'+(m.success_rate==null?'尚无观测':Math.round(m.success_rate*100)+'%')+'；平均耗时'+(m.average_seconds==null?'尚无观测':m.average_seconds+'秒')+'；受限'+m.limited+'次。'),
      h('p',{class:'small muted'},'响应缓存复用'+m.cache_hits+'次；题名查询返回记录'+m.received+'条；补回独立题名'+m.resolved+'条。'))),
    ...timings.map(t=>h('p',{class:'small muted'},stageLabel(t.stage)+'：处理'+t.steps+'步，累计'+Number(t.seconds).toFixed(1)+'秒（并行通道耗时不可相加当作总墙钟时间）。')),
    !rows.length?h('p',{},'尚无本轮请求观测；不会用旧累计请求数估算速度。'):null);
}

export async function enrichmentDialog(id, offset = 0) {
  const result = await call('enrichment-job?id=' + encodeURIComponent(id) + '&offset=' + offset + '&limit=50');
  const job = result.job;
  openDialog('补全任务#' + id, h('div', {
      class: 'stack'
    }, pill(enrichmentStateLabel(job.state)),
    h('p', {}, '最近推进：' + stageLabel(job.stage) + '；论文范围：' + job.paper_count + '篇'),
    h('p', {}, job.message || '任务进度已保存。'),
    h('p',{},'论文处理完成'+(job.finished_papers??'尚无统计')+'/'+job.paper_count+'篇；阶段处理'+job.done+'/'+job.total+'项。'),
    bibliographyProgress(job),metricsPanel(job.metrics,job.timings),
    job.next_run ? h('p', {}, '最早可重试：' + stamp(job.next_run) + '（北京时间）') : null,
    h('div', {
      class: 'task-items'
    }, ...(result.items || []).map(item => h('article', {
        class: 'task-item'
      },
      h('strong', {}, item.title || '题名待补全'), h('p', {}, stageLabel(item.stage) + ' · ' + enrichmentStateLabel(item.state)),
      item.reason ? h('p', {
        class: 'small muted'
      }, item.reason) : null,
      item.next_run ? h('p', {
        class: 'small muted'
      }, '该项最早重试：' + stamp(item.next_run)) : null,
      h('p', {
        class: 'small muted'
      }, '累计尝试' + (item.attempts || 0) + '次；最近更新：' + stamp(item.updated))))),
    h('div', {
        class: 'paper-reading-actions'
      }, h('span', {}, '显示' + (result.items.length ? offset + 1 : 0) + '—' + (offset + result.items.length) + '/' + result.total + '项'),
      offset > 0 ? button('上一页', () => enrichmentDialog(id, Math.max(0, offset - 50)), 'quiet') : null,
      offset + 50 < result.total ? button('下一页', () => enrichmentDialog(id, offset + 50), 'quiet') : null),
    h('details', {}, h('summary', {}, '查看执行记录'), ...(result.events || []).map(event => h('p', {
      class: 'small'
    }, stamp(event.created) + ' · ' + (event.event || event.message || '状态已更新'))))));
}

function enrichmentJobCard(job, refresh) {
  return h('section', {
      class: 'panel stack'
    }, h('div', {
        class: 'paper-reading-actions'
      }, h('h3', {}, '补全任务#' + job.id),
      pill(enrichmentStateLabel(job.state))),
    h('p', {}, '范围：' + job.paper_count + '篇；全部步骤已处理的论文：'+(job.finished_papers??'尚无统计')+'篇；阶段事项：' + job.done + '/' + job.total + '；失败' + job.failed + '项，未齐全' + job.missing + '项（按步骤计）'),
    h('p', {}, job.message || '每个步骤独立保存进度；同一论文可以在不同步骤有不同结果。'),
    job.parent_sync_job ? h('p', {
      class: 'small muted'
    }, '由元数据更新任务#' + job.parent_sync_job + '自动创建') : null,
    h('p', {
      class: 'small muted'
    }, '最近推进：' + stageLabel(job.stage) + (job.next_run ? '；最早可重试：' + stamp(job.next_run) : '')),
    stageCounts(job.counts, job.sources),bibliographyProgress(job),metricsPanel(job.metrics,job.timings),
    h('p', {
      class: 'small muted'
    }, 'HDFS归档与Spark检查：' + (job.archive_state === 'complete' ? '已完成' : job.archive_state === 'failed' ? '失败，可重试' : job.stage === 'archive' ? '正在处理' : '等待补全结果')),
    job.archive_path ? h('p', {
      class: 'small muted archive-path'
    }, '归档位置：' + job.archive_path + '；状态：' + enrichmentStateLabel(job.archive_state)) : null,
    h('div', {
        class: 'paper-reading-actions'
      }, button('查看逐篇结果', safe(() => enrichmentDialog(job.id)), 'quiet'),
      ...enrichmentControls(job.state, job.failed).map(control => button(control.label, safe(async () => {
        await call('enrichment-control', {
          job_id: job.id,
          action: control.action
        });
        await refresh();
      }), 'quiet'))));
}

/** 显式提交才启动已有论文的补全，刷新页面不会产生下载任务。 */
export function enrichmentPanel(data = {}, refresh) {
  const sources = sourceChoices();
  const limit = h('input', {
    type: 'number',
    min: 1,
    max: 300,
    value: 300,
    required: true,
    'aria-label': '本次最多补全论文数'
  });
  const missing = h('input', {
    type: 'checkbox',
    checked: true
  });
  const submit = h('button', {
    type: 'submit'
  }, '开始补全已有论文');
  const form = h('form', {
      class: 'form-stack',
      onSubmit: async event => {
        event.preventDefault();
        if (!sources.value().length) return notify('请至少选择一种补全来源。', true);
        submit.disabled = true;
        try {
          const result = await call('enrichment', {
            sources: sources.value(),
            limit: Number(limit.value),
            only_missing: missing.checked
          });
          await refresh();
          notify('补全任务已排队' + (result.job?.id || result.id ? '，编号#' + (result.job?.id || result.id) : '') + '。');
        } catch (error) {
          notify(error.message, true);
        } finally {
          submit.disabled = false;
        }
      }
    }, h('h3', {}, '补全已有论文'),
    h('p', {
      class: 'small muted'
    }, '先取得基本信息，再按选择补Crossref登记、预印本、参考文献书目与公开正式版。每个来源独立限速，失败会保留原因；不绕过付费或登录限制。'),
    h('label', {
      class: 'checkbox-line'
    }, missing, h('span', {}, '只补缺失内容，保留已经取得的文件和书目')),
    h('details', {
        class: 'advanced-options'
      }, h('summary', {}, '调整补全来源和批量大小'), sources.node,
      h('label', {}, '本次最多补全论文数（1—300）', limit), h('p', {
        class: 'small muted'
      }, '默认最多300篇；按服务端选取的缺失论文顺序执行，个别缺失不阻塞整批。')),
    submit);
  return [h('section', {
      class: 'panel'
    }, form), h('h2', {}, '内容补全任务'),
    ...(data.jobs || []).map(job => enrichmentJobCard(job, refresh)),
    (data.jobs || []).length ? null : h('p', {
      class: 'muted'
    }, '暂无补全任务。新计划可在元数据发布后自动创建，也可在上方补全已有论文。')
  ];
}

export function enrichmentSourceStatus(items = []) {
  if (!items.length) return null;
  return h('details',{class:'admin-disclosure'},h('summary',{},'查看下载站点运行记录'),
    adminTable('下载站点运行记录',[['站点与状态'],['最近观测','time']],items.map(source=>{
      const name=source.name||(source.source?.startsWith('publisher:')?'公开正式版 · '+source.source.slice(10):stageLabel(source.source||source.stage));
      const status=source.message||source.status_note||(source.http_status?'HTTP '+source.http_status+' · 累计请求 '+(source.requests||0)+' 次':enrichmentStateLabel(source.state));
      const observed=source.updated||source.observed;
      const retry=source.next_run||source.blocked_until;
      return [
        [h('strong',{},name),h('p',{class:'admin-secondary'},status),
          source.rate_limit&&source.rate_interval?h('p',{class:'admin-secondary'},'最近声明每 '+source.rate_interval+' 秒最多 '+source.rate_limit+' 个请求 · 每来源最多 1 个并发响应'):null,
          retry?h('p',{class:'admin-secondary'},'最早可重试 '+stamp(retry)):null,
          h('p',{class:'admin-secondary admin-narrow'},stamp(observed))],
        stamp(observed),
      ];
    })));
}
