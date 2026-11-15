import test from 'node:test';
import assert from 'node:assert/strict';
import {paperBadges} from '../../src/papertrail/static/search-presentation.js';

test('未知统计和CCF未匹配不变成零引用、非热点或D级', () => {
  const badges = paperBadges({topic: 'Example', signals: {citation: {count: null}, ccf: {state: 'not_matched'}}});
  const text = badges.map(b => b.text).join('；');
  assert.ok(text.includes('暂无热点判断'));
  assert.ok(text.includes('引用数据待补充'));
  assert.ok(text.includes('CCF未匹配'));
  assert.ok(!text.includes('0次'));
  assert.ok(!text.includes('D类'));
});

test('正向热点和高引用需有批次，CCF明确为场所级，0引用是有效观测', () => {
  const paper = {signals: {hot: {state: 'confirmed'}, citation: {state: 'confirmed_high'}, ccf: {state: 'matched_full_name', rank: 'A'}}};
  assert.ok(!paperBadges(paper).some(b => b.text === '活跃方向' || b.text === '高引用'));
  paper.signals.hot.batch_id = 'batch1'; paper.signals.citation.batch_id = 'batch1';
  const badges = paperBadges(paper);
  assert.ok(badges.some(b => b.text === '活跃方向'));
  assert.ok(badges.some(b => b.text === '高引用'));
  assert.ok(badges.some(b => b.text === 'CCF A类'));
  assert.ok(paperBadges({signals:{citation:{count:0}}}).some(b => b.text === '被引0次'));
});

test('别名与 DOI 核验也显示目录等级和依据', () => {
  const badges = paperBadges({signals: {ccf: {state: 'matched_venue_doi', rank: 'B', reason: '场所别名与 DOI 一致'}}});
  assert.ok(badges.some(b => b.text === 'CCF B类' && b.reason.includes('DOI')));
});


test('方向标签带统计依据和内部入口，不把未知或外链渲染成已确认',()=>{
 const paper={signals:{hot:{state:'confirmed',kind:'rising',batch_id:'stats',href:'#system-collection?series=example',reason:'2025-07 · 占比提升'}}};
 const hot=paperBadges(paper)[1];assert.equal(hot.text,'↑升温方向');assert.match(hot.reason,/2025-07/);assert.match(hot.href,/#system-collection/);
 paper.signals.hot.href='javascript:alert(1)';assert.equal(paperBadges(paper)[1].href,null);
 paper.signals.hot={state:'analyzed',membership:'date_unknown'};const unmarked=paperBadges(paper)[1];assert.equal(unmarked.text,'本期未达热点条件');assert.equal(unmarked.detailOnly,true);assert.match(unmarked.reason,/缺少可靠月份/);
});
