'use strict';
// Each project has a single reporting owner. Its tags never affect totals.
const groupUI={team:'',tag:''};
const pgSignals={repository:'同一 Git 远端',directory:'同一源码目录',workspace:'同一命名工作空间',identifier:'项目或插件标识相近',service:'共用服务监控分组'};
const groupTabs={list:'项目列表',issues:'需要处理',overview:'统计概览',rules:'项目规范'};
function clearProjectGroups(){
  groupUI.team=groupUI.tag=groupUI.html='';
  resetProjectCenter();
  $('pg-dialog')?.close();
}
function teamOptions(org){
  return {'':'全部项目组',_none:'未分组',...Object.fromEntries(Object.entries(org?.groups||{}).map(([id,g])=>[id,g.name]))};
}
function matchesTeam(org,id,team){
  return !team||(Object.hasOwn(org?.members||{},id)?org.members[id]:'_none')===team;
}
function teamName(org,id){return org?.groups[org.members[id]]?.name||'未分组';}
function pgOptions(items,value){
  return Object.entries(items).map(([k,v])=>`<option value="${esc(k)}" ${k===value?'selected':''}>${esc(v)}</option>`).join('');
}
function groupPicker(id,org,value){
  if(!org)return '';
  return `<label class="pg-picker">项目组<select id="${id}">${pgOptions(teamOptions(org),value)}</select></label>`;
}
function pgButton(action,text,id='',disabled=false,primary=false){
  return `<button type="button" data-pg="${action}" data-pg-id="${esc(id)}" class="${primary?'primary':''}" ${disabled?'disabled':''}>${esc(text)}</button>`;
}
function filteredCatalog(data){
  const org=data.identity?.org;
  return projectCatalog(data).filter(p=>!org||(matchesTeam(org,p.id,groupUI.team)&&(!groupUI.tag||org.tags[p.id]?.includes(groupUI.tag))));
}
function groupTagAction(data,id){return data.identity?.org?pgButton('tags','标签',id,!data.operations_enabled):'';}
function describePolicy(rule){
  if(!rule)return '跟随节点';
  return rule.enabled?buildTypes(rule.kinds)+' · '+buildWait(rule.wait):'暂停接收';
}
function groupsPanel(data,org){
  const groups=Object.entries(org.groups), names=data.identity.names, disabled=!data.operations_enabled;
  const count=Object.keys(names).length-Object.keys(org.members).length;
  const summary=`${groups.length} 个组 · ${Object.keys(names).length} 个登记项目 · ${count} 个未分组`;
  const cards=groups.map(([id,g])=>{
    const members=Object.keys(names).filter(p=>org.members[p]===id);
    return `<article class="pg-card">
      <header><h4>${esc(g.name)}</h4>${pgButton('members',members.length+' 个项目 →',id)}</header>
      <p>${members.slice(0,5).map(p=>esc(names[p])).join('、')||'尚未添加项目'}${members.length>5?' 等':''}</p>
      <small>构建 · ${esc(describePolicy(g.rule))}</small>
      <div class="pg-links">
        <a data-station-team="${id}" href="#workstation/queue">任务队列</a>
        <a data-station-team="${id}" href="#workstation/history">资源用量</a>
        <a data-team-link="${id}" href="#service-hub/services">系统服务</a>
        <a data-team-link="${id}" href="#workstation/projects">项目策略</a>
        <a data-team-link="${id}" href="#source-protection/scope">备份覆盖</a>
      </div>
      <footer>${auditLink(id,'工作区总览','id="group-report-'+esc(id)+'"')}${pgButton('save','编辑成员和名称',id,disabled)}${!members.length?pgButton('delete','删除空组',id,disabled):''}</footer>
    </article>`;
  }).join('');
  const intro=`<div class="pg-bar">${pgButton('members','查看未分组项目','_none')}${pgButton('assign','批量归组','',disabled)}<a href="#projects/suggestions">查找关联项目 →</a></div>`;
  return panel('项目组',summary,intro+(cards?`<div class="pg-grid">${cards}</div>`:
    '<p class="empty">还没有项目组。可以新建并选择成员，也可以从关联建议开始。每个项目只归入一个组。</p>'),
    pgButton('save','新建项目组','',disabled,true));
}
function suggestionPanel(data,org){
  const disabled=!data.operations_enabled;
  const cards=(data.suggestions||[]).map(row=>{
    const names=row.projects.map(p=>esc(data.identity.names[p])+(org.members[p]?'（'+esc(teamName(org,p))+'）':''));
    return `<article class="pg-card"><h4>${names.join('、')}</h4>
      <p>${row.reasons.map(k=>esc(pgSignals[k])).join(' · ')}</p><small>可归组 ${row.candidates.length} 个项目，保留已有归属。</small>
      <footer>${pgButton('suggest','核对并归组',row.key,disabled,true)}${pgButton('ignore','忽略',row.key,disabled)}</footer></article>`;
  }).join('');
  return panel('关联建议','仅使用本机登记及仓库信息。选定成员并保存后才改变归属。',
    (cards?`<div class="pg-grid">${cards}</div>`:`<p class="empty">${data.suggestions?'暂无待确认建议。':'正在读取建议…'}</p>`)+
    (org.ignored.length?`<div class="pg-bar">${pgButton('restore','恢复已忽略建议（'+org.ignored.length+'）','',disabled)}</div>`:''),
    pgButton('scan','重新识别','',serviceHubUI.loading&&!data.suggestions));
}
function projectSection(data){
  const org=data.identity?.org, view=moduleViews.projects;
  if(view==='list'){
    if(org&&groupUI.team&&!Object.hasOwn(teamOptions(org),groupUI.team))groupUI.team='';
    if(org&&groupUI.tag&&!Object.values(org.tags).flat().includes(groupUI.tag))groupUI.tag='';
    return registeredProjectsPanel(data);
  }
  if(!org&&['groups','suggestions','rules'].includes(view))return '<p class="empty">暂未读取到项目组。</p>';
  const [, ,workspace,dimension]=location.hash.split('/');
  if(view==='groups'&&workspace)return workspacePage(data,workspace,dimension);
  if(view==='groups')return '<a class="pc-back" href="#projects/list">← 返回项目列表</a>'+groupsPanel(data,org);
  if(view==='suggestions')return '<a class="pc-back" href="#projects/issues">← 返回待整改</a>'+suggestionPanel(data,org);
  if(view!=='rules')return projectScreen(data,view);
  return projectStandards(data)+panel('Workspace 识别规则','手动归组优先。调整规则只影响建议，已保存的项目组保持不变。',
    `<ul class="pg-rules">${Object.entries(pgSignals).map(([id,title])=>`<li>${title}${org.signals.includes(id)?badge('已启用','good'):badge('已关闭')}</li>`).join('')}</ul>`,
    pgButton('signals','调整识别规则','',!data.operations_enabled));
}
function renderProjectSection(body,alerts){
  const view=moduleViews.projects;
  const focus=document.activeElement?.id;
  const active=({groups:'list',suggestions:'issues',detail:'list'})[view]||view;
  const tabs=Object.entries(groupTabs).map(([key,label])=>({key,label}));
  const notes=view!=='detail'&&serviceHubUI.data?pcNotices(serviceHubUI.data):'';
  const content='<div id="project-catalog">'+notes+body+'</div>';
  const viewBody=view==='detail'||(view==='groups'&&location.hash.split('/')[2])?content:verticalTabs('projects','项目管理',tabs,active,content);
  const html='<div class="hub-workspace project-center">'+alerts+viewBody+'</div>';
  if($('content').firstElementChild?.classList.contains('project-center')&&groupUI.html===html)return projectFocus();
  const open=[...document.querySelectorAll('.project-center details[open][id]')].map(el=>el.id);
  groupUI.html=html;
  $('content').innerHTML=html;
  placeWorkspaceTabs();
  for(const id of open)if($(id))$(id).open=true;
  if(focus&&$(focus)?.closest('.project-center'))$(focus).focus({preventScroll:true});
  projectFocus();
}
function buildGroupPanel(d){
  if(!d.org||buildUI.owner)return '';
  const g=d.org.groups[buildUI.team];
  return `<div class="pg-bar">${groupPicker('build-team',d.org,buildUI.team)}
    ${g?`<span>组策略 · ${esc(describePolicy(g.rule))}</span>${pgButton('policy','调整组策略',buildUI.team,!d.writable)}`:'<a href="#projects/groups">管理项目组</a>'}</div>`;
}
function scopeMatchesGroup(data,p){
  if(!sourceUI.team)return true;
  const ids=(p.registered_projects||[]).map(item=>item.id);
  return sourceUI.team==='_none'?!ids.some(id=>data.org?.members[id]):ids.some(id=>matchesTeam(data.org,id,sourceUI.team));
}
function setScopeTeam(team){
  Object.assign(sourceUI,{team,query:'',repository:'',category:'',filter:'all',page:0});
}
function backupGroupPanel(data,rows){
  if(!data.org)return '';
  const scope=sourceUI.team;
  const members=Object.keys(data.org.members).filter(p=>data.org.members[p]===scope);
  const covered=members.filter(id=>rows.some(p=>p.registered_projects?.some(r=>r.id===id)&&sourceDisks.every(d=>sourcePair(p,d))));
  const summary=members.length?`<span>至少一个登记目录有双盘快照 · ${covered.length} / ${members.length} 个项目</span>`:'';
  return `<div class="pg-bar">${groupPicker('scope-team',data.org,scope)}${summary}</div>`;
}

function groupDialog(button, data){
  const {pg:action,pgId:id}=button.dataset;
  const org=data.identity?.org||data.org, names=data.identity.names, groups=org.groups;
  const titles={save:id?'编辑项目组':'新建项目组',assign:'批量归组或移出',suggest:'核对关联项目',tags:'编辑项目标签',delete:'删除空项目组',ignore:'忽略此建议',restore:'恢复已忽略建议',signals:'调整识别规则',policy:'调整项目组构建策略'};
  const team=groups[id], suggestion=data.suggestions?.find(s=>s.key===id);
  let body='',payload;
  if(['save','assign','suggest'].includes(action)){
    const creating=action==='save', suggested=action==='suggest';
    const ids=suggested?suggestion.candidates:Object.keys(names);
    const choices=Object.fromEntries(Object.entries(groups).map(([k,g])=>[k,g.name]));
    const defaultKey=action==='assign'&&id?org.members[id]||'_new':creating?id:suggested?suggestion.target||'_new':groupUI.team==='_none'?'':groupUI.team;
    const targets={...choices,_new:'新建项目组'};
    if(!suggested)targets._none='移出当前组';
    const selected=p=>action==='assign'&&id?p===id:suggested||(creating?!!id&&org.members[p]===id:!!groupUI.team&&matchesTeam(org,p,groupUI.team));
    body=`${creating?'':`<label>目标项目组<select name="targetGroup">${pgOptions(targets,defaultKey||'_new')}</select></label>`}
      <label data-new-name>组名称<input name="title" maxlength="48" required value="${esc(team?.name||'')}" placeholder="例如 AI Craft"></label>
      <label>选择成员<input type="search" placeholder="搜索项目名称或标识" data-member-search></label>
      <div class="pg-members">${ids.map(p=>`<label><input type="checkbox" name="member" value="${esc(p)}" ${selected(p)?'checked':''}><span>${esc(names[p])} · ${esc(p)}</span><small>${esc(teamName(org,p))}</small></label>`).join('')||'<p>尚未登记项目，可先建空组。</p>'}</div>
      <p class="pg-effect" role="status"></p>
      <small>一个项目只属于一个主组。归属会影响历史汇总和后续构建的组策略。已有任务、服务和备份设置保持不变。</small>`;
    payload=fields=>{
      const projects=fields.getAll('member'),target=fields.get('targetGroup');
      if(!creating&&!projects.length)throw Error('请至少选择一个项目。');
      return creating||target==='_new'?{action:'save',id:creating?id:'',name:fields.get('title').trim(),projects}:
        {action:'assign',id:target==='_none'?'':target,projects};
    };
  }else if(action==='tags'){
    body=`<label>${esc(names[id])}<input name="tags" value="${esc((org.tags[id]||[]).join('，'))}" placeholder="例如 Go，前端"></label><small>用逗号分隔，最多 16 个。标签仅用于查找项目。</small>`;
    payload=f=>({action,project:id,tags:f.get('tags').split(/[,，]/).map(x=>x.trim()).filter(Boolean)});
  }else if(action==='signals'){
    body=`<div class="pg-members">${Object.entries(pgSignals).map(([k,v])=>`<label><input type="checkbox" name="signal" value="${k}" ${org.signals.includes(k)?'checked':''}>${v}</label>`).join('')}</div><p>只生成建议，确认保存后才归组。Git 识别只在本机比较已登记目录的 origin。</p>`;
    payload=f=>({action,signals:f.getAll('signal')});
  }else if(action==='policy'){
    const rule=team.rule;
    body=`<strong>${esc(team.name)} · ${Object.values(org.members).filter(v=>v===id).length} 个项目</strong>
      <label>接收方式<select name="mode">${pgOptions({inherit:'跟随节点',limit:'限制类型和排队时间',pause:'暂停接收'},!rule?'inherit':rule.enabled?'limit':'pause')}</select></label>
      <fieldset class="pg-members"><legend>允许的任务类型</legend>${data.kinds.map(k=>`<label><input type="checkbox" name="kind" value="${k}" ${!rule||rule.kinds.includes(k)?'checked':''}>${stationKinds[k]}</label>`).join('')}</fieldset>
      <label>排队上限（秒）<input type="number" name="wait" min="0" max="86400" value="${rule?.wait??''}" placeholder="留空沿用原限制，0 表示不排队"></label>
      <p>适用于组内项目和已关联标识的新快照任务，以及已单独纳入调度的本机任务。节点、组、项目同时生效，按最严格的限制执行。已排队和运行中的任务不受影响。</p>`;
    payload=f=>{
      const mode=f.get('mode'),kinds=f.getAll('kind');
      if(mode==='limit'&&!kinds.length)throw Error('请至少选择一种任务类型。');
      return {action,id,rule:mode==='inherit'?null:{enabled:mode==='limit',kinds:mode==='pause'?data.kinds:kinds,wait:f.get('wait')?Number(f.get('wait')):null}};
    };
  }else if(action==='delete'){
    body=`<p>删除空组「${esc(team.name)}」及其组策略。保留项目登记和原始记录。</p>`;
    payload=()=>({action,id});
  }else if(action==='ignore'){
    body=`<p>忽略「${suggestion.projects.map(p=>esc(names[p])).join('、')}」的这条建议。可在关联建议中恢复。</p>`;
    payload=()=>({action,key:id});
  }else if(action==='restore'){
    body='<p>重新显示仍符合识别规则的建议，保留所有已分配成员。</p>';
    payload=()=>({action});
  }else return;
  const dlg=document.createElement('dialog');
  dlg.id='pg-dialog';dlg.setAttribute('aria-labelledby','pg-title');
  dlg.innerHTML=`<form><h3 id="pg-title">${titles[action]}</h3><div class="pg-content">${body}</div>
    <div role="alert"></div><div class="dialog-actions"><button type="button" data-dismiss>取消</button>
    <button type="submit" class="primary">${action==='delete'?'确认删除':action==='ignore'?'确认忽略':'确认保存'}</button></div></form>`;
  document.body.append(dlg);
  const form=dlg.querySelector('form'),field=form.elements,error=dlg.querySelector('[role=alert]');
  let saving=false;
  function update(){
    if(field.mode){
      form.querySelector('fieldset').disabled=field.wait.disabled=field.mode.value!=='limit';
    }
    if(!form.querySelector('.pg-effect'))return;
    const target=field.targetGroup?.value,active=target||id;
    const create=action==='save'||target==='_new';
    form.querySelector('[data-new-name]').hidden=field.namedItem('title').disabled=!create;
    const chosen=new FormData(form).getAll('member');
    const moves=chosen.filter(k=>org.members[k]&&org.members[k]!==active).length;
    const removed=action==='save'&&id?Object.keys(org.members).filter(p=>org.members[p]===id&&!chosen.includes(p)).length:0;
    const effect=active==='_none'?'移出当前组':describePolicy(groups[active]?.rule);
    form.querySelector('.pg-effect').textContent=`已选 ${chosen.length} 项 · 将变更原组归属 ${moves+removed} 项 · ${effect}`;
  }
  if(field.targetGroup)field.targetGroup.onchange=update;
  form.onchange=update;
  const search=form.querySelector('[data-member-search]');
  if(search)search.oninput=()=>{
    for(const row of form.querySelectorAll('.pg-members label'))row.hidden=!row.textContent.toLowerCase().includes(search.value.trim().toLowerCase());
  };
  update();
  form.querySelector('[data-dismiss]').onclick=()=>dlg.close();
  dlg.oncancel=e=>{if(saving)e.preventDefault();};
  dlg.onclose=()=>{
    dlg.remove();
    const next=Array.from(document.querySelectorAll('[data-pg]')).find(b=>b.dataset.pg===action&&b.dataset.pgId===id);
    (next||document.querySelector('.vertical-tab-list [aria-selected=true]'))?.focus({preventScroll:true});
  };
  form.onsubmit=async event=>{
    event.preventDefault();
    if(saving)return;
    error.textContent='';
    let request;
    try{request=payload(new FormData(form));}catch(e){error.textContent=e.message;return;}
    saving=true;
    const controls=Array.from(field).filter(el=>!el.disabled);
    for(const el of controls)el.disabled=true;
    try{
      const result=await api('service-hub/groups',{...request,revision:org.revision});
      if(!loggedIn||!dlg.isConnected)return;
      dlg.close();
      if(action==='delete'){
        if(station.queue.team===id){station.queue=stationDefaults('queue');delete station.pending.queue;}
        if(station.history.team===id){station.history=stationDefaults('history');delete station.pending.history;station.teamReturn=station.returnTo=null;}
        if(buildUI.team===id)buildUI.team='';
        if(serviceHubUI.serviceTeam===id)serviceHubUI.serviceTeam='';
        if(sourceUI.team===id)setScopeTeam('');
      }
      station.view=null;
      buildUI.data=null;
      if(action==='policy'){
        await loadBuildConfig();
      }else{
        if(action==='tags')groupUI.tag='';
        if(action==='assign')groupUI.team=result.id||'_none';
        if(serviceHubUI.data)delete serviceHubUI.data.suggestions;
        if(serviceHubUI.loading)await serviceHubUI.pendingRequest;
        await loadServiceHub();
      }
      notice('已保存。原始任务记录和备份设置保持不变。');
    }catch(e){
      error.textContent=e.message;
      for(const el of controls)el.disabled=false;
    }finally{saving=false;}
  };
  dlg.showModal();
}
document.addEventListener('click',event=>{
  const link=event.target.closest('[data-team-link]');
  if(link){
    const team=link.dataset.teamLink;
    if(link.hash.startsWith('#service-hub')){
      serviceHubUI.serviceProject='';serviceHubUI.serviceFilter='all';serviceHubUI.serviceTeam=team;
    }else if(link.hash==='#workstation/projects'){
      buildUI.team=team;buildUI.owner='';buildUI.data=null;
    }else setScopeTeam(team);
  }
  const button=event.target.closest('[data-pg]');
  if(!button||button.disabled||!loggedIn||$('pg-dialog'))return;
  const {pg,pgId}=button.dataset;
  if(pg==='members'){
    resetProjectFilters('list');groupUI.team=pgId;
    selectViewModule('projects','list');
  }else if(pg==='scan'){
    delete serviceHubUI.data.suggestions;
    loadServiceHub();
  }else groupDialog(button,pg==='policy'?buildUI.data:serviceHubUI.data);
});
document.addEventListener('change',event=>{
  const key=event.target.id;
  if(key==='build-team'){
    buildUI.team=event.target.value;
    renderBuildConfig(true);
  }else if(key==='pg-team'||key==='pg-tag'){
    projectUI.list.page=1;
    if(key==='pg-team')groupUI.team=event.target.value;
    else groupUI.tag=event.target.value;
    renderServiceHubPage();
  }else return;
  $(key)?.focus({preventScroll:true});
});
