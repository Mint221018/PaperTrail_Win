/** 有总数的分页入口；目标页换算成offset，筛选和选择状态仍由调用方维护。 */
import {h,button} from './ui.js';

export function pageNavigation(total, offset, limit, navigate) {
  const pages=Math.ceil(total/limit),current=Math.floor(offset/limit)+1;
  const previous=button('上一页',()=>navigate(Math.max(0,offset-limit)),'quiet');
  const next=button('下一页',()=>navigate(offset+limit),'quiet');
  previous.disabled=offset===0;next.disabled=offset+limit>=total;
  const target=h('input',{type:'number',min:1,max:Math.max(1,pages),step:1,value:Math.min(current,pages||1),disabled:!pages,'aria-label':'跳转页码',inputmode:'numeric'});
  const error=h('span',{class:'pagination-error',role:'alert'});
  const jump=h('form',{class:'page-jump',novalidate:true,onSubmit:event=>{
    event.preventDefault();
    const value=String(target.value).trim(),page=Number(value);
    if(!/^[1-9]\d*$/.test(value)||!Number.isSafeInteger(page)||page>pages){
      error.textContent=pages?'请输入1至'+pages+'之间的整数页码。':'当前没有可跳转的结果。';return;
    }
    error.textContent='';
    if(page!==current)return navigate((page-1)*limit, {jump:true});
  }},h('label',{},'跳至',target),h('span',{},'页'),h('button',{type:'submit',class:'quiet',disabled:!pages},'跳转'),error);
  return h('nav',{class:'pagination','aria-label':'论文结果分页'},previous,
    h('span',{class:'page-position'},total?'第'+current+'/'+pages+'页':'暂无结果'),jump,next);
}
