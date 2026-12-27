'use strict';
const systemPages={
  environment:{overview:'当前目录',storage:'存储体检',edit:'调整目录',history:'配置历史'},
  updates:{overview:'可用版本',policy:'升级策略',history:'操作记录'}
};
const areaNames={workspace:'长期源码',worktrees:'任务工作树',runtime:'运行目录',build:'构建与测试',backups:'备份根目录',migrations:'迁移归档'};
const updateActions={check:'检查更新',download:'下载并校验',install:'安装更新',rollback:'回退版本'};
const updateChannels={stable:'正式版',beta:'预发布版',development:'开发版',pinned:'指定提交'};
const updateModes={manual:'手动检查',notify:'发现更新时提示',download:'自动下载',auto:'维护时段自动安装'};
const systemTime=t=>new Date(t*1000).toLocaleString('zh-CN',{hour12:false});
function systemVersion(manifest,sha){
  const channel={beta:'Beta',stable:'正式版',development:'开发版'}[manifest?.channel];
  if(channel&&manifest.sha===sha&&Number.isSafeInteger(manifest.sequence)&&manifest.sequence>0)
    return channel+' '+manifest.sequence;
  return /^[a-f0-9]{40}$/.test(sha)?'Git '+sha.slice(0,8):'开发构建';
}
function showUpdateLink(data){
  const link=$('system-version');
  const status=data?.status;
  const installed=systemVersion(status?.installed,data?.current||snapshot?.revision);
  const candidate=data?.online&&!status.error&&status.candidate;
  const next=candidate&&systemVersion(candidate,candidate.sha);
  const label=next?'有新版本 '+next:'';
  link.hidden=false;
  link.querySelector('strong').textContent='XDocker '+installed;
  link.querySelector('span').textContent=label;
  link.classList.toggle('has-update',!!next);
  link.setAttribute('aria-label','当前版本 '+installed+'，'+(label||'查看系统更新'));
  document.querySelector('[data-tab="updates"]').classList.toggle('has-update',!!next);
}
// Other pages only read local status. Never trigger a release check or disrupt their connection state.
async function refreshUpdateLink(force){
  const s=systemState.updates;
  if(s.busy||s.readingLink||!loggedIn)return;
  const revision=snapshot?.revision;
  if(!force&&s.linkRevision===revision&&Date.now()-s.linkAt<60000)return;
  s.readingLink=true;
  const generation=s.generation;
  try{
    const data=await requestJSON('/api/resources/system-updates');
    if(s!==systemState.updates||!loggedIn||generation!==s.generation)return;
    s.linkAt=Date.now();s.linkRevision=revision;
    s.headerChanged=!!s.data;
    showUpdateLink(data);
  }catch{
    if(s===systemState.updates&&loggedIn&&generation===s.generation){
      s.linkAt=Date.now();s.linkRevision=revision;
      showUpdateLink(null);
    }
  }finally{s.readingLink=false;}
}
let systemState;
function resetSystemSettings(){
  clearTimeout(systemState?.updates.timer);
  systemState={environment:{},updates:{generation:0}};
  $('system-version').hidden=true;
  document.querySelector('[data-tab="updates"]').classList.remove('has-update');
}
resetSystemSettings();
const systemButton=(id,label,disabled=false,primary=false)=>`<button type="button" data-system-action="${id}" ${disabled?'disabled':''} class="${primary?'primary':''}">${esc(label)}</button>`;
const systemRow=(name,value,note='')=>`<div class="sys-row"><span>${esc(name)}</span><strong>${esc(value)}</strong><small>${esc(note)}</small></div>`;
async function systemRequest(view,body,poll=false){
  const s=systemState[view];
  if(s.busy||!loggedIn)return;
  if(view==='updates')s.generation++;
  s.busy=true;s.error='';s.notice='';
  if(current===view&&!poll)drawSystem(view);
  try{
    const response=await api('resources/'+(view==='environment'?'environment':'system-updates'),body);
    if(s!==systemState[view])return;
    if(body?.action==='preview')s.preview=response;
    else{
      if(s.data&&s.draft&&!body&&(s.data.revision!==response.revision||s.data.policy?.revision!==response.policy?.revision)){
        s.preview=null;s.conflict=true;
      }
      if(view==='updates'){
        s.linkAt=Date.now();s.linkRevision=response.current;s.headerChanged=false;
        showUpdateLink(response);
        s.loadedVersion??=response.current;
        s.changed=s.loadedVersion!==response.current&&response.online&&!response.status.busy&&!response.status.error;
      }
      s.data=response;
      if(body?.action==='policy'||body?.action==='apply'){
        s.draft=s.preview=null;
        s.notice=body.action==='apply'?'已应用新目录，原文件和项目登记保持原位。':'已保存升级策略。';
        if(body.action==='apply'&&typeof serviceHubUI!=='undefined'&&serviceHubUI.data)serviceHubUI.data.assessmentInvalid=true;
        if(current===view){moduleViews[view]='overview';location.hash=view+'/overview';}
      }
    }
  }catch(e){
    s.error=e.message;s.preview=null;
    if(view==='updates'&&s===systemState.updates&&loggedIn)showUpdateLink(null);
  }
  finally{
    s.busy=false;
    if(loggedIn&&current===view&&s===systemState[view]){
      drawSystem(view);
      if(view==='updates'){
        clearTimeout(s.timer);
        scheduleUpdateRead(s);
      }
    }
  }
}
function scheduleUpdateRead(s){
  if(s.timer)clearTimeout(s.timer);
  if(!s.data||s.changed)return;
  const active=s.data.pending||s.data.status.busy||['switching','verifying','scheduled'].includes(s.data.phase);
  s.timer=setTimeout(()=>{
    s.timer=null;
    if(!loggedIn||current!=='updates'||s!==systemState.updates)return;
    if(document.hidden||s.busy||moduleViews.updates==='policy')return scheduleUpdateRead(s);
    systemRequest('updates',undefined,true);
  },active?2500:60000);
}
function environmentPane(s,key){
  const d=s.data;
  if(!d.enabled)return panel('工作环境','', '<p class="empty">工作站目录由原生 Linux 节点管理。</p>');
  if(key==='storage'){
    const report=d.storage;
    const rows=report?Object.entries(report.areas).map(([k,a])=>{
      const location=a.filesystem?[a.filesystem,a.mount].join(' · '):'';
      return systemRow(k==='root'?'工作站根目录':areaNames[k],k==='root'?d.spec.root:d.paths[k],[a.status,location].filter(Boolean).join(' · '));
    }).join(''):'<p class="empty">暂时无法读取挂载信息。</p>';
    return panel('存储体检',report?.platform||'',rows+
      '<p class="muted">按当前挂载和服务账户权限检查。缺失目录显示上级挂载，重启后需重新核对。</p>',
      systemButton('retry','重新检查',s.busy,true));
  }
  if(key==='history')return panel('配置历史','恢复前会重新检查目标路径和占用。',d.history.map((h,i)=>`<div class="sys-row"><span>${esc(systemTime(h.at))}</span><strong>${esc(h.spec.root)} · 第 ${h.revision} 版</strong>${systemButton('restore-'+i,'查看并恢复',s.busy||!d.writable)}</div>`).join('')||'<p class="empty">尚未变更工作目录。</p>');
  if(key==='edit'){
    if(!d.writable)return panel('调整目录','', '<p class="empty">此实例仅允许查看。</p>');
    const draft=s.draft??=structuredClone(d.spec);
    draft.paths??={};
    const p=s.preview;
    const fields=Object.entries(areaNames).map(([k,name])=>`<label>${name}<input data-sys-path="${k}" value="${esc(draft.paths[k])}" placeholder="${esc({build:'运行目录/home-build-{uid}',migrations:'备份根目录/migrations'}[k]||k)}"></label>`).join('');
    return panel('调整目录','只更改后续任务使用的路径，已有文件和服务不会迁移。',
      `<fieldset class="sys-fields" ${s.busy?'disabled':''}><label class="sys-wide">工作站根目录<select data-sys-root>${d.allowed.map(r=>`<option ${r===draft.root?'selected':''}>${esc(r)}</option>`).join('')}</select></label>
       ${fields}</fieldset><p class="muted">留空时沿用默认布局。自定义位置需在主机授权，绝对路径不会随根目录更改。</p>
       ${p?`<div class="sys-preview"><h4>变更预览</h4>${p.changes.map(c=>systemRow(areaNames[c.key],c.after,'原位置 '+c.before)).join('')||'<p>实际目录不变</p>'}<p>${esc(p.message)}</p>${p.blocked.map(b=>`<p class="error" role="alert">${esc(b)}</p>`).join('')}</div>`:''}
       <div class="actions">${systemButton('reset','放弃草稿',s.busy)}${p&&!p.blocked.length?systemButton('apply','确认应用目录',s.busy,true):systemButton('preview','检查影响',s.busy,true)}</div>`);
  }
  return panel('工作站根目录',esc(d.spec.root),Object.entries(d.paths).map(([k,v])=>systemRow(areaNames[k],v,d.exists[k]?'':'未创建或未挂载')).join('')+
    `<details><summary>查看磁盘与可用空间</summary>${d.mounts.map(m=>systemRow(m.device,(m.free/2**30).toFixed(1)+' GiB',m.areas.map(k=>areaNames[k]).join('、'))).join('')}</details>`,
    d.writable?systemButton('edit','调整目录',s.busy,true):'只读');
}
function checkSchedule(d){
  if(d.policy.mode==='manual')return '手动检查';
  if(d.status.held)return '自动检查已暂停';
  if(!d.online||d.nextCheck==null)return '暂时无法确认';
  return d.nextCheck*1000>Date.now()?systemTime(d.nextCheck):'等待更新器下一次检查';
}
function updateProgress(d){
  if(!d.online&&!['switching','verifying','recovery'].includes(d.phase))return '';
  const hour=n=>String(n).padStart(2,'0')+':00';
  const windowText=hour(d.policy.start)+' – '+hour(d.policy.end);
  const stages={
    queued:'等待更新器执行'+(updateActions[d.pending]||'请求'),
    check:'正在检查可用版本',download:'正在下载并校验签名',install:'正在准备安装',
    rollback:'正在准备回退',switching:'正在切换版本，管理端可能短暂断开',
    verifying:'正在核对新版本和服务健康状态',processing:'更新器正在处理任务',
    scheduled:'安装包已校验，等待主机维护时段 '+windowText+' 和任务空闲',
    recovery:'版本切换尚未恢复，请联系主机管理员检查更新器'
  };
  const text=stages[d.phase];
  if(!text)return '';
  const waiting=['queued','scheduled','recovery'].includes(d.phase);
  return '<div class="sys-progress" role="status">'+(waiting?'':'<progress aria-label="更新进行中"></progress>')+esc(text)+'</div>';
}
function updatesPane(s,key){
  const d=s.data,t=d.status,c=t.candidate;
  const disabled=s.busy||!!d.pending||t.busy||!d.writable;
  if(key==='history')return panel('操作记录','',t.history?.map(h=>systemRow(updateActions[h.action],h.error||h.current?.slice(0,12)||'已完成',systemTime(h.at))).join('')||'<p class="empty">尚无更新记录。</p>');
  if(key==='policy'){
    const p=s.draft??=structuredClone(d.policy);
    const select=(k,title,options)=>`<label>${title}<select data-sys-setting="${k}">${Object.entries(options).map(([v,label])=>`<option value="${v}" ${p[k]===v?'selected':''} ${v==='auto'&&!t.installable?'disabled':''}>${esc(label)}</option>`).join('')}</select></label>`;
    const hour=(k,title)=>`<label>${title}<input type="number" min="0" max="23" data-sys-setting="${k}" value="${esc(p[k])}"></label>`;
    return panel('升级策略','仅应用于当前 XDocker 实例。自动检查间隔为 6 小时。',
      `<fieldset class="sys-fields" ${disabled?'disabled':''}>${select('channel','版本渠道',updateChannels)}${select('mode','发现更新后',updateModes)}
       ${p.channel==='pinned'?`<label class="sys-wide">完整提交号<input data-sys-setting="pin" value="${esc(p.pin)}" maxlength="40"></label>`:''}
       ${p.mode==='auto'?hour('start','开始时间（主机当地小时）')+hour('end','结束时间（主机当地小时）'):''}</fieldset>
       ${p.mode==='auto'?'<p>允许跨午夜。安装会短暂重启管理端，任务占用时暂停。</p>':''}
       <div class="actions">${systemButton('reset','放弃草稿',s.busy)}${systemButton('policy','保存策略',disabled,true)}</div>`);
  }
  const version=systemVersion(t.installed,d.current);
  const next=c&&systemVersion(c,c.sha);
  const ready=c&&t.ready===c.sha;
  const available=d.online&&!t.error&&!s.error;
  const matched=t.installed?.sha===d.current&&(d.policy.channel===t.installed.channel||
    (d.policy.channel==='pinned'&&d.current===d.policy.pin));
  const latest=!available?'暂时无法确认':c?next:!t.checked?'尚未检查':matched&&!t.held?version:'没有可升级版本';
  const source={local:'本地签名包',github:'GitHub Releases'}[d.source]||'更新器未提供来源';
  const actions=systemButton('check','检查更新',disabled,!c)+
    (c&&available?(ready?systemButton('install','安装 '+next,disabled||!t.installable,true):systemButton('download','下载并校验',disabled,true)):'');
  return panel('当前版本 · '+esc(version),'',
    systemRow('最新可用版本',latest,available&&c?(ready?'下载校验完成':'可下载'):available&&t.checked&&!t.held?'当前渠道没有可用更新':'')+
    (c&&available&&c.summary?systemRow('更新内容',c.summary):'')+
    (t.installed?.sha===d.current&&t.installed.summary?systemRow('本版内容',t.installed.summary):'')+
    systemRow('更新来源',source,updateChannels[d.policy.channel])+
    systemRow('上次检查',t.checked?systemTime(t.checked):'暂无记录')+
    systemRow('下次自动检查',checkSchedule(d),updateModes[d.policy.mode]) +
    (t.previous?systemRow('上个版本',systemVersion(null,t.previous))+('<div class="actions">'+systemButton('rollback','回退版本',disabled||!t.installable)+'</div>'):'')+
    '<details><summary>版本详情</summary>'+systemRow('当前提交',d.current)+
    (c?systemRow('候选提交',c.sha):'')+(t.previous?systemRow('上次提交',t.previous):'')+'</details>',
    '<div class="actions">'+actions+'</div>');
}
function drawSystem(view){
  const s=systemState[view],d=s.data,k=moduleViews[view];
  let alert='';
  if(s.conflict)alert='网络端配置已有变化，请保留所需输入后放弃旧草稿并重新编辑。'+systemButton('reset','放弃旧草稿');
  if(s.error)alert=`<div class="sys-error" role="alert">${esc(s.error)} ${systemButton('retry','重试读取',s.busy)}</div>`;
  if(view==='updates'&&d){
    const progress=updateProgress(d);
    if(progress)alert+=progress;
    const text=progress?'':d.status.error||(!d.online?'主机更新器未接入或版本不匹配，请核对主机配置。':d.pending||d.status.busy?'正在处理更新任务…':!d.writable?'当前实例仅允许查看。':d.status.held?'自动更新已暂停，核对后重新保存策略可恢复。':!d.status.installable?'主机仅允许检查和下载。':'');
    if(text)alert+=`<p class="sys-error" role="status">${esc(text)} ${!d.online?systemButton('retry','重新检查',s.busy):''}</p>`;
  }
  if(s.changed)alert+=`<p role="status">已切换至 ${esc(systemVersion(d.status.installed,d.current))}。${systemButton('reload','载入当前版本')}</p>`;
  const tabs=Object.entries(systemPages[view]).map(([key,label])=>({key,label}));
  const html=d?(view==='environment'?environmentPane(s,k):updatesPane(s,k)):s.busy?'<p role="status">正在读取…</p>':'';
  $('content').innerHTML=`<div class="system-settings">${verticalTabs(view,titles[view],tabs,k,alert+(s.notice?`<p role="status">${esc(s.notice)}</p>`:'')+html)}</div>`;
}
function renderSystem(view){
  const s=systemState[view];
  if(!s.data&&!s.error&&!s.busy){systemRequest(view);return;}
  if(view==='updates'&&!s.busy){
    if(moduleViews.updates==='overview'&&s.headerChanged&&!s.error){systemRequest(view);return;}
    scheduleUpdateRead(s);
  }
  drawSystem(view);
}
document.addEventListener('input',e=>{
  if(!systemPages[current])return;
  const s=systemState[current],input=e.target,k=input.dataset.sysSetting;
  if(!s.draft||s.busy)return;
  if(input.hasAttribute('data-sys-root'))s.draft.root=input.value;
  else if(input.dataset.sysPath){
    if(input.value)s.draft.paths[input.dataset.sysPath]=input.value;
    else delete s.draft.paths[input.dataset.sysPath];
  }else if(k){
    s.draft[k]=input.type==='number'?(input.value===''?'':input.valueAsNumber):input.value;
    if(input.tagName==='SELECT'){drawSystem(current);document.querySelector('[data-sys-setting="'+k+'"]')?.focus();}
  }else return;
  if(s.preview){s.preview=null;const pos=input.selectionStart;drawSystem(current);const field=input.dataset.sysPath?document.querySelector('[data-sys-path="'+input.dataset.sysPath+'"]'):document.querySelector('[data-sys-root]');field.focus();if(pos!=null)field.setSelectionRange(pos,pos);}
});
document.addEventListener('click',e=>{
  const action=e.target.closest('[data-system-action]')?.dataset.systemAction;
  if(!action||!systemPages[current])return;
  const s=systemState[current],d=s.data;
  if(s.busy)return;
  if(action==='reload')return location.reload();
  if(action==='retry'){
    if(connection.ready)return systemRequest(current);
    const view=current;
    return checkConnection().then(()=>{
      if(connection.ready&&current===view&&!s.busy&&!s.data)systemRequest(view);
    });
  }
  if(action==='reset'){s.conflict=false;s.draft=s.preview=null;s.notice=s.error='';return drawSystem(current);}
  if(action==='edit'||action.startsWith('restore-')){
    if(action!=='edit'){s.draft=structuredClone(d.history[Number(action.slice(8))].spec);s.preview=null;}
    return selectViewModule(current,'edit');
  }
  if(s.conflict)return drawSystem(current);
  if(current==='environment')return systemRequest(current,{action,spec:s.draft,revision:d.revision,proof:s.preview?.proof});
  const body={action,revision:d.policy.revision,current:d.current};
  if(action==='policy'){
    body.values={...s.draft,pin:s.draft.channel==='pinned'?s.draft.pin:''};
    if(body.values.mode==='auto'&&!confirm('允许此实例在维护时段自动安装签名版本并重启管理端？'))return;
  }else{
    body.target=action==='check'?d.current:action==='rollback'?d.status.previous:d.status.candidate.sha;
    if(['rollback','install'].includes(action)&&!confirm('确认切换至 '+systemVersion(action==='install'?d.status.candidate:null,body.target)+'？管理端会短暂重启，失败时尝试恢复原版本。'))return;
  }
  systemRequest(current,body);
});
