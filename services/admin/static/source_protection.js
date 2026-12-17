'use strict';
const sourceUI={data:null,error:'',loading:false,epoch:0,query:'',filter:'all',repoFilter:'all',page:0,disk:'',pending:false};
const protectionTabs={overview:'备份概览',scope:'保护范围',storage:'备份存储',schedule:'备份计划',history:'历史快照',verify:'恢复验证',retention:'保留策略'};
const sourceLabels={all:'全部状态',local:'未配置远端',changed:'有未提交修改',ahead:'本机有待推送提交',missing:'未双盘保护',late:'备份已过期',failed:'恢复验证失败'};
const sourceDisks=['backup1','backup2'];
const sourceTime=stamp=>stamp?date(stamp*1000):'暂无记录';
function resetProtection(){
  Object.assign(sourceUI,{data:null,error:'',loading:false,epoch:sourceUI.epoch+1,query:'',filter:'all',repoFilter:'all',page:0,disk:'',project:'',pending:false});
  $('source-restore-dialog')?.remove();$('source-settings-dialog')?.remove();
}
async function loadProtection(){
  if(!loggedIn||sourceUI.loading)return;
  const epoch=sourceUI.epoch;
  sourceUI.loading=true;
  try{
    const d=await api('source-protection');
    if(epoch!==sourceUI.epoch)return;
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
  return rec?.paths.includes(p.dir)?rec:null;
}
function sourceLate(rec){
  return !!rec&&Date.now()/1000-rec.finished>(rec.disk==='backup1'?4500:90000);
}
function sourceVerified(rec){
  return !!rec&&sourceUI.data.drills.some(v=>v.snapshots.source===rec.snapshots.source);
}
function sourceFilter(p,key){
  const both=sourceDisks.map(d=>sourcePair(p,d));
  return key==='all'||(key==='local'&&!p.remote)||(key==='changed'&&p.changed>0)||
    (key==='ahead'&&p.ahead>0)||(key==='missing'&&both.some(r=>!r))||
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
  const label=rows.length?sourceDisks.map((disk,i)=>`盘${i+1} ${rows.every(x=>sourcePair(x,disk))?(rows.some(x=>sourceLate(sourcePair(x,disk)))?'过期':'已保存'):'待保护'}`).join(' · '):'未匹配保护目录';
  const details=p?`修改 ${p.changed??'—'} · 待推送 ${p.ahead??'—'} · ${sourceDisks.some(d=>sourceVerified(sourcePair(p,d)))?'已验证':'待验证'}`:'';
  return `<small><a href="#source-protection/scope" data-protect-dir="${esc(p?.dir||repo.directory||'')}">${esc(label)}</a></small><small>${esc(details)}</small>`;
}
function sourceScope(data){
  const rows=data.projects.filter(p=>sourceFilter(p,sourceUI.filter)&&p.dir.toLowerCase().includes(sourceUI.query.toLowerCase()));
  sourceUI.page=Math.min(sourceUI.page,Math.max(0,Math.ceil(rows.length/12)-1));
  const start=sourceUI.page*12;
  return panel('保护范围',`${rows.length} 个工作目录 · 待推送数依据本机的远端记录，未在线核对。`,
    `<div class="source-actions"><input type="search" id="source-query" aria-label="搜索工作目录" placeholder="项目或目录" value="${esc(sourceUI.query)}">${protectionFilters()}</div>`+
    table(['工作目录','本地状态','双盘备份','当前快照验证'],rows.slice(start,start+12).map(p=>{
      const pairs=sourceDisks.map(d=>sourcePair(p,d));
      return `<tr><td><strong>${esc(p.dir.split('/').pop())}</strong><small>${esc(p.dir)}</small><small>${esc(p.branch)} · ${esc(p.head.slice(0,10))}</small></td>
        <td>${p.remote?'已配置远端':'未配置远端'}<small>修改 ${p.changed??'—'} · 待推送 ${p.ahead??'—'}</small></td>
        <td>${pairs.map((r,i)=>`<small>盘${i+1} · ${r?(sourceLate(r)?'已过期':sourceTime(r.finished)):'未保护'}</small>`).join('')}</td>
        <td>${pairs.filter(sourceVerified).length} / 2 <button data-source-open="history" data-project-path="${esc(p.dir)}">查看快照</button></td></tr>`;
    }))+
    `<div class="source-actions"><button data-source-delta="-1" ${start?'':'disabled'}>上一页</button><span>${rows.length?start+1:0}–${Math.min(start+12,rows.length)} / ${rows.length}</span><button data-source-delta="1" ${start+12>=rows.length?'disabled':''}>下一页</button></div>`)+
    (data.missing.length?panel('未纳入目录','运行数据、失效路径及权限受限项需分别核对',table(['路径'],data.missing.map(p=>`<tr><td>${esc(p)}</td></tr>`))):'');
}
function sourceStorage(d){
  return table(['存储','最近成功','可用容量','本轮条目','验证'],sourceDisks.map((k,i)=>{
    const r=d.latest[k];
    return `<tr><td><strong>Backup${i+1}</strong><small>/mnt/${k} · ${i?'每日':'每小时'}</small></td><td>${sourceTime(r?.finished)}${sourceLate(r)?badge('过期','warn'):''}</td><td>${r?(r.free/2**30).toFixed(1)+' GiB':'—'}</td><td>${r?r.count.toLocaleString():'—'}</td><td>${sourceVerified(r)?badge('已验证','good'):'待验证'}</td></tr>`;
  }));
}
function renderProtection(){
  const d=sourceUI.data,v=moduleViews['source-protection'];
  let body='',alert=sourceUI.error;
  if(!d?.connected){
    body=`<div class="empty">${sourceUI.loading?'正在读取保护记录…':'未接入备份任务。请核对 Home 采集与执行计划。'}<button data-source-refresh>重新读取</button></div>`;
  }else{
    const n=d.projects.length,missing=d.projects.filter(p=>sourceFilter(p,'missing')).length;
    const late=d.projects.filter(p=>sourceFilter(p,'late')).length;
    const verified=d.projects.filter(p=>sourceDisks.every(k=>sourceVerified(sourcePair(p,k)))).length;
    alert=[alert,...Object.entries(d.errors).map(([k,e])=>k+' · '+e),d.running?'任务执行中 · '+d.running:'',d.pending?'已登记隔离恢复，等待执行':'',
      !d.enabled?'自动计划未启用':'',d.enabled&&!d.running&&Date.now()/1000-d.heartbeat>900?'调度心跳已过期':'',
      missing?missing+' 个目录缺少双盘快照':'',late?late+' 个目录的备份已过期':''].filter(Boolean).join('　');
    if(v==='overview'){
      const cards=[['已双盘保存',n-missing,'scope'],['未双盘保护',missing,'scope','missing'],['异常任务',Object.keys(d.errors).length,'schedule'],['双盘验证通过',verified,'verify']];
      body=`<div class="kpis">${cards.map(([title,value,key,filter])=>`<button class="kpi" data-source-open="${key}" data-source-filter="${filter||'all'}"><span>${title}</span><strong>${value}</strong></button>`).join('')}</div>`+
        panel('外置盘备份','按工作目录统计，容量取自上次成功回执。',sourceStorage(d))+
        panel('需要处理','',`<div class="source-actions"><button data-source-open="scope">核对 ${d.missing.length} 个未纳入路径</button><button data-source-open="scope" data-source-filter="local">查看无远端目录</button><button data-source-open="history">查找历史快照</button></div>`);
    }
    if(v==='scope')body=sourceScope(d);
    if(v==='storage')body=panel('备份存储','每盘独立保存源码和私有配置。仅任务执行时核对挂载与仓库身份，刷新页面不会唤醒硬盘。',sourceStorage(d));
    if(v==='schedule')body=panel('备份计划','北京时间 · 最近心跳 '+sourceTime(d.heartbeat),table(['任务','计划窗口','最近结果'],[
      ['Backup1',d.settings.hourly?'每小时整点后':'已暂停',sourceTime(d.latest.backup1?.finished)],['Backup2',d.settings.daily?'每日 '+d.settings.daily_hour+':00 后':'已暂停',sourceTime(d.latest.backup2?.finished)],['隔离演练',d.settings.monthly?'每月 2 日 05:00 后轮换':'已暂停',sourceTime(d.drills[0]?.at)]
    ].map(r=>'<tr>'+r.map(x=>'<td>'+esc(x)+'</td>').join('')+'</tr>'))+`<p class="panel-body">同一时间运行一项任务。GitHub 推送独立授权，前往 <a href="#code-sync/schedules">推送计划</a> 管理。</p>`);
    if(v==='history'){
      const records=d.history.filter(r=>(!sourceUI.disk||r.disk===sourceUI.disk)&&(!sourceUI.project||r.paths.includes(sourceUI.project)));
      body=panel('历史快照','每一行对应同一轮的源码和私有配置。恢复时创建全新隔离目录，不覆盖开发中的文件。',
        `<div class="source-actions"><select id="source-disk" aria-label="筛选磁盘">${['',...sourceDisks].map(k=>`<option value="${k}" ${sourceUI.disk===k?'selected':''}>${k||'全部磁盘'}</option>`).join('')}</select>${sourceUI.project?`<button data-source-all>${esc(sourceUI.project)} ×</button>`:''}</div>`+
        table(['时间 / 来源','源码 / 私有快照','条目','操作'],records.map(r=>`<tr><td>${sourceTime(r.finished)}<small>${esc(r.disk)}</small></td><td>${esc(r.snapshots.source.slice(0,12))}<small>${esc(r.snapshots.private.slice(0,12))}</small></td><td>${r.count}</td><td><button data-source-restore="${esc(r.snapshots.source)}" ${d.writable&&!d.pending?'':'disabled'}>恢复到独立目录</button></td></tr>`))+
        (!d.writable?'<p class="panel-body">仅管理员在任务空闲、调度正常时可发起恢复。</p>':''));
    }
    if(v==='verify')body=panel('恢复验证','逐文件核对 SHA-256、权限、Git 对象和工作树归属。',table(['恢复时间','快照','核对结果','隔离目录'],d.drills.map(r=>`<tr><td>${sourceTime(r.at)}<small>${esc(r.disk)}</small></td><td>${esc(r.snapshots.source.slice(0,12))}</td><td>${r.files} 个条目 · ${r.repositories} 份 Git 存储<small>${r.directories} 个目录</small></td><td>${esc(r.archive)}/recovered</td></tr>`)));
    if(v==='retention')body=panel('保留策略','基于可见快照预览，不自动删除。',table(['磁盘','每小时','每日','每周','每月','预留 / 待核对'],sourceDisks.map((k,i)=>`<tr><td>Backup${i+1}</td><td>${i?'—':d.settings.hours}</td><td>${d.settings.days}</td><td>${d.settings.weeks}</td><td>${d.settings.months}</td><td>${d.preview[k].kept} / ${d.preview[k].review}</td></tr>`)));
    if(['schedule','retention'].includes(v))body+='<div class="source-actions"><button id="edit-source-settings" '+(d.writable?'':'disabled')+'>调整计划与保留份数</button>'+(d.writable?'':'调度未就绪、执行中或当前无操作权限')+'</div>';
  }
  $('content').innerHTML=`<div class="source-view"><div class="intro"><p class="muted">工作目录检查 · ${sourceTime(d?.scanned)}</p><button data-source-refresh>刷新记录</button></div>${alert?`<div class="resource-alert" role="alert">${esc(alert)}</div>`:''}${verticalTabs('source-protection','源码备份分区',Object.entries(protectionTabs).map(([key,label])=>({key,label})),v,body)}</div>`;
}
function sourceConfirm(id){
  const rec=sourceUI.data.history.find(r=>r.snapshots.source===id);
  if(!rec||$('source-restore-dialog'))return;
  const dlg=document.createElement('dialog');
  dlg.id='source-restore-dialog';
  dlg.innerHTML=`<form><h2>确认隔离恢复</h2><p>${esc(rec.disk)} · ${sourceTime(rec.finished)}</p><p>将整份快照及私有配置恢复至受限的新目录，包含 ${rec.count} 个条目。不会覆盖原项目。</p><label>输入快照前 12 位 <code>${esc(id.slice(0,12))}</code><input required autocomplete="off" name="code"></label><p role="alert"></p><div class="dialog-actions"><button type="button">取消</button><button class="primary" type="submit">确认恢复</button></div></form>`;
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
  const a=e.target.closest('[data-protect-dir], [data-source-open], [data-source-delta], [data-source-restore], [data-source-refresh], [data-source-all]')?.dataset;
  if(!a)return;
  if(a.protectDir!==undefined){sourceUI.query=a.protectDir;sourceUI.filter='all';sourceUI.page=0;return;}
  if(a.sourceOpen){
    if(a.sourceOpen==='scope'){sourceUI.filter=a.sourceFilter||'all';sourceUI.query='';sourceUI.page=0;}
    if(a.sourceOpen==='history'){sourceUI.project=a.projectPath||'';sourceUI.disk='';}
    selectViewModule('source-protection',a.sourceOpen);
  }
  if(a.sourceDelta){sourceUI.page+=Number(a.sourceDelta);renderProtection();}
  if(a.sourceRestore)sourceConfirm(a.sourceRestore);
  if(a.sourceRefresh!==undefined)loadProtection();
  if(a.sourceAll!==undefined){sourceUI.project='';renderProtection();}
});
document.addEventListener('change',e=>{
  if(e.target.id==='source-filter'){sourceUI.filter=e.target.value;sourceUI.page=0;renderProtection();}
  if(e.target.id==='source-disk'){sourceUI.disk=e.target.value;renderProtection();}
  if(e.target.id==='source-repo-filter'){sourceUI.repoFilter=e.target.value;renderCodeSync();}
});
document.addEventListener('input',e=>{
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
