/** 个人OpenAlex设置：秘密仅通过同源POST提交，刷新后只读取脱敏状态。 */
import {
  request
} from './api.js';
import {
  h,
  button,
  externalLink
} from './ui.js';

export const verificationLabel = status => ({
  not_verified: '尚未验证',
  valid: '最近一次验证通过',
  needs_auth: 'Key无效或邮箱未激活',
  waiting_quota: '等待额度恢复，验证未完成',
  waiting_source: '请求受限，稍后重试验证',
  unavailable: '当前无法完成验证'
} [status] || '尚未验证');
const stamp = value => value ? new Date(value * 1000).toLocaleString('zh-CN', {
  timeZone: 'Asia/Shanghai',
  hour12: false
}) : '尚无记录';

export async function keySettings(user) {
  const section = h('section', {
    class: 'panel stack key-settings'
  });
  const render = async (message = '') => {
    const data = await request('/api/settings/openalex');
    const key = h('input', {
      type: 'password',
      autocomplete: 'off',
      spellcheck: 'false',
      maxlength: 512,
      'aria-label': 'OpenAlex API Key',
      placeholder: data.configured ? '输入新Key以替换，留空不会修改' : '可选，粘贴你的OpenAlexKey'
    });
    const notice = h('p', {
      role: 'status',
      class: 'notice',
      hidden: !message
    }, message);
    let busy = false;
    const act = async action => {
      if (busy) return;
      if (action === 'save' && !key.value.trim()) {
        notice.hidden = false;
        notice.textContent = '请先输入Key；如需恢复默认访问，请点击移除个人Key。';
        return;
      }
      busy = true;
      section.setAttribute('aria-busy', 'true');
      for (const control of section.querySelectorAll('button,input')) control.disabled = true;
      const value = key.value.trim();
      key.value = '';
      try {
        const result = await request('/api/settings/openalex', {
          action,
          ...(action === 'save' ? {
            key: value
          } : {})
        });
        await render(result.message);
      } catch (error) {
        notice.hidden = false;
        notice.textContent = error.message;
      } finally {
        busy = false;
        section.removeAttribute('aria-busy');
        for (const control of section.querySelectorAll('button,input')) control.disabled = false;
      }
    };
    section.replaceChildren(...[h('h2', {}, 'OpenAlex数据源设置'),
      h('p', {}, '可选。未填写也可以使用；有效Key可提高OpenAlex访问额度，实际额度由OpenAlex决定。'),
      h('p', {}, '当前论文检索使用本地数据库，不消耗OpenAlex额度。' + (user.role === 'admin' ?
        '你发起的更新任务使用你的Key；每日计划使用启用该计划的管理员凭据。保存后立即生效，已暂停任务仍需手动继续。' :
        '此Key仅供你的OpenAlex请求使用，不会提供给管理员或其他用户采集。')),
      h('p', {}, '个人Key：' + (data.configured ? '已保存 ' + data.hint : '未配置')),
      data.configured ? h('p', {}, '验证结果：' + verificationLabel(data.verification) + '；最近检查：' + stamp(data.checked_at)) : null,
      h('label', {
        class: 'form-stack'
      }, 'OpenAlex API Key', key),
      h('div', {
          class: 'paper-reading-actions'
        }, button('保存并验证', () => act('save')),
        button('验证当前配置', () => act('verify'), 'quiet'), data.configured ? button('移除个人Key', () => act('remove'), 'quiet') : null),
      notice, data.storage_error ? h('p', {
        role: 'alert'
      }, data.storage_error) : null,
      data.budget ? h('div', {
          class: 'stack'
        }, h('p', {}, '实际访问方式：' + data.budget.credential_label),
        h('p', {}, data.budget.status_note),
        h('p', {}, '最近观测剩余额度：' + (data.budget.remaining ?? '未知') + '（来源额度单位）；观测时间：' + stamp(data.budget.observed)),
        h('p', {}, '来源报告的重置时间（北京时间）：' + stamp(data.budget.reset_at))) : null,
      h('p', {
        class: 'small muted'
      }, 'Key加密保存在本机，页面不会回显完整内容。保存、替换或移除不会清零来源额度。'),
      h('div', {
          class: 'paper-reading-actions'
        }, externalLink('注册OpenAlex', 'https://openalex.org/signup'),
        externalLink('获取API Key', 'https://openalex.org/settings/api-key'))
    ].filter(Boolean));
  };
  await render();
  return section;
}
