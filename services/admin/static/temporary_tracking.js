'use strict';
const tempDecisions={ready:'可申请隔离',review:'项目复核',waiting:'等待到期或处理',active:'有使用引用',protected:'受保护',unknown:'核验不足'};
const tempPeriods={baseline:'历史存量',event:'实时发现',job:'任务留痕',scan:'后续盘点发现',registry:'工具登记'};
const tempFileKinds={media:'截图与录像',report:'报告候选',scratch:'日志与临时文件',partial:'未完成文件'};
const tempPhase=r=>r.decision||(r.eligible?'ready':r.status==='review'?'review':'unknown');
const tempBadge=r=>badge(tempDecisions[tempPhase(r)],({ready:'good',review:'blue',waiting:'blue'})[tempPhase(r)]||'warn');
const tempMatches=(origin,period)=>!period||(period==='arrivals'?origin&&origin!=='baseline':origin===period);
const tempPeriodOptions={'':'全部时间来源',baseline:'历史存量',arrivals:'后续发现',event:'实时发现',job:'任务留痕',scan:'后续盘点发现'};
function tempProtectedSummary(row){
  const labels={business:'业务或附件暂存',source:'源码、文档与样例',environment:'依赖缓存与浏览器环境',delivery:'构建交付文件'};
  return Object.entries(row?.protectedGroups||{}).map(([key,[n,size]])=>(labels[key]||'受保护内容')+' '+n+' 项（'+stationSize(size)+'）').join('、');
}
function tempActions(rows){
  const count=k=>rows.filter(r=>tempPhase(r)===k).length;
  const tracked=tempUI.data.tracking,policy=tempUI.data.reviews?.policy;
  const cases=tempUI.data.reviews?.cases||[];
  const n=cases.filter(c=>c.status==='isolated').length;
  const ready=count('ready');
  return panel('清理与追踪','先看能否处理，再核对目录和文件。各项数量包含独立登记的子目录。',`
    <div class="tmp-metrics">
      <button data-tmp-phase="ready"><span>可申请隔离</span><strong>${ready}</strong><small>先隔离，保留恢复期</small></button>
      <button data-tmp-phase="review"><span>项目复核</span><strong>${count('review')}</strong><small>确认归属后由项目处理</small></button>
      <button data-tmp-period="arrivals"><span>后续发现</span><strong>${tracked?.arrivals??'—'}</strong><small>含短任务和已消失路径</small></button>
      <button data-tmp-nav="trash"><span>回收站</span><strong>${n}</strong><small>隔离期间可以恢复</small></button>
    </div>
    <div class="tmp-strip"><span>${!ready?tempEligibility(tempUI.data.report):'勾选后预览，提交后由队列重新核验。'}</span>
      <button class="primary" data-tmp-nav="cleanup">打开清理中心</button>
      <button data-tmp="guide">如何清理</button></div>
    <div class="tmp-summary-note">自动回收${policy?policy.automatic?'仅对开启后新托管的目录生效':'已关闭':'状态未知'} ·
      ${tracked?.watch?.running?'实时追踪中':'实时追踪待核实'} · 历史存量 ${tracked?.baselineCount??'—'} 项 ·
      <button data-tmp-nav="project-review" class="tmp-link">项目待办 ${reviewPending()} 张</button> ·
      <button data-tmp-nav="reviews" class="tmp-link">到期复查 ${cases.filter(c=>c.overdue).length} 项</button> ·
      <button data-tmp-nav="tracking" class="tmp-link">查看文件追踪</button></div>`);
}
function tempHandoff(c){
  const specific={
    tree:'核实分支合并、未推送提交、暂存、未跟踪及忽略项。只由仓库维护者按工作树规范处理。',
    copy:'检查有无独有修改、未提交的代码、未跟踪文件和仍被使用的副本。',
    release:'核对当前运行、上一回退、保护版本及保留数量。由项目版本工具处理。',
    artifact:'核实交付去向、验收记录和回退需要。由项目制品工具处理。',
    dependency:'确认没有共用者，再按项目缓存规则核对。不能直接删除共享缓存。',
    'file-partial':'核对写入进程、中断记录、备份验收和唯一恢复副本。到期只复查。'
  };
  return [`XDocker 复核单 ${c.id}`,`处理方式  ${caseLabels[c.status]}`,
    `项目  ${c.project||'待确认'}    负责人  ${c.owner}`,`复查时间  ${stationTime(c.due)}（北京时间）`,
    `原路径  ${c.path}`,`原因  ${c.reason}`,c.resource?`资源编号  ${c.resource}`:'',
    '核实原任务、属主、目录身份、进程、锁、服务和挂载。使用中或证据不全时保留。',
    specific[c.category]||'检查是否含独有代码、业务数据、备份或必要证据。只处理已确认归属的对象。',
    '本单仅请求复核，不授权删除。按项目要求另行取得回收授权。处理后附上结果和工具回执，保留项注明下次复查时间。'
  ].filter(Boolean).join('\n');
}
function tempGuide(){
  const p=tempUI.data.reviews?.policy;
  tempDialog('如何清理临时资源',`<p>${tempEligibility(tempUI.data.report)}</p>
    ${tempUI.data.report.at?'<button data-occupancy="open">查看进程占用和核验结果</button>':''}
    ${tempUI.data.report.directoryCheck?'<button data-boundary="open">查看目录核验</button>':''}
    <h4>手动清理托管目录</h4><p>清理中心 → 可申请隔离 → 勾选 → 回收预览 → 申请隔离托管目录。核验通过后可在回收站恢复。隔离至少 ${p?.isolationHours??24} 小时且满足保留期后，才可再次确认永久移除。</p>
    <h4>处理历史目录和散落文件</h4><p>勾选目录或在文件追踪中选择文件，点「发起项目复核」。核实责任项目后建单，点「复制给执行器」并转发到对应的项目会话。收到回复后在「项目复核」点「粘贴复核结果」，核对范围和风险再保存。人工转录不能授权清理。</p>
    <h4>后续自动回收${p?p.automatic?'已开启':'已关闭':'状态未知'}</h4><p>任务用 xdocker-resource allocate 单独分配可丢弃目录。节点维护者另行启用后，仅对启用后新增、到期、无引用且核验完整的托管目录自动隔离和复查移除。历史目录和手工隔离项不会追加入自动移除。项目工具自己的收尾独立执行。</p>
    <div class="tmp-actions"><button data-tmp-nav="cleanup">清理中心</button><button data-tmp-nav="project-review">项目复核</button><button data-tmp-nav="tracking">文件追踪</button><button data-tmp-nav="policy">回收策略</button></div>`);
}
function tempJournalQuery(f){
  const scope=f.scope||'all';
  return new URLSearchParams({scope,q:f.q,page:String(f.page),size:String(f.size),kind:f.kind,
    period:scope==='registry'?'':f.period||'',parent:scope==='registry'?'':f.parent||''}).toString();
}
async function tempLoadJournal(ui,key){
  const request=ui.journal={key,loading:true};
  try{
    const result=await api('resources/temporary/history?'+key);
    if(!Array.isArray(result?.items))throw new Error('追踪明细暂不可用');
    request.result=result;
  }catch(e){request.error=e.message;}
  finally{
    request.loading=false;
    if(tempUI===ui&&ui.journal===request&&current==='temporary'&&tempView()==='tracking')renderTemporary(true);
  }
}
function tempJournalStatus(){
  const t=tempUI.data.tracking||{},watch=t.watch||{},scan=tempUI.data.report?.tracking||{};
  const gaps=[...(watch.gaps||[]),...(scan.gaps||[])];
  if(watch.lost>(t.scan||0))gaps.push('最近一次监听缺口 '+stationTime(watch.lost));
  if(t.limited>(t.scan||0))gaps.push('最近一次任务文件明细达到上限 '+stationTime(t.limited));
  return `<div class="tmp-strip">${badge(watch.running?'实时追踪中':'实时追踪待核实',watch.running?'good':'warn')}
    <span>历史存量 ${t.baselineCount??'—'} · 后续发现 ${t.arrivals??'—'} · 待盘点 ${t.pending??'—'}</span><button data-tmp="range">范围与缺口${gaps.length?' ('+gaps.length+')':''}</button></div>`;
}
function tempJournalHelp(){
  const t=tempUI.data.tracking||{},w=t.watch||{},s=tempUI.data.report?.tracking||{};
  const fields=[['开始追踪',stationTime(t.started)],['首次完整索引',stationTime(t.baseline)],['最近盘点',stationTime(t.scan)],
    ['监听心跳',stationTime(w.at)],['监听目录',w.watched],['文件记录',t.files],['已离开原路径',t.gone],
    ['上次监听缺口',stationTime(w.lost)+(w.lost&&w.lost<=t.scan?' · 此后已盘点':'')],
    ['上次任务明细超限',stationTime(t.limited)+(t.limited&&t.limited<=t.scan?' · 此后已盘点':'')],
    ['本轮提示',[...(w.gaps||[]),...(s.gaps||[])].join(' · ')||'无额外提示']];
  const gaps={...w.omitted,...s.omitted};
  tempDialog('追踪范围与缺口',`<p>在当前用户的构建根、工作树、工作区及已识别的项目临时目录查找验证输出。只记录候选文件和目录的元数据，不读取日志正文。邮件附件、文档样例和依赖缓存等仅计入目录统计。跳过私有配置、符号链接和额外挂载。</p>
    ${w.periodicCount?`<p>${w.periodicCount} 处受限位置按盘点核对，不逐文件监听。${w.pendingBoundaries?w.pendingBoundaries+' 处有变化待复查。':''}</p>`:''}
    ${tempUI.data.report.directoryCheck?'<button data-boundary="open">查看目录核验</button>':''}
    ${tempDL(fields)}
    ${Object.keys(gaps).length?`<details open><summary>部分未核实目录</summary><ul>${Object.entries(gaps).map(([p,v])=>`<li>${esc(p)}<small>${esc(v)}</small></li>`).join('')}</ul></details>`:''}
    ${s.paths?.length?`<details><summary>已核对散落文件的目录（${s.paths.length} / ${s.roots}）</summary><ul>${s.paths.map(p=>`<li>${esc(p)}</li>`).join('')}</ul></details>`:''}
    <p>历史存量来自上一份盘点和首次补查。后续发现可能是新文件，也可能是后来补查到的旧文件。首次发现时间不能代表创建时间。</p>
    <p>迁移归档只核对未完成文件，正式备份不在清理范围。未接入工具的目录、超出监听范围或停机期间产生又消失的文件可能遗漏。实时事件只留线索，等待盘点核对。工具登记可查过往任务及回收回执。</p>
    <div class="tmp-actions"><button data-tmp-scope="registry">查工具登记</button><button data-tmp-nav="coverage">核对项目接入</button></div>`);
}
function tempTraceStatus(r){
  if(r.origin==='registry')return r.removed?badge('已确认回收','good'):badge(r.released?'已归还引用':'登记未归还','blue');
  if(r.ended)return badge(({moved:'已移出原路径',replaced:'原路径已替换',parent:'上层目录已移出',job:'任务已收尾'})[r.result]||'原路径已消失','warn');
  if(r.holders?.length)return badge('有使用引用','warn');
  if(r.protected)return badge('未完成 · 受保护','warn');
  if(!r.scanned||r.last>r.scanned||r.changed)return badge('待盘点','blue');
  if(r.scanned!==tempUI.data.tracking?.scan)return badge('本轮未见','warn');
  return badge('盘点发现','blue');
}
function tempFileSelectable(r){
  if(!r.file||r.ended||!r.scanned||r.scanned!==tempUI.data.tracking?.scan||r.last>r.scanned||r.changed)return false;
  const folder=tempUI.journalParents?.get(r.parent);
  return !r.parent||folder&&!folder.managed&&!folder.reserved;
}
function tempTracking(){
  const ui=tempUI,f=tempForm(),draft=f.draft||f,key=tempJournalQuery(f);
  const cached=ui.journal?.key===key?ui.journal:null;
  if(!cached&&!ui.busy)queueMicrotask(()=>{
    if(ui===tempUI&&ui.journal?.key!==key&&tempView()==='tracking'&&tempJournalQuery(tempForm())===key)tempLoadJournal(ui,key);
  });
  ui.journalParents=new Map((ui.data.report?.rows||[]).map(r=>[r.id,r]));
  const select=(k,title,values)=>stationSelect(k,title,values,draft[k]||'');
  const registry=draft.scope==='registry',sel=ui.files;
  const scope={all:'全部观察记录',directories:'仅目录',files:'仅候选文件',present:'最近可见',gone:'已离开原路径',pending:'待盘点',registry:'工具登记与回收回执'};
  const filters=`<form id="tmp-filter" class="station-form">
    <label>查找<input name="q" type="search" maxlength="256" placeholder="文件、路径、项目或任务" value="${esc(draft.q)}"></label>
    ${select('scope','记录范围',scope)}
    ${registry?'':select('period','发现来源',tempPeriodOptions)}
    ${select('kind','资源类型',{'':'全部类型',...(registry?leaseKinds:{...tempKinds,...tempFileKinds})})}
    <div class="tmp-actions"><button class="primary">查询</button><button type="button" data-tmp="clear">重置</button></div></form>`;
  const result=cached?.result,items=result?.items||[];
  const choices=items.filter(tempFileSelectable);
  const checkAll=choices.length&&choices.every(r=>sel.has(r.n));
  const bar=(f.scope!=='registry'||sel.size)?`<div class="tmp-strip">
    <label><input type="checkbox" id="tmp-files-all" class="tmp-check" ${checkAll?'checked':''} ${!choices.length?'disabled':''}> 本页可复核文件</label>
    <span>已选 ${sel.size} 个文件 · 仅登记，不移动</span>
    <button data-tmp="unselect-files" ${sel.size?'':'disabled'}>清空</button>
    ${ui.data.writable&&!reviewStopped()?`<button data-project-start="files" ${sel.size&&!ui.busy?'':'disabled'}>发起项目复核</button>`:''}
    <button class="primary" data-tmp="file-preview" ${sel.size&&!ui.busy?'':'disabled'}>复核所选文件</button></div>`:'';
  const empty=cached?.error?`<p role="alert" class="empty">${esc(cached.error)} <button data-tmp="retry-history">重试</button></p>`:
    !result?'<p class="empty" role="status">正在读取追踪记录…</p>':
    !result.ready?'<p class="empty">等待节点建立记录。可刷新记录或请求重新盘点。</p>':'<p class="empty">没有匹配项，请调整范围或重置筛选。</p>';
  const body=items.map((r,i)=>`<li>
    ${tempFileSelectable(r)?`<input class="tmp-check" type="checkbox" data-file-check="${r.n}" aria-label="复核 ${esc(r.path)}" ${sel.has(r.n)?'checked':''}>`:'<span></span>'}
    <div><strong>${esc(r.path.split('/').pop())}</strong><small>${esc(r.path)}</small>
      <small>${esc(tempFileKinds[r.kind]||tempKinds[r.kind]||leaseKinds[r.kind]||r.kind)} · ${esc(r.project||'项目待核实')}</small>${r.file&&!r.ended?reviewFile(r):''}</div>
    <div>${esc(tempPeriods[r.origin])}<small>${stationTime(r.first)}</small></div>
    <div>${tempTraceStatus(r)}<small>${r.ended?stationTime(r.ended):r.removed?stationTime(r.removed):stationSize(r.size)}</small></div>
    <button data-trace-detail="${i}">详情</button></li>`).join('');
  const summary=tempProtectedSummary(ui.journalParents.get(f.parent));
  const folder=f.parent?`<div class="tmp-strip"><span>仅查看 ${esc(ui.journalParents.get(f.parent)?.path||'原目录')} 的文件记录${summary?`<small>仅统计，不列明细 · ${esc(summary)}</small>`:''}</span><button data-tmp="clear">取消限定</button></div>`:'';
  const pager=result?tempPager({...f,page:result.page},Math.max(1,Math.ceil(result.total/f.size)),result.total):'';
  const order=f.scope==='directories'&&f.q.trim().startsWith('/')?'完整路径匹配项在前，其余按首次发现时间倒序。':'按首次发现时间倒序。';
  return panel('文件追踪',order+'路径消失可能是移动或改名，回收结果以工具回执为准。',
    tempJournalStatus()+folder+filters+bar+(body?`<ul class="tmp-list tmp-traces">${body}</ul>`:empty)+pager);
}
function tempDeliveryEvidence(r,lifecycle){
  if(!r.job||!r.project||r.kind!=='artifact'||!lifecycle?.deliveries?.length)return [];
  // A path alone cannot link a reused slot or identify the current version.
  const matches=lifecycle.deliveries.filter(d=>d.owner===r.job&&d.project===r.project&&
    (r.resource?d.resource===r.resource:d.origin===r.path&&r.origin==='job'));
  if(matches.length!==1)return [];
  const d=matches[0],client=lifecycle.clients?.find(c=>c.id===d.client);
  if(!client||client.project!==r.project)return [];
  const roles=(d.roles||[]).map(k=>versionLabels[k]).filter(Boolean).join(' · ');
  const usage=d.removed?'已确认回收':client.issue?'引用待核实，继续保留':roles||'暂无登记引用，仍由项目核实';
  return [['移交组件',client.component],['移交版本',d.version],['移交位置',d.path],
    ['移交时间',stationTime(d.transferred)],['版本状态',usage],['引用报告',stationTime(client.reported)]];
}
function tempTraceDetails(r){
  const parent=r.file?tempUI.journalParents.get(r.parent):[...tempUI.journalParents.values()].find(o=>o.path===r.path);
  const info=[['完整路径',r.path],['记录来源',tempPeriods[r.origin]],['项目',r.project||'未确认'],['任务号',r.job||'未匹配'],
    ['首次发现或登记',stationTime(r.first)]];
  if(r.resource)info.push(['资源编号',r.resource],['工具号',r.tool],['归还引用',stationTime(r.released)],['确认回收',stationTime(r.removed)]);
  else info.push(['最近观察',stationTime(r.last)],['最近盘点见到',stationTime(r.scanned)],['最近修改',stationTime(r.modified)],
    ['占用估算',stationSize(r.size)],['离开原路径',stationTime(r.ended)]);
  info.push(...tempDeliveryEvidence(r,tempUI.data.leases?.lifecycle));
  if(r.protected)info.push(['未完成文件','先确认写入状态和恢复需要，只允许人工复核'],['最早复查',stationTime(r.reviewAt)]);
  if(r.holders?.length)info.push(['文件引用',r.holders.join('、')]);
  if(parent&&!r.ended&&!r.removed)info.push(['当前目录建议',tempDecisions[tempPhase(parent)]],['下一步',parent.step],['使用者',(parent.holders||[]).join('、')||'见目录核验结果']);
  const msg=r.resource?'归还引用和确认回收分别记录。':r.ended?'只记录原路径状态，不据此推算释放量。':
    tempFileSelectable(r)?'可勾选此文件登记复核。项目负责人确认归属和保留要求后，由原工具处理。':'未盘点、已变化或托管文件不能单独申请处理。';
  tempDialog('追踪详情',tempTraceStatus(r)+tempDL(info)+`<p>${msg}</p><div class="tmp-actions">
    ${parent&&!r.ended&&!r.removed?`<button data-tmp-detail="${parent.id}">查看当前目录</button>`:''}
    ${r.job&&!r.resource?`<button data-tmp-reg="${esc(r.job)}">查看工具登记</button>`:''}</div>`);
}
async function tempFilePreview(){
  const ui=tempUI,ids=[...ui.files],revision=ui.data.report.revision;
  if(ui.busy||!ids.length)return;
  const button=document.querySelector('[data-tmp="file-preview"]');
  ui.busy=true;ui.error='';clearTimeout(ui.timer);button.disabled=true;button.textContent='正在核对…';
  try{
    const result=await api('resources/temporary',{action:'file-preview',revision,ids});
    if(ui!==tempUI||current!=='temporary'||tempView()!=='tracking'||String([...ui.files])!==String(ids))return;
    ui.proposal={ids,revision,token:result.token,action:'file-decide'};
    tempDialog('文件复核预览',`<p>所选 ${ids.length} 个文件只登记复核或保留。不会删除、移动或开启自动回收。</p>
      ${tempReviewForm(result)}<ul>${result.items.map(r=>`<li>${esc(r.path)}<small>${stationSize(r.size)} · ${r.risks.map(esc).join(' · ')}</small></li>`).join('')}</ul>`);
  }catch(e){ui.error=e.message;}
  finally{
    ui.busy=false;
    button.disabled=false;button.textContent='复核所选文件';
    if(ui===tempUI&&!$('tmp-dialog')?.open)renderTemporary(true);
    else if(ui===tempUI&&(ui.data.status.started||ui.data.status.requested))renderTemporaryTimer(ui);
  }
}
