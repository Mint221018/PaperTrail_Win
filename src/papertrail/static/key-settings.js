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

export async function keySettings(user, {embedded = false} = {}) {
  const section = h('section', {
    class: embedded ? 'key-settings' : 'panel stack key-settings'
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
    const status = (label, value) => h('div', {}, h('dt', {}, label), h('dd', {}, value));
    const usage = user.role === 'admin'
      ? '你发起的更新任务使用你的Key；每日计划使用启用该计划的管理员凭据。保存后立即生效，已暂停任务仍需手动继续。'
      : '此Key仅供你的OpenAlex请求使用，不会提供给管理员或其他用户采集。';
    section.replaceChildren(...[
      embedded ? null : h('h2', {}, 'OpenAlex数据源设置'),
      h('p', {class: 'account-muted'}, '个人Key为可选配置。有效Key可提高OpenAlex访问额度。'),
      h('dl', {class: 'key-summary'},
        status('个人Key', data.configured ? '已保存 ' + data.hint : '未配置'),
        data.configured ? status('验证结果', verificationLabel(data.verification)) : null,
        data.budget ? status('实际访问方式', data.budget.credential_label) : null,
        data.budget ? status('最近观测剩余额度', (data.budget.remaining ?? '未知') + '（来源额度单位）') : null),
      h('label', {class: 'workbench-drawer-form'}, 'OpenAlex API Key', key),
      h('div', {class: 'paper-reading-actions account-actions'},
        button('保存并验证', () => act('save')),
        button('验证当前配置', () => act('verify'), 'quiet'),
        data.configured ? button('移除个人Key', () => act('remove'), 'quiet') : null),
      notice,
      data.storage_error ? h('p', {role: 'alert'}, data.storage_error) : null,
      h('details', {class: 'account-help key-budget'}, h('summary', {}, '额度、验证与使用说明'),
        data.configured ? h('p', {}, '最近检查：' + stamp(data.checked_at)) : null,
        data.budget ? h('p', {}, data.budget.status_note) : null,
        data.budget ? h('p', {}, '最近观测时间：' + stamp(data.budget.observed)) : null,
        data.budget ? h('p', {}, '来源报告的重置时间（北京时间）：' + stamp(data.budget.reset_at)) : null,
        h('p', {}, '论文检索使用本地索引，不消耗OpenAlex额度。' + usage),
        h('p', {}, 'Key加密保存在本机，页面仅显示脱敏提示。保存、替换或移除不会清零来源额度。')),
      h('div', {class: 'paper-reading-actions account-actions'},
        externalLink('注册OpenAlex', 'https://openalex.org/signup'),
        externalLink('获取API Key', 'https://openalex.org/settings/api-key')),
    ].filter(Boolean));
  };
  await render();
  return section;
}
