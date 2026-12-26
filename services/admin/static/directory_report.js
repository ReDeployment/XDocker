'use strict';
// The inspection is a read model. Only the existing inventory can offer a review or recovery action.
const directoryAreas={workspace:'源码工作区',worktrees:'任务工作树',build:'构建与测试',runtime:'项目运行区',migrations:'迁移归档'};
const directoryChecks={caches:'项目内的 Go 缓存',outputs:'项目报告和测试输出',unknown:'源码区的未识别同级目录'};
const directoryStatuses={issue:'明确偏离',verify:'待核实',exception:'已批准例外',ok:'符合规范'};
const directoryChanges={new:'新增问题',ongoing:'持续问题',fixed:'已核实整改',unseen:'去向待核实'};
const directoryLabels={
  copy:['源码区疑似临时副本','核实独有代码、未合入提交、忽略文件和共享依赖。后续构建使用独立任务目录。','build'],
  registry:['构建区资源登记','用项目工具回执核对任务、目录身份和使用者。未登记的历史目录继续保留。','build'],
  tree:['Git 工作树位置','核对主仓库、锁、分支和服务挂载。长期服务树可登记位置例外，迁移交由项目处理。','worktrees'],
  runtime:['运行区责任项目','按组件核对服务登记、挂载和版本记录。保留当前版本、上一可用版本及所有保护版本。','runtime'],
  archive:['迁移归档命名','保留原件和恢复路径。先检查旧脚本的依赖、验收记录和其他可恢复副本。','migrations'],
  output:['源码区的输出目录','先核实是否为样例、受版本控制的文件或仍需保留的证据。临时输出交给构建工具管理。','build'],
  layout:['构建目录命名','历史布局先核实原任务。新任务使用 job.*，待交付内容放入 artifacts-*。','build'],
  cache:['项目内的 Go 编译缓存','已识别缓存标记。先核实项目和工具的共享配置及并发锁，当前不清空缓存。','build'],
  unknown:['源码区的未知目录','检查是否为长期项目、资料或旧工作区。确认用途后再决定是否登记项目。','workspace'],
  legacy:['源码区的旧迁移目录','核对原有备份、恢复脚本及验收状态。只检查目录位置。','migrations'],
  source:['长期源码位置','已按源码盘点识别长期项目位置。请在源码备份中另行检查双盘快照和恢复验证。','workspace']
};
const directoryProblems={registry:'构建区登记需核对',tree:'工作树位置需核对',runtime:'运行区责任项目待确认',
  layout:'构建目录命名偏离规范',archive:'迁移归档命名偏离规范'};
const directoryPending=item=>['issue','verify'].includes(item.status);
const directoryPaths=d=>({
  workspace:(d.paths?.workspace||d.root+'/workspace')+'/',
  worktrees:(d.paths?.worktrees||d.root+'/worktrees')+'/<仓库>/<任务>/',
  build:(d.paths?.build||d.root+'/runtime/'+d.build)+'/',
  runtime:(d.paths?.runtime||d.root+'/runtime')+'/<项目>/',
  migrations:(d.paths?.migrations||d.root+'/backups/migrations')+'/<项目>/YYYYMMDD-HHMMSS-<任务>/'
});
function directoryExpected(d,rule){
  const base=directoryPaths(d)[directoryLabels[rule][2]];
  return base+({copy:'job.<随机串>/src/',output:'job.<随机串>/output/',cache:'go-cache/ 或工具登记的共享缓存',
     registry:'job.<随机串>/ 或 artifacts-<标识>/',layout:'job.<随机串>/ 或 artifacts-<标识>/',
     runtime:' 或已登记的原生版本路径'}[rule]||'');
}
function directoryHint(i){
  const h=i.hint;
  if(!h)return i.name?'已匹配主项目 '+i.name:'尚未确认责任项目';
  const evidence=h.via==='git'?'关联的 Git 主仓库匹配':'源码清单中 '+h.compared+' 条代码路径有 '+h.matches+' 条同名';
  return (h.child?'子目录线索 · ':'')+evidence+'，可能归属 '+h.name+'。仅作提示，尚未认领。';
}
function directoryLive(d,r){
  if(tempUI.directoryArchive&&tempView()==='changes')return false;
  return d.current&&d.report===r&&tempUI.data.report.revision===r.revision;
}
function directoryRecord(d,r,i){
  if(!i.item||!directoryLive(d,r))return null;
  return tempUI.data.report.rows.find(v=>v.id===i.item&&v.path===i.path);
}
const directoryCompact=matchMedia('(max-width:900px)');
function directoryTabLayout(){
  const tabs=document.querySelector('.tmp .vertical-tab-list');
  if(!tabs)return;
  tabs.setAttribute('aria-orientation',directoryCompact.matches?'horizontal':'vertical');
  if(directoryCompact.matches){
    const active=tabs.querySelector('[aria-selected="true"]');
    if(active)tabs.scrollLeft=active.offsetLeft-tabs.offsetLeft-10;
  }
}
directoryCompact.addEventListener('change',directoryTabLayout);
function directoryAfterRender(view,ui){
  clearTimeout(ui.directoryTimer);
  directoryTabLayout();
  if(!['report','issues','changes','standards'].includes(view)||ui.busy||!ui.data?.directory||ui.data.directory.error)return;
  const marker=$('directory-live');
  if(!marker)return;
  const active=()=>ui===tempUI&&current==='temporary'&&marker.isConnected&&!ui.busy&&loggedIn;
  async function update(){
    if(!active())return;
    if(!document.hidden&&!$('tmp-dialog')?.open){
      try{
        const info=await api('resources/temporary/reports');
        if(!active())return;
        marker.innerHTML=directoryPulse(info,ui.data.directory);
        tempScanClock(ui,info);
      }catch(e){if(active())marker.textContent='无法核对最新体检状态，请刷新记录。';}
    }
    if(active())ui.directoryTimer=setTimeout(update,30000);
  }
  ui.directoryTimer=setTimeout(update,30000);
}
function directoryPulse(info,d){
  if(info.revision&&info.revision!==d.report?.revision)return '<button data-tmp="reload">新报告已生成，查看最新结果</button>';
  if(info.busy){
    if(info.phase==='waiting')return '排队中 · '+esc(info.reason||'等待工作站调度');
    if(info.phase==='running')return '正在检查目录，完成后更新报告';
    return '已申请体检，等待工作站调度';
  }
  if(info.inspectionRetry)return '仅体检重试预计 '+stationTime(info.inspectionRetry);
  if(info.error)return esc(info.error);
  if(info.pending)return `<button data-tmp-scope="pending">查看 ${Number(info.pending)} 条待盘点变化</button>`;
  return info.watching?'正在追踪已覆盖目录的变化':'实时追踪暂不可用，按周期盘点';
}
function directoryPanel(view,data){
  const d=data.directory;
  if(!d||d.error)return `<p class="station-alert" role="alert">${esc(d?.error||'节点暂未提供规范检查，只显示盘点记录。')}</p>`+
    (view==='report'&&data.report?.at?tempRows(data.report.rows,view):'');
  const archive=view==='changes'?tempUI.directoryArchive:null;
  const r=archive||d.report,st=data.status||{},tracked=data.tracking||{};
  const pulse=directoryPulse({...st,pending:tracked.pending,watching:tracked.watch?.running,busy:st.started||st.requested},d);
  const heading=`<div class="dir-meta"><strong>${esc(d.root)} · 规范 v${d.version}</strong>
    <span class="dir-next">${st.next&&!(st.started||st.requested)?'下次定期盘点 '+stationTime(st.next):'按工作站队列调度'}</span>
    <span id="directory-live" role="status">${pulse}</span></div>`;
  const stale=d.report&&!archive&&!directoryLive(d,r)?`<p role="alert" class="station-alert">显示上次报告（${stationTime(d.report.at)}）。${st.started||st.requested?'正在重新体检。':'报告已过期或与本次盘点、规范不一致，请重新体检。'}暂不提供基于旧报告的操作。</p>`:'';
  const failed=d.failed&&!archive&&!(st.started||st.requested);
  const covered=new Set(archive?[]:data.warnings||[]);
  if(!archive&&covered.has('部分事件或文件明细不完整，见「文件追踪」'))covered.add('部分文件明细未能完整盘点');
  const notes=(r?.warnings||[]).filter(w=>!covered.has(w)&&!occupancyWarnings.has(w))
    .map(w=>archive?'当时的提示 · '+w:w);
  if(failed)notes.unshift('本次盘点已完成，但体检报告未生成。请检查采集服务日志和报告容量后重试。');
  const info=notes.length?`<p class="station-alert" role="alert">${notes.map(esc).join(' · ')}</p>`:'';
  let body;
  if(view==='standards')body=directoryStandards(d,data);
  else if(view==='report'&&!r&&data.report?.at)body='<p class="dir-note">等待首次目录体检，以下仅显示现有盘点。规范检查结果生成后将补充问题和依据。</p>'+tempRows(data.report.rows,view);
  else if(failed&&!r)body='';
  else if(!r)body=panel('等待首次目录体检','已启用的采集节点会在下一次盘点生成报告。',
    `<p class="dir-note">${st.started||st.requested?'正在排队或执行，完成后自动显示结果。':data.writable?'可点上方「立即体检」提前检查。刷新记录只读取已有结果。':'当前为只读模式，请等待自动盘点。'}</p>`);
  else if(view==='report'&&directoryLive(d,r))body=tempRows(data.report.rows,view,r);
  else if(view==='report')body=panel('等待重新体检','原清单已过期。新结果生成前只可查看历史依据。',
    '<div class="tmp-strip"><a href="#temporary/issues">按规范查看</a><a href="#temporary/changes">体检历史</a></div>',
    stationLinkedJob()?tempJobLink(stationLinkedJob()):'');
  else if(tempForm().list)body=directoryList(d,r);
  else if(view==='changes')body=directoryHistory(d,r);
  else body=directoryOverview(d,r);
  return `<div class="dir-panel">${heading}${stale}${info}${body}</div>`;
}
function directoryOverview(d,r){
  const t=r.totals, rows=r.items.filter(directoryPending);
  const action='<a href="#temporary/report">返回目录清单</a>';
  const counts=Object.entries(directoryStatuses).map(([s,label])=>`<button data-dir-status="${s}" ${(t.outcomes[s]||0)?'':'disabled'}>
    <span>${label}</span><strong>${t.outcomes[s]||0}</strong></button>`).join('');
  const grouped=Object.keys(directoryLabels).map(rule=>{
    const matches=rows.filter(i=>i.rule===rule);
    if(!matches.length)return '';
    const total=r.items.filter(i=>i.rule===rule).length+(rule==='archive'?t.archivesOK:0);
    const outer=matches.filter(i=>i.item&&!i.nested);
    const later=outer.filter(i=>tempMatches(i.origin,'arrivals')).length;
    const nested=matches.filter(i=>i.nested).length;
    const clues=matches.filter(i=>i.hint).length;
    const areas=Object.entries(directoryAreas).map(([s,label])=>[label,matches.filter(i=>i.area===s).length]).filter(([,n])=>n);
    const context=[later?'后续发现 '+later+' 项':'',clues?clues+' 项有项目线索':'',nested?'含 '+nested+' 个嵌套项':'',
       areas.length>1?areas.map(([l,n])=>l+' '+n).join('、'):''].filter(Boolean);
    const space=outer.length?'外层约 '+stationSize(tempCount(outer)):nested?'占用计入上层':'仅核对目录';
    const title=directoryProblems[rule]||directoryLabels[rule][0];
    return `<li><div><strong>${title}</strong>
      <small>${context.length?context.join(' · '):directoryLabels[rule][1]}</small></div>
      <div><b>${matches.length}${total>matches.length?' / '+total:''} 项</b><small>${space}</small></div>
      <button data-dir-rule="${rule}" aria-label="查看${title}">查看清单</button></li>`;
  }).join('');
  return panel('目录体检报告',`${t.outer} 个外层目录 · ${t.nested} 个子项已去重 · 已测约 ${stationSize(t.size)}`,
    `<div class="dir-stats">${counts}</div><h4>优先核对</h4>
      <ul class="dir-groups">${grouped||'<li class="empty">本次已检查的范围内没有待处理项。</li>'}</ul>
      <p class="dir-note">按检查项计数，同一目录可命中多条规范。占用含受保护内容，不能用来估算可释放空间。</p>`,action);
}
function directoryHistory(d,r){
  const t=r.totals,c=r.changes,archive=!!tempUI.directoryArchive;
  const options=d.history.map((entry,n)=>`<option value="${esc(entry.revision)}" ${entry.revision===r.revision?'selected':''}>
    ${n?'':'最新 · '}${stationTime(entry.at)}${entry.partial?' · 部分可见':''}</option>`).join('');
  const history=`<div class="dir-history"><label>查看报告<select id="dir-period" ${tempUI.directoryLoading?'disabled':''}>
    ${archive&&!d.history.some(h=>h.revision===r.revision)?'<option selected>已轮换的报告</option>':''}${options}</select></label>
    ${archive?'<button data-dir-home>返回最新报告</button>':'<span>最近 30 期 · 北京时间</span>'}</div>`;
  const note=archive?'正在查看历史快照，仅供查阅。':'后续发现包括新生成的目录和此前漏扫的目录。';
  const unknown=t.origins.unknown?`<div class="tmp-strip"><span>首次发现依据不足</span>
    <button data-dir-origin="unknown">核对 ${t.origins.unknown} 个目录</button></div>`:'';
  const changed=directoryLive(d,r)?new Set(tempUI.data.report.rows.filter(i=>i.changedSinceScan).map(i=>i.id)):new Set();
  const count=new Set(r.items.filter(i=>changed.has(i.item)).map(i=>i.item)).size;
  const shift=r.previousAt?`<div class="dir-stats">${Object.entries(directoryChanges).map(([k,v])=>
    `<button data-dir-change="${k}" ${c[k]?'':'disabled'}><span>${v}</span><strong>${c[k]}</strong></button>`).join('')}</div>
    <p class="dir-note">对比 ${stationTime(r.previousAt)}。${r.partial||r.previousPartial?'有一轮检查不完整，仅比较可见项，暂不确认整改。':''}原路径消失或身份改变时，单列去向待核实。</p>`:
    '<p class="dir-note">暂无同范围、同版规范的上期报告。首次体检或范围变化后，从本期开始对比。</p>';
  const o=r.occupancy;
  const snapshot=archive?`<p class="dir-note">当时的进程核验 · ${o?.at?'同账号已核实 '+(o.direct+o.assisted)+' 个，其中补查 '+o.assisted+' 个，未核实 '+o.unknown+' 个。':'旧报告未记录明细。'}当前占用请看最新报告。</p>`:'';
  const scope=archive?`<p class="dir-note">当时的目录核验 · ${r.directoryCheck?.measured!=null?'补查 '+r.directoryCheck.measured+' 处，仅保护 '+r.directoryCheck.protected+' 处，待核实 '+r.directoryCheck.unknown+' 处。':'旧报告未记录明细。'}</p>`:'';
  return panel('存量与新增','按外层目录去重，统计首次发现来源和逐项变化。',history+snapshot+scope+
    `<div class="dir-stats dir-origin">
      <button data-dir-origin="baseline" ${t.baseline?'':'disabled'}>历史存量<strong>${t.baseline}</strong><small>首次建档已存在</small></button>
      <button data-dir-origin="arrivals" ${t.later?'':'disabled'}>后续发现<strong>${t.later}</strong><small>事件 ${t.origins.event||0} · 任务 ${t.origins.job||0} · 盘点 ${t.origins.scan||0}</small></button>
      </div><p class="dir-note">${note}</p>${unknown}
      ${count?`<div class="tmp-strip"><span>盘点期间或之后发生变化，需核对目录身份。</span><button data-dir-change="changed">重查 ${count} 个目录</button></div>`:''}
      <h4>本期与上期对比</h4>${shift}
      <div class="dir-footer"><button data-dir-every>查看本期全部检查项</button>
      ${archive?'':'<button data-tmp-nav="tracking">查看文件追踪</button>'}</div>`);
}

function directoryList(d,r){
  const f=tempForm(),draft=f.draft||f,form=f.list,query=f.q.trim().toLowerCase();
  const changed=new Set(tempUI.data.report.rows.filter(i=>i.changedSinceScan).map(i=>i.id));
  const seen=new Set();
  const unique=i=>{if(i.nested||!i.item||seen.has(i.item))return false;seen.add(i.item);return true;};
  let source=form.change==='unseen'?r.unseen:r.items;
  if(form.change==='changed')source=source.filter(i=>changed.has(i.item));
  if(form.period||form.change==='changed'){
    const keys=new Set();
    source=[...source].sort((a,b)=>Number(b.rule==='registry')-Number(a.rule==='registry')).filter(i=>{
      if(form.period)return (form.period==='unknown'?!i.origin:tempMatches(i.origin,form.period))&&unique(i);
      if(keys.has(i.item))return false;
      keys.add(i.item);return true;
    });
  }
  const eligible=source.filter(i=>(!form.rule||i.rule===form.rule&&directoryPending(i))&&
    (!form.status||i.status===form.status)&&(!form.change||['changed','unseen'].includes(form.change)||i.change===form.change));
  const groups=Object.fromEntries(eligible.map(i=>[i.workspace||'_none',i.workspace||'未分组']));
  const items=eligible.filter(i=>(!f.group||f.group===(i.workspace||'_none'))&&(!f.area||i.area===f.area)&&
    tempMatches(i.origin,f.period)&&[i.name,i.project,i.workspace,i.path,i.hint?.name,i.hint?.project,directoryLabels[i.rule][0]].join(' ').toLowerCase().includes(query))
    .sort((a,b)=>Number(tempMatches(b.origin,'arrivals'))-Number(tempMatches(a.origin,'arrivals'))||
      (b.size||0)-(a.size||0)||a.path.localeCompare(b.path));
  const pages=Math.max(1,Math.ceil(items.length/f.size));
  f.page=Math.min(f.page,pages);
  const title=form.rule?(directoryProblems[form.rule]||directoryLabels[form.rule][0]):form.status?directoryStatuses[form.status]:
    form.period==='unknown'?'首次发现依据不足':form.period?tempPeriodOptions[form.period]:
    form.change==='changed'?'盘点期间或之后发生变化':directoryChanges[form.change]||'本期全部检查项';
  const back=tempView()==='changes'?'存量与新增':'体检报告';
  const filters=`<form id="tmp-filter" class="station-form dir-filter">
    <label>筛选项目或目录<input name="q" type="search" value="${esc(draft.q)}" placeholder="可选"></label>
    ${stationSelect('area','目录范围',{'':'全部范围',...directoryAreas},draft.area||'')}
    ${stationSelect('group','Workspace',{'':'全部分组',...groups},draft.group)}
    <div class="tmp-actions"><button class="primary">查询</button><button type="button" data-dir-reset>重置</button></div>
  </form>`;
  const page=items.slice((f.page-1)*f.size,f.page*f.size);
  const entries=page.map(i=>{
    const label=i.name||i.hint?.name&&i.hint.name+'（待确认）'||i.workspace||directoryAreas[i.area];
    const row=directoryRecord(d,r,i);
    const status=i.since?directoryChanges.unseen:directoryStatuses[i.status];
    const detail=i.changedDuringScan?'盘点期间已变化':row?.changedSinceScan?'盘点后已变化':
      i.item&&!i.origin?'首次发现依据不足':i.change?directoryChanges[i.change]:
      i.origin?tempPeriods[i.origin]:i.since?'自 '+stationTime(i.since):'仅核对目录';
    return `<li><div><strong>${esc(label)} · ${directoryLabels[i.rule][0]}</strong><small>${esc(i.path)}</small>
      <small>${detail}${i.children?' · 内含 '+i.children+' 项':''}${i.nested?' · 已计入上层':''}</small></div>
      <div>${badge(status,i.since?'warn':({ok:'good',exception:'blue'})[i.status]||'warn')}
      ${i.size!=null?`<small>${stationSize(i.size)}</small>`:''}</div>
      <button data-dir-item="${esc(i.key)}">查看依据</button></li>`;
  }).join('');
  const label=form.rule?directoryLabels[form.rule][1]:form.change==='unseen'?'缺少同一身份的本期记录，不能据此认定已清理。':'按后续发现优先、占用从大到小排序。';
  const archives=!form.rule&&!form.change&&!form.period&&(!form.status||form.status==='ok')&&r.totals.archivesOK;
  return panel(title,label,filters+(archives?`<p class="dir-note">另有 ${r.totals.archivesOK} 个迁移归档命名符合规范，仅保留合计。</p>`:'')+
    `<ul class="dir-groups">${entries||'<li class="empty">没有匹配的记录，请调整筛选或返回报告。</li>'}</ul>`+
    tempPager(f,pages,items.length),`<button data-dir-back>返回${back}</button>`);
}
function directoryDetails(d,r,i){
  if(!i)return;
  const row=directoryRecord(d,r,i);
  const reason=directoryLabels[i.rule][1],expected=directoryExpected(d,i.rule);
  const list=[['检查结果',i.since?'去向待核实':directoryStatuses[i.status]],['发现位置',i.path],['规范位置',expected]];
  if(i.since)list.push(['首次未见',stationTime(i.since)],['下一步','核对原任务与工具回执。目录消失、无权限或同名替换都不会视为已回收。']);
  else{
    if(i.item)list.push(['盘点范围',stationSize(i.size)+(i.nested?' · 已计入上层':'')+(i.children?' · 内含 '+i.children+' 项':'')+(i.incomplete?' · 扫描不完整':'')]);
    if(i.hint||i.name||i.item)list.push(['责任项目',row?.routing&&!i.hint?reviewRouteText(row,true):directoryHint(i)]);
    if(row&&boundaryEvidence(row))list.push(['目录核验',boundaryEvidence(row)]);
    else if(i.restricted)list.push(['目录核验','受限区域，继续保留。']);
    if(i.changedDuringScan)list.push(['现场变化','盘点期间已变化，先查原任务的追踪记录和回执。路径消失不能确认已回收。']);
    else if(row?.changedSinceScan)list.push(['现场变化','盘点后又有变化，需重新体检再操作。']);
    if(i.item&&!i.origin)list.push(['首次发现','依据不足，请核对该路径的历史记录。']);
    if(row)list.push(['进程占用',occupancyEvidence(row)]);
    if(row?.risks?.length)list.push(['保留依据',row.risks.join('、')]);
    if(row)list.push(['处理建议',tempDecisions[tempPhase(row)]+' · '+(row.step||'核实用途与保留要求')]);
    if(i.exception)list.push(['已批例外',i.exception.project+' · '+i.exception.owner+' · 至 '+stationTime(i.exception.until)],['理由',i.exception.reason]);
    list.push(['下一步',reason]);
  }
  const allow=!!(row&&i.origin&&!row.changedSinceScan&&!i.since&&!i.changedDuringScan);
  const action=allow&&i.status!=='ok'?reviewRow(row,true):'';
  const exception=i.canExcept&&directoryLive(d,r)&&!row?.changedSinceScan&&(!i.item||allow)&&tempUI.data.writable;
  const trace=i.since||i.changedDuringScan||row?.changedSinceScan||(i.item&&!i.origin);
  tempDialog(directoryLabels[i.rule][0],tempDL(list)+
    `<div class="dir-review">${action}
      ${row&&boundaryEvidence(row)?'<button data-boundary="open">查看目录核验</button>':''}
      ${row?tempJobLink(row.job?.id):''}
      ${row?`<button data-tmp-detail="${esc(row.id)}">查看资源详情</button>`:''}
      ${exception?`<button data-dir-except="${esc(i.key)}">登记位置例外</button>`:''}
      ${trace?`<button data-tmp-scope="directories" data-tmp-reg="${esc(Array.from(i.path).slice(-256).join(''))}">查看该路径的追踪记录</button>`:''}
      ${!row&&!i.since?'<small>只核对目录，不在这里移动或删除文件。</small>':''}
    </div>`);
}
function directoryStandards(d,data){
  const paths=directoryPaths(d),saved=d.settings,r=d.report;
  const guides={
    workspace:'长期项目放在源码区。构建副本、输出、缓存和不明目录按用途核对。',
    worktrees:'登记任务工作树，核对主仓库和实际使用者。已有长期服务树先确认用途。',
    build:'复用本机 UID 对应的构建根。临时任务用 job.*，交付产物用 artifacts-*，分别核对资源登记。',
    runtime:'仅检查运行区资源候选，另支持已登记的原生版本路径。核实责任项目、运行和回退引用。',
    migrations:'仅核对项目下归档目录的命名。恢复可用性须另行验证。'
  };
  const list=Object.entries(directoryAreas).map(([key,label])=>`<li><div><strong>${label}</strong>
    <small><code>${esc(paths[key])}</code></small><small>${guides[key]}</small></div>
    ${saved.scopes.includes(key)?badge('检查中','good'):badge('未选','warn')}</li>`).join('');
  const controls=data.writable?'<button data-dir-config>调整体检范围</button>':'';
  const exceptions=saved.exceptions.map(entry=>`<li><div><strong>${esc(entry.project)} · ${esc(entry.owner)}</strong>
    <small>${esc(entry.path)}</small><small>${directoryLabels[entry.rule][0]} · ${esc(entry.reason)}</small>
    <small>${entry.until*1000<=Date.now()?'已到期':'到期'} · ${stationTime(entry.until)}</small></div>
    ${data.writable?`<button data-dir-revoke="${esc(entry.key)}">撤销例外</button>`:''}</li>`).join('');
  const extra=(r?.extra||[]).map(([path])=>esc(path)).join('、');
  return panel('规范与范围','按开发目录约定核对位置、登记和项目归属。调整范围只影响体检报告。',
    `<ul class="dir-groups dir-rules">${list}</ul>
      <details class="tmp-help"><summary>补充检查和不扫描的范围</summary>
        <p>补充检查 · ${saved.checks.map(k=>directoryChecks[k]).join('、')||'未选'}</p>
        ${extra?`<p>上次盘点的节点自定义范围 · ${extra}</p>`:''}
        <p>按已启用目录和节点私有配置核对。不展开业务卷、容器存储、数据库、用户上传区或额外挂载。不跟随符号链接。归档命名正确仅统计数量。</p>
        <p>源码清单和 Git 关联仅提供线索。文件事件补充发现，正式报告随盘点生成。报告只覆盖可见范围。</p>
      </details>
      <h4>位置例外 · ${saved.exceptions.length} 项</h4><ul class="dir-groups dir-rules">${exceptions||'<li class="empty">暂无例外。核对目录依据后可按用途登记。</li>'}</ul>
      <p class="dir-note">每条例外仅适用于指定目录身份和检查项。到期后重新检查。不会授予删除权限。</p>`,controls);
}
function directoryScope(d){
  const a=tempUI.directoryDraft||d.settings;
  const options=(values,key)=>Object.entries(values).map(([id,label])=>`<label><input class="tmp-check" type="checkbox"
    name="${key}" value="${id}" ${a[key].includes(id)?'checked':''}>${label}</label>`).join('');
  tempDialog('调整体检范围',`<form id="dir-settings">
    <fieldset><legend>检查目录 · 至少选择一项</legend>${options(directoryAreas,'scopes')}</fieldset>
    <fieldset><legend>源码区补充检查</legend>${options(directoryChecks,'checks')}</fieldset>
    <p>保存后申请新一轮体检。范围改变会重新建立对比基线，不会停止原有盘点、追踪、备份或保护。</p>
    <p class="dir-error" role="status"></p>
    <div class="tmp-actions"><button class="primary">保存并申请体检</button>
    <button type="button" data-dir-discard>取消修改</button></div></form>`);
}
function directoryException(i){
  if(!i?.canExcept)return;
  tempDialog('登记位置例外',tempDL([['指定目录',i.path],['适用检查',directoryLabels[i.rule][0]]])+
    `<form class="tmp-decision" id="dir-exception" data-key="${esc(i.key)}">
      <label>适用项目<input required name="project" maxlength="100" value="${esc(i.name||'')}"></label>
      <label>负责人<input required name="owner" maxlength="64" placeholder="人员或团队标识"></label>
      <label class="tmp-wide">用途和批准依据<input required minlength="2" name="reason" maxlength="180" placeholder="请勿填写凭据或私密信息"></label>
      <label>复查期限（天）<input type="number" name="days" min="1" max="365" value="30" required></label>
      <small class="tmp-wide">只调整这一项的位置判断。其他登记要求、子目录、现有文件及回收权限均不改变。</small>
      <button class="primary">确认登记</button><button type="button" data-tmp="dismiss">取消</button>
    </form>`);
}

function directoryShow(list,focus=''){
  const f=tempForm();
  const size=f.size;
  Object.assign(f,tempDefaults(),{list,area:'',draft:null,size});
  renderTemporary(true);
  const panel=$('view-temporary-panel');
  (focus&&panel.querySelector(focus)||panel).focus({preventScroll:true});
  panel.scrollIntoView({block:'start'});
}
async function directoryPeriod(revision){
  const ui=tempUI;
  if(ui.directoryLoading||ui.busy)return;
  if(!revision||revision===ui.data.directory.report.revision){
    ui.directoryArchive=null;return directoryShow(null);
  }
  ui.directoryLoading=true;ui.error='';renderTemporary(true);
  try{
    const archived=await api('resources/temporary/reports?revision='+encodeURIComponent(revision));
    if(ui===tempUI)ui.directoryArchive=archived.report;
  }catch(e){ui.error=e.message;}
  finally{
    ui.directoryLoading=false;
    if(ui===tempUI&&current==='temporary'&&tempView()==='changes')directoryShow(null,'#dir-period');
  }
}
function directoryDraft(form){
  const values=new FormData(form);
  return {revision:tempUI.directoryDraft?.revision??tempUI.data.directory.settings.revision,
    scopes:values.getAll('scopes'),checks:values.getAll('checks')};
}
document.addEventListener('change',e=>{
  if(e.target.id==='dir-period')return directoryPeriod(e.target.value);
  if(e.target.form?.id==='dir-settings')tempUI.directoryDraft=directoryDraft(e.target.form);
});
document.addEventListener('submit',e=>{
  const form=e.target;
  if(!['dir-settings','dir-exception'].includes(form.id))return;
  e.preventDefault();
  const ui=tempUI;
  if(ui.busy||!ui.data?.writable)return;
  const d=ui.data.directory;
  if(form.id==='dir-settings'){
    const draft=directoryDraft(form);
    if(!draft.scopes.length){
      form.querySelector('.dir-error').textContent='至少选择一个检查目录。';
      form.querySelector('input').focus();return;
    }
    return tempSubmit(ui,{action:'directory-policy',previous:draft.revision,scopes:draft.scopes,checks:draft.checks});
  }
  const body=Object.fromEntries(new FormData(form));
  return tempSubmit(ui,{action:'directory-except',previous:d.settings.revision,revision:d.report.revision,
     key:form.dataset.key,...body,days:Number(body.days)});
});
document.addEventListener('click',e=>{
  const btn=e.target.closest('.tmp button');
  if(!btn||btn.disabled||!Object.keys(btn.dataset).some(key=>key.startsWith('dir')))return;
  const b=btn.dataset,ui=tempUI,d=ui.data?.directory;
  if(!d||ui.busy||ui.directoryLoading)return;
  const r=tempView()==='changes'&&ui.directoryArchive||d.report;
  if(b.dirRule)return directoryShow({rule:b.dirRule});
  if(b.dirStatus)return directoryShow({status:b.dirStatus});
  if(b.dirChange)return directoryShow({change:b.dirChange});
  if(b.dirOrigin)return directoryShow({period:b.dirOrigin});
  if(b.dirEvery!==undefined)return directoryShow({});
  if(b.dirReset!==undefined)return directoryShow(tempForm().list);
  if(b.dirHome!==undefined)return directoryPeriod(null);
  if(b.dirBack!==undefined){
    const prev=tempForm().list;
    const selector=Object.entries(prev).map(([k,v])=>'[data-dir-'+(k==='period'?'origin':k)+'="'+v+'"]')[0];
    return directoryShow(null,selector);
  }
  if(b.dirItem)return directoryDetails(d,r,(tempForm().list?.change==='unseen'?r.unseen:r.items).find(i=>i.key===b.dirItem));
  if(!ui.data.writable)return;
  if(b.dirConfig!==undefined)return directoryScope(d);
  if(b.dirDiscard!==undefined){ui.directoryDraft=null;return $('tmp-dialog').close();}
  if(b.dirExcept&&directoryLive(d,r))return directoryException(r.items.find(i=>i.key===b.dirExcept));
  if(b.dirRevoke){
    const entry=d.settings.exceptions.find(x=>x.key===b.dirRevoke);
    if(entry)tempConfirm('撤销位置例外',tempDL([['指定目录',entry.path],['适用检查',directoryLabels[entry.rule][0]]])+
      '<p>下次体检恢复按规范判断，文件保持原位。</p>','确认撤销',
      {action:'directory-revoke',previous:d.settings.revision,key:entry.key});
  }
});
