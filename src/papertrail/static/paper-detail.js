/** 论文阅读与完整引文列表；来源缺失、等待与下载失败分别解释，不虚构题名。 */
import {citationTaskDialog} from './citation-tasks.js';
import {
  feedbackDialog
} from './account.js';
import {
  api,
  request
} from './api.js';
import {
  h,
  button,
  externalLink,
  openDialog,
  notify
} from './ui.js';
import {
  enrichmentStateLabel,
  stageLabel,
  sourceChoices
} from './enrichment-panel.js';

export function referenceCaption(reference) {
  const authors = (reference.authors || []).filter(Boolean);
  return [authors.length ? authors.slice(0, 4).join('、') + (authors.length > 4 ? '等' : '') : '作者信息待补全',
    reference.year || '年份待补全', reference.venue
  ].filter(Boolean).join(' · ');
}

export function publicationLabel(publication) {
  return publication.publication_state === 'published' ? '前往正式发表页面' : '查看DOI记录（版本待核实）';
}

/** 空列表说明来源覆盖情况，不能从0条推出原文没有参考文献。 */
export function referenceProgress(total, shown, resolved) {
  if (total == null) return '参考文献关系尚未采集，暂不能判断原文的参考文献数量。';
  if (total === 0) return '元数据来源暂未提供参考文献关系；不表示原文没有参考文献。';
  return '当前显示' + shown + '/' + total + '条来源引用关系；' + (resolved || 0) + '条已取得题名。';
}

export function fulltextCaption(original = {}, status) {
  if (original.status === 'complete') return '本地arXiv版本：' + (original.pages || '页数待核对') + (original.pages ? '页' : '') + '；版本：' + (original.version || '待确认');
  if (status) return 'arXiv预印本：' + enrichmentStateLabel(status.state) + (status.reason ? '。' + status.reason : '。');
  if (original.status === 'unavailable') return 'arXiv文件当前不可用，既有下载未成功，可由管理员重试。';
  return '尚未安排arXiv版本补全；可由管理员启动补全任务。';
}

function localLink(label, url) {
  return h('a', {
    href: url,
    target: '_blank',
    rel: 'noopener',
    class: 'text-link local-paper-link'
  }, label + ' ↗');
}

function singlePaperEnrichment(paper) {
  const sources = sourceChoices();
  const submit = button('开始补全这篇论文', async () => {
    if (!sources.value().length) return notify('请至少选择一种补全来源。', true);
    submit.disabled = true;
    try {
      const result = await request('/api/admin/enrichment', {
        paper_ids: [paper.paper_id],
        sources: sources.value(),
        limit: 1,
        only_missing: true
      });
      const id = result.job?.id || result.id || result.job_id;
      document.getElementById('dialog').close();
      notify('补全任务已排队' + (id ? '，编号#' + id : '') + '。可在管理工作台查看逐篇结果。');
    } catch (error) {
      notify(error.message, true);
    } finally {
      submit.disabled = false;
    }
  });
  openDialog('补全这篇论文', h('div', {
      class: 'form-stack'
    }, h('h3', {}, paper.title), sources.node,
    h('p', {
      class: 'small muted'
    }, '只补缺项，不重复下载已有文件。没有找到公开原文或书目时，会记录原因供你查看。'), submit));
}

function classificationPanel(paper) {
  const status = h('p', {class: 'small muted', 'aria-live': 'polite'});
  const classify = button('运行 SciBERT 分类', async () => {
    classify.disabled = true;
    status.textContent = '正在预测主类…';
    try {
      const result = await api.paperClassification(paper.paper_id);
      status.textContent = `预测主类 ${result.code} ${result.label} · ${result.model_version}`;
    } catch (error) {
      status.textContent = error.message;
    } finally {
      classify.disabled = false;
    }
  }, 'quiet');
  if (!paper.abstract?.trim()) {
    classify.disabled = true;
    status.textContent = '补全摘要后可运行分类。';
  }
  return h('section', {}, h('h3', {}, '论文分类'), classify, status);
}

export async function showPaperDialog(paper) {
  let detail, me;
  try {
    [detail, me] = await Promise.all([api.paperDetails(paper.paper_id), request('/api/me').catch(() => ({
      user: null
    }))]);
  } catch (error) {
    openDialog('论文详情', h('p', {
      role: 'alert'
    }, '读取失败：' + error.message));
    return;
  }
  paper = detail.paper || paper;
  const original = detail.fulltext || {
    status: 'not_collected'
  };
  const publication = detail.publication || {};
  const enrichment = detail.enrichment_status || [];
  const status = fulltextCaption(original, enrichment.find(item => item.stage === 'arxiv'));
  let authors;
  try {
    authors = JSON.parse(paper.authors || '[]').join('、');
  } catch {
    authors = '作者信息待补全';
  }
  const references = h('ol', {
    class: 'reference-list'
  });
  const progress = h('p', {
    class: 'small muted',
    'aria-live': 'polite'
  });
  let shown = 0;
  const total = detail.reference_count;
  const append = items => {
    for (const reference of items) {
      references.append(h('li', {}, h('div', {
            class: 'reference-title'
          },
          externalLink(reference.title || '书目信息暂缺，查看来源', reference.publication_url || reference.doi || reference.target_source_id)),
        h('p', {
          class: 'small muted reference-meta'
        }, referenceCaption(reference)),
        h('a',{href:'#graph?'+new URLSearchParams(reference.target_paper_id?{paper:reference.target_paper_id}:{source:reference.target_source_id}),class:'text-link',onClick:()=>document.getElementById('dialog').close()},'查看它的引用关系')));
      shown++;
    }
    progress.textContent = referenceProgress(total, shown, detail.references_resolved);
  };
  append(detail.references || []);
  const more = button('显示全部参考文献', async () => {
    more.disabled = true;
    try {
      while (shown < total) {
        const page = await api.paperReferences(paper.paper_id, shown, 100);
        if (!page.items.length) throw Error('列表已变化，请重新打开论文详情。');
        append(page.items);
      }
      more.hidden = true;
    } catch (error) {
      progress.textContent += '；读取失败：' + error.message;
    } finally {
      more.disabled = false;
    }
  }, 'quiet');
  more.hidden = total == null || shown >= total;
  const publicationStatus = enrichment.find(item => item.stage === 'published');
  const publicationMessage = publication.download_status === 'complete' ? '公开正式发表版已下载并初步匹配题名，版本类型按来源标注。' :
    publication.download_status === 'needs_review' ? '已取得PDF候选，题名仍待核对，暂不标为可用终稿。' :
    publicationStatus ? '公开正式版：' + enrichmentStateLabel(publicationStatus.state) + (publicationStatus.reason ? '。' + publicationStatus.reason : '。') :
    publication.download_status === 'unavailable' ? '已发现公开PDF候选，既有下载未成功；可访问正式发表页面。' :
    publication.publication_state === 'published' ? '已发现正式发表记录，尚未安排公开正式版补全。' :
    '暂未发现可确认的正式发表版，可由管理员检查公开来源。';
  openDialog('论文详情', h('div', {
      class: 'paper-detail'
    },
    h('h3', {}, paper.title), paper.has_correction ? h('p', {
      class: 'small muted'
    }, '此记录含管理员核对后的修订，原始来源与修改历史保留。') : null,
    h('p', {
      class: 'small muted'
    }, [paper.year, paper.venue, authors].filter(Boolean).join(' · ')),
    h('p',{class:'small muted'},dateQualityCaption(detail.date_quality)),
    h('h3', {}, '摘要'), h('p', {}, paper.abstract || '摘要暂缺，来源尚未提供或仍待补全。'),
    classificationPanel(paper),
    h('h3', {}, '论文原文'), h('p', {
      class: 'reading-note'
    }, status),
    h('div', {
        class: 'paper-reading-actions'
      },
      publication.local_url ? localLink('打开本地正式发表版', publication.local_url) : null,
      original.local_url ? localLink('打开本地arXiv版本', original.local_url) : null,
      publication.publication_url ? externalLink(publicationLabel(publication), publication.publication_url) : null,
      original.pdf_url ? externalLink('arXiv来源', original.pdf_url) : null),
    h('p', {
      class: 'small muted'
    }, publicationMessage),
    h('a',{href:'#graph?paper='+encodeURIComponent(paper.paper_id),class:'text-link',onClick:()=>document.getElementById('dialog').close()},'查看引用图 →'),
    ...['outgoing','incoming'].map(direction=>button(direction==='incoming'?'补齐引用它的论文':'补齐它引用的论文',()=>citationTaskDialog({paper_id:paper.paper_id,title:paper.title,year:paper.year,direction}),'quiet')),
    h('h3', {}, '参考文献'), progress, references, more,
    // 主列表供阅读；来源原始条目默认折叠，避免被误认为另一组参考文献。
    h('details', {
        class: 'paper-source-evidence'
      }, h('summary', {}, '来源与核对依据'),
      h('p', {
        class: 'small muted'
      }, '上方展示整理后的参考文献。以下保留来源记录供核对，可能与上方内容重叠，不是额外的一组参考文献。'),
      h('p', {
        class: 'small muted'
      }, '书目来自来源数据，arXiv条目尽量按DOI登记信息核对；列表顺序不代表原文中的引用编号。'),
      externalLink('查看元数据来源', paper.source_record_id),
      crossrefPanel(detail.crossref, paper.paper_id)),
    enrichment.length ? h('details', {
        class: 'paper-enrichment-status'
      }, h('summary', {}, '查看各步骤补全结果'),
      ...enrichment.map(item => h('p', {
        class: 'small'
      }, stageLabel(item.stage) + '：' + enrichmentStateLabel(item.state) + (item.reason ? '；' + item.reason : '')))) : null,
    h('div', {
        class: 'paper-reading-actions'
      }, button('反馈数据问题', () => feedbackDialog(paper), 'quiet'),
      me?.user?.role === 'admin' ? button('补全这篇论文', () => singlePaperEnrichment(paper), 'quiet') : null)));
}


/** 来源核对区内保留原始引文、无DOI条目与完整分页，不作为第二份主列表。 */
function crossrefPanel(data, id) {
  if (data?.total == null) return null;
  const list = h('ol', {
    class: 'reference-list'
  });
  let shown = 0;
  const append = items => {
    for (const item of items) {
      list.append(h('li', {}, item.doi ? externalLink(item.title || item.description, item.doi) : h('span', {}, item.title || item.description), item.title ? h('p', {
        class: 'small muted'
      }, item.description) : null));
      shown++;
    }
  };
  append(data.items || []);
  const count = h('p', {
    class: 'small muted'
  }, 'Crossref来源共' + data.total + '条，已展示' + shown + '条；条目顺序沿用来源，不保证对应PDF编号。');
  const more = button('显示全部Crossref原始条目', async () => {
    more.disabled = true;
    try {
      while (shown < data.total) {
        const page = await request('/api/paper-crossref-references?id=' + id + '&offset=' + shown + '&limit=100');
        if (!page.items.length) throw Error('来源列表已变化，请重开详情');
        append(page.items);
      }
      count.textContent = 'Crossref来源共' + data.total + '条，已全部展示';
      more.hidden = true;
    } catch (e) {
      notify(e.message, true);
    } finally {
      more.disabled = false;
    }
  }, 'quiet');
  more.hidden = shown >= data.total;
  return h('section', {}, h('h4', {}, 'Crossref原始条目'), count, list, more);
}

/** 展示来源可用精度，原始检索日期仅供来源审计。 */
export function dateQualityCaption(value={}) {
  const precision=value.date_precision;
  const label=value.display_date || value.publication_date;
  if (precision==='year') return '发表时间：'+(label||'年份已知')+'；当前仅有年份精度，具体月日未提供或未核实。';
  if (precision==='month') return '发表时间：'+label+'；来源只提供到月份，具体日期未提供。';
  if (precision==='day') return '发表时间：'+label+'；来源已明确提供年月日。';
  const raw=value.source_date || value.source_publication_date;
  if (raw && value.date_status==='possible_year_placeholder') return '发表时间：'+String(raw).slice(0,4)+'年；当前仅有年份精度，具体月日未提供或未核实。';
  return '发表时间精度待确认，具体月日尚未独立核实。';
}
