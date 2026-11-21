/** 主题流程复用单个对话框；返回时保留原DOM和表单状态，避免丢失已填名称与选择。 */
import {button} from './ui.js';
import {showPaperDialog} from './paper-detail.js';
export function dialogState() {
  const dialog = document.getElementById('dialog');
  const active = document.activeElement;
  return {
    nodes: [...dialog.children],
    scrollTop: dialog.scrollTop,
    focus: active && dialog.contains(active) ? active : null,
  };
}
export function restoreDialog(state) {
  const dialog = document.getElementById('dialog');
  dialog.replaceChildren(...state.nodes);
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = state.scrollTop;
  state.focus?.focus({preventScroll:true});
}
export async function topicPaper(paper,label='返回主题'){
  const before=dialogState();await showPaperDialog(paper);
  document.getElementById('dialog').children[0]?.append(button(label,()=>restoreDialog(before),'quiet'));
}
