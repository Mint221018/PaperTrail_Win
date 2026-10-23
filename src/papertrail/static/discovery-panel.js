/** DBLP独立发现：有界检索批次与按日更新分开展示。 */
import {
  h,
  button,
  notify
} from './ui.js';
import {
  request
} from './api.js';
import {
  sourceChoices,
  enrichmentStateLabel
} from './enrichment-panel.js';
export function discoveryPanel(data, refresh) {
  const query = h('input', {
    required: true,
    minlength: 2,
    maxlength: 200,
    placeholder: '例如machine learning',
    value: 'machine learning',
    'aria-label': 'DBLP检索关键词'
  });
  const mode = h('select', {
    'aria-label': 'DBLP发现方式'
  }, ...(data.dblp_snapshots || []).map(s => h('option', {
    value: s.id
  }, s.scope + ' · ' + s.records + '条')), h('option', {
    value: 'api'
  }, '在线关键词检索（可能受来源访问限制）'));
  const limit = h('input', {
    type: 'number',
    min: 1,
    max: 1000,
    value: 100,
    'aria-label': 'DBLP批次数量'
  });
  const sources = sourceChoices(['crossref']);
  const submit = h('button', {
    type: 'submit'
  }, '从DBLP发现论文');
  const form = h('form', {
      class: 'form-stack',
      onSubmit: async event => {
        event.preventDefault();
        submit.disabled = true;
        try {
          await request('/api/admin/discovery', {
            query: query.value,
            limit: Number(limit.value),
            mode: mode.value === 'api' ? 'api' : 'snapshot',
            snapshot: mode.value === 'api' ? '' : mode.value,
            sources: sources.value()
          });
          await refresh();
          notify('DBLP发现任务已保存。');
        } catch (e) {
          notify(e.message, true);
        } finally {
          submit.disabled = false;
        }
      }
    }, h('h2', {}, 'DBLP独立发现'), h('p', {
      class: 'small muted'
    }, '独立从DBLP找论文，按可靠DOI与已有库关联。当前快照仅含人工智能相关目录；在线检索不保证全部覆盖。只记录本批完成，不推进按日完成日期。'),
    h('label', {}, '关键词（快照采用词语交集，推荐英文）', query), h('label', {}, '发现方式与范围', mode), h('details', {}, h('summary', {}, '调整批量与后续补全'), h('label', {}, '本批候选上限', limit), sources.node), submit);
  return [h('section', {
    class: 'panel'
  }, form), ...(data.discovery_jobs || []).map(job => h('section', {
      class: 'panel stack'
    }, h('h3', {}, 'DBLP发现任务#' + job.id),
    h('p', {}, job.query + ' · ' + (job.mode === 'snapshot' ? '本地DBLP快照' : '在线检索') + ' · ' + enrichmentStateLabel(job.state)), h('p', {}, '候选上限' + job.limit_count + '；' + (job.mode === 'snapshot' ? '已扫描索引' : '分页位置') + job.offset),
    h('p', {}, discoveryMessage(job)), job.next_run ? h('p', {}, '最早继续：' + new Date(job.next_run * 1000).toLocaleString('zh-CN', {
      timeZone: 'Asia/Shanghai'
    })) : null,
    job.state !== 'complete' ? button(['paused', 'failed'].includes(job.state) ? '继续发现' : '暂停发现', async () => {
      try {
        await request('/api/admin/discovery-control', {
          job_id: job.id,
          action: ['paused', 'failed'].includes(job.state) ? 'resume' : 'pause'
        });
        await refresh();
      } catch (e) {
        notify(e.message, true);
      }
    }, 'quiet') : null))];
}

/** 任务结果优先展示可读数量，来源批次路径留在服务端审计中。 */
export function discoveryMessage(job) {
  if (job.state === 'complete') {
    try {
      const r = JSON.parse(job.message);
      return '本批已发布' + r.selected + '条目录记录，新增' + r.added + '篇、复用已有身份' + r.existing + '条。属于有界检索，不推进按日完成日期。';
    } catch {}
  }
  return job.message || '等待执行';
}
