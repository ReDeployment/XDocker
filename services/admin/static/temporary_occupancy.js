'use strict';
// Display only the evidence attached to the inventory. No PID or path is sent back to the node.
const occupancyWarnings=new Set(['部分同用户进程不可见','同账号进程占用未全部核实，暂停隔离和移除']);
const occupancyMissing=report=>report?.warnings?.some(s=>occupancyWarnings.has(s));
const occupancyTotal=o=>o.direct+o.assisted+o.unknown;
const occupancyFields=mask=>[[1,'工作目录'],[2,'运行程序'],[4,'打开的文件']].filter(([v])=>mask&v).map(([,t])=>t).join('、');
const occupancyLabel=p=>(p.program?p.program+' · ':'')+'PID '+p.pid;

function occupancyEntry(report,archive){
  if(!report.at||archive)return '';
  const o=report.occupancy;
  const label=o?`同账号进程已核实 ${o.direct+o.assisted} / ${occupancyTotal(o)}`:'上期没有进程核验明细';
  return `<small class="tmp-occupancy-entry"><span>${label} · </span><button class="tmp-link" data-occupancy="open">${o?.unknown||occupancyMissing(report)?'查看未核实原因':'查看进程占用'}</button></small>`;
}

function occupancyAlert(report){
  if(report?.occupancy?.unknown)return `${report.occupancy.unknown} 个进程的占用未核实，暂停隔离和移除。仍可发起项目复核。`;
  return occupancyMissing(report)?'上期未能核实部分进程的占用，隔离和移除已暂停。请重新核验。':'';
}

function occupancyEvidence(row){
  const report=tempUI.data.report,o=report.occupancy;
  const evidence=(row.processes||[]).map(p=>occupancyLabel(p)+'（'+occupancyFields(p.fields)+'）');
  if(evidence.length){
    if(row.processCount>evidence.length)evidence.push('共 '+row.processCount+' 个进程');
    return '盘点时有进程使用此目录或其内容，继续保留。'+evidence.join('、');
  }
  if(row.risks?.includes('进程引用'))return o?'上层目录有进程使用，此项随上层保留。未确认进程直接使用此项。':'旧记录显示存在进程引用，请重新核验。';
  if(!o)return '旧记录没有占用明细，请重新核验。';
  if(o.unknown)return '可见进程未匹配，另有 '+o.unknown+' 个进程未核实。不能确认目录空闲。';
  return '本次未匹配同账号进程。还要核对任务、挂载、保留要求和目录状态。';
}

const occupancyReason={
  denied:'系统限制读取',changed:'进程身份或状态已变化',limit:'已到单次检查上限',error:'系统读取异常'
};
const occupancyHelp={
  absent:'本机未安装或未启动只读补查组件。请节点管理员检查 xdocker-occupancy.socket 后重试。',
  permission:'补查连接或账号校验未通过。请节点管理员核对组件属主、运行账号和授权组。',
  failed:'本机补查超时或结果无效。请重试，持续失败请节点管理员检查只读补查组件。',
  ready:'补查后仍有未核实项。请在任务稳定后复查，持续失败请节点管理员核对进程权限和检查上限。',
  unused:'进程状态变化或读取受限。请在任务稳定后复查，持续失败请联系节点管理员。'
};
function occupancyDialog(mode,page=1){
  const ui=tempUI,{report,writable,status}=ui.data,o=report.occupancy;
  const held=report.rows.filter(r=>r.processCount).sort((a,b)=>a.path.localeCompare(b.path));
  const issues=o?.details||[],verified=o?.verified||[];
  const missing=!!(o?.unknown||occupancyMissing(report));
  const unknown=mode==='unknown'||(mode==='open'&&missing);
  const passed=mode==='verified';
  const items=unknown?issues:passed?verified:held,limit=8,pages=Math.max(1,Math.ceil(items.length/limit));
  page=Math.max(1,Math.min(page,pages));
  ui.occupancyView={mode:unknown?'unknown':passed?'verified':'held',page};
  const busy=ui.busy||status?.requested||status?.started||ui.awaitingRefresh;
  const summary=o?`<strong>${o.direct+o.assisted} / ${occupancyTotal(o)} 个同账号进程已核实</strong>
      <small>直接核实 ${o.direct} 个 · 只读补查通过 ${o.assisted} 个 · 未核实 ${o.unknown} 个${o.gone?' · 另有 '+o.gone+' 个已退出':''}</small>`:
    '<strong>旧记录没有进程明细</strong><small>重新核验后才能查看数量、占用目录和未核实原因。</small>';
  const advice=missing?'无法判断未核实的进程是否正在使用某个目录。暂停隔离和移除，仍可发起项目复核。':
    o?'已确认的占用会保护目录。进程核验通过只说明这项检查完成，其他盘点限制仍然有效。':'';
  const list=items.slice((page-1)*limit,page*limit).map(r=>passed?
    `<li><div><strong>${esc(occupancyLabel(r))}</strong><small>已补查 · ${occupancyFields(r.fields)}</small>
       <small>${held.some(row=>row.processes.some(p=>p.pid===r.pid))?'有占用记录，见「占用目录」':
         held.some(row=>row.processCount>row.processes.length)?'部分目录未展示全部使用者，请核对目录详情':'未匹配本次盘点的目录'}</small></div></li>`:unknown?
    `<li><div><strong>${esc(occupancyLabel(r))}</strong><small>${esc(occupancyReason[r.reason]||'未能核实')} · ${occupancyFields(r.fields)||'进程状态'}</small></div></li>`:
    `<li><div><strong>${esc(r.name||r.path.split('/').pop())}</strong>
        <small>${esc(r.path)}</small><small>${esc(occupancyLabel(r.processes[0]))} · ${occupancyFields(r.processes[0].fields)}${r.processCount>1?' 等 '+r.processCount+' 个进程':''}</small>
        ${r.changedSinceScan||r.changedDuringScan?'<small>目录有变化，需重新核验</small>':''}</div>
        <button data-occupancy="item" data-row="${esc(r.id)}">查看目录</button></li>`).join('');
  const empty=!o?'请先重新核验。':unknown?'本次同账号进程已全部核实。':passed?'本次没有补查通过的进程。':'未发现进程直接使用已盘点目录或其内容。';
  const pager=pages>1?`<div class="tmp-oc-tabs"><button data-occupancy="prev" ${page<=1?'disabled':''}>上一页</button>
      <span>${page} / ${pages}</span><button data-occupancy="next" ${page>=pages?'disabled':''}>下一页</button></div>`:'';
  tempDialog('进程占用核验',`<section class="tmp-oc">
    <div class="tmp-oc-head"><div>${summary}<small>截至 ${stationTime(o?.at||report.at)} · 北京时间</small></div>
    ${writable?`<button data-occupancy="check" ${busy?'disabled':''}>${busy?'等待体检完成':'重新核验占用'}</button>`:'<small>只读权限，请联系节点管理员重新核验。</small>'}</div>
    <p>${advice}</p>
    ${writable?'<small>重新核验会将只读体检提交到工作站队列，不停止进程，不移动或删除文件。</small>':''}
    <div class="tmp-oc-tabs" role="group" aria-label="核验明细">
      <button data-occupancy="held" aria-pressed="${!unknown&&!passed}">占用目录${o?' '+held.length:''}</button>
      ${o?.assisted?`<button data-occupancy="verified" aria-pressed="${passed}">补查通过 ${o.assisted}</button>`:''}
      <button data-occupancy="unknown" aria-pressed="${unknown}">未核实进程${o?' '+o.unknown:''}</button>
    </div>
    ${unknown&&o?.unknown?`<p class="tmp-oc-note">${esc(occupancyHelp[o.helper]||occupancyHelp.unused)}${o.unknown>issues.length?'仅展示前 '+issues.length+' 个。':''}</p>`:''}
    ${passed?`<small>这些进程限制了普通账号读取占用信息，已由本机只读组件补查。${o.assisted>verified.length?'仅展示前 '+verified.length+' 个。':''}</small>`:''}
    ${!unknown&&!passed&&held.length?'<small>目录及其内容被进程使用，包含嵌套目录。仅随上层保护的子项不重复列出。</small>':''}
    <ul>${list||'<li>'+empty+'</li>'}</ul>${pager}
    <details><summary>为什么同一账号也要补查？</summary>
      <p>系统可能允许列出进程，却限制读取它的工作目录、运行程序或打开的文件。XDocker 只对受限的同账号进程按需补查，按进程编号和启动时间核对。不会读取命令参数和文件内容。</p>
      <p>这里只显示盘点时的占用。其他账号不在这项检查内，容器挂载和服务引用另行核对。请让原任务自然结束后再核验，不要按进程编号直接结束程序。</p>
    </details></section>`);
}
document.addEventListener('click',e=>{
  const button=e.target.closest('.tmp [data-occupancy]');
  if(!button||button.disabled||!tempUI.data?.report?.at)return;
  const ui=tempUI,action=button.dataset.occupancy,s=ui.occupancyView;
  if(action==='check'){
    if(ui.busy||!ui.data.writable||ui.data.status?.requested||ui.data.status?.started)return;
    $('tmp-dialog').close();
    return tempRead(true,true);
  }
  if(action==='item'){
    const row=ui.data.report.rows.find(r=>r.id===button.dataset.row);
    if(row)tempDetails(row,true);
    return;
  }
  if(action==='back'||action==='prev'||action==='next'){
    if(s)occupancyDialog(s.mode,s.page+(action==='back'?0:action==='prev'?-1:1));
  }else occupancyDialog(action);
});
