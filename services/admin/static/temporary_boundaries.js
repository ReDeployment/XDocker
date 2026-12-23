'use strict';
// Counts refer to directory boundaries, not the number of ancestor and descendant inventory rows.
const boundaryLabels={unknown:'待核实',measured:'只读补查',protected:'仅保护'};
const boundaryReasons={unavailable:'只读补查未完成',permission:'没有目录读取权限',error:'目录读取失败',
  changed:'核验期间发生变化',limit:'超出单次核验上限',depth:'目录层级过深',mount:'独立挂载未进入',
  unassigned:'需要管理员核对盘点范围'};
const boundaryTypes={database:'数据库',business:'上传及业务数据',private:'私有配置',logs:'日志',service:'服务专用'};
const boundaryHelper={absent:'节点未启用目录补查组件，请管理员核对 xdocker-directory-check.socket。',
  permission:'补查账号或本机连接校验未通过，请管理员核对组件权限。',failed:'补查超时或应答无效，请重试或联系节点管理员。',
  limit:'本次受限输出超过核验上限，请由节点管理员核对。'};
const boundaryPause='部分目录未能核实，暂停隔离和移除';
const boundaryIncomplete='部分目录扫描不完整，占用仅供参考';
function boundaryAlerts(data,archive){
  const b=data?.report?.directoryCheck,warnings=data?.warnings||[];
  const rest=warnings.filter(w=>!occupancyWarnings.has(w));
  // Without a current breakdown, keep the original warning intact.
  if(!archive&&!b?.unknown)return rest;
  const other=rest.filter(w=>w!==boundaryIncomplete&&w!==boundaryPause);
  if(archive)return other.map(w=>'当前节点 · '+w);
  const reasons=new Map();
  for(const entry of b.items||[])for(const [key,n] of Object.entries(entry.reasons||{})){
    if(Number.isSafeInteger(n)&&n>0)reasons.set(key,(reasons.get(key)||0)+n);
  }
  const counts=[...reasons].sort((a,b)=>b[1]-a[1]);
  const changed=reasons.get('changed')===b.unknown&&counts.length===1;
  const detail=counts.slice(0,2).map(([key,n])=>n+' 处'+(boundaryReasons[key]||'未核实')).join('，');
  let cause=detail||b.unknown+' 处目录待核实';
  if(changed)cause=b.unknown+' 处目录在核验期间发生变化';
  else if(counts.length>2)cause=b.unknown+' 处待核实，其中'+detail;
  const impact=warnings.includes(boundaryPause)?'已暂停隔离和移除':'相关目录已保留';
  const next=changed?(data.writable?'请等任务稳定后重新核验。':'请等任务稳定后联系管理员重新核验。'):
    boundaryHelper[b.helper]||'请查看待核实原因，联系管理员核对。';
  return [cause+'，占用仅供参考。'+impact+'。'+next,...other];
}
function boundaryEntry(data,archive){
  const b=data?.report?.directoryCheck;
  if(archive||!b)return '';
  const pending=data.tracking?.watch?.pendingBoundaries||0;
  return `<small class="tmp-boundary-entry"><span>目录补查 ${b.measured} 处 · 仅保护 ${b.protected} 处 · </span><button class="tmp-link" data-boundary="open">${b.unknown?'查看 '+b.unknown+' 处待核实原因':pending?'查看待复查范围':'查看目录核验'}</button></small>`;
}
function boundaryEvidence(row){
  const s=row.directoryCheck;
  if(s)return [s.measured?'已补查 '+s.measured+' 处（'+stationSize(s.bytes)+'）':'',
    s.protected?'仅保护 '+s.protected+' 处':'',s.unknown?s.unknown+' 处待核实':''].filter(Boolean).join(' · ');
  if(row.risks?.includes('上层含受限目录，随上层保留'))return '上层目录含受限内容，此项随上层保留。';
  if(row.risks?.includes('上层核验未完成'))return '上层目录未完成核验，此项暂时保留。';
  if(row.risks?.includes('含受限目录，整体保留'))return '内含受限子目录，整体保留。';
  return '';
}
function boundaryDialog(tab,page=1){
  const ui=tempUI,{report,tracking,status,writable}=ui.data,b=report.directoryCheck;
  if(!b)return;
  const pending=tracking?.watch?.pendingBoundaries||0,periodic=tracking?.watch?.periodicCount||0;
  if(tab==='open')tab=b.unknown||pending?'unknown':b.measured?'measured':'protected';
  const entries=b.items.filter(i=>i[tab]>0),limit=6,pages=Math.max(1,Math.ceil(entries.length/limit));
  page=Math.min(pages,Math.max(1,page));
  ui.boundaryView={tab,page};
  const busy=ui.busy||status?.requested||status?.started||ui.awaitingRefresh;
  const notes={
    measured:'仅统计开发输出的文件数、磁盘占用和修改情况。未读文件正文，内部文件名不展示。补查通过仍需保留。',
    protected:'数据库、上传、配置及服务专用目录只确认保护范围，内部文件数与大小不计入已测占用。请由所属项目核对用途和恢复要求。',
    unknown:b.unknown?(boundaryHelper[b.helper]||'目录变化后请等任务稳定再核验。独立挂载或访问权限问题请交给节点管理员。'):''
  };
  const numbers=(counts,labels)=>Object.entries(counts||{}).map(([k,n])=>(labels[k]||'其他')+' '+n+' 处').join(' · ');
  const info=i=>tab==='protected'?numbers(i.categories,boundaryTypes):tab==='unknown'?numbers(i.reasons,boundaryReasons):
    i.measured+' 处 · '+i.files+' 个文件 · '+stationSize(i.bytes)+(i.skipped?' · 内部另有 '+i.skipped+' 项未计入':'')+
    (i.changed===true?' · 与上次统计有变化':i.changed===false?' · 与上次统计一致':' · 暂无可比记录');
  const live=new Map(report.rows.map(r=>[r.id,r]));
  const list=entries.slice((page-1)*limit,page*limit).map(i=>{
    const row=live.get(i.item),linked=row&&row.path===i.path;
    return `<li><div><strong>${esc(i.path.split('/').pop())}</strong>
      <small>${esc(i.path)}</small><small>${esc(info(i))}</small>
      ${linked?`<small>${esc(row.workspace)} · ${esc(tempDecisions[tempPhase(row)])}</small>`:'<small>仅做范围检查，不纳入清理。</small>'}</div>
      ${linked?`<button data-boundary="item" data-row="${esc(row.id)}">查看目录</button>`:''}</li>`;
  }).join('');
  const pager=pages>1?`<div class="tmp-oc-tabs"><button data-boundary="prev" ${page===1?'disabled':''}>上一页</button>
    <span>${page} / ${pages}</span><button data-boundary="next" ${page===pages?'disabled':''}>下一页</button></div>`:'';
  const buttons=Object.entries(boundaryLabels).map(([k,v])=>`<button data-boundary="${k}" aria-pressed="${tab===k}">${v} ${b[k]}</button>`).join('');
  const empty=tab==='unknown'?(pending?'等待下一次核验。':'本次没有待核实的目录访问问题。'):'本次没有此类目录。';
  tempDialog('目录核验',`<section class="tmp-oc tmp-boundary"><div class="tmp-oc-head">
    <div><strong>${b.unknown?'有 '+b.unknown+' 处需要核实':pending?'受限目录有新变化':'目录访问核验完成'}</strong>
    <small>最近盘点 · ${stationTime(report.at)}</small></div>
    ${writable?`<button data-boundary="check" ${busy?'disabled':''}>${busy?'等待体检完成':'重新核验目录'}</button>`:'<small>只读权限，请联系节点管理员重新核验。</small>'}</div>
    ${pending?`<p class="tmp-oc-note" role="alert">${pending} 处受限目录新增或已变化，请重新核验。下方为上次盘点结果。</p>`:''}
    <div class="tmp-oc-tabs" role="group" aria-label="目录核验明细">${buttons}</div>
    ${notes[tab]?`<p>${notes[tab]}</p>`:''}
    <small>按所属目录合并展示，同一目录可能包含多处。${b.inherited?'另有 '+b.inherited+' 个子项随上层保护。':''}${b.parentUnknown?'另有 '+b.parentUnknown+' 个子项等待上层核验。':''}</small>
    <ul>${list||`<li>${empty}</li>`}</ul>${pager}
    <details><summary>这些目录什么时候再检查？</summary>
      <p>受限区域随定期盘点或手动体检核对，不逐个监听内部文件。${periodic?'其中 '+periodic+' 处位于文件追踪范围内，按盘点补查。':''}其他已覆盖位置仍由文件追踪记录变化。</p>
      <p>重新核验只提交只读体检，不移动文件，不执行回收。只读补查对比数量、占用和修改时间，不能证明文件内容完全相同。</p>
      <button data-tmp="range">查看文件追踪范围</button>
    </details></section>`);
}
document.addEventListener('click',event=>{
  const button=event.target.closest('.tmp [data-boundary]');
  if(!button||button.disabled||!tempUI.data?.report?.directoryCheck)return;
  const ui=tempUI,action=button.dataset.boundary,s=ui.boundaryView;
  if(action==='check'){
    if(ui.busy||!ui.data.writable||ui.data.status?.requested||ui.data.status?.started)return;
    $('tmp-dialog').close();
    return tempRead(true,false,true);
  }
  if(action==='item'){
    const row=ui.data.report.rows.find(r=>r.id===button.dataset.row);
    if(row)tempDetails(row,false,true);
    return;
  }
  if(['back','prev','next'].includes(action)){
    if(s)boundaryDialog(s.tab,s.page+(action==='back'?0:action==='prev'?-1:1));
  }else boundaryDialog(action);
});
