import test from 'node:test';
import assert from 'node:assert/strict';
import {selectedSources, sourceSummary, coverageValues, enrichmentControls, enrichmentPanel, sourceChoices} from '../../src/papertrail/static/enrichment-panel.js';

// 小型DOM替身只提供浏览器原语；验证表单实际事件与发往服务端的范围，不重复实现业务规则。
class Element {
  constructor(tag) {this.tag = tag; this.children = []; this.listeners = {}; this.checked = false; this.attributes = {};}
  setAttribute(key, value) {this.attributes[key] = value; if (key === 'checked') this.checked = true; if (key === 'value') this.value = value;}
  addEventListener(key, handler) {this.listeners[key] = handler;}
  append(child) {this.children.push(child);}
}
const elements = node => [node, ...(node.children || []).flatMap(elements)];
function dom() {
  const toast = {};
  globalThis.Node = Element;
  globalThis.document = {createElement: tag => new Element(tag), createTextNode: text => Object.assign(new Element('#text'), {text}), getElementById: () => toast};
  return toast;
}

test('旧计划不擅自创建下载任务，显式空来源保留仅元数据语义', () => {
  assert.deepEqual(selectedSources(undefined), []);
  assert.deepEqual(selectedSources('[]'), []);
  assert.deepEqual(selectedSources('["references","arxiv","unknown","arxiv"]'), ['arxiv', 'references']);
  assert.match(sourceSummary([]), /仅元数据/);
  assert.match(sourceSummary(['published']), /公开正式版/);
});

test('缺少统计时显示未知；引用题名按条计数，不伪造论文覆盖率', () => {
  const rows = coverageValues({papers: 100, abstracts: 80, reference_titles: 500, arxiv_downloaded: 25});
  assert.equal(rows[0].value, '80篇');
  assert.equal(rows[0].note, '占入库论文80%');
  assert.equal(rows[1].value, '尚无统计');
  assert.equal(rows[2].value, '500条');
  assert.equal(rows[2].note, '');
  assert.equal(coverageValues({papers: 0, abstracts: 0})[0].note, '');
});

test('暂停可继续，完成后只有真实失败项可重试，内容缺失不会假装执行失败', () => {
  assert.deepEqual(enrichmentControls('paused'), [{action: 'resume', label: '继续补全'}]);
  assert.deepEqual(enrichmentControls('running'), [{action: 'pause', label: '暂停补全'}]);
  assert.deepEqual(enrichmentControls('completed_with_gaps', 0), []);
  assert.deepEqual(enrichmentControls('completed_with_gaps', 2), [{action: 'retry_failed', label: '仅重试失败项'}]);
  assert.deepEqual(enrichmentControls('complete', 0), []);
});

test('来源复选控件按管理员修改的状态读取，取消全部不会偷偷恢复默认', () => {
  dom();
  const choices = sourceChoices();
  assert.deepEqual(choices.value(), ['arxiv', 'references', 'published']);
  const inputs = elements(choices.node).filter(node => node.tag === 'input');
  inputs.forEach(input => {input.checked = false;});
  assert.deepEqual(choices.value(), []);
  inputs.find(input => input.value === 'references').checked = true;
  assert.deepEqual(choices.value(), ['references']);
});

test('补全表单只有显式提交才创建任务，并提交来源、批量和只补缺失配置', async () => {
  const toast = dom();
  const calls = [];
  let refreshes = 0;
  const previousFetch = globalThis.fetch;
  globalThis.fetch = async (path, options) => {calls.push({path, data: JSON.parse(options.body)}); return {ok: true, json: async () => ({job_id: 8})};};
  try {
    const [panel] = enrichmentPanel({jobs: []}, async () => {refreshes++;});
    assert.equal(calls.length, 0);
    const all = elements(panel);
    const form = all.find(node => node.tag === 'form');
    const input = all.find(node => node.attributes['aria-label'] === '本次最多补全论文数');
    input.value = '17';
    all.find(node => node.tag === 'input' && node.value === 'published').checked = false;
    await form.listeners.submit({preventDefault() {}});
    assert.deepEqual(calls, [{path: '/api/admin/enrichment', data: {sources: ['arxiv', 'references'], limit: 17, only_missing: true}}]);
    assert.equal(refreshes, 1);
    assert.match(toast.textContent, /任务已排队/);
  } finally {globalThis.fetch = previousFetch;}
});

test('未选来源时拒绝发请求，避免空任务造成误导', async () => {
  const toast = dom();
  const [panel] = enrichmentPanel({}, async () => {});
  const all = elements(panel);
  all.filter(node => node.tag === 'input' && ['arxiv', 'references', 'published'].includes(node.value)).forEach(input => {input.checked = false;});
  await all.find(node => node.tag === 'form').listeners.submit({preventDefault() {}});
  assert.match(toast.textContent, /至少选择/);
});

test('共享书目用独立目标作分母，本地复用与来源缺失分开呈现', async () => {
  dom();
  const {bibliographyProgress}=await import('../../src/papertrail/static/enrichment-panel.js');
  const node=bibliographyProgress({paper_count:300,bibliography:{unique_targets:80,resolved:60,pending:10,not_returned:5,not_found:2,missing_title:2,failed:1,methods:{local:40,openalex:15,crossref:5}}});
  const text=elements(node).map(n=>n.text||'').join(' ');
  assert.match(text,/独立书目80条/);assert.match(text,/本地复用40条/);assert.match(text,/404未找到2条/);
  assert.doesNotMatch(text,/300条|100%/);
});

test('请求指标未观测不显示虚构速度，排队与来源等待标签不同', async () => {
  dom();
  const {metricsPanel,enrichmentStateLabel}=await import('../../src/papertrail/static/enrichment-panel.js');
  const text=elements(metricsPanel([{source:'openalex',requests:0,success_rate:null,average_seconds:null,limited:0,cache_hits:4,received:0,resolved:0}])).map(n=>n.text||'').join(' ');
  assert.match(text,/平均耗时尚无观测/);assert.match(text,/响应缓存复用4次/);assert.doesNotMatch(text,/NaN|Infinity/);
  assert.notEqual(enrichmentStateLabel('queued'),enrichmentStateLabel('waiting_source'));
});
