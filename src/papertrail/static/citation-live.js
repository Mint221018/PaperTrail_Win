/** 只订阅用户已创建任务；串行轮询，离开图页清理，旧响应不能更新新页面。 */
export function watchCitationJob(id,{read,refresh,status,schedule=setTimeout,unschedule=clearTimeout,interval=4000}){
 let stopped=false,timer=null,fingerprint=null;
 async function tick(){
  try{
   const {job}=await read(id);if(stopped)return;status(job);
   const next=JSON.stringify([job.state,job.visited,job.new_edges,job.seen_edges,job.updated]);
   if(next!==fingerprint){const applied=await refresh(job);if(stopped)return;if(applied!==false)fingerprint=next;}
   if(fingerprint===next&&['complete','completed_with_gaps','cancelled'].includes(job.state)){stopped=true;return;}
  }catch(problem){if(!stopped)status(null,problem);}
  if(!stopped)timer=schedule(tick,interval);
 }
 void tick();return ()=>{stopped=true;if(timer!=null)unschedule(timer);};
}
