import test from 'node:test';
import assert from 'node:assert/strict';
import {initialDemo, validateDemo, scanDemo, applyDemoUpdates, commitDemo, restoreDemo, compareItems} from '../../src/papertrail/static/prototype-model.js';

test('检查和应用更新幂等，尚未保存的变化不改写初始快照', () => {
  const initial = initialDemo();
  const scanned = scanDemo(initial);
  assert.equal(scanned.pending.length, 2);
  assert.deepEqual(initial.pending, []);
  const changed = applyDemoUpdates(scanned);
  assert.equal(changed.items.length, 3);
  assert.equal(changed.items.find(i => i.paperId === 'a').version, 'v2');
  assert.equal(changed.commits[0].items.find(i => i.paperId === 'a').version, 'v1');
  assert.equal(scanDemo(changed).pending.length, 0);
  assert.deepEqual(applyDemoUpdates(changed), changed);
});

test('保存固定选定论文版本，恢复产生新记录并保留历史', () => {
  const initial = initialDemo();
  const changed = applyDemoUpdates(scanDemo(initial));
  const committed = commitDemo(changed, '补充论文', '2026-10-18T09:00:00Z');
  const oldHistory = JSON.stringify(committed.commits);
  const restored = restoreDemo(committed, 's0');
  assert.equal(restored.commits.length, 3);
  assert.equal(JSON.stringify(restored.commits.slice(0, 2)), oldHistory);
  assert.equal(restored.commits[2].parent, 's1');
  assert.deepEqual(restored.items, initial.items);
  assert.equal(validateDemo(restored), true);
  assert.equal(committed.items.length, 3);
});

test('差异区分集合成员变化和单篇内容版本变化', () => {
  const initial = initialDemo(), changed = applyDemoUpdates(scanDemo(initial));
  assert.deepEqual(compareItems(initial.items, changed.items), {
    added: [{paperId: 'c', version: 'v1'}], removed: [],
    changed: [{paperId: 'a', before: 'v1', after: 'v2'}],
  });
  assert.deepEqual(compareItems(changed.items, initial.items).removed, [{paperId: 'c', version: 'v1'}]);
});

test('缓存或历史损坏不能成为有效演示状态', () => {
  const state = initialDemo();
  assert.equal(validateDemo({...state, items: [{paperId: 'unknown', version: 'v1'}]}), false);
  assert.equal(validateDemo({...state, items: [state.items[0], state.items[0]]}), false);
  assert.equal(validateDemo({...state, commits: [{...state.commits[0], parent: 's0'}]}), false);
  assert.equal(validateDemo({...state, pending: [{kind: 'added', paperId: 'unknown', version: 'v9'}]}), false);
  assert.throws(() => commitDemo(state, '  '));
  assert.throws(() => restoreDemo(state, 'unknown'));
});

test('浏览器演示仓储只写独立键，禁用存储时明确失败', async () => {
  const {readDemo, writeDemo} = await import('../../src/papertrail/static/prototype-storage.js');
  const data = new Map();
  globalThis.localStorage = {getItem: key => data.get(key) || null, setItem: (key, value) => data.set(key, value)};
  const initial = readDemo();
  writeDemo(applyDemoUpdates(scanDemo(initial)));
  assert.equal(data.size, 1);
  assert.equal([...data.keys()][0], 'papertrail.prototype.demo.v1');
  assert.equal(readDemo().items.length, 3);
  data.set('papertrail.prototype.demo.v1', 'broken');
  assert.deepEqual(readDemo(), initialDemo());
  globalThis.localStorage.setItem = () => { throw Error('blocked'); };
  assert.throws(() => writeDemo(initial), /blocked/);
});
