/** 只绘制服务端提供的文本片段，不把题名/摘要或命中标记当HTML执行。 */
import {h} from './ui.js';
export function highlighted(fragments,fallback='') {
  return fragments?.length ? fragments.map(part=>part.match?h('mark',{},part.text):part.text) : fallback;
}
