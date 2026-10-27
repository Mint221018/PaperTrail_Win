/**
 * 文献清单序列化：输入已固定的条目和范围，返回可下载文本，不访问存储或更改集合。
 * 缺失字段留空；演示标识、工作区或快照身份随文件保留。PDF专题报告不在此实现。
 */
const csvCell = value => {
  let text = String(value ?? '');
  // 引号转义无法阻止表格公式求值；对危险前缀加单引号，使外部题名保持纯文本。
  if (/^[\s]*[=+@-]/.test(text) || /^[\t\r\n]/.test(text)) text = "'" + text;
  return '"' + text.replaceAll('"', '""') + '"';
};
const bibText = value => String(value ?? '').replace(/[\\{}%&#_$~^]/g, char => ({
  '\\': '\\textbackslash{}', '{': '\\{', '}': '\\}', '%': '\\%', '&': '\\&', '#': '\\#',
  '_': '\\_', '$': '\\$', '~': '\\textasciitilde{}', '^': '\\textasciicircum{}',
}[char])).replace(/[\r\n]+/g, ' ');

/** 支持csv和bib，其他格式抛错；不把缺失作者、年份或版本猜测为事实。 */
export function buildBibliography(collection, format) {
  const marker = collection.demo ? '演示数据（虚构论文）' : '真实采集记录';
  if (format === 'csv') {
    const columns = ['论文集', '范围', '工作区或快照', '数据性质', '论文标识', '题名', '年份', '发表场所', '作者', 'DOI', '来源链接', '选定内容版本', '备注'];
    const rows = collection.items.map(p => [collection.name, collection.scope, collection.snapshot, marker,
      p.paper_id, p.title, p.year, p.venue, p.authors, p.doi, p.source_record_id, p.version, p.entry_reason]);
    return {content: '\ufeff' + [columns, ...rows].map(row => row.map(csvCell).join(',')).join('\r\n') + '\r\n',
      mime: 'text/csv;charset=utf-8', extension: 'csv'};
  }
  if (format === 'bib') {
    const header = '@comment{' + bibText([collection.name, collection.scope, collection.snapshot, marker].join('；')) + '}';
    const records = collection.items.map((p, index) => {
      let authors = [];
      try { authors = Array.isArray(p.authors) ? p.authors : JSON.parse(p.authors || '[]'); } catch { /* 无效作者字段留空。 */ }
      const fields = {title: p.title,
        author: Array.isArray(authors) ? authors.map(bibText).join(' and ') : '',
        year: /^\d{4}$/.test(String(p.year)) ? p.year : '', doi: p.doi, url: p.source_record_id,
        note: [marker, collection.snapshot, p.venue, p.version && '选定内容版本' + p.version, p.entry_reason && '备注：'+p.entry_reason].filter(Boolean).join('；')};
      return '@misc{PaperTrail' + (index + 1) + ',\n' + Object.entries(fields).filter(([, value]) => value !== undefined && value !== '')
        .map(([key, value]) => '  ' + key + ' = {' + (key === 'author' ? value : bibText(value)) + '}').join(',\n') + '\n}';
    });
    return {content: [header, ...records].join('\n\n') + '\n', mime: 'text/plain;charset=utf-8', extension: 'bib'};
  }
  throw Error('暂不支持这个导出格式');
}
