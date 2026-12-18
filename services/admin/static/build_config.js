'use strict';
let buildUI={};
const buildPath='resources/build-config';
const buildLabel=/^[\p{L}\p{N}_][\p{L}\p{N}_.+@-]{0,79}$/u;
const buildWait=n=>n===null?'按客户端时限':n===0?'不等待':`最多等 ${n} 秒`;
const buildTypes=kinds=>kinds.map(k=>stationKinds[k]).join('、');
const buildAction=(key,label,name='',disabled=false,primary=false)=>
  `<button type="button" data-build="${key}" data-project="${esc(name)}" ${disabled?'disabled':''} class="${primary?'primary':''}">${esc(label)}</button>`;

document.addEventListener('click',event=>{
  const link=event.target.closest('[data-build-owner],[data-clear-build-owner]');
  if(!link)return;
  buildUI.team='';
  buildUI.owner=link.dataset.buildOwner||'';
  if(!buildUI.owner)renderBuildConfig(true);
  else buildUI.data=null;
});
function resetBuildConfig(){
  buildUI.dialog?.close();
  buildUI={};
}
async function loadBuildConfig(){
  const ui=buildUI;
  if(ui.busy||ui.dialog||!loggedIn)return;
  ui.busy=true;
  ui.error='';
  renderBuildConfig(true);
  try{ui.data=await api(buildPath);}
  catch(error){ui.error=error.message;}
  finally{
    ui.busy=false;
    if(ui===buildUI)renderBuildConfig(true);
  }
}

function buildNodes(d){
  const rule=d.config.node;
  const total=key=>d.projects.reduce((sum,r)=>sum+r[key],0);
  const metric=(title,value)=>`<div><small>${title}</small><strong>${esc(value)}</strong></div>`;
  const kinds=d.kinds.map(k=>{
    const reason=!rule.enabled?'节点暂停':!rule.kinds.includes(k)?'未开放':d.blocked[k];
    return `<li><strong>${stationKinds[k]}</strong>${reason?badge(reason,'warn'):badge('允许排队','good')}</li>`;
  }).join('');
  return panel(esc(d.hostname)+' '+(rule.enabled?badge('接收新任务','good'):badge('已暂停','warn')),
    `当前节点 · ${buildWait(rule.wait)} · 资源采样 ${stationTime(d.sample_at)}`,
    `<div class="station-stats">${metric('工作站执行中',total('running'))}${metric('排队中',total('waiting'))}${metric('构建目录可用',stationSize(d.available))}</div>
    <ul class="station-slots">${kinds}</ul>
    <div class="bc-foot"><div>构建目录 <code>${esc(d.runtime)}</code></div>
    <a href="#workstation/queue">查看工作站队列 →</a></div>`,
    `<div class="bc-buttons">${buildAction('connect','接入客户端')}${buildAction('node','调整节点','',!d.writable,true)}</div>`);
}

function buildProjects(d){
  const saved=d.config.projects;
  const history=new Map(d.projects.map(p=>[p.project,p]));
  const members=Object.keys(d.org?.members||{}).filter(p=>d.org.members[p]===buildUI.team);
  const names=[...new Set([...Object.keys(saved).sort(),...history.keys(),...members,...(buildUI.owner?[buildUI.owner]:[])])]
    .filter(name=>matchesTeam(d.org,d.identity?.links[name]||name,buildUI.team)&&
      (!buildUI.owner||d.identity?.links[name]===buildUI.owner||name===buildUI.owner));
  const rows=names.map(name=>{
    const activity=history.get(name);
    const owner=d.identity?.links[name];
    const direct=d.config.direct.includes(name);
    const sources=activity?.sources||[];
    const rule=Object.hasOwn(saved,name)?saved[name]:null;
    const node=d.config.node;
    const team=d.org?.groups[d.org.members[owner]], groupRule=team?.rule;
    const kinds=node.kinds.filter(k=>(!rule||rule.kinds.includes(k))&&(!groupRule||groupRule.kinds.includes(k)));
    const wait=[node.wait,rule?.wait,groupRule?.wait].filter(Number.isInteger);
    const stopped=!node.enabled?'节点暂停':groupRule&&!groupRule.enabled?'项目组暂停':rule&&!rule.enabled?'项目暂停':!kinds.length?'无可用类型':'';
    return `<li class="bc-row"><div><strong>${esc(name)}</strong> ${badge(rule?'项目策略':groupRule?'跟随项目组':'跟随节点',rule?'blue':'')}
      ${owner?`<small>${team?esc(team.name)+' · ':''}登记项目 · ${esc(d.identity.names[owner])} · <a data-station-project="${esc(owner)}" href="#workstation/queue">任务队列</a></small>`:''}
      <small>${activity?`工作站记录 ${activity.jobs} 次 · ${stationTime(activity.last)}`:'暂无工作站记录'}</small>
      ${sources.length?`<small>来源 · ${esc(sources.join('、'))}</small>`:''}</div>
      <div>${stopped?badge(stopped,'warn'):esc(buildTypes(kinds))}
      <small>${buildWait(wait.length?Math.min(...wait):null)}</small>
      <small class="bc-access">${direct?'快照 + 本机调度':'仅 xdocker-build 快照'}</small></div>
      <div class="bc-buttons">${buildAction('task','生成任务',name,!buildLabel.test(name))}
      ${buildAction('project','调整策略',name,!d.writable||!buildLabel.test(name))}</div></li>`;
  }).join('');
  return panel('项目构建策略',`已配置 ${Object.keys(saved).length} 个项目，其中 ${d.config.direct.length} 个同时管理本机调度。`,
    buildGroupPanel(d)+`${buildUI.owner?`<div class="bc-foot">${esc(d.identity?.names[buildUI.owner]||buildUI.owner)} <button data-clear-build-owner>查看全部项目</button></div>`:''}<ul class="bc-projects">${rows||'<li class="empty">暂无项目，可以先生成项目任务文件。</li>'}</ul>
    <p class="bc-foot"><a href="#projects">项目管理</a> · 来源取自工作站历史记录。策略按原始任务标识匹配，区分大小写。未经过调度器的命令不受控制。</p>`,
    `<div class="bc-buttons">${buildAction('task','生成任务文件')}${buildAction('project','新增项目策略','',!d.writable,true)}</div>`);
}

function renderBuildConfig(force=false){
  if(!loggedIn||current!=='build-config')return;
  const view=moduleViews['build-config'],ui=buildUI,d=ui.data;
  if(!force&&$('build-ui')?.dataset.view===view)return;
  if(!ui.busy&&!ui.error&&(!d||(!$('build-ui')&&Date.now()/1000-d.at>15)))return loadBuildConfig();
  const messages=[];
  let body='<p class="empty">正在读取构建节点…</p>';
  if(ui.error){
    messages.push(ui.error);
    body='<p class="empty">请检查工作站状态和服务用户的 build-node.json，再刷新重试。</p>';
  }else if(d?.enabled===false)body='<p class="empty">请在 Linux 原生实例启用工作站调度，并配置 xdocker-build 节点。</p>';
  else if(d){
    if(!d.writable)messages.push('只读模式，当前实例未开放策略修改。');
    if(!d.config.node.enabled)messages.push('节点已暂停接收快照和已纳入管理的本机任务。已排队和执行中的任务不受影响。');
    body=view==='nodes'?buildNodes(d):buildProjects(d);
  }
  const tabs=[{key:'nodes',label:'构建节点'},{key:'projects',label:'项目构建策略'}];
  const focus=document.activeElement;
  $('content').innerHTML=`<div class="station" id="build-ui" data-view="${view}">
    <div class="intro"><p class="muted">xdocker-build · ${d?.at?'北京时间 '+stationTime(d.at):'节点配置'}</p>
    ${buildAction('refresh',ui.busy?'读取中…':'刷新状态','',ui.busy)}</div>
    ${messages.map(m=>`<p class="station-alert" role="alert">${esc(m)}</p>`).join('')}
    ${ui.message?`<p class="bc-success" role="status">${esc(ui.message)}</p>`:''}
    ${verticalTabs('build-config','构建管理',tabs,view,body)}</div>`;
  if(focus?.dataset.view==='build-config')$(focus.id)?.focus({preventScroll:true});
  if(focus?.dataset.build)restoreBuildFocus(focus);
}
function restoreBuildFocus(button){
  const target=[...document.querySelectorAll('#build-ui [data-build]')].find(b=>
    b.dataset.build===button.dataset.build&&b.dataset.project===button.dataset.project&&!b.disabled);
  (target||$('view-build-config-'+moduleViews['build-config']))?.focus({preventScroll:true});
}

function buildDialog(button,title,content){
  const dlg=document.createElement('dialog');
  dlg.className='bc-dialog';
  dlg.setAttribute('aria-labelledby','bc-title');
  dlg.innerHTML=`<form><h3 id="bc-title">${esc(title)}</h3>${content}
    <div class="bc-error" role="alert"></div>
    <div class="dialog-actions"><button type="button" data-close>关闭</button>
    <button class="primary" type="submit">确认保存</button></div></form>`;
  const ui=buildUI;
  ui.dialog=dlg;
  document.body.append(dlg);
  dlg.querySelector('[data-close]').onclick=()=>dlg.close();
  dlg.oncancel=e=>{if(ui.saving)e.preventDefault();};
  dlg.onclose=()=>{
    dlg.remove();
    ui.dialog=null;
    if(ui===buildUI&&current==='build-config')restoreBuildFocus(button);
  };
  dlg.showModal();
  return dlg;
}

function editBuildRule(button,d){
  const ui=buildUI,node=button.dataset.build==='node',name=button.dataset.project;
  const existing=Object.hasOwn(d.config.projects,name);
  const rule=node?d.config.node:existing?d.config.projects[name]:{enabled:true,wait:null,kinds:d.kinds};
  const dlg=buildDialog(button,node?'调整构建节点':'项目策略',`
    ${node?`<p><strong>${esc(d.hostname)}</strong> · 全部快照和已纳入管理的本机调度项目</p>`:
      `<label>项目标识<input name="project" list="build-registered" required maxlength="80" value="${esc(name)}" ${name?'readonly':''}></label>
      <datalist id="build-registered">${Object.entries(d.identity?.names||{}).map(([k,v])=>`<option value="${esc(k)}">${esc(v)}</option>`).join('')}</datalist>
      <label>策略适用范围<select name="coverage">
        <option value="snapshot">仅 xdocker-build 快照</option>
        <option value="direct" ${d.config.direct.includes(name)?'selected':''}>快照 + 本机调度</option>
      </select></label>
      <p>本机调度指同名项目通过 workstation-run.py 提交的任务，包括插件工具和 SSH 入口。定时源码备份独立运行。</p>
      <p>节点允许 ${esc(buildTypes(d.config.node.kinds))}，${buildWait(d.config.node.wait)}。项目只能进一步收紧限制。</p>`}
    <label>新任务<select name="enabled"><option value="yes">接收</option><option value="no" ${rule.enabled?'':'selected'}>暂停接收</option>
    ${existing?'<option value="reset">移除项目策略，沿用上级限制</option>':''}</select></label>
    <fieldset><legend>允许的任务类型</legend>
      ${d.kinds.map(k=>`<label><input type="checkbox" name="kind" value="${k}" ${rule.kinds.includes(k)?'checked':''}>${stationKinds[k]}</label>`).join('')}
    </fieldset>
    <label>排队上限（秒）<input type="number" name="wait" min="0" max="86400" step="1" placeholder="留空不额外限制，0 表示不排队等待" value="${rule.wait??''}"></label>
    <p class="bc-effect"></p>`);
  const form=dlg.querySelector('form'),field=form.elements;
  const submit=dlg.querySelector('[type=submit]');
  const error=dlg.querySelector('.bc-error');
  function explain(){
    const reset=field.enabled.value==='reset';
    if(!node)field.coverage.disabled=reset;
    field.wait.disabled=reset;
    form.querySelector('fieldset').disabled=reset;
    const scope=node?'快照和已纳入管理的本机任务':field.coverage.value==='direct'?'同名项目的快照和本机任务':'同名项目的快照';
    const effect=reset?'快照沿用节点及项目组限制。本机任务只受工作站资源限制。':
      (field.enabled.value==='no'?'暂停接收':'将策略应用于')+scope+'。';
    form.querySelector('.bc-effect').textContent=effect+' 已排队和执行中的任务继续运行。';
    submit.textContent=reset?'确认移除':field.enabled.value==='no'?'确认暂停':'确认保存';
  }
  form.onchange=explain;
  explain();
  form.onsubmit=async event=>{
    event.preventDefault();
    if(ui.saving)return;
    const payload={action:node?'node':field.enabled.value==='reset'?'reset':'project',previous:d.config.revision};
    if(!node){
      payload.project=field.project.value.trim();
      if(!buildLabel.test(payload.project)){error.textContent='请填写有效项目名，以字母、数字或下划线开头。';return;}
      if(!name&&Object.hasOwn(d.config.projects,payload.project)){error.textContent='项目已有策略，请从列表调整。';return;}
    }
    if(payload.action!=='reset'){
      if(!node)payload.direct=field.coverage.value==='direct';
      const kinds=new FormData(form).getAll('kind');
      if(!kinds.length){error.textContent='请至少选择一种任务类型。';return;}
      payload.rule={enabled:field.enabled.value==='yes',kinds,wait:field.wait.value===''?null:Number(field.wait.value)};
    }
    ui.saving=true;
    error.textContent='';
    const controls=[...form.elements].filter(e=>!e.disabled);
    controls.forEach(e=>e.disabled=true);
    try{
      const result=await api(buildPath,payload);
      if(ui!==buildUI)return;
      d.config=result.config;
      ui.message=`${payload.project||d.hostname} · ${payload.action==='reset'?'已恢复上级限制':'策略已保存'}`;
      dlg.close();
      renderBuildConfig(true);
    }catch(e){
      error.textContent=e.message;
      controls.forEach(c=>c.disabled=false);
      if(e.status===409)submit.disabled=true;
    }finally{ui.saving=false;}
  };
}

// Generate configuration in the browser. Never submit SSH aliases, paths or commands to the API.
function buildTemplate(button,d){
  const client=button.dataset.build==='connect';
  const dlg=buildDialog(button,client?'接入客户端':'生成项目任务文件',`
    ${client?`<p>在发起任务的机器配置 <code>~/.config/xdocker/build.json</code>。已有节点时只合并 nodes 中的新条目，保留原默认节点。</p>
    <label>节点别名<input name="alias" maxlength="80" required value="build-01"></label>
    <label>连接方式<select name="mode"><option value="ssh">SSH 远程连接</option><option value="local">本机 Linux 节点</option></select></label>
    <label>已有 SSH 主机别名<input name="host" required placeholder="例如 build-host"></label>`:
    `<p>核对命令后合入项目的 <code>.xdocker/build.yaml</code>。已有配置时只合并所需任务。不要嵌套调用调度工具。</p>
    <label>项目名<input name="project" required maxlength="80" value="${esc(button.dataset.project)}"></label>
    <label>任务名<input name="task" required maxlength="80" value="check"></label>
    <label>类型<select name="kind">${Object.entries(stationKinds).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select></label>
    <label>仓库内目录<input name="directory" required value="."></label>
    <label>命令参数（JSON 数组，勿填凭据）<textarea name="args" required rows="2" placeholder='["go", "test", "./internal/example"]'></textarea></label>`}
    <p>仅在浏览器生成预览。不会上传、执行或写入仓库。</p>
    <div hidden class="bc-preview"><label>配置内容<textarea readonly rows="8"></textarea></label><code></code></div>`);
  const form=dlg.querySelector('form'),f=form.elements;
  const result=form.querySelector('.bc-preview'),error=form.querySelector('.bc-error');
  const submit=form.querySelector('[type=submit]');
  submit.textContent='生成预览';
  form.oninput=()=>{
    if(client)f.host.disabled=f.mode.value==='local';
    result.hidden=true;
    error.textContent='';
  };
  form.onsubmit=e=>{
    e.preventDefault();
    let value,hint;
    if(client){
      const alias=f.alias.value.trim(),ssh=f.host.value.trim();
      if(!buildLabel.test(alias)||(!f.host.disabled&&!/^[a-zA-Z0-9][a-zA-Z0-9_.-]*$/.test(ssh))){
        error.textContent='请检查节点名和 SSH 别名。';return;
      }
      const node={hostname:d.hostname,checkout:d.checkout,...(f.host.disabled?{local:true}:{ssh})};
      value={default:alias,nodes:{[alias]:node}};
      hint=`xdocker-build doctor --node ${alias}`;
    }else{
      const project=f.project.value.trim(),task=f.task.value.trim(),dir=f.directory.value.trim();
      if(!buildLabel.test(project)||!buildLabel.test(task)||!dir||dir.startsWith('/')||dir.split('/').includes('..')||/[\\\x00-\x1f]/.test(dir)){
        error.textContent='请检查项目名、任务名和仓库相对路径。';return;
      }
      let command;
      try{command=JSON.parse(f.args.value);}catch{command=null;}
      if(!Array.isArray(command)||!command[0]||command.some(s=>typeof s!=='string'||s.includes('\0'))){
        error.textContent='请填写非空的 JSON 字符串数组。';return;
      }
      value={project,tasks:{[task]:{kind:f.kind.value,dir,command}}};
      hint=`xdocker-build run --task ${task} --list`;
    }
    result.hidden=false;
    result.querySelector('code').textContent=hint;
    const preview=result.querySelector('textarea');
    preview.value=JSON.stringify(value,null,2);
    preview.focus();
    preview.select();
  };
}

document.addEventListener('click',event=>{
  const button=event.target.closest('#build-ui [data-build]');
  if(!button||buildUI.busy||buildUI.dialog)return;
  const key=button.dataset.build;
  if(key==='refresh'){
    buildUI.message='';
    loadBuildConfig();
  }else if(key==='task'||key==='connect')buildTemplate(button,buildUI.data);
  else if(buildUI.data.writable)editBuildRule(button,buildUI.data);
});
window.addEventListener('hashchange',()=>{
  if(!buildUI.saving)buildUI.dialog?.close();
});
