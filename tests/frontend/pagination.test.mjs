import test from 'node:test';
import assert from 'node:assert/strict';
import {pageNavigation} from '../../src/papertrail/static/pagination.js';
class Element{
 constructor(tag){this.tag=tag;this.children=[];this.attributes={};this.listeners={};this.value='';}
 setAttribute(k,v){this.attributes[k]=v;if(k==='value')this.value=String(v);}
 addEventListener(k,v){this.listeners[k]=v;}append(c){this.children.push(c);}
}
const all=n=>[n,...n.children.flatMap(all)];
const text=n=>all(n).filter(x=>x.tag==='#text').map(x=>x.text).join('');
function setup(fn){const saved={Node:globalThis.Node,document:globalThis.document};globalThis.Node=Element;globalThis.document={createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('#text'),{text:String(t)})};try{fn();}finally{Object.assign(globalThis,saved);}}

test('页码跳转换算offset，不更改调用方筛选，末页上限正确',()=>setup(()=>{
 const offsets=[],node=pageNavigation(604047,10,10,(offset,info)=>offsets.push([offset,info]));
 const input=all(node).find(n=>n.tag==='input'),form=all(node).find(n=>n.tag==='form');
 assert.match(text(node),/第2\/60405页/);assert.equal(input.attributes.max,60405);
 input.value='60405';form.listeners.submit({preventDefault(){}});assert.deepEqual(offsets,[[604040,{jump:true}]]);
}));
test('无效或超范围页码不触发请求，当前页不重复读取',()=>setup(()=>{
 const offsets=[],node=pageNavigation(21,10,10,x=>offsets.push(x));
 const input=all(node).find(n=>n.tag==='input'),form=all(node).find(n=>n.tag==='form');
 for(const value of ['0','4','1.5','-1','abc','']){input.value=value;form.listeners.submit({preventDefault(){}});}
 assert.deepEqual(offsets,[]);assert.match(all(node).find(n=>n.attributes.role==='alert').textContent,/1至3/);
 input.value='2';form.listeners.submit({preventDefault(){}});assert.deepEqual(offsets,[]);
}));
test('空结果禁用跳转和翻页，边界页按钮不越界',()=>setup(()=>{
 const empty=pageNavigation(0,0,10,()=>{});assert.ok(all(empty).filter(n=>n.tag==='button').every(n=>n.disabled||n.attributes.disabled));
 const last=pageNavigation(21,20,10,()=>{});const buttons=all(last).filter(n=>n.tag==='button');assert.equal(buttons.find(n=>text(n)==='下一页').disabled,true);
}));
