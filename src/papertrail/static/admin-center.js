/** 更新中心只负责发起常用操作；配置、历史与底层执行步骤分开展示。 */
import {
  h,
  button,
  notify, openDialog, externalLink, adminTable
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
  taskTable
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
  const active = data.active_tasks || {items:[],total:0};
  const cached = (data.jobs || []).find(job => job.fetched > job.published);
  const operation = (title, note, trigger, link) => h('div',{class:'admin-line-item'},
    h('div',{},h('h3',{},title),h('p',{class:'admin-secondary'},note)),
    h('div',{class:'admin-inline-actions'},trigger,h('a',{href:'#admin/sources'},link)));
  return [
    establishPanel(data,refresh),
    h('section',{class:'admin-card'},h('header',{class:'admin-card-header'},h('h2',{},'日常更新与补全'),
      h('a',{href:'#admin/data'},'论文与文件管理')),
      operation('更新最新论文',plans.length?'按 '+plans.length+' 个收录范围更新至 '+data.yesterday+'（北京时间）。':'建立收录范围后即可更新。',
        start('更新最新论文','update',!plans.length),'自动更新设置'),
      operation('补齐缺失资料','按默认来源补齐 '+data.paper_count+' 篇论文的缺项 · '+sourceSummary(data.preferences),
        start('补齐缺失资料','enrich',!data.paper_count),'默认来源设置')),
    h('section',{class:'admin-card'},h('header',{class:'admin-card-header'},h('h2',{},'未完成任务'),
      h('div',{class:'admin-inline-actions'},cached?button('检查已抓取数据（最多80条）',()=>inspectCachedQuality(cached.id),'quiet'):null,
        h('a',{href:'#admin/history'},'全部执行记录'+(active.total?' · '+active.total+' 项':'')))),
      taskTable(active.items,refresh,'当前没有未完成的更新或补全任务。')),
    h('details',{class:'admin-card'},h('summary',{},'扩充工具：历史补录与DBLP专题收录'),
      h('div',{class:'admin-split admin-extra-tools'},backfillPanel(data,refresh),discoveryPanel(data,refresh)[0])),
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
    }, '补录从2020年起的指定区间，原计划起点保留。'),
    h('div',{class:'admin-fields'},h('label', {},'研究范围',plan),h('label', {},'开始日期',start),h('label', {},'结束日期',end)),submit);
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
  return [
    h('section',{class:'admin-card'},
      h('header',{class:'admin-card-header'},h('h2',{},'研究范围与按日更新'),h('a',{href:'#admin/updates'},'建立新的论文范围')),
      adminTable('研究范围设置',[['研究范围'],['每日更新','status'],['操作','action']],
        data.plans.map(plan=>{
          const choices=sourceChoices(plan.sources);
          return [
            [h('strong',{},plan.group_name),h('p',{class:'admin-secondary'},'历史起点 '+plan.start_day+' · 连续发布至 '+(plan.completed_day||'尚未完成')+' · 回查 '+plan.lookback+' 天'),
              h('details',{class:'admin-disclosure'},h('summary',{},'调整此范围的后续补全'),choices.node,
                button('保存此范围来源',safe(()=>request('/api/admin/plan-sources',{plan_id:plan.id,sources:choices.value()})),'quiet'))],
            plan.schedule_enabled?'已开启':'未开启',
            button(plan.schedule_enabled?'关闭每日更新':'开启每日更新',safe(()=>request('/api/admin/schedule',{plan_id:plan.id,enabled:!plan.schedule_enabled})),'quiet'),
          ];
        }), '尚未配置研究范围。')),
    h('section',{class:'admin-card'},h('h2',{},'默认补全来源'),
      h('p',{class:'admin-secondary'},'用于之后发起的一键补齐任务。'),sources.node,
      h('div',{class:'admin-inline-actions'},button('保存默认补全来源',safe(()=>request('/api/admin/preferences',{sources:sources.value()}))))),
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
  }},h('p',{class:'admin-secondary'},'从所选年份1月1日收录至 '+data.yesterday+'（北京时间，OpenAlex）。'),
    h('div',{class:'admin-fields'},h('label',{},'研究范围',group),h('label',{},'起始年份',year)),
    h('div',{class:'admin-line-item'},h('label',{class:'checkbox-line'},automatic,'历史入库完成后每日更新（本地服务运行时执行）'),submit),
    h('details',{class:'admin-disclosure'},h('summary',{},'选择后续补全资料（可选）'),materials.node,
      h('p',{class:'admin-secondary'},'保留空选项可先建立论文目录。全文下载占用磁盘。公开文件缺项可稍后补齐。')),
    h('details',{class:'admin-disclosure'},h('summary',{},'收录范围、分类与断点说明'),
      h('p',{},'默认“计算机相关”包含次要主题。优先收录期刊、会议论文、综述与预印本。过滤整书等类型，隔离身份冲突，记录日期精度。'),
      h('p',{},'按月分区，数据较多时自动缩小区间。暂停、重启或恢复额度后从检查点继续。相同范围复用原计划。每日回查近期7天，旧论文每周轮查一个历史月份。')));
  const plans = data.plans || [];
  const coverage = adminTable('收录计划',[['方向与范围'],['每日更新','status'],['连续发布至','time']],plans.map(plan=>[
    [h('strong',{},plan.group_name),
      h('p',{class:'admin-secondary'},plan.start_day+' 至 '+(plan.baseline_end || data.yesterday)+' · '+(plan.baseline_ready?'历史元数据已入库':'历史元数据尚未完成')),
      h('p',{class:'admin-secondary admin-narrow'},'连续发布至 '+(plan.completed_day||'尚未发布')),
      h('details',{class:'admin-disclosure'},h('summary',{},'质量规则与轮查'),
        h('p',{},plan.screening_policy==='papers-v1'?'每批最多10页、1000条，单批发布即进入检索。整个区间通过核对后才推进连续进度。来源仅有年份的论文不能按元旦日期统计。':'旧计划，质量规则尚未升级。'),
        plan.history_checked_at?h('p',{},'历史轮查最近完成 '+new Date(plan.history_checked_at*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})+' · 下次从 '+plan.history_day+' 继续'):null)],
    plan.schedule_enabled?'已开启':'未开启',plan.completed_day||'尚未发布',
  ]));
  return h('section',{class:'admin-card library-setup'},h('h2',{},'从指定年份建立论文库'),
    plans.length?[coverage,h('details',{class:'admin-disclosure'},h('summary',{},'添加新的收录范围'),form)]:form);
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
