/**
 * 演示论文集的纯领域模型。
 * 与真实数据库隔离；论文内容版本和集合快照是两个独立层次。
 */
export const DEMO_PAPERS = {
  a: {id: 'a', title: '检索增强生成的证据组织方法（演示论文）', year: 2024,
      versions: ['v1', 'v2'], summary: '用来体验论文内容版本变化，不对应真实学术结论。'},
  b: {id: 'b', title: '面向研究问题的文献关联分析（演示论文）', year: 2025,
      versions: ['v1'], summary: '用来体验论文之间的引用与相似关系。'},
  c: {id: 'c', title: '动态知识环境下的持续检索（演示论文）', year: 2026,
      versions: ['v1'], summary: '用来体验追踪更新后新增论文的流程。'},
};
const copy = value => JSON.parse(JSON.stringify(value));

export function initialDemo() {
  const items = [{paperId: 'a', version: 'v1'}, {paperId: 'b', version: 'v1'}];
  return {schemaVersion: 1, items, pending: [], commits: [
    {id: 's0', parent: null, note: '建立初始论文集', time: '2026-10-01T09:00:00+08:00', items: copy(items)},
  ]};
}

export function validateDemo(value) {
  // 本地缓存也可能损坏或来自旧版本，不能直接作为可信快照使用。
  const validItems = items => Array.isArray(items) &&
    new Set(items.map(i => i?.paperId)).size === items.length &&
    items.every(i => DEMO_PAPERS[i?.paperId]?.versions.includes(i.version));
  return value?.schemaVersion === 1 && validItems(value.items) &&
    Array.isArray(value.pending) && value.pending.every(i =>
      ['version', 'added'].includes(i?.kind) && DEMO_PAPERS[i?.paperId]?.versions.includes(i.version)) &&
    Array.isArray(value.commits) && value.commits.length > 0 &&
    value.commits.every((c, i) => c.id === 's' + i &&
      c.parent === (i ? 's' + (i - 1) : null) && typeof c.note === 'string' && validItems(c.items));
}

export function compareItems(before, after) {
  const previous = new Map(before.map(i => [i.paperId, i.version]));
  const current = new Map(after.map(i => [i.paperId, i.version]));
  return {
    added: after.filter(i => !previous.has(i.paperId)),
    removed: before.filter(i => !current.has(i.paperId)),
    changed: after.filter(i => previous.has(i.paperId) && previous.get(i.paperId) !== i.version)
      .map(i => ({paperId: i.paperId, before: previous.get(i.paperId), after: i.version})),
  };
}

export function scanDemo(state) {
  const next = copy(state);
  // 幂等检查：已加入的论文或已选择的版本不会重复出现在更新清单。
  next.pending = [];
  const existing = next.items.find(i => i.paperId === 'a');
  if (existing?.version === 'v1') next.pending.push({kind: 'version', paperId: 'a', version: 'v2'});
  if (!next.items.some(i => i.paperId === 'c')) next.pending.push({kind: 'added', paperId: 'c', version: 'v1'});
  return next;
}

export function applyDemoUpdates(state) {
  const next = copy(state);
  for (const update of next.pending) {
    const existing = next.items.find(i => i.paperId === update.paperId);
    if (existing) existing.version = update.version;
    else next.items.push({paperId: update.paperId, version: update.version});
  }
  next.pending = [];
  return next;
}

export function commitDemo(state, note, time = new Date().toISOString()) {
  if (!note.trim()) throw Error('请填写这次保存的说明');
  const next = copy(state);
  const parent = next.commits.at(-1).id;
  // 深拷贝固定条目及选定内容版本，之后编辑工作区不能改写旧快照。
  next.commits.push({id: 's' + next.commits.length, parent, note: note.trim(), time, items: copy(next.items)});
  return next;
}

export function restoreDemo(state, commitId) {
  const target = state.commits.find(c => c.id === commitId);
  if (!target) throw Error('未找到这条历史记录');
  const next = copy(state);
  next.items = copy(target.items);
  next.pending = [];
  // 恢复形成新的保存记录，保持已有历史完整，不移动或删除历史。
  return commitDemo(next, '恢复到：' + target.note);
}
