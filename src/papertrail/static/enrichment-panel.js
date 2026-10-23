/** 补全工作台：将逐来源任务与完整率分开说明，缺失并不等于论文没有该内容。 */
import {
  request
} from './api.js';
import {
  h,
  button,
  pill,
  notify,
  openDialog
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
  references: '参考文献书目',
  published: '公开正式版',
  archive: 'HDFS归档与Spark检查',
} [stage] || stage || '尚未开始');
export const enrichmentStateLabel = state => ({
  queued: '等待执行',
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
  const stages = selectedSources(sources);
  const countLabel = (stage, state) => {
    if (stage === 'crossref') return state === 'complete' ? '登记已保存' : enrichmentStateLabel(state);
    if (state === 'complete') return stage === 'references' ? '题名已补齐' : '本地文件可用';
    if (state === 'missing') return stage === 'references' ? '尚有书目缺项' : stage === 'published' ? '未发现公开PDF' : '缺少明确arXiv标识';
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

export async function enrichmentDialog(id, offset = 0) {
  const result = await call('enrichment-job?id=' + encodeURIComponent(id) + '&offset=' + offset + '&limit=50');
  const job = result.job;
  openDialog('补全任务#' + id, h('div', {
      class: 'stack'
    }, pill(enrichmentStateLabel(job.state)),
    h('p', {}, '当前步骤：' + stageLabel(job.stage) + '；论文范围：' + job.paper_count + '篇'),
    h('p', {}, job.message || '任务进度已保存。'),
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
    h('p', {}, '范围：' + job.paper_count + '篇；已处理事项：' + job.done + '/' + job.total + '；失败' + job.failed + '项，未齐全' + job.missing + '项（按步骤计）'),
    h('p', {}, job.message || '每个步骤独立保存进度；同一论文可以在不同步骤有不同结果。'),
    job.parent_sync_job ? h('p', {
      class: 'small muted'
    }, '由元数据更新任务#' + job.parent_sync_job + '自动创建') : null,
    h('p', {
      class: 'small muted'
    }, '当前步骤：' + stageLabel(job.stage) + (job.next_run ? '；最早可重试：' + stamp(job.next_run) : '')),
    stageCounts(job.counts, job.sources),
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
  return items.length ? h('details', {
      class: 'panel stack'
    }, h('summary', {}, '查看下载站点运行记录'),
    ...items.map(source => h('article', {
        class: 'source-status-row'
      }, h('h3', {}, source.name || (source.source?.startsWith('publisher:') ? '公开正式版 · ' + source.source.slice(10) : stageLabel(source.source || source.stage))),
      h('p', {}, source.message || source.status_note || (source.http_status ? '最近请求HTTP' + source.http_status + '；累计请求' + (source.requests || 0) + '次' : enrichmentStateLabel(source.state))),
      source.next_run || source.blocked_until ? h('p', {
        class: 'small muted'
      }, '最早可重试：' + stamp(source.next_run || source.blocked_until)) : null,
      source.updated || source.observed ? h('p', {
        class: 'small muted'
      }, '最近观测：' + stamp(source.updated || source.observed)) : null))) : null;
}
