'use strict';
const tempTabs={report:'目录体检','project-review':'项目复核',trash:'回收站'};
const tempSubgroups=[
  {issues:'按规范查看',overview:'按 Workspace 查看'},
  {changes:'存量与新增',tracking:'文件追踪',records:'盘点记录'},
  {leases:'资源登记',versions:'制品与版本'},
  {standards:'规范与范围',policy:'回收策略'}
];
const tempPresets={jobs:'临时工作目录',trees:'Git 工作树',artifacts:'构建与测试产物'};
const tempKinds={job:'任务目录',copy:'源码副本',tree:'Git 工作树',dependency:'依赖与缓存',artifact:'构建与测试产物',release:'发布目录'};
const tempSections={jobs:['job','copy','dependency'],trees:['tree'],artifacts:['artifact','release'],report:Object.keys(tempKinds)};
const tempDefaults=()=>({page:1,size:20,q:'',group:'',project:'',range:'',kind:'',risk:'',routing:'',sort:'size',period:'',scope:'all',parent:''});
let tempUI;
function resetTemporary(){
  clearTimeout(tempUI?.timer);clearTimeout(tempUI?.directoryTimer);
  clearTimeout(tempUI?.scanTimer);
  tempUI={forms:{},selection:new Set(),files:new Set(),message:'',error:'',busy:false};
}
resetTemporary();
const tempCoverageView=()=>current==='workstation'&&moduleViews.workstation==='coverage';
const tempVisible=()=>current==='temporary'||tempCoverageView();
const tempView=()=>tempCoverageView()?'coverage':moduleViews.temporary;
const tempFormKey=()=>tempView()==='report'&&stationLinkedJob()?'task-'+stationLinkedJob():tempView();
const tempForm=()=>(tempUI.forms[tempFormKey()]??=tempDefaults());
function tempFrame(view,body){
  if(view==='coverage')return stationFrame(view,body);
  const main=view==='reviews'?'trash':Object.hasOwn(tempTabs,view)?view:'report';
  const group=tempSubgroups.find(items=>Object.hasOwn(items,view));
  const links=group?Object.entries(group).map(([key,label])=>`<a href="#temporary/${key}" ${key===view?'aria-current="page"':''}>${label}</a>`).join(''):'';
  const back=main!==view?`<nav class="ws-settings" aria-label="返回与切换"><a href="#temporary/${main}">← ${tempTabs[main]}</a>${links}</nav>`:'';
  const tabs=Object.entries(tempTabs).map(([key,label])=>({key,label,count:key==='project-review'&&reviewPending()?reviewPending():undefined}));
  return verticalTabs('temporary','目录体检与清理',tabs,main,back+body);
}
const tempCount=rows=>rows.reduce((total,row)=>total+row.size,0);
const tempStatus=row=>row.eligible?badge('可申请隔离','good'):row.status==='hold'?badge('保留','warn'):badge('待复核','blue');
function tempSummary(rows){
  const roots=rows.filter(r=>!r.parent);
  const groups=new Map();
  for(const r of roots){
    const group=groups.get(r.group)||{name:r.workspace,size:0,count:0,hold:0};
    group.size+=r.size;group.count++;group.hold+=Number(r.status==='hold');
    groups.set(r.group,group);
  }
  const list=[...groups].sort((a,b)=>b[1].size-a[1].size);
  return panel('按 Workspace 查看','占用仅计最外层目录，含仍在使用和未登记的资源。',`
    <div class="tmp-strip"><a href="#temporary/leases">核对资源登记</a><a href="#temporary/versions">查看制品与版本</a></div>
    <div class="station-stats">
      <div>已测占用<strong>${stationSize(tempCount(roots))}</strong><small>${roots.length} 个最外层目录</small></div>
      <div>已识别资源<strong>${rows.length} 项</strong><small>其中 ${rows.length-roots.length} 个嵌套子项</small></div>
      <div>有使用引用<strong>${rows.filter(r=>tempPhase(r)==='active').length} 项</strong><small>在目录详情中核对引用者</small></div>
    </div>
      <ul class="station-slots">${list.map(([id,g])=>`<li>
        <strong>${esc(g.name)}<small>${g.count} 个目录 · 保留 ${g.hold} 个</small></strong>
        <span>${stationSize(g.size)}</span>
        <button data-tmp-group="${esc(id)}">查看资源</button>
      </li>`).join('')||'<li>没有发现匹配的目录</li>'}</ul>`);
}
// A directory can have several findings. Attach them only to the same inventory id AND path.
// Unmatched findings have no inventory authority and never receive a checkbox or an action id.
function tempInspection(rows,report){
  const found=new Map(),extra=new Map();
  for(const row of rows)found.set(row.id,{...row,checks:[]});
  for(const i of report?.items||[]){
    const record=i.item&&found.get(i.item);
    if(record&&record.path===i.path){record.checks.push(i);continue;}
    if(!directoryPending(i))continue;
    if(!extra.has(i.path))extra.set(i.path,{path:i.path,kind:'location',decision:'unknown',risks:[],checks:[],workspace:'仅检查位置'});
    extra.get(i.path).checks.push(i);
  }
  return [...found.values(),...extra.values()];
}
function tempMeasured(rows){
  // Use ancestors present in this subset, even when an intermediate child is filtered out.
  const paths=new Map(rows.filter(r=>Number.isFinite(r.size)).map(r=>[r.path,r.size]));
  let size=0;
  for(const [path,bytes] of paths){
    let parent=path;
    while(parent.lastIndexOf('/')>0){
      parent=parent.slice(0,parent.lastIndexOf('/'));
      if(paths.has(parent))break;
    }
    if(!paths.has(parent)||path===parent)size+=bytes;
  }
  return paths.size?stationSize(size):rows.length?'未计量':'0 B';
}
function tempMetrics(rows,risk){
  const byPhase=key=>rows.filter(r=>tempPhase(r)===key);
  const metric=key=>{
    const items=byPhase(key);
    return `<button data-tmp-phase="${key}" aria-pressed="${risk===key}"><span>${tempDecisions[key]}</span>
      <strong>${items.length}</strong><small>${tempMeasured(items)}</small></button>`;
  };
  const more=['waiting','unknown'].map(k=>`<button data-tmp-phase="${k}" aria-pressed="${risk===k}" class="tmp-link">${tempDecisions[k]} ${byPhase(k).length}</button>`);
  return `<div class="tmp-metrics tmp-inspect-metrics">${['ready','review','active','protected'].map(metric).join('')}</div>
    <div class="tmp-inspect-extra">${more.join('')}<span>组内已去重，各组占用可能重叠。</span>
      <button data-tmp="guide" class="tmp-link">如何清理</button></div>`;
}
const tempRangeLabels={'':'全部目录',issues:'全部问题',new:'本次新增问题',baseline:'历史存量'};
function tempProjects(r){
  // Suggestions help people find a folder. They never change its registered owner.
  return [...new Set([r.project,...(r.routing?.candidates||[]),...r.checks.map(i=>i.hint?.project)].filter(Boolean))];
}
function tempRows(rows,view,report){
  const f=tempForm(),query=f.q.toLowerCase().trim(),job=stationLinkedJob();
  const all=tempInspection(rows,report).filter(r=>!job||r.job?.id===job);
  const kinds=view==='report'?[...tempSections.report,'location']:tempSections[view];
  const data=all.filter(r=>kinds.includes(r.kind)&&(!f.group||r.group===f.group)&&
    (!f.routing||r.routing?.status===f.routing)&&(!f.project||tempProjects(r).includes(f.project))&&
    (!f.kind||r.kind===f.kind)&&tempMatches(r.origin,f.period)&&
    (!f.range||f.range==='issues'&&r.checks.some(directoryPending)||f.range==='new'&&r.checks.some(i=>i.change==='new')||
      f.range==='baseline'&&r.origin==='baseline')&&
    (!query||[r.path,r.name,r.project,r.workspace,r.projectReview,reviewByID(r.projectReview)?.project,r.job?.id,r.git?.branch,
      r.lease?.resource,...(r.holders||[]),...(r.risks||[]),...reviewCandidateNames(r),
      ...r.checks.map(i=>[i.hint?.name,i.name,directoryLabels[i.rule]?.[0]].join(' '))].join(' ').toLowerCase().includes(query)));
  const filtered=data.filter(r=>!f.risk||tempPhase(r)===f.risk)
    .sort((a,b)=>(b[f.sort]??-1)-(a[f.sort]??-1)||a.path.localeCompare(b.path));
  const pages=Math.max(1,Math.ceil(filtered.length/f.size));
  f.page=Math.min(pages,f.page);
  const page=filtered.slice((f.page-1)*f.size,f.page*f.size),sel=tempUI.selection;
  const usable=page.filter(r=>!!r.id),full=usable.length>0&&usable.every(r=>sel.has(r.id));
  const groups=Object.fromEntries(all.filter(r=>r.group).map(r=>[r.group,r.workspace]));
  const names=new Map((tempUI.data.reviews?.projects||[]).map(p=>[p.id,p.name]));
  const projects=Object.fromEntries(all.flatMap(tempProjects).map(id=>[id,names.get(id)||id]));
  const opts=(name,label,items)=>stationSelect(name,label,items,(f.draft||f)[name]);
  const kindsByID={...tempKinds,location:'仅检查位置'};
  const filters=`<form id="tmp-filter" class="station-form tmp-cleanup-filters">
    <label>查找<input type="search" name="q" placeholder="目录、项目或任务号" value="${esc((f.draft||f).q)}"></label>
    ${opts('group','Workspace',{'':'全部分组',...groups})}
    ${opts('project','项目（含线索）',{'':'全部项目',...projects})}
    ${opts('kind','资源类型',{'':'全部类型',...Object.fromEntries(kinds.map(k=>[k,kindsByID[k]]))})}
    ${opts('routing','项目归属',{'':'全部归属',...reviewRouteLabels})}
    ${opts('risk','处理建议',{'':'全部建议',...tempDecisions})}
    ${opts('period','发现来源',tempPeriodOptions)}
    ${opts('sort','排序',{size:'占用最大优先',modified:'最近修改优先',firstSeen:'最近发现优先'})}
    <div class="tmp-actions"><button class="primary">查询</button><button type="button" data-tmp="clear">重置</button></div>
  </form>`;
  const range=report?Object.entries(tempRangeLabels).map(([key,label])=>
    `<button data-tmp-range="${key}" aria-pressed="${key===f.range}">${label}</button>`).join(''):'';
  const selected=[f.q,groups[f.group],projects[f.project],reviewRouteLabels[f.routing],tempDecisions[f.risk],
    f.period&&tempPeriodOptions[f.period],kindsByID[f.kind],f.sort==='modified'?'最近修改优先':f.sort==='firstSeen'?'最近发现优先':''].filter(Boolean);
  const controls=`<div class="tmp-range">${range}</div>
    <button class="tmp-filter-toggle" data-tmp="filters" aria-controls="tmp-filter" aria-expanded="${!!tempUI.cleanupFilters}">
      <span>筛选与排序 · ${filtered.length} 项</span><span>${tempUI.cleanupFilters?'收起':'展开'}</span>
      ${selected.length||f.draft?`<small>${esc(selected.join(' · '))}${f.draft?' （有未应用的筛选）':''}</small>`:''}</button>`;
  const list=page.map(r=>tempInspectionRow(r,sel,projects)).join('');
  const empty=job&&!all.length?'本次盘点没有匹配的目录。任务可能已结束或尚未登记。':
    f.risk==='ready'?tempEligibility(tempUI.data.report):'没有符合条件的目录，请调整筛选。';
  const links=job?`<div class="tmp-inspect-links"><a href="#workstation/queue/${esc(job)}">← 返回来源任务</a>
    <button class="tmp-link" data-tmp-job="${esc(job)}">核对资源登记</button><a href="#temporary/report">全部目录</a></div>`:
    `<div class="tmp-inspect-links"><a href="#temporary/issues">按规范查看</a><a href="#temporary/changes">体检历史</a></div>`;
  const title=job?'任务关联目录':tempPresets[view]||'目录体检';
  const subtitle=job?esc(job):tempPresets[view]?'已按旧链接限定资源类型。':
    `${data.length} 项 · 已测占用 ${tempMeasured(data)}，含保留内容。${!data.some(r=>tempPhase(r)==='ready')?'暂无可隔离目录。':''}`;
  return panel(title,subtitle,tempMetrics(data,f.risk)+controls+filters+
    `<div class="tmp-strip tmp-select"><label><input type="checkbox" class="tmp-check" id="tmp-all" ${full?'checked':''} ${!usable.length?'disabled':''}> 本页全选</label>
      <span>${sel.size?sel.size+' 项已选（含其他页与分区）':'可跨页选择，最多 100 项'}</span>
      ${sel.size?`<button data-tmp="unselect">清空</button>
        ${tempUI.data.writable&&!reviewStopped()?`<button data-project-start="batch" ${tempUI.busy?'disabled':''}>发起项目复核</button>`:''}
        <button class="primary" data-tmp="preview" ${tempUI.busy?'disabled':''}>回收预览</button>`:''}</div>
      <ul class="tmp-list tmp-inspection">${list||`<li class="empty">${empty}</li>`}</ul>`+tempPager(f,pages,filtered.length),links);
}
function tempInspectionRow(r,sel,projects){
  const checks=r.checks.filter(directoryPending),issue=checks[0],phase=tempPhase(r);
  const title=issue?directoryLabels[issue.rule][0]:tempKinds[r.kind]||'目录';
  const suggested=tempProjects(r).map(id=>projects[id]||id).join('、');
  const owner=projects[r.project]||r.project||(suggested?suggested+'（待确认）':r.workspace);
  const info=[owner,issue?.change==='new'?'本次新增问题':'',tempPeriods[r.origin],r.parent?'占用计入上层':''].filter(Boolean);
  const reason=r.holders?.[0]||r.risks[0]||r.step||issue&&directoryLabels[issue.rule][1]||'需核对现场';
  const detail=phase==='active'?'查看引用':phase==='protected'?'查看保留原因':'详情';
  const action=!r.id?'':phase==='ready'&&r.eligible?`<button data-tmp-single="${esc(r.id)}" class="tmp-link">隔离预览</button>`:
    (phase==='active'||phase==='waiting')&&!r.projectReview?'':reviewRow(r,false,true);
  return `<li>
    ${r.id?`<input type="checkbox" class="tmp-check" data-tmp-item="${esc(r.id)}" aria-label="选择 ${esc(r.path)}" ${sel.has(r.id)?'checked':''}>`:'<span></span>'}
    <div><strong>${esc(title)}</strong><small>${esc(r.path)}</small><small>${esc(info.join(' · '))}</small></div>
    <div><strong>${r.id?stationSize(r.size):'未计量'}</strong><small>${r.modified?stationTime(r.modified):'仅检查位置'}</small></div>
    <div>${tempBadge(r)}<small>${esc(reason)}</small></div>
    <div class="tmp-row-actions">
      ${r.id?`${action}<button data-tmp-detail="${esc(r.id)}">${detail}</button>`:''}
      ${checks.map(i=>`<button class="tmp-link" data-dir-item="${esc(i.key)}">${checks.length>1?esc(directoryLabels[i.rule][0]):'查看依据'}</button>`).join('')}
    </div></li>`;
}
function tempPager(f,pages,count){
  return `<div class="ws-pager"><span role="status">共 ${count} 项 · 第 ${f.page} / ${pages} 页</span><div>
    <select id="tmp-size" aria-label="每页条数">${[20,50,100].map(size=>`<option value="${size}" ${size===f.size?'selected':''}>${size} 条 / 页</option>`).join('')}</select>
    ${[['首页',1],['上一页',f.page-1],['下一页',f.page+1],['末页',pages]].map(([title,n])=>
       `<button data-tmp-page="${n}" ${n===f.page||n<1||n>pages?'disabled':''}>${title}</button>`).join('')}</div></div>`;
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
    [r.path,r.origin,r.version,r.project,r.source,r.tool,r.resource,r.job].join(' ').toLowerCase().includes(query));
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
        <small>${r.removed?(r.kind==='artifact'?'已确认回收':'原路径已不存在'):r.version?(r.roles.map(k=>versionLabels[k]).join(' · ')||'已移交'):'当前使用 '+r.active+' 个任务 · 待核实 '+r.uncertain+' 个'}</small>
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
  if(r.origin)pairs.push(['原始位置',r.origin],['版本引用',r.roles.map(k=>versionLabels[k]).join(' · ')||'无登记引用']);
  tempDialog('登记详情',`<dl>${pairs.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
    <div class="tmp-actions">${tempJobLink(r.job)}
      ${r.kind==='artifact'?`<button data-tmp-versions="${esc(r.resource)}">查看制品与版本</button>`:''}</div>
    <h4>尚未归还引用的任务</h4><ul>${entries.map(x=>`<li>${esc(x.project)} · ${esc(x.source)} · ${leaseStates[x.outcome]}<small>${esc(x.job)}</small></li>`).join('')||'<li>暂无登记中的使用者，仍需核对外部引用。</li>'}</ul>`);
}
const versionLabels={current:'当前运行',previous:'上一回退',protected:'受保护',removed:'已确认回收',unbound:'仅版本登记',delivered:'已移交'};
const caseLabels={retain:'人工保留',project:'待项目复核',queued:'排队中',working:'核验中',isolated:'已隔离',
  blocked:'核验受阻',uncertain:'结果待核实',closed:'原路径已消失',removed:'已确认移除',policy:'策略变更',isolate:'申请隔离'};
const tempCategories={scratch:'临时文件',media:'截图与录像',report:'测试报告'};
const tempDL=pairs=>' <dl>'+pairs.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v??'—')}</dd>`).join('')+'</dl>';
function tempFiltered(rows,choices,placeholder){
  const f=tempForm(),draft=f.draft||f,q=f.q.toLowerCase().trim();
  const all=rows.filter(r=>(!f.risk||r.tags.includes(f.risk))&&r.search.toLowerCase().includes(q));
  const pages=Math.max(1,Math.ceil(all.length/f.size));
  f.page=Math.min(f.page,pages);
  return {page:all.slice((f.page-1)*f.size,f.page*f.size),pager:tempPager(f,pages,all.length),
    filters:`<form id="tmp-filter" class="station-form"><label>查找<input type="search" name="q" placeholder="${esc(placeholder)}" value="${esc(draft.q)}"></label>
     ${stationSelect('risk','状态',{'':'全部状态',...choices},draft.risk)}
     <div class="tmp-actions"><button class="primary">查询</button><button type="button" data-tmp="clear">重置</button></div></form>`};
}
function tempVersions(lifecycle){
  if(!lifecycle?.clients?.length)return panel('制品与版本','项目在执行节点授权后，可以在这里核对当前版本、回退版本和制品来源。',
    '<p class="empty">暂无组件登记。请先核实节点接入和资源登记状态。</p>');
  const items=[],clients=lifecycle.clients;
  for(const c of clients){
    const records=lifecycle.deliveries.filter(r=>r.client===c.id);
    const refs=c.references;
    const names=new Set([refs.current,refs.previous,...refs.protected].filter(Boolean));
    const versions=[...names].map(n=>[n,records.find(r=>!r.removed&&r.version===n)]);
    versions.push(...records.filter(r=>r.removed||!names.has(r.version)).map(r=>[r.version,r]));
    if(!versions.length)versions.push(['',null]);
    for(const [name,item] of versions){
      const roles=item?.removed?[]:[refs.current===name?'current':'',refs.previous===name?'previous':'',refs.protected.includes(name)?'protected':''].filter(Boolean);
      const tags=[...roles,item?.removed?'removed':item?'delivered':'unbound'];
      const path=name?c.root+'/'+name:c.root;
      const search=[c.project,c.instance,c.component,path,item?.origin,item?.owner,item?.resource,item?.tool,item?.derived_from,item?.revision].join(' ');
      items.push({c,item,path,name,roles,tags,search,index:items.length});
    }
  }
  tempUI.versions=items;
  const {page,pager,filters}=tempFiltered(items,versionLabels,'项目、版本、任务号或资源编号');
  const failed=clients.filter(c=>c.issue);
  const alerts=failed.map(c=>`<p class="station-alert" role="alert">${esc(c.project)} · ${esc(c.component)}　${esc(c.issue)}</p>`).join('');
  return panel('制品与版本','按组件核对当前、回退和保护引用。显示全部在用登记以及最近 500 条移交中的已回收项。',alerts+filters+`
    <div class="tmp-strip"><strong>${clients.length} 个组件</strong><span>${items.filter(v=>v.roles.length).length} 个版本有保护引用</span><button data-tmp="events">交付记录</button></div>
    <ul class="station-slots tmp-versions">${page.map(v=>`<li>
      <strong>${esc(v.c.project)} · ${esc(v.c.component)}<small>${esc(v.c.instance)} · ${esc(v.name||'尚未报告版本')}</small>
      <small>${v.item?esc(v.item.resource):'未关联制品编号'}</small></strong>
      <div>${v.roles.length?v.roles.map(k=>badge(versionLabels[k],k==='current'?'good':'blue')).join(' '):badge(versionLabels[v.tags.at(-1)],v.item?.removed?'good':'warn')}
      <small>${v.item?.removed?'回收 '+stationTime(v.item.removed):'引用报告 '+stationTime(v.c.reported)}</small></div>
      <button data-tmp-version="${v.index}">详情</button></li>`).join('')||'<li class="empty">没有匹配的版本。</li>'}</ul>${pager}`);
}
function tempVersionDetails(v){
  const {c,item:r}=v;
  const pairs=[['项目',c.project+' · '+c.instance+' · '+c.component],['版本目录',v.path],
    ['引用',v.roles.map(k=>versionLabels[k]).join(' · ')||'无登记引用'],['引用报告',stationTime(c.reported)],
    ['读取方式',({core:'PowerX Core 版本文件',framework:'Framework 版本及执行回执'})[c.adapter]||'项目工具上报'],
    ['登记修订号',c.generation]];
  if(r)pairs.push(['制品编号',r.resource],[r.derived_from?'来源工作目录':'原构建目录',r.origin],['来源资源',r.derived_from||'沿用原编号'],
    ['构建任务',r.owner],['工具编号',r.tool],['源码版本',r.revision],['移交记录',stationTime(r.transferred)],
    ['回收确认',r.removed?stationTime(r.removed):'未收到回收确认']);
  tempDialog('制品详情',tempDL(pairs)+(r?'':'<p>仅保留版本关系，暂无唯一匹配的制品回执。</p>')+
     '<p>即使没有登记引用，也需由项目核对实际使用情况和回退需要。</p>'+tempJobLink(r?.owner));
}
function tempEvents(){
  const events=tempUI.data.leases.lifecycle.events;
  const labels={sync:'核对项目版本',references:'更新引用',transfer:'移交制品',removed:'确认回收','core-reconcile':'核实历史回收','core-references':'核对 Core 版本'};
  tempDialog('最近 100 条交付记录',`<ul>${events.map(r=>`<li><strong>${esc(r.project)} · ${esc(r.component)} · ${esc(labels[r.action]||r.action)}</strong>
    <small>${stationTime(r.at)} · 修订 ${esc(r.generation)} · ${esc(r.request_id)}</small>
    <small>${esc(r.resource_id||r.evidence?.linked?.join(' · ')||'')}</small>
    ${r.evidence?.cleanup?`<small>更新归档 ${esc(r.evidence.update)}<br>回收归档 ${esc(r.evidence.cleanup)}</small>`:''}</li>`).join('')||'<li>暂无事件</li>'}</ul>`);
}
function tempCases(reviews){
  if(!reviews)return '<p class="empty">记录暂不可用，请刷新。</p>';
  const trash=tempView()==='trash';
  const cases=reviews.cases.filter(c=>!trash||['isolated','queued','working','uncertain'].includes(c.status)).map(r=>({...r,search:[r.path,r.project,r.resource,r.owner,r.reason,r.id].join(' '),
    tags:[r.status,...(r.overdue?['overdue']:[])]}));
  const {policy:_,isolate:__,...labels}=caseLabels;
  const {page,pager,filters}=tempFiltered(cases,trash?{isolated:'已隔离',queued:'排队中',working:'核验中',uncertain:'结果待核实'}:{overdue:'已到复查时间',...labels},'项目、目录、负责人或编号');
  return panel(trash?'回收站':'处理记录',trash?'这里显示隔离、排队和结果待核实的项目。已隔离的目录可申请恢复，保护期结束后可申请永久移除。':'保留全部待处理记录和最近 200 条记录中的已结束项。项目单据可查看领取、结论和核验记录。',filters+`
    <div class="tmp-strip"><strong>需复查 ${cases.filter(c=>c.overdue).length} 项</strong>
      <span>隔离中 ${cases.filter(c=>c.status==='isolated').length} 项 · 隔离不释放空间</span>${trash?'<a href="#temporary/reviews">处理记录</a>':''}<button data-tmp="log">操作记录</button></div>
    <ul class="station-slots">${page.map(c=>`<li>
      <strong>${esc(c.project||'待核实项目')} · ${esc(c.owner)}<small>${esc(c.path)}</small><small>${esc(c.reason)}</small></strong>
      <div>${badge(c.review?.label||caseLabels[c.status],['blocked','uncertain'].includes(c.status)||c.overdue?'warn':'blue')}
        <small>${c.due?(c.status==='isolated'?'最早移除 ':'复查 ')+stationTime(c.due):stationTime(c.changed)}</small>
        <small>${esc(c.detail)}</small></div>
      <button data-tmp-review="${esc(c.id)}">查看处理</button></li>`).join('')||'<li class="empty">暂无匹配记录。可在目录体检中多选后预览。</li>'}</ul>${pager}`);
}
function tempLog(){
  const rows=tempUI.data.reviews.logs;
  tempDialog('最近 200 条操作记录',`<ul>${rows.map(r=>`<li><strong>${esc(caseLabels[r.status]||r.status)} · ${esc(r.owner)}</strong>
    <small>${stationTime(r.at)} · ${r.mode==='auto'?'自动':'人工'} · ${esc(r.case_id||'策略')}</small>
    <small>${esc(r.detail)}</small></li>`).join('')||'<li>暂无记录</li>'}</ul>`);
}
const opLabels={cancel:'取消申请',restore:'恢复原位置',purge:'永久移除隔离内容',close:'核实原路径已消失'};
function tempCaseDialog(c){
  if(c.review)return reviewCard(c);
  const fields=[['复核编号',c.id],['原路径',c.path],['项目',c.project||'待核实'],['资源编号',c.resource],['占用估算',stationSize(c.size)],
    ['负责人',c.owner],['处理原因',c.reason],['处理方式',c.mode==='auto'?'自动':'人工'],['最近状态',caseLabels[c.status]+' · '+c.detail],
    ['更新时间',stationTime(c.changed)],['复查或到期',stationTime(c.due)]];
  if(c.isolated)fields.push(['隔离路径',c.isolated]);
  const ops=c.status==='isolated'?['restore',...(c.due&&c.due<=Date.now()/1000?['purge']:[])]:c.status==='queued'?['cancel']:
    ['project','retain','blocked'].includes(c.status)?['close']:[];
  const foot=tempUI.data.writable?`<div class="tmp-actions">${ops.map(k=>`<button data-case-op="${k}" data-id="${esc(c.id)}">${opLabels[k]}</button>`).join('')}</div>`:'';
  const record=['project','retain','blocked'].includes(c.status)?`<details class="tmp-help"><summary>项目复核清单</summary>
    <p>把下面的内容交给项目负责人核对。此处不会发送通知，也不会移动文件。</p>
    <textarea class="tmp-checklist" aria-label="项目复核清单" readonly rows="9">${esc(tempHandoff(c))}</textarea>
    <button data-tmp="select-checklist">全选清单</button></details>`:'';
  tempDialog('处理详情',tempDL(fields)+record+foot);
}
const policyFields={failedHours:['失败任务保留小时',24],mediaDays:['截图录像保留天数',3],reportDays:['报告保留天数',7],
  artifactDays:['构建产物复查天数',7],releases:['近期发布保留数',5],backupDays:['验收后归档天数',14],
  partialHours:['未完成文件复查小时',24],isolationHours:['隔离保护小时',24]};
function tempEligibility(report){
  if(!report?.at)return '等待首次盘点，尚无法核实可隔离的目录。';
  const rows=report.rows||[];
  const managed=rows.filter(r=>r.managed).length;
  if(report.warnings?.length)return `本轮盘点不完整，暂停隔离和移除。已识别 ${managed} 个托管目录，仍可登记复核。`;
  if(!managed)return '没有由 XDocker 分配的托管目录。现有目录可登记复核，不能申请隔离。';
  return `盘点发现 ${managed} 个托管目录，其中 ${rows.filter(r=>r.eligible).length} 个可申请隔离。`;
}
function tempPolicies(config){
  if(!config)return '<p class="empty">暂时无法读取策略，请刷新记录。</p>';
  const draft=tempUI.policyDraft||config;
  return panel('回收策略','自动开关由节点维护者单独控制。调整期限只影响后续核验。',`
    <div class="tmp-strip">${badge(config.automatic?'自动回收已开启':'自动回收已关闭',config.automatic?'warn':'blue')}
      <span data-tmp-eligibility>${tempEligibility(tempUI.data.report)}</span></div>
    <form id="tmp-policy" class="station-form">
      ${Object.entries(policyFields).map(([name,[title,min]])=>`<label>${title}
        <input type="number" name="${name}" value="${esc(draft[name])}" min="${min}" max="${name.endsWith('Hours')?8760:365}" step="1" required ${tempUI.data.writable?'':'disabled'}></label>`).join('')}
      ${tempUI.data.writable?'<div class="tmp-actions"><button class="primary">核对修改</button><button type="reset">恢复已保存值</button></div>':'<span>只读权限</span>'}
    </form><div class="station-note">从任务结束和文件最近修改中较晚的时间起算。多条保留规则同时适用时，按最晚到期时间执行。恢复原位置无需等到期，仍须核实归属和占用。</div>
    <details class="tmp-help"><summary>新任务怎么接入自动回收</summary>
    <p>项目工具在已调度的任务中运行分配命令。请用真实工具号和源码摘要，只把可丢弃的文件写到返回的 path，按用途分别分配。</p>
    <code>"$XDOCKER_RESOURCE_CLI" allocate media --tool-id "$execution_id" --revision "$source_sha256"</code>
    <p>media 用于截图和录像，report 用于测试报告，scratch 用于临时文件。普通任务登记不会授予回收权。</p>
    <p>节点管理员可以用 <code>scripts/xdocker-resource retention status</code> 核对开关。另获授权后方可在节点启用。仅处理启用后新分配、已到期、无引用且核验完整的目录，先隔离再复查。历史资源不追溯。</p>
    <button data-tmp="guide">查看手动处理方式</button></details>
    <details class="tmp-help"><summary>项目和备份的保留边界</summary>
    <p>成功任务的普通临时文件可立即复核。失败任务的截图、录像和报告还要满足各自的保留期限。续租中断、扫描不全或归属不明时保留。</p>
    <p>项目制品由项目工具回收。最近发布数量是保留建议，当前、上一和额外保护版本始终保留。备份必须先确认验收、恢复副本和归档去向，未完成文件到期仅提醒复核。</p>
    <p>只有 XDocker 专门分配的可丢弃目录能申请隔离，移除前再复核。已有项目、工作树、未推送代码、数据库、共享缓存和运行目录不会自动加入。</p></details>`);
}
function tempHistory(status){
  return panel('盘点记录','最近 30 次执行 · 处理和隔离结果见「处理记录」。',`<ul class="station-slots">
    ${(status.records||[]).map(r=>`<li><strong>${r.inspection?'仅体检 · ':''}${stationTime(r.start)}<small>结束于 ${stationTime(r.at)}</small></strong>
       ${badge(r.error||'完成',r.error?'warn':'good')}</li>`).join('')||'<li>暂无盘点记录</li>'}</ul>`);
}
function renderTemporary(force=false){
  if(!loggedIn||!tempVisible())return;
  const ui=tempUI,d=ui.data,view=tempView();
  if((!ui.loaded||ui.awaitingRefresh&&!ui.error)&&!ui.busy)return tempRead();
  if(!force&&document.querySelector('.tmp[data-temp-view]')?.dataset.tempView===tempFormKey())return;
  const status=d?.status||{},report=d?.report||{},rows=report.rows||[];
  const running=status.requested||status.started;
  const archive=view==='changes'&&ui.directoryArchive;
  const alerts=view==='coverage'?[ui.error].filter(Boolean):[ui.error,!archive&&occupancyAlert(report),...boundaryAlerts(d,archive)].filter(Boolean);
  let body;
  if(!d)body=`<p class="empty">${ui.busy?'正在读取盘点…':'读取失败，请刷新记录。'}</p>`;
  else if(ui.awaitingRefresh)body=`<p class="empty" data-tmp-pending role="status" aria-busy="${ui.busy}">${ui.busy?'已提交，正在读取最新记录…':'已提交，暂时无法核实最新状态。请刷新记录，无需重复提交。'}</p>`;
  else if(!d.enabled)body='<p class="empty">当前主机未启用原生工作站采集</p>';
  else if(['report','issues','changes','standards'].includes(view))body=directoryPanel(view,d);
  else if(view==='coverage')body=tempCoverage(d.coverage);
  else if(view==='leases')body=tempLeases(d.leases);
  else if(view==='versions')body=tempVersions(d.leases?.lifecycle);
  else if(view==='tracking')body=tempTracking();
  else if(view==='project-review')body=reviewInbox(d.reviews);
  else if(view==='reviews'||view==='trash')body=tempCases(d.reviews);
  else if(view==='policy')body=tempPolicies(d.reviews?.policy);
  else if(view==='records')body=tempHistory(status);
  else if(!report.at)body='<p class="empty">等待首次盘点。请确认原生控制台已启用 --collect。</p>';
  else body=view==='overview'?tempSummary(rows):tempRows(rows,view);
  const reload=`<button data-tmp="reload" ${ui.busy?'disabled':''}>刷新记录</button>`;
  const showChecks=['report','issues','changes','standards'].includes(view)||alerts.length>0;
  const intro=view==='coverage'?`<div class="intro">任务与资源登记比对 ${reload}</div>`:`
    <div class="intro"><div>最近盘点 · ${stationTime(report.at)}<small class="tmp-cycle">北京时间 · 自动回收${d?.reviews?.policy?(d.reviews.policy.automatic?'仅限新托管目录':'已关闭'):'状态未知'} · ${running?'已请求或正在执行':d?.enabled?'每 6 小时自动盘点':'等待读取'}</small>
      ${!ui.awaitingRefresh&&showChecks?`<div class="tmp-checks${alerts.length?'':' tmp-checks-ok'}">${occupancyEntry(report,archive)}${boundaryEntry(d,archive)}</div>`:''}</div>
      <div class="tmp-actions tmp-toolbar">
        <a href="#temporary/standards">设置</a>${reload}
        ${d?.enabled?(d.writable?`<button data-tmp="scan" ${running||ui.busy||ui.awaitingRefresh?'disabled':''}>${['report','issues','changes','standards'].includes(view)?'立即体检':'重新盘点'}</button>`:'<span>只读权限</span>'):''}</div></div>`;
  $('content').innerHTML=`<div class="station tmp" data-temp-view="${esc(tempFormKey())}">${intro}
    ${alerts.length?`<p class="station-alert" role="alert">${alerts.map(esc).join(' · ')}</p>`:''}
    ${ui.message&&!ui.awaitingRefresh?`<p role="status" data-tmp-message>${esc(ui.message)}</p>`:''}
    ${tempFrame(view,body)}
    <dialog id="tmp-dialog" aria-labelledby="tmp-title"></dialog></div>`;
  directoryAfterRender(view,ui);
  tempScanButtons(ui);
  const checks=[...document.querySelectorAll('[data-tmp-item]')];
  const fileChecks=[...document.querySelectorAll('[data-file-check]')];
  if($('tmp-files-all'))$('tmp-files-all').indeterminate=fileChecks.some(x=>x.checked)&&fileChecks.some(x=>!x.checked);
  if($('tmp-all'))$('tmp-all').indeterminate=checks.some(x=>x.checked)&&checks.some(x=>!x.checked);
  clearTimeout(ui.timer);
  if(!ui.busy&&!ui.error&&(running||reviewActive()||(!report.at&&d?.enabled))){
    renderTemporaryTimer(ui);
  }
}
// The node returns seconds remaining, so the browser's local clock cannot bypass the limit.
function tempScanClock(ui,status){
  ui.scanAfter=performance.now()+Math.max(0,Number(status?.scanWait)||0)*1000;
  tempScanButtons(ui);
}
function tempScanButtons(ui){
  clearTimeout(ui.scanTimer);
  if(ui!==tempUI||current!=='temporary'||!loggedIn||!ui.data?.writable)return;
  const s=ui.data.status||{},busy=!!(s.requested||s.started||ui.busy||ui.awaitingRefresh);
  const seconds=Math.max(0,Math.ceil(((ui.scanAfter||0)-performance.now())/1000));
  for(const button of document.querySelectorAll('.tmp [data-tmp=scan],.tmp [data-occupancy=check],.tmp [data-boundary=check]')){
    button.disabled=busy||seconds>0;
    if(seconds&&!busy){
      if(!button.dataset.readyLabel)button.dataset.readyLabel=button.textContent;
      button.textContent=seconds+' 秒后可复查';
      button.title='刚刚完成盘点，到时可再次'+button.dataset.readyLabel;
    }else if(button.dataset.readyLabel){
      button.textContent=button.dataset.readyLabel;
      delete button.dataset.readyLabel;button.removeAttribute('title');
    }
  }
  if(seconds&&!busy)ui.scanTimer=setTimeout(()=>tempScanButtons(ui),1000);
}
function renderTemporaryTimer(ui){
  if(ui!==tempUI||current!=='temporary')return;
  const review=reviewActive()&&!ui.data?.status?.requested&&!ui.data?.status?.started;
  ui.timer=setTimeout(()=>{
    if(ui!==tempUI||current!=='temporary')return;
    if(!document.hidden&&!$('tmp-dialog')?.open&&!document.activeElement?.closest('.tmp input,.tmp select,.tmp button:focus-visible'))tempRead();
    else renderTemporaryTimer(ui);
  },review?30000:10000);
}
async function tempRead(scan=false,occupancy=false,boundaries=false){
  const ui=tempUI,inspecting=boundaries||occupancy||['report','issues','changes','standards'].includes(tempView());
  if(ui.busy||!tempVisible()||!loggedIn||scan&&current!=='temporary')return;
  clearTimeout(ui.timer);ui.busy=true;ui.error='';ui.message='';renderTemporary(true);
  try{
    if(!scan&&!connection.ready)await checkConnection();
    if(ui!==tempUI)return;
    if(scan){
      await api('resources/temporary',{action:inspecting?'directory-scan':'scan'});
      if(occupancy)ui.occupancyRequest=ui.data.report.revision;
      if(boundaries)ui.boundaryRequest=ui.data.report.revision;
      ui.message=inspecting?'已申请体检，等待工作站调度。':'已申请重新盘点。';
    }
    if(ui!==tempUI)return;
    const data=await api('resources/temporary');
    if(ui!==tempUI)return;
    tempScanClock(ui,data.status);
    if(ui.data?.report?.revision!==data.report?.revision&&(ui.selection.size||ui.files.size)){
      ui.selection.clear();ui.files.clear();ui.message='盘点已更新，已清空旧选择。';
    }
    if(ui.occupancyRequest){
      const o=data.report?.occupancy;
      if(data.status?.requested||data.status?.started)ui.message='已申请重新核验占用，等待只读体检完成。';
      else if(data.report?.revision!==ui.occupancyRequest&&o){
        ui.message='占用复查已完成。'+(o.unknown?o.unknown+' 个进程仍待核实。':'同账号进程均已核实。')+ui.message;
        ui.occupancyRequest=null;
      }else if(data.status?.error)ui.occupancyRequest=null;
    }
    if(ui.boundaryRequest){
      const check=data.report?.directoryCheck;
      if(data.status?.requested||data.status?.started)ui.message='已申请重新核验目录，等待只读体检完成。';
      else if(data.report?.revision!==ui.boundaryRequest&&check){
        ui.message='目录核验已完成。已补查 '+check.measured+' 处，保留 '+check.protected+' 处，待核实 '+check.unknown+' 处。'+ui.message;
        ui.boundaryRequest=null;
      }else if(data.status?.error)ui.boundaryRequest=null;
    }
    ui.data=data;ui.journal=null;
    if(ui.replyDrafts){
      const available=new Set(reviewCases().filter(handoffOpen).map(handoffKey));
      for(const key of ui.replyDrafts.keys())if(!available.has(key))ui.replyDrafts.delete(key);
    }
    ui.awaitingRefresh=false;
  }catch(e){
    if(scan&&e.status===409&&ui===tempUI){
      // A scan in another session can finish between reading the page and clicking.
      try{tempScanClock(ui,await api('resources/temporary/reports'));}catch{}
    }
    ui.error=ui.occupancyRequest||ui.boundaryRequest?'复查请求已受理，但暂时无法读取结果，请刷新记录。':e.message;
    if(['report','issues','changes','standards'].includes(tempView())&&!scan){
      ui.error='体检记录暂不可读，请刷新记录重试。'+e.message;
      if(ui.data?.directory)ui.data.directory.current=false;
    }
  }
  finally{ui.busy=false;ui.loaded=true;if(ui===tempUI)renderTemporary(true);}
  if(ui===tempUI&&current==='temporary'&&!ui.error&&ui.createdReviews){
    const ids=ui.createdReviews;
    ui.createdReviews=null;
    ui.reviewBatch=new Set(ids);
    ui.forms['project-review']={...tempDefaults(),risk:'batch'};
    ui.message=`已建 ${ids.length} 张复核单。请逐单复制指令并转发，未授权清理。`;
    selectViewModule('temporary','project-review');
    renderTemporary(true);
    const c=ids.length===1&&reviewByID(ids[0]);
    if(c)reviewCard(c);
    else document.querySelector('.tmp-review-list')?.scrollIntoView({block:'nearest'});
  }
}
function tempDialog(title,html){
  const node=$('tmp-dialog');
  if(!node)return;
  node.innerHTML=`<header><h3 id="tmp-title">${esc(title)}</h3><form method="dialog"><button autofocus>关闭</button></form></header>${html}`;
  if(!node.open)node.showModal();
  tempScanButtons(tempUI);
  node.scrollTop=0;node.querySelector('button')?.focus({preventScroll:true});
}
function tempDetails(r,fromOccupancy=false,fromBoundary=false){
  const git=r.git,job=r.job;
  const pairs=[['路径',r.path],['项目',r.project||'未确认'],['Workspace',r.workspace+(r.inferred?'（按目录推断，未认领项目）':'')],['目录属主','UID '+r.owner],
    ['占用',stationSize(r.size)+(r.parent?' · 已包含在外层目录':'')],['最近修改',stationTime(r.modified)],
    ['调度任务',job?job.id+' · '+(stationStates[job.status]||job.status):'来源待核实'],['最早复核',stationTime(r.reviewAt)]];
  pairs.push(['首次发现',stationTime(r.firstSeen)+' · '+(tempPeriods[r.origin]||'等待索引')],
    ['处理建议',tempDecisions[tempPhase(r)]],['下一步',r.step||'核对保留原因和使用者']);
  pairs.push(['进程占用',occupancyEvidence(r)]);
  if(r.routing)pairs.push(['归属依据',reviewRouteText(r,true)]);
  if(boundaryEvidence(r))pairs.push(['目录核验',boundaryEvidence(r)]);
  const holders=(r.holders||[]).filter(label=>!r.processCount||!label.startsWith('进程 PID '));
  if(holders.length)pairs.push(['引用者',holders.join('、')+(r.holderCount>r.holders.length?' 等 '+r.holderCount+' 项':'')]);
  if(r.links)pairs.push(['符号链接',r.links+' 项，未跟随']);
  if(r.files){
    const types={...tempFileKinds,other:'其他普通文件',protected:'仅统计的受保护内容'};
    pairs.push(['文件构成',Object.entries(r.files).map(([k,[n,size]])=>types[k]+' '+n+' 项（'+stationSize(size)+'）').join('、')]);
  }
  if(r.protectedGroups)pairs.push(['其中仅统计的分类',tempProtectedSummary(r)]);
  if(r.lease)pairs.push(['资源编号',r.lease.resource],['登记引用',r.lease.active+' 个任务使用中 · '+r.lease.uncertain+' 个待核实']);
  if(r.category)pairs.push(['托管用途',tempCategories[r.category]||r.category]);
  if(r.case)pairs.push(['复核记录',reviewByID(r.case.id)?.review.label||caseLabels[r.case.status]],['复查时间',stationTime(r.case.due)]);
  if(r.partialAt)pairs.push(['未完成文件复查',stationTime(r.partialAt)]);
  if(r.archive)pairs.push(['备份归档',r.archive]);
  if(git)pairs.push(['源码盘点',stationTime(tempUI.data.report.sourceAt)],['分支 / 提交',(git.branch||'—')+' · '+(git.head||'—')],
    ['修改 / 本机待推送',(git.changed??'未知')+' / '+(git.ahead??'未知')+' · 未在线核对']);
  tempDialog('资源详情',`<dl>${pairs.map(([k,v])=>`<dt>${k}</dt><dd>${esc(v)}</dd>`).join('')}</dl>
    ${tempBadge(r)} ${reviewRow(r,true)}<p>${r.risks.map(esc).join(' · ')}</p>
    <div class="tmp-actions">${fromBoundary?'<button data-boundary="back">返回目录核验</button>':boundaryEvidence(r)?'<button data-boundary="open">查看目录核验</button>':''}
      <button data-occupancy="${fromOccupancy?'back':'open'}">${fromOccupancy?'返回占用目录':'查看进程核验'}</button><button data-tmp-files="${r.id}">查看文件追踪</button>
      ${tempRelated(r)}
      ${r.case?`<button data-tmp-review="${esc(r.case.id)}">查看处理</button>`:''}<button data-tmp="guide">如何清理</button></div>`);
}
function tempJobLink(job){
  return /^[a-zA-Z0-9_.-]{1,80}$/.test(job||'')?`<a href="#workstation/queue/${esc(job)}">查看来源任务</a>`:'';
}
function tempRelated(r){
  const code=['tree','copy'].includes(r.kind)||r.git;
  const version=['artifact','release'].includes(r.kind);
  return `${tempJobLink(r.job?.id)}
    ${r.lease?.resource?`<button data-tmp-job="${esc(r.lease.resource)}">查看登记与引用</button>`:''}
    ${version?`<button data-tmp-versions="${esc(r.lease?.resource||r.path)}">查找制品与版本</button>`:''}
    ${code?`<a href="#source-protection/scope" data-protect-dir="${esc(r.path)}">查找源码保护</a>`:''}`;
}
async function tempPreview(single){
  const ui=tempUI, report=ui.data.report;
  const ids=single?[single.dataset.tmpSingle]:[...ui.selection],key=tempFormKey();
  if(ui.busy||!ids.length)return;
  ui.busy=true;ui.error='';clearTimeout(ui.timer);
  const button=single||document.querySelector('[data-tmp="preview"]'),label=button.textContent;
  const before=[...ui.selection].join(',');
  button.disabled=true;button.textContent='正在核对…';
  try{
    const result=await api('resources/temporary',{action:'preview',revision:report.revision,ids});
    if(ui!==tempUI||current!=='temporary'||tempFormKey()!==key||!button.isConnected||before!==[...ui.selection].join(','))return;
    const held=result.items.filter(r=>r.status==='hold').length;
    const records=new Map(report.rows.map(r=>[r.id,r]));
    ui.proposal={ids,token:result.token,revision:report.revision};
    tempDialog('回收预览',`<p>已选 ${result.items.length} 项 · 保留 ${held} 项 · 待复核 ${result.items.length-held} 项</p>
      <p><strong>去重后占用 ${stationSize(result.size)}</strong> · 包含保留项，实际释放 0 B。</p>
      ${tempReviewForm(result)}
      <ul>${result.items.map(r=>`<li>${tempStatus(r)} ${esc(records.get(r.id).path)}
        <small>${r.overlap?'已计入选中的上层目录 · ':''}${r.risks.map(esc).join(' · ')}</small></li>`).join('')}</ul>`);
  }catch(e){ui.error=e.message;}
  finally{
    ui.busy=false;button.disabled=false;button.textContent=label;
    if(ui===tempUI&&!button.isConnected&&!$('tmp-dialog')?.open)renderTemporary(true);
    if(ui===tempUI&&ui.error)renderTemporary(true);
    else if(ui===tempUI&&(ui.data.status.started||ui.data.status.requested))renderTemporaryTimer(ui);
  }
}
function tempReviewForm(result){
  const canSubmit=tempUI.data.writable&&result.token;
  if(!canSubmit)return '<p>当前只允许预览。</p>';
  if(result.items.some(r=>r.overlap||r.changed))return '<p role="alert">父子目录请分开选择。目录发生变化时，请重新盘点。</p>';
  const allow=result.items.every(r=>r.eligible);
  return `<form id="tmp-decision" class="tmp-decision">
    ${stationSelect('decision','处理方式',{retain:'保留并安排复查',project:'仅登记负责人（不建单）',...(allow?{isolate:'申请隔离托管目录'}:{})},'retain')}
    <label>负责人<input name="owner" maxlength="64" pattern="[a-zA-Z0-9_一-龥.@+\\-]+" required placeholder="维护者或团队标识"></label>
    <label id="tmp-due">几天后复查<input name="days" type="number" min="1" max="365" value="7" required></label>
    <label class="tmp-wide">处理原因<input name="reason" required minlength="2" maxlength="180" placeholder="请勿填写凭据或私密信息"></label>
    <small id="tmp-effect" class="tmp-wide">只登记负责人和复查期限。到期后提醒核实，文件保持原位。</small>
    ${allow||tempUI.proposal?.action==='file-decide'?'':'<small class="tmp-wide">只允许整批符合条件的托管目录申请隔离。其他目录由项目负责人核实处理。</small>'}
    <button class="primary" type="submit">确认登记</button>
  </form>`;
}
function tempConfirm(title,detail,action,payload){
  tempUI.pending=payload;
  tempDialog(title,detail+`<form id="tmp-confirm" class="tmp-actions"><button class="primary" type="submit">${esc(action)}</button>
    <button type="button" data-tmp="dismiss">取消</button></form>`);
}
async function tempSubmit(ui,body){
  if(ui.busy||!ui.data.writable)return;
  const dialog=$('tmp-dialog');
  ui.busy=true;
  const lock=e=>e.preventDefault();
  dialog.addEventListener('cancel',lock);
  const controls=[...dialog.querySelectorAll('button,input,select,textarea')].filter(b=>!b.disabled);
  controls.forEach(b=>b.disabled=true);
  dialog.querySelector('[role="alert"]')?.remove();
  try{
    const saved=await api('resources/temporary',body);
    if(ui!==tempUI)return;
    dialog.close();
    const decision=['decide','file-decide'].includes(body.action);
    if(decision){const set=body.action==='decide'?ui.selection:ui.files;body.ids.forEach(id=>set.delete(id));ui.proposal=null;}
    const opening=['review-open','file-review-open'].includes(body.action),review=body.action==='review-action';
    if(opening){
      const selection=body.action==='review-open'?ui.selection:ui.files;
      body.ids.forEach(id=>selection.delete(id));ui.projectProposal=null;
      ui.createdReviews=saved.ids;
    }
    if(body.action==='policy')ui.policyDraft=null;
    if(body.action==='directory-policy')ui.directoryDraft=null;
    // A completed write invalidates every action rendered from the previous snapshot.
    ui.pending=null;ui.busy=false;ui.awaitingRefresh=true;
    await tempRead();
    if(ui!==tempUI||opening)return;
    ui.message=review?({forwarded:'已标记转发，在「待回复」中继续跟进。',relay:'已保存人工回复，文件继续保留。',withdraw:'复核已撤回，未确认清理。',reopen:'已退回待领取，原授权失效。',authorize:'已登记单项授权，等待原项目工具复查和回执。'})[body.operation]:
      body.action.startsWith('directory-')?'已保存并申请重新体检。文件、回收权限和自动开关均未改变。':
      body.action==='policy'?'期限已保存，自动开关未变化。':saved.queued?'已排队。可在处理记录中查看核验结果。':
      decision?'已登记 '+saved.count+' 项，文件保持原位。':'已更新处理记录。';
    if(current==='temporary'&&!ui.error&&decision){ui.forms.reviews=tempDefaults();selectViewModule('temporary',saved.queued?'trash':'reviews');}
    renderTemporary(true);
  }catch(e){
    if(ui!==tempUI)return;
    ui.error=e.message;
    if(dialog.open){
      const msg=document.createElement('p');
      msg.role='alert';msg.className='station-alert';msg.textContent=e.message;
      dialog.appendChild(msg);msg.scrollIntoView({block:'nearest'});
    }else renderTemporary(true);
  }finally{
    ui.busy=false;controls.forEach(b=>b.disabled=false);
    dialog.removeEventListener('cancel',lock);
  }
}
document.addEventListener('reset',e=>{
  if(e.target.id==='tmp-policy'){e.preventDefault();tempUI.policyDraft=null;renderTemporary(true);}
});
document.addEventListener('submit',e=>{
  const form=e.target,ui=tempUI;
  if(!['tmp-decision','tmp-confirm','tmp-policy'].includes(form.id))return;
  e.preventDefault();
  if(ui.busy||!ui.data?.writable)return;
  const data=Object.fromEntries(new FormData(form));
  if(form.id==='tmp-decision'){
    if(!ui.proposal)return;
    const body={action:'decide',...ui.proposal,...data,days:Number(data.days||1)};
    if(data.decision==='isolate')return tempConfirm('确认申请隔离',`<p>本次将请求移动 ${body.ids.length} 个托管目录。核验通过后，原路径不再可用，隔离期间可恢复。不会立即删除。</p>
      ${tempDL([['负责人',data.owner],['原因',data.reason]])}`,'确认申请隔离',body);
    return tempSubmit(ui,body);
  }
  if(form.id==='tmp-confirm'&&ui.pending)return tempSubmit(ui,ui.pending);
  if(form.id==='tmp-policy'){
    const config=ui.data.reviews.policy,values=Object.fromEntries(Object.entries(data).map(([k,v])=>[k,Number(v)]));
    const changed=Object.entries(values).filter(([k,v])=>config[k]!==v);
    if(!changed.length)return tempDialog('回收策略','<p>当前值与已保存的策略一致。</p>');
    tempConfirm('核对策略修改',tempDL(changed.map(([k,v])=>[policyFields[k][0],config[k]+' → '+v]))+
      '<p>仅调整后续保留和复核期限，自动开关保持原状。</p>','确认保存',{action:'policy',previous:ui.policyDraft?.revision??config.revision,values});
  }
});

document.addEventListener('input',e=>{
  if(e.target.form?.id==='tmp-policy'){
    const saved=tempUI.data.reviews.policy;
    tempUI.policyDraft={revision:tempUI.policyDraft?.revision??saved.revision,...Object.fromEntries(new FormData(e.target.form))};
  }
  if(e.target.form?.id==='tmp-filter')tempForm().draft=Object.fromEntries(new FormData(e.target.form));
});
document.addEventListener('submit',e=>{
  if(e.target.id!=='tmp-filter')return;
  e.preventDefault();Object.assign(tempForm(),Object.fromEntries(new FormData(e.target)),{page:1,draft:null});renderTemporary(true);
});
document.addEventListener('change',e=>{
  const el=e.target;
  if(!el.closest('.tmp'))return;
  if(el.form?.id==='tmp-filter'&&el.name==='scope'&&tempView()==='tracking'){
    const f=tempForm();
    f.draft={...Object.fromEntries(new FormData(el.form)),period:'',kind:''};
    if(f.draft.scope!=='files')f.parent='';
    renderTemporary(true);$('tmp-filter').elements.scope.focus();return;
  }
  if(el.form?.id==='tmp-decision'&&el.name==='decision'){
    const move=el.value==='isolate';
    $('tmp-due').hidden=move;el.form.elements.days.disabled=move;
    el.form.querySelector('.primary').textContent=move?'核对隔离申请':'确认登记';
    $('tmp-effect').textContent=move?'进入队列后重新核验，满足条件才移动目录。':el.value==='project'?
      '只登记跟进人。需要项目工具领取和回复时，请使用「发起项目复核」。':'只登记负责人和复查期限。到期后提醒核实，文件保持原位。';
    return;
  }
  if(el.id==='tmp-size'){Object.assign(tempForm(),{page:1,size:Number(el.value)});renderTemporary(true);$('tmp-size').focus();return;}
  if(!el.matches('#tmp-all,#tmp-files-all,[data-tmp-item],[data-file-check]'))return;
  if(el.id==='tmp-files-all'||el.dataset.fileCheck){
    const all=el.id==='tmp-files-all',sel=tempUI.files;
    const ids=all?[...document.querySelectorAll('[data-file-check]')].map(x=>Number(x.dataset.fileCheck)):[Number(el.dataset.fileCheck)];
    tempUI.message='';
    if(el.checked&&new Set([...sel,...ids]).size>100)tempUI.message='一次最多复核 100 个文件。';
    else for(const id of ids)el.checked?sel.add(id):sel.delete(id);
    renderTemporary(true);
    document.querySelector(all?'#tmp-files-all':'[data-file-check="'+el.dataset.fileCheck+'"]')?.focus({preventScroll:true});
    return;
  }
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
  if(d.tmp==='select-checklist'){
    const text=$('tmp-dialog').querySelector('.tmp-checklist');text.focus();text.select();return;
  }
  if(d.tmp==='guide')return tempGuide();
  if(d.tmpRange!==undefined){
    const f=tempForm();f.range=d.tmpRange;f.page=1;
    renderTemporary(true);
    document.querySelector('[data-tmp-range="'+d.tmpRange+'"]')?.focus({preventScroll:true});
    return;
  }
  if(d.tmp==='filters'){
    ui.cleanupFilters=!ui.cleanupFilters;
    renderTemporary(true);
    document.querySelector('.tmp-filter-toggle')?.focus({preventScroll:true});
    return;
  }
  if(d.tmp==='range')return tempJournalHelp();
  if(d.tmp==='file-preview')return tempFilePreview();
  if(d.tmp==='retry-history'){ui.journal=null;return tempRead();}
  if(d.tmp==='unselect-files'){ui.files.clear();return renderTemporary(true);}
  if(d.traceDetail!==undefined)return tempTraceDetails(ui.journal.result.items[Number(d.traceDetail)]);
  if(d.tmpNav||d.tmpPeriod||d.tmpPhase||d.tmpFiles||d.tmpScope||d.tmpReg){
    $('tmp-dialog')?.close();
    const view=d.tmpNav||(d.tmpPhase?'report':'tracking');
    if(d.tmpPeriod)ui.forms.tracking={...tempDefaults(),period:d.tmpPeriod};
    if(d.tmpPhase){
      const currentList=!!tempSections[tempView()],f=currentList?tempForm():(ui.forms.report=tempDefaults());
      f.risk=f.risk===d.tmpPhase?'':d.tmpPhase;f.page=1;
      if(f.draft)f.draft.risk=f.risk;
      if(currentList){renderTemporary(true);document.querySelector('[data-tmp-phase="'+d.tmpPhase+'"]')?.focus({preventScroll:true});return;}
    }
    if(d.tmpFiles||d.tmpScope||d.tmpReg)ui.forms.tracking={...tempDefaults(),scope:d.tmpFiles?'files':d.tmpScope||'registry',
      parent:d.tmpFiles||'',q:d.tmpReg||''};
    if(view===tempView())renderTemporary(true);else selectViewModule('temporary',view);
    $('view-temporary-panel')?.scrollIntoView({block:'start'});return;
  }
  if(d.tmpSingle)return tempPreview(btn);
  if(d.tmp==='preview')return tempPreview();
  if(d.tmp==='events')return tempEvents();
  if(d.tmp==='log')return tempLog();
  if(d.tmp==='dismiss')return $('tmp-dialog').close();
  if(d.tmpVersion)return tempVersionDetails(ui.versions[Number(d.tmpVersion)]);
  if(d.tmpReview)return tempCaseDialog(ui.data.reviews.cases.find(r=>r.id===d.tmpReview));
  if(d.caseOp){
    const c=ui.data.reviews.cases.find(r=>r.id===d.id),op=d.caseOp;
    const effect={restore:'核验通过后恢复到原路径。存在同名目录时拒绝覆盖。',purge:'重新核验通过后将永久移除这份托管内容，无法撤销。',
      close:'仅核实原路径是否已消失。不会改写制品登记或释放量。',cancel:'请求尚未执行时才可取消。'};
    return tempConfirm(opLabels[op],tempDL([['原路径',c.path],['负责人',c.owner],['影响',effect[op]]]),'确认'+opLabels[op],
      {action:'case',id:c.id,version:c.version,operation:op});
  }
  if(d.tmpVersions){$('tmp-dialog')?.close();ui.forms.versions={...tempDefaults(),q:d.tmpVersions};return selectViewModule('temporary','versions');}
  if(d.tmpJob){
    $('tmp-dialog')?.close();
    ui.forms.leases={...tempDefaults(),q:d.tmpJob};
    return selectViewModule('temporary','leases');
  }
  if(d.tmpLease)return tempLeaseDetails(ui.data.leases.entries.find(r=>r.resource===d.tmpLease&&r.job===d.job));
  if(d.tmpDetail)return tempDetails(ui.data.report.rows.find(r=>r.id===d.tmpDetail));
  if(d.tmpGroup!==undefined){
    ui.forms.report={...tempDefaults(),group:d.tmpGroup};
    return selectViewModule('temporary','report');
  }
  if(d.tmp==='unselect')ui.selection.clear();
  else if(d.tmp==='clear')ui.forms[tempFormKey()]=tempDefaults();
  else if(d.tmpPage)tempForm().page=Number(d.tmpPage);
  else return;
  renderTemporary(true);
  if(d.tmpPage)$('view-'+current+'-panel')?.focus();
});
