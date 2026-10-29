/** 主题流程复用单个对话框；返回时保留原DOM和表单状态，避免丢失已填名称与选择。 */
import {button} from './ui.js';
import {showPaperDialog} from './paper-detail.js';
export function dialogState(){return [...document.getElementById('dialog').children];}
export function restoreDialog(nodes){const d=document.getElementById('dialog');d.replaceChildren(...nodes);if(!d.open)d.showModal();}
export async function topicPaper(paper,label='返回主题'){
  const before=dialogState();await showPaperDialog(paper);
  document.getElementById('dialog').children[0]?.append(button(label,()=>restoreDialog(before),'quiet'));
}
