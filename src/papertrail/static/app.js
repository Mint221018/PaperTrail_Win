import {adminPage} from './admin.js';
import {accountPage, updateAccountNavigation} from './account.js';
import {request} from './api.js';
import {showPaperDialog} from './paper-detail.js';
/**
 * 原型应用编排层：路由和页面组合。
 * 真实数据通过api模块读写，演示领域操作只通过prototype-model及浏览器仓储。
 */
import {api} from './api.js';
import {buildBibliography} from './bibliography-export.js';
import {paperBadges, topicLabel} from './search-presentation.js';
import {h, pill, button, externalLink, openDialog, notify} from './ui.js';
import {DEMO_PAPERS, compareItems, scanDemo, applyDemoUpdates, commitDemo, restoreDemo} from './prototype-model.js';
import {readDemo, writeDemo, collectionNotes, writeCollectionNotes} from './prototype-storage.js';

const app = document.getElementById('app');
const state = {collections: [], report: {}, papers: [], selected: new Set(), targetId: '', selectionScope: ''};
let renderSequence = 0;

// 主题只用于原型布局；没有热度分数，不把手工主题冒充当期算法结果。
const topics = [
  {id: 'rag', title: '检索增强生成', query: 'retrieval', kind: '热点方向', tag: '知识与生成',
   question: '如何让生成结果有更可靠、可追溯的文献依据？', note: '从检索质量、证据组织和结果评价探索研究问题。'},
  {id: 'multimodal', title: '多模态学习', query: 'multimodal', kind: '前沿线索', tag: '跨模态理解',
   question: '怎样结合不同模态的信息，并解释各自的作用？', note: '从模态对齐、信息互补和评价条件探索研究问题。'},
  {id: 'interpretable', title: '可解释机器学习', query: 'interpretable', kind: '热点方向', tag: '模型理解',
   question: '如何让模型的预测依据更容易被研究者理解？', note: '从解释方法、评价方式和应用限制三个角度整理文献。'},
];
const routeTo = route => { location.hash = route; };
const sectionTitle = (title, subtitle) => h('div', {class: 'section-heading'}, h('h2', {}, title), h('p', {class: 'muted'}, subtitle));
const notice = (text, real = false) => h('div', {class: 'notice' + (real ? ' real' : '')}, text);
const empty = (title, text, action) => h('div', {class: 'empty'}, h('h3', {}, title), h('p', {}, text), action);
const guarded = task => async () => { try { await task(); } catch (error) { notify(error.message, true); } };
const pageHeading = (title, description, action) => h('div', {class: 'page-heading'},
  h('div', {}, h('h1', {}, title), h('p', {}, description)), action);

async function refreshCollections() {
  state.collections = (await api.collections()).items;
  if (!state.collections.some(c => String(c.id) === String(state.targetId))) {
    state.targetId = String(state.collections[0]?.id || '');
  }
}
function updateDemo(change) {
  const next = change(readDemo());
  // 先保存再重绘；浏览器禁止存储时明确报错，不能伪装成功。
  writeDemo(next);
  return next;
}
function createCollection(topic = null) {
  const name = h('input', {name: 'name', maxlength: 100, required: true, value: topic?.title || '', placeholder: '例如：可解释机器学习文献整理'});
  const question = h('textarea', {name: 'question', rows: 3, placeholder: '你想研究或解决什么问题？'}, topic?.question || '');
  const scope = h('input', {name: 'scope', value: '人工智能与机器学习，2020年至今'});
  const submit = h('button', {type: 'submit'}, '创建并进入论文集');
  const form = h('form', {class: 'form-stack', onSubmit: async event => {
    event.preventDefault(); submit.disabled = true;
    try {
      const result = await api.createCollection(name.value.trim());
      let metadataSaved = true;
      try { writeCollectionNotes(result.id, {question: question.value.trim(), scope: scope.value.trim(),
        origin: topic ? '演示方向，由用户选择' : '用户填写'}); }
      catch { metadataSaved = false; }
      await refreshCollections();
      state.targetId = String(result.id);
      document.getElementById('dialog').close();
      routeTo('collection/' + result.id);
      notify(metadataSaved ? '论文集已创建。可以继续检索并加入论文。' : '论文集已创建，浏览器未能保存研究问题和范围。');
    } catch (error) { notify(error.message, true); }
    finally { submit.disabled = false; }
  }},
  notice('论文集名称与成员真实保存在本机；研究问题和范围暂存在此浏览器。'),
  topic ? pill('方向内容为演示，尚非算法推荐结论', 'demo') : null,
  h('label', {}, '论文集名称', name), h('label', {}, '研究问题', question),
  h('label', {}, '范围条件', scope), h('div', {class: 'dialog-actions'}, submit));
  openDialog('建立你的研究论文集', form);
}
const paperDialog = showPaperDialog;
/** 分开解释来源分类、时间性分析与场所目录，避免混成论文的永久质量属性。 */
function signalDialog(paper) {
  const ccf = paper.signals?.ccf || {};
  openDialog('分类与标签依据', h('div', {class: 'stack'}, h('h3', {}, paper.title),
    ...paperBadges(paper).map(b => h('section', {}, pill(b.text, b.kind), h('p', {class: 'small muted'}, b.reason))),
    h('p', {class: 'small muted'}, 'CCF目录版本：' + (ccf.edition || '未加载') + '；当前为场所匹配，单篇论文收录资格未核验。'),
    ccf.source_url ? externalLink('查看CCF目录说明', ccf.source_url) : null));
}
function labelPreview() {
  openDialog('论文标签样式预览', h('div', {class: 'stack'}, pill('纯界面示例，不对应真实论文', 'demo'),
    h('h3', {}, '示例论文：一个待调查的研究问题'),
    h('div', {class: 'paper-badges'}, pill('研究主题', 'category'), pill('热点论文 · 示例', 'hot'),
      pill('高引用 · 示例', 'citation'), pill('CCF A类 · 示例', 'ccf')),
    h('p', {}, '热点：在指定领域与近期窗口内满足热度规则。高引用：在明确的可比范围内达到引用阈值。两项可同时出现，也可分别出现。'),
    h('p', {}, '正式标签需展示数据来源、截止时间、比较范围、判断依据和分析批次。CCF标签附目录版本，不能代替单篇论文评价。')));
}
function paperRow(paper, selectable = false) {
  const checkbox = selectable ? h('input', {type: 'checkbox', 'aria-label': '选择论文：' + paper.title,
    checked: state.selected.has(paper.paper_id), onChange: event => {
      if (event.target.checked) state.selected.add(paper.paper_id); else state.selected.delete(paper.paper_id);
      const counter = document.getElementById('selection-count');
      if (counter) counter.textContent = '已选择' + state.selected.size + '篇';
    }}) : null;
  return h('article', {class: 'paper-row'}, checkbox, h('div', {class: 'paper-content'},
    h('h3', {}, paper.title), h('div', {class: 'paper-badges'}, ...paperBadges(paper).map(b => h('span', {class: 'pill ' + b.kind, title: b.reason}, b.text))),
    h('div', {class: 'meta'}, paper.year + ' · ' + (paper.venue || '发表场所待补充')),
    h('p', {class: 'excerpt'}, paper.abstract || '摘要暂缺，可以查看来源信息。'),
    h('div', {class: 'paper-links'}, button('查看详情', () => paperDialog(paper), 'quiet'),
      button('标签依据', () => signalDialog(paper), 'quiet'),
      externalLink('来源', paper.source_record_id), pill('真实记录', 'real'))));
}
/** 将预览时固定的真实论文身份加入个人空间；失败可重试，不修改系统预览。 */
function adoptSystemCollection(topic, papers) {
  const target = h('select', {'aria-label': '加入方式'}, h('option', {value: 'new'}, '新建个人论文集'),
    ...state.collections.map(c => h('option', {value: c.id}, '加入已有：' + c.name)));
  const name = h('input', {required: true, maxlength: 100, value: topic.title + '文献整理'});
  const nameLabel = h('label', {}, '新论文集名称', name);
  let createdId = null;
  target.addEventListener('change', () => {
    nameLabel.hidden = target.value !== 'new';
    name.required = target.value === 'new';
  });
  const submit = h('button', {type: 'submit'}, '确认加入' + papers.length + '篇');
  openDialog('加入我的论文集', h('form', {class: 'form-stack', onSubmit: async event => {
    event.preventDefault(); submit.disabled = true; target.disabled = true;
    let processed = 0, id = target.value;
    try {
      if (id === 'new') {
        // 创建成功后保留ID，部分失败时重试不会反复建立同名论文集。
        if (!createdId) createdId = (await api.createCollection(name.value.trim())).id;
        id = createdId;
      }
      for (const paper of papers) { await api.addPaper(id, paper.paper_id); processed++; }
      let notesSaved = true;
      if (createdId && String(id) === String(createdId)) {
        try { writeCollectionNotes(id, {question: topic.question, scope: '人工智能与机器学习，2020年至今',
          origin: '系统论文集原型预览：' + topic.id + '；关键词：' + topic.query}); }
        catch { notesSaved = false; }
      }
      await refreshCollections(); state.targetId = String(id);
      document.getElementById('dialog').close(); routeTo('collection/' + id);
      notify('已加入' + papers.length + '篇；已有论文自动跳过。' + (notesSaved ? '' : '研究问题未能暂存到浏览器。'));
    } catch (error) { notify('已处理' + processed + '篇；' + error.message + '。已保存部分保留，可以重试。', true); }
    finally { submit.disabled = false; target.disabled = false; }
  }}, notice('本次加入的是预览中的' + papers.length + '篇真实样本；系统后续更新需另行确认，个人论文集可独立整理。', true),
    h('label', {}, '加入方式', target), nameLabel,
    h('p', {class: 'small muted'}, '此处不复制论文原文，也不把示例热度或关系写入个人论文集。'),
    h('div', {class: 'dialog-actions'}, submit)));
}
async function systemCollectionDialog(topic, join = false) {
  const result = await api.papers({q: topic.query});
  const papers = result.items;
  if (join && papers.length) return adoptSystemCollection(topic, papers);
  openDialog(topic.title + '：系统论文集预览', h('div', {class: 'stack'},
    pill('系统集合原型 · 尚未自动聚类', 'demo'),
    h('p', {}, '当前用关键词“' + topic.query + '”从本机样本取出' + papers.length + '篇；匹配总数' + result.total + '篇。'),
    notice('主题名称为原型示例；论文记录真实。未计算热度、增长或新颖性，不能据此认定当前前沿。'),
    h('h3', {}, '候选研究问题'), h('p', {}, topic.question),
    h('h3', {}, '组成论文'),
    papers.length ? h('div', {class: 'system-paper-list'}, papers.map(p => paperRow(p))) :
      empty('当前样本没有匹配论文', '后续需扩充数据再分析；这里不以虚构论文补齐。'),
    h('p', {class: 'small muted'}, '只加入本次预览的成员；正式系统集合将保留分析批次、范围、截止时间和算法版本。'),
    papers.length ? button('将这' + papers.length + '篇加入我的论文集', () => adoptSystemCollection(topic, papers)) : null));
}
function directionDialog(topic) {
  openDialog(topic.title + '：探索研究方向', h('div', {class: 'stack'},
    pill('候选问题示例，需查证', 'demo'), h('h3', {}, '可以从什么问题切入'), h('p', {}, topic.question),
    h('p', {}, topic.note), h('h3', {}, '为什么出现在这里'),
    h('p', {}, '正式版本应展示近期发文与占比变化、主题新颖性、代表论文及数据截止时间。本原型尚未运行这些判断。'),
    button('查看组成论文与系统论文集', guarded(() => systemCollectionDialog(topic)), 'quiet'),
    button('建立自己的候选方向', () => createCollection(topic))));
}

function explore() {
  const input = h('input', {type: 'search', placeholder: '试试：interpretable、privacy、distributed', 'aria-label': '研究兴趣'});
  const hero = h('section', {class: 'hero'},
    h('div', {class: 'eyebrow'}, '从一个问题，走进一片文海'),
    h('h1', {}, '找到研究方向，也看清来时的路。'),
    h('p', {}, '先发现热点与前沿，探索研究方向；再把相关论文加入自己的论文集，持续整理和跟进。'),
    h('form', {onSubmit: event => { event.preventDefault(); routeTo('search?q=' + encodeURIComponent(input.value)); }},
      input, h('button', {type: 'submit'}, '开始检索 →')),
    h('p', {class: 'small', style: 'margin:13px 0 0'}, '当前真实查询样本以英文题名和摘要为主。'));
  const cards = topics.map((topic, index) => h('article', {class: 'card'},
    h('div', {class: 'card-kicker'}, pill(topic.kind + ' · 示例', 'demo'), h('span', {class: 'card-index'}, '0' + (index + 1))),
    h('h3', {}, topic.title), h('p', {}, topic.question), h('p', {class: 'small'}, topic.note),
    h('div', {class: 'topic-evidence'}, h('span', {}, '热度与时间窗口：待计算'), h('span', {}, '系统论文集：可预览本机匹配样本')),
    h('div', {class: 'card-actions'},
      button('探索研究方向', () => directionDialog(topic), 'quiet'),
      button('查看系统论文集', guarded(() => systemCollectionDialog(topic)), 'quiet'),
      button('加入我的论文集', guarded(() => systemCollectionDialog(topic, true))))));
  return h('div', {}, hero,
    sectionTitle('发现热点与前沿', '先了解值得调查的主题，再查看支撑论文，探索自己的研究方向。'),
    notice('以下是页面与交互示例，尚未运行自动热点算法，不代表当前热点排名；组成论文可从本机真实样本预览。'),
    h('div', {class: 'grid3'}, cards),
    h('details', {class: 'panel discovery-method'}, h('summary', {}, '系统将怎样自动发现热点并归纳论文集？'),
      h('ol', {class: 'help-list'},
        h('li', {}, '持续采集、去重，固定领域、时间窗口和数据截止时间。'),
        h('li', {}, '按论文主题聚类；分别判断研究活跃度、增长变化和新近线索。'),
        h('li', {}, '归纳主题名称、代表论文与判断依据，生成只读的系统论文集。'),
        h('li', {}, '用户浏览后加入自己的论文集，独立整理并按需接收后续更新。')),
      h('p', {class: 'small muted'}, '上述为待实施流程；后续由PySpark完成批量处理，证据不足时不输出确定结论。')),
    sectionTitle('选好方向之后，让资料持续积累', '从一次检索，变成一个可追踪的研究过程。'),
    h('section', {class: 'panel steps'},
      ...[['01', '建立论文集', '把研究问题、范围和论文放在一起。'],
          ['02', '理解研究脉络', '查看论文如何引用、关联和演化。'],
          ['03', '更新与回看', '了解新增内容，比较每次保存的变化。']].map(([n, title, text]) =>
        h('div', {class: 'step'}, h('div', {class: 'eyebrow'}, n), h('b', {}, title), h('p', {}, text)))),
    h('div', {class: 'section-heading'}, h('p', {class: 'muted'}, '已有课题？可以直接进入论文集，或先体验演示追踪流程。'),
      button('体验研究追踪 →', () => routeTo('collection/demo'), 'quiet')));
}
async function searchPage(params, token) {
  const filters = Object.fromEntries(['q', 'year', 'venue', 'topic', 'ccf'].map(key => [key, params.get(key) || '']));
  const offset = Math.max(0, Number(params.get('offset')) || 0);
  const result = await api.papers({...filters, limit: 10, offset});
  if (token !== renderSequence) return null;
  state.papers = result.items;
  // 同一条件下翻页保留勾选；条件改变时清空，避免把旧查询中不可见的论文误加入。
  const selectionScope = JSON.stringify(filters);
  if (state.selectionScope !== selectionScope) { state.selected.clear(); state.selectionScope = selectionScope; }
  const q = h('input', {type: 'search', value: filters.q, placeholder: '输入英文关键词，也可直接按主题浏览', 'aria-label': '检索关键词'});
  const year = h('select', {'aria-label': '发表年份'}, h('option', {value: ''}, '全部年份'),
    ...Array.from({length: 7}, (_, i) => h('option', {value: 2020 + i, selected: String(2020 + i) === filters.year}, 2020 + i)));
  const venue = h('input', {value: filters.venue, placeholder: '期刊或会议名称', 'aria-label': '发表场所'});
  const topic = h('select', {'aria-label': '研究主题分类'}, h('option', {value: ''}, '全部主题'),
    ...result.facets.map(f => h('option', {value: f.value, selected: f.value === filters.topic}, topicLabel(f.label) + '（' + f.count + '）')));
  const ccf = h('select', {'aria-label': 'CCF等级'}, ...[['', '全部等级'], ['A', 'CCF A类'], ['B', 'CCF B类'],
    ['C', 'CCF C类'], ['unconfirmed', '无已确认等级（含未匹配/缺信息）']].map(([value, title]) => h('option', {value, selected: value === filters.ccf}, title)));
  const signal = h('select', {'aria-label': '论文关注标记'}, h('option', {value: ''}, '全部论文'),
    h('option', {disabled: true}, '仅热点论文（待分析）'), h('option', {disabled: true}, '仅高引用论文（待发布统计）'));
  const navigate = changes => {
    const hash = 'search?' + new URLSearchParams({...filters, ...changes});
    if (location.hash.slice(1) === hash) render(); else routeTo(hash);
  };
  const form = h('form', {class: 'panel search-filters', onSubmit: event => {
    event.preventDefault(); navigate({q: q.value, year: year.value, venue: venue.value, topic: topic.value, ccf: ccf.value, offset: 0});
  }}, h('div', {class: 'search-query'}, h('label', {}, '关键词', q), h('button', {type: 'submit'}, '检索论文')),
    h('div', {class: 'search-filter-grid'}, h('label', {}, '研究主题分类', topic), h('label', {}, '发表年份', year),
      h('label', {}, 'CCF等级', ccf), h('label', {}, '发表场所', venue), h('label', {}, '论文关注标记', signal)),
    h('p', {class: 'small muted', style: 'margin:12px 0 0'}, '分类篇数对应已发布全样本。热点和高引用筛选需有分析结果后启用。'));
  const categoryNav = h('section', {class: 'category-browser'}, h('div', {class: 'section-heading'}, h('h2', {}, '按研究主题寻找论文'),
    h('p', {class: 'muted'}, '来源主题分类 · 可与关键词、年份和场所等级组合')),
    h('div', {class: 'category-chips'}, ...result.facets.slice(0, 6).map(f => button(topicLabel(f.label) + ' · ' + f.count,
      () => navigate({topic: f.value, offset: 0}), f.value === filters.topic ? '' : 'quiet'))));
  const list = h('div', {class: 'paper-list'});
  list.replaceChildren(...state.papers.map(p => paperRow(p, true)));
  if (!state.papers.length) list.append(empty('本批样本中没有匹配结果', '可以放宽主题、CCF等级、年份或关键词条件。'));
  const previous = button('上一页', () => navigate({offset: Math.max(0, offset - 10)}), 'quiet');
  const next = button('下一页', () => navigate({offset: offset + 10}), 'quiet');
  previous.disabled = offset === 0; next.disabled = offset + 10 >= result.total;
  const pagination = h('div', {class: 'pagination'}, previous,
    h('span', {}, result.total ? '第' + (Math.floor(offset / 10) + 1) + '/' + Math.ceil(result.total / 10) + '页' : '暂无结果'), next);
  const target = h('select', {'aria-label': '目标论文集', onChange: event => { state.targetId = event.target.value; }},
    h('option', {value: ''}, '请选择论文集'), ...state.collections.map(c =>
      h('option', {value: c.id, selected: String(c.id) === state.targetId}, c.name)));
  const save = button('加入论文集', guarded(async () => {
    if (!state.targetId) throw Error('请先选择或创建论文集');
    if (!state.selected.size) throw Error('请先勾选论文');
    save.disabled = true;
    let added = 0;
    try {
      // 每次引用服务器已经入库的身份；失败时准确报告已完成部分，重试具有幂等性。
      for (const paperId of state.selected) { await api.addPaper(state.targetId, paperId); added++; }
      await refreshCollections();
      notify('已将选中的' + added + '篇论文加入论文集。');
    } catch (error) { throw Error('已处理' + added + '篇；' + error.message + '。可以重试。'); }
    finally { save.disabled = false; }
  }));
  return h('div', {}, pageHeading('论文检索', '按研究主题缩小范围，结合标签与依据判断值得继续阅读的论文。',
      button('预览标签样式', labelPreview, 'quiet')),
    form, categoryNav, notice('当前为本机已发布样本：分类沿用来源标签，CCF按目录全名匹配；热度尚未分析，引用数据以条目观测为准。', true),
    h('div', {class: 'section-heading'}, h('p', {}, '找到' + result.total + '篇' + (filters.topic ? ' · 当前主题：' + topicLabel(filters.topic) : '')),
      h('span', {class: 'muted small'}, '发表时间从新到旧 · 每页10篇')),
    h('div', {class: 'results-layout'}, h('div', {}, list, pagination),
      h('aside', {class: 'panel sticky stack'}, h('h3', {}, '整理到论文集'),
        h('p', {id: 'selection-count', class: 'muted'}, '已选择' + state.selected.size + '篇'), target, save,
        h('p', {class: 'small muted'}, '翻页保留选择；修改检索条件后重新选择。'),
        button('新建论文集', () => createCollection(), 'quiet'),
        button('查看选定论文集', () => state.targetId ? routeTo('collection/' + state.targetId) : notify('请先选择论文集', true), 'quiet'),
        h('p', {class: 'small muted'}, '论文集中的条目引用同一论文，不会因收藏产生一篇新论文。'))));
}
function collectionsPage() {
  const realCards = state.collections.map(c => {
    const notes = collectionNotes(c.id);
    return h('article', {class: 'card'}, h('div', {class: 'card-kicker'}, pill('本机已保存', 'real'), h('span', {}, c.paper_count + '篇')),
      h('h3', {}, c.name), h('p', {}, notes.question || '尚未填写研究问题，可以先收集相关论文。'),
      h('p', {class: 'small'}, notes.scope || '范围条件待补充'),
      h('div', {class: 'card-actions'}, button('进入论文集 →', () => routeTo('collection/' + c.id))));
  });
  return h('div', {}, pageHeading('我的论文集', '围绕研究问题组织资料，让每次阅读和发现都能积累下来。',
      button('新建论文集', () => createCollection())),
    sectionTitle('我的研究空间', '名称与成员保存在本机，研究问题和范围暂存在浏览器。'),
    realCards.length ? h('div', {class: 'grid3'}, realCards) :
      h('section', {class: 'panel'}, empty('还没有论文集', '先建立一个研究方向，再把相关论文加入其中。', button('创建第一个论文集', () => createCollection()))),
    sectionTitle('先体验完整流程', '独立演示数据，与真实研究资料隔离。'),
    h('section', {class: 'panel'}, pill('演示论文集', 'demo'), h('h3', {style: 'margin-top:12px'}, '检索增强生成：证据与研究脉络'),
      h('p', {class: 'muted'}, '用示例论文体验脉络、更新、保存、差异比较与恢复，所有变化只保存在此浏览器。'),
      button('打开演示论文集 →', () => routeTo('collection/demo'), 'quiet')));
}
function demoPaper(item) {
  const paper = DEMO_PAPERS[item.paperId];
  return h('article', {class: 'demo-paper'}, h('h3', {}, paper.title),
    h('div', {class: 'paper-links'}, pill('内容版本' + item.version, 'gray'), pill('演示论文', 'demo')),
    h('p', {class: 'small muted', style: 'margin:8px 0 0'}, paper.summary));
}
function diffView(before, after) {
  const diff = compareItems(before, after);
  const rows = [
    ...diff.added.map(i => h('div', {class: 'diff-item'}, pill('新增', 'real'), ' ' + DEMO_PAPERS[i.paperId].title)),
    ...diff.removed.map(i => h('div', {class: 'diff-item'}, pill('移出', 'demo'), ' ' + DEMO_PAPERS[i.paperId].title)),
    ...diff.changed.map(i => h('div', {class: 'diff-item'}, pill('版本变化', 'demo'), ' ' + DEMO_PAPERS[i.paperId].title + '：' + i.before + ' → ' + i.after)),
  ];
  return h('div', {class: 'diff-box'}, rows.length ? rows : h('p', {class: 'muted', style: 'margin:0'}, '两次状态没有条目或选定内容版本的变化。'));
}
function saveDemoDialog() {
  const input = h('input', {required: true, maxlength: 150, placeholder: '例如：补充持续检索相关论文'});
  openDialog('保存一次演示快照', h('form', {class: 'form-stack', onSubmit: event => {
    event.preventDefault();
    try { updateDemo(state => commitDemo(state, input.value)); document.getElementById('dialog').close(); render(); notify('已保存演示快照，原有历史保持不变。'); }
    catch (error) { notify(error.message, true); }
  }}, notice('这是浏览器中的交互演示，不会提交到真实论文集或远程Git仓库。'),
    h('label', {}, '保存说明', input), h('div', {class: 'dialog-actions'}, h('button', {type: 'submit'}, '保存演示快照'))));
}
function restoreDialog(commit) {
  openDialog('恢复这个历史状态？', h('div', {class: 'stack'},
    h('h3', {}, commit.note), h('p', {}, '会把演示工作区恢复到这次保存的条目和选定版本，并生成一条新的历史记录。已有记录全部保留。'),
    button('确认恢复演示状态', guarded(async () => {
      updateDemo(state => restoreDemo(state, commit.id));
      document.getElementById('dialog').close(); await render(); notify('演示状态已恢复，并新增一条保存记录。');
    }))));
}
function historyPanel(demo) {
  const last = demo.commits.at(-1);
  const dirty = compareItems(last.items, demo.items);
  const hasChanges = dirty.added.length + dirty.removed.length + dirty.changed.length > 0;
  const scan = button('模拟检查更新', guarded(async () => { updateDemo(scanDemo); await render(); notify('演示检查完成，没有请求外部数据源。'); }));
  const apply = button('应用演示更新', guarded(async () => { updateDemo(applyDemoUpdates); await render(); notify('演示工作区已变化，请保存快照以记录本次状态。'); }));
  apply.disabled = !demo.pending.length;
  const save = button('保存演示快照', saveDemoDialog); save.disabled = !hasChanges;
  const current = h('section', {class: 'panel'}, h('h2', {}, '更新与当前工作区'),
    h('p', {class: 'muted'}, '先查看变化，再决定是否加入；修改工作区后保存一次快照。'),
    h('div', {class: 'demo-toolbar'}, scan, apply, save),
    demo.pending.length ? h('div', {class: 'diff-box'}, ...demo.pending.map(update =>
      h('div', {class: 'diff-item'}, pill(update.kind === 'added' ? '发现新论文' : '发现新版本', 'demo'),
        ' ' + DEMO_PAPERS[update.paperId].title + ' → ' + update.version))) :
      h('p', {class: 'small muted', style: 'margin:15px 0 0'}, scanDemo(demo).pending.length ? '点击“模拟检查更新”体验一篇新论文与一个新版本。' : '当前没有新的演示变化，已应用的更新不会重复出现。'),
    h('h3', {style: 'margin-top:20px'}, '相对上次保存的变化'), diffView(last.items, demo.items));
  const before = h('select', {'aria-label': '比较起点'}, ...demo.commits.map(c => h('option', {value: c.id}, c.id + ' · ' + c.note)));
  const after = h('select', {'aria-label': '比较终点'}, ...demo.commits.map(c => h('option', {value: c.id, selected: c.id === last.id}, c.id + ' · ' + c.note)));
  const comparison = h('div', {});
  function compare() {
    comparison.replaceChildren(diffView(demo.commits.find(c => c.id === before.value).items,
                                       demo.commits.find(c => c.id === after.value).items));
  }
  before.addEventListener('change', compare); after.addEventListener('change', compare); compare();
  const timeline = h('section', {class: 'panel'}, h('h2', {}, '历史记录'),
    h('div', {class: 'timeline'}, ...[...demo.commits].reverse().map(c =>
      h('div', {class: 'timeline-item'}, h('strong', {}, c.note),
        h('p', {class: 'muted'}, c.id + ' · ' + c.items.length + '篇 · ' + new Date(c.time).toLocaleString('zh-CN')),
        button('恢复此状态', () => restoreDialog(c), 'quiet')))));
  return h('div', {}, current, h('div', {class: 'grid2', style: 'margin-top:20px'}, timeline,
    h('section', {class: 'panel'}, h('h2', {}, '比较两次保存'),
      h('div', {class: 'form-stack'}, h('label', {}, '从', before), h('label', {}, '到', after)), comparison,
      h('p', {class: 'small muted'}, '历史条目固定保存时的选定版本；当前工作区条目可以继续修改。'))));
}
function graphPanel(demo) {
  const svgNS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNS, 'svg');
  svg.setAttribute('viewBox', '0 0 720 360'); svg.setAttribute('class', 'graph');
  svg.setAttribute('role', 'group'); svg.setAttribute('aria-label', '演示论文关系图，箭头由引用方指向被引用方');
  function element(tag, attrs, text) {
    const node = document.createElementNS(svgNS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (text) node.textContent = text;
    return node;
  }
  const defs = element('defs', {}), marker = element('marker', {id: 'arrow', viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 6, markerHeight: 6, orient: 'auto'});
  marker.append(element('path', {d: 'M 0 0 L 10 5 L 0 10 z', fill: '#628575'})); defs.append(marker); svg.append(defs);
  // 仅演示图结构：引用与相似两种边明确区分，不把相似度解释成方法继承。
  svg.append(element('path', {d: 'M 440 95 L 280 155', stroke: '#628575', 'stroke-width': 2, fill: 'none', 'marker-end': 'url(#arrow)'}),
    element('text', {x: 345, y: 109, 'font-size': 13, fill: '#628575'}, '引用'),
    element('path', {d: 'M 440 265 L 280 195', stroke: '#628575', 'stroke-width': 2, fill: 'none', 'marker-end': 'url(#arrow)'}),
    element('text', {x: 345, y: 250, 'font-size': 13, fill: '#628575'}, '引用'),
    element('path', {d: 'M 540 125 L 540 235', stroke: '#b99462', 'stroke-width': 2, 'stroke-dasharray': '5 5', fill: 'none'}),
    element('text', {x: 550, y: 184, 'font-size': 13, fill: '#a28357'}, '相似'));
  const detail = h('aside', {class: 'panel stack'}, h('h3', {}, '选择一个节点'), h('p', {class: 'muted'}, '查看它在演示论文集中的选定版本与关系说明。'));
  const positions = {a: [70, 140, '证据组织方法'], b: [440, 65, '文献关联分析'], c: [440, 235, '动态持续检索']};
  const focus = id => {
    const paper = DEMO_PAPERS[id], item = demo.items.find(i => i.paperId === id);
    detail.replaceChildren(pill('演示节点', 'demo'), h('h3', {}, paper.title), h('p', {class: 'muted'}, paper.summary),
      h('p', {}, item ? '已加入集合 · 选定内容版本' + item.version : '新发现的演示线索 · 尚未加入集合'),
      notice('关系为交互演示，尚无原文证据或自动推断结论。'));
  };
  for (const [id, [x, y, label]] of Object.entries(positions)) {
    const member = demo.items.some(i => i.paperId === id);
    const group = element('g', {class: 'graph-node', role: 'button', tabindex: 0, 'aria-label': '查看演示节点：' + label});
    group.append(element('rect', {x, y, width: 200, height: 60, rx: 9, fill: member ? '#edf2e7' : '#f7f2e7', stroke: '#d6dfcd'}),
      element('text', {x: x + 100, y: y + 26, 'text-anchor': 'middle', 'font-size': 16, fill: '#294f44'}, label),
      element('text', {x: x + 100, y: y + 47, 'text-anchor': 'middle', 'font-size': 12, fill: '#86927f'}, member ? '集合成员 · 演示' : '新发现 · 尚未加入'));
    group.addEventListener('click', () => focus(id));
    group.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); focus(id); } });
    svg.append(group);
  }
  focus('a');
  return h('div', {}, h('div', {class: 'graph-layout'}, h('section', {class: 'panel'}, svg,
    h('div', {class: 'legend'}, h('span', {}, h('i', {class: 'line-sample'}), '引用：箭头指向被引论文'),
      h('span', {}, h('i', {class: 'line-sample dashed'}), '内容相似'))), detail),
    notice('本图仅用于确认交互方式。真实论文集未来的关系需来自引用数据或带证据的分析。'));
}
/** 导出先固定所选条目，后续工作区变化不会改变已打开的导出内容。 */
async function exportDialog(collection, demo, notes) {
  const realItems = demo ? null : (await api.collectionItems(collection.id)).items;
  const source = h('select', {'aria-label': '导出范围'}, h('option', {value: 'workspace'}, '当前工作区（可能有未保存变化）'),
    ...(demo ? demo.commits.map(c => h('option', {value: c.id}, '历史快照' + c.id + '：' + c.note)) : []));
  const format = h('select', {'aria-label': '导出格式'}, h('option', {value: 'csv'}, 'CSV文献清单'),
    h('option', {value: 'bib'}, 'BibTeX文献清单'), h('option', {value: 'pdf', disabled: true}, 'PDF专题报告（待接入）'));
  const preview = h('p', {class: 'muted'});
  const rows = () => demo ? (source.value === 'workspace' ? demo.items : demo.commits.find(c => c.id === source.value).items)
    .map(i => ({paper_id: i.paperId, title: DEMO_PAPERS[i.paperId].title, version: i.version})) : realItems;
  const paint = () => { preview.textContent = '将导出' + rows().length + '篇；' + (demo ? '含虚构示例标识及选定内容版本。' : '元数据和来源链接；未识别的内容版本留空。'); };
  source.addEventListener('change', paint); paint();
  openDialog('导出研究资料', h('div', {class: 'form-stack'},
    notice(demo ? '导出文件含“演示数据”标识，历史范围固定在所选演示快照。' : '当前支持真实文献清单。正式历史快照和PDF专题报告尚未接入。', !demo),
    h('label', {}, '导出范围', source), h('label', {}, '文件格式', format), preview,
    h('p', {class: 'small muted'}, '不包含论文全文。专题报告将包含主题、热点与前沿、研究脉络和证据；分析缺失时需要明确说明。'),
    h('div', {class: 'dialog-actions'}, button('下载文献清单', guarded(async () => {
      const result = buildBibliography({name: collection.name, scope: notes.scope || '待补充',
        snapshot: source.value === 'workspace' ? '当前工作区（未保存状态）' : source.value, demo: Boolean(demo), items: rows()}, format.value);
      const url = URL.createObjectURL(new Blob([result.content], {type: result.mime}));
      const link = h('a', {href: url, download: 'PaperTrail-' + (demo ? '演示-' : '') + source.value + '.' + result.extension});
      document.body.append(link); link.click(); link.remove();
      // 下载开始后再回收对象URL，避免浏览器尚未读取文件时内容已失效。
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      notify('已生成文献清单，请查看浏览器下载记录。');
    })))));
}

async function collectionPage(id, tab, token) {
  const demo = id === 'demo' ? readDemo() : null;
  const collection = demo ? {id: 'demo', name: '检索增强生成：证据与研究脉络'} :
    state.collections.find(c => String(c.id) === id);
  if (!collection) return empty('没有找到这个论文集', '可以回到列表选择已有论文集。', button('返回我的论文集', () => routeTo('collections')));
  const notes = demo ? {question: '如何组织检索证据，帮助研究者理解一条研究脉络？', scope: '演示资料，仅用于流程体验'} : collectionNotes(id);
  const tabs = h('nav', {class: 'tabs', 'aria-label': '论文集内容'},
    ...[['papers', '论文列表'], ['graph', '研究脉络' + (demo ? '' : '（待实现）')], ['history', '更新与历史' + (demo ? '' : '（待实现）')]].map(([key, text]) =>
      h('a', {href: '#collection/' + id + '?tab=' + key, class: key === tab ? 'active' : ''}, text)));
  let content;
  if (demo) {
    content = tab === 'graph' ? graphPanel(demo) : tab === 'history' ? historyPanel(demo) :
      h('section', {class: 'panel'}, h('div', {class: 'section-heading', style: 'margin-top:0'},
        h('h2', {}, '当前工作区 · ' + demo.items.length + '篇'), button('检查演示更新 →', () => routeTo('collection/demo?tab=history'), 'quiet')),
        ...demo.items.map(demoPaper),
        h('p', {class: 'small muted', style: 'margin-top:15px'}, '这里的内容版本属于单篇论文；每次保存的快照属于整个论文集。'));
  } else if (tab === 'papers') {
    const result = await api.collectionItems(id);
    if (token !== renderSequence) return null;
    content = h('div', {class: 'paper-list'}, result.items.length ? result.items.map(p => paperRow(p)) :
      empty('还没有加入论文', '从相关论文开始建立自己的研究资料。', button('去检索论文', () => routeTo('search'))));
  } else {
    content = h('section', {class: 'panel'}, empty(tab === 'graph' ? '真实研究脉络尚未生成' : '真实更新与历史功能尚未实现',
      '先在独立演示论文集中确认操作方式，真实论文数据与演示状态分别管理。',
      button('打开对应演示', () => routeTo('collection/demo?tab=' + tab), 'quiet')));
  }
  return h('div', {}, pageHeading(collection.name, notes.question || '围绕一个研究问题持续整理资料。',
      h('div', {class: 'demo-toolbar'}, button('导出研究资料', guarded(() => exportDialog(collection, demo, notes))),
        button(demo ? '返回我的论文集' : '继续检索论文', () => routeTo(demo ? 'collections' : 'search'), 'quiet'))),
    demo ? notice('独立演示论文集：论文、关系和更新均为示例；保存与恢复只影响此浏览器，不会改写真实论文集。') :
      notice('这是本机真实论文集。研究问题和范围暂存在浏览器；成员保存在本机数据库。', true),
    h('div', {class: 'collection-meta'}, pill(demo ? '演示空间' : '本机已保存', demo ? 'demo' : 'real'),
      h('span', {}, '范围：' + (notes.scope || '待补充')),
      demo ? h('span', {}, '已保存' + demo.commits.length + '次') : null),
    tabs, content);
}
function guide() {
  return h('div', {}, pageHeading('先走通流程，再确认需求', '这版原型用于讨论页面、操作和对象之间的关系。'),
    h('div', {class: 'grid2'},
      h('section', {class: 'panel'}, pill('真实功能', 'real'), h('h2', {style: 'margin-top:15px'}, '可以实际保存的操作'),
        h('ul', {class: 'help-list'}, h('li', {}, '按来源主题分类浏览已发布论文，组合关键词、年份与CCF等级筛选。'),
          h('li', {}, '查看CCF匹配依据；热度待分析、引用统计待发布，正向标签有独立样式预览。'),
          h('li', {}, '创建论文集，将论文加入集合，并查看已有成员。'),
          h('li', {}, '论文集名称与成员保存在本机；研究问题和范围暂存在此浏览器。'),
          h('li', {}, '预览系统论文集并加入个人集合；导出CSV或BibTeX清单。'))),
      h('section', {class: 'panel'}, pill('演示流程', 'demo'), h('h2', {style: 'margin-top:15px'}, '先确认是否符合使用习惯'),
        h('ul', {class: 'help-list'}, h('li', {}, '首页热点与前沿主题为示例；系统论文集先用关键词匹配真实样本预览，尚未自动聚类。'),
          h('li', {}, '脉络图和更新使用虚构示例论文，不冒充真实分析结果。'),
          h('li', {}, '演示保存、比较和恢复只在浏览器中进行；已有历史保留。')))),
    sectionTitle('建议按这两条路径试用', '遇到不清楚的词或多余操作，可以据此调整需求。'),
    h('section', {class: 'panel stack'}, h('h3', {}, '尚未选题'),
      h('p', {}, '选题探索 → 发现热点与前沿 → 探索研究方向 → 查看系统论文集 → 加入我的论文集。'),
      h('h3', {}, '已经选题'),
      h('p', {}, '我的论文集 → 打开演示论文集 → 研究脉络 → 模拟更新 → 应用变化 → 保存快照 → 比较与恢复 → 导出研究资料。'),
      button('从选题探索开始 →', () => routeTo('explore'))));
}

async function render() {
  const token = ++renderSequence;
  document.getElementById('toast').hidden = true;
  const [path, query = ''] = (location.hash.slice(1) || 'explore').split('?');
  const params = new URLSearchParams(query);
  const isCollection = path.startsWith('collection/');
  const selectedNav = isCollection ? (path.endsWith('/demo') ? 'demo' : 'collections') : path;
  document.querySelectorAll('[data-nav]').forEach(link => {
    const selected = link.dataset.nav === selectedNav;
    link.classList.toggle('active', selected);
    if (selected) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
  });
  document.getElementById('breadcrumb').textContent = '科研助手 / ' +
    ({explore: '选题探索', search: '论文检索', collections: '我的论文集', guide: '原型说明', account:'账户与反馈', admin:'管理概览', 'admin/updates':'更新中心', 'admin/history':'执行记录', 'admin/data':'数据管理', 'admin/sources':'数据源设置', 'admin/reviews':'数据审核'}[path] || '论文集工作区');
  app.replaceChildren(h('div', {class: 'empty'}, '正在打开研究空间…'));
  try {
    const me=await request('/api/me');
    const user=me.user;
    if (token !== renderSequence) return;
    updateAccountNavigation(user);
    // 管理页面不使用个人论文集，不让其列表请求阻塞控制台首屏。
    if (!path.startsWith('admin')) {
      if(user || !me.authentication_required) await refreshCollections(); else state.collections=[];
    }
    if (token !== renderSequence) return;
    let page;
    if (path === 'account') page = await accountPage(user,()=>{ location.hash=user?'explore':'account'; render(); });
    else if (path.startsWith('admin')) page = await adminPage(path,user);
    else if (path === 'explore') page = explore();
    else if (path === 'search') page = await searchPage(params, token);
    else if (path === 'collections') page = collectionsPage();
    else if (path === 'guide') page = guide();
    else if (isCollection) page = await collectionPage(path.slice('collection/'.length), params.get('tab') || 'papers', token);
    else page = empty('页面不存在', '可以回到选题探索继续。', button('返回探索', () => routeTo('explore')));
    // 快速切换路由时，较早请求的结果不能覆盖较新页面。
    if (token === renderSequence && page) { app.replaceChildren(page); window.scrollTo({top: 0}); }
  } catch (error) {
    if (token !== renderSequence) return;
    app.replaceChildren(empty('暂时无法打开研究空间', error.message, button('重试', render, 'quiet')));
  }
}
document.getElementById('dialog').addEventListener('click', event => {
  if (event.target === event.currentTarget) event.currentTarget.close();
});
document.querySelector('.skip-link').addEventListener('click', event => {
  event.preventDefault(); document.getElementById('main').focus();
});
window.addEventListener('hashchange', render);
render();
