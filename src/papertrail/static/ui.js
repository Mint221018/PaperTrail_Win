/** DOM构建工具：所有外部题名、摘要和用户输入都作为文本节点展示。 */
export function h(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key.startsWith('on')) node.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key === 'class') node.className = value;
    else if (value !== false && value !== undefined && value !== null) node.setAttribute(key, value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}
export const pill = (text, kind = '') => h('span', {class: 'pill ' + kind}, text);
export const button = (text, onClick, kind = '') => h('button', {type: 'button', class: kind, onClick}, text);
export function externalLink(text, url) {
  try {
    const parsed = new URL(url);
    if (!['https:', 'http:'].includes(parsed.protocol)) return h('span', {}, '来源链接待补充');
    return h('a', {href: parsed.href, target: '_blank', rel: 'noopener noreferrer', class: 'text-link'}, text + ' ↗');
  } catch { return h('span', {}, '来源链接待补充'); }
}
export function openDialog(title, content) {
  const dialog = document.getElementById('dialog');
  dialog.replaceChildren(h('div', {class: 'dialog-heading'}, h('h2', {id:'dialog-title'}, title),
    button('关闭', () => dialog.close(), 'quiet')), content);
  dialog.setAttribute('aria-labelledby', 'dialog-title');
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
let toastTimer;
export function notify(text, error = false) {
  const toast = document.getElementById('toast');
  toast.textContent = text;
  toast.className = error ? 'toast error' : 'toast';
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, error ? 6500 : 3600);
  toastTimer?.unref?.();
}

/** 管理列表共用真实表头。kind 控制窄屏列，内容由现有文本节点和操作组成。 */
export function adminTable(label, columns, rows, empty = '暂无记录。') {
  if (!rows.length) return h('p', {class:'admin-empty'}, empty);
  return h('div', {class:'admin-table-frame'},
    h('table', {class:'admin-table','aria-label':label},
      h('thead', {}, h('tr', {}, columns.map(([title, kind]) =>
        h('th', {scope:'col',class:kind ? 'admin-col-'+kind : null}, title)))),
      h('tbody', {}, rows.map(cells => h('tr', {}, cells.map((content, index) => {
        const kind = columns[index][1];
        return h('td', {class:kind ? 'admin-col-'+kind : null}, content);
      }))))));
}
