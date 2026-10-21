/** 原型浏览器状态仓储；键空间隔离，演示快照绝不调用真实论文集API。 */
import {initialDemo, validateDemo} from './prototype-model.js';
const DEMO_KEY = 'papertrail.prototype.demo.v1';
const NOTES_KEY = 'papertrail.prototype.collection-notes.v1';

export function readDemo() {
  try {
    const saved = JSON.parse(localStorage.getItem(DEMO_KEY));
    return validateDemo(saved) ? saved : initialDemo();
  } catch { return initialDemo(); }
}
export function writeDemo(value) {
  if (!validateDemo(value)) throw Error('演示状态无效，未保存');
  localStorage.setItem(DEMO_KEY, JSON.stringify(value));
}
export function collectionNotes(id) {
  try { return JSON.parse(localStorage.getItem(NOTES_KEY) || '{}')[id] || {}; }
  catch { return {}; }
}
export function writeCollectionNotes(id, value) {
  let notes;
  try { notes = JSON.parse(localStorage.getItem(NOTES_KEY) || '{}'); } catch { notes = {}; }
  if (!notes || Array.isArray(notes) || typeof notes !== 'object') notes = {};
  notes[id] = value;
  localStorage.setItem(NOTES_KEY, JSON.stringify(notes));
}
