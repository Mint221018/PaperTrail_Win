import test from 'node:test';
import assert from 'node:assert/strict';
import {discoveryMessage} from '../../src/papertrail/static/discovery-panel.js';
import {selectedSources,stageLabel} from '../../src/papertrail/static/enrichment-panel.js';
test('DBLP完成结果说明批次边界，避免将数量上限当成全量收齐',()=>{
 const text=discoveryMessage({state:'complete',message:JSON.stringify({selected:100,added:80,existing:20})});
 assert.match(text,/新增80篇/);assert.match(text,/不推进按日完成日期/);assert.doesNotMatch(text,/undefined/);
 assert.equal(discoveryMessage({state:'waiting_source',message:'等待来源恢复'}),'等待来源恢复');
});
test('Crossref来源可选并有明确含义，未加入选择时不会擅自启用',()=>{
 assert.deepEqual(selectedSources(['crossref']),['crossref']);assert.match(stageLabel('crossref'),/Crossref/);
 assert.deepEqual(selectedSources(['arxiv']),['arxiv']);
});
