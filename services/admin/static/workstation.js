'use strict';
let stationEpoch=0, station={};
function resetStation(){
  clearTimeout(station.timer);
  stationEpoch++;
  station={layer:'process',hours:'1',q:'',end:'',group:'project',message:'',error:''};
}
resetStation();

const stationKinds={test:'普通测试',build:'重型编译',pack:'打包',backup:'备份和恢复'};
const stationTabs={overview:'运行概览',queue:'任务队列',history:'读写历史',policy:'资源策略'};
const stationLabels={tests:'普通测试并发数',low:'暂停重型任务 · GiB',stop:'暂停全部任务 · GiB',warn:'磁盘响应告警 · ms',
  build:'暂停编译和打包 · ms',heavy:'暂停重型任务 · ms',pressure:'磁盘完全阻塞 · %',usage:'分区使用告警 · %'};
const stationTime=t=>t?new Date(t*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'—';
function stationSize(n){
  if(n==null)return '—';
  let u=0;
  while(n>=1024&&u<4){n/=1024;u++;}
  return n.toFixed(u?1:0)+' '+['B','KiB','MiB','GiB','TiB'][u];
}
function stationStats(r){
  return `<td>${stationSize(r.wr)}<small>读 ${stationSize(r.rd)}</small></td><td>${r.cpu==null?'—':r.cpu.toFixed(2)+' 秒'}<small>${stationSize(r.peak)}</small></td>`;
}
function stationOverview(d){
  const s=d.sample;
  if(!s.coverage)return '<p class="empty">等候首次采样</p>';
  const metric=(label,value,more)=>`<div><small>${label}</small><strong>${value}</strong><small>${more}</small></div>`;
  const running=d.jobs.filter(j=>j.status==='running'), waiting=d.jobs.filter(j=>j.status==='waiting');
  const stat=panel('主机负载',`每 10 秒采样 · ${esc(s.device)} · ${stationTime(s.at)}`,`<div class="station-stats">
    ${metric('可用内存',stationSize(s.free),`CPU 使用率 ${s.cpu}%`)}
    ${metric('平均磁盘响应',s.ready?s.latency.toFixed(2)+' ms':'计算中',`近一分钟完全阻塞 ${s.psi}%`)}
    ${metric('磁盘写入',s.seconds?stationSize(s.wr/s.seconds)+'/s':'计算中','待写回 '+stationSize(s.dirty))}
    ${metric('数据分区',s.disks['/data']+'%',`系统分区 ${s.disks['/']}%`)}</div>`);
  const slots=Object.entries(stationKinds).map(([key,label])=>{
    const live=running.filter(j=>j.kind===key);
    const full=key==='test'?live.length>=d.policy.tests:running.some(j=>j.kind!=='test');
    return `<li><strong>${label}</strong><span>${live.length} 执行中</span>${d.blocked[key]?badge(esc(d.blocked[key]),'warn'):full?badge('新任务排队','blue'):badge('可接收','good')}</li>`;
  });
  return stat+panel('任务调度',`正在执行 ${running.length} 项 · 等待 ${waiting.length} 项 · 编译、打包和备份共用一个名额`,
    `<ul class="station-slots">${slots.join('')}</ul>`)+`<p class="muted">本次可读取 ${s.coverage.visible} / ${s.coverage.total} 个进程，另有 ${s.coverage.services} 个服务控制组。只限制已接入队列的任务。</p>`;
}
function stationQueue(d){
  const states={running:'执行中',waiting:'排队中',interrupted:'已中断',failed:'失败',done:'完成'};
  return panel('任务队列','显示最近 100 项。读写量、CPU 用时和单进程峰值在任务结束后记录。',
    table(['项目 / 来源','进度 / 时间','写入 / 读取','CPU / 内存'],d.jobs.map(j=>`<tr>
      <td><strong>${esc(j.project)}</strong><small>${stationKinds[j.kind]} · ${esc(j.source)}</small><small>${esc(j.id.slice(0,10))}</small></td>
      <td>${badge(states[j.status],j.status==='done'?'good':j.status==='running'?'blue':'warn')} ${esc(j.reason)}
        <small>提交 ${stationTime(j.created)}</small>${j.started?`<small>开始 ${stationTime(j.started)}</small>`:''}
        ${j.ended?`<small>结束 ${stationTime(j.ended)} · 退出码 ${j.code??'未知'}</small>`:''}</td>
      ${stationStats(j)}</tr>`)));
}
function stationHistory(d){
  const options=(key,items)=>Object.entries(items).map(([k,label])=>`<option value="${k}" ${(station.pending||station)[key]===k?'selected':''}>${label}</option>`).join('');
  const filters=`<form id="station-filter" class="station-form">
    <label>统计范围<select name="layer">${options('layer',{process:'进程采样',service:'容器和系统服务',job:'已结束的任务'})}</select></label>
    <label>分组<select name="group">${options('group',{project:'项目汇总',actor:'查看明细'})}</select></label>
    <label>时间跨度<select name="hours">${options('hours',{1:'1 小时',6:'6 小时',24:'24 小时',168:'7 天'})}</select></label>
    <label>截至北京时间<input type="datetime-local" name="end" value="${esc((station.pending||station).end)}"></label>
    <label>查找<input type="search" name="q" maxlength="80" value="${esc((station.pending||station).q)}" placeholder="项目、进程或来源"></label>
    <button type="submit" class="primary">查询</button></form>`;
  const h=d.history;
  let body='';
  if(h){
    const rows=station.group==='actor'?h.rows:h.projects;
    const max=Math.max(1,...h.trend.map(r=>r.wr||0));
    const notes={process:'按工作目录和任务匹配项目。采样可能遗漏短进程，父进程可能包含子进程读写。',
      service:'按物理盘统计系统服务和容器。容器按 Compose 项目归类。',job:'按结束时间统计前台命令及其已回收子进程的块读写。'};
    body=`<div class="station-trend"><strong>整盘写入 ${stationSize(h.device.wr)} · 读取 ${stationSize(h.device.rd)}</strong>
      <p class="muted">整盘总量不受查找条件影响。三种统计范围可能重叠，请分别查看。</p>
      ${h.trend.length?`<details><summary>查看匹配的写入时段 · 每 ${h.step/60} 分钟汇总</summary><ol>${h.trend.slice().reverse().map(r=>`<li>
        <span>${stationTime(r.bucket)}</span><meter min="0" max="${max}" value="${r.wr||0}"></meter>${stationSize(r.wr)}</li>`).join('')}</ol></details>`:''}
      <p class="muted">${notes[station.layer]} 显示写入最多的 100 项。</p></div>`+
      table(['项目'+(station.group==='actor'?' / 明细':''),'写入 / 读取','CPU / 内存峰值'],rows.map(r=>`<tr>
        <td><strong>${esc(r.project)}</strong>${r.actor?`<small>${esc(r.actor)}</small>`:''}</td>${stationStats(r)}</tr>`));
  }
  return panel('读写历史',`最早采样 ${stationTime(d.since)} · 按分钟汇总，最多保留 7 天`,filters+body);
}
function stationPolicy(d){
  const controls=Object.entries(stationLabels).map(([key,label])=>{
    const [min,max]=d.limits[key];
    return `<label>${label}<input name="${key}" type="number" required min="${min}" max="${max}" value="${esc((station.draft||d.policy)[key])}"></label>`;
  });
  return panel('资源策略','开发任务合计上限为 32 GiB 内存、全机 70% CPU。重型任务同时最多一个。Go 默认使用 4 核、并行度 4。',
    `<form id="station-policy"><fieldset class="station-form" ${d.writable&&!station.saving?'':'disabled'}>${controls.join('')}</fieldset>
    <div class="station-note">内存按当前可用量判断。磁盘响应连续三次超限才触发保护，完全阻塞按最近一分钟判断。分区超限仅告警。调整只影响新任务和排队中的任务。</div>
    <div class="station-actions">${d.writable?`<button type="button" data-station-discard ${station.saving?'disabled':''}>重新读取</button>
      <button class="primary" type="submit" ${station.saving?'disabled':''}>${station.saving?'保存中…':'保存策略'}</button>`:'当前为只读模式'}</div></form>`);
}
function renderStation(){
  if(!loggedIn||current!=='workstation')return;
  const view=moduleViews.workstation,d=station.data;
  const alerts=[station.error,...(d?.alerts||[])].filter(Boolean);
  let body='<p class="empty">正在读取工作站状态…</p>';
  if(d?.enabled===false)body='<p class="empty">当前主机未启用资源调度</p>';
  else if(d)body=({overview:stationOverview,queue:stationQueue,history:stationHistory,policy:stationPolicy})[view](d);
  else if(station.error)body='<p class="empty">请检查采集状态后重试。</p>';
  const selected=document.activeElement?.id;
  $('content').innerHTML=`<div class="station"><div class="intro"><p class="muted">北京时间 · ${stationTime(d?.at)}</p>
    <button data-station-refresh ${station.busy||station.saving?'disabled':''}>${station.busy?'读取中…':'刷新记录'}</button></div>
    ${alerts.length?`<p class="station-alert" role="alert">${alerts.map(esc).join(' · ')}</p>`:''}
    ${station.message?`<p role="status">${esc(station.message)}</p>`:''}
    ${verticalTabs('workstation','资源调度',Object.entries(stationTabs).map(([key,label])=>({key,label})),view,body)}</div>`;
  if(selected?.startsWith('view-workstation-'))$(selected)?.focus({preventScroll:true});
  if(!station.busy&&!station.error&&(!d||(view==='history'&&d.enabled&&!d.history)))loadStation();
  else if(!station.timer&&!station.busy)station.timer=setTimeout(stationTick,15000);
}
async function loadStation(){
  if(!loggedIn||current!=='workstation'||station.busy||station.saving)return;
  const epoch=stationEpoch;
  const params=new URLSearchParams({hours:station.hours,layer:station.layer,q:station.q});
  if(moduleViews.workstation==='history')params.set('history','1');
  if(station.end)params.set('end',Math.floor(Date.parse(station.end+ '+08:00')/1000));
  clearTimeout(station.timer);
  station.timer=null;
  station.busy=true;
  station.error='';
  renderStation();
  try{
    const data=await api('resources/workstation?'+params);
    if(epoch===stationEpoch)station.data=data;
  }catch(error){if(epoch===stationEpoch)station.error=error.message;}
  finally{
    if(epoch===stationEpoch){
      station.busy=false;
      renderStation();
    }
  }
}
function stationTick(){
  station.timer=null;
  if(current!=='workstation'||!loggedIn)return;
  if(!document.hidden&&['overview','queue'].includes(moduleViews.workstation)&&!document.activeElement?.closest('.station input,.station select'))loadStation();
  else station.timer=setTimeout(stationTick,15000);
}
document.addEventListener('input',e=>{
  if(e.target.form?.id==='station-filter')station.pending=Object.fromEntries(new FormData(e.target.form));
  if(e.target.form?.id==='station-policy'){
    if(!station.draft)station.previous=station.data.policy;
    station.draft=Object.fromEntries(new FormData(e.target.form));
    station.message='';
  }
});
document.addEventListener('click',e=>{
  if(e.target.closest('[data-station-discard]')){station.draft=null;station.previous=null;station.message='';loadStation();}
  if(e.target.closest('[data-station-refresh]')){
    if(moduleViews.workstation==='history'&&station.pending){Object.assign(station,station.pending);station.pending=null;}
    loadStation();
  }
});
document.addEventListener('submit',async e=>{
  if(e.target.id==='station-filter'){
    e.preventDefault();
    if(station.busy)return;
    Object.assign(station,Object.fromEntries(new FormData(e.target)));
    station.pending=null;
    loadStation();
    return;
  }
  if(e.target.id!=='station-policy')return;
  e.preventDefault();
  if(station.saving||station.busy||!station.data?.writable)return;
  const epoch=stationEpoch;
  const policy=Object.fromEntries(Array.from(new FormData(e.target),([k,v])=>[k,Number(v)]));
  const previous=station.previous||station.data.policy;
  station.saving=true;station.error='';station.message='';renderStation();
  try{
    await api('resources/workstation/policy',{policy,previous});
    if(epoch!==stationEpoch)return;
    station.draft=null;station.previous=null;station.message='策略已保存';
    station.data.policy=policy;
  }catch(error){if(epoch===stationEpoch)station.error=error.message;}
  finally{
    if(epoch===stationEpoch){station.saving=false;if(station.error)renderStation();else loadStation();}
  }
});
