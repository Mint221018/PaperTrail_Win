import test from 'node:test';
import assert from 'node:assert/strict';
import {referenceCaption, publicationLabel} from '../../src/papertrail/static/paper-detail.js';

test('书目显示作者年份，不使用内部ID作为主要说明', () => {
  assert.equal(referenceCaption({authors:['Alice','Bob'],year:2024,venue:'Example Journal'}),'Alice、Bob · 2024 · Example Journal');
  assert.ok(referenceCaption({}).includes('待补全'));
});
test('正式页面与尚未核实的DOI记录分开命名', () => {
  assert.equal(publicationLabel({publication_state:'published'}),'前往正式发表页面');
  assert.ok(publicationLabel({publication_state:'record_only'}).includes('版本待核实'));
});

test('来源返回0条和未知数量时均不宣称论文没有参考文献', async () => {
  const {referenceProgress} = await import('../../src/papertrail/static/paper-detail.js');
  assert.match(referenceProgress(0, 0, 0), /来源暂未提供/);
  assert.match(referenceProgress(0, 0, 0), /不表示原文没有/);
  assert.doesNotMatch(referenceProgress(0, 0, 0), /0\/0/);
  assert.match(referenceProgress(null, 0, 0), /尚未采集/);
  assert.match(referenceProgress(53, 20, 51), /20\/53.*51条/);
});

test('下载未安排、等待额度、来源未匹配与已有文件提供不同解释', async () => {
  const {fulltextCaption} = await import('../../src/papertrail/static/paper-detail.js');
  assert.match(fulltextCaption({status: 'not_collected'}), /尚未安排/);
  assert.match(fulltextCaption({}, {state: 'waiting_quota', reason: '预计08:00恢复'}), /等待额度恢复.*08:00/);
  assert.match(fulltextCaption({}, {state: 'not_found', reason: '未发现arXiv编号'}), /未找到匹配.*未发现arXiv编号/);
  assert.match(fulltextCaption({status: 'complete', pages: 12, version: 'v2'}, {state: 'failed'}), /12页.*v2/);
});
