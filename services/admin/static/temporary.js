'use strict';
const tempTabs={overview:'资源概览',leases:'资源登记',coverage:'接入核对',jobs:'临时工作目录',trees:'Git 工作树',artifacts:'构建与测试产物',policy:'回收策略',records:'盘点记录'};
const tempKinds={job:'任务目录',copy:'源码副本',tree:'Git 工作树',dependency:'依赖与缓存',artifact:'构建与测试产物',release:'发布目录'};
const tempSections={jobs:['job','copy','dependency'],trees:['tree'],artifacts:['artifact','release']};
const tempDefaults=()=>({page:1,size:20,q:'',group:'',kind:'',risk:'',sort:'size'});
let tempUI;
function resetTemporary(){
  clearTimeout(tempUI?.timer);
  tempUI={forms:{},selection:new Set(),message:'',error:'',busy:false};
}
resetTemporary();
const tempView=()=>moduleViews.temporary;
const tempForm=()=>(tempUI.forms[tempView()]??=tempDefaults());
const tempCount=rows=>rows.reduce((total,row)=>total+row.size,0);
const tempStatus=row=>row.status==='hold'?badge('保留','warn'):badge('待复核','blue');
function tempSummary(rows){
  const roots=rows.filter(r=>!r.parent);
  const review=rows.filter(r=>r.status==='review').length;
  const groups=new Map();
  for(const r of roots){
    const group=groups.get(r.group)||{name:r.workspace,size:0,count:0,hold:0};
    group.size+=r.size;group.count++;group.hold+=Number(r.status==='hold');
    groups.set(r.group,group);
  }
  const list=[...groups].sort((a,b)=>b[1].size-a[1].size);
  return panel('盘点范围','仅计最外层目录的占用，包含在用资源。待复核项需要确认用途。',`
    <div class="station-stats">
      <div>已测占用<strong>${stationSize(tempCount(roots))}</strong><small>${roots.length} 个最外层目录</small></div>
      <div>已识别资源<strong>${rows.length} 项</strong><small>其中 ${rows.length-roots.length} 个嵌套子项</small></div>
      <div>待复核<strong>${review} 项</strong><small>其余 ${rows.length-review} 项保留</small></div>
    </div>`)+panel('按 Workspace 查看','按外层目录归组，含未登记的资源。选择分组后可切换列表。',`
      <ul class="station-slots">${list.map(([id,g])=>`<li>
        <strong>${esc(g.name)}<small>${g.count} 个目录 · 保留 ${g.hold} 个</small></strong>
        <span>${stationSize(g.size)}</span>
        <button data-tmp-group="${esc(id)}">查看资源</button>
      </li>`).join('')||'<li>没有发现匹配的目录</li>'}</ul>`);
}
function tempRows(rows,view){
  const f=tempForm(), kinds=tempSections[view], query=f.q.toLowerCase().trim();
  const data=rows.filter(r=>kinds.includes(r.kind)&&(!f.group||r.group===f.group)&&
    (!f.kind||r.kind===f.kind)&&(!f.risk||r.status===f.risk)&&
    [r.path,r.name,r.project,r.workspace,r.job?.id,r.git?.branch,...r.risks].join(' ').toLowerCase().includes(query))
    .sort((a,b)=>b[f.sort]-a[f.sort]||a.path.localeCompare(b.path));
  const pages=Math.max(1,Math.ceil(data.length/f.size));
  f.page=Math.min(pages,f.page);
  const page=data.slice((f.page-1)*f.size,f.page*f.size),sel=tempUI.selection;
  const full=page.length>0&&page.every(r=>sel.has(r.id));
  const groups=Object.fromEntries(rows.map(r=>[r.group,r.workspace]));
  const opts=(name,label,items)=>stationSelect(name,label,items,(f.draft||f)[name]);
  const filters=`<form id="tmp-filter" class="station-form">
    <label>查找<input type="search" name="q" placeholder="目录、项目或任务号" value="${esc((f.draft||f).q)}"></label>
    ${opts('group','Workspace',{'':'全部分组',...groups})}
    ${opts('risk','处理建议',{'':'全部状态',hold:'保留',review:'待复核'})}
    ${opts('kind','资源类型',{'':'全部类型',...Object.fromEntries(kinds.map(k=>[k,tempKinds[k]]))})}
    ${opts('sort','排序',{size:'占用最大优先',modified:'最近修改优先'})}
    <div class="tmp-actions"><button class="primary">查询</button><button type="button" data-tmp="clear">重置</button></div>
  </form>`;
  const list=page.map(r=>`<li>
    <input type="checkbox" class="tmp-check" data-tmp-item="${r.id}" aria-label="选择 ${esc(r.path)}" ${sel.has(r.id)?'checked':''}>
    <div><strong>${esc(r.name||r.path.split('/').pop())}</strong> <span class="tmp-sub">${esc(r.workspace)}${r.inferred?' · 目录推断':''}</span>
      <small>${esc(r.path)}</small><small>${tempKinds[r.kind]}${r.parent?' · 已计入上层目录':''}</small></div>
    <div><strong>${stationSize(r.size)}</strong><small>${stationTime(r.modified)}</small></div>
    <div>${tempStatus(r)}<small>${esc(r.risks[0])}${r.risks.length>1?' 等 '+r.risks.length+' 项':''}</small></div>
    <button data-tmp-detail="${r.id}">详情</button>
  </li>`).join('');
  const pager=tempPager(f,pages,data.length);
  return tempListPanel(view,filters,sel,full,page,list,pager);
}
function tempPager(f,pages,count){
  return `<div class="ws-pager"><span role="status">共 ${count} 项 · 第 ${f.page} / ${pages} 页</span><div>
    <select id="tmp-size" aria-label="每页条数">${[20,50,100].map(size=>`<option value="${size}" ${size===f.size?'selected':''}>${size} 条 / 页</option>`).join('')}</select>
    ${[['首页',1],['上一页',f.page-1],['下一页',f.page+1],['末页',pages]].map(([title,n])=>
       `<button data-tmp-page="${n}" ${n===f.page||n<1||n>pages?'disabled':''}>${title}</button>`).join('')}</div></div>`;
}
function tempListPanel(view,filters,sel,full,page,list,pager){
  return panel(tempTabs[view],'按占用或修改时间排序。切换分区和翻页保留已选项，最多 100 项。',
    filters+`<div class="tmp-strip"><label><input type="checkbox" class="tmp-check" id="tmp-all" ${full?'checked':''} ${!page.length?'disabled':''}> 本页全选</label>
    <span>${sel.size} 项已选（含其他页与分区）</span><button data-tmp="unselect" ${sel.size?'':'disabled'}>清空</button>
    <button class="primary" data-tmp="preview" ${!sel.size||tempUI.busy?'disabled':''}>回收预览</button></div>
    <ul class="tmp-list">${list||'<li class="empty">没有符合条件的资源，请调整筛选。</li>'}</ul>${pager}`);
}
const leaseKinds={job:'任务目录',artifact:'构建产物',cache:'共享缓存'};
const leaseStates={active:'使用中',uncertain:'续租中断',interrupted:'任务中断',failed:'任务失败',done:'任务完成',released:'已归还'};
function tempCoverage(coverage){
  if(!coverage)return '<p class="empty">暂时无法比对调度与登记记录，请刷新记录。</p>';
  const f=tempForm(),draft=f.draft||f,query=f.q.toLowerCase().trim();
  const tasks=coverage.tasks.filter(t=>(!f.kind||t.kind===f.kind)&&
    [t.project,t.source,t.id].join(' ').toLowerCase().includes(query));
  const linked=tasks.filter(t=>t.kinds.length).length;
  const data=tasks.filter(t=>!f.risk||Boolean(t.kinds.length)===(f.risk==='seen'));
  const pages=Math.max(1,Math.ceil(data.length/f.size));
  f.page=Math.min(pages,f.page);
  const page=data.slice((f.page-1)*f.size,f.page*f.size);
  return panel('接入核对','截至 '+stationTime(coverage.at)+' · 近 24 小时已开始的任务'+(coverage.limited?' · 仅列最近 2000 项':''),`
    <form id="tmp-filter" class="station-form">
      <label>查找<input type="search" name="q" placeholder="项目、来源或任务号" value="${esc(draft.q)}"></label>
      ${stationSelect('kind','任务类型',{'':'全部类型',build:'构建',test:'测试',pack:'打包',backup:'备份'},draft.kind)}
      ${stationSelect('risk','登记情况',{'':'全部任务',seen:'有登记',missing:'未见登记'},draft.risk)}
      <div class="tmp-actions"><button class="primary">查询</button><button type="button" data-tmp="clear">重置</button></div>
    </form>
    <div class="tmp-strip"><strong>有登记 ${linked} 项</strong><span>未见登记 ${tasks.length-linked} 项</span></div>
    <div class="station-note">按项目、来源和类型统计。未见登记的任务可能没有创建资源，也可能尚未接入。已登记的类型仅代表观测到的部分。</div>
    <ul class="station-slots">${page.map(t=>`<li>
      <strong>${esc(t.project)}<small>${esc(t.source)} · ${esc(t.id)}</small></strong>
      <div>${esc(({build:'构建',test:'测试',pack:'打包',backup:'备份'})[t.kind])} · ${esc(stationStates[t.status]||t.status)}
        <small>${stationTime(t.started)}</small></div>
      <div>${t.kinds.length?badge('有登记','good'):badge('未见登记','blue')}
        <small>${t.kinds.map(k=>leaseKinds[k]).join(' · ')||'无法判断资源使用情况'}</small></div>
      ${t.kinds.length&&tempUI.data.leases.entries.some(r=>r.job===t.id)?`<button data-tmp-job="${esc(t.id)}">查看登记</button>`:''}
    </li>`).join('')||'<li class="empty">没有符合条件的任务。</li>'}</ul>
    ${tempPager(f,pages,data.length)}`);
}
function tempLeases(ledger){
  if(ledger?.error)return '<p class="empty">无法核对登记，请刷新记录。</p>';
  const f=tempForm(),draft=f.draft||f,query=f.q.toLowerCase().trim();
  const data=(ledger?.entries||[]).filter(r=>(!f.kind||r.kind===f.kind)&&(!f.risk||r.outcome===f.risk)&&
    [r.path,r.project,r.source,r.tool,r.resource,r.job].join(' ').toLowerCase().includes(query));
  const pages=Math.max(1,Math.ceil(data.length/f.size));
  f.page=Math.min(f.page,pages);
  const page=data.slice((f.page-1)*f.size,f.page*f.size);
  return panel('资源登记','读取于 '+stationTime(ledger?.at)+' · 每行代表一个任务对资源的引用。显示全部未归还记录和最近 500 条已归还记录。',`
    <form id="tmp-filter" class="station-form">
      <label>查找<input type="search" name="q" placeholder="项目、来源、目录或编号" value="${esc(draft.q)}"></label>
      ${stationSelect('risk','使用状态',{'':'全部状态',...leaseStates},draft.risk)}
      ${stationSelect('kind','资源类型',{'':'全部类型',...leaseKinds},draft.kind)}
      <div class="tmp-actions"><button class="primary">查询</button><button type="button" data-tmp="clear">重置</button></div>
    </form>
    <div class="station-note">仅统计已接入的任务。归还引用后仍需核对其他使用者、服务和回退依赖。</div>
    <ul class="station-slots">${page.map(r=>`<li>
      <strong>${esc(r.project)} · ${leaseKinds[r.kind]}<small>${esc(r.path)}</small>
        <small>${esc(r.source)} · 任务 ${esc(r.job.slice(0,10))}</small></strong>
      <div>${badge(leaseStates[r.outcome],r.outcome==='active'?'good':['done','released'].includes(r.outcome)?'blue':'warn')}
        <small>${r.removed?'原路径已不存在':'当前使用 '+r.active+' 个任务 · 待核实 '+r.uncertain+' 个'}</small>
        <small>${r.released?'归还 ':'续租 '}${stationTime(r.released||r.heartbeat)}</small></div>
      <button data-tmp-lease="${esc(r.resource)}" data-job="${esc(r.job)}">详情</button>
    </li>`).join('')||'<li class="empty">暂无符合条件的登记。未登记的目录请到盘点列表复核。</li>'}</ul>
    ${tempPager(f,pages,data.length)}`);
}
function tempLeaseDetails(r){
  const entries=tempUI.data.leases.entries.filter(x=>x.resource===r.resource&&!x.released);
  const pairs=[['项目 / 来源',r.project+' · '+r.source],['资源',leaseKinds[r.kind]+' · '+r.path],
    ['资源编号',r.resource],['调度任务',r.job],['工具编号',r.tool||'—'],['版本或摘要',r.revision||'—'],
    ['开始使用',stationTime(r.started)],['最后续租',stationTime(r.heartbeat)],
    ['使用状态',leaseStates[r.outcome]],['归还引用',stationTime(r.released)],['确认路径消失',stationTime(r.removed)]];
  tempDialog('登记详情',`<dl>${pairs.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
    <h4>尚未归还引用的任务</h4><ul>${entries.map(x=>`<li>${esc(x.project)} · ${esc(x.source)} · ${leaseStates[x.outcome]}<small>${esc(x.job)}</small></li>`).join('')||'<li>暂无登记中的使用者，仍需核对外部引用。</li>'}</ul>`);
}
function tempPolicies(){
  return panel('回收策略','当前只提供预览。系统不会按目录名称、大小或时间删除文件。',`
    <ul class="station-slots">
      <li><strong>使用中或续租中断</strong><span>保留，任务中断后需核实现场。共享资源按任务分别归还引用。</span></li>
      <li><strong>有任务记录的临时目录</strong><span>成功后可复核，失败或中断保留至少 24 小时</span></li>
      <li><strong>构建与测试产物</strong><span>有结束记录时至少保留 7 天</span></li>
      <li><strong>工作树与发布目录</strong><span>保留，核对提交、分支、在用版本和回退需要</span></li>
      <li><strong>数据、引用和异常</strong><span>发现风险或检查不完整时保留</span></li>
      <li><strong>无归属的目录</strong><span>先确认项目和负责人，不按名称认领</span></li>
    </ul><div class="station-note">按任务结束与目录内最近修改的较晚时间计算。当前只核对同用户可见进程、可见服务、挂载及扫描范围内的软链接。仍需由项目维护者确认依赖和恢复需要。</div>`);
}
function tempHistory(status){
  return panel('盘点记录','最近 30 次执行 · 仅记录盘点结果，本模块没有删除操作。',`<ul class="station-slots">
    ${(status.records||[]).map(r=>`<li><strong>${stationTime(r.start)}<small>结束于 ${stationTime(r.at)}</small></strong>
       ${badge(r.error||'完成',r.error?'warn':'good')}</li>`).join('')||'<li>暂无盘点记录</li>'}</ul>`);
}
function renderTemporary(force=false){
  if(!loggedIn||current!=='temporary')return;
  const ui=tempUI,d=ui.data,view=tempView();
  if(!ui.loaded&&!ui.busy)return tempRead();
  if(!force&&$('view-temporary-panel')?.getAttribute('aria-labelledby')==='view-temporary-'+view)return;
  const status=d?.status||{},report=d?.report||{},rows=report.rows||[];
  const running=status.requested||status.started;
  const alerts=[ui.error,...(d?.warnings||[])].filter(Boolean);
  let body;
  if(!d)body=`<p class="empty">${ui.busy?'正在读取盘点…':'读取失败，请刷新记录。'}</p>`;
  else if(!d.enabled)body='<p class="empty">当前主机未启用原生工作站采集</p>';
  else if(view==='coverage')body=tempCoverage(d.coverage);
  else if(view==='leases')body=tempLeases(d.leases);
  else if(view==='policy')body=tempPolicies();
  else if(view==='records')body=tempHistory(status);
  else if(!report.at)body='<p class="empty">等待首次盘点。请确认原生控制台已启用 --collect。</p>';
  else body=view==='overview'?tempSummary(rows):tempRows(rows,view);
  $('content').innerHTML=`<div class="station tmp">
    <div class="intro"><div>最近盘点 · ${stationTime(report.at)}<small>北京时间 · 仅预览，不删除 · ${running?'已请求或正在执行':d?.enabled?'每 6 小时自动盘点':'等待读取'}</small></div>
      <div class="tmp-actions"><button data-tmp="reload" ${ui.busy?'disabled':''}>刷新记录</button>
        ${d?.enabled?(d.writable?`<button data-tmp="scan" ${running||ui.busy?'disabled':''}>重新盘点</button>`:'<span>只读权限</span>'):''}</div></div>
    ${alerts.length?`<p class="station-alert" role="alert">${alerts.map(esc).join(' · ')}</p>`:''}
    ${ui.message?`<p role="status">${esc(ui.message)}</p>`:''}
    ${verticalTabs('temporary','临时资源管理',Object.entries(tempTabs).map(([key,label])=>({key,label})),view,body)}
    <dialog id="tmp-dialog" aria-labelledby="tmp-title"></dialog></div>`;
  const checks=[...document.querySelectorAll('[data-tmp-item]')];
  if($('tmp-all'))$('tmp-all').indeterminate=checks.some(x=>x.checked)&&checks.some(x=>!x.checked);
  clearTimeout(ui.timer);
  if(!ui.busy&&!ui.error&&(running||(!report.at&&d?.enabled))){
    renderTemporaryTimer(ui);
  }
}
function renderTemporaryTimer(ui){
  if(ui!==tempUI||current!=='temporary')return;
  ui.timer=setTimeout(()=>{if(!document.hidden&&!$('tmp-dialog')?.open&&!document.activeElement?.closest('.tmp input,.tmp select'))tempRead();
    else renderTemporaryTimer(ui);},10000);
}
async function tempRead(scan=false){
  const ui=tempUI;
  if(ui.busy||current!=='temporary'||!loggedIn)return;
  clearTimeout(ui.timer);ui.busy=true;ui.error='';ui.message='';renderTemporary(true);
  try{
    if(!scan&&!connection.ready)await checkConnection();
    if(ui!==tempUI)return;
    if(scan)await api('resources/temporary',{action:'scan'});
    if(ui!==tempUI)return;
    const data=await api('resources/temporary');
    if(ui.data?.report?.revision!==data.report?.revision&&ui.selection.size){
      ui.selection.clear();ui.message='盘点已更新，已清空旧选择。';
    }
    ui.data=data;
  }catch(e){ui.error=e.message;}
  finally{ui.busy=false;ui.loaded=true;if(ui===tempUI)renderTemporary(true);}
}
function tempDialog(title,html){
  const node=$('tmp-dialog');
  if(!node)return;
  node.innerHTML=`<header><h3 id="tmp-title">${esc(title)}</h3><form method="dialog"><button autofocus>关闭</button></form></header>${html}`;
  node.showModal();
}
function tempDetails(r){
  const git=r.git,job=r.job;
  const pairs=[['路径',r.path],['项目',r.project||'未确认'],['Workspace',r.workspace+(r.inferred?'（按目录推断，未认领项目）':'')],['目录属主','UID '+r.owner],
    ['占用',stationSize(r.size)+(r.parent?' · 已包含在外层目录':'')],['最近修改',stationTime(r.modified)],
    ['调度任务',job?job.id+' · '+(stationStates[job.status]||job.status):'未匹配'],['最早复核',stationTime(r.reviewAt)]];
  if(r.lease)pairs.push(['资源编号',r.lease.resource],['登记引用',r.lease.active+' 个任务使用中 · '+r.lease.uncertain+' 个待核实']);
  if(git)pairs.push(['源码盘点',stationTime(tempUI.data.report.sourceAt)],['分支 / 提交',(git.branch||'—')+' · '+(git.head||'—')],
    ['修改 / 本机待推送',(git.changed??'未知')+' / '+(git.ahead??'未知')+' · 未在线核对']);
  tempDialog('资源详情',`<dl>${pairs.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
    ${tempStatus(r)} <p>${r.risks.map(esc).join(' · ')}</p>`);
}
async function tempPreview(){
  const ui=tempUI, report=ui.data.report;
  if(ui.busy||!ui.selection.size)return;
  ui.busy=true;ui.error='';clearTimeout(ui.timer);
  const button=document.querySelector('[data-tmp="preview"]');
  const before=[...ui.selection].join(',');
  button.disabled=true;button.textContent='正在核对…';
  try{
    const result=await api('resources/temporary',{action:'preview',revision:report.revision,ids:[...ui.selection]});
    if(ui!==tempUI||current!=='temporary'||!tempSections[tempView()]||before!==[...ui.selection].join(','))return;
    const held=result.items.filter(r=>r.status==='hold').length;
    const records=new Map(report.rows.map(r=>[r.id,r]));
    tempDialog('回收预览',`<p>已选 ${result.items.length} 项 · 保留 ${held} 项 · 待复核 ${result.items.length-held} 项</p>
      <p><strong>去重后占用 ${stationSize(result.size)}</strong> · 包含保留项，实际释放 0 B。</p>
      <ul>${result.items.map(r=>`<li>${tempStatus(r)} ${esc(records.get(r.id).path)}
        <small>${r.overlap?'已计入选中的上层目录 · ':''}${r.risks.map(esc).join(' · ')}</small></li>`).join('')}</ul>`);
  }catch(e){ui.error=e.message;}
  finally{
    ui.busy=false;button.disabled=false;button.textContent='回收预览';
    if(ui===tempUI&&!button.isConnected&&!$('tmp-dialog')?.open)renderTemporary(true);
    if(ui===tempUI&&ui.error)renderTemporary(true);
    else if(ui===tempUI&&(ui.data.status.started||ui.data.status.requested))renderTemporaryTimer(ui);
  }
}
document.addEventListener('input',e=>{
  if(e.target.form?.id==='tmp-filter')tempForm().draft=Object.fromEntries(new FormData(e.target.form));
});
document.addEventListener('submit',e=>{
  if(e.target.id!=='tmp-filter')return;
  e.preventDefault();Object.assign(tempForm(),Object.fromEntries(new FormData(e.target)),{page:1,draft:null});renderTemporary(true);
});
document.addEventListener('change',e=>{
  const el=e.target;
  if(!el.closest('.tmp'))return;
  if(el.id==='tmp-size'){Object.assign(tempForm(),{page:1,size:Number(el.value)});renderTemporary(true);$('tmp-size').focus();return;}
  if(!el.matches('.tmp-check'))return;
  const ids=el.id==='tmp-all'?[...document.querySelectorAll('[data-tmp-item]')].map(x=>x.dataset.tmpItem):[el.dataset.tmpItem];
  const ui=tempUI;
  ui.message='';
  if(el.checked&&new Set([...ui.selection,...ids]).size>100)ui.message='最多预览 100 项，请减少选择。';
  else for(const id of ids)el.checked?ui.selection.add(id):ui.selection.delete(id);
  const selector=el.id==='tmp-all'?'#tmp-all':'[data-tmp-item="'+el.dataset.tmpItem+'"]';
  renderTemporary(true);document.querySelector(selector)?.focus({preventScroll:true});
});
document.addEventListener('click',e=>{
  const btn=e.target.closest('.tmp button');
  if(!btn||btn.disabled)return;
  const d=btn.dataset,ui=tempUI;
  if(d.tmp==='reload'||d.tmp==='scan')return tempRead(d.tmp==='scan');
  if(d.tmp==='preview')return tempPreview();
  if(d.tmpJob){
    ui.forms.leases={...tempDefaults(),q:d.tmpJob};
    return selectViewModule('temporary','leases');
  }
  if(d.tmpLease)return tempLeaseDetails(ui.data.leases.entries.find(r=>r.resource===d.tmpLease&&r.job===d.job));
  if(d.tmpDetail)return tempDetails(ui.data.report.rows.find(r=>r.id===d.tmpDetail));
  if(d.tmpGroup){
    let first;
    for(const [key,kinds] of Object.entries(tempSections)){
      ui.forms[key]={...tempDefaults(),group:d.tmpGroup};
      if(!first&&ui.data.report.rows.some(r=>kinds.includes(r.kind)&&r.group===d.tmpGroup))first=key;
    }
    return selectViewModule('temporary',first||'jobs');
  }
  if(d.tmp==='unselect')ui.selection.clear();
  else if(d.tmp==='clear')ui.forms[tempView()]=tempDefaults();
  else if(d.tmpPage)tempForm().page=Number(d.tmpPage);
  else return;
  renderTemporary(true);
  if(d.tmpPage)$('view-temporary-panel').focus();
});
