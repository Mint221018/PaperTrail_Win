import test from 'node:test';
import assert from 'node:assert/strict';
import {buildBibliography} from '../../src/papertrail/static/bibliography-export.js';

test('CSV保留快照和演示标识，外部题名不能成为公式，正确处理引号和换行', () => {
  const collection = {name: '示例集', scope: '2020年至今', snapshot: 's0', demo: true,
    items: [{paper_id: 'a', title: '=1+1,"题名"\n第二行', version: 'v1'}]};
  const before = JSON.stringify(collection);
  const result = buildBibliography(collection, 'csv');
  assert.equal(result.extension, 'csv');
  assert.ok(result.content.startsWith('\ufeff'));
  assert.ok(result.content.includes('"s0","演示数据（虚构论文）"'));
  assert.ok(result.content.includes('"\'=1+1,""题名""\n第二行"'));
  assert.equal(JSON.stringify(collection), before);
});

test('BibTeX转义结构字符，缺失事实留空，拒绝未实现格式', () => {
  const collection = {name: '集合', snapshot: '当前工作区', scope: 'AI', demo: false,
    items: [{title: 'A } @article{evil & B', authors: '["甲_乙", "丙"]', year: 'unknown'}]};
  const result = buildBibliography(collection, 'bib');
  assert.ok(result.content.includes('A \\} @article\\{evil \\& B'));
  assert.ok(result.content.includes('甲\\_乙 and 丙'));
  assert.ok(!result.content.includes('year ='));
  assert.throws(() => buildBibliography(collection, 'pdf'), /暂不支持/);
  assert.ok(buildBibliography({...collection, items: []}, 'csv').content.includes('题名'));
});
