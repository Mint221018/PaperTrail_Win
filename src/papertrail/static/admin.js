import {
  discoveryPanel
} from './discovery-panel.js';
/** 管理工作台：所有任务、额度和审核状态来自真实接口，未接通来源明确说明。 */
import {
  request
} from './api.js';
import {
  h,
  button,
  pill,
  notify,
  openDialog,
  externalLink
} from './ui.js';
import {
  coveragePanel,
  enrichmentPanel,
  enrichmentSourceStatus,
  sourceChoices,
  sourceSummary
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

async function taskDialog(id) {
  const result = await call('job?id=' + id);
  openDialog('更新任务#' + id, h('div', {
      class: 'stack'
    }, pill(stateLabel(result.job.state)),
    h('p', {}, '日期范围：' + result.job.start_day + '至' + result.job.end_day), h('p', {}, '当前日期：' + result.job.day + '；已读取' + result.job.pages + '页'),
    h('p', {}, result.job.message || '任务状态已保存'),
    h('p', {}, '下一次可执行：' + stamp(result.job.next_run)),
    ...result.events.map(r => h('p', {
      class: 'small'
    }, stamp(r.created) + ' · ' + r.event))));
}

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

function planCard(plan, data, refresh) {
  const latest = data.days.filter(d => d.plan_id === plan.id)[0];
  const active = data.jobs.find(j => j.plan_id === plan.id && j.state !== 'complete');
  return h('section', {
      class: 'panel stack'
    }, h('h3', {}, plan.group_name + ' · OpenAlex'),
    h('p', {}, '既定起点：' + plan.start_day + '；连续处理并发布至：' + textDay(plan.completed_day)),
    h('p', {
      class: 'small muted'
    }, '按来源日精度发表日期筛选，目标不晚于北京时间昨日；默认回查最近' + plan.lookback + '天，不能保证上游绝无迟到记录。'),
    h('div', {
        class: 'paper-reading-actions'
      },
      button(active ? '查看未完成任务' : '更新至昨日结束', safe(async () => {
        if (active) return taskDialog(active.id);
        const window = updateWindow(plan, data.yesterday);
        openDialog('确认本次更新', h('div', {
            class: 'stack'
          },
          h('p', {}, '来源：OpenAlex；方向：' + plan.group_name),
          h('p', {}, '日期：' + window.start + '至' + window.end + '结束，包含近期回查。'),
          h('p', {}, '发现来源：OpenAlex，采集基本信息、摘要及来源提供的引用关系。'),
          h('p', {}, '发布后自动补全：' + sourceSummary(plan.sources)),
          h('p', {
            class: 'small muted'
          }, '元数据和补全任务分别记录完成情况；来源没有提供的内容会保留缺失原因。'),
          h('p', {}, '请求数量在首批返回后确定；遇额度限制保存进度并等待恢复。'),
          button('开始更新', safe(async () => {
            await call('update', {
              plan_id: plan.id
            });
            document.getElementById('dialog').close();
            await refresh();
          }))));
      })),
      button(plan.schedule_enabled ? '关闭每日更新' : '开启每日更新', safe(async () => {
        await call('schedule', {
          plan_id: plan.id,
          enabled: !plan.schedule_enabled
        });
        await refresh();
      }), 'quiet'),
      button('补抓指定日期', () => {
        const start = h('input', {
          type: 'date',
          min: plan.start_day,
          max: data.yesterday,
          value: plan.start_day,
          'aria-label': '补抓开始日期'
        });
        const end = h('input', {
          type: 'date',
          min: plan.start_day,
          max: data.yesterday,
          value: data.yesterday,
          'aria-label': '补抓结束日期'
        });
        openDialog('补抓日期', h('div', {
          class: 'form-stack'
        }, h('label', {}, '开始日期', start), h('label', {}, '结束日期', end), button('创建或复用任务', safe(async () => {
          await call('update', {
            plan_id: plan.id,
            start: start.value,
            end: end.value
          });
          document.getElementById('dialog').close();
          await refresh();
        }))));
      }, 'quiet')),
    h('p', {}, '定时状态：' + (plan.schedule_enabled ? '服务运行时每天自动排队' : '未启用')),
    h('p', {}, '发布后自动补全：' + sourceSummary(plan.sources)),
    button('调整后续补全来源', () => {
      const choices = sourceChoices(plan.sources || []);
      openDialog('设置计划的后续补全', h('div', {
          class: 'form-stack'
        },
        h('p', {}, '计划：' + plan.group_name), choices.node,
        h('p', {
          class: 'small muted'
        }, '只影响以后发布的论文；取消全部来源表示仅更新元数据。已经入库的论文请使用“补全已有论文”，现有任务的范围不改变。'),
        button('保存后续来源', safe(async () => {
          await call('plan-sources', {
            plan_id: plan.id,
            sources: choices.value()
          });
          document.getElementById('dialog').close();
          await refresh();
        }))));
    }, 'quiet'),
    latest ? h('p', {
      class: 'small muted'
    }, '最近元数据发布日期区间：' + latest.day + '；全文与书目进度见下方补全任务') : null);
}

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
  const refresh = async () => {
    const data = await call('overview');
    const nav = h('nav', {
      class: 'tabs',
      'aria-label': '管理导航'
    }, ...Object.entries({
      admin: '管理概览',
      'admin/updates': '数据更新',
      'admin/sources': '数据源状态',
      'admin/reviews': '数据审核'
    }).map(([key, label]) => h('a', {
      href: '#' + key,
      class: path === key ? 'active' : ''
    }, label)));
    const children = [h('div', {
      class: 'page-heading'
    }, h('div', {}, h('h1', {}, ({
      admin: '管理概览',
      'admin/updates': '数据更新',
      'admin/sources': '数据源状态',
      'admin/reviews': '数据审核'
    })[path] || '管理员'), h('p', {}, data.service_note)), button('刷新状态', safe(refresh), 'quiet')), nav];
    if (path === 'admin') {
      children.push(h('div', {
          class: 'grid3'
        }, ...[
          ['当前论文', data.paper_count + '篇'],
          ['待审核反馈', data.pending_feedback + '条'],
          ['未完成任务', (data.jobs.filter(j => j.state !== 'complete').length + (data.enrichment?.jobs || []).filter(j => !['complete', 'completed_with_gaps'].includes(j.state)).length + (data.discovery_jobs || []).filter(j => j.state !== 'complete').length) + '个']
        ].map(([title, value]) => h('section', {
          class: 'panel'
        }, h('h3', {}, title), h('p', {
          class: 'metric'
        }, value)))),
        h('div', {
          class: 'notice'
        }, '各来源独立记录进度；完成到某天表示既定范围已处理，不代表所有论文都有摘要或全文。'),
        coveragePanel(data.enrichment?.coverage),
        ...data.plans.map(p => h('section', {
          class: 'panel'
        }, h('h3', {}, p.group_name + ' · OpenAlex'), h('p', {}, '连续发布至：' + textDay(p.completed_day)))),
        data.plans.length ? null : h('p', {}, '尚未配置更新计划，请先到“数据更新”选择方向和起始日期。'));
    } else if (path === 'admin/updates') {
      const budget = data.sources.find(s => s.name === 'OpenAlex')?.budget;
      if (budget && (budget.remaining === 0 || budget.blocked_until > Date.now() / 1000)) {
        children.push(h('div', {
            class: 'notice stack'
          }, h('strong', {}, budget.status_note),
          h('span', {}, '观测：' + stamp(budget.observed) + '；来源报告的额度重置：' + stamp(budget.reset_at) + '（北京时间）'),
          h('span', {}, '等待中的任务到时可自动重试；已暂停的任务需要你点击继续。'),
          h('a', {
            href: '#admin/sources'
          }, '查看数据源与额度详情')));
      }
      const available = Object.entries(data.groups).filter(([v]) => !data.plans.some(p => p.group_id === Number(v)))
        .sort(([a], [b]) => (a === '0' ? -2 : a === '-1' ? -1 : Number(a)) - (b === '0' ? -2 : b === '-1' ? -1 : Number(b)));
      const group = h('select', {
        'aria-label': '更新研究方向',
        disabled: !available.length
      }, ...available.map(([v, t]) => h('option', {
        value: v
      }, t)));
      const automaticSources = sourceChoices();
      const savePlan = button('保存更新计划', safe(async () => {
        await call('plan', {
          group_id: Number(group.value),
          start_day: start.value,
          sources: automaticSources.value()
        });
        await refresh();
      }));
      savePlan.disabled = !available.length;
      const start = h('input', {
        type: 'date',
        min: '2020-01-01',
        max: data.yesterday,
        value: data.yesterday,
        'aria-label': '首次采集起始日期'
      });
      children.push(h('section', {
            class: 'panel stack'
          }, h('h2', {}, '从发现到可阅读'),
          h('ol', {
              class: 'workflow-steps'
            },
            ...['OpenAlex或DBLP发现论文', '按身份关联与去重', 'Crossref登记（可选）', 'arXiv预印本', '参考文献书目', '公开正式版', 'HDFS归档与Spark检查'].map(step => h('li', {}, step))),
          h('p', {
            class: 'small muted'
          }, '后续补全来源可自行选择。每个步骤独立记录结果；原文暂缺不会阻止基本信息入库。')),
        coveragePanel(data.enrichment?.coverage),
        h('details', {
            class: 'panel',
            open: !data.plans.length
          },
          h('summary', {}, '添加研究方向更新计划'), h('section', {
              class: 'form-stack'
            },
            h('h2', {}, '配置按日更新'), h('p', {
              class: 'muted'
            }, '先按范围与日期从OpenAlex发现论文，再自动执行所选补全步骤。默认从昨日开始，不表示已经补齐2020年以来历史。'),
            h('label', {}, '收集范围', group),
            h('p', {
              class: 'small muted'
            }, '“全部计算机”匹配主要分类；“含次要主题”扩大到交叉研究。一篇论文可以有多个主题标签，仍只入库一次。覆盖依赖OpenAlex分类与来源记录，不能保证收齐所有计算机或AI论文。'),
            h('label', {}, '首次起始日期', start),
            h('details', {
                class: 'advanced-options'
              }, h('summary', {}, '调整自动补全来源（默认三项）'), automaticSources.node,
              h('p', {
                class: 'small muted'
              }, '全部取消则只更新元数据。DBLP可另建独立发现任务；Crossref可按DOI补充登记与引文。')),
            available.length ? savePlan : h('p', {}, '所有范围已有计划，请在下方使用现有计划。'))),
        ...data.plans.map(p => planCard(p, data, refresh)),
        ...discoveryPanel(data, refresh), ...enrichmentPanel(data.enrichment, refresh), h('h2', {}, '元数据更新任务'),
        ...data.jobs.map(j => h('section', {
            class: 'panel stack'
          }, h('div', {
            class: 'paper-reading-actions'
          }, h('strong', {}, '#' + j.id + ' · ' + j.start_day + '至' + j.end_day), pill(stateLabel(j.state))),
          h('p', {}, '当前日期：' + j.day + '；已读' + j.pages + '页、' + j.fetched + '条来源观测（含重新读取）；累计发布观测' + j.published + '篇'),
          h('p', {}, j.state === 'paused' ? '任务已暂停，点击继续后按当前配置检查额度。上次记录：' + (j.message || '无') : (j.message || '任务已持久保存')), j.day_total != null ? h('p', {
            class: 'small muted'
          }, '当前日期来源总数：' + j.day_total + '；预计' + Math.ceil(j.day_total / 100) + '页，以上游本次返回为准。') : null, j.next_run > 0 ? h('p', {}, (j.state === 'paused' ? '暂停前记录的等待时间（更换Key后以当前配置为准）：' : '最早可重试时间：') + stamp(j.next_run)) : null,
          h('div', {
            class: 'paper-reading-actions'
          }, button('查看记录', safe(() => taskDialog(j.id)), 'quiet'), j.state !== 'complete' ? button(j.state === 'paused' || j.state === 'failed' || j.state === 'needs_auth' ? '继续任务' : '暂停任务', safe(async () => {
            await call('control', {
              job_id: j.id,
              action: ['paused', 'failed', 'needs_auth'].includes(j.state) ? 'resume' : 'pause'
            });
            await refresh();
          }), 'quiet') : null, ['failed', 'needs_auth', 'paused'].includes(j.state) ? button('重新读取当前日期', safe(async () => {
            await call('control', {
              job_id: j.id,
              action: 'restart_day'
            });
            await refresh();
          }), 'quiet') : null))));
    } else if (path === 'admin/sources') {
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
          })[k] || k), h('dd', {}, v)))) : null)),
        enrichmentSourceStatus(data.enrichment?.source_status || data.enrichment?.sources),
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
  };
  await refresh();
  const poll = () => setTimeout(async () => {
    if (!page.isConnected || (location.hash.slice(1).split('?')[0] || 'admin') !== path) return;
    if (!dirty && !document.getElementById('dialog').open) {
      try {
        await refresh();
      } catch (e) {
        notify('状态刷新失败：' + e.message, true);
      }
    }
    poll();
  }, 10000);
  poll();
  return page;
}
