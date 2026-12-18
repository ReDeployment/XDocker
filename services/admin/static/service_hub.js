'use strict';
const serviceHubUI={data:null,error:'',loading:false,drafts:{},editor:null,busy:false};
const hubViews={services:'系统服务',records:'操作记录'};
const hubMessages={XD_SERVICE_BINDING_UNAVAILABLE:'接入地址或服务授权已变化，请重新选择。',XD_SERVICE_REVISION_CONFLICT:'项目已被修改，请重新读取登记。',XD_SERVICE_POLICY_REVISION_CONFLICT:'主机接入策略版本已变化。',XD_SERVICE_DOMAIN_CONFLICT:'域名已被其他入口使用。',XD_SERVICE_ACTION_NOT_GRANTED:'该服务尚未获准执行此操作。',XD_SERVICE_OPERATIONS_DISABLED:'运行操作尚未开启；登记和读取仍可使用。',XD_SERVICE_NOT_SUPERVISED:'该项目由自己的开发进程运行，尚未关联系统服务。',XD_SERVICE_STATUS_UNAVAILABLE:'无法读取 systemd 状态，请检查主机权限与服务名称。',XD_SERVICE_DEFINITION_CHANGED:'服务定义或加载状态已变化，操作已阻断，请重新核对授权。',XD_SERVICE_OBSERVATION_CHANGED:'服务运行状态发生变化，请重新读取后确认。',XD_SERVICE_CONFIRMATION_REQUIRED:'请输入完整目标名称确认。',XD_SERVICE_COMMAND_TIMEOUT:'命令已超时，结果未确认；请先检查实际状态。',XD_SERVICE_ACTION_REJECTED:'系统拒绝了本次服务操作，请检查权限与服务日志。',XD_SERVICE_RUNTIME_UNCONFIRMED:'命令返回后实际服务状态仍未确认。',XD_GATEWAY_APPLY_DISABLED:'主机尚未启用 XDocker 网关。',XD_GATEWAY_PLAN_CHANGED:'项目或入口配置发生变化，请重新预览。',XD_GATEWAY_CONFIG_CHECK_FAILED:'Nginx 配置检查失败，原配置保持保留。',XD_GATEWAY_PORT_IN_USE:'网关端口已被占用，请检查主机接入策略。',XD_GATEWAY_BIND_PERMISSION_REQUIRED:'网关尚无绑定标准端口的权限，请按接入指南配置 XDocker 的标准端口授权。',XD_GATEWAY_OWNER_UNCONFIRMED:'无法确认网关进程归属，本次未接管已有 Nginx。',XD_GATEWAY_RUNTIME_UNCONFIRMED:'网关实际加载版本未确认，请检查回退记录与实际入口。',XD_SERVICE_PROXY_LOOP:'目标地址指向网关本身，请更换接入端口。',XD_SERVICE_MONITOR_UNAVAILABLE:'资源监控分组尚未登记或已被移除。'};
Object.assign(hubMessages,{XD_GATEWAY_ADDRESS_UNAVAILABLE:'网关监听地址尚未就绪，正在等待网络或 VPN 恢复。',XD_GATEWAY_BIND_FAILED:'网关监听失败，请核对主机网络与运行日志。',XD_GATEWAY_PENDING_CONFIGURATION:'存在尚未应用的修改，自动恢复不会发布这些修改。',XD_GATEWAY_ACTIVE_CONFIGURATION_CHANGED:'已应用的网关文件发生变化，请先人工核对。',XD_GATEWAY_RELOAD_FAILED:'网关启动或重新加载失败，正在核对恢复结果。',XD_GATEWAY_RESTORE_UNCONFIRMED:'网关恢复结果尚未确认。'});
Object.assign(hubMessages,{
 XD_SERVICE_READ_MATCH_REQUIRED:'服务归属已变化或证据不足，请刷新后重新核对。',
 XD_SERVICE_PROJECT_MERGE_INVALID:'登记或目录条件已变化，请刷新后重新选择。',
 XD_SERVICE_PROJECT_HAS_ENTRIES:'这个项目下还有其他网站入口，请在网站入口逐条管理。',
 XD_SERVICE_GRANT_INVALID:'授权请求无效，请刷新后重试。',
 XD_SERVICE_BATCH_INVALID:'请选择要绑定的服务和关联项目。',
 XD_SERVICE_UNIT_ALREADY_BOUND:'有服务已绑定，请关闭窗口并刷新清单。',
 XD_SERVICE_CONFIGURATION_CHANGED:'主机授权或项目已变化，请刷新后重新核对。'
});
const hubText=value=>hubMessages[value]||value;
const hubButton=(text,data={},blocked=false)=>`<button type="button" ${Object.entries(data).map(([k,v])=>`data-hub-${k}="${esc(v)}"`).join(' ')} ${blocked||serviceHubUI.busy?'disabled':''}>${esc(text)}</button>`;
let overviewCheck=null;
const overviewPages={containers:1,sites:1};
function resetServiceHub(){if(typeof clearProjectGroups==='function')clearProjectGroups();serviceHubUI.serviceTeam='';serviceHubUI.serviceProject='';serviceHubUI.serviceFilter='all';overviewCheck=null;overviewPages.containers=overviewPages.sites=1;serviceHubUI.data=null;serviceHubUI.error='';serviceHubUI.drafts={};serviceHubUI.editor=null;sitesUI.source='all';sitesUI.project='';sitesUI.lastView='';$('hub-dialog')?.close();}
async function loadServiceHub(){
 if(!loggedIn||serviceHubUI.loading)return;
 serviceHubUI.loading=true;
 let completed;
 serviceHubUI.pendingRequest=new Promise(resolve=>{completed=resolve;});
 const catalog=current==='projects';
 const inspect=current==='service-hub'&&moduleViews['service-hub']==='services';
 const suggest=catalog&&moduleViews.projects==='suggestions'&&!serviceHubUI.data?.suggestions;
 try{const data=await api(inspect?'service-hub?project_services=1':catalog?'service-hub?links=1'+(suggest?'&suggestions=1':''):'service-hub');
   if(catalog&&!suggest&&data.identity?.org?.revision===serviceHubUI.data?.identity?.org?.revision)
     data.suggestions=serviceHubUI.data?.suggestions;
   if(inspect&&!data.project_services)data.project_services={candidates:{},unavailable:['unsupported']};
   if(loggedIn){if(catalog&&!data.identity)data.identity=null;serviceHubUI.data=data;serviceHubUI.error='';}}
 catch(error){serviceHubUI.error=error.message;}
 finally{
   serviceHubUI.loading=false;completed();
   if(loggedIn){
     if(current==='service-hub'||current==='projects')renderServiceHubPage();
     if(current==='sites')renderSitesPage();
     if(current==='overview'){
       if(!overviewCheck&&canCheckOverview())checkNativeOverviewSites();
       else render();
     }
   }
 }
}
const hubEndpoint=(alias,d=serviceHubUI.data)=>{const e=d?.endpoints[alias];return e?`${e.scheme}://${hubEndpointAddress(e)}`:'接入地址待核对';};
function hubEntry(project,data,applied){const port=project.tls?data.gateway?.https_port:data.gateway?.http_port,suffix=port===(project.tls?443:80)?'':':'+port;return applied&&project.enabled&&port?`<a href="${project.tls?'https':'http'}://${esc(project.domain)}${suffix}" target="_blank" rel="noreferrer">${esc(project.domain)} ↗</a>`:esc(project.domain);}
function hubRecoveryNotice(gateway){
 const r=gateway?.recovery;if(!r)return '';
 if(r.state==='waiting-address')return '网关正在等待监听地址就绪，将自动重试。';
 if(r.state==='retrying')return '网关尚未恢复，正在自动重试。'+(r.error?hubText(r.error):'');
 if(r.state==='blocked')return '网关自动恢复已受保护条件阻止：'+hubText(r.error||'XD_GATEWAY_RESTORE_UNCONFIRMED');
 if(r.state==='stale'||r.state==='unavailable')return '网关自动恢复检查未确认，请核对 XDocker 服务与运行日志。';
 return '';
}
function hubRecoveryRows(gateway){
 const r=gateway?.recovery;
 const label={ready:'自动恢复检查正常','not-configured':'尚未应用网关配置','waiting-address':'等待监听地址就绪',retrying:'正在重试',blocked:'等待人工核对',stale:'检查已过期',unavailable:'检查状态不可用'}[r?.state]||'尚未报告';
 return `<div class="stack-row"><span>自动恢复</span><strong>${esc(label)}</strong></div>${r?.next_check_at?`<div class="stack-row"><span>${r.state==='stale'?'原定检查':'下次检查'}</span><span>${date(r.next_check_at*1000)}</span></div>`:''}`;
}
const overviewPageSize=8;

function overviewSites(hub){
  const run=overviewCheck;
  const sites=(hub?.projects||[]).map(p=>{
    const target=hubEndpoint(p.endpoint,hub);
    const base={domain:p.domain,target};
    if(!p.enabled)return {...base,label:'未启用'};
    if(!p.endpoint_available||!hub.endpoints[p.endpoint])return {...base,label:'目标已失效',type:'warn',issue:true};
    const check=run?.results.get(p.id);
    const saved=p.health||p.last_health;
    const result=check&&check.revision===p.revision&&run.policy===hub.policy_sha256&&
      (!saved||saved.at<=check.at)?check:null;
    if(result?.error)return {...base,label:'检查失败',type:'warn',detail:result.error,issue:true};
    const health=result?.health||saved;
    if(!health)return {...base,label:'未检查',unchecked:true};
    const ok=health.state==='healthy';
    const label=ok?'连接正常':health.status?'HTTP '+health.status:'无法连接';
    return {...base,label,type:ok?'good':'bad',issue:!ok,detail:date(health.at*1000)};
  });
  // Deployment sites expose a service name and a separate public probe, not a hub endpoint.
  for(const s of snapshot.sites||[]){
    const probe=s.enabled&&s.probe;
    const issue=probe?.status==='failed';
    sites.push({domain:s.domain,target:'部署服务 · '+s.service,issue,
      label:!s.enabled?'未启用':!probe?'未检查':issue?'公网异常':'公网可达',
      type:probe?(issue?'bad':'good'):'',detail:probe?date(probe.at):'',unchecked:s.enabled&&!probe});
  }
  const priority=s=>s.type==='bad'?0:s.issue?1:2;
  return sites.sort((a,b)=>priority(a)-priority(b));
}

function overviewTable(list, label, items, title, status, row){
  const total=items.length,pages=Math.max(1,Math.ceil(total/overviewPageSize));
  const page=Math.min(overviewPages[list],pages);
  overviewPages[list]=page;
  if(!total)return '';
  const start=(page-1)*overviewPageSize;
  const rows=items.slice(start,start+overviewPageSize).map(row).join('');
  const pager=pages>1?`<div role="navigation" class="overview-pager" data-overview-list="${list}" aria-label="${label}分页">
    <span>共 ${total} 个 · 第 ${page} / ${pages} 页</span>
    <button data-overview-page="-1" ${page===1?'disabled':''}>上一页</button>
    <button data-overview-page="1" ${page===pages?'disabled':''}>下一页</button>
  </div>`:'';
  return `<table class="overview-table" aria-label="${label}"><thead><tr><th>${title}</th><th>${status}</th></tr></thead><tbody>${rows}</tbody></table>${pager}`;
}

function overviewContainerPanel(containers,running,available){
  const body=available?overviewTable('containers','容器',containers,'项目 / 服务及容器名','运行状态',c=>`<tr data-overview-container>
    <td><strong>${esc(c.project)} / ${esc(c.service)}</strong><small>${esc(c.name)}</small></td>
    <td>${stateBadge(c.state)}</td>
  </tr>`):'';
  const summary=body?`运行中 ${running} · 未运行 ${containers.length-running}`:
    available?'当前没有托管容器。':'无法读取 Docker 容器清单，请重新检查连接。';
  return panel('服务运行状态','XDocker 启动的容器',
    `<div class="overview-summary"><p>${summary}</p></div>${body}`,
    '<a href="#services/logs">容器日志</a>');
}

function overviewSitePanel(sites,hub){
  const run=overviewCheck,total=sites.length;
  const table=overviewTable('sites','站点',sites,'网站域名 / 转发目标','连接状态 / 检查时间',s=>`<tr data-overview-site>
    <td><strong>${esc(s.domain)}</strong><small>${esc(s.target)}</small></td>
    <td>${badge(s.label,s.type)}${s.detail?`<small>${esc(s.detail)}</small>`:''}</td>
  </tr>`);
  let progress='';
  if(run){
    const status=run.running?'正在检查':run.interrupted?'检查中断':'本轮完成';
    const failed=run.results.size-run.healthy-run.errors;
    progress=`${status} ${run.results.size}/${run.total} · 正常 ${run.healthy} · 异常 ${failed}`;
    if(run.errors)progress+=' · 检查失败 '+run.errors;
    if(total>run.total)progress+=' · 另 '+(total-run.total)+' 个未参与';
  }
  const error=serviceHubUI.error?`<p role="alert">入口读取失败，${esc(hubText(serviceHubUI.error))} <button data-hub-refresh="yes">重试</button></p>`:'';
  const message=!hub&&!error?'正在读取网站入口…':hub&&!hub.configuration_writable?'当前为只读模式，仅显示已有检查记录。':progress;
  const content=table||(hub&&!error?'<p class="empty">暂无已登记的网站入口。</p>':'');
  return panel('站点连接检查','打开概览时检查已启用的独立项目转发目标',
    `<div class="overview-summary">${error}<p role="status" data-overview-progress>${message}</p></div>${content}`,
    '<a href="#sites/overview">网站入口</a>');
}

function renderNativeOverview(){
  const hub=serviceHubUI.data;
  const sites=overviewSites(hub);
  const haveProjects=!!hub&&!serviceHubUI.error;
  const containers=[...(snapshot.log_services||[])].sort((a,b)=>
    Number(a.state==='running')-Number(b.state==='running')||
    a.project.localeCompare(b.project)||a.service.localeCompare(b.service));
  const running=containers.filter(c=>c.state==='running').length;
  const haveContainers=snapshot.container_inventory_available!==false&&snapshot.engine.available!==false;
  const issues=sites.filter(s=>s.issue).length;
  const hasResults=issues>0||sites.some(s=>s.type==='good');
  const unchecked=sites.filter(s=>s.unchecked).length;
  const cards=[
    ['运行容器',haveContainers?running:'—',haveContainers?`共 ${containers.length} 个托管容器`:'Docker 清单不可用'],
    ['网站入口',haveProjects?sites.length:'—','全部登记的域名'],
    ['需要关注',haveProjects&&hasResults?issues:'—','连接异常、检查失败或目标失效'],
    ['尚未检查',haveProjects?unchecked:'—','暂无结果的已启用入口'],
  ];
  const button=`<button class="primary" data-overview-check ${!canCheckOverview()?'disabled':''}>${overviewCheck?.running?'正在检查…':'检查所有站点'}</button>`;
  return `<div class="intro"><h2>运行概览</h2>${button}</div><div class="kpis">${cards.map(([label,value,note])=>`<article class="kpi"><div class="kpi-label">${label}</div><strong>${value}</strong><small>${note}</small></article>`).join('')}</div><div class="columns overview-columns">`+
    overviewContainerPanel(containers,running,haveContainers)+
    overviewSitePanel(sites,hub)+'</div>';
}

function canCheckOverview(){
  const hub=serviceHubUI.data;
  return current==='overview'&&loggedIn&&snapshot?.runtime_mode==='native'&&connection.ready&&
    !serviceHubUI.error&&hub?.configuration_writable&&!overviewCheck?.running&&
    hub.projects.some(p=>p.enabled&&p.endpoint_available);
}

async function checkNativeOverviewSites(){
  if(!canCheckOverview())return;
  const hub=serviceHubUI.data;
  const projects=hub.projects.filter(p=>p.enabled&&p.endpoint_available);
  const run={running:true,policy:hub.policy_sha256,total:projects.length,results:new Map(),healthy:0,errors:0};
  overviewCheck=run;
  const paint=()=>{if(current==='overview'&&loggedIn&&overviewCheck===run)render();};
  paint();
  async function worker(){
    while(projects.length&&overviewCheck===run&&loggedIn&&connection.ready&&!serviceHubUI.error){
      const p=projects.shift();
      const check={revision:p.revision};
      try{
        const {result}=await api('service-hub/projects/'+encodeURIComponent(p.id)+'/health',{});
        check.health=result;
        check.at=result.at;
        if(result.state==='healthy')run.healthy++;
      }catch(error){
        check.error=hubText(error.message);
        check.at=Date.now()/1000;
        run.errors++;
      }
      run.results.set(p.id,check);
      paint();
    }
  }
  await Promise.all(Array.from({length:3},worker));
  if(overviewCheck!==run)return;
  run.running=false;
  run.interrupted=projects.length>0;
  paint();
  await loadServiceHub();
}

// The shell refreshes every five seconds. Only entering the overview starts a new automatic run.
window.addEventListener('hashchange',()=>{if(current!=='overview')overviewCheck=null;});
document.addEventListener('click',event=>{
  if(event.target.closest('[data-overview-check]:enabled'))checkNativeOverviewSites();
  const page=event.target.closest('[data-overview-page]:enabled');
  if(page){
    const list=page.closest('[data-overview-list]').dataset.overviewList;
    overviewPages[list]=Math.max(1,overviewPages[list]+Number(page.dataset.overviewPage));
    render();
  }
});

function projectHealth(project){
 const observation=project.health||project.last_health;
 if(!observation)return badge('尚未检查');
 const healthy=observation.state==='healthy';
 const label=project.health?(healthy?'连接正常':'连接异常'):(healthy?'上次正常':'上次异常');
 const detail=!healthy&&observation.status?' · HTTP '+esc(observation.status):'';
 return badge(label,healthy?'good':'warn')+`<small>检查于 ${esc(date(observation.at*1000))}${detail}</small>`;
}

const projectCatalog=data=>data.project_groups||data.projects;

function registeredProjectsPanel(data){
 const applied=data.gateway?.runtime_verified&&data.gateway.fingerprint===data.gateway.applied_fingerprint;
 const delivery={external:'项目自行部署',source:'源码构建',binary:'二进制',image:'容器镜像'};
 const hasFailedCheck=project=>{
   const observation=project.health||project.last_health;
   return Boolean(observation&&observation.state!=='healthy');
 };
 const entryById=new Map(data.projects.map(p=>[p.id,p]));
 const projects=filteredCatalog(data).sort((a,b)=>Number(hasFailedCheck(b))-Number(hasFailedCheck(a)));
 const rows=projects.map(p=>{
   const entries=(p.entries||[p]).map(e=>entryById.get(e.id));
   const failed=entries.find(hasFailedCheck);
   const multi=entries.length>1;
   const pending=Object.entries(data.identity?.ambiguous||{}).some(([k,list])=>list.includes(p.id)&&!Object.hasOwn(data.identity.manual,k));
   const links=hubButton(pending?'核对关联':'项目关联',{links:p.id},!data.identity);
   const viewEntries=`<a href="#sites/overview" data-hub-site-project="${esc(p.id)}">管理 ${entries.length} 个入口 →</a>`;
   const suggested=!!p.merge_candidates?.length;
   const merge=projects.length>1&&p.merge_candidates
     ?hubButton(suggested?'合并项目登记':'手动归并',{'merge-project':p.id,...(suggested?{}:{'merge-manual':'yes'})},
       !data.configuration_writable):'';
   return `<tr>
   <td class="hub-project-name"><strong>${esc(p.name)}</strong><small>${esc(p.id)}</small>${projectBadges(data,p.id)}${p.directory?`<small>${esc(p.directory)}</small>`:''}</td>
   <td>${multi?viewEntries:hubEntry(p,data,applied)+`<small>${esc(hubEndpoint(p.endpoint,data))}</small>`}</td>
   <td>${multi?(failed?`<small>${esc(failed.domain)}</small>`+projectHealth(failed):'请到网站入口检查'):projectHealth(p)}${p.monitor?`<small>资源分组：${esc(p.monitor)}</small>`:''}</td>
   <td>${esc(delivery[p.delivery])}</td>
   <td><div class="actions">${multi?'':hubButton('检查连接',{health:p.id},!data.configuration_writable)}${hubButton('编辑',{edit:p.id},!data.configuration_writable)}${links}${groupTagAction(data,p.id)}${merge}${p.monitor?'<a href="#resources/apps">查看资源</a>':''}</div></td>
   </tr>`;
 });
 const list=rows.length?table(['项目','域名 / 目标','连接检查','交付方式','操作'],rows):
   '<p class="empty">'+(projectCatalog(data).length?'没有符合筛选条件的项目。':'尚未登记项目')+'</p>';
 const add=hubButton('登记项目',{edit:'new'},!data.configuration_writable||!Object.keys(data.endpoints).length);
 return panel('项目登记',`共 ${projects.length} 个项目`,catalogToolbar(data)+`<div class="hub-project-list">${list}</div>`,add);
}

function boundSystemServices(data){
 const bindings=[];
 for(const project of projectCatalog(data)){
   for(const alias of project.bound_services||(project.service?[project.service]:[])){
     if(Object.hasOwn(data.services,alias))bindings.push({alias,project,grant:data.services[alias]});
   }
 }
 return bindings;
}

function boundServiceControls(project,grant,alias,operationsEnabled){
   const labels={start:'启动',stop:'停止',restart:'重启'};
   const writes=Object.keys(labels).filter(action=>grant.actions.includes(action));
   const fullControl=writes.includes('start')&&writes.includes('stop');
   const canOperate=project.endpoint_available&&operationsEnabled&&writes.length>0;
   let permission=project.endpoint_available?'仅查看':'不可操作';
   if(canOperate)permission=fullControl?'可启停':'可'+writes.map(a=>labels[a]).join('、');
   const reason=!project.endpoint_available?'项目目标绑定失效':writes.length&&!operationsEnabled?'运行操作未开启':'';
   const buttons=[];
   if(project.endpoint_available){
     buttons.push(hubButton('查看状态',{status:project.id,alias}));
     if(grant.actions.includes('logs'))buttons.push(hubButton('查看日志',{logs:project.id,alias}));
     if(canOperate)buttons.push(hubButton('服务操作',{action:project.id,alias}));
   }
   return {permission,reason,buttons};
}

const serviceFilters={all:'全部项目',discovered:'待授权',pending:'待绑定',bound:'已绑定',review:'归属待核对',empty:'未发现匹配'};

function reviewGrantOptions(data){
 const units=new Map();
 for(const project of projectCatalog(data)){
   if(!project.endpoint_available)continue;
   for(const candidate of data.project_services?.candidates[project.id]||[]){
     if(!candidate.can_review_read)continue;
     if(!units.has(candidate.unit))units.set(candidate.unit,[]);
     units.get(candidate.unit).push({project,reasons:candidate.reasons});
   }
 }
 return units;
}

function projectServicePanel(data, actions){
 const scan=data.project_services,issues=scan?.unavailable||[];
 const reviewOptions=data.operations_enabled?reviewGrantOptions(data):new Map();
 const sourceNames={native:'原生主机',user:'用户级 systemd',system:'系统级 systemd',listeners:'监听端口',addresses:'本机地址',unsupported:'主机发现接口'};
 const filter=serviceHubUI.serviceFilter||'all';
 const focus=serviceHubUI.serviceProject;
 const rows=projectCatalog(data).filter(p=>(!focus||p.id===focus)&&matchesTeam(data.org,p.id,serviceHubUI.serviceTeam)).map(project=>{
   const entries=[],states=new Set();
   function add(state,html){
     states.add(state);
     if(filter==='all'||filter===state)entries.push(html);
   }
   const aliases=project.bound_services||(project.service?[project.service]:[]);
   for(const alias of aliases){
     const grant=Object.hasOwn(data.services,alias)?data.services[alias]:null;
     if(!grant){add('bound',`<li><strong>${esc(alias)}</strong> ${badge('绑定授权已失效','warn')}</li>`);continue;}
     const controls=boundServiceControls(project,grant,alias,data.operations_enabled);
     add('bound',`<li><strong>${esc(grant.unit)}</strong> ${badge('已绑定','good')}
       <small>${grant.scope==='user'?'用户级':'系统级'} · ${esc(controls.permission)} ${esc(controls.reason)}</small>
       <div class="actions">${controls.buttons.join('')}</div></li>`);
   }
   for(const candidate of scan?.candidates[project.id]||[]){
     const {alias,scope,unit,reasons,suggested}=candidate;
     const state=suggested?(alias?'pending':'discovered'):'review';
     const access=suggested?(alias?'已授权 · 待绑定':'已发现 · 待授权'):'归属待核对';
     let next;
     if(alias){
       next=hubButton('核对绑定',{batch:'yes','bind-alias':alias},!data.configuration_writable||!data.batch_binding_available||!project.endpoint_available);
     }else if(candidate.can_grant_read&&project.endpoint_available&&data.operations_enabled){
       next=hubButton('授权',{grant:project.id,unit,scope});
     }else if(scope==='user'&&reviewOptions.has(unit)){
       next=hubButton('选择项目并授权',{'review-grant':unit});
     }else if(scope==='system'&&unit==='docker.service'){
       next='<a href="#services/logs">查看对应容器的日志 →</a>';
     }else{
       const reason=!data.operations_enabled?'主机未开启管理操作。':issues.length?'请刷新并重新检查主机服务。':
         !suggested?'请核对项目目录和登记端口后刷新。':!project.endpoint_available?'请先修复项目的接入地址。':
         '此单元需要主机管理员核对私有服务策略。';
       next=`<small>${esc(reason)}</small>`;
     }
     add(state,`<li><strong>${esc(unit)}</strong> ${badge(access,alias?'blue':'warn')}
       <small>${scope==='user'?'用户级':'系统级'} · ${suggested?'匹配依据':alias?'已授权':'尚未授权'} · ${esc(bindingReasons(reasons))}</small>${next}</li>`);
   }
   if(!states.size&&scan&&!issues.length)states.add('empty');
   const emptyText=!scan?(serviceHubUI.error?'读取失败，请刷新重试':'正在检查服务…'):issues.length?'发现未完成':'未发现匹配的 systemd 服务';
   return {states,html:`<tr data-service-project="${esc(project.id)}"><td><strong>${esc(project.name)}</strong><small>${esc(project.domain)}</small></td>
     <td>${entries.length?`<ul>${entries.join('')}</ul>`:esc(emptyText)}</td></tr>`};
 });
 const visible=rows.filter(row=>filter==='all'||row.states.has(filter));
 const options=Object.entries(serviceFilters).map(([key,label])=>{
   const count=key==='all'?rows.length:rows.filter(row=>row.states.has(key)).length;
   return `<option value="${key}" ${key===filter?'selected':''}>${label}（${count}）</option>`;
 }).join('');
 const filterField=(focus?'':groupPicker('service-team',data.org,serviceHubUI.serviceTeam))+(focus?`<div class="service-filter">当前项目 · ${esc(focus)} ${hubButton('查看全部项目',{'all-projects':'yes'})}</div>`:'')+`<label class="service-filter">筛选项目 <select data-project-service-filter>${options}</select></label>`;
 const alert=issues.length?`<p class="hub-alert" role="alert">未能完整检查${esc(issues.map(source=>sourceNames[source]||source).join('、'))}。可刷新重试。</p>`:'';
 const content=visible.length?table(['登记项目','系统服务与接入状态'],visible.map(row=>row.html)):
   `<p class="panel-body">${rows.length?'当前筛选没有项目。':'尚未登记项目。'}</p>`;
 return panel('项目与系统服务',`${rows.length} 个登记项目`,alert+filterField+'<div class="project-service-list">'+content+'</div>',actions);
}


function renderServiceHubPage(){
 if(location.hash==='#service-hub/gateway'){current='sites';moduleViews.sites='gateway';location.replace('#sites/gateway');render();if(loggedIn)loadServiceHub();return;}
 const projectEntry=current==='projects';
 const d=serviceHubUI.data,view=projectEntry?'projects':moduleViews['service-hub'],errors=[serviceHubUI.error,d?.gateway?.error].filter(Boolean);
 if(d?.projects.some(p=>!p.endpoint_available||!p.service_available||p.monitor_available===false))errors.push('部分项目的接入绑定已失效，请重新核对登记。');
 if(d?.operations.some(o=>o.state==='unconfirmed'))errors.push('有运行操作结果未确认，请在操作记录中核对实际状态，勿自动重复执行。');
 if(hubRecoveryNotice(d?.gateway))errors.push(hubRecoveryNotice(d.gateway));
 if(d?.gateway?.last_error)errors.push(d.gateway.last_error.rollback_verified?'上次网关应用失败，已核对恢复结果；请重新预览后处理。':'上次网关应用或回退结果未确认，请先核对实际入口与网关进程。');
 let body=serviceHubUI.error?'':'<div class="empty">正在读取独立服务接入…</div>';
 if(d){
  if(view==='projects')body=projectSection(d);
  if(view==='services'){
    const bindings=boundSystemServices(d);
    const free=Object.keys(d.services).length-bindings.length;
    const groups=readGrantGroups(d);
    const count=groups.reduce((sum,g)=>sum+g.rows.length,0);
    const grant=hubButton(`批量授权（${count}）`,{'batch-grant':'yes'},
      !count||!d.operations_enabled||!d.batch_read_grants_available);
    const bind=hubButton(`批量绑定（${free}）`,{batch:'yes'},
      !free||!d.batch_binding_available||!d.configuration_writable||!projectCatalog(d).some(p=>p.endpoint_available));
    if(!d.project_services&&!serviceHubUI.loading&&!serviceHubUI.error)loadServiceHub();
    body=projectServicePanel(d,serviceHubUI.serviceProject||serviceHubUI.serviceTeam?'':`<div class="actions hub-bulk-actions">${grant}${bind}</div>`);
  }
  if(view==='records')body=panel('运行操作记录','结果持久保存；超时或重载不自动重放操作',table(['时间','项目 / 操作','结果','说明'],[...d.operations].reverse().map(o=>`<tr><td>${date(o.at*1000)}</td><td>${esc(o.project)}<small>${esc(o.result?.unit||'')}</small><small>${esc(o.action)}</small></td><td>${badge(o.state==='observed'?'状态已核对':'结果未确认',o.state==='observed'?'good':'warn')}</td><td>${esc(hubText(o.error||'systemd 实际状态符合预期；业务健康仍需单独检查。'))}</td></tr>`)));
  if(!Object.keys(d.endpoints).length&&view!=='records')body='<div class="hub-alert" role="alert">尚无已批准的接入地址。请先按独立服务接入指南准备这台主机的地址和服务清单。</div>'+body;
 }
 const alerts=(serviceHubUI.error?hubButton('重试',{refresh:'yes'}):'')+errors.map(e=>`<div class="hub-alert" role="alert">${esc(hubText(e))}</div>`).join('');
 if(projectEntry){
   renderProjectSection(body,alerts);
   if(d&&(d.identity===undefined||(moduleViews.projects==='suggestions'&&d.identity?.org&&!d.suggestions))&&!serviceHubUI.loading&&!serviceHubUI.error)loadServiceHub();
   if(serviceHubUI.lastView!=='projects')document.querySelector('.project-center').scrollIntoView({block:'start'});
   serviceHubUI.lastView='projects';
   return;
 }
 $('content').innerHTML='<div class="hub-workspace">'+alerts+verticalTabs('service-hub','独立服务分区',Object.entries(hubViews).map(([key,label])=>({key,label})),view,body)+'</div>';
 if(serviceHubUI.lastView!==view){
   const tab=$(`view-service-hub-${view}`);
   tab.scrollIntoView({block:'nearest',inline:'nearest'});
   if(window.matchMedia('(max-width:720px)').matches){
     tab.closest('.hub-workspace').scrollIntoView({block:'start'});
   }
   if(d||errors.length)serviceHubUI.lastView=view;
 }
}
function hubCapture(){const f=$('hub-form'),e=serviceHubUI.editor;if(f&&e?.kind==='project')serviceHubUI.drafts[e.draftKey]={...Object.fromEntries(new FormData(f)),enabled:f.elements.enabled.checked,__revision:e.revision};}
function hubDialog(){let dialog=$('hub-dialog');if(!dialog){dialog=document.createElement('dialog');dialog.id='hub-dialog';dialog.className='hub-dialog';document.body.append(dialog);dialog.addEventListener('cancel',event=>{if(serviceHubUI.busy)event.preventDefault();else hubCapture();});}return dialog;}
function openProjectLinks(id){
 const data=serviceHubUI.data,index=data.identity,project=projectCatalog(data).find(p=>p.id===id);
 if(!index||!project)return;
 const labels=Object.keys(index.links).filter(k=>index.links[k]===id);
 const manual=labels.filter(k=>Object.hasOwn(index.manual,k));
 const auto=labels.filter(k=>!manual.includes(k));
 const uncertain=Object.keys(index.ambiguous).filter(k=>index.ambiguous[k].includes(id)&&!Object.hasOwn(index.manual,k));
 const paths=[...new Set(project.entries.map(e=>e.directory).filter(Boolean))];
 const writable=data.operations_enabled;
 const dialog=hubDialog();
 serviceHubUI.editor={kind:'aliases',id,revision:index.revision};
 dialog.innerHTML=`<form id="hub-alias-form">
   <div class="detail-head"><h2>项目关联 · ${esc(project.name)}</h2>${hubButton('关闭',{close:'yes'})}</div>
   <div class="hub-form-body">
     <div class="project-shortcuts"><a href="#workstation/queue" data-station-project="${esc(id)}">任务队列</a>
       <a href="#workstation/history" data-station-project="${esc(id)}">读写历史</a>
       <a href="#build-config/projects" data-build-owner="${esc(id)}">构建策略</a>
       <a href="#service-hub/services" data-project-services="${esc(id)}">系统服务（${project.bound_services.length}）</a></div>
     ${paths.map(dir=>`<a href="#source-protection/scope" data-protect-dir="${esc(dir)}">查看保护范围 · ${esc(dir)}</a>`).join('')}
     <p>已关联标识 · ${auto.map(esc).join('、')}</p>
     ${uncertain.map(k=>`<div class="hub-alert">多个项目共用目录，归属待核对 · ${esc(k)}
       ${writable?`<button type="button" data-add-alias="${esc(k)}">填入此标识</button>`:''}</div>`).join('')}
     <label>手动关联的任务标识<textarea rows="3" name="aliases" ${writable?'':'readonly'} placeholder="填写任务上报的项目标识，每行一个">${esc(manual.join('\n'))}</textarea></label>
     <p>区分大小写。保存后按项目汇总已有和新产生的任务与读写记录。删除一行可解除手动关联。已有任务和备份范围保持不变。新提交会沿用关联项目所在组的构建限制。</p>
     <p id="hub-form-error" class="error" role="alert"></p>
   </div>
   <div class="dialog-actions">${hubButton('取消',{close:'yes'})}${writable?'<button type="submit" class="primary">保存关联</button>':'只读模式'}</div>
 </form>`;
 dialog.querySelectorAll('a').forEach(a=>a.addEventListener('click',()=>dialog.close()));
 dialog.querySelectorAll('[data-add-alias]').forEach(b=>b.onclick=()=>{
   const box=b.form.elements.aliases;
   box.value=[...new Set([...box.value.split(/\s+/).filter(Boolean),b.dataset.addAlias])].join('\n');
   box.focus();
 });
 dialog.showModal();
}
function hubEdit(identifier='new',entry=false){
 const d=serviceHubUI.data,row=d.projects.find(p=>p.id===identifier),createEntry=entry&&identifier==='new',draftKey=(entry?'entry:':'')+identifier,draft=serviceHubUI.drafts[draftKey]||row||{id:'',name:'',endpoint:Object.keys(d.endpoints)[0]||'',domain:'',service:'',monitor:'',delivery:'external',tls:'',enabled:false};
 serviceHubUI.editor={kind:'project',id:identifier,entry,createEntry,draftKey,revision:draft.__revision??row?.revision??0};
 const input=(name,label,extra='')=>`<label>${label}<input name="${name}" value="${esc(draft[name]??'')}" ${extra}></label>`;
 const select=(name,label,items,attrs="")=>`<label>${label}<select name="${name}" ${attrs}>${items.map(([key,label])=>`<option value="${esc(key)}" ${String(draft[name]||'')===String(key)?'selected':''}>${esc(label)}</option>`).join('')}</select></label>`;
 const hidden=names=>names.map(name=>`<input type="hidden" name="${name}" value="${esc(draft[name]??'')}">`).join('');
 const access=select('endpoint','已批准的访问地址',Object.keys(d.endpoints).map(k=>[k,k+' · '+hubEndpoint(k)]))+input('domain','访问域名','required placeholder="例如 app.home.test"')+select('tls','入口协议 / 证书',[['','HTTP'],...Object.keys(d.certificates).map(k=>[k,'HTTPS · '+k])]);
 const enabled=`<label class="hub-check"><input type="checkbox" name="enabled" ${draft.enabled?'checked':''}>纳入下一次网关配置</label>`;
 const project=input('id','项目标识','required pattern="[a-z0-9][a-z0-9-]{0,63}" '+(row?'readonly':''))+input('name','项目名称','required maxlength="80"')+select('service','主服务（可选）',[['','独立启动，暂不关联'],...Object.entries(d.services).filter(([k])=>k===row?.service||!d.projects.some(p=>(p.bound_services||[p.service]).includes(k))).map(([k,v])=>[k,v.unit+' · '+v.scope])])+input('directory','项目目录（可选）')+input('monitor','资源分组标识（可选）')+select('delivery','项目交付方式',[['external','项目自行部署'],['source','源码构建'],['binary','二进制'],['image','容器镜像']]);
 const owner=p=>projectCatalog(d).find(q=>q.id===(d.entry_owners?.[p.id]||p.id));
 const grouped=(row&&owner(row)?.entries?.length>1);
 const source=select('project','归属项目',[['','请选择'],...projectCatalog(d).map(p=>[p.id,p.name])],'required');
 const fields=createEntry?source+access:entry?hidden(['id','name','service','directory','monitor','delivery'])+
   `<p class="muted">${esc(owner(row)?.name||row.name)}</p>`+access:
   project+(row?hidden(['endpoint','domain','tls'])+`<div><label>网站入口</label>
   <a href="#sites/overview" data-hub-entry-link data-hub-site-project="${esc(row.id)}">管理网站入口 →</a></div>`:access);

 const dialog=hubDialog();dialog.innerHTML=`<form id="hub-form" method="post"><div class="detail-head"><h2>${entry?(createEntry?'新增网站入口':'编辑网站入口'):row?'编辑独立项目':'登记独立项目'}</h2>${hubButton('关闭',{'close':'yes'})}</div><div class="hub-form-body"><div class="hub-fields">${fields}</div>${!entry&&row?`<div hidden>${enabled}</div>`:enabled}<p class="muted">${entry?'保存后请在网关配置中预览并应用。':'登记不会启动项目；域名和转发目标在网站入口统一管理。'}</p></div><p id="hub-form-error" class="error" role="alert"></p><div class="dialog-actions">${row?hubButton('重读登记（放弃草稿）',{'discard':row.id,...(entry?{entryMode:'yes'}:{})})+(!entry&&!grouped||entry&&d.entry_owners?.[row.id]?hubButton('移除登记',{'remove':row.id}):''):''}${hubButton('取消',{'close':'yes'})}<button type="submit" class="primary">${entry?'保存入口':'保存登记'}</button></div></form>`;
 if(!dialog.open)dialog.showModal();
}

// The service API accepts 32 hex digits. Home can serve the console over private HTTP.
function serviceOperationKey(){
 const bytes=crypto.getRandomValues(new Uint8Array(16));
 return Array.from(bytes,byte=>byte.toString(16).padStart(2,'0')).join('');
}

function serviceTarget(project,alias){
 return 'service-hub/projects/'+encodeURIComponent(project)+'/services/'+encodeURIComponent(alias);
}

function bindingReasons(facts){
 const parts=[];
 if(facts?.listener)parts.push((facts.entry_domain?'匹配入口 '+facts.entry_domain+' · ':'')+'服务监听登记地址 '+hubEndpointAddress(facts.listener));
 if(facts?.directory)parts.push('服务工作目录位于项目内：'+facts.directory);
 if(facts?.name&&!parts.length)parts.push('仅名称相似');
 return parts.join(' · ');
}

function hubEndpointAddress({host,port}){
 return (host.includes(':')?'['+host+']':host)+':'+port;
}

function bindingOptions(editor, row, query){
 const text=query.trim().toLowerCase();
 const matches=editor.projects.filter(p=>[p.name,p.id,p.domain].some(value=>value.toLowerCase().includes(text)));
 if(!matches.length)return '<p role="status">'+(text?'未找到匹配的登记项目。':'暂无可绑定的登记项目。')+'</p>';
 const priority=p=>p.id===row.project?0:p.id===row.suggested?1:Object.hasOwn(row.evidence,p.id)?2:3;
 matches.sort((a,b)=>priority(a)-priority(b)||a.name.localeCompare(b.name,'zh-CN'));
 return matches.map(p=>{
   const current=p.id===row.project;
   const recommended=p.id===row.suggested;
   const reason=current?'':bindingReasons(row.evidence[p.id]);
   return `<button type="button" data-bind-pick="${esc(p.id)}" ${current?'aria-current="true"':''}>
     <span class="binding-choice-name"><strong>${esc(p.name)}</strong>
     ${current?badge('当前归属','blue'):''}${recommended?badge('推荐','good'):''}</span>
     <small>${esc(p.domain)}${reason?' · '+esc(reason):''}</small></button>`;
 }).join('');
}

function bindingRow(editor,row){
 const grantActions={status:'查看状态',logs:'查看日志',start:'启动',stop:'停止',restart:'重启'};
 const project=editor.projects.find(p=>p.id===row.project);
 const candidateCount=Object.keys(row.evidence).length;
 const hint=candidateCount>1?'多条线索指向不同项目，请核对候选项。':candidateCount?'只有名称线索，请核对项目。':
   row.unit_observed?'未匹配到登记项目的目录或监听地址。':'未读到该服务的 systemd 信息。';
 const candidates=editor.projects.filter(p=>Object.hasOwn(row.evidence,p.id));
 const reason=project?bindingReasons(row.evidence[project.id]):hint;
 const search=editor.projects.length>6?'<label>筛选项目<input type="search" data-bind-search autocomplete="off" placeholder="名称、标识或域名"></label>':'';
 const clues=!project&&!row.editing?candidates.slice(0,3).map(p=>`<p><b>${esc(p.name)}</b> · ${esc(bindingReasons(row.evidence[p.id]))}</p>`).join(''):'';
 return `<article class="hub-binding-row" data-bind-row="${esc(row.alias)}">
   <label class="hub-check"><input type="checkbox" aria-label="本次绑定 ${esc(row.unit)}" ${row.included?'checked':''} ${project&&!row.editing?'':'disabled'}><strong>${esc(row.unit)}</strong></label>
   <small>${row.scope==='user'?'用户级':'系统级'} · ${esc(row.actions.map(a=>grantActions[a]).join('、'))}</small>
   <div class="binding-owner"><strong>${project?'归属项目　'+esc(project.name):'待确认'}</strong>
   <button type="button" data-bind-edit aria-expanded="${row.editing}">${row.editing?'收起选择':project?'更改项目':'选择项目'}</button></div>
   <p>${row.manual&&project?'已手动选择。':''}${esc(reason)}</p>${clues}
   ${row.editing?`<div class="binding-picker" data-bind-picker>
   <div class="binding-choices" data-bind-choices role="group" aria-label="选择已登记项目">${bindingOptions(editor,row,'')}</div>
   ${search}</div>`:''}
 </article>`;
}

function batchSelections(){
 return serviceHubUI.editor.rows.filter(row=>row.included&&row.project&&!row.editing)
   .map(({alias,project})=>({alias,project}));
}

function bindingCount(form){
 const count=batchSelections().length;
 const submit=form.querySelector('[type=submit]');
 submit.textContent=count?'确认绑定 '+count+' 项':'确认绑定';
 submit.disabled=!count||serviceHubUI.busy;
}

function readGrantGroups(data){
 const groups=[];
 for(const project of projectCatalog(data)){
   if(!project.endpoint_available)continue;
   const rows=(data.project_services?.candidates[project.id]||[]).filter(row=>row.can_grant_read&&!row.alias);
   if(rows.length)groups.push({project,rows});
 }
 return groups;
}

function openBatchReadGrants(){
 const data=serviceHubUI.data,dialog=hubDialog();
 const grants=[];
 const groups=readGrantGroups(data).map(({project,rows})=>{
   const items=rows.map(({scope,unit,reasons})=>{
     const index=grants.length;
     grants.push({project:project.id,revision:project.revision,scope,unit});
     return `<label class="hub-check"><input type="checkbox" name="grant" value="${index}"><span>${esc(unit)}
       <small>${scope==='user'?'用户级':'系统级'} · ${esc(bindingReasons(reasons))}</small></span></label>`;
   }).join('');
   return `<fieldset><legend><label class="hub-check"><input type="checkbox" data-grant-group>
     <strong>${esc(project.name)}（${rows.length}）</strong></label></legend>${items}</fieldset>`;
 }).join('');
 if(!grants.length)return;
 serviceHubUI.editor={kind:'batch-read-grants',grants,policy:data.policy_sha256};
 dialog.innerHTML=`<form id="hub-bulk-grant-form"><div class="detail-head"><h2>批量授权</h2></div>
   <div class="hub-form-body"><p>允许 XDocker 查看所选服务的运行状态和最近 100 行日志。</p>
   <label class="hub-check"><input type="checkbox" data-grant-all>全选可授权服务（${grants.length}）</label>${groups}</div>
   <p id="hub-form-error" class="error" role="alert"></p>
   <div class="dialog-actions">${hubButton('取消',{close:'yes'})}<button type="submit" class="primary" disabled>确认授权 0 项</button></div></form>`;
 const form=dialog.querySelector('form');
 const all=form.querySelector('[data-grant-all]'),submit=form.querySelector('[type=submit]');
 function summarize(toggle,inputs){
   const selected=inputs.filter(input=>input.checked).length;
   toggle.checked=selected===inputs.length;
   toggle.indeterminate=selected>0&&!toggle.checked;
   return selected;
 }
 form.addEventListener('change',({target})=>{
   if(target===all||target.matches('[data-grant-group]')){
     const container=target===all?form:target.closest('fieldset');
     for(const input of container.querySelectorAll('[name=grant]'))input.checked=target.checked;
   }
   for(const group of form.querySelectorAll('fieldset')){
     summarize(group.querySelector('[data-grant-group]'),[...group.querySelectorAll('[name=grant]')]);
   }
   const count=summarize(all,[...form.querySelectorAll('[name=grant]')]);
   submit.textContent=`确认授权 ${count} 项`;
   submit.disabled=!count||serviceHubUI.busy;
 });
 dialog.showModal();
}

function openReviewGrant(unit){
 const data=serviceHubUI.data;
 const options=reviewGrantOptions(data).get(unit);
 if(!options?.length||!data.operations_enabled)return;
 options.sort((a,b)=>Number(!!b.reasons.listener)-Number(!!a.reasons.listener));
 serviceHubUI.editor={kind:'review-grant',unit,projects:new Map(options.map(({project})=>[project.id,project])),
   policy:data.policy_sha256};
 const rows=options.map(({project,reasons})=>`<label class="hub-check hub-review-option">
   <input type="radio" name="project" value="${esc(project.id)}" required>
   <span><strong>${esc(project.name)}</strong>
     <small>${esc(project.domain)}</small><small>${esc(bindingReasons(reasons))}</small></span></label>`).join('');
 const dialog=hubDialog();
 dialog.innerHTML=`<form id="hub-review-grant-form"><div class="detail-head"><h2>选择项目并授权</h2></div>
   <div class="hub-form-body"><p><strong>${esc(unit)}</strong></p>
   <p>确认后将服务绑定到所选项目，并允许 XDocker 查看状态和最近 100 行日志。</p>
   <fieldset><legend>归属项目</legend>${rows}</fieldset></div>
   <p id="hub-form-error" class="error" role="alert"></p>
   <div class="dialog-actions">${hubButton('取消',{close:'yes'})}
     <button type="submit" class="primary" disabled>确认授权并绑定</button></div></form>`;
 const form=dialog.querySelector('form');
 form.addEventListener('change',()=>{
   form.querySelector('[type=submit]').disabled=serviceHubUI.busy||!form.querySelector('[name=project]:checked');
 });
 dialog.showModal();
}

function openReadGrant(projectId,scope,unit){
 const data=serviceHubUI.data;
 const project=projectCatalog(data).find(p=>p.id===projectId);
 const match=data.project_services?.candidates[projectId]?.find(c=>c.unit===unit&&c.scope===scope&&c.can_grant_read);
 if(!project||!match)return;
 serviceHubUI.editor={kind:'read-grant',id:projectId,body:{scope,unit,revision:project.revision,policy_sha256:data.policy_sha256}};
 const dialog=hubDialog();
 dialog.innerHTML=`<form id="hub-read-grant-form"><div class="detail-head"><h2>授权给 XDocker</h2></div>
   <div class="hub-form-body"><p><strong>${esc(project.name)}</strong> · ${esc(project.domain)}</p>
   <p>${esc(unit)}（${scope==='user'?'用户级':'系统级'}）</p>
   <p>${esc(bindingReasons(match.reasons))}</p>
   <p>允许 XDocker 查看此服务的运行状态和最近 100 行日志。绑定项目后，可在服务行查看。</p>
   <p id="hub-form-error" class="error" role="alert"></p></div>
   <div class="dialog-actions">${hubButton('取消',{close:'yes'})}<button type="submit" class="primary">确认授权</button></div></form>`;
 dialog.showModal();
}

async function openBatchBindings(alias){
 const dialog=hubDialog();
 dialog.innerHTML=`<div class="detail-head"><h2>匹配系统服务</h2>${hubButton('关闭',{close:'yes'})}</div><p role="status" data-bind-loading>正在核对工作目录和监听地址…</p>`;
 const loading=dialog.querySelector('[data-bind-loading]');
 dialog.showModal();
 let preview;
 try{preview=await api('service-hub/bindings/preview');}
 catch(error){if(dialog.open&&loading.isConnected)loading.textContent='匹配信息读取失败：'+hubText(error.message);return;}
 if(!dialog.open||!loading.isConnected)return;
 const editor={kind:'bindings',policy:preview.policy_sha256,projects:preview.projects,
   revisions:new Map(preview.projects.map(p=>[p.id,p.revision])),
   rows:preview.rows.filter(row=>!alias||row.alias===alias).map(row=>({...row,project:row.suggested,included:!!row.suggested,editing:false,manual:false}))};
 serviceHubUI.editor=editor;
 const groups=[[true,'可确认的匹配'],[false,'需要判断']];
 const body=groups.map(([ready,title])=>{
   const rows=editor.rows.filter(row=>!!row.suggested===ready);
   return rows.length?`<section><h3>${title}（${rows.length}）</h3>${rows.map(row=>bindingRow(editor,row)).join('')}</section>`:'';
 }).join('');
 dialog.innerHTML=`<form id="hub-batch-form"><div class="detail-head"><h2>匹配系统服务</h2></div>
   <div class="hub-form-body">${body||'<p>当前没有可绑定的服务与项目。</p>'}<p id="hub-form-error" class="error" role="alert"></p></div>
   <div class="dialog-actions">${hubButton('取消',{close:'yes'})}<button type="submit" class="primary" disabled>确认绑定</button></div></form>`;
 const form=dialog.querySelector('form');
 const rowOf=element=>editor.rows.find(row=>row.alias===element.closest('[data-bind-row]')?.dataset.bindRow);
 form.addEventListener('change',event=>{
   if(event.target.type==='checkbox'){rowOf(event.target).included=event.target.checked;bindingCount(form);}
 });
 form.addEventListener('input',event=>{
   if(!event.target.matches('[data-bind-search]'))return;
   const choices=event.target.closest('article').querySelector('[data-bind-choices]');
   choices.innerHTML=bindingOptions(editor,rowOf(event.target),event.target.value);
   choices.scrollTop=0;
 });
 form.addEventListener('keydown',event=>{if(event.key==='Enter'&&event.target.matches('[data-bind-search]'))event.preventDefault();});
 form.addEventListener('click',event=>{
   const button=event.target.closest('[data-bind-edit],[data-bind-pick]');
   if(!button)return;
   const row=rowOf(button),element=button.closest('article');
   if(button.hasAttribute('data-bind-pick')){
     row.project=button.dataset.bindPick;row.included=true;row.manual=true;row.editing=false;
   }else{row.editing=!row.editing;}
   element.outerHTML=bindingRow(editor,row);
   const updated=form.querySelector(`[data-bind-row="${row.alias}"]`);
   const toggle=updated.querySelector('[data-bind-edit]');
   if(row.editing){
     const picker=updated.querySelector('[data-bind-picker]');
     (picker.querySelector('[data-bind-pick]')||toggle).focus({preventScroll:true});
     picker.scrollIntoView({block:'nearest'});
   }else{
     toggle.focus();
   }
   bindingCount(form);
 });
 bindingCount(form);
}

function openProjectMerge(id,manual=false){
 const data=serviceHubUI.data;
 const projects=projectCatalog(data);
 const root=projects.find(p=>p.id===id);
 const choices=projects.filter(p=>p.id!==id&&(manual||root?.merge_candidates?.includes(p.id)));
 if(!root||!choices.length)return;
 const editor={kind:'project-merge',id,manual,plan:null};
 serviceHubUI.editor=editor;
 const single=!manual&&choices.length===1?choices[0]:null;
 const search=choices.length>6?`<label>筛选项目<input type="search" data-merge-search autocomplete="off"
     placeholder="项目名称、标识或域名"></label>`:'';
 const selection=single
   ?`<p data-merge-summary>将 <strong>${esc(single.name)}</strong> 的网站入口归到 <strong>${esc(root.name)}</strong>。</p>`
   :`<p>保留项目 <strong>${esc(root.name)}</strong></p>
   <fieldset><legend>选择要归并的旧登记</legend><div class="merge-options">${choices.map(p=>`<label class="hub-check" data-merge-option>
     <input type="radio" name="source" value="${esc(p.id)}" required>
     <span><strong>${esc(p.name)}</strong><small>${esc(p.domain)}</small></span></label>`).join('')}</div>
     <small data-merge-empty hidden>未找到匹配的登记。</small>${search}</fieldset>`;
 const manualButton=!manual&&projects.length>choices.length+1
     ?'<button type="button" data-merge-manual>手动选择其他登记</button>':'';
 const dialog=hubDialog();
 dialog.innerHTML=`<form id="hub-merge-project-form"><div class="detail-head"><h2>${manual?'手动归并':'合并项目登记'}</h2></div>
   <div class="hub-form-body">${selection}${manualButton}
   <div data-merge-preview></div></div><p id="hub-form-error" class="error" role="alert"></p>
   <div class="dialog-actions">${hubButton('取消',{close:'yes'})}<button type="submit" class="primary" disabled>确认合并</button></div></form>`;
 const form=dialog.querySelector('form');
 const submit=form.querySelector('[type=submit]'), preview=form.querySelector('[data-merge-preview]');
 let request=0;
 async function previewSelection(){
   const source=single?.id||form.querySelector('[name=source]:checked')?.value;
   if(!source)return;
   const currentRequest=++request;
   editor.plan=null;submit.disabled=true;preview.textContent='正在核对入口和服务…';
   try{
     const query=new URLSearchParams({source});
     if(manual)query.set('manual','1');
     const plan=await api('service-hub/projects/'+encodeURIComponent(root.id)+'/merge-preview?'+query);
     if(currentRequest!==request||!form.isConnected||!dialog.open)return;
     const chosen=choices.find(p=>p.id===source);
     const direction=manual?`<h3>将 ${esc(chosen.name)} 的入口归到 ${esc(root.name)}</h3>`:'<h3>归并后的入口</h3>';
     preview.innerHTML=direction+plan.entries.map(entry=>`<article>
       <strong>${esc(entry.domain)}</strong>
       <small>${entry.target?esc(hubEndpointAddress(entry.target)):'接入地址待核对'}</small>
       ${manual?`<small>${entry.directory?esc(entry.directory):'未登记代码目录'}</small>`:''}
       ${entry.services.length?`<small>已绑定 ${esc(entry.services.join('、'))}</small>`:''}
     </article>`).join('');
     editor.plan=plan;submit.disabled=false;
   }catch(error){
     if(currentRequest===request&&form.isConnected)preview.textContent=hubText(error.message);
   }
 }
 form.addEventListener('change',event=>{if(event.target.name==='source')previewSelection();});
 form.querySelector('[data-merge-manual]')?.addEventListener('click',()=>openProjectMerge(id,true));
 form.querySelector('[data-merge-search]')?.addEventListener('input',event=>{
   const query=event.target.value.trim().toLowerCase();
   const options=[...form.querySelectorAll('[data-merge-option]')];
   options.forEach((label,index)=>{
     const p=choices[index];
     label.hidden=![p.name,p.id,p.domain].some(value=>value.toLowerCase().includes(query));
   });
   form.querySelector('.merge-options').scrollTop=0;
   form.querySelector('[data-merge-empty]').hidden=options.some(label=>!label.hidden);
 });
 if(!dialog.open)dialog.showModal();
 previewSelection();
}

async function hubConfirm(kind,id,alias){
 const dialog=hubDialog();let extra='',target,editor;
 if(kind==='gateway'){const plan=await api('service-hub/gateway/preview');target='xdocker-gateway';editor={kind,id,plan};extra=`<p>将检查并应用 ${plan.routes} 条网页入口，监听 ${esc(plan.address)}。</p><p class="muted">应用失败会尝试恢复原配置；实际入口版本会再次核对。</p>`;}
 else if(kind==='action'){const s=(await api(serviceTarget(id,alias)+'/status')).result;target=s.unit;editor={kind,id,alias,status:s,idempotency_key:serviceOperationKey()};extra=`<p>${esc(s.unit)} · 当前 ${esc(s.state)}，PID ${s.pid??'—'}</p><label>操作<select name="action">${s.actions.filter(a=>['start','stop','restart'].includes(a)).map(a=>`<option value="${a}">${esc({start:'启动',stop:'停止',restart:'重启'}[a])}</option>`).join('')}</select></label>`;}
 else {const p=serviceHubUI.data.projects.find(p=>p.id===id);target=p.name;editor={kind,id,revision:p.revision};extra='<p>移除登记后需要重新应用网关配置。应用本身继续运行。</p>';}
 serviceHubUI.editor=editor;dialog.innerHTML=`<form id="hub-operation-form"><div class="detail-head"><h2>确认${kind==='gateway'?'应用网关':kind==='action'?'服务操作':'移除登记'}</h2>${hubButton('关闭',{'close':'yes'})}</div>${extra}<label>输入完整名称 <strong>${esc(target)}</strong><input name="confirmation" required autocomplete="off"></label><p id="hub-form-error" class="error" role="alert"></p><div class="dialog-actions">${hubButton('取消',{'close':'yes'})}<button type="submit" class="primary">确认执行</button></div></form>`;if(!dialog.open)dialog.showModal();
}
document.addEventListener('submit',async event=>{
 const id=event.target.getAttribute('id');if(!['hub-alias-form','hub-form','hub-operation-form','hub-batch-form','hub-read-grant-form','hub-bulk-grant-form','hub-review-grant-form','hub-merge-project-form'].includes(id))return;event.preventDefault();if(serviceHubUI.busy)return;const form=event.target,e=serviceHubUI.editor,v=Object.fromEntries(new FormData(form));hubCapture();serviceHubUI.busy=true;event.submitter.disabled=true;
 try{
  let message;
  if(e.kind==='aliases'){
    const aliases=v.aliases.trim()?v.aliases.trim().split(/\s+/):[];
    await api('service-hub/projects/'+encodeURIComponent(e.id)+'/aliases',{revision:e.revision,aliases});
    if(typeof buildUI!=='undefined')buildUI.data=null;
    if(typeof station!=='undefined')station.view=null;
    message='项目关联已更新，历史记录和构建策略保持原样。';
  }else if(e.kind==='batch-read-grants'){
    const grants=new FormData(form).getAll('grant').map(index=>e.grants[Number(index)]);
    const result=await api('service-hub/read-grants',{grants,policy_sha256:e.policy});
    serviceHubUI.serviceFilter='pending';
    message=`已授权 ${result.grants.length} 个服务。点击「批量绑定」可关联项目。`;
  }else if(e.kind==='review-grant'){
    const project=e.projects.get(v.project);
    await api('service-hub/read-grants/resolve',{policy_sha256:e.policy,
      grants:[{project:project.id,revision:project.revision,scope:'user',unit:e.unit}]});
    message=e.unit+' 已授权并绑定到 '+project.name+'。';
  }else if(e.kind==='read-grant'){
    await api('service-hub/projects/'+encodeURIComponent(e.id)+'/read-grants',e.body);
    serviceHubUI.serviceFilter='pending';
    message=e.body.unit+' 已授权。点击「核对绑定」即可关联项目。';
  }else if(e.kind==='bindings'){
    const bindings=batchSelections().map(row=>({...row,revision:e.revisions.get(row.project)}));
    const result=await api('service-hub/bindings',{bindings,policy_sha256:e.policy});
    if(serviceHubUI.serviceFilter==='pending')serviceHubUI.serviceFilter='bound';
    message=`新增 ${result.added} 个服务绑定，${result.already_bound} 个已绑定。`;
  }else if(e.kind==='project-merge'){
    const result=await api('service-hub/projects/'+encodeURIComponent(e.id)+'/merge',
      {source:e.plan.source,fingerprint:e.plan.fingerprint,...(e.manual?{manual:true}:{})});
    message=`已合并项目登记，共 ${result.entries.length+1} 个网站入口。`;
  }else if(e.kind==='project'){
    if(e.createEntry){
      await api('service-hub/entries',{project:v.project,endpoint:v.endpoint,domain:v.domain,tls:v.tls||null,
        enabled:form.elements.enabled.checked});
      message='网站入口已保存，可到网关配置预览。';
    }else{
      await api('service-hub/projects',{...v,revision:e.revision+1,directory:v.directory||null,
        service:v.service||null,monitor:v.monitor||null,tls:v.tls||null,enabled:form.elements.enabled.checked});
    }
  }
  else if(e.kind==='gateway')await api('service-hub/gateway/apply',{fingerprint:e.plan.fingerprint,confirmation:v.confirmation});
  else if(e.kind==='remove')await api('service-hub/projects/'+e.id+'/remove',{revision:e.revision,confirmation:v.confirmation});
  else await api(serviceTarget(e.id,e.alias)+'/action',{action:v.action,revision:e.status.revision,policy_sha256:e.status.policy_sha256,observation:e.status.observation,confirmation:v.confirmation,idempotency_key:e.idempotency_key});
  if(e.kind==='project')delete serviceHubUI.drafts[e.draftKey];serviceHubUI.editor=null;$('hub-dialog').close();await loadServiceHub();notice(message||(e.kind==='project'?'项目接入已保存，应用启动方式保持独立。':'操作结果已返回，请继续核对入口和业务健康。'));
 }catch(error){$('hub-form-error').textContent=hubText(error.message);}
 finally{serviceHubUI.busy=false;event.submitter.disabled=false;if(current==='service-hub'||current==='projects')renderServiceHubPage();if(current==='sites')renderSitesPage();if(current==='overview')render();}
});
document.addEventListener('input',event=>{if(event.target.closest('#hub-form'))hubCapture();});
document.addEventListener('change',event=>{
 if(event.target.id==='service-team'){
   serviceHubUI.serviceTeam=event.target.value;
   serviceHubUI.serviceFilter='all';
   renderServiceHubPage();
   $('service-team')?.focus();
 }else if(event.target.matches('[data-project-service-filter]')){
   serviceHubUI.serviceFilter=event.target.value;renderServiceHubPage();
   document.querySelector('[data-project-service-filter]')?.focus();
 }else if(event.target.closest('#hub-form'))hubCapture();
});
document.addEventListener('click',async event=>{
 const shortcut=event.target.closest('[data-project-services]');
 if(shortcut){
   serviceHubUI.serviceTeam='';
   serviceHubUI.serviceProject=shortcut.dataset.projectServices;
   serviceHubUI.serviceFilter='all';
 }
 const b=event.target.closest('[data-hub-all-projects],[data-hub-links],[data-hub-merge-project],[data-hub-review-grant],[data-hub-batch-grant],[data-hub-grant],[data-hub-batch],[data-hub-entry],[data-hub-discard],[data-hub-refresh],[data-hub-edit],[data-hub-close],[data-hub-health],[data-hub-status],[data-hub-logs],[data-hub-action],[data-hub-preview],[data-hub-gateway],[data-hub-remove]');if(!b||b.disabled||!loggedIn)return;event.preventDefault();const d=b.dataset;
 try{
  if(d.hubAllProjects){serviceHubUI.serviceProject='';serviceHubUI.serviceFilter='all';renderServiceHubPage();return;}
  if(d.hubLinks){openProjectLinks(d.hubLinks);return;}
  if(d.hubMergeProject){openProjectMerge(d.hubMergeProject,!!d.hubMergeManual);return;}
  if(d.hubReviewGrant){openReviewGrant(d.hubReviewGrant);return;}
  if(d.hubBatchGrant){openBatchReadGrants();return;}
  if(d.hubGrant){openReadGrant(d.hubGrant,d.hubScope,d.hubUnit);return;}
  if(d.hubBatch){await openBatchBindings(d.hubBindAlias);return;}
  if(d.hubDiscard){delete serviceHubUI.drafts[(d.hubEntryMode?'entry:':'')+d.hubDiscard];serviceHubUI.editor=null;await loadServiceHub();hubEdit(d.hubDiscard,!!d.hubEntryMode);return;}
  if(d.hubEntry){hubEdit(d.hubEntry,true);return;}
  if(d.hubRefresh){if(current==='sites')await refresh();else await loadServiceHub();return;}
  if(d.hubEdit){hubEdit(d.hubEdit);return;}
  if(d.hubClose){if(serviceHubUI.busy)return;hubCapture();$('hub-dialog').close();return;}
  if(d.hubAction||d.hubGateway||d.hubRemove){await hubConfirm(d.hubAction?'action':d.hubGateway?'gateway':'remove',d.hubAction||d.hubRemove||'gateway',d.hubAlias);return;}
  if(d.hubHealth){await api('service-hub/projects/'+d.hubHealth+'/health',{});await loadServiceHub();return;}
  if(d.hubStatus){const s=(await api(serviceTarget(d.hubStatus,d.hubAlias)+'/status')).result;$('detail-title').textContent=s.unit;$('detail-content').innerHTML=`<p>状态：${esc(s.state)} / ${esc(s.substate)} · PID ${s.pid??'—'}</p><p>服务定义：${s.definition_matches?'与授权匹配':'尚未匹配写操作授权'}</p><p>定义重新加载：${s.reload_required?'需要核对':'无待加载变更'}</p>`;}
  if(d.hubLogs){const s=await api(serviceTarget(d.hubLogs,d.hubAlias)+'/logs');$('detail-title').textContent='系统服务最近日志';$('detail-content').innerHTML=`<p>${s.truncated?'输出已截断':'最近最多 100 行'} · 常见凭据已脱敏</p><pre>${esc(s.text)}</pre>`;}
  if(d.hubPreview){const s=await api('service-hub/gateway/preview');$('detail-title').textContent='Nginx 配置预览';$('detail-content').innerHTML=`<p>${s.routes} 条入口 · ${esc(s.address)}</p><pre>${esc(s.configuration)}</pre>`;}
  $('detail-dialog').showModal();
 }catch(error){notice(hubText(error.message),true);}
});

const sitesUI={source:'all',project:'',lastView:''};
function renderSitesPage(){
 const d=serviceHubUI.data,view=moduleViews.sites||'overview',fresh=!!(d?.gateway?.runtime_verified&&d.gateway.fingerprint===d.gateway.applied_fingerprint),legacy=snapshot?.sites||[],projects=d?.projects||[],alerts=[];
 if(serviceHubUI.error)alerts.push('独立项目入口读取失败：'+hubText(serviceHubUI.error));
 if(!snapshot)alerts.push('部署网站尚未读取，请检查管理连接。');
 if(d?.gateway?.error)alerts.push(hubText(d.gateway.error));
 if(hubRecoveryNotice(d?.gateway))alerts.push(hubRecoveryNotice(d.gateway));
 if(d?.gateway?.last_error)alerts.push(d.gateway.last_error.rollback_verified?'上次网关应用失败，已恢复原配置。':'上次网关应用或回退结果尚未确认，请先核对实际入口。');
 for(const p of projects){
  if(!p.endpoint_available)alerts.push(p.domain+' 的目标地址已失效，请重新编辑入口。');
  const h=p.health||p.last_health;if(h&&h.state!=='healthy')alerts.push(p.domain+'：'+(h.status?'应用返回 HTTP '+h.status+'，请检查域名放行和访问权限。':'应用暂时无法连接，请核对运行状态。'));
 }
 const groups=d?projectCatalog(d):[];
 const ownerOf=p=>d.entry_owners?.[p.id]||p.id;
 const names=new Map(groups.map(p=>[p.id,p.name]));
 if(d&&sitesUI.project&&!names.has(sitesUI.project))sitesUI.project=d.entry_owners?.[sitesUI.project]||'';
 const nativeRows=projects.filter(p=>!sitesUI.project||ownerOf(p)===sitesUI.project).map(p=>{const h=p.health||p.last_health;return `<tr data-site-source="project" data-site-id="${esc(p.id)}"><td><strong>${hubEntry(p,d,fresh)}</strong><small>${esc(names.get(ownerOf(p))||p.name)}</small></td><td>${esc(hubEndpoint(p.endpoint))}</td><td>${badge(p.enabled?(fresh?'配置已加载':'待应用网关'):'未纳入网关',p.enabled&&fresh?'good':'warn')}<small>${h?(h.state==='healthy'?'应用连接正常':h.status?'应用返回 HTTP '+h.status:'应用无法连接'):'应用尚未检查'}</small>${h?`<small>${p.health?'检查于':'上次检查于'} ${date(h.at*1000)}</small>`:''}</td><td>${badge('独立项目','blue')}</td><td><div class="actions">${hubButton('编辑入口',{entry:p.id},!d.configuration_writable)}${hubButton('检查连接',{health:p.id},!d.configuration_writable)}</div></td></tr>`;});
 const legacyRows=legacy.map(s=>`<tr data-site-source="deployment" data-site-id="${esc(s.key)}"><td><strong><a href="https://${esc(s.domain)}" target="_blank" rel="noreferrer">${esc(s.domain)} ↗</a></strong><small>${esc(s.key)}</small></td><td>${esc(s.service)}<small>${esc(s.kind==='frp_http'?'FRP 穿透':s.kind==='app'?'动态应用':'静态站点')}</small></td><td>${badge(s.enabled?'已启用':'未启用',s.enabled?'good':'')}<small>${esc(s.probe?.output||'尚未执行公网检查')}</small>${s.probe?`<small>${date(s.probe.at)}</small>`:''}</td><td>${badge('部署网站')}<small>配置由部署仓库维护</small></td><td>${btn('检查连接',{probe:s.key},!s.enabled||d?.native===true)}</td></tr>`);
 let body;
 if(view==='gateway')body=d?panel('网关配置','将独立项目的域名转发到已批准地址',`<div class="panel-body"><div class="stack-row"><span>监听地址</span><strong>${esc(d.gateway?.address||'尚未核对')}</strong></div><div class="stack-row"><span>配置状态</span>${badge(fresh?'当前配置已加载':'待应用或待核对',fresh?'good':'warn')}</div>${hubRecoveryRows(d.gateway)}<div class="actions">${hubButton('预览完整配置',{preview:'yes'})}${hubButton('检查并应用网关',{gateway:'yes'},!d.operations_enabled||!d.gateway_enabled)}</div><p class="muted">先保存网站入口，再预览并应用。域名需解析到这台主机；应用仍使用自己的启动方式。部署网站继续通过其部署配置发布。</p></div>`):'<div class="empty">正在读取网关配置…</div>';
 else{
  const rows=sitesUI.source==='deployment'?legacyRows:sitesUI.source==='project'||sitesUI.project?nativeRows:[...nativeRows,...legacyRows];
  body=panel('网站列表',`${projects.length} 个独立项目入口 · ${legacy.length} 个部署网站`,table(['域名 / 项目','转发目标','配置 / 应用检查','管理方式','操作'],rows),d?hubButton(groups.length?'新增网站入口':'登记项目',groups.length?{entry:'new'}:{edit:'new'},
      !d.configuration_writable||!Object.keys(d.endpoints).length):'');
 }
 const filter=`<label class="sites-filter">当前范围<select id="sites-source"><option value="all" ${sitesUI.source==='all'?'selected':''}>全部入口</option><option value="project" ${sitesUI.source==='project'?'selected':''}>独立项目</option><option value="deployment" ${sitesUI.source==='deployment'?'selected':''}>部署网站</option></select></label>`;
 const projectFilter=groups.length&&sitesUI.source!=='deployment'?`<label class="sites-filter">归属项目<select id="sites-project">
 <option value="">全部项目</option>${groups.map(p=>`<option value="${esc(p.id)}" ${p.id===sitesUI.project?'selected':''}>${esc(p.name)}</option>`).join('')}
 </select></label>`:'';
 const top=`<div class="intro"><div><h2>网站入口</h2><p class="muted">统一查看域名、转发目标与应用连接状态。</p></div>${hubButton('刷新',{refresh:'yes'},serviceHubUI.loading)}</div>${alerts.map(message=>`<div class="hub-alert" role="alert">${esc(message)}</div>`).join('')}${filter}${projectFilter}`;
 $('content').innerHTML='<div class="hub-workspace sites-workspace">'+top+verticalTabs('sites','网站入口分区',[{key:'overview',label:'网站列表'},{key:'gateway',label:'网关配置'}],view,body)+'</div>';
 if(sitesUI.lastView!==view){$('view-sites-'+view)?.scrollIntoView({block:'nearest',inline:'nearest'});sitesUI.lastView=view;if(innerWidth<=720)document.querySelector('.sites-workspace .vertical-tab-list')?.scrollIntoView({block:'start'});}
}
document.addEventListener('change',event=>{
 if(event.target.id==='sites-source'){sitesUI.source=event.target.value;renderSitesPage();}
 if(event.target.id==='sites-project'){sitesUI.project=event.target.value;renderSitesPage();}
});
document.addEventListener('click',event=>{
 const link=event.target.closest('[data-hub-site-project]');
 if(link){sitesUI.source='project';sitesUI.project=link.dataset.hubSiteProject;}
 if(event.target.closest('[data-hub-entry-link]')){hubCapture();$('hub-dialog')?.close();}
});
