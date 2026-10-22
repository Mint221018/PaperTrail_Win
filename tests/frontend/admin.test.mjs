import test from 'node:test';
import assert from 'node:assert/strict';
import {updateWindow,stateLabel} from '../../src/papertrail/static/admin.js';

test('首次更新不暗示起点前已覆盖，回查不早于起点',()=>{
  assert.deepEqual(updateWindow({start_day:'2026-10-21',completed_day:null,lookback:7},'2026-10-22'),{start:'2026-10-21',end:'2026-10-22'});
  assert.deepEqual(updateWindow({start_day:'2026-10-01',completed_day:'2026-10-20',lookback:7},'2026-10-22'),{start:'2026-10-14',end:'2026-10-22'});
});
test('管理任务等待额度和认证失败可区分，不伪装完成',()=>{
  assert.equal(stateLabel('waiting_quota'),'等待额度恢复');
  assert.equal(stateLabel('needs_auth'),'需要配置认证');
  assert.notEqual(stateLabel('complete'),stateLabel('failed'));
});
