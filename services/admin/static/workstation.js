'use strict';
let stationEpoch=0, station={};
function resetStation(){
  clearTimeout(station.timer);
  stationEpoch++;
  station={queue:stationDefaults('queue'),history:stationDefaults('history'),pending:{},message:'',error:''};
}

const stationKinds={test:'普通测试',build:'重型编译',pack:'打包',backup:'备份和恢复'};
const stationTabs={queue:'任务队列',history:'资源用量',policy:'调度设置'};
const stationSettings={policy:'全局限制',nodes:'构建节点',projects:'项目策略',coverage:'接入核对'};
const stationNarrow=window.matchMedia('(max-width:900px)');
function stationOrientation(){
  document.querySelector('.station [role=tablist]')?.setAttribute('aria-orientation',stationNarrow.matches?'horizontal':'vertical');
}
stationNarrow.addEventListener('change',stationOrientation);
function stationFrame(view,body){
  const active=Object.hasOwn(stationSettings,view)?'policy':view;
  const settings=active==='policy'?`<nav class="ws-settings" aria-label="调度设置">${Object.entries(stationSettings).map(([key,label])=>
    `<a href="#workstation/${key}" ${view===key?'aria-current="page"':''}>${label}</a>`).join('')}</nav>`:'';
  return verticalTabs('workstation','任务调度',Object.entries(stationTabs).map(([key,label])=>({key,label})),active,
    `<div data-station-screen="${view}">${settings}${body}</div>`);
}
// Detail routes use an exact scheduler id. The normal list's filters and page remain intact.
function stationLinkedJob(){
  return /^#(?:workstation\/queue|temporary\/report)\/([a-zA-Z0-9_.-]{1,80})$/.exec(location.hash)?.[1]||'';
}
function stationDetail(d,id){
  const j=d.jobs.find(job=>job.id===id);
  const back='<a href="#workstation/queue">← 返回任务队列</a>';
  if(!j)return panel('找不到来源任务',esc(id),`<p class="station-note">历史任务可能已过期，请核对任务编号。</p>`,back);
  const facts=[['项目组',teamName(d.org,j.project_id)],['任务编号',j.id],['类型与来源',stationKinds[j.kind]+' · '+j.source],
    ['提交时间',stationTime(j.created)],['开始时间',stationTime(j.started)],['结束时间',stationTime(j.ended)],
    ['退出码',j.code??'—'],['写入 / 读取',stationSize(j.wr)+' / '+stationSize(j.rd)],
    ['CPU 用时',j.cpu==null?'—':j.cpu.toFixed(2)+' 秒'],['单进程内存峰值',stationSize(j.peak)]];
  return panel(esc(stationProject(d.names,j.project_id)),stationStates[j.status],`
    ${j.reason?`<p class="station-note">${j.status==='waiting'?'等待原因':'任务说明'} · ${esc(j.reason)}</p>`:''}
    <dl class="ws-detail">${facts.map(([label,value])=>`<dt>${label}</dt><dd>${esc(String(value))}</dd>`).join('')}</dl>
    <div class="station-actions"><a href="#temporary/report/${esc(id)}">查看关联目录 →</a></div>`,back);
}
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
  const metric=(label,value,more)=>`<div><small>${label}</small><strong>${value}</strong><small>${more}</small></div>`;
  const count=(status,kind)=>d.live.filter(r=>r.status===status&&(!kind||r.kind===kind)).reduce((n,r)=>n+r.n,0);
  const running=count('running'), waiting=count('waiting');
  const stat=!s?.coverage?'<p class="empty">等候首次采样</p>':panel('主机负载',`每 10 秒采样 · ${esc(s.device)} · ${stationTime(s.at)}`,`<div class="station-stats">
    ${metric('可用内存',stationSize(s.free),`CPU 使用率 ${s.cpu}%`)}
    ${metric('平均磁盘响应',s.ready?s.latency.toFixed(2)+' ms':'计算中',`近一分钟完全阻塞 ${s.psi}%`)}
    ${metric('磁盘写入',s.seconds?stationSize(s.wr/s.seconds)+'/s':'计算中','待写回 '+stationSize(s.dirty))}
    ${metric('磁盘最高占用',Math.max(...Object.values(s.disks))+'%',Object.entries(s.disks).map(([p,v])=>esc(p)+' '+v+'%').join(' · '))}</div>`);
  const slots=Object.entries(stationKinds).map(([key,label])=>{
    const live=count('running',key);
    const full=key==='test'?live>=d.policy.tests:running>count('running','test');
    return `<li><strong>${label}</strong><span>${live} 执行中</span>${d.blocked?.[key]?badge(esc(d.blocked[key]),'warn'):full?badge('新任务排队','blue'):badge('有空位','good')}</li>`;
  });
  const shortcut=(key,label,value)=>`<button data-queue-status="${key}" aria-pressed="${station.shortcut?.key===key}" type="button">${label}<strong>${value??'—'}</strong></button>`;
  return `<div class="ws-live" aria-label="全站任务">
    ${shortcut('running','执行中',running)}${shortcut('waiting','排队中',waiting)}${shortcut('failed','近 24 小时失败',d.failed_24h)}
    <details><summary>主机负载与并发</summary><div>${stat}
      <p class="station-note">编译、打包和备份共用一个名额。新任务还需满足节点和项目策略。</p>
      <ul class="station-slots">${slots.join('')}</ul>
      ${s?.coverage?`<p class="station-note">读取到 ${s.coverage.visible} / ${s.coverage.total} 个进程和 ${s.coverage.services} 个服务控制组。只限制已接入的任务。</p>`:''}</div></details></div>`;
}
const stationStates={running:'执行中',waiting:'排队中',interrupted:'已中断',failed:'失败',done:'完成'};
const stationDefaults=view=>view==='queue'
  ? {page:1,size:20,team:'',period:'all',status:'',kind:'',source:'',projects:[],search:'',from:'',to:''}
  : {page:1,size:20,team:'',group:'project',layer:'process',hours:'1',end:'',q:'',sort:'wr',direction:'desc',focus:''};
function stationProject(names,id){
  return Object.hasOwn(names,id)&&names[id]!==id?names[id]+' · '+id:id;
}
resetStation();
function stationSelect(field,title,choices,value){
  return `<label>${title}<select name="${field}">${Object.entries(choices).map(([v,label])=>
    `<option value="${esc(v)}" ${String(value)===v?'selected':''}>${esc(label)}</option>`).join('')}</select></label>`;
}
function stationPager(p){
  return `<div class="ws-pager"><span role="status">共 ${p.total} 项 · 第 ${p.page} / ${p.pages} 页</span>
    <div><select aria-label="每页条数" data-station-size>${[20,50,100].map(n=>`<option value="${n}" ${n===p.size?'selected':''}>${n} 条 / 页</option>`).join('')}</select>
    <button data-station-page="1" ${p.page===1?'disabled':''}>首页</button>
    <button data-station-page="${p.page-1}" ${p.page===1?'disabled':''}>上一页</button>
    <button data-station-page="${p.page+1}" ${p.page===p.pages?'disabled':''}>下一页</button>
    <button data-station-page="${p.pages}" ${p.page===p.pages?'disabled':''}>末页</button></div></div>`;
}
const stationActions=`<div class="ws-buttons"><button class="primary" type="submit">查询</button><button type="button" data-station-reset>重置</button></div>`;
function stationQueue(d){
  const p=d.queue, f=station.pending.queue||station.queue;
  const select=(key,label,options)=>stationSelect(key,label,{'':'全部'+label,...options},f[key]);
  const options=[...new Set([...p.projects,...f.projects])].filter(id=>matchesTeam(d.org,id,f.team));
  const applied=station.queue;
  const scope=[applied.search,applied.team&&teamOptions(d.org)[applied.team],applied.projects.map(id=>d.names[id]||id).join('、'),
    stationStates[applied.status],stationKinds[applied.kind],applied.source,({today:'今天','24h':'近 24 小时提交','7d':'近 7 天提交',custom:'自定义时间'})[applied.period]].filter(Boolean);
  const toggle=`<button data-queue-filters aria-controls="station-queue" aria-expanded="${!!station.queueFilters}">${station.queueFilters?'收起筛选':'筛选任务'}</button>`;
  const filters=`<form id="station-queue" class="station-form ws-filters" ${station.queueFilters?'':'hidden'}>
    <label class="ws-wide">查找<input type="search" name="search" value="${esc(f.search)}" maxlength="100" placeholder="项目名称、标识或任务编号"></label>
    ${stationSelect('team','项目组',teamOptions(d.org),f.team)}
    <div class="ws-choose"><span>项目</span><details><summary>${f.projects.length?f.projects.length===1?esc(stationProject(d.names,f.projects[0])):'已选 '+f.projects.length+' 个项目':'全部项目'}</summary>
      <div class="ws-options"><input type="search" aria-label="搜索项目" placeholder="搜索项目" data-project-search>
      <button type="button" data-clear-projects>清空选择</button>
      <div>${options.map(id=>`<label><input type="checkbox" name="project" value="${esc(id)}" ${f.projects.includes(id)?'checked':''}>${esc(stationProject(d.names,id))}</label>`).join('')}</div>
      <button type="button" data-choose-done>完成</button></div></details></div>
    ${select('status','状态',stationStates)}
    ${select('kind','类型',stationKinds)}
    ${select('source','来源',Object.fromEntries([...new Set([...p.sources,f.source])].filter(Boolean).map(s=>[s,s])))}
    ${stationSelect('period','提交时间',{'all':'全部时间',today:'今天','24h':'最近 24 小时','7d':'最近 7 天',custom:'自定义'},f.period)}
    ${['from','to'].map((k,i)=>`<label class="ws-range" ${f.period==='custom'?'':'hidden'}>${i?'结束':'开始'} · 北京时间<input type="datetime-local" name="${k}" value="${esc(f[k])}" ${f.period==='custom'?'required':'disabled'}></label>`).join('')}
    ${stationActions}</form>`;
  const rows=d.jobs.map(j=>`<tr>
    <td><strong>${esc(stationProject(d.names,j.project_id))}</strong>${j.project_id!==j.project?`<small>原标识 · ${esc(j.project)}</small>`:''}
      <small>${esc(teamName(d.org,j.project_id))} · ${stationKinds[j.kind]} · ${esc(j.source)}</small><small title="${esc(j.id)}">${esc(j.id.slice(0,10))}</small>
      <a href="#workstation/queue/${esc(j.id)}">任务详情</a></td>
    <td>${badge(stationStates[j.status],j.status==='done'?'good':j.status==='running'?'blue':j.status==='failed'?'bad':'warn')} ${esc(j.reason)}
      <small>提交 ${stationTime(j.created)}</small>${j.started?`<small>开始 ${stationTime(j.started)}</small>`:''}
      ${j.ended?`<small>结束 ${stationTime(j.ended)} · 退出码 ${j.code??'未知'}</small>`:''}</td>
    ${stationStats(j)}</tr>`);
  const context=scope.length?esc(scope.join(' · ')):'执行中与排队中优先，任务结束后记录用量';
  return stationOverview(d)+panel('任务队列',`共 ${p.total} 项 · ${context}${station.pending.queue?'（筛选尚未应用）':''}`,
    filters+(rows.length?table(['项目 / 来源','进度 / 时间','写入 / 读取','CPU / 内存'],rows):'<p class="empty">没有匹配的任务，请调整筛选条件。</p>')+stationPager(p),toggle);
}
function stationHistory(d){
  const f=station.pending.history||station.history,active=station.history,h=d.history;
  const select=(key,label,options)=>stationSelect(key,label,options,f[key]);
  const filters=`<form id="station-filter" class="station-form ws-filters">
    ${select('layer','统计范围',{process:'进程采样',service:'容器和系统服务',job:'已结束的任务'})}
    ${select('team','项目组',teamOptions(d.org))}
    ${select('group','分组',{team:'项目组汇总',project:'项目汇总',actor:'查看明细'})}
    ${select('hours','时间跨度',{1:'1 小时',6:'6 小时',24:'24 小时',168:'7 天'})}
    <label>截至北京时间<input type="datetime-local" name="end" value="${esc(f.end)}"></label>
    <label class="ws-wide">查找<input type="search" name="q" maxlength="80" value="${esc(f.q)}" placeholder="项目、进程或来源"></label>
    ${select('sort','排序依据',{wr:'写入量',rd:'读取量',cpu:'CPU 用时',peak:'内存峰值'})}
    ${select('direction','顺序',{desc:'从高到低',asc:'从低到高'})}
    ${stationActions}</form>`;
  const rows=active.group==='actor'?h.rows:h.projects;
  const max=Math.max(1,...h.trend.map(r=>r.wr||0));
  const notes={process:'进程采样可能遗漏短进程，父进程可能包含子进程读写。',service:'容器按 Compose 项目归类，系统服务按物理盘统计。',job:'按任务结束时间统计，包含已回收子进程的块读写。'};
  const focus=active.focus?`<div class="ws-focus"><strong>${esc(stationProject(d.names,active.focus))}</strong>
    <button data-history-layer="process">进程明细</button><button data-history-layer="job">任务明细</button><button data-history-back>返回汇总</button></div>`:station.teamReturn?'<div class="ws-focus"><button data-team-back>返回项目组汇总</button></div>':'';
  const head=`<div class="station-trend"><strong>整盘写入 ${stationSize(h.device.wr)} · 读取 ${stationSize(h.device.rd)}</strong>
    <small>截至 ${stationTime(h.end)} · 整盘总量不受筛选和翻页影响。三种统计范围可能重叠，请分别查看。</small>
    ${h.trend.length?`<details><summary>查看匹配的写入时段 · 每 ${h.step/60} 分钟汇总</summary><ol>${h.trend.slice().reverse().map(r=>`<li>
      <span>${stationTime(r.bucket)}</span><meter min="0" max="${max}" value="${r.wr||0}"></meter>${stationSize(r.wr)}</li>`).join('')}</ol></details>`:''}
    <small>${notes[active.layer]}</small></div>`;
  const list=rows.length?table([active.group==='team'?'项目组':'项目'+(active.group==='actor'?' / 明细':''),'写入 / 读取','CPU / 内存峰值'],rows.map(r=>{
    if(active.group==='team'){
      const title=d.org.groups[r.project]?.name||'未分组';
      return `<tr><td><button class="ws-link" data-team-focus="${esc(r.project)}">${esc(title)} →</button>${r.jobs?`<small>已结束 ${r.jobs} 个任务</small>`:''}</td>${stationStats(r)}</tr>`;
    }
    const name=esc(stationProject(d.names,r.project));
    const label=active.group==='actor'?`<strong>${name}</strong><small>${esc(r.actor)}</small>`:
      `<button class="ws-link" data-history-focus="${esc(r.project)}">${name} →</button>`;
    return `<tr><td>${label}${r.id?`<small title="${esc(r.id)}">${esc(r.id.slice(0,10))} · ${stationTime(r.at)}</small>`:''}</td>${stationStats(r)}</tr>`;
  })):'<p class="empty">没有匹配的读写记录，请调整时间或筛选条件。</p>';
  return panel('资源用量',`共 ${h.paging.total} 项 · 最早采样 ${stationTime(d.since)} · 最多保留 7 天`,filters+focus+head+list+stationPager(h.paging));
}
function stationPolicy(d){
  const controls=Object.entries(stationLabels).map(([key,label])=>{
    const [min,max]=d.limits[key];
    return `<label>${label}<input name="${key}" type="number" required min="${min}" max="${max}" value="${esc((station.draft||d.policy)[key])}"></label>`;
  });
  return panel('全局限制','开发任务合计上限为 32 GiB 内存、全机 70% CPU。重型任务同时最多一个。Go 默认使用 4 核、并行度 4。',
    `<form id="station-policy"><fieldset class="station-form" ${d.writable&&!station.saving?'':'disabled'}>${controls.join('')}</fieldset>
    <div class="station-note">内存按当前可用量判断。磁盘响应连续三次超限才触发保护，完全阻塞按最近一分钟判断。分区超限仅告警。调整只影响新任务和排队中的任务。</div>
    <div class="station-actions">${d.writable?`<button type="button" data-station-discard ${station.saving?'disabled':''}>重新读取</button>
      <button class="primary" type="submit" ${station.saving?'disabled':''}>${station.saving?'保存中…':'保存策略'}</button>`:'当前为只读模式'}</div></form>`);
}
function renderStation(force=false){
  if(!loggedIn||current!=='workstation')return;
  const view=moduleViews.workstation,d=station.data;
  if(view==='nodes'||view==='projects')return renderBuildConfig(force);
  if(view==='coverage')return renderTemporary(force);
  const job=stationLinkedJob();
  if((view!==station.view||job!==station.job)&&!station.saving)return loadStation();
  // The shell refreshes every five seconds. Leave live filters and open menus intact.
  if(!force&&d&&document.querySelector('[data-station-screen]')?.dataset.stationScreen===view)return;
  const alerts=[station.error,...(d?.alerts||[])].filter(Boolean);
  let body='<p class="empty">正在读取工作站状态…</p>';
  if(d?.enabled===false)body='<p class="empty">当前主机未启用任务调度</p>';
  else if(d&&station.view===view&&job===station.job)body=job?stationDetail(d,job):({queue:stationQueue,history:stationHistory,policy:stationPolicy})[view](d);
  else if(station.error)body='<div class="empty">请检查采集状态后重试。'+
    (['history','queue'].includes(view)?'<button data-station-reset>重置筛选</button>':'')+'</div>';
  const selected=document.activeElement?.id;
  $('content').innerHTML=`<div class="station"><div class="intro"><p class="muted">北京时间 · ${stationTime(d?.at)}</p>
    <button data-station-refresh ${station.busy||station.saving?'disabled':''}>${station.busy?'读取中…':'刷新记录'}</button></div>
    ${alerts.length?`<p class="station-alert" role="alert">${alerts.map(esc).join(' · ')}</p>`:''}
    ${station.message?`<p role="status">${esc(station.message)}</p>`:''}
    ${stationFrame(view,body)}</div>`;
  stationOrientation();
  if(selected?.startsWith('view-workstation-'))$(selected)?.focus({preventScroll:true});
  if(!station.timer&&!station.busy)station.timer=setTimeout(stationTick,15000);
}
function stationParams(view){
  const params=new URLSearchParams();
  const beijing=value=>Math.floor(Date.parse(value+'+08:00')/1000);
  if(view==='queue'){
    if(station.job)return new URLSearchParams({id:station.job});
    const f=station.queue;
    for(const key of ['page','size','status','kind','source','search','period','anchor','team'])if(f[key])params.set(key,f[key]);
    for(const id of f.projects)params.append('project',id);
    if(f.period==='custom'){
      params.set('from',beijing(f.from));
      params.set('to',beijing(f.to)+60);
    }
  }else if(view==='history'){
    const f=station.history;
    params.set('history','1');
    for(const key of ['page','size','layer','hours','group','q','sort','direction','focus','team'])if(f[key])params.set(key,f[key]);
    params.set('snapshot',f.snapshot||'latest');
    if(f.anchor||f.end)params.set('end',f.anchor||beijing(f.end));
  }
  return params;
}
async function loadStation(quiet=false){
  if(!loggedIn||current!=='workstation'||station.saving)return;
  const view=moduleViews.workstation;
  if(!Object.hasOwn(stationTabs,view))return renderStation(true);
  const job=stationLinkedJob();
  if(station.busy&&station.view===view&&job===station.job)return;
  station.job=job;
  const epoch=++stationEpoch;
  clearTimeout(station.timer);
  station.timer=null;
  station.view=view;
  station.busy=true;
  station.error='';
  if(!quiet){station.data=null; renderStation();}
  try{
    const data=await api('resources/workstation?'+stationParams(view));
    if(epoch!==stationEpoch)return;
    if(quiet&&station.pending[view])return;
    station.data=data;
    if(data.enabled&&view==='queue'&&!job)Object.assign(station.queue,{anchor:data.queue.anchor,page:data.queue.page});
    if(data.enabled&&view==='history')Object.assign(station.history,{anchor:data.history.end,snapshot:data.history.snapshot,page:data.history.paging.page});
  }catch(error){if(epoch===stationEpoch)station.error=error.message;}
  finally{
    if(epoch===stationEpoch){
      station.busy=false;
      if(quiet&&!station.error&&(station.pending[view]||document.querySelector('.station details[open],.station :focus'))){
        station.timer=setTimeout(stationTick,15000);
      }else renderStation(true);
    }
  }
}
function stationTick(){
  station.timer=null;
  if(current!=='workstation'||!loggedIn)return;
  const view=moduleViews.workstation;
  if(view!=='queue')return;
  if(!document.hidden&&(station.job||station.queue.page===1&&!station.pending.queue)&&
     !document.activeElement?.closest('.station input,.station select,.station button,.station summary')&&
     !document.querySelector('.station details[open]')){
    if(!station.job)delete station.queue.anchor;
    loadStation(true);
  }else station.timer=setTimeout(stationTick,15000);
}
function captureStation(form){
  const view=form.id==='station-queue'?'queue':'history';
  const fields=new FormData(form);
  const values={...station[view],...Object.fromEntries(fields)};
  if(view==='queue'){
    values.projects=fields.getAll('project');
    delete values.project;
    const count=values.projects.length;
    form.querySelector('summary').textContent=count?'已选 '+count+' 个项目':'全部项目';
  }
  station.pending[view]=values;
}
function applyStation(view,change={},fresh=false){
  if(station.busy||station.saving)return;
  const pending=station.pending[view];
  if(pending&&fresh){
    if(view==='history'&&(pending.team!==station.history.team||pending.group!==station.history.group)){
      pending.focus='';
      station.returnTo=station.teamReturn=null;
    }
    if(view==='queue')delete station.shortcut;
    station[view]={...pending,page:1};
    delete station.pending[view];
  }
  if(fresh){
    delete station[view].anchor;
    delete station[view].snapshot;
  }
  Object.assign(station[view],change);
  loadStation();
}
document.addEventListener('input',e=>{
  const field=e.target,form=field.form;
  if(field.matches('[data-project-search]')){
    const q=field.value.trim().toLowerCase();
    for(const label of form.querySelectorAll('.ws-options label'))label.hidden=!label.textContent.toLowerCase().includes(q);
    return;
  }
  if(form?.id==='station-filter'||form?.id==='station-queue'){
    if(field.name==='team'&&form.id==='station-queue'){
      for(const box of form.querySelectorAll('[name=project]')){
        if(!matchesTeam(station.data.org,box.value,field.value))box.checked=false;
      }
      captureStation(form);
      renderStation(true);
      document.querySelector('#station-queue [name=team]')?.focus({preventScroll:true});
      return;
    }
    if(field.name==='period'){
      for(const label of form.querySelectorAll('.ws-range')){
        label.hidden=field.value!=='custom';
        label.firstElementChild.disabled=label.hidden;
        label.firstElementChild.required=!label.hidden;
      }
    }
    if(form.id==='station-queue'){
      const {period,from,to}=form.elements;
      to.setCustomValidity(period.value==='custom'&&from.value&&to.value<from.value?'结束时间不能早于开始时间':'');
    }
    captureStation(form);
  }
  if(form?.id==='station-policy'){
    if(!station.draft)station.previous=station.data.policy;
    station.draft=Object.fromEntries(new FormData(form));
    station.message='';
  }
});
document.addEventListener('change',e=>{
  if(e.target.matches('[data-station-size]')){
    const view=moduleViews.workstation,size=Number(e.target.value);
    if(station.pending[view])station.pending[view].size=size;
    applyStation(view,{page:1,size});
  }
});
document.addEventListener('click',e=>{
  const el=e.target.closest('button,a'), d=el?.dataset||{},view=moduleViews.workstation;
  const opened=document.querySelector('.ws-choose details[open]');
  if(opened&&(!opened.contains(e.target)||'chooseDone' in d))opened.open=false;
  if('clearProjects' in d){
    el.form.querySelectorAll('[name=project]').forEach(box=>box.checked=false);
    captureStation(el.form);
  }
  if('stationTeam' in d){
    const target=el.hash.endsWith('queue')?'queue':'history';
    station[target]={...stationDefaults(target),team:d.stationTeam};
    if(target==='queue')delete station.shortcut;
    delete station.pending[target];
    if(target==='history')station.returnTo=station.teamReturn=null;
    station.view=null;
  }
  if('stationProject' in d){
    const target=el.hash.endsWith('queue')?'queue':'history';
    station[target]=stationDefaults(target);
    if(target==='queue')delete station.shortcut;
    delete station.pending[target];
    if(target==='queue')station.queue.projects=[d.stationProject];
    else{
      station.history.focus=d.stationProject;
      station.history.group='actor';
      station.returnTo=station.teamReturn=null;
    }
    station.view=null;
    if(current==='workstation'&&view===target)loadStation();
  }
  if('queueFilters' in d){
    station.queueFilters=!station.queueFilters;
    renderStation(true);
    document.querySelector('[data-queue-filters]')?.focus({preventScroll:true});
    return;
  }
  if(d.queueStatus&&!station.busy){
    const previous=station.shortcut;
    if(previous?.key===d.queueStatus){
      station.queue=previous.queue;
      station.pending.queue=previous.draft;
      delete station.shortcut;
    }else{
      station.shortcut={queue:station.queue,draft:station.pending.queue,...previous,key:d.queueStatus};
      delete station.pending.queue;
      station.queue={...stationDefaults('queue'),size:station.queue.size,status:d.queueStatus,period:d.queueStatus==='failed'?'24h':'all'};
    }
    return loadStation();
  }
  if('stationDiscard' in d){station.draft=null;station.previous=null;station.message='';loadStation();}
  if('stationRefresh' in d){
    if(station.job)return loadStation();
    if(view==='queue'&&!station.queueFilters&&station.pending.queue){
      delete station.queue.anchor;
      return loadStation();
    }
    if(view==='history'||view==='queue'){
      const form=$(view==='queue'?'station-queue':'station-filter');
      if(form&&!form.reportValidity())return;
      applyStation(view,{},true);
    }else loadStation();
  }
  if('stationReset' in d){
    if(view==='queue')delete station.shortcut;
    station[view]=stationDefaults(view);
    delete station.pending[view];
    if(view==='history')station.returnTo=station.teamReturn=null;
    loadStation();
  }
  if(d.stationPage){
    applyStation(view,{page:Number(d.stationPage)});
    $('view-workstation-'+view)?.scrollIntoView({block:'start'});
  }
  if(d.teamFocus||'teamBack' in d){
    delete station.pending.history;
    if(d.teamFocus){
      station.teamReturn={...station.history};
      Object.assign(station.history,{team:d.teamFocus,group:'project',page:1,focus:''});
    }else{
      station.history=station.teamReturn;
      station.teamReturn=null;
    }
    loadStation();
  }
  if(d.historyFocus||d.historyLayer||'historyBack' in d){
    delete station.pending.history;
    if('historyBack' in d){
      station.history=station.returnTo||{...station.history,focus:'',group:'project',page:1};
      station.returnTo=null;
    }else{
      if(d.historyFocus&&!station.history.focus)station.returnTo={...station.history};
      Object.assign(station.history,{focus:d.historyFocus||station.history.focus,group:'actor',page:1});
      if(d.historyLayer)Object.assign(station.history,{layer:d.historyLayer,q:''});
    }
    loadStation();
  }
});
document.addEventListener('submit',async e=>{
  if(['station-queue','station-filter'].includes(e.target.id)){
    e.preventDefault();
    if(station.busy)return;
    captureStation(e.target);
    applyStation(moduleViews.workstation,{},true);
    return;
  }
  if(e.target.id!=='station-policy')return;
  e.preventDefault();
  if(station.saving||station.busy||!station.data?.writable)return;
  const epoch=stationEpoch;
  const policy=Object.fromEntries(Array.from(new FormData(e.target),([k,v])=>[k,Number(v)]));
  const previous=station.previous||station.data.policy;
  station.saving=true;station.error='';station.message='';renderStation(true);
  try{
    await api('resources/workstation/policy',{policy,previous});
    if(epoch!==stationEpoch)return;
    station.draft=null;station.previous=null;station.message='策略已保存';
    station.data.policy=policy;
  }catch(error){if(epoch===stationEpoch)station.error=error.message;}
  finally{
    if(epoch===stationEpoch){station.saving=false;if(station.error)renderStation(true);else loadStation();}
  }
});
