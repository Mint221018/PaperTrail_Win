import {deleteTaskDialog} from './data-management.js';
/** 统一执行记录：只呈现真实接口结果，父任务的全部来源步骤可展开。 */
import {
  h,
  button,
  pill,
  notify,
  openDialog,
  adminTable
} from './ui.js';
import {
  request
} from './api.js';
import {
  enrichmentDialog
} from './enrichment-panel.js';
export const taskState = state => ({
  queued: '排队中',
  working: '执行中',
  fetching: '采集中',
  processing: '核验与归档中',
  waiting_quota: '等待额度恢复',
  waiting_source: '等待来源恢复',
  needs_auth: '需要配置Key',
  paused: '已暂停',
  failed: '执行失败',
  complete: '已完成',
  cancelled: '已取消',
  completed_with_gaps: '已完成，仍有缺项'
} [state] || state);
export const taskTime = value => value ? new Date(value * 1000).toLocaleString('zh-CN', {
  timeZone: 'Asia/Shanghai',
  hour12: false
}) : '尚无记录';
const taskCode = key => {
  const [kind, id] = key.split(':');
  return ({
    run: '操作',
    sync: '更新',
    enrichment: '补全',
    discovery: '收录'
  } [kind] || '任务') + '#' + id;
};
const labels = {
  pause: '暂停',
  resume: '继续',
  retry_failed: '仅重试失败项'
};
export function resultText(task) {
  const c = task.counts || {};
  const parts = [];
  if (c.added === null) parts.push('新增数量未单独留存');
  else if (c.added) parts.push('新增' + c.added + '篇');
  if (c.published_batches) parts.push('已发布'+c.published_batches+'批');
  if (c.reused_tasks) parts.push('复用已有任务' + c.reused_tasks + '个');
  if (c.observed) parts.push('来源重新观测' + c.observed + '条');
  if (c.arxiv_files || c.published_files) parts.push('取得文件' + ((c.arxiv_files || 0) + (c.published_files || 0)) + '份');
  if (c.reused) parts.push('复用' + c.reused + '项');
  if (c.missing) parts.push('缺项' + c.missing + '项');
  if (c.filtered) parts.push('过滤非目标记录'+c.filtered+'条');
  if (c.needs_verification) parts.push('待核实'+c.needs_verification+'条');
  if (c.identity_conflicts) parts.push('身份冲突'+c.identity_conflicts+'条，已隔离待核对');
  if (c.quarantined) parts.push('核心信息有误，隔离'+c.quarantined+'条');
  if (c.failed) parts.push('失败' + c.failed + '项');
  if (!parts.length && c.processed) parts.push('已处理' + c.processed + '项');
  return parts.join(' · ') || (['complete', 'completed_with_gaps'].includes(task.state) ? '未新增论文或文件；有效结果已复用' : '尚无处理结果');
}
async function action(task, name, refresh, detail = false) {
  try {
    await request('/api/admin/history-control', {
      key: task.key,
      action: name
    });
    await refresh();
    if (detail) await taskDialog(task.key, refresh);
    notify('任务状态已保存；继续操作仍遵守来源限流。');
  } catch (e) {
    notify(e.message, true);
  }
}
export function taskControls(task, refresh, detail = false) {
  return (task.controls || []).map(name => button(labels[name], () => action(task, name, refresh, detail), 'quiet'));
}
export async function taskDialog(key, refresh) {
  try {
    const data = await request('/api/admin/history-detail?key=' + encodeURIComponent(key));
    const task = data.task;
    openDialog(task.name + ' · ' + taskCode(task.key), h('div', {
        class: 'stack'
      }, pill(taskState(task.state)),
      h('p', {}, task.scope), task.progress ? h('p',{},task.progress) : null, h('p', {
        class: 'small muted'
      }, '创建：' + taskTime(task.created) + '；最近更新：' + taskTime(task.updated)), h('p', {}, resultText(task)), h('p', {}, task.message),
      task.next_run ? h('p', {
        class: 'notice'
      }, '最早继续：' + taskTime(task.next_run) + '。服务运行时到期自动尝试；人工暂停需点击继续。') : null,
      h('div', {
        class: 'paper-reading-actions'
      }, ...taskControls(task, refresh, true)),
      h('h3', {}, '执行步骤'), ...(data.steps || []).map(step => h('article', {
          class: 'task-item stack'
        },
        h('strong', {}, step.name + ' · ' + taskCode(step.key)), pill(taskState(step.state)), h('p', {}, step.scope), h('p', {}, resultText(step)),
        h('p', {}, step.message || '步骤状态已保存'), step.next_run ? h('p', {}, '最早继续：' + taskTime(step.next_run)) : null,
        step.key.startsWith('enrichment:') ? button('查看逐篇结果', () => enrichmentDialog(Number(step.key.split(':')[1])), 'quiet') : null,
        step.key.startsWith('sync:') && ['failed', 'paused', 'needs_auth'].includes(step.state) ? button('重新读取当前区间', async () => {
          try {
            await request('/api/admin/control', {
              job_id: Number(step.key.split(':')[1]),
              action: 'restart_day'
            });
            await refresh();
            await taskDialog(key, refresh);
          } catch (e) {
            notify(e.message, true);
          }
        }, 'quiet') : null,
        step.batch_total?button('查看全部批次（共'+step.batch_total+'批）',()=>batchDialog(Number(step.key.split(':')[1])),'quiet'):null,
        h('details', {}, h('summary', {}, '执行日志与存储位置'), h('p', {}, '来源：' + step.sources.join('、')),
          ...(step.batches || []).map(batch=>h('p',{class:'storage-path'},batch.result ? '批次#'+batch.id+' · '+batch.record_count+'条输入；新增'+(batch.result.added||0)+'篇；本地：'+batch.result.local_raw+'；HDFS：'+batch.result.batch : batch.state==='prepared' ? '批次#'+batch.id+'待确认，可恢复；'+batch.record_count+'条输入' : '本地：'+(batch.local_raw||'见逐批记录')+'；HDFS：'+batch.batch)),
          step.batch_total>100?h('p',{class:'small muted'},'此处展示最近100批；全部批次保留在数据库。'):null,
          step.archive_path ? h('p', {
            class: 'storage-path'
          }, step.archive_path) : null,
          ...(step.events || []).map(event => h('p', {
            class: 'small'
          }, taskTime(event.created) + ' · ' + event.event)),
          (step.events || []).length >= 100 ? h('p', {
            class: 'small muted'
          }, '展示最近100条日志；完整历史保留在数据库。') : null)
      )),
      !(data.steps || []).length ? h('p', {}, '尚未安排子步骤；后台会自动分批推进。') : null,
      h('details', {}, h('summary', {}, '查看本次固定参数'), h('pre', {
        class: 'storage-path'
      }, JSON.stringify(data.parameters, null, 2)))
    ));
  } catch (e) {
    notify(e.message, true);
  }
}
export function taskTable(tasks, refresh, empty) {
  return adminTable('执行任务', [['任务'],['状态','status'],['最近更新','time'],['操作','action']],
    tasks.map(task => [
      [h('strong',{},task.name+' · '+taskCode(task.key)),
        task.scope?h('p',{class:'admin-secondary'},task.scope):null,
        task.progress?h('p',{class:'admin-secondary admin-row-summary'},task.progress):null,
        h('p',{class:'admin-secondary'},resultText(task)),
        h('p',{class:'admin-secondary admin-narrow'},taskTime(task.updated))],
      [pill(taskState(task.state)),
        task.next_run?h('p',{class:'admin-secondary'},'最早继续 '+taskTime(task.next_run)):null],
      taskTime(task.updated),
      h('div',{class:'admin-inline-actions'},
        button('查看结果',()=>taskDialog(task.key,refresh),'quiet'),
        taskControls(task,refresh),button('删除任务',()=>deleteTaskDialog(task.key,refresh),'quiet destructive')),
    ]), empty);
}
/** 筛选值由外层保存，轮询不会把选定日期、状态或页码重置。 */
export async function historyPage(filters, refresh) {
  const query = new URLSearchParams({
    ...filters,
    limit: '15'
  });
  const data = await request('/api/admin/history?' + query);
  Object.defineProperty(filters,'has_running',{value:Boolean(data.has_running),configurable:true,writable:true,enumerable:false});
  const select = (name, values) => h('select', {
    'aria-label': ({
      kind: '任务类型',
      state: '任务状态',
      source: '来源或步骤'
    })[name]
  }, ...values.map(([value, label]) => h('option', {
    value,
    selected: (filters[name] || '') === value
  }, label)));
  const kind = select('kind', [
    ['', '所有类型'],
    ['bootstrap', '建立论文库'],
    ['update', '一键更新'],
    ['history', '历史补录'],
    ['recheck', '历史轮查'],
    ['enrich', '一键补齐'],
    ['sync', '元数据更新'],
    ['enrichment', '独立资料补全'],
    ['discovery', 'DBLP专题收录']
  ]);
  const state = select('state', [
    ['', '所有状态'],
    ['active', '未完成'],
    ['complete', '已完成'],
    ['completed_with_gaps', '有缺项'],
    ['cancelled', '已取消'],
    ['paused', '已暂停'],
    ['failed', '执行失败'],
    ['waiting_quota', '等待额度'],
    ['waiting_source', '等待来源'],
    ['needs_auth', '需要Key']
  ]);
  const source = select('source', [
    ['', '所有来源/步骤'],
    ['OpenAlex', 'OpenAlex'],
    ['DBLP', 'DBLP'],
    ['crossref', 'Crossref'],
    ['arxiv', 'arXiv'],
    ['references', '参考文献书目'],
    ['published', '公开正式版']
  ]);
  const start = h('input', {
    type: 'date',
    'aria-label': '执行开始日期',
    value: filters.start || ''
  });
  const end = h('input', {
    type: 'date',
    'aria-label': '执行结束日期',
    value: filters.end || ''
  });
  const previous = button('上一页', async () => {
    filters.offset = Math.max(0, data.offset - data.limit);
    await refresh();
  }, 'quiet');
  previous.disabled = data.offset === 0;
  const next = button('下一页', async () => {
    filters.offset = data.offset + data.limit;
    await refresh();
  }, 'quiet');
  next.disabled = data.offset + data.limit >= data.total;
  return [h('section',{class:'admin-card'},h('form', {
        class: 'admin-fields admin-history-fields',
        onSubmit: async e => {
          e.preventDefault();
          Object.assign(filters, {
            kind: kind.value,
            state: state.value,
            source: source.value,
            start: start.value,
            end: end.value,
            offset: 0
          });
          await refresh();
        }
      },
      h('label', {}, '任务类型', kind), h('label', {}, '任务状态', state),
      h('label', {class: 'admin-history-source'}, '来源或步骤', source),
      h('label', {}, '开始日期', start), h('label', {}, '结束日期', end), h('button', {
        type: 'submit'
      }, '筛选'))),
    h('section',{class:'admin-card'},
      h('header',{class:'admin-card-header'},h('h2',{},'任务记录'),h('span',{class:'admin-secondary'},'共'+data.total+'次操作')),
      taskTable(data.items,refresh,'当前筛选下没有执行记录。'),
      h('div',{class:'admin-pager'},previous,h('span',{},'第'+(Math.floor(data.offset / data.limit) + 1)+'页'),next))
  ];
}

/** 每页只取25批的摘要；日期完成标记与单批成功分别展示。 */
export async function batchDialog(jobId,offset=0) {
  try {
    const data=await request('/api/admin/sync-batches?job='+encodeURIComponent(jobId)+'&offset='+offset+'&limit=25');
    openDialog('逐批发布记录',h('div',{class:'stack'},
      h('p',{},'共'+data.total+'批；当前显示'+(data.total?offset+1:0)+'至'+Math.min(offset+data.items.length,data.total)+'批。单批入库不表示整段日期已抓取完整。'),
      ...data.items.map(item=>h('article',{class:'task-item stack'},h('strong',{},'批次#'+item.id+' · '+item.day),
        h('p',{},item.record_count+'条输入 · '+item.page_count+'页 · '+(item.state==='published'?'已发布':'待确认，可恢复')),
        item.result?h('p',{},resultText({state:'complete',counts:{...item.result,observed:item.result.updated,filtered:item.result.screening?.exclude,needs_verification:Math.max(0,(item.result.screening?.review||0)-(item.result.identity_conflicts||0)),quarantined:Math.max(0,(item.result.quarantined||0)-(item.result.screening?.exclude||0)-Math.max(item.result.screening?.review||0,item.result.identity_conflicts||0))}})):null,
        item.result?.identity_reviews?.length ? h('details',{},h('summary',{},'查看身份冲突（'+item.result.identity_reviews.length+'条）'),
          ...item.result.identity_reviews.map(review=>h('article',{class:'task-item stack'},
            h('strong',{},review.incoming_title),h('p',{},'来源标识：'+review.source_id),
            h('p',{},'DOI：'+(review.incoming_doi||'未提供')),h('p',{},review.reason),
            ...(review.existing_papers||[]).map(paper=>h('p',{},'库中记录：'+paper.title+'；来源标识：'+paper.source_record_id)),
            h('p',{class:'small muted'},'该条未自动合并，也未进入后续补全；原始依据保存在本批次。')))) : null,
        item.result?h('p',{class:'storage-path'},'本地：'+item.result.local_raw+'；HDFS：'+item.result.batch):null)),
      h('div',{class:'paper-reading-actions'},offset>0?button('上一页',()=>batchDialog(jobId,Math.max(0,offset-25)),'quiet'):null,
      offset+data.items.length<data.total?button('下一页',()=>batchDialog(jobId,offset+25),'quiet'):null)));
  } catch(error) {notify(error.message,true);}
}
