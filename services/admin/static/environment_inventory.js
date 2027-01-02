'use strict';
// A single snapshot backs the server and project views. No lifecycle actions.
const inventoryState={filters:new Map(),plans:new Map(),tasks:new Map(),data:null,request:null};
function resetInventory(){
  inventoryState.filters.clear();
  inventoryState.plans.clear();
  inventoryState.tasks.clear();
  inventoryState.data=inventoryState.request=null;
}
const envProfiles=[
  ['前端预览',.5,1,5],['后端调试',1,2,10],['前后端联调',1.5,3,15],['全栈含独立数据服务',2,4,25]
];
function envUsage(items){
  const running=items.filter(c=>c.state==='running');
  return running.length&&running.every(c=>c.memory!=null)?
    resourceBytes(running.reduce((n,c)=>n+c.memory,0)):running.length?'未完整采样':'—';
}
function envOrigin(c){
  const r=c.release;
  return r?`<small>${esc(c.service)} · ${esc(r.branch)} · ${esc(r.revision.split('@').pop().slice(0,10))}</small>`:'';
}
function envStatus(items){
  const n=items.filter(c=>c.state==='running').length;
  if(n===items.length)return badge('运行中','good');
  if(n)return badge('部分运行','warn');
  return items.every(c=>['exited','dead','created'].includes(c.state))?badge('未运行'):badge('状态待核实','warn');
}
function envLogButton(group,item){
  // Only the snapshot allowlist supplies log targets. Never turn an inventory name into an id.
  if(group.conflict||!item.service||!snapshot?.container_inventory_available)return '';
  const matches=(snapshot.log_services||[]).filter(c=>c.project===group.name&&c.name===item.name&&c.service===item.service);
  return matches.length===1?`<button data-container-log="${esc(matches[0].id)}">查看日志</button>`:'';
}
function envDetails(group){
  const dialog=$('detail-dialog');
  $('detail-title').textContent=group.name;
  $('detail-content').innerHTML=`<div class="env-detail">
    <p>${esc(group.title||'项目待核实')} · ${group.items.length} 个容器。停止状态不代表可以回收。</p>
    ${group.items.map(c=>`<article><strong>${esc(c.name)}</strong> ${envStatus([c])} ${envLogButton(group,c)}
      <p>${esc(c.db||c.service||'独立容器')} · ${esc(c.state)} · 内存 ${envUsage([c])}</p>
      ${c.release?`<p>当前挂载制品${envOrigin(c)}${c.release.revision.startsWith('working@')?'工作区快照，提交号仅代表基线。':''}
      <small>构建任务 ${esc(c.release.job_id||'无记录')}</small><small>快照摘要 ${esc(c.release.source_sha256||'无记录')}</small></p>`:''}
      <p>映射端口　${esc(c.ports.join('、')||'无公开映射')}<br>网络　${esc(c.networks.join('、')||'未识别')}</p>
      ${c.mounts.length?`<details><summary>查看 ${c.mounts.length} 个挂载</summary>${c.mounts.map(m=>`<small>${esc(m.volume||m.kind)} → ${esc(m.target)}</small>`).join('')}</details>`:''}</article>`).join('')}</div>`;
  dialog.showModal();
}
function inventorySnapshot(){
  const s=inventoryState;
  if(s.request)return s.request;
  if(s.data&&Date.now()-s.fetched<30000)return Promise.resolve(s.data);
  const req=api('resources/environments').then(data=>{
    if(!Array.isArray(data.groups))throw new Error();
    if(s.request===req){s.data=data;s.fetched=Date.now();return data;}
  }).finally(()=>{if(s.request===req)s.request=null;});
  s.request=req;
  return req;
}

// Only show evidence from a running component. A checkout is not a running version.
class ProjectRuntime extends HTMLElement{
  connectedCallback(){
    if(!loggedIn)return;
    this.textContent='正在读取实例…';
    inventorySnapshot().then(data=>{
      if(!this.isConnected||!data||!loggedIn)return;
      const id=this.getAttribute('project');
      const groups=data.groups.filter(g=>g.project===id&&!g.conflict);
      const running=groups.filter(g=>g.items.some(c=>c.state==='running'));
      const versions=running.flatMap(g=>g.items.filter(c=>c.state==='running'&&c.release?.branch));
      const branches=[...new Set(versions.map(c=>c.release.branch))];
      const label=!data.registry?'归属待核实':!groups.length?'未匹配容器实例':
        !running.length?'容器未运行':running.length+' 组运行中 · '+(branches.length?branches.join('、'):'分支待核实');
      this.innerHTML=`<a id="running-${esc(id)}" href="#projects/detail/${encodeURIComponent(id)}/resources" title="查看分支与实例">${esc(label)}</a>`;
      this.timer=setTimeout(()=>{this.innerHTML='<a href="#projects/detail/'+encodeURIComponent(id)+'/resources">重新查看实例</a>';},Math.max(0,90000-(Date.now()-inventoryState.fetched)));
    }).catch(()=>{if(this.isConnected)this.innerHTML='<a href="#projects/detail/'+encodeURIComponent(this.getAttribute('project'))+'/resources">实例读取失败，重试</a>';});
  }
  disconnectedCallback(){clearTimeout(this.timer);}
}
customElements.define('xd-running',ProjectRuntime);

class EnvironmentInventory extends HTMLElement{
  connectedCallback(){
    this.view=this.getAttribute('view');
    this.project=this.getAttribute('project')||'';
    this.key=this.project+'/'+this.view;
    const s=inventoryState;
    if(!s.filters.has(this.key))s.filters.set(this.key,{q:'',filter:'',sort:this.project?'status':'memory',page:1});
    this.filters=s.filters.get(this.key);
    this.onclick=e=>{
      const owner=e.target.closest('[data-env-owner]');
      if(owner&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&!e.altKey){
        projectUI.restore={project:owner.hash.split('/')[2],href:location.hash,title:'设备资源',
          row:owner.dataset.envOwner,top:window.scrollY};
      }
      this.action(e.target.closest('button'));
    };
    this.onchange=e=>{
      if(e.target.matches('[data-plan]')){
        this.plan[e.target.dataset.plan]=+e.target.value;
        this.renderPlan();
      }else if(e.target.matches('[data-field]')){
        this.filters[e.target.dataset.field]=e.target.value;
        this.filters.page=1;
        this.list();
      }
    };
    this.oninput=e=>{
      if(e.target.dataset.slot){
        this.tasks[e.target.dataset.slot]=e.target.value;
        return;
      }
      if(e.target.type!=='search')return;
      this.filters.q=e.target.value;
      this.filters.page=1;
      this.list();
    };
    this.load();
  }
  disconnectedCallback(){clearTimeout(this.timer);}
  async load(force=false){
    const s=inventoryState;
    clearTimeout(this.timer);
    if(force||!s.data||Date.now()-s.fetched>30000||s.request){
      this.innerHTML='<p class="env-bar" role="status">正在核对运行实例…</p>';
      if(force)s.fetched=0;
      try{await inventorySnapshot();}catch{
        if(this.isConnected)this.innerHTML='<div class="env-bar" role="alert">无法读取实例，请检查原生控制台与 Docker 连接。<button data-refresh>重试</button></div>';
        return;
      }
    }
    if(!this.isConnected||!s.data)return;
    this.data=s.data;
    this.render();
    const back=projectUI.restore;
    if(!this.project&&back?.href===location.hash&&back.row!==undefined){
      requestAnimationFrame(()=>{
        if(!this.isConnected||back!==projectUI.restore||location.hash!==back.href)return;
        projectUI.restore=null;
        this.querySelector('[data-env-owner="'+back.row+'"]')?.focus({preventScroll:true});
        window.scrollTo(0,back.top);
      });
    }
    this.timer=setTimeout(()=>{
      this.innerHTML='<div class="env-bar" role="alert">本次采样已过期，刷新后可继续查看。<button data-refresh>刷新资源</button></div>';
    },Math.max(0,90000-(Date.now()-s.fetched)-(this.view==='capacity'&&this.data.capacity?
        (this.data.at-this.data.capacity.at)*1000:0)));
  }
  action(button){
    if(!button)return;
    const d=button.dataset;
    if('refresh' in d)this.load(true);
    if('clear' in d){Object.assign(this.filters,{q:'',filter:'',page:1});this.render();this.querySelector('input').focus();}
    if('move' in d){
      this.filters.page+=Number(d.move);
      this.list();
      this.querySelector('[data-move="'+d.move+'"]:enabled, [data-move]:enabled')?.focus();
    }
    if('inspect' in d)envDetails(this.page[d.inspect]);
    if('resetPlan' in d){this.plan.fill(0);inventoryState.tasks.delete(this.project);this.render();}
  }
  render(){
    const db=this.view==='databases',cap=this.view==='capacity';
    const title=cap?'容量试算':db?'数据库与缓存':this.project?'运行实例':'实例占用';
    const logs=!this.project&&this.view==='environments'&&snapshot?
      (snapshot.runtime_mode==='native'?'<a href="#services/logs">容器日志</a>':'<a href="#services/operations">容器操作与日志</a>'):'';
    const header=`<div class="env-bar"><h3>${title}</h3><span class="muted">${date(this.data.at*1000)}</span>${logs}<button data-refresh>刷新资源</button></div>`;
    if(cap){this.capacity(header);return;}
    const groups=this.data.groups.filter(g=>!this.project||g.project===this.project);
    const items=groups.flatMap(g=>g.items).filter(c=>!db||c.db);
    this.rows=db?groups.flatMap(g=>g.items.filter(c=>c.db).map(c=>({...g,items:[c],components:g.items}))):groups;
    const running=items.filter(c=>c.state==='running');
    const summary=db?`${running.length} 个运行中 · ${items.length-running.length} 个未运行或待核实 · 按容器统计，不含库内逻辑库`:
      `${groups.length} 组 · ${running.length} / ${items.length} 个容器运行中 · ${running.filter(c=>c.db).length} 个数据库或缓存容器运行中`;
    const f=this.filters;
    const select=(field,label,options)=>`<select data-field="${field}" aria-label="${label}">${Object.entries(options).map(([k,v])=>`<option value="${k}" ${f[field]===k?'selected':''}>${v}</option>`).join('')}</select>`;
    this.innerHTML=header+`<p class="env-summary">${summary}</p>
      ${!this.data.registry?'<p class="error" role="alert">项目登记暂不可用，无法确认归属。</p>':''}
      <div class="env-filter"><input type="search" aria-label="搜索实例" placeholder="项目、实例、分支或容器" value="${esc(f.q)}">
      ${select('filter','筛选实例',{'':'全部状态',running:'有容器运行',off:'无容器运行',...(!this.project?{unknown:'项目待核实'}:{})})}
      ${select('sort','排序方式',{status:'运行优先',memory:'内存从高到低',name:'按名称排序'})}</div>
      <div class="env-results"></div>
      <details class="env-about"><summary>查看盘点依据</summary>按 Compose 项目与工作目录分组，独立容器单列。项目匹配依据是登记目录或 Git 工作树路径，不能证明独占。工作树线索来自 ${this.data.scanned?date(this.data.scanned*1000):'暂无记录'} 的盘点，不能证明实际加载版本。数据库类型按镜像、服务名、容器名、数据挂载或端口识别。内存为容器工作集估算，不含宿主机原生服务。未匹配或已停止的资源仍须核实使用者、数据和回退需求。</details>`;
    this.list();
  }
  list(){
    const f=this.filters,db=this.view==='databases';
    const active=g=>g.items.some(c=>c.state==='running');
    const size=g=>g.items.reduce((n,c)=>n+(c.memory||0),0);
    const name=g=>db?g.items[0].name:g.name;
    const rows=this.rows.filter(g=>{
      if(f.filter==='unknown'&&g.project||f.filter==='running'&&!active(g)||f.filter==='off'&&active(g))return false;
      return [g.name,g.title,g.project,g.tree,...g.items.flatMap(c=>[c.name,c.db,c.service]),
        ...(g.components||g.items).flatMap(c=>[c.release?.branch,c.release?.job_id])]
        .join(' ').toLowerCase().includes(f.q.trim().toLowerCase());
    }).sort((a,b)=>(f.sort==='memory'?size(b)-size(a):f.sort==='status'?active(b)-active(a):0)||name(a).localeCompare(name(b)));
    const pages=Math.max(1,Math.ceil(rows.length/10));
    f.page=Math.min(pages,Math.max(1,f.page));
    this.page=rows.slice((f.page-1)*10,f.page*10);
    const pager=`<div class="env-page">共 ${rows.length} 项 · ${f.page} / ${pages} 页 <button data-move="-1" ${f.page===1?'disabled':''}>上一页</button><button data-move="1" ${f.page===pages?'disabled':''}>下一页</button></div>`;
    const result=this.querySelector('.env-results');
    if(!rows.length){
      result.innerHTML=`<div class="empty">${this.rows.length?'没有匹配项。<button data-clear>清除筛选</button>':'暂无匹配的容器记录。请在设备资源中核对未归属的实例。'}</div>`;
      return;
    }
    result.innerHTML=(pages>1?pager:'')+table([db?'容器 / 所属组':'实例组 / 项目',db?'类型 / 项目':'分支来源','容器状态','内存','操作'],this.page.map((g,i)=>{
      const c=g.items[0],versions=(g.components||g.items).filter(x=>x.release);
      const label=esc(g.title||(g.conflict?'归属冲突':'项目待核实'));
      const owner=!this.project&&g.project&&!g.conflict?
        `<a href="#projects/detail/${encodeURIComponent(g.project)}/resources${db?'/databases':''}" data-env-owner="${i}">${label}</a>`:label;
      const source=versions.length?'挂载制品'+versions.map(envOrigin).join(''):g.tree?'工作树线索<small>'+esc(g.tree)+'</small>':'暂无版本证据';
      return `<tr><td><strong>${esc(name(g))}</strong><small>${db?esc(g.name):owner}</small></td>
        <td>${db?esc(c.db)+'<small>'+owner+'</small>'+this.groupBranch(g,versions):source}</td>
        <td>${envStatus(g.items)}${db?'':`<small>${g.items.length} 个容器 · ${g.items.filter(x=>x.db).length} 个数据服务</small>`}</td>
        <td>${envUsage(g.items)}</td><td><button data-inspect="${i}" aria-haspopup="dialog">详情</button></td></tr>`;
    }));
  }
  groupBranch(group,versions){
    const branches=[...new Set(versions.map(x=>x.release.branch))];
    if(branches.length)return '<small>同组制品 · '+esc(branches.join('、'))+'</small>';
    return group.tree?'<small>工作树线索 · '+esc(group.tree)+'</small>':'';
  }
  capacity(header){
    const plans=inventoryState.plans;
    if(!plans.has(this.project))plans.set(this.project,envProfiles.map(()=>0));
    this.plan=plans.get(this.project);
    if(!inventoryState.tasks.has(this.project))inventoryState.tasks.set(this.project,{});
    this.tasks=inventoryState.tasks.get(this.project);
    const c=this.data.capacity;
    if(!c){
      this.innerHTML=header+'<p class="env-summary" role="alert">主机采样过期或缺少 /data 空间信息，暂时无法试算。请刷新资源。</p>';
      return;
    }
    this.limits=[Math.min(6,c.cpu),Math.min(16,c.ram),Math.min(100,c.disk),this.project?3:8];
    this.innerHTML=header+`<p class="env-summary">${this.project?'本项目按最多 3 套试算':'全机按最多 8 套试算'}。以下是预估预算，不代表实际消耗或硬性上限。</p>
      <div class="env-total" role="status"></div>
      <div class="env-sizes">${envProfiles.map(([label,cpu,ram,disk],i)=>`<label><span><strong>${label}</strong>
        <small>每套预算 ${cpu} 核 · ${ram} GiB 内存 · ${disk} GiB 磁盘</small></span><span data-left></span>
        <select data-plan="${i}" aria-label="${label}计划数量">${Array.from({length:9},(_,k)=>`<option value="${k}" ${this.plan[i]===k?'selected':''}>${k} 套</option>`).join('')}</select></label>`).join('')}</div>
      <div class="env-plans"></div>
      <div class="env-bar"><span class="muted">仅模拟，不会创建环境或预留资源。</span><button data-reset-plan>清空试算</button></div>
      <details class="env-about"><summary>预算和余量怎么算？</summary>整机采样于 ${date(c.at*1000)}。按当前负载保留 20% CPU、16 GiB 内存和 /data 总容量的 20%，再将新增预算限制在 6 核、16 GiB 内存、100 GiB 磁盘以内。每行的可追加数量为剩余预算全部用于该类型时的估算，不能相加。各项目与全机独立试算，未扣除排队任务或其他试算。实际启动前还需核对峰值、交换空间、端口、数据隔离与授权。</details>`;
    this.renderPlan();
  }
  renderPlan(){
    const demand=envProfiles.map((p,i)=>[...p.slice(1),1]);
    const left=this.limits.map((v,k)=>v-this.plan.reduce((sum,n,i)=>sum+n*demand[i][k],0));
    const exceeded=['CPU','内存','磁盘','套数'].filter((_,i)=>left[i]<0);
    const count=this.limits[3]-left[3];
    const field=(key,label,list='')=>`<label>${label}<input ${list} maxlength="100" data-slot="${key}" value="${esc(this.tasks[key]||'')}"></label>`;
    this.querySelector('.env-plans').innerHTML=this.project&&count>0&&count<=3?
      `<details ${Object.keys(this.tasks).length?'open':''}><summary>按分支和执行器区分这 ${count} 套环境</summary>
      ${this.plan.map((n,i)=>Array.from({length:n},(_,k)=>`<div><strong>${envProfiles[i][0]} #${k+1}</strong>
      ${field(i+'-'+k+'-branch','分支','list="env-branches"')}${field(i+'-'+k+'-owner','执行器或任务')}</div>`).join('')).join('')}
      <small>分支可重复。试算备注仅保留在当前页面，刷新后清空。</small></details>`:'';
    const fmt=v=>Math.floor(v*10)/10;
    this.querySelector('.env-total').innerHTML=`${badge('计划新增 '+count+' 套',exceeded.length?'warn':'good')}
      <strong>${exceeded.length?exceeded.join('、')+'超出模拟预算':'余量 '+fmt(left[0])+' 核 · '+fmt(left[1])+' GiB 内存 · '+fmt(left[2])+' GiB 磁盘'}</strong>`;
    this.querySelectorAll('[data-left]').forEach((el,i)=>{
      const n=Math.max(0,Math.floor(Math.min(...left.map((v,k)=>v/demand[i][k]))));
      el.textContent='可再加 '+n+' 套';
    });
  }
}
customElements.define('xd-inventory',EnvironmentInventory);
