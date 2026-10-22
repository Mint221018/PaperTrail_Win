import test from 'node:test';
import assert from 'node:assert/strict';
import {verificationLabel} from '../../src/papertrail/static/key-settings.js';
test('保存未验证、认证失败与额度等待分别解释，不能把已保存显示为验证成功',()=>{
  assert.equal(verificationLabel('not_verified'),'尚未验证');
  assert.match(verificationLabel('valid'),/验证通过/);
  assert.match(verificationLabel('needs_auth'),/无效|未激活/);
  assert.match(verificationLabel('waiting_quota'),/验证未完成/);
  assert.notEqual(verificationLabel('unavailable'),verificationLabel('valid'));
});
