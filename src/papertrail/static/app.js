import {attachSuggestions} from './search-suggestions.js';
import {admissionPage,admissionState,disposeAdmissions} from './admission.js';
import {citationJobsPage,citationTaskDialog,citationState,citationItemState,citationJobControls,disposeCitationTasks} from './citation-tasks.js';
import {citationPanel,citationPage,citationTarget,disposeGraphs} from './citation-graph.js';
import {publishedThemes, systemCollectionPage, systemCollectionReader, systemCollectionWindow,
  systemCollectionAdopter, systemRange} from './system-collections.js';
import {adminGroups,adminPage} from './admin.js';
import {accountPage, signIn, signOut, updateAccountNavigation} from './account.js';
import {keySettings} from './key-settings.js';
import {api, request} from './api.js';
import {showPaperDialog, dateQualityCaption, fulltextCaption, publicationCaption, publicationLabel,
  referenceCaption, referenceProgress} from './paper-detail.js';
import {enrichmentSources, enrichmentStateLabel, stageLabel} from './enrichment-panel.js';
import {buildBibliography} from './bibliography-export.js';
import {paperBadges, topicLabel} from './search-presentation.js';
import {highlighted} from './search-highlight.js';
import {pageNavigation} from './pagination.js';
import {searchFilters,searchOptions,searchControls,searchPageOptions,searchBackendNotice,sortLabel} from './search-controls.js';
import {h, pill, button, externalLink, openDialog, notify} from './ui.js';
import {workspacePanel, collectionNavigation, deleteCollectionDialog, editCollectionDialog,
  editEntryDialog, removeEntryDialog, selectedVersionLabel} from './collection-workspace.js';
import {historyPanel, saveHistoryDialog, workspaceChangesDialog} from './collection-history.js';
import {branchToolbar, branchesDialog, mergeDialog} from './collection-branches.js';

const app = document.getElementById('app');
const state = {collections: [], papers: [], selected: new Set(), targetId: '', selectionScope: ''};
let renderSequence = 0;
let disposeWorkbench;
const workbenchAssets = new Map();
const workbenchPaths = {
  search: '/static/search-workbench/workbench',
  explore: '/static/explore-workbench/explore',
  collections: '/static/collection-workbench/collections',
};


const routeTo = route => { location.hash = route; };
const sectionTitle = (title, subtitle) => h('div', {class: 'section-heading'}, h('h2', {}, title), h('p', {class: 'muted'}, subtitle));
const notice = text => h('div', {class: 'notice'}, text);
const empty = (title, text, action) => h('div', {class: 'empty'}, h('h3', {}, title), h('p', {}, text), action);
const guarded = task => async () => { try { await task(); } catch (error) { notify(error.message, true); } };
const pageHeading = (title, description, action) => h('div', {class: 'page-heading'},
  h('div', {}, h('h1', {}, title), description ? h('p', {}, description) : null), action);

async function refreshCollections() {
  state.collections = (await api.collections()).items;
  if (!state.collections.some(c => String(c.id) === String(state.targetId))) {
    state.targetId = String(state.collections[0]?.id || '');
  }
}
/** 两种界面共用论文集创建和后续导航。 */
async function createResearchCollection({name, question, scope, description}) {
  const result = await api.createCollection(name.trim(), {question:question.trim(), scope:scope.trim(),
    description:description.trim(), origin:'用户填写'});
  await refreshCollections();
  state.targetId = String(result.id);
  routeTo('collection/' + result.id);
  notify('论文集与研究信息已保存。可以继续检索并加入论文。');
}
function createCollection() {
  const name = h('input', {name: 'name', maxlength: 100, required: true, placeholder: '例如：可解释机器学习文献整理'});
  const question = h('textarea', {name: 'question', rows: 3, placeholder: '你想研究或解决什么问题？'});
  const scope = h('input', {name: 'scope', maxlength: 2000, placeholder: '例如：人工智能，2025年至今；也可以稍后填写'});
  const description = h('textarea', {name: 'description', rows: 3, maxlength: 1000});
  const submit = h('button', {type: 'submit'}, '创建并进入论文集');
  const form = h('form', {class: 'form-stack', onSubmit: async event => {
    event.preventDefault(); submit.disabled = true;
    try {
      await createResearchCollection({name:name.value, question:question.value, scope:scope.value, description:description.value});
      document.getElementById('dialog').close();
    } catch (error) { notify(error.message, true); }
    finally { submit.disabled = false; }
  }},
  h('label', {}, '论文集名称', name), h('label', {}, '论文集简介（可选）', description), h('label', {}, '研究问题', question),
  h('label', {}, '范围条件', scope), h('div', {class: 'dialog-actions'}, submit));
  openDialog('建立你的研究论文集', form);
}
const paperDialog = showPaperDialog;
/** 分开解释来源分类、时间性分析与场所目录，避免混成论文的永久质量属性。 */
function signalDialog(paper) {
  const ccf = paper.signals?.ccf || {};
  openDialog('分类与标签依据', h('div', {class: 'stack'}, h('h3', {}, paper.title),
    ...paperBadges(paper).map(b => h('section', {}, pill(b.text, b.kind), h('p', {class: 'small muted'}, b.reason),b.href?h('a',{class:'text-link',href:b.href},'查看对应方向的论文'):null)),
    h('p', {class: 'small muted'}, 'CCF目录版本：' + (ccf.edition || '未加载') + '；当前为场所匹配，单篇论文收录资格未核验。'),
    ccf.source_url ? externalLink('查看CCF目录说明', ccf.source_url) : null));
}
function paperRow(paper, selectable = false) {
  const title = paper.title?.trim() ? paper.title : '题名待补充';
  const checkbox = selectable ? h('input', {type: 'checkbox', 'aria-label': '选择论文：' + title,
    checked: state.selected.has(paper.paper_id), onChange: event => {
      if (event.target.checked) state.selected.add(paper.paper_id); else state.selected.delete(paper.paper_id);
      const counter = document.getElementById('selection-count');
      if (counter) counter.textContent = '已选择' + state.selected.size + '篇';
    }}) : null;
  return h('article', {class: 'paper-row'}, checkbox, h('div', {class: 'paper-content'},
    h('h3', {}, highlighted(paper.search_match?.title,title)), h('div', {class: 'paper-badges'}, ...paperBadges(paper).filter(b=>!b.detailOnly).map(b => h(b.href?'a':'span', {class: 'pill ' + b.kind, title: b.reason,...(b.href?{href:b.href}: {})}, b.text))),
    h('div', {class: 'meta'}, (paper.year || '年份暂缺') + ' · ' + (paper.venue || '发表场所待补充')),
    paper.search_match?.mode==='keywords'
      ?h('p',{class:'small muted'},paper.search_match.reason,
        paper.search_match.authors?.length?h('span',{},' · ',highlighted(paper.search_match.authors)):null)
      :null,
    h('p', {class: 'excerpt'}, highlighted(paper.search_match?.excerpt,paper.abstract || '摘要暂缺，可以查看来源信息。')),
    h('div', {class: 'paper-links'}, button('查看详情', () => paperDialog(paper), 'quiet'),
      h('a',{href:'#graph?paper='+encodeURIComponent(paper.paper_id),class:'text-link'},'引用关系'),
      button('标签依据', () => signalDialog(paper), 'quiet'),
      externalLink('来源', paper.source_record_id))));
}
/** 首页读取已发布主题，不再用手工热点卡片替代算法结果。 */
function legacyExplore(params) {
  const input=h('input',{type:'search',placeholder:'试试：retrieval、privacy、distributed','aria-label':'研究兴趣'});
  const hero=h('section',{class:'hero explore-hero'},h('div',{},h('h1',{},'发现方向，读懂研究脉络'),
    h('p',{},'从热点方向找到论文，收藏到自己的研究空间。')),
    h('form',{onSubmit:event=>{event.preventDefault();routeTo('search?q='+encodeURIComponent(input.value));}},input,attachSuggestions(input,'title','explore-title-suggestions'),h('button',{type:'submit'},'检索论文 →')));
  const themes = h('div', {'aria-live': 'polite'}, h('p', {}, '正在读取已发布的研究方向…'));
  void publishedThemes(params).then(page => themes.replaceChildren(page)).catch(error => {
    themes.replaceChildren(notice('主题结果暂时无法读取：' + error.message + '。仍可检索论文。'));
  });
  return h('div',{class:'explore-page'},hero,themes);
}
/** 新旧检索共用真实收藏接口，固定本次操作的目标分支和论文选择。 */
async function saveSearchSelection(ids, targetId) {
  if (!targetId) throw Error('请先选择或创建论文集');
  if (!ids.length) throw Error('请先勾选论文');
  const target = state.collections.find(collection => String(collection.id) === targetId);
  let added = 0;
  try {
    for (const paperId of ids) {
      await api.addPaper(targetId, paperId, target);
      added++;
    }
    await refreshCollections();
    notify('已将选中的' + added + '篇论文加入论文集。');
  } catch (error) {
    throw Error('已处理' + added + '篇；' + error.message + '。可以重试。');
  }
}

/** 在两种布局间复用同一个账号入口，登录状态由账户模块维护。 */
function setCompactSearch(enabled) {
  const entry = document.getElementById('account-entry');
  const slot = document.getElementById(enabled ? 'nav-account' : 'topbar-account');
  if (entry.parentElement !== slot) slot.append(entry);
  document.body.classList.toggle('compact-search', enabled);
}

/** Vue和图表按路由加载。缺少构建文件时使用已可用的兼容页面。 */
function loadWorkbench(route) {
  const base = workbenchPaths[route];
  if (!workbenchAssets.has(route)) {
    const stylesheet = h('link', {rel:'stylesheet', href:base+'.css'});
    const css = new Promise((resolve, reject) => {
      stylesheet.addEventListener('load', resolve, {once:true});
      stylesheet.addEventListener('error', reject, {once:true});
      document.head.append(stylesheet);
    });
    const module = css.then(() => import(base+'.js')).catch(error => {
      if (error instanceof Error) console.warn('无法加载工作台资源，使用兼容页面', error);
      stylesheet.remove();
      workbenchAssets.delete(route);
      return null;
    });
    workbenchAssets.set(route, module);
  }
  return workbenchAssets.get(route);
}

const queryApi = (path, query) => request(path + '?' + new URLSearchParams(query));
function readingContext(user) {
  return {
    details:api.paperDetails, references:api.paperReferences,
    crossref:(id,offset)=>queryApi('/api/paper-crossref-references',{id,offset,limit:100}),
    dateCaption:dateQualityCaption, fulltextCaption, publicationCaption, publicationLabel,
    referenceCaption, referenceProgress, sources:enrichmentSources, stageLabel, stateLabel:enrichmentStateLabel,
    role:user?.role || null, createCollection:createResearchCollection,
    feedback:payload=>request('/api/feedback',payload),
    enrich:(id,sources)=>request('/api/admin/enrichment',{paper_ids:[id],sources,limit:1,only_missing:true}),
    cite:payload=>request('/api/citation-jobs',payload),
  };
}

/** 系统论文集与个人论文集共用工作台外观和原有的业务入口。 */
async function libraryPage(path, params, token, user, allowed) {
  const workbench = await loadWorkbench('collections');
  if (token !== renderSequence) return null;
  if (workbench) {
    const host = h('div', {class:'workbench-host'});
    try {
      if (path === 'system-collection') {
        disposeWorkbench = workbench.mountSystemCollection(host, {
          ...systemCollectionReader(params), range:systemRange, window:systemCollectionWindow,
          choices:api.collections, reading:readingContext(user), signedIn:Boolean(user),
          adopter:() => {
            const adopt = systemCollectionAdopter();
            return async (page, selected, collection, name) => {
              const result = await adopt(page, selected, collection, name);
              notify('新增' + result.added + '篇，已有' + result.already_present + '篇保留原备注。');
              routeTo('collection/' + result.collection.id);
            };
          },
        });
      } else {
        disposeWorkbench = workbench.mountPersonalCollections(host, {
          allowed, items:state.collections, create:createResearchCollection,
          previewDeletion:api.collectionDeletePreview,
          remove:async preview => {
            await api.deleteCollection({collection_id:preview.id, preview_token:preview.preview_token});
            forgetCollection(preview.id);
            notify('论文集已删除。');
          },
        });
      }
      setCompactSearch(true);
      return host;
    } catch (error) {
      console.error('无法挂载论文集工作台，使用兼容页面', error);
    }
  }
  setCompactSearch(false);
  if (path === 'system-collection') return systemCollectionPage(params);
  return allowed ? collectionsPage() : empty('登录后查看我的论文集', '在账户里保存论文集、分支和历史记录。',
    h('a',{class:'action-link',href:'#account'},'登录或注册'));
}

/** 申请和任务只读取各自的接口，入口仍接受原有的任务详情链接。 */
async function activityPage(path, params, token, user) {
  const workbench = await loadWorkbench('collections');
  if (token !== renderSequence) return null;
  const admissions = path === 'admissions';
  const mount = admissions ? workbench?.mountAdmissions : workbench?.mountCitationJobs;
  if (mount) {
    const host = h('div', {class:'workbench-host'});
    try {
      const common = {signedIn:Boolean(user)};
      disposeWorkbench = admissions ? mount(host, {
        ...common, isAdmin:user?.role === 'admin',
        load:() => request('/api/admission-requests'), stateLabel:admissionState,
      }) : mount(host, {
        ...common, selected:params.get('id'), stateLabel:citationState,
        itemState:citationItemState, controls:citationJobControls,
        load:() => request('/api/citation-jobs'),
        detail:() => queryApi('/api/citation-job', {id:params.get('id'), offset:params.get('offset') || 0}),
        change:(id, action, limits) => request('/api/citation-jobs/control', {id, action, ...limits}),
      });
      setCompactSearch(true);
      return host;
    } catch (error) {
      console.error('无法挂载申请与任务工作台，使用兼容页面', error);
    }
  }
  setCompactSearch(false);
  return admissions ? admissionPage() : citationJobsPage(params);
}

async function explore(params, token, user) {
  const workbench = await loadWorkbench('explore');
  if (token !== renderSequence) return null;
  if (workbench) {
    const host = h('div', {class:'workbench-host'});
    try {
      disposeWorkbench = workbench.mountExplore(host, {
        preferences:params, reading:readingContext(user),
        catalog:query=>queryApi('/api/system-collections',query),
        statistics:query=>queryApi('/api/system-hotspots',query),
        samples:query=>queryApi('/api/system-collection',query),
        landscape:query=>queryApi('/api/system-paper-landscape',query),
        search:text=>routeTo('search?q='+encodeURIComponent(text)),
        suggest:input=>attachSuggestions(input,'title','explore-workbench-title-suggestions'),
      });
      setCompactSearch(true);
      return host;
    } catch (error) {
      console.error('无法挂载选题探索工作台，使用兼容页面', error);
    }
  }
  setCompactSearch(false);
  return legacyExplore(params);
}

async function searchPage(params, token, user) {
  const filters = searchFilters(params);
  const offset = Math.max(0, Number(params.get('offset')) || 0);
  const [result, workbench] = await Promise.all([
    api.papers({...filters, page_backend:params.get('page_backend')||'',
      page_jump:params.get('page_jump')||'', limit:10, offset}),
    loadWorkbench('search'),
  ]);
  if (token !== renderSequence) return null;
  if (result.ranking_restarted) {
    const resumed = new URLSearchParams(params);
    // Keep a refresh or copied link on the same first page after recovery.
    resumed.set('offset', String(result.offset));
    resumed.set('page_backend', 'sqlite');
    resumed.delete('page_jump');
    history.replaceState(history.state, '', '#search?' + resumed);
  }
  state.papers = result.items;
  // 同一条件下翻页保留勾选；条件改变时清空，避免把旧查询中不可见的论文误加入。
  const selectionScope = JSON.stringify(filters);
  if (state.selectionScope !== selectionScope) { state.selected.clear(); state.selectionScope = selectionScope; }
  const navigate = changes => {
    const hash = 'search?' + new URLSearchParams({...filters, ...changes});
    if (location.hash.slice(1) === hash) render(); else routeTo(hash);
  };
  const paginate = (offset, jump) => navigate({
    ...searchPageOptions(result,offset), ...(jump ? {page_jump:'1'} : {}),
  });
  const setTarget = value => { state.targetId = value; };
  const openTarget = () => state.targetId
    ? routeTo('collection/' + state.targetId) : notify('请先选择论文集', true);
  if (workbench) {
    const host = h('div', {class:'workbench-host'});
    try {
      disposeWorkbench = workbench.mountSearch(host, {
        filters, options:searchOptions(filters,result), result, navigate, paginate,
        backendNotice:searchBackendNotice(result), sortLabel:sortLabel(result.sort,result.engine),
        topicLabel, paperBadges, attachSuggestions, setTarget, openTarget,
        reading:readingContext(user),
        collections:state.collections, targetId:state.targetId, selection:[...state.selected],
        setSelection:ids => { state.selected = new Set(ids); },
        save:saveSearchSelection,
      });
      setCompactSearch(true);
      return host;
    } catch (error) {
      console.error('无法挂载检索工作台，使用兼容页面', error);
    }
  }
  setCompactSearch(false);
  const form = searchControls(filters,result,navigate);
  const categoryNav = h('section', {class: 'category-browser'}, h('div', {class: 'section-heading'}, h('h2', {}, '按研究主题寻找论文'),
    h('p', {class: 'muted'}, '来源主题分类 · 可与关键词、年份和场所等级组合')),
    h('div', {class: 'category-chips'}, ...result.facets.slice(0, 6).map(f => button(topicLabel(f.label) + ' · ' + f.count,
      () => navigate({topic: f.value, offset: 0}), f.value === filters.topic ? '' : 'quiet'))));
  const list = h('div', {class: 'paper-list'});
  list.replaceChildren(...state.papers.map(p => paperRow(p, true)));
  if (!state.papers.length) list.append(empty('本库没有匹配结果', '可以放宽主题、CCF等级、年份或关键词条件。'));
  const pagination = pageNavigation(result.total,result.offset,10,
    (targetOffset,{jump}={})=>paginate(targetOffset,jump));
  const backendNotice = searchBackendNotice(result);
  const names = {year:'发表年份',topic:'研究主题',ccf:'CCF等级'};
  const ccfName = value => value==='unconfirmed'?'CCF未匹配':'CCF '+value+'类';
  const matched = Object.entries(result.matched_facets||{}).filter(([,buckets])=>buckets.length);
  const matchFacets = matched.length ? h('details',{class:'panel match-facets'},
    h('summary',{},'本次结果的分布'),h('p',{class:'small muted'},'各项最多显示10个分类。'),
    ...matched.map(([field,buckets]) => h('section',{},h('h3',{},names[field]),
      h('div',{class:'category-chips'},...buckets.slice(0,10).map(({value,count}) => {
        const change = field==='year'?{year_from:value,year_to:value}:{[field]:value};
        return button((field==='topic'?topicLabel(value):field==='ccf'?ccfName(value):value+'年')+' · '+count,
          ()=>navigate({...change,offset:0}), 'quiet');
      }))))
  ) : null;
  const target = h('select', {'aria-label': '目标论文集', onChange: event => setTarget(event.target.value)},
    h('option', {value: ''}, '请选择论文集'), ...state.collections.map(c =>
      h('option', {value: c.id, selected: String(c.id) === state.targetId}, c.name+' · '+(c.active_branch_name||'主线'))));
  const save = button('加入论文集', guarded(async () => {
    save.disabled = true;
    try { await saveSearchSelection([...state.selected],state.targetId); }
    finally { save.disabled = false; }
  }));
  return h('div', {}, pageHeading('论文检索', '按主题、关键词和发表年份查找论文。'),
    form, matchFacets,
    backendNotice?h('p',{class:'notice',role:'status'},backendNotice):null,
    result.facets.some(f=>f.value!=='__missing__')?categoryNav:null,
    h('div', {class: 'section-heading'}, h('p', {}, '找到' + result.total + '篇' + (filters.topic ? ' · 当前主题：' + topicLabel(filters.topic) : '')),
      h('span', {class:'muted small'}, (result.result_backend==='opensearch'?'OpenSearch':'SQLite')
        +' · '+sortLabel(result.sort,result.engine)+' · 每页10篇')),
    h('div', {class: 'results-layout'}, h('div', {}, list, pagination),
      h('aside', {class: 'panel sticky stack'}, h('h3', {}, '整理到论文集'),
        h('p', {id: 'selection-count', class: 'muted'}, '已选择' + state.selected.size + '篇'), target, save,
        h('p', {class: 'small muted'}, '翻页保留选择；修改检索条件后重新选择。'),
        button('新建论文集', () => createCollection(), 'quiet'),
        button('查看选定论文集',openTarget,'quiet'))));
}
function forgetCollection(id) {
  state.collections = state.collections.filter(c => c.id !== id);
  if (String(state.targetId) === String(id)) state.targetId = '';
}

function deleteCollection(collection) {
  return deleteCollectionDialog(collection, async identity => {
    forgetCollection(identity);
    const [path] = location.hash.slice(1).split('?');
    if (path === 'collection/' + identity) routeTo('collections');
    else if (path === 'collections') await render();
    notify('论文集已删除。');
  });
}

function collectionsPage() {
  const cards = state.collections.map(c => h('article', {class: 'card collection-card'},
    h('div', {class: 'collection-card-meta'}, pill(c.paper_count + '篇'),
      h('span', {class:'small muted'}, c.active_branch_name || '主线')),
    h('h2', {}, h('a', {href:'#collection/' + c.id}, c.name)),
    c.description ? h('p', {class:'collection-card-description'}, c.description)
      : c.question ? h('p', {}, c.question) : null,
    c.scope ? h('p', {class:'small'}, c.scope) : null,
    h('div', {class:'card-actions'}, h('a', {class:'action-link', href:'#collection/' + c.id}, '进入论文集'),
      button('删除', guarded(() => deleteCollection(c)), 'quiet destructive'))));
  return h('div', {class:'collections-page'}, pageHeading('我的论文集',
    cards.length ? '共'+cards.length+'个论文集' : '',
    button('新建论文集', () => createCollection())),
    cards.length ? h('div', {class:'grid3 collection-grid'}, cards) :
      h('section', {class:'panel empty'}, h('h2', {}, '还没有论文集'),
        h('p', {}, '创建论文集后，可从检索结果或引用图加入论文。')));
}

/** 导出先固定所选条目，后续工作区变化不会改变已打开的导出内容。 */
async function exportDialog(collection, historical = null) {
  const data = historical
    ? await api.historySnapshot(collection.id, historical.id, 0, true)
    : await api.collectionItems(collection.id);
  const exportCollection = data.collection || collection;
  const snapshot = historical
    ? '历史K' + historical.number + '／' + historical.id
    : '分支「' + (exportCollection.active_branch_name || '主线') + '」整理修订#' + exportCollection.revision;
  const fileSuffix = historical ? 'K' + historical.number + '-' + historical.id.slice(0, 8) : 'workspace';
  const format = h('select', {'aria-label': '导出格式'},
    h('option', {value: 'csv'}, 'CSV文献清单'),
    h('option', {value: 'bib'}, 'BibTeX文献清单'));
  openDialog('导出研究资料', h('div', {class: 'form-stack'},
    h('p', {}, snapshot + ' · ' + data.items.length + '篇'),
    h('label', {}, '文件格式', format),
    h('p', {class: 'small muted'}, '导出书目信息和来源链接，不包含论文全文。'),
    h('div', {class: 'dialog-actions'}, button('下载文献清单', guarded(async () => {
      const result = buildBibliography({
        name: exportCollection.name, scope: exportCollection.scope || '待补充', snapshot, items: data.items
      }, format.value);
      const url = URL.createObjectURL(new Blob([result.content], {type: result.mime}));
      const link = h('a', {href: url, download: 'PaperTrail-' + fileSuffix + '.' + result.extension});
      document.body.append(link); link.click(); link.remove();
      // 下载开始后再回收对象URL，避免浏览器尚未读取文件时内容已失效。
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      notify('已生成文献清单，请查看浏览器下载记录。');
    })))));
}

async function graphPage(params, token, user) {
  const isCurrent = () => token === renderSequence;
  const workbench = await loadWorkbench('collections');
  if (!isCurrent()) return null;
  if (workbench?.mountCitationGraph) {
    const host = h('div', {class:'workbench-host'});
    try {
      disposeWorkbench = workbench.mountCitationGraph(host, {
        reading:readingContext(user),
        load:readPaper => citationPanel(citationTarget(params), isCurrent, {compact:true, readPaper}),
      });
      setCompactSearch(true);
      return host;
    } catch (error) {
      console.error('无法挂载引用图工作台，使用兼容页面', error);
    }
  }
  setCompactSearch(false);
  return citationPage(params, isCurrent);
}

async function collectionPage(id, tab, token, user, offset = 0, historyScope = 'all') {
  let collection = state.collections.find(c => String(c.id) === id);
  if (!collection) {
    setCompactSearch(false);
    return empty('没有找到这个论文集', '可以回到列表选择已有论文集。', button('返回我的论文集', () => routeTo('collections')));
  }
  const href = (key, position = 0) => {
    const query = new URLSearchParams({tab:key});
    if (key === 'history' && historyScope !== 'all') query.set('scope',historyScope);
    if (position) query.set('offset',position);
    return '#collection/' + id + '?' + query;
  };
  const go = (key, position) => { location.hash = href(key, position); };
  const assets = loadWorkbench('collections');
  let content;
  let papers;
  if (tab === 'graph') {
    // Wait for the shell styles before the graph schedules its first canvas draw.
    const workbench = await assets;
    if (token !== renderSequence) return null;
    content = await citationPanel({collection_id:id}, () => token === renderSequence, {compact:Boolean(workbench?.mountCollectionWorkspace)});
    if (token !== renderSequence) return null;
  } else if (tab === 'history') {
    const result = await api.history(id, offset, 20, historyScope);
    if (token !== renderSequence) return null;
    collection = result.collection;
    content = historyPanel(result, {
      onSaved:render, onPage:next => go('history', next),
      onScope:scope => routeTo('collection/' + id + '?tab=history&scope=' + encodeURIComponent(scope)),
      onWorkspace:() => go('papers'),
      onExport:commit => exportDialog(collection, commit),
    });
  } else {
    papers = await api.collectionWorkspace(id, offset);
    if (token !== renderSequence) return null;
    collection = papers.collection;
  }
  const workbench = await assets;
  if (token !== renderSequence) return null;
  if (workbench?.mountCollectionWorkspace) {
    const host = h('div', {class:'workbench-host'});
    const actions = {
      editProfile:() => editCollectionDialog(collection, render),
      branches:guarded(() => branchesDialog(collection, render)),
      merge:guarded(() => mergeDialog(collection, render)),
      export:guarded(() => exportDialog(collection)),
      references:() => citationTaskDialog({collection_id:collection.id, collection}),
      delete:guarded(() => deleteCollection(collection)),
      saveHistory:() => saveHistoryDialog(collection, render),
      pending:guarded(() => workspaceChangesDialog(collection, render)),
      signals:signalDialog,
      editEntry:paper => editEntryDialog(collection, paper, render),
      removeEntry:paper => removeEntryDialog(collection, paper, render),
    };
    try {
      disposeWorkbench = workbench.mountCollectionWorkspace(host, {
        collection, tab, href, papers, panel:content, reading:readingContext(user), actions,
        decorate:paper => ({badges:paperBadges(paper).filter(badge => !badge.detailOnly), version:selectedVersionLabel(paper)}),
      });
      setCompactSearch(true);
      return host;
    } catch (error) {
      console.error('无法挂载论文集工作区，使用兼容页面', error);
    }
  }

  setCompactSearch(false);
  const tabs = h('nav', {class:'tabs', 'aria-label':'论文集内容'},
    [['papers', '论文列表'], ['graph', '研究脉络'], ['history', '历史记录']].map(([key, label]) =>
      h('a', {href:href(key), class:key === tab ? 'active' : '', 'aria-current':key === tab ? 'page' : null}, label)));
  if (papers) content = workspacePanel(papers, {renderPaper:paperRow, onSaved:render, onPage:next => go('papers', next)});
  return h('div', {class: 'collection-page'}, pageHeading(collection.name, collection.question || '',
    collectionNavigation({
      onBack: () => routeTo('collections'), onSearch: () => routeTo('search'),
      onExport: guarded(() => exportDialog(collection)),
      onReferences: () => citationTaskDialog({collection_id: collection.id, collection})
    })),
    collection.scope ? h('div', {class: 'collection-meta'}, '范围：' + collection.scope) : null,
    branchToolbar(collection, render),
    h('section',{class:'panel collection-intro'},
      h('div',{class:'section-heading'}, h('h2',{},'论文集简介'),
        button('编辑简介与研究信息',()=>editCollectionDialog(collection,render),'quiet')),
      collection.description ? h('p',{class:'collection-description'},collection.description)
        : h('p',{class:'small muted'},'当前分支还没有简介。')),
    tabs, content,
    h('div',{class:'collection-settings'},button('删除论文集',guarded(() => deleteCollection(collection)),'quiet destructive')));
}

async function accountRoute(token, user) {
  const workbench = await loadWorkbench('collections');
  if (token !== renderSequence) return null;
  const onChange = () => {
    if (token !== renderSequence) return;
    if (user) routeTo('explore'); else void render();
  };
  if (workbench?.mountAccountWorkbench) {
    const host = h('div', {class:'workbench-host'});
    try {
      disposeWorkbench = workbench.mountAccountWorkbench(host, {
        user,
        signIn: async (username, password, registration) => {
          await signIn(username, password, registration);
          onChange();
        },
        signOut: async () => {
          await signOut();
          onChange();
        },
        feedback: () => request('/api/feedback'),
        sourceSettings: () => keySettings(user, {embedded:true}),
      });
      setCompactSearch(true);
      return host;
    } catch (error) {
      console.error('无法挂载账户工作台，使用兼容页面', error);
    }
  }
  setCompactSearch(false);
  return accountPage(user, onChange);
}

async function managementPage(path, token, user) {
  const isCurrent = () => token === renderSequence;
  const workbench = await loadWorkbench('collections');
  if (!isCurrent()) return null;
  if (workbench?.mountAdminWorkbench) {
    const host = h('div',{class:'workbench-host'});
    const access = user?.role === 'admin' ? 'admin' : user ? 'member' : 'guest';
    const options = {embedded:true,isCurrent};
    try {
      disposeWorkbench = workbench.mountAdminWorkbench(host, {
        access, path, groups:adminGroups,
        load:() => path === 'admin/admissions' ? admissionPage(true,{...options,user}) : adminPage(path,user,options),
      });
      setCompactSearch(true);
      document.body.classList.add('admin-workbench-route');
      return host;
    } catch (error) {
      console.error('无法挂载管理工作台，使用兼容页面', error);
    }
  }
  setCompactSearch(false);
  return path === 'admin/admissions' ? admissionPage(true,{user,isCurrent}) : adminPage(path,user,{isCurrent});
}

async function render() {
  disposeWorkbench?.();
  disposeWorkbench = undefined;
  disposeGraphs();
  disposeAdmissions();
  disposeCitationTasks();
  const token = ++renderSequence;
  const [path, query = ''] = (location.hash.slice(1) || 'explore').split('?');
  const isCollection = path.startsWith('collection/');
  const isAdminPage = path === 'admin' || path.startsWith('admin/');
  const dialog = document.getElementById('dialog');
  if (dialog.open) dialog.close();
  document.body.classList.remove('admin-workbench-route');
  if (!isCollection && !isAdminPage && !['search', 'explore', 'collections', 'system-collection', 'admissions', 'citation-jobs', 'graph', 'account'].includes(path)) setCompactSearch(false);
  // Retired bookmarks land on the corresponding public page.
  if (path === 'collection/demo' || path === 'guide') {
    location.replace(path === 'guide' ? '#explore' : '#collections');
    return;
  }
  const params = new URLSearchParams(query);
  const selectedNav = isAdminPage ? 'admin' : isCollection ? 'collections' : path === 'system-collection' ? 'explore' : path;
  document.querySelectorAll('[data-nav]').forEach(link => {
    const selected = link.dataset.nav === selectedNav;
    link.classList.toggle('active', selected);
    if (selected) link.setAttribute('aria-current', 'page'); else link.removeAttribute('aria-current');
  });
  document.getElementById('breadcrumb').textContent = '科研助手 / ' +
    ({explore: '选题探索', 'system-collection': '系统论文集', search: '论文检索', collections: '我的论文集', graph:'论文引用关系', 'citation-jobs':'引用补全任务', account:'账户与反馈', admin:'管理概览', 'admin/updates':'更新中心', 'admin/history':'执行记录', 'admin/topics':'系统论文集', 'admin/data':'数据管理', 'admin/sources':'数据源设置', 'admin/reviews':'数据审核',admissions:'我的收录申请','admin/admissions':'收录审核'}[path] || '论文集工作区');
  app.setAttribute('aria-busy', 'true');
  app.replaceChildren(h('div', {class: 'empty', role:'status'}, '正在加载…'));
  try {
    const me=await request('/api/me');
    const user=me.user;
    if (token !== renderSequence) return;
    updateAccountNavigation(user);
    // 管理页面不使用个人论文集，不让其列表请求阻塞控制台首屏。
    if (!isAdminPage && !['explore', 'system-collection', 'admissions', 'citation-jobs', 'graph', 'account'].includes(path)) {
      if (user || !me.authentication_required) await refreshCollections();
      else { state.collections = []; state.targetId = ''; }
    }
    if (token !== renderSequence) return;
    let page;
    if (path === 'account') page = await accountRoute(token,user);
    else if (isAdminPage) page = await managementPage(path, token, user);
    else if (path === 'explore') page = await explore(params,token,user);
    else if (path === 'system-collection' || path === 'collections')
      page = await libraryPage(path, params, token, user, Boolean(user || !me.authentication_required));
    else if (path === 'search') page = await searchPage(params, token, user);
    else if (path === 'admissions' || path === 'citation-jobs') page = await activityPage(path, params, token, user);
    else if (path === 'graph') page = await graphPage(params, token, user);
    else if (isCollection) {
      const requestedTab = params.get('tab');
      const tab = ['graph', 'history'].includes(requestedTab) ? requestedTab : 'papers';
      page = await collectionPage(path.slice('collection/'.length), tab, token, user, params.get('offset') || 0, params.get('scope') || 'all');
    }
    else page = empty('页面不存在', '可以回到选题探索继续。', button('返回探索', () => routeTo('explore')));
    // 快速切换路由时，较早请求的结果不能覆盖较新页面。
    if (token === renderSequence && page) { app.replaceChildren(page); window.scrollTo({top: 0}); }
  } catch (error) {
    if (token !== renderSequence) return;
    app.replaceChildren(empty('暂时无法打开研究空间', error.message, button('重试', render, 'quiet')));
  } finally {
    if (token === renderSequence) app.removeAttribute('aria-busy');
  }
}
document.getElementById('dialog').addEventListener('click', event => {
  if (event.target !== event.currentTarget) return;
  const bounds = event.currentTarget.getBoundingClientRect();
  // Dialog 空白区也属于内容，只有点击遮罩才关闭。
  if (event.clientX >= bounds.left && event.clientX < bounds.right &&
      event.clientY >= bounds.top && event.clientY < bounds.bottom) return;
  event.currentTarget.close();
});
document.querySelector('.skip-link').addEventListener('click', event => {
  event.preventDefault(); document.getElementById('main').focus();
});
window.addEventListener('hashchange', render);
render();
