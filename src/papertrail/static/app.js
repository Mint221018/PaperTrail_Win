/**
 * 原型应用编排层：路由和页面组合。
 * 真实数据通过api模块读写，演示领域操作只通过prototype-model及浏览器仓储。
 */
import {api} from './api.js';
import {h, pill, button, externalLink, openDialog, notify} from './ui.js';
import {DEMO_PAPERS, compareItems, scanDemo, applyDemoUpdates, commitDemo, restoreDemo} from './prototype-model.js';
import {readDemo, writeDemo, collectionNotes, writeCollectionNotes} from './prototype-storage.js';

const app = document.getElementById('app');
const state = {collections: [], report: {}, papers: [], selected: new Set(), targetId: '', page: 0};
let renderSequence = 0;

const topics = [
  {title: '可解释机器学习', query: 'interpretable', question: '如何让模型的预测依据更容易被研究者理解？',
   note: '从解释方法、评价方式和应用限制三个角度整理文献。', tag: '模型理解'},
  {title: '隐私与机器学习', query: 'privacy', question: '如何在使用数据的同时降低隐私泄露风险？',
   note: '比较隐私保护的不同路径，以及它们对模型效果的影响。', tag: '可信研究'},
  {title: '分布式机器学习', query: 'distributed', question: '如何在多个计算节点之间组织模型训练？',
   note: '梳理数据、通信与训练效率之间的关系。', tag: '系统与算法'},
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
function paperDialog(paper) {
  let authors;
  try { authors = JSON.parse(paper.authors || '[]').join('、'); } catch { authors = '作者信息待整理'; }
  openDialog('论文详情', h('div', {},
    pill('真实采集记录', 'real'), h('h3', {style: 'margin-top:16px'}, paper.title),
    h('p', {class: 'muted small'}, [paper.year, paper.venue || '场所待补充', authors].filter(Boolean).join(' · ')),
    h('h3', {}, '摘要'), h('p', {}, paper.abstract || '这条来源没有提供有效摘要。'),
    notice('当前只有元数据和可获取摘要，尚未下载全文；论文内容版本尚未识别。'),
    externalLink('查看来源记录', paper.source_record_id)));
}
function paperRow(paper, selectable = false) {
  const checkbox = selectable ? h('input', {type: 'checkbox', 'aria-label': '选择论文：' + paper.title,
    checked: state.selected.has(paper.paper_id), onChange: event => {
      if (event.target.checked) state.selected.add(paper.paper_id); else state.selected.delete(paper.paper_id);
      const counter = document.getElementById('selection-count');
      if (counter) counter.textContent = '已选择' + state.selected.size + '篇';
    }}) : null;
  return h('article', {class: 'paper-row'}, checkbox, h('div', {class: 'paper-content'},
    h('h3', {}, paper.title), h('div', {class: 'meta'}, paper.year + ' · ' + (paper.venue || '发表场所待补充')),
    h('p', {class: 'excerpt'}, paper.abstract || '摘要暂缺，可以查看来源信息。'),
    h('div', {class: 'paper-links'}, button('查看详情', () => paperDialog(paper), 'quiet'),
      externalLink('来源', paper.source_record_id), pill('真实记录', 'real'))));
}
function explore() {
  const input = h('input', {type: 'search', placeholder: '试试：interpretable、privacy、distributed', 'aria-label': '研究兴趣'});
  const hero = h('section', {class: 'hero'},
    h('div', {class: 'eyebrow'}, '从一个问题，走进一片文海'),
    h('h1', {}, '找到研究方向，也看清来时的路。'),
    h('p', {}, '先检索相关论文，理解一个方向；再建立自己的论文集，持续整理和跟进。'),
    h('form', {onSubmit: event => { event.preventDefault(); routeTo('search?q=' + encodeURIComponent(input.value)); }},
      input, h('button', {type: 'submit'}, '开始检索 →')),
    h('p', {class: 'small', style: 'margin:13px 0 0'}, '当前真实查询样本以英文题名和摘要为主。'));
  const cards = topics.map((topic, index) => h('article', {class: 'card'},
    h('div', {class: 'card-kicker'}, h('span', {}, topic.tag), h('span', {class: 'card-index'}, '0' + (index + 1))),
    h('h3', {}, topic.title), h('p', {}, topic.question), h('p', {class: 'small'}, topic.note),
    pill('演示方向', 'demo'), h('div', {class: 'card-actions'},
      button('查看方向线索', () => openDialog(topic.title + '：主题与线索', h('div', {class: 'stack'},
        pill('演示内容，尚无自动分析结论', 'demo'), h('h3', {}, '候选研究问题'), h('p', {}, topic.question),
        h('h3', {}, '可以怎样整理文献'), h('p', {}, topic.note),
        h('h3', {}, '查看线索的依据'), h('p', {class: 'muted'}, '未来需要展示代表论文、时间范围和判断依据。本原型先确认这些信息的组织方式。'),
        button('检索相关论文', () => { document.getElementById('dialog').close(); routeTo('search?q=' + encodeURIComponent(topic.query)); }, 'quiet'))), 'quiet'),
      button('检索相关论文', () => routeTo('search?q=' + encodeURIComponent(topic.query)), 'quiet'),
      button('保存候选方向', () => createCollection(topic)))));
  return h('div', {}, hero,
    sectionTitle('从这些问题开始探索', '方向卡片用于确认交互，尚未自动生成选题建议。'),
    h('div', {class: 'grid3'}, cards),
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
  const filters = {q: params.get('q') || '', year: params.get('year') || '', venue: params.get('venue') || ''};
  const result = await api.papers(filters);
  if (token !== renderSequence) return null;
  state.papers = result.items; state.page = 0; state.selected.clear();
  const q = h('input', {type: 'search', value: filters.q, placeholder: '输入英文关键词', 'aria-label': '检索关键词'});
  const year = h('select', {'aria-label': '发表年份'}, h('option', {value: ''}, '全部年份'),
    ...Array.from({length: 7}, (_, i) => h('option', {value: 2020 + i, selected: String(2020 + i) === filters.year}, 2020 + i)));
  const venue = h('input', {value: filters.venue, placeholder: '场所名称', 'aria-label': '发表场所'});
  const form = h('form', {class: 'panel filterbar', onSubmit: event => {
    event.preventDefault();
    const hash = 'search?' + new URLSearchParams({q: q.value, year: year.value, venue: venue.value});
    if (location.hash.slice(1) === hash) render(); else routeTo(hash);
  }}, h('label', {}, '关键词', q), h('label', {}, '年份', year),
    h('label', {}, '发表场所', venue), h('button', {type: 'submit'}, '检索论文'));
  const list = h('div', {class: 'paper-list'}), pagination = h('div', {class: 'pagination'});
  function paintPage() {
    list.replaceChildren(...state.papers.slice(state.page * 10, state.page * 10 + 10).map(p => paperRow(p, true)));
    if (!state.papers.length) list.append(empty('本批样本中没有匹配结果', '可以先试用machine learning，或调整年份与关键词。'));
    const previous = button('上一页', () => { state.page--; paintPage(); }, 'quiet');
    const next = button('下一页', () => { state.page++; paintPage(); }, 'quiet');
    previous.disabled = state.page === 0; next.disabled = (state.page + 1) * 10 >= state.papers.length;
    pagination.replaceChildren(previous, h('span', {}, state.papers.length ? '第' + (state.page + 1) + '/' + Math.ceil(state.papers.length / 10) + '页' : '暂无结果'), next);
  }
  paintPage();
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
  return h('div', {}, pageHeading('论文检索', '找到相关论文，逐步建立自己的研究资料。', pill('真实采集数据', 'real')),
    form, notice('当前检索的是本机已发布样本，不是全网实时搜索；结果仍采用关键词匹配。', true),
    h('div', {class: 'section-heading'}, h('p', {}, '找到' + result.total + '篇，当前可浏览前' + result.items.length + '篇'),
      h('span', {class: 'muted small'}, '每页10篇')),
    h('div', {class: 'results-layout'}, h('div', {}, list, pagination),
      h('aside', {class: 'panel sticky stack'}, h('h3', {}, '整理到论文集'),
        h('p', {id: 'selection-count', class: 'muted'}, '已选择0篇'), target, save,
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
      button(demo ? '返回我的论文集' : '继续检索论文', () => routeTo(demo ? 'collections' : 'search'), 'quiet')),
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
        h('ul', {class: 'help-list'}, h('li', {}, '检索已发布的100条采集样本，查看题名、摘要与来源。'),
          h('li', {}, '创建论文集，将论文加入集合，并查看已有成员。'),
          h('li', {}, '论文集名称与成员保存在本机；研究问题和范围暂存在此浏览器。'))),
      h('section', {class: 'panel'}, pill('演示流程', 'demo'), h('h2', {style: 'margin-top:15px'}, '先确认是否符合使用习惯'),
        h('ul', {class: 'help-list'}, h('li', {}, '方向卡片为示例，不代表系统已发现研究空白。'),
          h('li', {}, '脉络图和更新使用虚构示例论文，不冒充真实分析结果。'),
          h('li', {}, '演示保存、比较和恢复只在浏览器中进行；已有历史保留。')))),
    sectionTitle('建议按这两条路径试用', '遇到不清楚的词或多余操作，可以据此调整需求。'),
    h('section', {class: 'panel stack'}, h('h3', {}, '尚未选题'),
      h('p', {}, '选题探索 → 检索相关论文 → 查看详情 → 保存候选方向 → 加入论文。'),
      h('h3', {}, '已经选题'),
      h('p', {}, '我的论文集 → 打开演示论文集 → 研究脉络 → 模拟更新 → 应用变化 → 保存快照 → 比较与恢复。'),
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
    ({explore: '选题探索', search: '论文检索', collections: '我的论文集', guide: '原型说明'}[path] || '论文集工作区');
  app.replaceChildren(h('div', {class: 'empty'}, '正在打开研究空间…'));
  try {
    await refreshCollections();
    if (token !== renderSequence) return;
    let page;
    if (path === 'explore') page = explore();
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
