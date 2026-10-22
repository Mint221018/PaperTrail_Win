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
