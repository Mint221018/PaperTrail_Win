/** 研究趋势和聚类图只消费发布快照的预聚合数据。 */
import {h} from './ui.js';

const number = new Intl.NumberFormat('zh-CN');
const compact = new Intl.NumberFormat('zh-CN', {notation:'compact', maximumFractionDigits:1});
const count = value => Number.isFinite(value) ? number.format(value) : '缺少数据';
function share(value) {
  if (!Number.isFinite(value)) return '暂无';
  const percent = value * 100;
  const digits = percent > 0 && percent < .1 ? Math.min(6, Math.ceil(-Math.log10(percent)) + 1) : 1;
  return percent.toFixed(digits) + '%';
}

/** 保留时间轴上的缺测。已观测期内没有命中某方向时，其组内计数为零。 */
export function periodSeries(timeline, topic) {
  return timeline.map(row => {
    if (topic == null) return {...row, value:row.count};
    const available = row.population > 0 && row.topic_counts != null;
    const members = available ? (row.topic_counts[topic] ?? 0) : null;
    return {...row, members, value:available ? members / row.population : null};
  });
}

function axisTop(points, proportions) {
  const largest = Math.max(0, ...points.map(point => point.value ?? 0));
  if (!largest) return proportions ? .05 : 4;
  if (!proportions && largest <= 4) return 4;
  const idealStep = largest / 4;
  const magnitude = 10 ** Math.floor(Math.log10(idealStep));
  const step = [1,1.5,2,2.5,4,5,8,10].find(n=>n*magnitude >= idealStep) * magnitude;
  const top = 4 * (proportions ? step : Math.ceil(step));
  return proportions ? Math.min(1, top) : top;
}

function plotLine(canvas, points, max) {
  if (typeof ResizeObserver === 'undefined' || !canvas.getContext) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const resize = new ResizeObserver(([entry]) => {
    const {width, height} = entry.contentRect;
    if (!width || !height) {
      if (!canvas.isConnected) resize.disconnect();
      return;
    }
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    ctx.scale(scale, scale);
    ctx.strokeStyle = '#267c71';
    ctx.lineWidth = 2.5;
    ctx.lineJoin = 'round';
    ctx.beginPath();
    let connected = false;
    points.forEach((point, index) => {
      if (!Number.isFinite(point.value)) {
        connected = false;
        return;
      }
      const x = (index + .5) * width / points.length;
      const y = height * (1 - point.value / max);
      if (connected) ctx.lineTo(x, y);
      else ctx.moveTo(x, y);
      connected = true;
    });
    ctx.stroke();
  });
  resize.observe(canvas);
}

function pointChange(point, before, proportions, monthly) {
  const span = monthly ? '月' : '年';
  if (!Number.isFinite(point.value) || !Number.isFinite(before?.value)) return '上' + span + '无可比数据';
  const delta = point.value - before.value;
  const label = proportions ? (delta * 100).toFixed(2) + '个百分点' : count(delta) + '篇';
  return '较上' + span + ' ' + (delta > 0 ? '+' : '') + label + (point.partial || before.partial ? '（参考）' : '');
}

function timelinePlot(points, proportions, monthly, topicName) {
  const top = axisTop(points, proportions);
  const axis = h('div',{class:'research-y-axis','aria-hidden':'true'},
    [4,3,2,1,0].map(n => h('span',{},proportions ? share(top * n / 4) : compact.format(Math.round(top * n / 4)))));
  const canvas = proportions ? h('canvas',{class:'research-line','aria-hidden':'true'}) : null;
  const readout = h('div',{class:'research-readout','aria-live':'polite'});
  const columns = [];
  let pinned = points.findLastIndex(point => Number.isFinite(point.value));
  if (pinned < 0) pinned = points.length - 1;
  function show(index) {
    columns.forEach((column, position) => column.setAttribute('data-active', position === index));
    const point = points[index], available = Number.isFinite(point.value);
    readout.replaceChildren(...[
      h('div',{class:'research-readout-date'},h('strong',{},point.label),point.partial ? h('span',{},'本期未结束') : null),
      h('strong',{class:'research-readout-value'},available ? (proportions ? share(point.value) : count(point.count) + '篇') : '缺少数据'),
      proportions ? h('span',{class:'research-readout-label'},topicName) : h('span',{class:'research-readout-label'},'归组论文'),
      proportions && available ? h('dl',{},h('div',{},h('dt',{},'方向论文'),h('dd',{},count(point.members))),
        h('div',{},h('dt',{},'占比分母'),h('dd',{},count(point.population)))) : null,
      h('small',{},pointChange(point, points[index - 1], proportions, monthly))
    ].filter(Boolean));
  }
  points.forEach((point, index) => {
    const value = point.value, valid = Number.isFinite(value);
    const column = h('button',{class:'research-point',type:'button',
      'aria-label':point.label + '：' + (valid ? (proportions ? share(value) : count(value)+'篇') : '缺少数据'),
      onPointerEnter:()=>show(index), onPointerLeave:()=>show(pinned),
      onFocus:()=>show(index), onBlur:()=>show(pinned),
      onClick:()=>{pinned=index;show(index);}},
      valid ? h('span',{class:proportions ? 'research-marker' : 'research-bar'+(point.partial?' partial':''),
        style:'--point:'+ (100 * value / top)+'%'}) : h('span',{class:'research-missing','aria-hidden':'true'}));
    columns.push(column);
  });
  const names = points.map(point => h('span',{},h('span',{class:'period-long'},point.label),
    monthly ? h('span',{class:'period-short'},point.label.slice(-2)+'月') : null));
  const matrix = h('div',{class:'research-plot',style:'--periods:'+points.length},
    axis, h('div',{class:'research-grid',role:'group','aria-label':points.map(point =>
      point.label + '：' + (Number.isFinite(point.value) ? (proportions ? share(point.value) : count(point.count)+'篇') : '缺少数据')).join('；')},
      canvas, h('div',{class:'research-columns'},columns)), h('div',{class:'research-periods','aria-hidden':'true'},names));
  show(pinned);
  if (canvas) plotLine(canvas, points, top);
  return h('div',{class:'research-plot-layout'},matrix,readout);
}

/** 论文量与单个方向占比用各自刻度，月度和年度均与热点快照分母一致。 */
export function researchTrends(timeline = [], topics = [], monthly = false) {
  const availableTopics = timeline.some(point => point.population > 0 && point.topic_counts != null) ? topics : [];
  let proportions = false;
  const title = h('h3',{},'论文量走势');
  const selector = h('select',{'aria-label':'选择趋势方向',onChange:()=>render()},
    availableTopics.map(topic => h('option',{value:topic.topic_no},topic.label)));
  const direction = h('label',{class:'research-topic-field',hidden:true},'研究方向',selector);
  const body = h('div',{});
  const mode = (name, value) => h('button',{type:'button',onClick:()=>{proportions=value;render();}},name);
  const volume = mode('论文量', false), activity = mode('方向占比', true);
  function render() {
    title.replaceChildren(document.createTextNode(proportions ? '方向热度走势' : '论文量走势'));
    volume.setAttribute('aria-pressed', !proportions);
    activity.setAttribute('aria-pressed', proportions);
    direction.hidden = !proportions;
    const topic = proportions ? availableTopics.find(t => String(t.topic_no) === selector.value) || availableTopics[0] : null;
    body.replaceChildren(timeline.length ? timelinePlot(periodSeries(timeline, topic?.topic_no),
      proportions, monthly, topic?.label) : h('p',{class:'muted'},'此版本暂无时间序列。'));
  }
  render();
  return h('section',{class:'hotspot-chart research-chart'},
    h('div',{class:'research-chart-header'},h('div',{},title,h('p',{class:'small muted'},'同一统计版本 · 最近至多12期')),
      availableTopics.length ? h('div',{class:'research-chart-controls'},h('div',{class:'chart-switch',role:'group','aria-label':'趋势视图'},volume,activity),direction) : null),
    body, timeline.length ? h('p',{class:'chart-caption'},'移动鼠标、聚焦或点击时间点查看数值。缺测以虚线标记。') : null);
}

/** 按权重分割矩形，保持各组相对面积。选择控件也能访问很小的分组。 */
export function clusterTiles(entries) {
  const sorted = entries.filter(entry => entry.count > 0).sort((a,b)=>b.count-a.count);
  function divide(groups, total, x, y, width, height) {
    if (groups.length === 1) return [{...groups[0], x, y, width, height}];
    let n = 1, left = groups[0].count;
    while (n < groups.length - 1 && left + groups[n].count / 2 < total / 2) left += groups[n++].count;
    const fraction = left / total;
    if (width >= 1.55 * height) {
      const cut = width * fraction;
      return [...divide(groups.slice(0,n),left,x,y,cut,height),
        ...divide(groups.slice(n),total-left,x+cut,y,width-cut,height)];
    }
    const cut = height * fraction;
    return [...divide(groups.slice(0,n),left,x,y,width,cut),
      ...divide(groups.slice(n),total-left,x,y+cut,width,height-cut)];
  }
  const total = sorted.reduce((n, entry) => n + entry.count, 0);
  return total ? divide(sorted, total, 0, 0, 100, 100) : [];
}

export function clusterMap(entries, {title='主题聚类', openTopic} = {}) {
  const tiles = clusterTiles(entries);
  if (!tiles.length) return null;
  const total = tiles.reduce((n,tile) => n + tile.count, 0);
  const controls = [];
  const detail = h('div',{class:'cluster-detail','aria-live':'polite'});
  const select = h('select',{'aria-label':'选择聚类主题',onChange:()=>choose(tiles[Number(select.value)])},
    tiles.map((tile,index)=>h('option',{value:index},tile.topic.label)));
  function choose(tile) {
    select.value = String(tiles.indexOf(tile));
    controls.forEach((control,index)=>control.setAttribute('aria-pressed',tiles[index] === tile));
    detail.replaceChildren(...[
      h('h4',{},tile.topic.label), h('div',{class:'cluster-numbers'},h('strong',{},count(tile.count)+'篇'),
        h('span',{},share(tile.count / total)+' · 占归组论文')),
      tile.topic.keywords?.length ? h('p',{class:'cluster-keywords'},tile.topic.keywords.slice(0,6).join(' · ')) : null,
      openTopic?.(tile.topic) ?? null
    ].filter(Boolean));
  }
  tiles.forEach((tile,index)=>{
    const showName = tile.width >= 15 && tile.height >= 16;
    controls.push(h('button',{class:'cluster-tile tone-'+index%6,type:'button',
      style:'left:'+tile.x+'%;top:'+tile.y+'%;width:'+tile.width+'%;height:'+tile.height+'%',
      'aria-label':tile.topic.label+'，'+count(tile.count)+'篇，占比'+share(tile.count / total),
      title:tile.topic.label+' · '+count(tile.count)+'篇',onClick:()=>choose(tile)},
      showName ? h('span',{},tile.topic.label) : null,
      showName && tile.height > 24 ? h('small',{},count(tile.count)) : null));
  });
  choose(tiles[0]);
  return h('section',{class:'hotspot-chart cluster-chart'},
    h('div',{class:'chart-heading'},h('h3',{},title),h('span',{class:'small muted'},tiles.length+'个主题 · '+count(total)+'篇')),
    h('div',{class:'cluster-chart-layout'},h('div',{class:'cluster-grid',role:'group','aria-label':'论文主题矩形树图'},controls),
      h('div',{class:'cluster-inspector'},h('label',{},'主题',select),detail)),
    h('p',{class:'chart-caption'},'矩形面积表示论文数。选择色块或主题，即可查看篇数、占比与论文。'));
}
