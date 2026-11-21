/** 账户页面与错误反馈。角色来自服务端会话，注册只能创建普通用户。 */
import {
  keySettings
} from './key-settings.js';
import {
  api,
  request
} from './api.js';
import {
  h,
  button,
  notify,
  openDialog,
  externalLink
} from './ui.js';

/** 同一会话同时更新顶栏和侧栏；管理员入口只由服务端返回的角色决定。 */
export function updateAccountNavigation(user, root = document) {
  const label = user ? user.username : '未登录';
  const role = user?.role === 'admin' ? '管理员' : '研究用户';
  root.getElementById('account-label').textContent = label;
  const entry = root.getElementById('account-entry');
  entry.setAttribute('aria-label', user ? label + '，' + role + '，进入我的账号' : '未登录，点击登录或注册');
  entry.title = user ? '进入我的账号（' + role + '）' : '登录或注册';
  root.getElementById('admin-nav').hidden = user?.role !== 'admin';
}

/** Both account layouts use the same session endpoints. */
export async function signIn(username, password, registration) {
  const credentials = {username, password};
  if (registration) await request('/api/register', credentials);
  await request('/api/login', credentials);
}
export const signOut = () => request('/api/logout', {});

export async function accountPage(user, onChange) {
  if (user) {
    const result = await request('/api/feedback');
    return h('div', {
        class: 'stack'
      }, h('h1', {}, '我的账户与反馈'),
      h('p', {}, user.username + ' · ' + (user.role === 'admin' ? '管理员' : '研究用户')),
      h('div', {
          class: 'paper-reading-actions'
        }, user.role === 'admin' ? h('a', {
          href: '#admin'
        }, '打开管理概览') : null,
        button('退出登录', async () => {
          await signOut();
          onChange();
        }, 'quiet')),
      await keySettings(user),
      h('h2', {}, '我提交的数据问题'),
      ...result.items.map(r => h('section', {
          class: 'panel stack'
        }, h('strong', {}, r.title), h('p', {}, r.note),
        h('p', {}, '处理状态：' + ({
          pending: '待审核',
          correct: '已修正',
          reject: '已驳回',
          verify: '待核实'
        } [r.state] || r.state)),
        r.decision ? h('p', {}, '处理说明：' + r.decision) : null)),
      result.items.length ? null : h('p', {
        class: 'muted'
      }, '暂未提交反馈，可在论文详情中选择“反馈数据问题”。'));
  }
  let registration = false;
  const username = h('input', {
    required: true,
    autocomplete: 'username',
    minlength: 2,
    maxlength: 40,
    'aria-label': '用户名'
  });
  const password = h('input', {
    type: 'password',
    required: true,
    minlength: 10,
    maxlength: 128,
    autocomplete: 'current-password',
    'aria-label': '密码'
  });
  const title = h('h1', {}, '登录研究空间');
  const submit = h('button', {
    type: 'submit'
  }, '登录');
  const error = h('p', {
    role: 'alert',
    class: 'error'
  });
  const switcher = button('注册普通用户', () => {
    registration = !registration;
    title.textContent = registration ? '注册研究用户' : '登录研究空间';
    submit.textContent = registration ? '注册' : '登录';
    switcher.textContent = registration ? '已有账户，返回登录' : '注册普通用户';
    password.autocomplete = registration ? 'new-password' : 'current-password';
    error.textContent = '';
  }, 'quiet');
  const form = h('form', {
      class: 'form-stack account-form',
      onSubmit: async event => {
        event.preventDefault();
        submit.disabled = true;
        try {
          await signIn(username.value, password.value, registration);
          password.value = '';
          onChange();
        } catch (e) {
          error.textContent = e.message;
        } finally {
          submit.disabled = false;
        }
      }
    }, title, h('p', {
      class: 'muted'
    }, '公共论文可直接检索；登录后管理自己的论文集和数据反馈。'),
    h('label', {}, '用户名', username), h('label', {}, '密码', password), error, submit, switcher,
    h('p', {
      class: 'small muted'
    }, '首次启动生成本机管理员账户，登录信息保存在数据库旁的-admin.txt文件；普通用户可以自行注册。'));
  return h('section', {
    class: 'panel'
  }, form);
}

export async function feedbackDialog(paper) {
  const me = await request('/api/me');
  if (!me.user) {
    location.hash = 'account';
    notify('请登录后提交数据反馈。');
    return;
  }
  const kind = h('select', {
    'aria-label': '问题类型'
  }, ...Object.entries({
    metadata: '书目信息有误',
    identity: '论文身份或合并错误',
    version: '版本对应有误',
    reference: '参考文献有误',
    link: '原文链接有误',
    ccf: 'CCF匹配有误'
  }).map(([v, t]) => h('option', {
    value: v
  }, t)));
  const field = h('select', {
    'aria-label': '问题字段'
  }, h('option', {
    value: ''
  }, '其他或暂不确定'), ...Object.entries({
    title: '标题',
    authors: '作者',
    year: '年份',
    venue: '发表场所',
    abstract: '摘要'
  }).map(([v, t]) => h('option', {
    value: v
  }, t)));
  const note = h('textarea', {
    required: true,
    minlength: 5,
    maxlength: 1000,
    rows: 4,
    'aria-label': '问题说明'
  });
  const evidence = h('input', {
    maxlength: 1000,
    'aria-label': '核对依据',
    placeholder: '可填写正确来源链接或原文位置'
  });
  const submit = h('button', {
    type: 'submit'
  }, '提交管理员审核');
  openDialog('反馈数据问题', h('form', {
    class: 'form-stack',
    onSubmit: async event => {
      event.preventDefault();
      submit.disabled = true;
      try {
        await request('/api/feedback', {
          paper_id: paper.paper_id,
          kind: kind.value,
          field: field.value,
          note: note.value,
          evidence: evidence.value
        });
        document.getElementById('dialog').close();
        notify('反馈已提交，可在“账户与反馈”查看处理结果。');
      } catch (e) {
        notify(e.message, true);
      } finally {
        submit.disabled = false;
      }
    }
  }, h('h3', {}, paper.title), h('label', {}, '问题类型', kind), h('label', {}, '问题字段', field), h('label', {}, '问题说明', note), h('label', {}, '核对依据', evidence), submit));
}
