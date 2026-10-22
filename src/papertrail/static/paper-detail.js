import {feedbackDialog} from './account.js';
/** 论文阅读与完整引文列表；网络错误和缺失书目直接说明，不生成虚构题名。 */
import {api} from './api.js';
import {h, button, externalLink, openDialog} from './ui.js';

export function referenceCaption(reference) {
  const authors = (reference.authors || []).filter(Boolean);
  return [authors.length ? authors.slice(0, 4).join('、') + (authors.length > 4 ? '等' : '') : '作者信息待补全',
    reference.year || '年份待补全', reference.venue].filter(Boolean).join(' · ');
}

export function publicationLabel(publication) {
  return publication.publication_state === 'published' ? '前往正式发表页面' : '查看DOI记录（版本待核实）';
}

function localLink(label, url) {
  return h('a', {href: url, target: '_blank', rel: 'noopener', class: 'text-link local-paper-link'}, label + ' ↗');
}

export async function showPaperDialog(paper) {
  let detail;
  try { detail = await api.paperDetails(paper.paper_id); }
  catch (error) {
    openDialog('论文详情', h('p', {role: 'alert'}, '读取失败：' + error.message));
    return;
  }
  paper=detail.paper || paper;
  const original = detail.fulltext || {status: 'not_collected'};
  const publication = detail.publication || {};
  const status = original.status === 'complete'
    ? '本地arXiv版本：' + original.pages + '页；版本：' + (original.version || '待确认')
    : original.status === 'unavailable' ? 'arXiv文件当前不可用。' : '本地arXiv文件尚未就绪。';
  let authors;
  try { authors = JSON.parse(paper.authors || '[]').join('、'); } catch { authors = '作者信息待补全'; }
  const references = h('ol', {class: 'reference-list'});
  const progress = h('p', {class: 'small muted', 'aria-live': 'polite'});
  let shown = 0;
  const total = detail.reference_count;
  const append = items => {
    for (const reference of items) {
      references.append(h('li', {}, h('div', {class: 'reference-title'},
        externalLink(reference.title || '书目信息暂缺，查看来源', reference.publication_url || reference.doi || reference.target_source_id)),
        h('p', {class: 'small muted reference-meta'}, referenceCaption(reference))));
      shown++;
    }
    progress.textContent = total == null ? '参考文献信息尚未采集。' : '当前显示' + shown + '/' + total + '条；' + (detail.references_resolved || 0) + '条已取得题名。';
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
    } catch (error) { progress.textContent += '；读取失败：' + error.message; }
    finally { more.disabled = false; }
  }, 'quiet');
  more.hidden = total == null || shown >= total;
  const publicationMessage = publication.download_status === 'complete' ? '公开正式发表版已下载并初步匹配题名，版本类型按来源标注。'
    : publication.download_status === 'unavailable' ? '已发现公开终稿链接，但当前自动下载未成功；可访问正式发表页面。'
    : publication.download_status === 'needs_review' ? '已取得PDF候选，题名仍待核对，暂不标为可用终稿。'
    : publication.publication_state === 'published' ? '已发现正式发表记录，暂未取得公开终稿文件。'
    : '暂未发现可确认的正式发表版。';
  openDialog('论文详情', h('div', {class: 'paper-detail'},
    h('h3', {}, paper.title), paper.has_correction ? h('p',{class:'small muted'},'此记录含管理员核对后的修订，原始来源与修改历史保留。') : null, h('p', {class: 'small muted'}, [paper.year, paper.venue, authors].filter(Boolean).join(' · ')),
    h('h3', {}, '摘要'), h('p', {}, paper.abstract || '摘要暂缺。'),
    h('h3', {}, '论文原文'), h('p', {class: 'reading-note'}, status),
    h('div', {class: 'paper-reading-actions'},
      publication.local_url ? localLink('打开本地正式发表版', publication.local_url) : null,
      original.local_url ? localLink('打开本地arXiv版本', original.local_url) : null,
      publication.publication_url ? externalLink(publicationLabel(publication), publication.publication_url) : null,
      original.pdf_url ? externalLink('arXiv来源', original.pdf_url) : null),
    h('p', {class: 'small muted'}, publicationMessage),
    h('h3', {}, '参考文献'), progress, references, more,
    h('p', {class: 'small muted'}, '书目来自来源数据，arXiv条目尽量按DOI登记信息核对；列表顺序不代表原文中的引用编号。'),
    externalLink('查看元数据来源', paper.source_record_id),
    button('反馈数据问题',()=>feedbackDialog(paper),'quiet')));
}
