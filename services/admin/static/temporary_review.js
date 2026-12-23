'use strict';
// Project replies are independent of cleanup rights. All permissions come from the current node response.
const reviewActors={codex:'Codex',claude:'Claude',agy:'AGY',maintainer:'项目维护者'};
const reviewLabels={open:'待领取',claimed:'复核中',keep:'建议保留',partial:'建议部分回收',all:'建议整体回收',
  authorized:'已单独授权',prepared:'等待回执',blocked:'执行前受阻',withdrawn:'已撤回',done:'回执已核实'};
const reviewEvidence={purpose:'原任务与用途',code:'独有代码、提交与推送',usage:'占用、共享与回退依赖',recovery:'重建或恢复依据'};
const reviewCases=()=>tempUI.data?.reviews?.cases.filter(c=>c.review)||[];
const reviewByID=id=>id&&reviewCases().find(c=>c.id===id);
const reviewActive=()=>tempView()==='project-review'&&reviewPending()>0;
const reviewPending=()=>reviewCases().filter(c=>c.status==='project').length;
const reviewName=c=>c.review.projectName||c.project;
const reviewActor=c=>c.review.executor?(reviewActors[c.review.executor]||c.review.executor)+(c.review.manual?' · 人工转录':' · 项目凭据'):'尚未领取';
const reviewStopped=()=>!Array.isArray(tempUI.data.reviews?.projects);
const reviewRouteLabels={assigned:'已匹配项目',suggested:'有项目线索',multiple:'多个候选项目',missing:'缺少线索',blocked:'登记待修正'};
const reviewVia={job:'任务回执或资源登记',registered:'登记目录或上层归属',shared:'共用目录或旧工作路径',
  name:'运行区或工作树名称',group:'同一 Workspace',git:'关联 Git 主仓库',catalog:'源码清单',parent:'上层目录线索'};
function reviewCandidateNames(row){
  const projects=tempUI.data.reviews?.projects||[];
  return (row.routing?.candidates||[]).map(k=>projects.find(p=>p.id===k)?.name||k);
}
function reviewRouteText(r,detail=false){
  const route=r.routing;
  if(!route)return '';
  if(route.via==='conflict')return '任务和登记目录指向不同项目，请先核对登记。';
  if(route.via==='unregistered')return '任务项目尚未匹配启用的主项目，请核对项目标识。';
  if(route.status==='missing')return '暂无项目线索，请核对原任务回执。';
  const names=reviewCandidateNames(r);
  if(route.status==='assigned')return detail?(reviewVia[route.via]||'登记匹配')+' · '+(names[0]||r.project):'';
  const label=names.length===1?names[0]:detail?names.join('、')+(route.total>names.length?' 等 '+route.total+' 个项目':''):route.total+' 个候选项目';
  return (detail?(reviewVia[route.via]||'归属线索')+' · ':'')+label+'（待确认）';
}
function reviewRight(c){
  const r=c.review;
  if(r.phase==='done')return [r.verdict==='partial'?'仅单项回执已核实':'回执已核实','已核实原路径消失，未统计释放量。','good'];
  if(r.phase==='withdrawn')return ['继续保留','已撤回，未确认回收。'];
  if(reviewStopped())return ['暂停处理','复核信息不完整，请刷新后重试。'];
  if(r.phase==='prepared')return ['等待回执',r.expired?'执行时限已到，须核实实际结果。':'项目工具执行前复查已通过，等待实际处理结果。'];
  if(r.phase==='blocked')return ['核验未通过',r.blocker||'执行前核验失败，请重新复核。'];
  if(r.projectChanged)return ['核验未通过','项目登记已变化，请核对归属，撤回旧单后重新复核。'];
  if(r.stale)return ['核验未通过','原盘点项已变化。请核对现场，撤回旧单后重新复核。'];
  if(c.overdue)return ['已到复查期','超时继续保留，核对现场后重新建单。'];
  if(r.phase==='keep')return ['继续保留','项目建议保留全部内容。'];
  if(r.manual)return ['继续保留','人工转录仅作参考。退回待领取后，由授权项目工具独立回复。'];
  if(r.phase==='open'&&r.forwarded)return ['未授权清理','已手动转发，收到回复后粘贴到本单。'];
  if(r.phase==='open'&&r.forwarded)return ['未授权清理','已标记转发，收到回复后粘贴到本单。'];
  if(['open','claimed'].includes(r.phase))return ['未授权清理',r.phase==='claimed'?'项目工具已领取，等待项目结论。':r.connected?'可手动转发，或等待项目工具领取。':'手动转发指令，收到回复后粘贴到本单。'];
  const ok=r.checks?.find(x=>!x.reasons.length);
  if(!ok)return ['核验未通过',r.checks?.[0]?.reasons[0]||'核验信息不完整。'];
  if(r.phase==='authorized')return ['限单项复查','仅原领取工具可执行下一步，仍须提交回执。','blue'];
  return ['待单独授权','仅对核验通过的单项开放确认。','blue'];
}
function reviewRow(r,detail=false,compact=false){
  const c=r.projectReview&&reviewByID(r.projectReview);
  if(c){
    if(compact)return `${c.path!==r.path?'<small>随上层复核</small>':''}<button class="tmp-link" data-project-case="${esc(c.id)}">查看复核单</button>`;
    const [right]=reviewRight(c);
    return `<small class="tmp-case-line">${esc(reviewName(c))} · ${esc(reviewActor(c))}</small><small>${esc(reviewLabels[c.review.phase])} · ${esc(right)}${c.path!==r.path?' · 随上层复核':''}</small>
      <button class="tmp-link" data-project-case="${esc(c.id)}">查看复核单</button>`;
  }
  if(r.managed||r.reserved)return '';
  const previous=reviewByID(r.case?.id);
  if(previous&&previous.status==='closed')return '<small class="tmp-case-line">已收到项目回执，请重新盘点核对当前范围。</small>';
  if(compact){
    if(r.routing?.status==='blocked'||r.changedDuringScan||r.changedSinceScan||!tempUI.data.writable||reviewStopped())return '';
    return `<button class="tmp-link" data-project-start="${esc(r.id)}">发起项目复核</button>`;
  }
  const nearby=r.inferred?tempUI.data.reviews?.projects?.filter(p=>r.group===p.group).length:0;
  const status=r.case?.status==='project'?'仅登记，未派单':'尚未发起';
  const route=reviewRouteText(r);
  if(r.routing?.status==='blocked')return `<small class="tmp-review-warning">${esc(route)}</small>`;
  if(r.changedDuringScan||r.changedSinceScan)return '<small class="tmp-case-line">目录已变化，重新体检后再复核。</small>';
  return `<small class="tmp-case-line">${route?esc(route)+' · ':r.project?'':nearby?'同组 '+nearby+' 个项目，待确认 · ':'项目待确认 · '}${status} · 未授权清理</small>
    ${tempUI.data.writable&&!reviewStopped()?`<button class="tmp-link" data-project-start="${esc(r.id)}">发起项目复核</button>`:
      (detail?'<small>请在可操作的节点核实项目登记。</small>':'')}`;
}

const reviewStages={send:'待转发',waiting:'待回复',answered:'已回复待处理',finished:'已完成'};
function reviewStage(c){
  if(c.status!=='project')return 'finished';
  if(c.review.phase==='open')return c.review.forwarded?'waiting':'send';
  return c.review.phase==='claimed'?'waiting':'answered';
}
function reviewInbox(data){
  if(!data)return '<p class="empty">项目复核记录暂不可用。请刷新记录。</p>';
  const batch=tempUI.reviewBatch;
  const cases=reviewCases().map(c=>{
    const [right,reason,tone]=reviewRight(c);
    return {...c,right,reason,tone,tags:[reviewStage(c),c.review.phase,...(batch?.has(c.id)?['batch']:[]),...(c.overdue?['overdue']:[]),
      ...(c.status==='project'?['pending']:[]),...(right==='待单独授权'?['ready']:[]),...(right==='核验未通过'?['blocked']:[])],
      search:[c.path,c.owner,c.project,reviewName(c),c.review.workspace,reviewActor(c),c.id,c.resource].join(' ')};
  });
  const {page,pager,filters}=tempFiltered(cases,{...(batch?{batch:'本次新建'}:{}),...reviewStages,pending:'全部待办',overdue:'已到复查期',blocked:'核验未通过',ready:'待单独授权',...reviewLabels},'项目、Workspace、执行器或复核号');
  const card=(key,label)=>`<button data-project-filter="${key}" aria-pressed="${tempForm().risk===key}">${label}<strong>${cases.filter(c=>c.tags.includes(key)).length}</strong></button>`;
  return panel('项目复核','每张单对应一个复核范围。复制指令发给项目会话，再粘贴回复核对。',`
    <div class="tmp-metrics tmp-review-metrics">${Object.entries(reviewStages).map(([k,v])=>card(k,v)).join('')}</div>
    ${filters}
    <div class="tmp-strip"><span>${reviewPending()} 张待办 · ${reviewPending()?'空闲时每 30 秒刷新':'复核结论与清理权限分开核对'}</span>
      <button data-project-help>项目如何接入</button><button data-tmp-nav="report">去目录体检</button></div>
    <ul class="tmp-review-list">${page.map(c=>`<li>
      <div><strong>${esc(reviewName(c))}</strong> <span class="tmp-sub">${esc(c.review.workspace)}</span>
        <small>${esc(c.path)}</small><small>${esc(c.owner)} 跟进 · ${esc(c.id.slice(0,10))}</small></div>
      <div>${badge(reviewStages[reviewStage(c)],c.status==='closed'?'good':'blue')}<small>${esc(reviewLabels[c.review.phase])} · ${esc(reviewActor(c))}</small>
        <small>${c.status==='project'?'复查 '+stationTime(c.due):stationTime(c.changed)}</small></div>
      <div>${badge(c.right,c.tone||'warn')}<small>${esc(c.reason)}</small></div>
      <div class="tmp-review-tools">${handoffOpen(c)?handoffButtons(c):''}
        <button class="${handoffOpen(c)?'tmp-link':''}" data-project-case="${esc(c.id)}">查看复核单</button></div>
    </li>`).join('')||`<li class="empty">${cases.length?'没有符合条件的复核单，请调整筛选。':'暂无复核单。到目录体检选择目录，核对归属后发起项目复核。'}</li>`}</ul>${pager}`);
}

function reviewHelp(){
  tempDialog('项目如何接入',`<p>复核单保存在当前节点。项目工具主动查询，XDocker 不会给其他会话发送消息。</p>
    <h4>手动转发</h4><p>在待领取的复核单点「复制给执行器」，自行选择该项目的 Codex、Claude 或 AGY 会话。把完整回复带回同一张单，点「粘贴复核结果」核对范围后保存。不需要提供会话编号或凭据。人工转录不能授权清理。</p>
    <h4>接入项目工具</h4><p>节点维护者用 <code>xdocker-resource review-grant</code> 为主项目和执行器签发专用凭据。支持 Codex、Claude、AGY 和项目维护者。凭据仅保存在节点私有目录。</p>
    <p>项目工具用 <code>xdocker-resource review --client</code> 查询、领取和回复。收到单项授权后仍须复查、按项目流程处理并提交回执。详见仓库 <code>docs/guides/admin/project-review.md</code>。</p>
    <p>管理员可撤回未执行的单据，原路径消失或复核超时都不能替代回执。</p>`);
}

function reviewFile(r){
  const c=reviewCases().find(c=>c.status==='project'&&(c.path===r.path||r.path.startsWith(c.path+'/')));
  return c?'<button class="tmp-link" data-project-case="'+esc(c.id)+'">'+esc(c.review.label)+' · 查看复核单</button>':'';
}
function reviewProjects(rows){
  const projects=tempUI.data.reviews?.projects||[];
  const assigned=[...new Set(rows.map(r=>r.project).filter(Boolean))];
  const scopes=[...new Set(rows.filter(r=>r.group&&r.group!=='_none').map(r=>r.group))];
  const report=tempUI.data.directory;
  const hints=report?.report&&directoryLive(report,report.report)?report.report.items.filter(i=>i.hint&&rows.some(r=>r.id===i.item&&r.path===i.path)):[];
  const routes=rows.filter(r=>r.routing?.candidates?.length);
  const suggested=projects.filter(p=>assigned.length?assigned.includes(p.id):routes.length?routes.every(r=>r.routing.candidates.includes(p.id)):hints.length?hints.some(i=>i.hint.project===p.id):scopes.length===1&&p.group===scopes[0]);
  const rest=projects.filter(p=>!suggested.includes(p));
  const grouped=new Map();
  for(const p of rest){
    const key=p.workspace||'未分组';
    if(!grouped.has(key))grouped.set(key,[]);
    grouped.get(key).push(p);
  }
  const opts=(items)=>items.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}${p.role?' · '+esc(p.role):''} · ${esc(p.id)}</option>`).join('');
  const name=assigned.length?'登记匹配':hints.length||routes.length?'目录体检提供的线索，需核对':'同一 Workspace 的项目，需核对';
  const notice=suggested.length?`<small class="tmp-wide">${name} · ${suggested.map(p=>esc(p.workspace||'未分组')+' / '+esc(p.name)+(p.role?' · '+esc(p.role):'')+' ('+esc(p.id)+')').join('、')}</small>`:
    routes.length>1?'<small class="tmp-wide tmp-review-warning">这些目录没有共同的归属线索，请按实际项目拆分复核。</small>':'';
  return `${notice}<label class="tmp-wide">责任项目<select name="project" required>
    <option value="">请选择核实过的主项目</option>
    ${suggested.length?`<optgroup label="${name}">${opts(suggested)}</optgroup>`:''}
    ${[...grouped].sort(([a],[b])=>a.localeCompare(b)).map(([workspace,list])=>`<optgroup label="${esc(workspace)}">${opts(list)}</optgroup>`).join('')}
  </select></label>
  <small class="tmp-wide">归属不清时，请先<a target="_blank" rel="noopener" href="#projects/${suggested.length===1?'detail/'+esc(suggested[0].id)+'/source':'list'}">核对项目登记 ↗</a>，再返回这里确认。</small>`;
}
function reviewDraft(result,rows,ids,file){
  const ui=tempUI;
  const roots=result.items.filter(i=>!i.overlap);
  const names=new Map(rows.map(r=>[r.id,r]));
  const selected=roots.map(i=>names.get(i.id)||i);
  const summary=rows.filter(r=>roots.some(i=>r.path.startsWith((names.get(i.id)?.path||i.path)+'/')));
  const scope=selected[0];
  const changed=result.items.some(i=>i.changed);
  const members=[...selected,...summary];
  const denied=members.some(r=>r.projectReview||r.managed||r.reserved);
  const conflict=members.some(r=>r.routing?.status==='blocked')||new Set(members.filter(r=>r.routing?.status==='assigned').map(r=>r.project)).size>1;
  const error=changed?'原对象已变化，请重新盘点。':conflict?'所选范围涉及不同的登记项目或登记冲突，请核对归属后分开建单。':denied?'所选范围含已有复核单、托管或隔离内容，请调整选择。':
    !ui.data.writable||!result.token?'只读模式，无法建单。':!ui.data.reviews?.projects?.length?'没有可用的主项目登记，请先核实项目。':'';
  const line=r=>`<li>${esc(r.path)}<small>${stationSize(r.size)} · ${esc(tempKinds[r.kind]||'候选文件')}</small></li>`;
  const context=scope.workspace?`<small>${esc(scope.workspace)}${scope.inferred?' · 仅据目录推测，未确认项目':''}</small>`:'';
  ui.projectProposal={ids,revision:ui.data.report.revision,token:result.token,action:file?'file-review-open':'review-open'};
  tempDialog('发起项目复核',`<div class="tmp-review-scope">
    <strong>${roots.length===1?esc(scope.path):'所选 '+ids.length+' 项将归为 '+roots.length+' 张复核单'}</strong>
    ${roots.length===1?context:''}
    ${roots.length===1&&scope.routing?`<small>${esc(reviewRouteText(scope,true))}</small>`:''}
    <small>去重后占用 ${stationSize(result.size)} · 只发起复核，不移动文件</small>
    ${roots.length>1?`<details><summary>查看 ${roots.length} 个复核范围</summary><ul>${selected.map(line).join('')}</ul></details>`:''}
    ${summary.length?`<details><summary>内含 ${summary.length} 个子项，随上层一起复核</summary>
      <ul>${summary.map(line).join('')}</ul></details>`:''}
    </div>
    ${error?`<p class="station-alert" role="alert">${esc(error)}</p>`:`<form class="tmp-decision" id="tmp-project-open">
      ${reviewProjects(selected)}
      <small class="tmp-wide" id="tmp-project-access" role="status">Workspace 仅供参考。不同项目请分开建单。</small>
      <label>跟进人<input name="owner" required maxlength="64" pattern="[a-zA-Z0-9_一-龥.@+\\-]+" placeholder="负责人或团队标识"></label>
      <label>几天后复查<input name="days" type="number" min="1" max="365" required value="7"></label>
      <label class="tmp-wide">复核原因<input name="reason" required maxlength="180" minlength="2" value="请核实原任务、独有代码、运行引用和恢复需要"></label>
      <details class="tmp-wide" id="tmp-prompt-preview"><summary>预览只读复核指令</summary>
        <small>以下内容仅供预览。建单后会附上复核单号、版本和回复模板。</small>
        ${selected.length>1?`<label>预览范围<select id="tmp-draft-scope">
          ${selected.map((r,i)=>`<option value="${i}">${i+1}. ${esc(r.path)}</option>`).join('')}
        </select></label>`:''}
        <textarea id="tmp-draft-text" aria-label="复核指令预览" class="tmp-checklist" readonly rows="6"></textarea>
      </details>
      <label class="tmp-wide tmp-check-line"><input class="tmp-check" type="checkbox" name="confirmed" required>
        我已核实所选范围归属该项目，仅请求复核。</label>
      <small class="tmp-wide">建单后可复制只读指令，由你选择会话并转发。不会自动发消息或清理文件。请勿填写凭据和私密内容。</small>
      <button class="primary">建单并查看指令</button><button type="button" data-tmp="dismiss">取消</button>
    </form>`}`);
  if(!error)handoffDraftPreview($('tmp-project-open'),selected,members);
}
async function reviewStart(button,ids,file=false){
  const ui=tempUI,d=ui.data,view=tempView();
  if(!ids.length||ui.busy||!d.writable)return;
  const before=button.textContent;
  clearTimeout(ui.timer);
  ui.busy=true;ui.error='';button.disabled=true;button.textContent='正在核对…';
  try{
    const result=await api('resources/temporary',{action:file?'file-preview':'preview',revision:d.report.revision,ids});
    if(ui!==tempUI||current!=='temporary'||tempView()!==view||!button.isConnected||
      (button.closest('dialog')&&!$('tmp-dialog')?.open))return;
    reviewDraft(result,file?result.items:d.report.rows,ids,file);
  }catch(error){
    if(ui===tempUI)tempDialog('暂时无法建单',`<p class="station-alert" role="alert">${esc(error.message)}</p><button data-tmp="dismiss">返回</button>`);
  }finally{
    ui.busy=false;button.disabled=false;button.textContent=before;
    if(ui===tempUI&&(d.status.started||d.status.requested))renderTemporaryTimer(ui);
  }
}

function reviewCard(c){
  const r=c.review;
  const [right,reason,tone]=reviewRight(c);
  const facts=[['责任项目',reviewName(c)+' · '+c.project],['跟进人',c.owner],
    ['领取与回复',reviewActor(c)],['复查时间',stationTime(c.due)],['复核编号',c.id]];
  const can=tempUI.data.writable&&!reviewStopped()&&c.status==='project';
  const action=(op,title,primary=false)=>`<button data-project-op="${op}" data-id="${esc(c.id)}" class="${primary?'primary':''}">${title}</button>`;
  const selected=r.items.filter(i=>r.targets?.includes(i.id));
  const details=selected.map(i=>{
    const check=r.checks?.find(x=>x.id===i.id);
    const approve=can&&!r.stale&&['partial','all'].includes(r.phase)&&!r.manual&&check&&!check.reasons.length&&!c.overdue;
    return `<li><strong>${esc(i.path)}</strong><small>盘点估算 ${stationSize(i.size)} · ${esc(i.resource||i.id)}</small>
      ${check?.reasons.length?`<small class="tmp-review-warning">${check.reasons.map(esc).join(' · ')}</small>`:''}
      ${r.target===i.id?`<small>原单项授权范围 · ${stationTime(r.expires)} 截止</small>`:''}
      ${approve?`<button class="primary" data-project-allow="${esc(i.id)}" data-id="${esc(c.id)}">核对单项授权</button>`:''}</li>`;
  }).join('');
  const answer=r.verdict?`<h4>${esc(reviewActors[r.executor]||'项目结论')} · ${reviewLabels[r.verdict]}${r.manual?'（人工转录）':''}</h4>
    ${r.notes?tempDL([['必须保留',r.notes.retained],['待核实风险',r.notes.risks]]):''}
    ${tempDL(Object.entries(reviewEvidence).map(([k,n])=>[n,r.evidence[k]]))}
    ${r.verdict==='partial'?'<p>父目录和其他内容继续保留。每次只能核准一个子项。</p>':''}
    ${details?`<ul>${details}</ul>`:''}`:'';
  const done=r.phase==='done'?tempDL([['工具回执',r.receipt],['处理时间',stationTime(r.completed)]]):'';
  const handoff=handoffOpen(c)?handoffPanel(c):'';
  const log=`<ul>${[...r.events].reverse().map(e=>`<li>${esc(e.actor)} · ${esc(e.text)}<small>${stationTime(e.at)}</small></li>`).join('')}</ul>`;
  const ops=can?`<div class="tmp-actions">
    ${!['open','prepared'].includes(r.phase)&&!c.overdue?action('reopen','退回待领取'):''}
    ${r.phase!=='prepared'||r.expired?action('withdraw','撤回并保留'):''}
  </div>`:'';
  tempDialog('项目复核单',`<div class="tmp-review-scope">
    <strong>${esc(reviewName(c))} · ${stationSize(c.size)}</strong> ${badge(r.label,'blue')}
    <small>${esc(c.path)}</small>
    ${handoff?'':`${badge(right,tone||'warn')}<small>${esc(reason)}</small>`}</div>
    ${handoff}${answer}${done}
    <details class="tmp-help"><summary>复核信息与处理记录（${r.events.length}）</summary>
      ${tempDL([...facts,['复核原因',c.reason]])}${log}</details>${ops}`);
}
function reviewRelay(c){
  const r=c.review;
  const children=r.items.slice(1);
  tempDialog('录入人工回复',`<strong>${esc(reviewName(c))}</strong><small>${esc(c.path)}</small>
    <p>只记录从项目负责人收到的反馈，不能替代工具身份核验。请勿填写凭据或私密内容。</p>
    <form class="tmp-decision" id="tmp-project-relay" data-id="${esc(c.id)}">
      ${stationSelect('executor','反馈来源',{'':'选择来源',...reviewActors},'')}
      ${stationSelect('verdict','结论',{keep:'建议保留',...(children.length?{partial:'建议部分回收'}:{}),all:'建议整体回收'},'keep')}
      <div id="tmp-project-children" class="tmp-wide" hidden>仅选择建议回收的子项，最多 20 项
        ${children.map(i=>`<label class="tmp-check-line"><input class="tmp-check" type="checkbox" name="targets" value="${esc(i.id)}">${esc(i.path.slice(c.path.length+1))}</label>`).join('')}</div>
      ${Object.entries(reviewEvidence).map(([k,n])=>`<label class="tmp-wide">${n}<input name="${k}" maxlength="180" minlength="2" required></label>`).join('')}
      <button class="primary">保存人工回复</button><button type="button" data-project-case="${esc(c.id)}">返回</button>
    </form>`);
  $('tmp-project-relay').elements.executor.required=true;
}

const reviewRequest=(c,operation,data={})=>({action:'review-action',id:c.id,version:c.version,operation,data});
document.addEventListener('click',async e=>{
  const b=e.target.closest('.tmp button');
  if(!b||b.disabled)return;
  const d=b.dataset,ui=tempUI;
  if(d.projectFilter){
    const f=tempForm();
    Object.assign(f,{risk:f.risk===d.projectFilter?'':d.projectFilter,page:1,draft:null});
    renderTemporary(true);document.querySelector('[data-project-filter="'+d.projectFilter+'"]')?.focus();return;
  }
  if(d.projectHelp!==undefined)return reviewHelp();
  if(d.projectCase)return reviewCard(reviewByID(d.projectCase));
  if(d.projectStart){
    const file=d.projectStart==='files';
    const ids=file?[...ui.files]:d.projectStart==='batch'?[...ui.selection]:[d.projectStart];
    return reviewStart(b,ids,file);
  }
  if(!d.projectOp&&!d.projectAllow)return;
  const c=reviewByID(d.id),op=d.projectOp;
  if(op==='forwarded'&&handoffOpen(c)&&!c.review.forwarded)return tempSubmit(ui,reviewRequest(c,op));
  if(op==='relay')return reviewRelay(c);
  if(d.projectAllow){
    const target=c.review.items.find(i=>String(i.id)===d.projectAllow);
    return tempConfirm('单独授权项目工具',tempDL([['责任项目',reviewName(c)],['指定工具',reviewActor(c)],['唯一范围',target.path],
      ['对象编号',target.id],['限制','最多 5 分钟。执行前必须实时复查，处理后须回报。']])+
      '<p>仅授权原领取工具处理这一项，可能永久移除该项。XDocker 不执行删除，其他路径继续保留。</p>',
      '确认仅授权这一项',reviewRequest(c,'authorize',{target:target.id,confirm:true,revision:ui.data.report.revision}));
  }
  const withdraw=op==='withdraw';
  return tempConfirm(withdraw?'撤回并保留':'退回待领取',tempDL([['责任项目',reviewName(c)],['范围',c.path],
    ['处理结果',withdraw?'终止跟进，文件继续保留。已处理但缺回执时须另行核实。':'原回复与授权失效，请项目重新领取。']]),
    withdraw?'确认撤回':'确认退回',reviewRequest(c,op));
});
document.addEventListener('change',e=>{
  const input=e.target,form=input.form;
  if(form?.id==='tmp-project-open'&&input.name==='project'){
    const p=tempUI.data.reviews.projects.find(x=>x.id===input.value);
    form.elements.confirmed.checked=false;
    $('tmp-project-access').textContent=!p?'请选择已核实的主项目。':p.executors.length?
      '可手动转发，或由已接入的 '+p.executors.map(k=>reviewActors[k]).join('、')+' 工具主动领取。':
      '可直接复制给项目会话，手动转发无需复核凭据。';
  }
  if(form?.id==='tmp-project-relay'&&input.name==='verdict')$('tmp-project-children').hidden=input.value!=='partial';
});
document.addEventListener('submit',e=>{
  const form=e.target,ui=tempUI;
  if(!['tmp-project-open','tmp-project-relay'].includes(form.id))return;
  e.preventDefault();
  if(ui.busy||!ui.data?.writable)return;
  const formData=new FormData(form),data=Object.fromEntries(formData);
  if(form.id==='tmp-project-open'){
    const request={...ui.projectProposal,...data,confirmed:form.elements.confirmed.checked,days:Number(data.days)};
    return tempSubmit(ui,request);
  }
  const c=reviewByID(form.dataset.id);
  const evidence=Object.fromEntries(Object.keys(reviewEvidence).map(k=>[k,data[k]]));
  const targets=data.verdict==='partial'?formData.getAll('targets'):[];
  return tempSubmit(ui,reviewRequest(c,'relay',{executor:data.executor,verdict:data.verdict,evidence,targets}));
});
