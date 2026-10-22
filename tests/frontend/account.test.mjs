import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {updateAccountNavigation} from '../../src/papertrail/static/account.js';

test('账号状态随会话更新，管理员退出后立即隐藏管理入口', () => {
  const elements = Object.fromEntries(['account-label','account-entry','admin-nav'].map(id => [id, {
    setAttribute(key,value) {this[key]=value;}
  }]));
  const root = {getElementById: id => elements[id]};
  updateAccountNavigation(null, root);
  assert.equal(elements['account-label'].textContent, '未登录');
  assert.equal(elements['admin-nav'].hidden, true);
  assert.match(elements['account-entry']['aria-label'], /点击登录或注册/);
  updateAccountNavigation({username:'reader',role:'user'}, root);
  assert.equal(elements['account-label'].textContent, 'reader');
  assert.equal(elements['admin-nav'].hidden, true);
  updateAccountNavigation({username:'admin',role:'admin'}, root);
  assert.equal(elements['admin-nav'].hidden, false);
  assert.match(elements['account-entry']['aria-label'], /管理员.*进入我的账号/);
  updateAccountNavigation(null, root);
  assert.equal(elements['admin-nav'].hidden, true);
});

test('账号入口位于顶栏，侧栏不再出现登录注册，头像提供可访问入口', () => {
  const html=readFileSync(new URL('../../src/papertrail/static/index.html',import.meta.url),'utf8');
  const aside=html.match(/<aside[\s\S]*?<\/aside>/)[0];
  const header=html.match(/<header[\s\S]*?<\/header>/)[0];
  assert.doesNotMatch(aside, /#account|登录|注册/);
  assert.match(header, /id="account-entry" href="#account"/);
  assert.match(header, /class="avatar"/);
  assert.match(header, />未登录</);
});
