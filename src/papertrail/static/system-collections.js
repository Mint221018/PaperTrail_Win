/** Public topic discovery and the fixed-release reading workspace. */
import {hotspotPanel} from './hotspots.js';
import {request, api} from './api.js';
import {h, button, openDialog, notify} from './ui.js';
import {showPaperDialog} from './paper-detail.js';
import {clusterMap} from './research-charts.js';

const safe = task => async () => {
  try { await task(); } catch (error) { notify(error.message, true); }
};
const years = (first, last) => first === last ? first + '年' : first + '年至' + last + '年';

export function systemRange(job) {
  const p = job.params;
  return p.year_from + '年至' + p.year_to + '年 · ' +
    (job.manifest?.selected_count ?? '未知') + '篇输入 · ' +
    (p.sample_size ? '抽样分析' : '所选范围全量分析');
}

function topicLink(data, topic, window = {}, origin = {}) {
  return '#system-collection?' + new URLSearchParams({
    series: data.series.id, release: data.job.id, topic: topic.topic_no, ...window, ...origin
  });
}

async function adoptDialog(page, selected) {
  const me = await request('/api/me');
  if (!me.user) throw Error('请先通过右上角登录，再加入自己的论文集。');
  const collections = (await api.collections()).items;
  const target = h('select', {'aria-label': '加入的个人论文集'},
    h('option', {value: 'new'}, '新建个人论文集'),
    collections.map(c => h('option', {value: c.id}, c.name + ' · ' + c.active_branch_name)));
  const name = h('input', {value: (page.topic.label + '文献整理').slice(0, 100),
    maxlength: 100, required: true, 'aria-label': '新的个人论文集名称'});
  target.addEventListener('change', () => { name.disabled = target.value !== 'new'; });
  const error = h('p', {role: 'alert', class: 'error-text'});
  const submit = h('button', {type: 'submit'}, '确认加入');
  const scope = systemCollectionWindow(page);
  const adopt = systemCollectionAdopter();
  const form = h('form', {class: 'form-stack', onSubmit: async event => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    error.textContent = '';
    const c = collections.find(c => String(c.id) === target.value);
    try {
      const result = await adopt(page, selected, c, name.value);
      document.getElementById('dialog').close();
      notify('新增' + result.added + '篇，已有' + result.already_present + '篇保留原备注。');
      location.hash = 'collection/' + result.collection.id;
    } catch (problem) { error.textContent = problem.message; }
    finally { submit.disabled = false; }
  }}, h('p', {}, scope + ' · 加入' + (selected?.length ?? page.total) + '篇论文。'),
  h('label', {}, '目标论文集', target), h('label', {}, '新论文集名称', name), error, submit);
  openDialog('加入我的论文集', form);
}

/** Both presentation layers use the same fixed snapshot, back link and request token. */
export function systemCollectionWindow(page) {
  return page.stats_run ? page.month_from + '至' + page.month_to : years(page.year_from, page.year_to);
}

export function systemCollectionAdopter() {
  let intent = '', token = '';
  return (page, selected, collection, name) => {
    const payload = {
      series_id: page.series.id, release: page.job.id, topic_no: page.topic_no,
      year_from: page.stats_run?page.job.params.year_from:page.year_from,
      year_to: page.stats_run?page.job.params.year_to:page.year_to, paper_ids: selected,
      ...(page.stats_run?{stats_run:page.stats_run,month_to:page.month_to,months:page.months}:{}),
      ...(collection ? {collection_id: collection.id, expected_revision: collection.revision,
        expected_branch_id: collection.active_branch_id, expected_branch_generation: collection.branch_generation}
        : {new_collection: {name, scope:systemCollectionWindow(page), question:''}}),
    };
    const key = JSON.stringify(payload);
    if (key !== intent) { intent = key; token = crypto.randomUUID(); }
    return request('/api/system-collections/adopt', {...payload, request_token: token});
  };
}

export function systemCollectionReader(params) {
  const identity = Object.fromEntries(['series', 'release', 'topic'].map(key => [key, params.get(key) ?? '']));
  const initialWindow = Object.fromEntries(['year_from', 'year_to','stats_run','month_to','months'].filter(key => params.has(key))
    .map(key => [key, params.get(key)]));
  const query = new URLSearchParams({series: identity.series});
  for (const key of ['from','to','sort','period','month_to','months','compare_to','stats_run','release','view','direction','point','map_scope','map_limit','projection']) {
    if (params.has('hot_' + key)) query.set(key,params.get('hot_' + key));
  }
  return {
    initialWindow,
    back: '#explore?' + query,
    read:(filters,offset)=>request('/api/system-collection?' + new URLSearchParams({...identity,...filters,offset,limit:20})),
  };
}

/** A dedicated route keeps the reading list available while details are open. */
export async function systemCollectionPage(params) {
  const {initialWindow, read, back} = systemCollectionReader(params);
  const first = await read(initialWindow, 0);
  let filters = {...initialWindow, q: '', sort: 'relevance'};
  let revision = 0;
  const selected = new Set();
  const slot = h('div', {class: 'stack', 'aria-live': 'polite'});
  const input = h('input', {type: 'search', maxlength: 120, 'aria-label': '在主题内搜索题名',
    placeholder: '输入题名关键词'});
  const sort = h('select', {'aria-label': '主题论文排序'},
    h('option', {value: 'relevance'}, '主题相关度'), h('option', {value: 'newest'}, '发表年份'));
  const counter = h('p', {});
  const modelYears = first.job.params;
  const canNarrow = !first.stats_run && Boolean(first.job.manifest?.frozen_member_years) && modelYears.year_from < modelYears.year_to;
  const yearSelect = (label, current) => {
    const options = Array.from({length: modelYears.year_to - modelYears.year_from + 1}, (_, i) => {
      const year = modelYears.year_from + i;
      return h('option', {value: year, selected: year === current}, year + '年');
    });
    return h('select', {'aria-label': label}, options);
  };
  const from = yearSelect('主题开始年份', first.year_from);
  const to = yearSelect('主题结束年份', first.year_to);
  const form = h('form', {class: 'panel search-filter-grid', onSubmit: event => {
    event.preventDefault();
    if (canNarrow && Number(from.value) > Number(to.value)) {
      notify('开始年份应早于或等于结束年份。', true);
      return;
    }
    selected.clear();
    filters = {...initialWindow, q: input.value.trim(), sort: sort.value,
      ...(canNarrow ? {year_from: from.value, year_to: to.value} : {})};
    return load(0);
  }},
  canNarrow ? h('label', {}, '开始年份', from) : null,
  canNarrow ? h('label', {}, '结束年份', to) : null,
  h('label', {}, '题名关键词', input), h('label', {}, '排序', sort),
  h('button', {type: 'submit'}, '应用筛选'));

  function paint(page, offset, applied) {
    const choose = button('加入已选论文', safe(() => adoptDialog(page, [...selected])));
    const updateSelection = () => {
      counter.textContent = '已选' + selected.size + '篇';
      choose.disabled = !selected.size;
    };
    updateSelection();
    const bulk = button('加入本时间范围全部论文', safe(() => adoptDialog(page, null)), 'quiet');
    bulk.disabled = !page.total || page.total > 10000 || Boolean(applied.q);
    const rows = page.items.map(p => {
      const check = h('input', {type: 'checkbox', checked: selected.has(p.paper_id),
        'aria-label': '选择：' + p.title, onChange: event => {
          if (event.target.checked && selected.size >= 500) {
            event.target.checked = false;
            notify('一次最多选择500篇。', true);
          } else if (event.target.checked) selected.add(p.paper_id);
          else selected.delete(p.paper_id);
          updateSelection();
        }});
      return h('article', {class: 'panel topic-paper-row'},
        h('label', {class: 'system-paper-choice'}, check, h('strong', {}, p.title)),
        h('p', {class: 'small muted'}, (p.analysis_month || p.year || p.analysis_year || '年份待补') + ' · ' + (p.venue || '场所待补'),
          p.year && p.analysis_year && p.analysis_year !== p.year ? ' · 归组年份 ' + p.analysis_year : ''),
        h('div', {class: 'paper-links'}, button('查看详情', safe(() => showPaperDialog(p)), 'quiet'),
          h('a', {class: 'text-link', href: '#graph?paper=' + encodeURIComponent(p.paper_id)}, '引用关系')));
    });
    const summary = (page.stats_run?page.month_from+'至'+page.month_to:years(page.year_from, page.year_to)) + ' · ' + page.total + '篇' +
      (applied.q ? ' · 题名包含「' + applied.q + '」' : '');
    slot.replaceChildren(h('div', {class: 'panel stack'}, h('strong', {}, summary), counter,
      h('div', {class: 'history-actions'}, choose, bulk),
      applied.q ? h('p', {class: 'small muted'}, '搜索结果可勾选后收藏。') : null,
      page.total > 10000 ? h('p', {class: 'small muted'}, '范围超过10000篇，可缩小年份或勾选收藏。') : null),
    ...(rows.length ? rows : [h('p', {class: 'notice'}, '没有符合条件的论文。试试调整题名关键词或年份。')]),
    h('div', {class: 'history-actions'},
      offset ? button('上一页', () => load(Math.max(0, offset - 20)), 'quiet') : null,
      page.total ? h('span', {}, '第' + (offset + 1) + '–' + (offset + page.items.length) + '篇／共' + page.total + '篇') : null,
      offset + page.items.length < page.total ? button('下一页', () => load(offset + 20), 'quiet') : null));
  }

  async function load(offset) {
    const version = ++revision;
    const applied = filters;
    slot.replaceChildren(h('p', {}, '正在读取论文…'));
    try {
      const page = await read(applied, offset);
      if (version === revision) paint(page, offset, applied);
    } catch (error) {
      if (version === revision) slot.replaceChildren(h('p', {role: 'alert'}, error.message),
        button('重试读取', () => load(offset), 'quiet'));
    }
  }
  paint(first, 0, filters);
  return h('section', {class: 'stack'},
    h('div', {class: 'page-heading'}, h('div', {}, h('h1', {}, first.topic.label),
      h('p', {}, first.series.name + ' · ' + systemRange(first.job))),
      h('a', {class: 'text-link', href: back}, '返回选题探索')),
    first.topic.summary?h('p',{class:'topic-summary'},first.topic.summary):null,
    h('p', {class: 'small muted'}, '归组关键词：' + first.topic.keywords.join('、')),
    form, slot);
}

export async function publishedThemes(preferences = new URLSearchParams()) {
  const context = new URLSearchParams();
  if (preferences.has('series') && preferences.has('release')) {
    for (const key of ['series','release','stats_run']) if(preferences.has(key)) context.set(key,preferences.get(key));
  }
  const catalog = await request('/api/system-collections'+(context.has('release')?'?'+context:''));
  if (!catalog.items.length) return h('section', {class: 'panel'},
    h('h2', {}, '热点发现与系统论文集'),
    h('p', {}, '管理员尚未发布主题分析。可先检索论文，或在管理工作台生成并发布年度主题汇总。'));
  const hotspots = await hotspotPanel(catalog, (data, topic, result) => {
    if(result.period==='month')return h('a',{class:'text-link',href:topicLink(data,topic,{stats_run:result.stats_run,month_to:result.month_to,months:result.months},{hot_release:data.job.id,hot_stats_run:result.stats_run,hot_compare_to:result.compare_to||'',hot_period:'month',hot_month_to:result.month_to,hot_months:result.months,hot_sort:result.sort})},'查看该时段论文');
    const p = data.job.params;
    const whole = p.year_from === result.year_from && p.year_to === result.year_to;
    const canNarrow = whole || data.job.manifest?.frozen_member_years;
    const window = canNarrow ? {year_from: result.year_from, year_to: result.year_to} : {};
    return h('a', {class: 'text-link', href: topicLink(data, topic, window, {
      hot_release:data.job.id,hot_period:'year',hot_from: result.year_from, hot_to: result.year_to, hot_sort: result.sort,hot_compare_to:result.compare_to||''
    })}, canNarrow ? '查看该时段论文' : '查看完整主题');
  }, preferences);
  const groups = catalog.items.map(data => {
    const cards = data.topics.map(topic => h('article', {class: 'card'},
      h('h3', {}, topic.label),
      topic.summary?h('p',{class:'topic-summary'},topic.summary):null,
      h('p', {}, topic.member_count + '篇 · ' + topic.keywords.join('、')),
      h('a', {href: topicLink(data, topic), class: 'text-link'}, '打开系统论文集')));
    return h('section', {class: 'stack system-cluster-group'}, h('h3', {}, data.series.name),
      h('p', {class:'small muted'}, systemRange(data.job)),
      clusterMap(data.topics.map(topic=>({topic,count:topic.member_count})),{
        openTopic:topic=>h('a',{href:topicLink(data,topic),class:'text-link'},'打开系统论文集'),
      }), h('div', {class: 'grid3'}, cards));
  });
  return h('section', {class: 'stack'}, hotspots,
    h('details', {class: 'panel'}, h('summary', {}, '浏览全部系统论文集'), groups));
}
