/** 更新中心只负责发起常用操作；配置、历史与底层执行步骤分开展示。 */
import {
  h,
  button,
  notify, openDialog, externalLink
} from './ui.js';
import {
  request
} from './api.js';
import {
  sourceChoices,
  sourceSummary
} from './enrichment-panel.js';
import {
  discoveryPanel
} from './discovery-panel.js';
import {
  taskCard
} from './admin-history.js';

export async function startAction(kind, refresh) {
  const result = await request('/api/admin/actions', {
    action: kind
  });
  notify(result.reused ? '已有未完成操作，请在执行记录继续。' : '操作已保存，后台将自动推进。');
  location.hash = '#admin/history';
  return result;
}
export function updateCenter(data, refresh) {
  const start = (label, kind, disabled = false) => {
    const node = button(label, async () => {
      node.disabled = true;
      try {
        await startAction(kind, refresh);
      } catch (e) {
        notify(e.message, true);
        node.disabled = false;
      }
    });
    node.disabled = disabled;
    return node;
  };
  const plans = data.plans || [];
  const active = data.active_tasks || {
    items: [],
    total: 0
  };
  return [h('div', {
      class: 'notice'
    }, data.paper_count ? '截至北京时间昨日（' + data.yesterday + '）更新。已有论文和有效文件直接复用，来源缺失、额度等待分别记录。' : '首次使用请先选择范围和年份建立论文库；资料补全和每日更新可分别设置。'),
    h('p',{},h('a',{href:'#admin/data'},'管理已抓取数据、原文与回收站 →')),
    establishPanel(data, refresh),
    h('div', {
        class: 'update-actions'
      },
      h('section', {
          class: 'panel update-action stack'
        }, h('span', {
          class: 'eyebrow'
        }, '日常更新'), h('h2', {}, '更新最新论文'),
        h('p', {}, '按保存的研究范围更新论文，接着补充允许获取的资料。无需逐个来源启动。'),
        plans.length ? h('div', {
          class: 'scope-summary'
        }, ...plans.map(plan => h('p', {
          class: 'small'
        }, plan.group_name + ' · 已连续发布至' + (plan.completed_day || '尚未完成') + '；后续' + sourceSummary(plan.sources)))) : null,
        !plans.length ? h('p', {}, '请先在上方建立论文库，历史入库完成后再每日更新。') : null,
        start('更新最新论文', 'update', !plans.length), h('a', {
          href: '#admin/sources'
        }, '管理研究范围与自动更新')),
      h('section', {
          class: 'panel update-action stack'
        }, h('span', {
          class: 'eyebrow'
        }, '完善资料'), h('h2', {}, '补齐缺失资料'),
        h('p', {}, '检查当前论文库，自动分批补摘要、引用书目和公开原文。只执行尚需处理的步骤。'),
        h('p', {
          class: 'small muted'
        }, '已入库' + data.paper_count + '篇；结果有效则复用，来源暂无内容则按缓存期限重查。'),
        h('p', {
          class: 'small'
        }, '使用：' + sourceSummary(data.preferences)), start('补齐缺失资料', 'enrich', !data.paper_count),
        h('a', {
          href: '#admin/sources'
        }, '调整默认补全来源'))),
    h('section', {
        class: 'panel stack'
      }, h('div', {
        class: 'section-heading'
      }, h('h2', {}, '进行中的操作'), h('a', {
        href: '#admin/history'
      }, '全部执行记录 →')),
      ...active.items.map(task => taskCard(task, refresh)),
      (data.jobs || []).some(job=>job.fetched>job.published) ? button('检查已抓取数据（最多80条）',()=>inspectCachedQuality(data.jobs.find(job=>job.fetched>job.published).id),'quiet') : null, !active.items.length ? h('p', {
        class: 'muted'
      }, '当前没有未完成操作。可在上方一键启动。') : null,
      active.total > active.items.length ? h('p', {}, '另有' + (active.total - active.items.length) + '次未完成操作，请到执行记录查看。') : null),
    h('details', {
      class: 'panel'
    }, h('summary', {}, '扩充工具：历史补录与DBLP专题收录'), h('div', {
        class: 'stack tool-stack'
      },
      backfillPanel(data, refresh), discoveryPanel(data, refresh)[0]))
  ];
}

function backfillPanel(data, refresh) {
  const plans = data.plans || [];
  const plan = h('select', {
    'aria-label': '历史补录范围'
  }, ...plans.map(p => h('option', {
    value: p.id
  }, p.group_name)));
  const start = h('input', {
    type: 'date',
    min: '2020-01-01',
    max: data.yesterday,
    value: '2020-01-01',
    'aria-label': '历史开始日期'
  });
  const end = h('input', {
    type: 'date',
    min: '2020-01-01',
    max: data.yesterday,
    value: data.yesterday,
    'aria-label': '历史结束日期'
  });
  const submit = h('button', {
    type: 'submit',
    disabled: !plans.length
  }, '补录所选历史');
  return h('form', {
      class: 'form-stack',
      onSubmit: async e => {
        e.preventDefault();
        submit.disabled = true;
        try {
          const result = await request('/api/admin/backfill', {
            plan_id: Number(plan.value),
            start: start.value,
            end: end.value
          });
          notify(result.reused ? '此范围已有未完成任务，请查看原任务。' : '历史补录已保存；已有论文复用。');
          location.hash = '#admin/history';
        } catch (error) {
          notify(error.message, true);
          submit.disabled = false;
        }
      }
    }, h('h3', {}, '补录历史论文'),
    h('p', {
      class: 'small muted'
    }, '补充指定范围，不修改原计划首次起点。日期可追溯至2020年，不能据此宣称已覆盖其他年份。'),
    h('label', {}, '研究范围', plan), h('label', {}, '开始日期', start), h('label', {}, '结束日期', end), submit);
}
export function planSettings(data, refresh) {
  const sources = sourceChoices(data.preferences);
  const safe = fn => async () => {
    try {
      await fn();
      await refresh();
      notify('配置已保存，仅影响以后创建的任务。');
    } catch (e) {
      notify(e.message, true);
    }
  };
  return [h('section', {
        class: 'panel stack'
      }, h('h2', {}, '默认补全来源'), h('p', {}, '用于一键补齐资料。已经创建的任务保持原来源选择。'), sources.node,
      button('保存默认补全来源', safe(() => request('/api/admin/preferences', {
        sources: sources.value()
      })))),
    h('h2', {}, '研究范围与按日更新'), ...data.plans.map(plan => {
      const choices = sourceChoices(plan.sources);
      return h('section', {
          class: 'panel stack'
        }, h('h3', {}, plan.group_name),
        h('p', {}, '历史起点：' + plan.start_day + '；已连续发布至：' + (plan.completed_day || '尚未完成') + '。回查最近' + plan.lookback + '天。'),
        h('p', {}, '每日自动更新：' + (plan.schedule_enabled ? '已开启，服务运行时执行' : '未开启')),
        button(plan.schedule_enabled ? '关闭每日更新' : '开启每日更新', safe(() => request('/api/admin/schedule', {
          plan_id: plan.id,
          enabled: !plan.schedule_enabled
        })), 'quiet'),
        h('details', {}, h('summary', {}, '调整此范围的后续补全'), choices.node, button('保存此范围来源', safe(() => request('/api/admin/plan-sources', {
          plan_id: plan.id,
          sources: choices.value()
        })), 'quiet')));
    }), h('p', {}, h('a', {href:'#admin/updates'}, '到更新中心建立新的论文范围 →'))
  ];
}

/** 首次入口独立于已有计划。填写本身不启动采集，只有提交后才持久排队。 */
export function establishPanel(data, refresh) {
  const group = h('select', {'aria-label':'建库研究范围'},
    ...Object.entries(data.groups || {}).map(([id,name]) => h('option', {value:id, selected:Number(id)===-1}, name)));
  const year = h('select', {'aria-label':'起始年份'},
    ...Array.from({length:Number(data.yesterday.slice(0,4))-2019}, (_,i)=>h('option',{value:2020+i,selected:i===0},String(2020+i)+'年')));
  const automatic = h('input',{type:'checkbox',checked:true,'aria-label':'历史入库完成后每日更新'});
  const materials = sourceChoices([]);
  const submit = h('button',{type:'submit'},'开始建立论文库');
  const form = h('form', {class:'form-stack',onSubmit:async event=>{
    event.preventDefault(); submit.disabled=true;
    try {
      const result=await request('/api/admin/establish', {group_id:Number(group.value),start_year:Number(year.value),sources:materials.value(),automatic:automatic.checked});
      notify(result.reused?'已有相同建库计划，已打开执行记录。':'建库计划已保存，后台将分区采集并自动继续。');
      location.hash='#admin/history';
    } catch(error) { notify(error.message,true); submit.disabled=false; }
  }}, h('p',{},'从所选年份1月1日开始，收录至北京时间昨日（'+data.yesterday+'）。无需预先入库，也无需每批手动点击。'),
  h('div',{class:'setup-fields'},h('label',{},'研究范围',group),h('label',{},'起始年份',year)),
  h('p',{class:'small muted'},'元数据来源：OpenAlex。默认“计算机相关”包含次要主题；也可选全部计算机主要分类或任一子领域。收录范围以来源分类为准。'),
  h('p',{class:'small'},'优先收录期刊、会议论文、综述与预印本。整书等非目标类型过滤；无法确认的章节或身份信息留待核实。来源日期独立标记可信程度。'),
  h('details',{},h('summary',{},'选择后续补全资料（可选）'),materials.node,h('p',{class:'small muted'},'可取消全部补全，先建立论文目录。全文下载耗时和磁盘占用较大；无公开文件会记录原因，后续可一键补齐。DBLP专题收录为另外的扩充入口。')),
  h('label',{class:'checkbox-line'},automatic,'历史入库完成后每日更新（本地服务运行时执行）'),
  h('p',{class:'small muted'},'按月分区，数据多时自动缩小区间；暂停、重启或额度恢复后从检查点继续。重复提交相同范围会复用原计划。'), submit);
  const plans = data.plans || [];
  const coverage = plans.map(plan=>h('article',{class:'task-item stack'},h('h3',{},plan.group_name),
    h('p',{class:'small muted'},plan.screening_policy==='papers-v1'?'每批最多10页、1000条，完成一批即可检索；整段日期完成后才推进连续进度。来源只给年份的论文可能集中在01-01，不代表当天发表。入库前检查论文类型、身份与日期质量。':'旧计划，质量规则尚未升级。'),
    h('p',{},plan.start_day+'至'+(plan.baseline_end || data.yesterday)+' · '+(plan.baseline_ready?'历史元数据已入库':'历史元数据尚未完成')),
    h('p',{class:'small'},'连续入库至：'+(plan.completed_day || '尚未发布')+'；每日更新：'+(plan.schedule_enabled?'已开启':'未开启')),
    plan.history_checked_at?h('p',{class:'small muted'},'历史轮查最近完成：'+new Date(plan.history_checked_at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})+'；下次从'+plan.history_day+'继续'):null));
  return h('section',{class:'panel stack library-setup'},h('span',{class:'eyebrow'},'第一步 · 建立数据基础'),h('h2',{},'从指定年份建立论文库'),
    !plans.length?form:h('div',{class:'stack'},...coverage,h('details',{},h('summary',{},'添加新的收录范围'),form)),
    h('p',{class:'small muted'},'每日更新会回查近期7天；旧论文的迟到收录及修订每周轮查一个历史月份。免费接口不能保证所有历史修订次日可见，全文完整度单独统计。'));
}

/** 本地缓存的小样本检查不恢复任务、不访问第三方、不写入论文库。 */
export async function inspectCachedQuality(jobId) {
  try {
    const data=await request('/api/admin/screening-audit?job='+encodeURIComponent(jobId)+'&limit=80');
    const names={accept:'通过收录门槛',exclude:'过滤',review:'待核实'};
    openDialog('小样本质量检查',h('div',{class:'stack'},
      h('p',{},'按文献类型分层检查'+data.sample_size+'条已有缓存；不代表全库准确率。没有继续抓取或入库。'),
      h('p',{},'通过'+(data.decisions.accept||0)+'条 · 过滤'+(data.decisions.exclude||0)+'条 · 待核实'+(data.decisions.review||0)+'条'),
      h('div',{class:'screening-results'},...data.items.map(item=>h('details',{},h('summary',{},names[item.decision]+'：'+(item.title||'缺少题名')),
        h('p',{},item.reason_text||'通过基础元数据检查，尚不能据此证明内容质量。'),
        h('p',{class:'small muted'},'来源类型：'+(item.document_type||'未知')+'；发表时间：'+(item.date_projection?.display_date||String(item.source_publication_date||'未知').slice(0,4))+'；'+(item.date_precision==='year'?'仅有年份精度。':'按来源可用精度展示。')),
        externalLink('查看来源记录',item.source_id))))));
  } catch(error) {notify(error.message,true);}
}
