'use strict';
const sourceUI={cleanup:false,data:null,error:'',loading:false,epoch:0,query:'',category:'',team:'',repository:'',selected:new Set(),businessKind:'',businessQuery:'',filter:'active',repoFilter:'all',page:0,disk:'',pending:false};
const protectionTabs={overview:'备份概览',scope:'保护范围',storage:'备份存储',schedule:'备份计划',history:'历史快照',verify:'恢复验证',retention:'保留策略',business:'业务数据盘点'};
const sourceLabels={active:'保护中',off:'未启用保护',review:'未保护 · 需核对',all:'全部状态',default_off:'默认不保护',auto:'自动保护',only:'仅选文件',paused:'已暂停',excluded:'永久排除',logs:'含日志',media:'含媒体或上传',archives:'含压缩包',local:'未配置远端',changed:'有未提交修改',ahead:'本机有待推送提交',missing:'未双盘保护',late:'备份已过期',failed:'恢复验证失败'};
const sourceDisks=['backup1','backup2'];
const sourceTime=stamp=>stamp?new Date(stamp*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'暂无记录';
function resetProtection(){
  Object.assign(sourceUI,{cleanup:false,data:null,error:'',loading:false,epoch:sourceUI.epoch+1,query:'',category:'',team:'',repository:'',selected:new Set(),businessKind:'',businessQuery:'',filter:'active',repoFilter:'all',page:0,disk:'',project:'',pending:false});
  $('source-release-dialog')?.remove();$('scope-batch-dialog')?.remove();$('scope-dialog')?.remove();$('source-restore-dialog')?.remove();$('source-settings-dialog')?.remove();$('source-diff-dialog')?.remove();
}
async function loadProtection(){
  if(!loggedIn||sourceUI.loading)return;
  const epoch=sourceUI.epoch;
  sourceUI.loading=true;
  try{
    const d=await api('source-protection');
    if(epoch!==sourceUI.epoch)return;
    if(d.connected){
      const paths=new Set(d.projects.map(p=>p.dir));
      for(const path of sourceUI.selected)if(!paths.has(path))sourceUI.selected.delete(path);
      if(!d.projects.some(p=>p.common===sourceUI.repository))sourceUI.repository='';
    }
    sourceUI.data=d;sourceUI.error='';
  }catch(e){if(epoch===sourceUI.epoch)sourceUI.error=e.message;}
  finally{
    if(epoch===sourceUI.epoch){
      sourceUI.loading=false;
      if(current==='source-protection'&&loggedIn)renderProtection();
      if(current==='code-sync'&&loggedIn&&codeSyncUI.data&&moduleViews[current]==='sources')renderCodeSync();
    }
  }
}
function sourcePair(p,disk){
  const rec=sourceUI.data?.latest?.[disk];
  return !scopeOff(p)&&rec?.paths.includes(p.dir)&&(rec.scope_versions?.[p.dir]||'')===(p.version||'')?rec:null;
}
function sourceLate(rec){
  return !!rec&&Date.now()/1000-rec.finished>(rec.disk==='backup1'?4500:90000);
}
function sourceVerified(rec){
  return !!rec&&sourceUI.data.drills.some(v=>v.disk===rec.disk&&v.snapshots.source===rec.snapshots.source&&v.snapshots.private===rec.snapshots.private);
}
function sourceLastDrill(disk,path){
  const d=sourceUI.data;
  return d.drills.find(v=>{
    if(v.disk!==disk)return false;
    if(!path)return true;
    const paths=v.paths??d.history.find(h=>h.disk===disk&&h.snapshots.source===v.snapshots.source&&h.snapshots.private===v.snapshots.private)?.paths;
    return !!paths?.includes(path);
  });
}
function sourceDiff(index){
  const drill=sourceUI.data.drills[index],diff=drill?.comparison;
  if(!diff||diff.unavailable||$('source-diff-dialog'))return;
  const dlg=document.createElement('dialog');
  dlg.id='source-diff-dialog';
  const labels={added:'仅当前纳入',absent:'仅快照纳入',changed:'内容或权限不同',unknown:'无法读取'};
  dlg.innerHTML='<div class="detail-head"><h2>工作区差异</h2><button type="button">关闭</button></div>'+
    '<p>'+esc(drill.disk)+' · '+esc(drill.snapshots.source.slice(0,12))+' · 比对于 '+sourceTime(diff.at)+'</p>'+
    '<p>恢复校验通过。以下比较演练时的工作区与快照，后续修改不会改变本记录。</p>'+
    '<p>共有 '+diff.compared+' 个目录参与比对，另有 '+diff.unmatched+' 个目录仅存在于一侧。私有文件和 Git 元数据不列出。</p>'+
    '<p>'+Object.entries(labels).map(([k,v])=>v+' '+diff[k]).join(' · ')+'</p>'+
    (diff.examples.length?table(['状态','工作区文件路径'],diff.examples.map(([k,name])=>'<tr><td>'+esc(labels[k])+'</td><td>'+esc(name)+'</td></tr>')):'')+
    '<small>最多显示 80 个路径。纳入范围变化也会产生差异。不会写回工作区。</small>';
  document.body.append(dlg);
  dlg.onclose=()=>dlg.remove();
  dlg.querySelector('button').onclick=()=>dlg.close();
  dlg.showModal();
}
function sourceVerify(d){
  const rows=d.temporary||[], show=sourceUI.cleanup;
  const total=filter=>scopeSize(rows.filter(filter).reduce((sum,r)=>sum+r.size,0));
  const controls='<div class="scope-summary verify-switch" role="group" aria-label="恢复验证视图">'+
    ['验证记录','临时文件与回收'].map((label,i)=>'<button data-verify-pane="'+i+'" aria-pressed="'+(!!show===!!i)+'">'+label+'</button>').join('')+'</div>';
  if(!show)return controls+sourceDrills(d);
  const kinds={stage:'备份临时清单',drill:'自动演练',manual:'手动恢复'};
  const statuses={running:'处理中',released:'已回收',waiting:'等待自动回收',kept:'等待手动确认',manual_failed:'恢复未完成，手动核对',queued:'已登记回收',review:'需核对，已暂停回收'};
  const summary='<div class="cleanup-summary">'+[
    ['当前占用',total(r=>r.status!=='released')],['预计自动释放',total(r=>r.status==='waiting')],
    ['最近记录已释放',total(r=>r.status==='released')]].map(([title,value])=>'<div>'+title+'<strong>'+value+'</strong></div>').join('')+'</div>';
  const content=rows.map(r=>{
    const can=r.kind==='manual'&&['kept','manual_failed'].includes(r.status);
    const when=r.released||r.retry||r.due;
    return '<li><div><strong>'+esc(kinds[r.kind])+' · '+esc(r.disk)+'</strong><small>'+sourceTime(r.at)+'</small>'+
      '<small>'+esc(r.name)+'</small></div><div>'+scopeSize(r.size)+'<small>'+esc(statuses[r.status])+'</small>'+
      (when&&r.status!=='review'?'<small>'+(r.released?'完成于 ':'最早 ')+sourceTime(when)+'</small>':'')+'</div>'+
      (can?'<button data-release-copy="'+esc(r.id)+'" '+(d.writable?'':'disabled')+'>回收副本</button>':'')+'</li>';
  }).join('');
  return controls+panel('临时文件与回收','演练通过后立即释放。失败或中断后至少保留 24 小时。手动恢复的文件需要确认回收，已改动的副本会保留待核对。',
    summary+(d.writable?'':'<p class="panel-body">仅在有管理权限、调度正常且任务空闲时可登记回收。</p>')+
    (content?'<ul class="cleanup-rows">'+content+'</ul>':'<p class="panel-body">暂无临时文件记录</p>'));
}
function confirmRelease(id){
  const row=sourceUI.data?.temporary?.find(r=>r.id===id);
  if(!row||!sourceUI.data.writable||$('source-release-dialog'))return;
  const dlg=document.createElement('dialog');
  dlg.id='source-release-dialog';
  dlg.innerHTML='<form><h2>回收手动恢复副本</h2><p>'+esc(row.name)+'/recovered</p>'+
    '<p>将删除该目录内的恢复文件，预计释放 '+scopeSize(row.size)+'。源项目、外置盘快照和验证报告保留。请先取回需要的文件。</p>'+
    '<label>输入副本编号 <code>'+esc(id.slice(0,12))+'</code><input required autocomplete="off"></label><p role="alert"></p>'+
    '<div class="dialog-actions"><button type="button">取消</button><button type="submit">确认回收</button></div></form>';
  document.body.append(dlg);
  dlg.onclose=()=>dlg.remove();
  dlg.querySelector('button').onclick=()=>dlg.close();
  dlg.querySelector('form').onsubmit=async e=>{
    e.preventDefault();
    if(sourceUI.pending)return;
    const confirmation=dlg.querySelector('input').value, error=dlg.querySelector('[role=alert]');
    if(confirmation!==id.slice(0,12)){error.textContent='副本编号不匹配。';return;}
    sourceUI.pending=true;
    const submit=dlg.querySelector('[type=submit]');submit.disabled=true;
    try{await api('source-protection/release',{id,confirmation});dlg.close();await loadProtection();}
    catch(ex){error.textContent=ex.message;}finally{sourceUI.pending=false;submit.disabled=false;}
  };
  dlg.showModal();
}
document.addEventListener('click',e=>{
  const tab=e.target.closest('[data-verify-pane]'),copy=e.target.closest('[data-release-copy]');
  if(tab){sourceUI.cleanup=tab.dataset.verifyPane==='1';renderProtection();
    document.querySelector('.verify-switch [aria-pressed="true"]')?.focus({preventScroll:true});}
  if(copy)confirmRelease(copy.dataset.releaseCopy);
});
function sourceDrills(d){
  return panel('恢复验证','每一行均已核对文件摘要、权限、Git 对象和工作树归属。文件差异另与当时工作区比较。',
    table(['恢复时间','来源快照','核对结果','隔离目录'],d.drills.map((r,i)=>{
      const temp=(d.temporary||[]).find(t=>t.id===r.resource);
      const location=r.released||temp?.status==='released'?'副本已回收，验证报告保留':esc(r.archive)+'/recovered';
      const diff=r.comparison;
      const action=!diff?'此前未比对工作区':diff.unavailable?'工作区无法比对':
        '<button data-source-diff="'+i+'">查看文件差异（'+(diff.added+diff.absent+diff.changed+diff.unknown)+'）</button>';
      return '<tr><td>'+sourceTime(r.at)+'<small>'+esc(r.disk)+'</small></td><td>'+esc(r.snapshots.source.slice(0,12))+
        '<small>'+esc(r.snapshots.private.slice(0,12))+'</small></td><td>'+badge('恢复通过','good')+
        '<small>'+r.files+' 个条目 · '+r.repositories+' 份 Git 存储 · '+r.directories+' 个目录</small>'+action+
        '</td><td>'+location+'</td></tr>';
    })));
}
function sourceEvents(events){
  const tasks={monthly:'轮换演练',restore:'隔离恢复',verify1:'盘 1 恢复',verify2:'盘 2 恢复',scan:'盘点'};
  return '<details class="source-events"><summary>异常与恢复记录（'+events.length+'）</summary>'+
    table(['时间','任务','状态','原因'],events.map(e=>'<tr><td>'+sourceTime(e.at)+'</td><td>'+
      esc(tasks[e.task]||e.task)+'</td><td>'+esc(e.status)+'</td><td>'+esc(e.reason||'—')+'</td></tr>'))+'</details>';
}
function sourceFilter(p,key){
  if(key==='active')return !scopeOff(p);
  if(key==='off')return scopeOff(p);
  if(key==='review')return scopeReview(p);
  if(key==='default_off'||scopeModes[key])return key===(p.policy?.mode||'auto');
  if(['logs','media','archives'].includes(key))return !!p.totals?.types[{logs:'log',media:'media',archives:'archive'}[key]];
  if(scopeOff(p)&&['missing','late','failed'].includes(key))return false;
  const both=sourceDisks.map(d=>sourcePair(p,d));
  return key==='all'||(key==='local'&&!p.remote)||(key==='changed'&&p.changed>0)||
    (key==='ahead'&&p.remote&&p.ahead>0)||(key==='missing'&&both.some(r=>!r))||
    (key==='late'&&both.some(sourceLate))||(key==='failed'&&both.some(r=>r&&sourceUI.data.errors['verify'+r.disk.slice(-1)]));
}
function sourceRows(repo){
  return sourceUI.data.projects.filter(p=>[repo.directory,...(repo.directories||[])].some(d=>d&&(p.dir===d||d.startsWith(p.dir+'/'))));
}
function protectionMatch(repo){
  const rows=sourceRows(repo);
  return sourceUI.repoFilter==='all'||(!rows.length&&sourceUI.repoFilter==='missing')||rows.some(p=>sourceFilter(p,sourceUI.repoFilter));
}
function protectionFilters(repo=false){
  return `<select aria-label="筛选保护状态" id="${repo?'source-repo-filter':'source-filter'}">${Object.entries(sourceLabels).map(([k,v])=>`<option value="${k}" ${sourceUI[repo?'repoFilter':'filter']===k?'selected':''}>${v}</option>`).join('')}</select>`;
}
function protectionBadge(repo){
  const rows=sourceRows(repo);
  const p=rows[0];
  const label=rows.some(scopeOff)?'有目录暂停或排除':rows.length?sourceDisks.map((disk,i)=>`盘${i+1} ${rows.every(x=>sourcePair(x,disk))?(rows.some(x=>sourceLate(sourcePair(x,disk)))?'过期':'已保存'):'待保护'}`).join(' · '):'未匹配保护目录';
  const details=p?`修改 ${p.changed??'—'} · ${p.remote?'待推送':'本地提交'} ${p.ahead??'—'} · ${sourceDisks.filter(d=>sourceLastDrill(d,p.dir)).length}/2 盘曾恢复`:'';
  return `<small><a href="#source-protection/scope" data-protect-dir="${esc(p?.dir||repo.directory||'')}">${esc(label)}</a></small><small>${esc(details)}</small>`;
}
const scopeCategories={project:'正式项目',tree:'开发工作树',release:'发布工作树',copy:'临时副本',runtime:'运行目录'};
const scopeModes={auto:'自动保护',only:'仅选文件',paused:'暂停保护',excluded:'永久排除'};
const scopeKinds={code:'代码与配置',docs:'文档',sql:'SQL 脚本',log:'日志',database:'数据库文件',archive:'压缩包',media:'媒体及上传',other:'其他',private:'私有文件'};
const scopeOff=p=>['paused','excluded','default_off'].includes(p.policy?.mode);
const scopeReview=p=>scopeOff(p)&&!!(p.changed||p.ahead||!p.remote||p.incomplete);
const scopeModeName=p=>p.policy?.mode==='default_off'?'默认不保护':scopeModes[p.policy?.mode||'auto'];
function scopeSize(n){
  if(n==null)return '—';
  const i=Math.min(4,Math.floor(Math.log2(Math.max(1,n))/10));
  return (n/1024**i).toFixed(i?1:0)+' '+['B','KiB','MiB','GiB','TiB'][i];
}
function scopeSelect(id,title,options,value){
  return `<select id="${id}" aria-label="${title}">${Object.entries(options).map(([k,v])=>`<option value="${esc(k)}" ${value===k?'selected':''}>${esc(v)}</option>`).join('')}</select>`;
}
function scopeRepo(p){
  const parts=(p.common||'').split('/');
  return parts.at(-1)==='.git'?parts.at(-2):parts.at(-1);
}
function scopeTitle(p){
  const parts=p.dir.split('/'),base=parts.at(-1);
  return /^(source|deploy-[^/]+)$/.test(base)&&parts.length>2?parts.at(-2)+' / '+base:base;
}
function scopeType(p){
  return p.category;
}
function scopeFiltered(data){
  const q=sourceUI.query.trim().toLowerCase();
  return data.projects.filter(p=>scopeMatchesGroup(data,p)&&sourceFilter(p,sourceUI.filter)&&
    (!sourceUI.category||scopeType(p)===sourceUI.category)&&
    (!sourceUI.repository||p.common===sourceUI.repository)&&
    [p.dir,scopeRepo(p),p.branch,...(p.registered_projects||[]).flatMap(item=>[item.id,item.name])].some(s=>s?.toLowerCase().includes(q)));
}
function scopeToolbar(data,rows){
  const selected=sourceUI.selected;
  const hidden=selected.size-rows.filter(p=>selected.has(p.dir)).length;
  const first=sourceUI.page*12, page=rows.slice(first,first+12);
  const checked=page.filter(p=>selected.has(p.dir)).length;
  return `<label><input type="checkbox" id="scope-page" ${page.length&&checked===page.length?'checked':''} ${checked&&checked<page.length?'data-partial':''} ${page.length&&data.catalog?'':'disabled'}>全选本页</label>
    <button id="scope-all" ${rows.length&&data.catalog?'':'disabled'}>选择全部筛选结果（${rows.length}）</button>
    <span role="status">已选 ${selected.size} 个${hidden?`<b>（筛选外 ${hidden}）</b>`:''}</span>
    <button id="scope-clear" ${selected.size?'':'disabled'}>清空选择</button>
    <button class="primary" id="scope-batch" ${selected.size&&data.catalog?'':'disabled'}>批量调整</button>`;
}
function updateScopeSelection(){
  const toolbar=$('scope-toolbar');
  if(!toolbar)return;
  const focus=document.activeElement?.id;
  toolbar.innerHTML=scopeToolbar(sourceUI.data,scopeFiltered(sourceUI.data));
  $('scope-page').indeterminate=$('scope-page').hasAttribute('data-partial');
  document.querySelectorAll('[data-scope-pick]').forEach(el=>{el.checked=sourceUI.selected.has(el.dataset.scopePick);});
  if(focus&&toolbar.querySelector('button:focus,input:focus')===null&&$(focus)&&toolbar.contains($(focus)))$(focus).focus({preventScroll:true});
}
function sourceScope(data){
  const rows=scopeFiltered(data);
  const eligible=data.projects.filter(p=>scopeMatchesGroup(data,p));
  const inactive=eligible.filter(scopeOff).length, review=eligible.filter(scopeReview).length;
  const repos=new Map();
  for(const p of eligible)if(p.common)repos.set(p.common,(repos.get(p.common)||0)+1);
  const choices={'':'全部仓库'};
  const names=[...repos].map(([common])=>scopeRepo({common}));
  for(const [common,n] of [...repos].sort((a,b)=>b[1]-a[1])){
    const name=scopeRepo({common});
    choices[common]=(names.indexOf(name)===names.lastIndexOf(name)?name:common)+'（'+n+'）';
  }
  sourceUI.page=Math.min(sourceUI.page,Math.max(0,Math.ceil(rows.length/12)-1));
  const start=sourceUI.page*12;
  return panel('保护范围',`盘点 ${eligible.length} 个目录，涉及 ${repos.size} 个 Git 仓库。发布工作树和临时副本默认不备份，可单独开启保护。`,
    backupGroupPanel(data,eligible)+`<div class="scope-summary">${[['active','保护中',eligible.length-inactive],['off','未启用保护',inactive],['review','需核对',review]].map(([k,label,n])=>
      `<button data-scope-group="${k}" aria-pressed="${sourceUI.filter===k}">${label} ${n}</button>`).join('')}</div>`+
    `<div class="source-actions scope-tools scope-filters"><input type="search" id="source-query" aria-label="搜索工作目录" placeholder="搜索项目、目录或分支" value="${esc(sourceUI.query)}">${scopeSelect('scope-repository','所属仓库',choices,sourceUI.repository)}${scopeSelect('scope-category','目录类型',{'':'全部类型',...scopeCategories},sourceUI.category)}${protectionFilters()}<button id="scope-global" ${data.catalog?'':'disabled'}>全局排除规则（${data.exclusions?.length||0}）</button></div>
    <div id="scope-toolbar">${scopeToolbar(data,rows)}</div>`+
    '<div class="scope-list">'+table(['工作目录','保护策略与内容','双盘备份与验证','操作'],rows.slice(start,start+12).map(p=>{
      const pairs=sourceDisks.map(d=>sourcePair(p,d)),off=scopeOff(p),t=p.totals;
      const action=`data-dir="${esc(p.dir)}" ${data.catalog?'':'disabled'}`;
      return `<tr><td><label class="scope-pick"><input type="checkbox" data-scope-pick="${esc(p.dir)}" aria-label="选择 ${esc(p.dir)}" ${sourceUI.selected.has(p.dir)?'checked':''} ${data.catalog?'':'disabled'}><strong>${esc(scopeTitle(p))}</strong></label>${(p.registered_projects||[]).map(item=>`<small><a href="#projects/detail/${esc(item.id)}/source">${esc(item.name)} · ${esc(item.id)}</a></small>`).join('')}<small>${esc(p.dir)}</small><small>${p.common?esc(scopeRepo(p))+' · ':''}${scopeCategories[scopeType(p)]||'待分类'} · ${esc(p.branch)} ${esc(p.head.slice(0,10))}</small>
        ${p.changed==null?'':`<small>${p.remote?'已配置远端':'未配置远端'} · 修改 ${p.changed} · ${p.remote?'待推送':'本地提交'} ${p.ahead??'—'}</small>`}</td>
        <td>${badge(scopeModeName(p),off?'warn':'good')}${t?`<small>${t.count} 项 · ${scopeSize(t.size)}${t.skipped?' · 已排除 '+t.skipped+' 项':''}</small>`:''}
        ${scopeReview(p)?'<small class="scope-warn">请核对本地改动或远端状态</small>':''}${p.selected?'<small>限管理员指定文件</small>':''}${t?.types.log?`<small class="scope-warn">含 ${t.types.log[0]} 个日志文件</small>`:''}${p.incomplete?'<small class="scope-warn">部分文件不可用</small>':''}</td>
        <td>${off?'不再写入新快照':pairs.map((r,i)=>`<small>盘${i+1} · ${r?(sourceLate(r)?'已过期':sourceTime(r.finished)):data.latest[sourceDisks[i]]?.paths.includes(p.dir)?'待按新规则备份':'未保护'}</small>`).join('')+`<small>最新已验证 ${pairs.filter(sourceVerified).length} / 2</small>`}<small>曾恢复 ${sourceDisks.filter(d=>sourceLastDrill(d,p.dir)).length} / 2 盘</small></td>
        <td><div class="scope-buttons"><button data-scope-content ${action}>查看内容</button><button data-scope-edit ${action}>调整策略</button><button data-source-open="history" data-project-path="${esc(p.dir)}">查看快照</button></div></td></tr>`;
    }))+'</div>'+
    `<div class="source-actions"><button data-source-delta="-1" ${start?'':'disabled'}>上一页</button><span>${rows.length?start+1:0}–${Math.min(start+12,rows.length)} / ${rows.length}</span><button data-source-delta="1" ${start+12>=rows.length?'disabled':''}>下一页</button></div>`)+
    (data.missing.length?`<details class="source-events"><summary>${data.missing.length} 个未纳入路径 · 请核对失效目录或权限</summary>${table(['路径'],data.missing.map(p=>`<tr><td>${esc(p)}</td></tr>`))}</details>`:'');
}
function openBatchScope(){
  if($('scope-batch-dialog')||!sourceUI.selected.size)return;
  const d=sourceUI.data, indices=[];
  d.projects.forEach((p,i)=>{if(sourceUI.selected.has(p.dir))indices.push(i);});
  if(!indices.length||indices.length!==sourceUI.selected.size)return;
  const actions={'':'请选择操作',paused:'暂停保护',excluded:'永久排除',resume:'恢复保护'};
  const dlg=document.createElement('dialog');
  dlg.id='scope-batch-dialog';
  dlg.setAttribute('aria-labelledby','batch-title');
  dlg.innerHTML=`<div class="detail-head"><h2 id="batch-title">批量调整 · ${indices.length} 个目录</h2><button id="batch-cancel">取消</button></div>
    <div class="scope-tools">${scopeSelect('batch-action','批量操作',actions,'')}<button id="batch-preview" disabled>预览影响</button></div>
    <p id="batch-hint">仅更新所选目录的后续双盘备份。保留原文件、历史快照和其他工作树需要的 Git 历史。</p>
    <div id="batch-summary" role="status"></div><div id="batch-items"></div>
    <label id="batch-warning" hidden><input type="checkbox" id="batch-reviewed"><span></span></label>
    <div id="batch-error" role="alert"></div>
    <div class="dialog-actions"><button class="primary" id="batch-save" disabled>确认保存</button></div>`;
  document.body.append(dlg);
  let ready=null,serial=0,saving=false;
  const el=k=>dlg.querySelector('#batch-'+k);
  const check=()=>{el('save').disabled=!ready||saving||(!el('warning').hidden&&!el('reviewed').checked);};
  function list(changes=null){
    const byIndex=new Map((changes||[]).map(c=>[c.index,c]));
    const order=[...indices].sort((a,b)=>Number(!!byIndex.get(b)?.risk)-Number(!!byIndex.get(a)?.risk));
    el('items').innerHTML=table(['所选目录','保护方式','工作文件'],order.map(i=>{
      const p=d.projects[i],c=byIndex.get(i),t=p.totals;
      const warnings=[p.changed>0?'本地修改 '+p.changed:'',p.ahead>0?'本地提交 '+p.ahead:'',!p.remote?'无远端记录':'',p.incomplete?'部分文件缺失':''].filter(Boolean);
      return `<tr><td><strong>${esc(scopeTitle(p))}</strong><small>${esc(p.dir)}</small>${c?.risk?`<b>${esc(warnings.join(' · '))}</b>`:''}</td>
        <td>${scopeModeName(p)}${c?' → '+scopeModes[c.mode]:changes?' · 不变':''}</td>
        <td>${t.count}${c?' → '+c.count:''} 项<small>${scopeSize(t.size)}${c?' → '+scopeSize(c.size):''}</small></td></tr>`;
    }));
  }
  function reset(){
    serial++;ready=null;check();el('warning').hidden=true;el('reviewed').checked=false;
    el('summary').textContent='';el('error').textContent='';
    const mode=el('action').value;
    el('preview').disabled=!mode;el('save').textContent='确认保存';
    el('hint').textContent=({paused:'已永久排除的目录保持不变。暂停后需手动恢复。',excluded:'重新扫描后仍会排除这些目录，重新保护需手动恢复。',resume:'恢复暂停或排除前的保护方式，保留各目录自己的文件规则。'})[mode]||'请选择操作，再预览每个目录的变化。';
    el('hint').textContent+=' 只影响后续双盘备份，保留原文件、历史快照和其他工作树需要的 Git 历史。';
    list();
  }
  dlg.oncancel=e=>{if(saving)e.preventDefault();};
  dlg.onclose=()=>{serial++;dlg.remove();$('scope-batch')?.focus({preventScroll:true});};
  el('cancel').onclick=()=>dlg.close();
  el('action').onchange=reset;
  el('reviewed').onchange=check;
  el('preview').onclick=async()=>{
    reset();
    const token=serial, operation=el('action').value;
    const payload={indices,operation,revision:d.revision,catalog:d.catalog};
    el('preview').disabled=true;el('summary').textContent='正在核对所选目录…';
    try{
      const r=await api('source-protection/scope-preview',payload);
      if(token!==serial||!dlg.open)return;
      list(r.changes);
      const n=r.changes.length,risk=r.changes.filter(c=>c.risk).length;
      const count=r.changes.reduce((v,c)=>v+Math.abs(c.count-d.projects[c.index].totals.count),0);
      const bytes=r.changes.reduce((v,c)=>v+Math.abs(c.size-d.projects[c.index].totals.size),0);
      el('summary').textContent=`将调整 ${n} 个，保持不变 ${indices.length-n} 个。${operation==='resume'?'增加':'减少'} ${count} 项 · ${scopeSize(bytes)}（工作文件逻辑大小）`;
      if(r.blocked.length)el('error').textContent='请调整所选范围，无法清空有效保护。'+r.blocked.join('、');
      else if(!n)el('error').textContent='所选目录无需变更。';
      else if(!d.writable)el('error').textContent='当前仅可预览。请在调度空闲且有权限时刷新重试。';
      else{
        ready={...payload,preview:r.preview};
        el('save').textContent=`确认${actions[operation]} ${n} 个目录`;
        if(risk){
          el('warning').hidden=false;
          el('warning').querySelector('span').textContent=`我已核对置顶的 ${risk} 个目录，了解本地修改、未推送提交或缺少远端记录的风险。`;
        }
      }
    }catch(e){if(token===serial){el('summary').textContent='';el('error').textContent=e.message;}}
    finally{if(token===serial){el('preview').disabled=false;check();}}
  };
  el('save').onclick=async()=>{
    if(!ready||saving||el('save').disabled)return;
    saving=true;
    for(const field of dlg.querySelectorAll('button,input,select'))field.disabled=true;
    try{
      const r=await api('source-protection/scope',{...ready,reviewed:el('reviewed').checked,confirmation:'确认保存'});
      if(!dlg.isConnected)return;
      dlg.close();sourceUI.selected.clear();updateScopeSelection();await loadProtection();
      notice(`已调整 ${r.count} 个目录的保护方式。`);
    }catch(e){
      for(const field of dlg.querySelectorAll('button,input,select'))field.disabled=false;
      reset();el('error').textContent=e.message;
    }finally{saving=false;}
  };
  reset();dlg.showModal();el('action').focus();
}
document.addEventListener('click',e=>{
  if(e.target.dataset?.scopeGroup){
    sourceUI.category='';sourceUI.repository='';sourceUI.page=0;sourceUI.query='';sourceUI.filter=e.target.dataset.scopeGroup;
    renderProtection();return;
  }
  if(e.target.id==='scope-batch')openBatchScope();
  if(e.target.id==='scope-clear'){sourceUI.selected.clear();updateScopeSelection();}
  if(e.target.id==='scope-all'){
    for(const p of scopeFiltered(sourceUI.data))sourceUI.selected.add(p.dir);
    updateScopeSelection();
  }
});
document.addEventListener('change',e=>{
  const input=e.target;
  if(input.id==='scope-team'){setScopeTeam(input.value);renderProtection();return;}
  if(input.id==='scope-repository'){sourceUI.repository=input.value;sourceUI.page=0;renderProtection();return;}
  if(input.id!=='scope-page'&&!input.hasAttribute('data-scope-pick'))return;
  const start=sourceUI.page*12;
  const paths=input.id==='scope-page'?scopeFiltered(sourceUI.data).slice(start,start+12).map(p=>p.dir):[input.dataset.scopePick];
  for(const path of paths)input.checked?sourceUI.selected.add(path):sourceUI.selected.delete(path);
  updateScopeSelection();
});
function sourceBusiness(data){
  const b=data.business;
  if(!b)return panel('数据库与业务文件','独立于源码备份','<p class="panel-body">尚无可用的盘点记录，保护情况待核对。</p>');
  const choices={'':'全部类型'};
  for(const r of b.rows)choices[r.kind]=r.kind;
  const rows=b.rows.filter(r=>(!sourceUI.businessKind||r.kind===sourceUI.businessKind)&&r.name.toLowerCase().includes(sourceUI.businessQuery.toLowerCase()));
  return panel('数据库与业务文件',`只读盘点于 ${sourceTime(b.checked)} · ${rows.length} 项。覆盖已识别的容器、挂载和管理库，按实例统计。`,
    '<p class="panel-body">源码快照只保护项目文件。业务库、上传文件、对象存储需要独立备份。一次导出或成功回执无法证明可恢复。这里不执行备份，也不实时探测服务。</p>'+
    `<div class="source-actions scope-tools"><input id="business-query" type="search" aria-label="按实例查找" placeholder="搜索实例" value="${esc(sourceUI.businessQuery)}">${scopeSelect('business-kind','数据类型',choices,sourceUI.businessKind)}</div>`+
    '<div class="scope-list business-list">'+table(['实例','数据与挂载位置','备份证据'],rows.map(r=>`<tr><td>${esc(r.name)}<small>${esc(({running:'运行中',exited:'已停止',native:'宿主机'})[r.state]||r.state)}</small></td><td>${esc(r.kind)}<small>${esc(r.storage)}</small></td><td>${esc(r.evidence)}${r.at?`<small>${sourceTime(r.at)}</small>`:''}</td></tr>`))+'</div>');
}
function openScopeDialog(button){
  if($('scope-dialog'))return;
  const d=sourceUI.data, global=button.id==='scope-global', editing=global||button.hasAttribute('data-scope-edit');
  const p=global?null:d.projects.find(x=>x.dir===button.dataset.dir);
  if(!global&&!p)return;
  const dlg=document.createElement('dialog'),rule=global?{exclude:d.exclusions}:p.policy;
  dlg.id='scope-dialog';
  dlg.setAttribute('aria-labelledby','scope-title');
  const title=global?'全局排除规则':editing?'调整保护策略':'查看备份内容';
  const modeOptions=['copy','release'].includes(p?.category)?{default_off:'按类型默认（不保护）',...scopeModes}:scopeModes;
  const why={default_off:'默认不保护',global:'全局排除',local:'目录排除',outside:'未选中',paused:'已暂停',excluded:'永久排除'};
  const fields=editing?`<div id="scope-fields">${global?'':`
    <label>保护方式${scopeSelect('scope-mode','保护方式',modeOptions,rule.mode)}</label>
    <label id="scope-include-wrap">仅纳入以下匹配项<textarea id="scope-include" rows="3" placeholder="src/&#10;README.md">${esc(rule.include.join('\n'))}</textarea></label>`}
    <label id="scope-exclude-wrap">${global?'所有目录的排除项':'本目录额外排除项'}<textarea id="scope-exclude" rows="3" placeholder="*.log&#10;logs/&#10;uploads/">${esc(rule.exclude.join('\n'))}</textarea></label>
    <small id="scope-help"></small></div>`:'';
  dlg.innerHTML=`<div class="detail-head"><h2 id="scope-title">${title}</h2><button id="scope-close">关闭</button></div>
    <strong>${esc(global?'所有当前和后续发现的工作目录':p.dir)}</strong>
    <p>按 ${sourceTime(d.scanned)} 的盘点预览下次备份。${editing?'保存只影响后续双盘备份，不删除文件和历史快照。':'实际历史记录见「查看快照」。'}</p>
    ${fields}
    <div id="scope-meta">私有文件只展示统计。${p?.selected?'运行目录仅可缩小管理员指定的范围。':''}${p?.gitSize!=null?'关联 Git 库 '+scopeSize(p.gitSize)+'，单独计量。':''}有工作树仍受保护时，共用 Git 历史继续保存，可能包含排除文件的旧版本。${global?'':'规则只作用于当前目录，嵌套项目独立设置。'}</div>
    <div id="scope-result" aria-live="polite"></div>
    ${global?'':`<div class="scope-tools" id="scope-filters" hidden><input type="search" maxlength="240" id="scope-search" aria-label="按相对路径查找" placeholder="搜索文件后回车">
      ${scopeSelect('scope-kind','文件类型',{'':'全部可见类型',...Object.fromEntries(Object.entries(scopeKinds).filter(([k])=>k!=='private'))},'')}
      ${scopeSelect('scope-status','是否纳入',{'':'全部候选',in:'已纳入',out:'已排除'},'')}
      <button id="scope-find">查找</button></div>`}
    <div id="scope-files"></div><p id="scope-error" role="alert"></p>
    <div class="dialog-actions">${editing?`<button id="scope-preview">预览影响</button><button class="primary" id="scope-save" disabled>确认保存</button>`:''}</div>`;
  document.body.append(dlg);
  let sequence=0,ready=null,saving=false;
  const field=id=>dlg.querySelector('#scope-'+id);
  const lines=id=>field(id).value.split('\n').map(s=>s.trim()).filter(Boolean);
  const requestBody=()=>({
    path:p?.dir||'',revision:d.revision,catalog:d.catalog,
    policy:!editing?rule:global?{exclude:lines('exclude')}:field('mode').value==='default_off'?
      {mode:'default_off',include:[],exclude:[]}:{mode:field('mode').value,include:lines('include'),exclude:lines('exclude')}
  });
  function invalidate(){
    sequence++;ready=null;
    field('save').disabled=true;
    field('result').textContent='修改后请先预览影响。';
    field('files').textContent='';field('error').textContent='';
    if(!global)field('filters').hidden=true;
    const mode=field('mode')?.value,off=['paused','excluded','default_off'].includes(mode);
    if(!global)field('include-wrap').hidden=mode!=='only';
    field('exclude-wrap').hidden=off;
    field('help').textContent=mode==='default_off'?'发布工作树和临时副本默认不备份。保存此选项会清除本目录的单独规则。选择自动保护或仅选文件即可纳入。':off?(mode==='paused'?'暂停后保留原规则，手动改回自动或仅选文件后恢复。':'重新扫描仍会排除该路径。要重新保护，须在这里手动改回。'):
      '每行一条，区分大小写。*.log 匹配各层日志，logs/ 匹配同名目录，src/ui/ 匹配指定子目录。* 和 ? 不跨目录。仅在安全候选范围内匹配，全局和目录排除优先。'+
      (mode==='only'?'未匹配的源码和私有配置也会跳过。':'已跟踪的日志、媒体也可在这里排除。');
  }
  async function preview(page=0){
    const request=requestBody(),token=++sequence;
    ready=null;
    if(editing)field('save').disabled=true;
    field('result').textContent='正在计算范围…';field('error').textContent='';field('files').textContent='';
    try{
      const result=await api('source-protection/scope-preview',{...request,page,kind:field('kind')?.value||'',status:field('status')?.value||'',query:field('search')?.value||''});
      if(token!==sequence||!dlg.open)return;
      const t=result.totals;
      if(global){
        field('result').textContent=`${result.affected.length} 个目录将改变。排除规则也适用于后续发现的工作文件。`;
        if(result.affected.length)field('files').innerHTML=table(['工作目录','调整前 → 后','调整后大小'],result.affected.map(([path,a,b,size])=>`<tr><td>${esc(path)}</td><td>${a} → ${b}</td><td>${scopeSize(size)}</td></tr>`));
      }else{
        field('result').innerHTML=`<strong>${editing?'原 '+result.before.count+' 项 → ':''}纳入 ${t.count} 项 · ${scopeSize(t.size)}</strong>　排除 ${t.skipped} 项 · ${scopeSize(t.skippedSize)}<div class="scope-breakdown">${Object.entries(t.types).map(([k,[n,size]])=>`<span>${scopeKinds[k]} ${n} · ${scopeSize(size)}</span>`).join('')}</div>`;
        field('filters').hidden=false;
        field('files').innerHTML=table(['相对路径','类型与大小','结果'],result.files.map(([name,size,k,reason])=>`<tr><td>${esc(name)}</td><td>${scopeKinds[k]} · ${scopeSize(size)}</td><td>${why[reason]||'纳入'}</td></tr>`))+
          `<div class="scope-pages"><button id="scope-prev" ${page?'':'disabled'}>上一页</button>${result.found?1+page*30:0}–${Math.min(result.found,(page+1)*30)} / ${result.found}<button id="scope-next" ${(page+1)*30>=result.found?'disabled':''}>下一页</button></div>`;
        field('prev').onclick=()=>preview(page-1);field('next').onclick=()=>preview(page+1);
      }
      if(!editing)return;
      if(result.blocked.length)field('error').textContent='规则会清空目录，请重新调整或明确暂停。'+result.blocked.join('、');
      else if(!d.writable)field('error').textContent='当前只能预览，请在调度空闲且有操作权限时刷新后保存。';
      else {ready=request;field('save').disabled=false;}
    }catch(ex){if(token===sequence){field('result').textContent='';field('error').textContent=ex.message;}}
  }
  dlg.onclose=()=>{sequence++;dlg.remove();if(button.isConnected)button.focus({preventScroll:true});};
  dlg.oncancel=e=>{if(saving)e.preventDefault();};
  field('close').onclick=()=>dlg.close();
  if(editing){
    field('fields').oninput=invalidate;
    field('preview').onclick=()=>preview();
    field('save').onclick=async()=>{
      if(!ready||saving||JSON.stringify(ready)!==JSON.stringify(requestBody()))return;
      saving=true;
      dlg.querySelectorAll('button,input,textarea,select').forEach(b=>b.disabled=true);
      try{
        await api('source-protection/scope',{...ready,confirmation:'确认保存'});
        dlg.close();await loadProtection();notice('保护范围已保存，将在下一次备份时应用。');
      }catch(ex){
        dlg.querySelectorAll('button,input,textarea,select').forEach(b=>b.disabled=false);
        invalidate();field('error').textContent=ex.message;
      }finally{saving=false;}
    };
    invalidate();
  }
  if(!global){
    field('find').onclick=()=>preview();
    field('search').onkeydown=e=>{if(e.key==='Enter')preview();};
    field('kind').onchange=field('status').onchange=()=>preview();
  }
  dlg.showModal();
  if(!editing)preview();
}
document.addEventListener('click',e=>{
  const button=e.target.closest('[data-scope-content],[data-scope-edit],#scope-global');
  if(button)openScopeDialog(button);
});
function sourceStorage(d){
  return table(['存储','最近成功','可用容量','最新快照','最近恢复通过'],sourceDisks.map((k,i)=>{
    const r=d.latest[k],proof=sourceLastDrill(k);
    return `<tr><td><strong>Backup${i+1}</strong><small>/mnt/${k} · ${i?'每日':'每小时'}</small></td><td>${sourceTime(r?.finished)}${sourceLate(r)?badge('过期','warn'):''}</td><td>${r?(r.free/2**30).toFixed(1)+' GiB':'—'}</td><td>${r?r.count.toLocaleString()+' 项':'—'}<small>${sourceVerified(r)?badge('已验证','good'):r?'待演练':'尚无快照'}</small></td><td>${sourceTime(proof?.at)}<small>${esc(proof?.snapshots.source.slice(0,12)||'')}</small></td></tr>`;
  }));
}
function renderProtection(){
  const d=sourceUI.data,v=moduleViews['source-protection'];
  let body='',alert=sourceUI.error;
  if(!d?.connected){
    body=`<div class="empty">${sourceUI.loading?'正在读取保护记录…':'未接入备份任务。请核对 Home 采集与执行计划。'}<button data-source-refresh>重新读取</button></div>`;
  }else{
    const n=d.projects.filter(p=>!scopeOff(p)).length,missing=d.projects.filter(p=>sourceFilter(p,'missing')).length;
    const late=d.projects.filter(p=>sourceFilter(p,'late')).length;
    const verified=d.projects.filter(p=>!scopeOff(p)&&sourceDisks.every(k=>sourceLastDrill(k,p.dir))).length;
    alert=[alert,d.deferred?'任务延后 · '+d.deferred.reason+'，约 5 分钟后复查':'',...Object.entries(d.errors).map(([k,e])=>k+' · '+e),d.pending?'已登记隔离恢复，等待执行':'',
      (d.temporary||[]).some(r=>r.status==='review')?'有临时文件待核对，请查看恢复验证中的临时文件与回收':'',!d.enabled?'自动计划未启用':'',d.enabled&&!d.running&&Date.now()/1000-d.heartbeat>900?'调度心跳已过期':'',
      missing?missing+' 个目录缺少双盘快照':'',late?late+' 个目录的备份已过期':''].filter(Boolean).join('　');
    if(v==='overview'){
      const cards=[['已双盘保存',n-missing,'scope'],['未双盘保护',missing,'scope','missing'],['异常任务',Object.keys(d.errors).length,'schedule'],['两盘均曾恢复',verified,'verify']];
      body=`<div class="kpis">${cards.map(([title,value,key,filter])=>`<button class="kpi" data-source-open="${key}" data-source-filter="${filter||'active'}"><span>${title}</span><strong>${value}</strong></button>`).join('')}</div>`+
        panel('外置盘备份','按工作目录统计。新快照需单独演练，历史恢复结果仍保留。',sourceStorage(d))+
        panel('需要处理','',`<div class="source-actions">${d.projects.some(scopeReview)?`<button data-source-open="scope" data-source-filter="review">核对 ${d.projects.filter(scopeReview).length} 个未保护目录</button>`:''}<button data-source-open="scope">核对 ${d.missing.length} 个未纳入路径</button><button data-source-open="scope" data-source-filter="local">查看无远端目录</button><button data-source-open="history">查找历史快照</button></div>`);
    }
    if(v==='scope')body=sourceScope(d);
    if(v==='business')body=sourceBusiness(d);
    if(v==='storage')body=panel('备份存储','每盘独立保存源码和私有配置。仅任务执行时核对挂载与仓库身份，刷新页面不会唤醒硬盘。',sourceStorage(d));
    if(v==='schedule')body=panel('备份计划','北京时间 · 最近心跳 '+sourceTime(d.heartbeat),table(['任务','计划窗口','最近结果'],[
      ['Backup1',d.settings.hourly?'每小时整点后':'已暂停',sourceTime(d.latest.backup1?.finished)],['Backup2',d.settings.daily?'每日 '+d.settings.daily_hour+':00 后':'已暂停',sourceTime(d.latest.backup2?.finished)],['隔离演练',d.settings.monthly?'每月 2 日 05:00 后轮换':'已暂停',sourceTime(d.drills[0]?.at)]
    ].map(r=>'<tr>'+r.map(x=>'<td>'+esc(x)+'</td>').join('')+'</tr>'))+`<p class="panel-body">同一时间运行一项任务。GitHub 推送独立授权，前往 <a href="#code-sync/schedules">推送计划</a> 管理。</p>`);
    if(v==='schedule')body+=sourceEvents(d.events||[]);
    if(v==='history'){
      const records=d.history.filter(r=>(!sourceUI.disk||r.disk===sourceUI.disk)&&(!sourceUI.project||r.paths.includes(sourceUI.project)));
      body=panel('历史快照','每一行对应同一轮的源码和私有配置。恢复时创建全新隔离目录，不覆盖开发中的文件。',
        `<div class="source-actions"><select id="source-disk" aria-label="筛选磁盘">${['',...sourceDisks].map(k=>`<option value="${k}" ${sourceUI.disk===k?'selected':''}>${k||'全部磁盘'}</option>`).join('')}</select>${sourceUI.project?`<button data-source-all>${esc(sourceUI.project)} ×</button>`:''}</div>`+
        table(['时间 / 来源','源码 / 私有快照','条目','操作'],records.map(r=>`<tr><td>${sourceTime(r.finished)}<small>${esc(r.disk)}</small></td><td>${esc(r.snapshots.source.slice(0,12))}<small>${esc(r.snapshots.private.slice(0,12))}</small></td><td>${r.count}<small>${sourceVerified(r)?badge('恢复通过','good'):'待演练'}</small></td><td><button data-source-restore="${esc(r.snapshots.source)}" ${d.writable&&!d.pending?'':'disabled'}>恢复到独立目录</button></td></tr>`))+
        (!d.writable?'<p class="panel-body">仅管理员在任务空闲、调度正常时可发起恢复。</p>':''));
    }
    if(v==='verify')body=sourceVerify(d);
    if(v==='retention')body=panel('保留策略','保留已验证的版本与每个目录的最近副本。仅预览可见记录，不自动删除。',table(['磁盘','每小时','每日','每周','每月','预留 / 待核对'],sourceDisks.map((k,i)=>`<tr><td>Backup${i+1}</td><td>${i?'—':d.settings.hours}</td><td>${d.settings.days}</td><td>${d.settings.weeks}</td><td>${d.settings.months}</td><td>${d.preview[k].kept} / ${d.preview[k].review}</td></tr>`)));
    if(v==='retention'){
      const candidates=d.history.filter(r=>d.preview[r.disk]?.candidates?.includes(r.snapshots.source));
      body+='<details class="source-events"><summary>待核对的快照（'+candidates.length+'）</summary>'+
        table(['来源','备份时间','源码快照'],candidates.map(r=>'<tr><td>'+esc(r.disk)+'</td><td>'+sourceTime(r.finished)+'</td><td>'+esc(r.snapshots.source.slice(0,12))+'</td></tr>'))+'</details>';
    }
    if(['schedule','retention'].includes(v))body+='<div class="source-actions"><button id="edit-source-settings" '+(d.writable?'':'disabled')+'>调整计划与保留份数</button>'+(d.writable?'':'调度未就绪、执行中或当前无操作权限')+'</div>';
  }
  $('content').innerHTML=`<div class="source-view"><div class="intro"><p class="muted">北京时间 · 工作目录检查 ${sourceTime(d?.scanned)}${d?.running?' · 正在执行 '+esc(d.running):''}</p><button data-source-refresh>刷新记录</button></div>${alert?`<div class="resource-alert" role="alert">${esc(alert)}</div>`:''}${verticalTabs('source-protection','源码备份分区',Object.entries(protectionTabs).map(([key,label])=>({key,label})),v,body)}</div>`;
  if($('scope-page'))$('scope-page').indeterminate=$('scope-page').hasAttribute('data-partial');
  const active=$('view-source-protection-'+v);
  if(active&&innerWidth<=720)active.parentElement.scrollLeft=Math.max(0,active.offsetLeft-active.parentElement.offsetLeft-12);
}
function sourceConfirm(id){
  const rec=sourceUI.data.history.find(r=>r.snapshots.source===id);
  if(!rec||$('source-restore-dialog'))return;
  const dlg=document.createElement('dialog');
  dlg.id='source-restore-dialog';
  dlg.innerHTML=`<form><h2>确认隔离恢复</h2><p>${esc(rec.disk)} · ${sourceTime(rec.finished)}</p><p>将整份快照及私有配置恢复至受限的新目录，包含 ${rec.count} 个条目。不会覆盖原项目。手动恢复副本保留至你在「恢复验证」中确认回收。</p><label>输入快照前 12 位 <code>${esc(id.slice(0,12))}</code><input required autocomplete="off" name="code"></label><p role="alert"></p><div class="dialog-actions"><button type="button">取消</button><button class="primary" type="submit">确认恢复</button></div></form>`;
  document.body.append(dlg);
  dlg.onclose=()=>dlg.remove();
  dlg.querySelector('button').onclick=()=>dlg.close();
  dlg.querySelector('form').onsubmit=async e=>{
    e.preventDefault();if(sourceUI.pending)return;
    const confirmation=dlg.querySelector('input').value;
    const error=dlg.querySelector('[role=alert]');
    if(confirmation!==id.slice(0,12)){error.textContent='快照编号不匹配。';return;}
    sourceUI.pending=true;
    try{await api('source-protection/restore',{snapshot:id,confirmation});dlg.close();await loadProtection();}
    catch(ex){error.textContent=ex.message;}finally{sourceUI.pending=false;}
  };
  dlg.showModal();
}
document.addEventListener('click',e=>{
  const a=e.target.closest('[data-protect-dir], [data-source-open], [data-source-delta], [data-source-restore], [data-source-refresh], [data-source-all], [data-source-diff]')?.dataset;
  if(!a)return;
  if(a.protectDir!==undefined){sourceUI.team='';sourceUI.category='';sourceUI.repository='';sourceUI.query=a.protectDir;sourceUI.filter='all';sourceUI.page=0;return;}
  if(a.sourceOpen){
    if(a.sourceOpen==='scope'){sourceUI.category='';sourceUI.repository='';sourceUI.filter=a.sourceFilter||'active';sourceUI.query='';sourceUI.page=0;}
    if(a.sourceOpen==='history'){sourceUI.project=a.projectPath||'';sourceUI.disk='';}
    selectViewModule('source-protection',a.sourceOpen);
  }
  if(a.sourceDelta){sourceUI.page+=Number(a.sourceDelta);renderProtection();}
  if(a.sourceRestore)sourceConfirm(a.sourceRestore);
  if(a.sourceDiff!==undefined)sourceDiff(Number(a.sourceDiff));
  if(a.sourceRefresh!==undefined)loadProtection();
  if(a.sourceAll!==undefined){sourceUI.project='';renderProtection();}
});
document.addEventListener('change',e=>{
  if(e.target.id==='scope-category'){sourceUI.category=e.target.value;sourceUI.page=0;renderProtection();}
  if(e.target.id==='business-kind'){sourceUI.businessKind=e.target.value;renderProtection();}
  if(e.target.id==='source-filter'){sourceUI.filter=e.target.value;sourceUI.page=0;renderProtection();}
  if(e.target.id==='source-disk'){sourceUI.disk=e.target.value;renderProtection();}
  if(e.target.id==='source-repo-filter'){sourceUI.repoFilter=e.target.value;renderCodeSync();}
});
document.addEventListener('input',e=>{
  if(e.target.id==='business-query'){
    sourceUI.businessQuery=e.target.value;const pos=e.target.selectionStart;renderProtection();
    $('business-query').focus();$('business-query').setSelectionRange(pos,pos);return;
  }
  if(e.target.id!=='source-query')return;
  sourceUI.query=e.target.value;const cursor=e.target.selectionStart;sourceUI.page=0;
  renderProtection();$('source-query').focus();$('source-query').setSelectionRange(cursor,cursor);
});

document.addEventListener('click',e=>{
  if(e.target.id!=='edit-source-settings'||$('source-settings-dialog'))return;
  const previous=sourceUI.data.settings;
  const dlg=document.createElement('dialog');
  dlg.id='source-settings-dialog';
  dlg.innerHTML=`<form><h2>调整计划与保留份数</h2>
    ${[['hourly','Backup1 每小时'],['daily','Backup2 每天'],['monthly','每月恢复验证']].map(([k,title])=>`<label><input type="checkbox" name="${k}" ${previous[k]?'checked':''}>${title}</label>`).join('')}
    ${[['daily_hour','每日开始时间（北京时间，小时）'],['hours','小时版本'],['days','每日版本'],['weeks','每周版本'],['months','每月版本']].map(([k,title])=>`<label>${title}<input type="number" required min="${k==='daily_hour'?0:1}" max="${k==='daily_hour'?23:365}" value="${previous[k]}" name="${k}"></label>`).join('')}
    <p>取消勾选将暂停相应自动保护。保留份数用于预览，不会删除已有快照。</p>
    <p role="alert"></p><div class="dialog-actions"><button type="button">取消</button><button type="submit" class="primary">保存计划</button></div></form>`;
  document.body.append(dlg);dlg.onclose=()=>dlg.remove();dlg.querySelector('button').onclick=()=>dlg.close();
  dlg.querySelector('form').onsubmit=async event=>{
    event.preventDefault();if(sourceUI.pending)return;
    const form=new FormData(event.currentTarget),settings={};
    for(const [k,v] of Object.entries(previous))settings[k]=typeof v==='boolean'?form.has(k):Number(form.get(k));
    sourceUI.pending=true;
    try{await api('source-protection/settings',{settings,previous,confirmation:'保存计划'});dlg.close();await loadProtection();notice('源码备份计划已保存。');}
    catch(ex){dlg.querySelector('[role=alert]').textContent=ex.message;}
    finally{sourceUI.pending=false;}
  };
  dlg.showModal();
});
