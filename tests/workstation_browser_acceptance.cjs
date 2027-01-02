// Run from the repository root with playwright-core, CHROME_BIN and PYTHON.
// Browser requests are intercepted. Flask serves fixture data through stdin/stdout only.
'use strict';
const {chromium}=require('playwright-core'), assert=require('node:assert/strict');
const start=()=>chromium.launch({executablePath:process.env.CHROME_BIN,headless:true,args:['--no-proxy-server','--disable-dev-shm-usage']});
const errors=[];
async function controls(page, width) {
  page.setDefaultTimeout(6500);
  page.on("pageerror",e=>{errors.push(e.message);console.warn("ERROR",e.stack || e.message)});
  await page.setViewportSize({width,height:900});
  const $=s=>page.locator(s);
  const wait=s=>page.waitForSelector(s,{state:s==='#station-queue'?'attached':'visible'}).catch(async e=>{console.log("failure",s,await page.title(),await page.locator('#page-title').innerText(),await page.locator('#notice,.station-alert').allTextContents());throw e});
  const click=s=>$(s).first().click();
  const tab=async key=>{await click('#view-workstation-'+key);await wait(key==='history'?'#station-filter':key==='queue'?'#station-queue':'#station-policy')};
  async function layout(label){
    const metrics=await page.evaluate(()=>[innerWidth,document.documentElement.scrollWidth,...[...document.querySelectorAll('.ws-filters,.ws-pager,.hub-dialog[open],#pg-dialog[open],.project-center,.station .table-scroll')].map(el=>el.className+' '+el.clientWidth+'/'+el.scrollWidth)]);
    console.log(label, ...metrics);assert.equal(metrics[0],metrics[1])
  }
  return {$,wait,click,tab,layout};
}
const cp=require('child_process'),readline=require('readline');
const backend=cp.spawn(process.env.PYTHON||'python3',['-u','-B','-c',`
import sys
sys.path.insert(0, 'tests')
from test_project_history import ProjectHistoryTests, ws
import json
f = ProjectHistoryTests('test_queue_past_100_and_multi_filter')
f.setUp()
try:
    f.prepare()
    f.hub.probe = lambda _: dict(state='healthy', at=f.now, status=200, elapsed_ms=1)
    for line in sys.stdin:
        path, body = json.loads(line)
        if path == 'ownership-fixture':
            with f.hub.store.connection(write=True) as db:
                db.execute("UPDATE projects SET name=? WHERE id='court'", ('Court' if body else '项目 court',))
            with ws.database(f.root, write=True) as db:
                db.execute("UPDATE jobs SET project=? WHERE id='fixture000'", ('Court' if body else 'craft',))
            revision = f.client.get('/api/service-hub?links=1').json['identity']['revision']
            path, body = '/api/service-hub/projects/court/aliases', dict(revision=revision,aliases=['old-name'] if body else [])
        response = f.post(path,body) if body is not None else f.client.get(path)
        print(json.dumps([response.status_code,response.json]))
finally:
    f.doCleanups()
`], {stdio:['pipe','pipe','inherit']});
const pending=[];
readline.createInterface({input:backend.stdout}).on('line',line=>pending.shift()(JSON.parse(line)));
const get=(path,body)=>new Promise(resolve=>{pending.push(resolve);backend.stdin.write(JSON.stringify([path,body])+'\n')});
const staticPath='services/admin/static/';
const fallback={csrf:'test',revision:'0000000000000',engine:{Version:'none'},jobs:[],events:[],instances:[],services:[],sites:[],certificates:[],notifications:[],projects:[]};
(async()=>{
const b=await start();
try{
if(process.env.XDOCKER_TERMINAL_TEST)return await require('../clients/project-terminal/browser.cjs')(b,get,fallback);
for(const w of [1440,390,320]){
 const p=await b.newPage({serviceWorkers:'block'});
 const {$,wait,click,tab,layout}=await controls(p,w);
 let writes=0,failDetail=true,staleDetail=false,readOnlyDetail=false;
 await p.route('**/*',async route=>{
 const req=route.request(),u=new URL(req.url()),path=u.pathname;
 if(path==='/')return route.fulfill({path:staticPath+'index.html'});
 if(path.startsWith('/assets/'))return route.fulfill({path:staticPath+path.slice(8)});
 if(path==='/api/preflight')return route.fulfill({json:{items:[]}});
 if(path==='/api/resources/environments'){
   assert.equal(req.method(),'GET');
   const at=Date.now()/1000;
   const groups=[{project:'court',name:'court',title:'Court',items:[{name:'api',state:'running',service:'api',release:{branch:'preview-01',revision:'working@1234567890'}}]}];
   return route.fulfill({json:{at,groups,registry:true,capacity:{at,cpu:6,ram:16,disk:100}}});
 }
 if(path.endsWith('/aliases'))writes++;
 if(path==='/api/resources/workstation'&&u.searchParams.get('project')==='Court'&&failDetail){
   failDetail=false;
   return route.fulfill({json:{enabled:false}});
 }
 if(path==='/api/resources/temporary/history')return route.fulfill({json:{ready:true,items:[
   {job:'fixture000',path:'/mock/job',kind:'job'},{job:'other',path:'/wrong',kind:'job'}]}});
 if(path.endsWith('/merge-preview')||path.endsWith('/aliases')||path.startsWith('/api/resources/workstation')||path==='/api/service-hub'||path==='/api/service-hub/groups'||path.endsWith('/follow-up')||path.endsWith('/health')){
   const [status,json]=await get(path+u.search,req.method()==='POST'?req.postDataJSON():null);
   if(readOnlyDetail&&path==='/api/service-hub')json.operations_enabled=false;
   if(staleDetail&&path==='/api/resources/workstation'&&u.searchParams.get('project')==='Court')json.queue.total++;
   if(status!==200)console.log(status,path);
   return route.fulfill({status,json});
 }
 if(path==='/api/resources/build-config'||path==='/api/source-protection'){
   const [,hub]=await get('/api/service-hub?links=1');
   const identity=hub.identity,org=identity.org;
   if(path==='/api/resources/build-config'){
     const kinds=['build','pack','test','backup'];
     return route.fulfill({json:{identity,org,enabled:true,writable:true,kinds,hostname:'build-node',blocked:{},at:Date.now()/1000,projects:[],
       config:{node:{enabled:true,kinds,wait:null},projects:{},direct:[]}}});
   }
   const projects=hub.projects.map(row=>({dir:row.directory,category:'development',head:'b'.repeat(40),branch:'main',registered_projects:[row]}));
   return route.fulfill({json:{org,projects,connected:true,enabled:true,drills:[],latest:{},missing:[],errors:{},history:[]}});
 }
 return route.fulfill({json:fallback})
 });
 await p.goto('http://workstation.test/#workstation');
 await wait('#station-queue');
 assert.deepEqual(await $('#workspace-navigation [data-tab]').evaluateAll(list=>list.map(b=>b.dataset.tab)),['projects','resources']);
 assert.deepEqual(await $('.station [role=tab] span').allTextContents(),['任务队列','资源用量','调度设置']);
 assert.equal(await $('#station-queue').isVisible(),false);
 await click('[data-queue-filters]');await wait('#station-queue:visible');
 await $('[name=search]').fill('draft');
 await click('[data-queue-status=failed]');await wait('#station-queue');
 assert.equal(await $('[name=status]').inputValue(),'failed');
 assert.equal(await $('[name=period]').inputValue(),'24h');
 await click('[data-queue-status=running]');await wait('#station-queue');
 await click('[data-queue-status=running][aria-pressed=true]');await wait('#station-queue');
 assert.equal(await $('[name=search]').inputValue(),'draft');
 await click('[data-queue-filters]');await click('[data-station-refresh]');await wait('#station-queue');
 await click('[data-queue-filters]');assert.equal(await $('[name=search]').inputValue(),'draft');
 assert.match(await $('.station .panel-head').last().innerText(),/筛选尚未应用/);
 await click('[data-station-reset]');await wait('#station-queue');
 await tab('policy');
 const sectionLinks=await $('.ws-settings a').evaluateAll(links=>links.map(a=>a.getBoundingClientRect().top));
 assert.equal(sectionLinks.length,4);
 assert.ok(Math.max(...sectionLinks)-Math.min(...sectionLinks)<1,JSON.stringify({w,sectionLinks}));
 await $('#station-policy [name=tests]').fill('3');
 await click('[href="#workstation/nodes"]');await wait('[data-build=node]');await layout('node settings');
 assert.ok(await $('#view-workstation-policy').getAttribute('aria-selected')==='true');
 await click('[href="#workstation/policy"]');await wait('#station-policy');
 assert.equal(await $('#station-policy [name=tests]').inputValue(),'3');
 await p.evaluate(()=>location.hash='build-config/nodes');await wait('[data-build=node]');
 assert.ok(p.url().endsWith('#workstation/nodes'));
 await p.evaluate(()=>location.hash='workstation/overview');
 await wait('#station-queue');await layout('queue');
 assert.equal(await $('.station tbody tr').count(),20);
 const pager=()=>$('.ws-pager span').innerText();
 await click('.ws-pager button:last-child');await wait('#station-queue');
 assert.match(await pager(), /8 \/ 8/);
 const sourceId=await $('.station tbody tr').first().locator('small[title]').getAttribute('title');
 await click('td a[href^="#workstation/queue/"]');await wait('.ws-detail');
 assert.equal(await $('.ws-detail dd').nth(1).innerText(),sourceId);
 assert.equal(await $('.station-actions a').getAttribute('href'),'#temporary/report/'+sourceId);
 await layout('task-detail');
 await click('.station a[href="#workstation/queue"]');await wait('#station-queue');assert.match(await pager(), /8 \/ 8/);
 await $('[data-station-size]').selectOption('50');await wait('#station-queue');assert.equal(await $('.station tbody tr').count(),50);
 await click('.ws-choose summary');await layout('multiselect');
 await $('[name=project][value=craft]').check();await $('[name=project][value=court]').check();await click('[data-choose-done]');
 await $('[name=status]').selectOption('failed');await $('[name=kind]').selectOption('build');
 await $('[name=source]').selectOption('ssh');await $('[name=period]').selectOption('24h');
 await $('[name=search]').fill('fixture00');
 await p.evaluate(()=>refresh());
 assert.ok(await $('[name=search]').evaluate(el=>el===document.activeElement));
 await click('#station-queue .primary');await wait('#station-queue');
 assert.match(await pager(),/共 5 项/);
 await tab('history');await layout('history');
 const total=await $('.station-trend strong').innerText();
 const historyParams=()=>p.evaluate(()=>stationParams('history').toString());
 const snapshot=new URLSearchParams(await historyParams()).get('snapshot');
 assert.match(snapshot,/^[0-9]+-[0-9]+$/);
 await click('[data-history-focus]');await wait('[data-history-back]');
 await click('.ws-pager button:last-child');await wait('#station-filter');
 assert.match(await pager(),/6 \/ 6/);assert.equal(await $('.station-trend strong').innerText(),total);
 assert.equal(new URLSearchParams(await historyParams()).get('snapshot'),snapshot);
 await click('[data-history-back]');await wait('[data-history-focus]');
 await tab('queue');assert.match(await pager(),/共 5 项/);assert.equal(await $('input[name=project]:checked').count(),2);
 await $('[name=search]').fill('no-results');await click('#station-queue .primary');await wait('#station-queue');assert.match(await pager(),/共 0 项/);
 await $('[name=period]').selectOption('custom');
 await $('[name=from]').fill('2026-01-01T08:00');
 await $('[name=to]').fill('2026-01-01T07:00');
 assert.equal(await $('#station-queue').evaluate(form=>form.checkValidity()),false);
 await click('[data-station-reset]');await wait('#station-queue');assert.match(await pager(),/共 152 项/);
 await p.evaluate(()=>location.hash='service-hub/projects');
 await wait('#project-court');assert.ok(p.url().endsWith('#projects'));
 await click('#view-projects-overview');await wait('[data-pc-filter="list"]');
 assert.equal(await $('#view-projects-list').count(),1);
 assert.equal(await $('#view-projects-list').evaluate(el=>!!el.closest('.sidebar')),w>720);
 if(w>720)assert.ok(await p.evaluate(()=>document.querySelector('.sidebar').getBoundingClientRect().right<=document.querySelector('.workspace').getBoundingClientRect().left));
 await layout('project-overview');
 await click('[data-pc-filter="list"]');await wait('#project-court');
 // A cross-page selection must include compliant trees and exclude main checkouts.
 const original=await p.evaluateHandle(()=>serviceHubUI.data);
 await p.evaluate(()=>{
   const data=serviceHubUI.data=structuredClone(serviceHubUI.data);
   const a=data.assessment;
   a.backup={enabled:true,current:true,scanned:a.at,projects:{}};
   a.directory={at:a.at,rows:{'batch-12':{confirmed:1,possible:1,examples:[
     {path:'/data/runtime/batch-12/backup',rule:'runtime',assigned:false},
     {path:'/data/runtime/batch-12/releases/publisher',rule:'runtime',assigned:true}
   ],receipts:[{component:'backend',path:'/data/runtime/batch-12/artifact-backend'}]}}};
   data.project_groups=Array.from({length:13},(_,i)=>{
     const id='batch-'+String(i).padStart(2,'0'),source='/data/workspace/'+id;
     a.paths[id]={source,path:source,state:'ok'};
     const task=name=>({main:false,standard:true,path:'/data/worktrees/'+id+'/'+name,branch:name,head:'a'.repeat(40),changed:name==='one'?34:name==='two'?null:0});
     const trees=[{main:true,path:source,branch:'main'},...(!i?[task('one'),task('two')]:i===12?[task('last')]:[])];
     a.backup.projects[id]={trees,snapshots:{}};
     return {id,name:id,enabled:true,delivery:'source'};
   });
   renderServiceHubPage();
 },null);
 const projectPager=()=>$('.pc-pager span').allTextContents();
 if(w<=390){
   assert.equal(await $('#pg-team').isVisible(),false);
   await click('[data-pc-options]');
   const group=await $('#pg-team').boundingBox(),state=await $('#pc-level').boundingBox();
   assert.equal(group.y,state.y);assert.equal(group.height,state.height);
   assert.ok(group.x+group.width<state.x);
   await click('[data-pc-options]');
   assert.ok(await $('.pc-pager-top').evaluate(bar=>bar.scrollWidth<=bar.clientWidth));
 }
 assert.deepEqual(await projectPager(),Array(2).fill('共 13 个项目 · 1 / 2 页'));
 await click('.pc-pager-top [data-pc-page="1"]');
 assert.deepEqual(await projectPager(),Array(2).fill('共 13 个项目 · 2 / 2 页'));
 await wait('#project-batch-12');
 const dialog=$('#pc-tree-dialog');
 await click('[data-pc-trees]');
 assert.equal(await dialog.locator('[data-tree]').count(),3);
 assert.ok(await dialog.locator('.primary').isDisabled());
 await click('#pc-tree-dialog [data-all]');
 assert.equal(await dialog.locator('.pc-change-modified').innerText(),'修改 34 项');
 assert.equal(await dialog.locator('.pc-change-clean').innerText(),'无修改');
 assert.equal(await dialog.locator('.pc-change-unknown').innerText(),'修改数待核实');
 const filter=dialog.locator('[data-review-filter]');
 await filter.selectOption('modified');
 assert.equal(await dialog.locator('[data-tree]').count(),1);
 await dialog.locator('[data-preview]').click();
 assert.doesNotMatch(await dialog.locator('textarea').inputValue(),/batch-12|batch-00\/two/);
 await dialog.locator('[data-back]').click();
 await filter.selectOption('clean');
 assert.equal(await dialog.locator('[data-tree]:checked').count(),1);
 await filter.selectOption('all');
 await click('#pc-tree-dialog [data-tree="1"]');
 assert.ok(await dialog.locator('[data-group="0"]').evaluate(b=>b.indeterminate));
 await layout('worktrees');
 assert.ok(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth));
 await dialog.locator('[data-preview]').click();
 const prompt=await dialog.locator('textarea').inputValue();
 for(const part of ['只读评估','batch-00/one','batch-12/last','禁止修改','git worktree list --porcelain'])assert.ok(prompt.includes(part),part);
 assert.doesNotMatch(prompt,/batch-00\/two|batch-01/);
 await dialog.locator('[data-back]').click();
 await click('#pc-tree-dialog [data-group="1"]');
 await dialog.locator('[data-preview]').click();
 assert.doesNotMatch(await dialog.locator('textarea').inputValue(),/batch-12/);
 await dialog.locator('.primary').click();
 assert.match(await dialog.locator('[role=status]').innerText(),/已复制|已选中/);
 await p.keyboard.press('Escape');await dialog.waitFor({state:'detached'});
 await click('.pc-pager:not(.pc-pager-top) [data-pc-page="-1"]');
 await click('[data-pc-trees]');
 assert.equal(await dialog.locator('[data-tree]:checked').count(),1);
 await dialog.locator('[data-close]').click();
 await $('#pc-search').fill('batch-01');await click('#pc-filters .primary');
 await click('[data-pc-trees]');assert.match(await dialog.innerText(),/没有已登记/);
 await dialog.locator('[data-close]').click();
 // Deep links must ignore the list filter and exclude selections in other projects.
 await p.evaluate(()=>location.hash='projects/detail/batch-12/source');
 const treeEntry=$('#pc-directory [data-pc-trees]');
 await treeEntry.waitFor();
 assert.equal(await treeEntry.innerText(),'工作树盘点与收尾');
 await treeEntry.click();
 assert.equal(await dialog.locator('[data-tree]').count(),1);
 assert.ok(await dialog.locator('[data-copy-trees]').isDisabled());
 await dialog.locator('[data-group]').check();
 await dialog.locator('[data-copy-trees]').click();
 assert.match(await dialog.locator('[role=status]').innerText(),/已复制|已选中/);
 const scoped=await dialog.locator('textarea').inputValue();
 assert.match(scoped,/batch-12\/last/);
 assert.doesNotMatch(scoped,/batch-00|batch-01/);
 await p.keyboard.press('Escape');await dialog.waitFor({state:'detached'});
 assert.ok(p.url().endsWith('#projects/detail/batch-12/source'));
 assert.ok(await treeEntry.evaluate(b=>b===document.activeElement));
 assert.deepEqual(await $('#pc-directory .pc-tree-actions button').allTextContents(),['工作树盘点与收尾','复制整改指令']);
 assert.equal(await $('#pc-directory summary').count(),0);
 await treeEntry.click();
 await dialog.locator('[data-review-mode=runtime]').click();
 assert.equal(await dialog.locator('[data-tree]').count(),2);
 assert.equal(await dialog.locator('[data-tree]:checked').count(),0);
 await filter.selectOption('possible');
 await dialog.locator('[data-group]').check();
 await dialog.locator('[data-review-mode=trees]').click();
 assert.equal(await dialog.locator('[data-tree]:checked').count(),1);
 await dialog.locator('[data-review-mode=runtime]').click();
 assert.equal(await filter.inputValue(),'possible');
 await filter.selectOption('all');
 assert.equal(await dialog.locator('[data-tree]:checked').count(),1);
 await dialog.locator('[data-copy-trees]').click();
 const runtimeText=await dialog.locator('textarea').inputValue();
 assert.match(runtimeText,/运行目录核查.*只读评估[\s\S]*batch-12\/backup[\s\S]*归属待确认[\s\S]*禁止修改/);
 assert.doesNotMatch(runtimeText,/publisher|artifact-backend|worktrees|batch-00/);
 await dialog.locator('[data-close]').click();
 const matches=await p.evaluate(()=>{
   const m={id:'sample',dirs:{possible:8,confirmed:0,examples:[],receipts:[{path:'/receipt'}]}};
   const rows=['/extra','/receipt','/other','/wrong','/done'].map((path,id)=>({path,id:String(id),routing:{candidates:[id===2?'other':'sample']}}));
   const items=rows.map(r=>({item:r.id,path:r.path==='/wrong'?'/recycled':r.path,rule:'runtime',status:r.path==='/done'?'ok':'verify'}));
   const full={directory:{current:true,report:{items,at:1,revision:'a'}},report:{rows,revision:'a'}};
   const paths=pcRuntimeGroups([m],1,full)[0].items.map(t=>t.path);
   full.report.revision='b';
   try{pcRuntimeGroups([m],1,full);return [];}catch{return paths;}
 });
 assert.deepEqual(matches,['/extra']);
 await p.evaluate(()=>location.hash='projects/list');await wait('#pc-search');
 await p.evaluate(data=>{serviceHubUI.data=data;resetProjectFilters('list');renderServiceHubPage();},original);
 await original.dispose();
 await $('#pc-search').fill('court');await click('#pc-filters .primary');
 assert.deepEqual(await p.locator('.pc-columns span').allTextContents(),['项目','项目规范','目录规范','源码保护','运行健康','操作']);
 const targets={identity:'summary',directory:'source',protection:'source/protection',runtime:'services'};
 async function checkDestination(project,key,state){
   const route=targets[key];
   const tab=key==='runtime'?'resources':route;
   await wait('.pc-sections [aria-current=page][href$="/'+tab+'"]');
   assert.ok(p.url().endsWith('#projects/detail/'+project+'/'+route),p.url());
   assert.equal(await $('#pc-'+key+' .pc-heading .pc-state').innerText(),state);
   assert.equal(await $('.pc-summary-checks,.pc-check-view,#project-catalog [data-check]').count(),0);
   assert.equal(await $('#project-catalog [href^="#source-protection/"]').count(),0);
   if(key==='protection')assert.equal(await $('#pc-directory').count(),0);
   if(key==='protection')await p.waitForFunction(()=>document.activeElement.id==='pc-protection');
 }
 for(const key of Object.keys(targets)){
   const selector='#check-court-'+key;
   const state=await $(selector+' strong').textContent();
   if(key==='protection')assert.equal(state,'待核实');
   // This fixture deliberately registers a source project outside /data/workspace.
   if(key==='directory')assert.equal(state,'待整改');
   await click(selector);await checkDestination('court',key,state);
   assert.equal(await $('.pc-identity').count(),1);
   assert.equal(await $('.pc-sections a').count(),5);
   assert.equal(await $('.pc-sections [href$="/health"]').count(),0);
   assert.equal(await $('.pc-progress').count(),0);
   assert.equal(await $('#shell-runtime').isVisible(),false);
   assert.equal(await $('.pc-sections').evaluate(el=>getComputedStyle(el).flexDirection),'row');
   if(key==='directory')assert.match(await $('#pc-directory').innerText(),/位置不合规/);
   await layout('check-'+key);
   await click('.pc-back');await wait(selector);
   assert.equal(await $('#pc-search').inputValue(),'court');
 }
 await click('#project-court');await wait('#pc-detail-title');await layout('project-detail');
 const titleY=()=>$('#pc-detail-title').evaluate(el=>el.getBoundingClientRect().top+scrollY);
 const beforeNotice=await titleY();
 await p.evaluate(()=>notice('连接已恢复'));
 await wait('#notice-close');
 assert.equal(await titleY(),beforeNotice);
 assert.equal(await $('#notice-box').evaluate(el=>getComputedStyle(el).position),'fixed');
 await click('#notice-close');assert.equal(await $('#notice-box').isVisible(),false);
 await wait('#pc-alerts summary');await click('#pc-alerts summary');await wait('[data-pc-close-alert]');
 await layout('alerts');await click('[data-pc-close-alert]');
 assert.equal(await $('#pc-alerts').evaluate(el=>el.open),false);
 const results=await p.evaluate(()=>{
   const model=projectModels(serviceHubUI.data).find(m=>m.id==='court');
   const main='/data/workspace/X/Test',other=main+'-develop',std='/data/worktrees/Test/feature';
   const trees=[{main:true,path:main},{path:other,branch:'develop'},{path:std,standard:true}];
   const m={...model,p:{...model.p,directory:main,delivery:'source'},location:{state:'valid',source:main},
     backup:{trees},dirs:{examples:[{path:other,rule:'tree'},{path:'/data/runtime/test/out',rule:'runtime'}]}};
   return pcPathRows({assessment:{backup:{scanned:1,current:true}}},m).map(r=>[r.role,r.label]);
 });
 assert.deepEqual(results,[['登记目录','位置合规'],['额外工作树','不在标准位置'],['额外工作树','位置合规'],['运行区子目录','归属待确认']]);
 const roles=await p.evaluate(()=>{
   const data=structuredClone(serviceHubUI.data),a=data.assessment;
   const source='/data/workspace/X/PowerX/Core/PowerX',taskRoot='/data/worktrees/PowerX';
   const main={main:true,path:source,branch:'024-ai-engineering-skills',head:'a'.repeat(40),changed:34,
     upstream:'origin/024-ai-engineering-skills',ahead:3};
   const task={path:taskRoot+'/develop',branch:'develop',head:'b'.repeat(40),standard:true,
     upstream:'origin/develop',upstreamAhead:2,upstreamBehind:33,changed:0};
   a.paths.court={state:'valid',integration:'develop',expectedSource:source,source,taskRoot,
     runtime:'/data/runtime/powerx-home',linked:true};
   a.backup={enabled:true,current:true,scanned:a.at,projects:{court:{trees:[main,task],snapshots:{}}}};
   a.directory={at:a.at-100,rows:{court:{confirmed:0,possible:1,
     examples:[{rule:'tree',path:source+'-develop'}],
     receipts:[{component:'backend',path:'/data/runtime/powerx-home/artifact-backend'}]}}};
   const run=()=>{
     const model=projectModels(data).find(m=>m.id==='court');
     const check=model.checks.find(c=>c.key==='directory');
     return [check.label,projectPromptText(data,model,check),model.branches.map(f=>f.label)];
   };
   const mismatch=run();
   a.paths.court.instance='/site/data/standalone/powerx-home/instances/powerx-home';
   a.paths.court.naming={project:'powerx',deployment:'/site/data/standalone/powerx',
     instance:'/site/data/standalone/powerx/instances/default',runtime:'/data/runtime/powerx'};
   const historical=run();
   const model=projectModels(data).find(m=>m.id==='court');
   const identity=projectPromptText(data,model,model.checks.find(c=>c.key==='identity'));
   const directory=model.checks.find(c=>c.key==='directory');
   const assignments=pcAssignments(model,directory);
   const split=assignments.map(a=>projectPromptText(data,model,directory,a));
   const rendered=pcSource(data,model);
   showProjectPrompt(document.querySelector('.pc-back'),assignments.map((item,i)=>({...item,text:split[i]})));
   const unlinked={...model,location:{...model.location,linked:false,instance:null}};
   const verify=pcAssignments(unlinked,directory).map(a=>projectPromptText(data,unlinked,directory,a));
   const staleReport=[{stage:'reviewed',at:a.at+1},{stage:'reported',at:a.at}];
   const staleReview=pcReviewStatus(data,model,staleReport);
   const freshReview=pcReviewStatus(data,{...model,sites:[]},[{stage:'reported',at:a.at-110}]);
   const empty=pcCheckHeading(model,{...directory,problems:[]});
   const noTasks=projectPromptText(data,model,{...directory,problems:[]});
   const naming=model.problems.find(i=>i.title==='项目标识含主机代号');
   const next=workspaceMember({...model,enabled:true,problems:[naming]},data).links.get('source');
   delete a.paths.court.naming;
   delete a.paths.court.instance;
   a.backup.scanned=a.at-5000;
   const stale=run();
   a.backup.scanned=a.at;
   main.branch='develop';task.branch='feature';task.path=taskRoot+'/feature';
   const correct=run();
   main.branch='(detached)';
   const detached=run();
   delete a.paths.court.integration;
   a.paths.court.runtime='/data/runtime/court';
   delete a.paths.court.expectedSource;
   delete a.directory.rows.court.receipts;
   return {mismatch,historical,identity,next,stale,correct,detached,other:run(),split,rendered,verify,staleReview,freshReview,empty,noTasks};
 });
 assert.equal(roles.mismatch[0],'待整改');
 for(const text of [roles.historical[1],roles.identity]){
   assert.match(text,/规范目标（单实例）/);
   assert.ok(text.includes('/site/data/standalone/powerx/instances/default'));
   assert.ok(text.includes('/data/runtime/powerx"'));
   assert.doesNotMatch(text,/home-pc-ubuntu|PowerX Home/);
 }
 assert.equal(roles.next,'项目标识含主机代号');
 assert.match(roles.historical[1],/历史命名待整改/);
 assert.equal(roles.split.length,2);
 const [admin,project]=roles.split;
 assert.equal(admin,roles.historical[1]);
 const jointOwners=$('#project-prompt .pc-recipients button');
 await wait('#project-prompt[open]');
 assert.equal(await jointOwners.first().innerText(),'XDocker 管理执行器');
 assert.equal(await jointOwners.first().getAttribute('aria-pressed'),'true');
 assert.equal(await $('#project-prompt textarea').inputValue(),admin);
 assert.equal(await $('#project-prompt .primary').innerText(),'复制 XDocker 指令');
 assert.match(await $('#project-prompt .pc-scope').innerText(),/先交给 XDocker.*双方联合验收/);
 await layout('joint-plan');
 await jointOwners.last().click();
 assert.equal(await $('#project-prompt textarea').inputValue(),project);
 assert.equal(await $('#project-prompt .primary').innerText(),'复制项目指令');
 assert.match(await $('#project-prompt .pc-scope').innerText(),/收到方案后/);
 await jointOwners.first().click();
 assert.equal(await $('#project-prompt textarea').inputValue(),admin);
 await click('#project-prompt .detail-head button');
 await p.waitForSelector('#project-prompt',{state:'detached'});
 assert.match(roles.rendered,/运行目录<small class="pc-owner">XDocker 先行 · .*? 配合<\/small>/);
 for(const text of roles.split){
   for(const term of ['XDocker 先行','双方联合验收','不切换','不改登记','保全全部版本','制品关联','回退','目录盘点和 Git 盘点'])assert.ok(text.includes(term),term);
 }
 for(const text of roles.verify){
   assert.match(text,/核实前暂停迁移计划/);
   assert.doesNotMatch(text,/先交付新旧路径|授权切换后/);
 }
 assert.match(project,/收到 XDocker 的路径对照表/);
 assert.doesNotMatch(project,/powerx_evidence|artifact_registry/);
 for(const term of ['先交付新旧路径对照表','powerx_evidence.py','artifact_registry.py','artifact-backend','artifact-web-admin','PowerX/dev'])assert.ok(admin.includes(term),term);
 for(const term of ['【运行路径引用】','【分支与工作树】','不得修改 XDocker 登记','保全','验收条件','artifact-backend','重新体检'])assert.ok(project.includes(term),term);
 assert.doesNotMatch(project,/【登记与部署配置】|artifact-web-admin/);
 for(const term of ['XDocker 管理执行器','【登记与部署配置】','不得修改业务仓库','迁移须另行授权','规范目标（单实例）'])assert.ok(admin.includes(term),term);
 assert.doesNotMatch(admin,/【分支与工作树】|【运行路径引用】|024-ai-engineering-skills/);
 assert.match(roles.identity,/XDocker 管理执行器/);
 assert.doesNotMatch(roles.identity,/024-ai-engineering-skills|artifact-backend/);
 assert.match(roles.staleReview,/待更新.*重新体检.*目录盘点.*源码盘点/);
 assert.match(roles.freshReview,/仍有问题/);
 assert.doesNotMatch(roles.empty,/data-pc-prompt|data-pc-copy/);
 assert.match(roles.rendered,/复制整改指令/);
 assert.equal(roles.noTasks,'');
 assert.doesNotMatch(roles.other[1],/powerx-home|home-pc-ubuntu|PowerX Home|双方联合验收|powerx_evidence/);
 assert.deepEqual(roles.mismatch[2],['主仓分支不符','集成分支占用']);
 for(const term of ['主仓应检出 develop','/data/worktrees/PowerX/024-ai-engineering-skills','修改 34 项',
   '差异待核实','领先 2、落后 33 个提交','已分叉','旧盘点待复查','归属已核实','a'.repeat(40),
   '不要切换分支或移动工作树','git worktree list --porcelain'])assert.ok(roles.mismatch[1].includes(term),term);
 assert.doesNotMatch(roles.mismatch[1],/领先 3|归属待确认|当前分支不决定/);
 assert.deepEqual(roles.stale[2],['分支待核实']);
 assert.deepEqual(roles.correct[2],[]);
 assert.match(roles.detached[1],/分离 HEAD/);
 assert.deepEqual(roles.other[2],[]);
 await p.evaluate(()=>location.hash='projects/detail/court/health');
 await p.waitForFunction(()=>location.hash==='#projects/detail/court/summary');
 const evidence=await p.evaluate(()=>{
   const data=structuredClone(serviceHubUI.data),at=data.assessment.at;
   const backup={snapshots:{backup1:at-60,backup2:at-90001},verified:{backup1:at-10}};
   data.assessment.backup={enabled:true,current:true,scanned:at,projects:{court:backup},errors:['backup2']};
   const section=document.createElement('div');
   const display=()=>{
     section.innerHTML=pcProtection(data,projectModels(data).find(m=>m.id==='court'));
     return section.textContent;
   };
   const partial=display();
   backup.off=true;
   return {partial,paused:display()};
 });
 assert.match(evidence.partial,/备份盘 1.*有效期内.*通过恢复验证.*备份盘 2.*不在有效期内.*尚无恢复验证记录.*整盘备份异常/s);
 assert.match(evidence.paused,/未保护/);
 assert.doesNotMatch(evidence.paused,/通过恢复验证/);
 for(const [key,route] of Object.entries(targets)){
   await p.evaluate(key=>location.hash='projects/detail/court/summary/'+key,key);
   await p.waitForFunction(route=>location.hash==='#projects/detail/court/'+route,route);
 }
 await click('.pc-sections [href$="/summary"]');await wait('#pc-identity');
 assert.ok(await $('.pc-pending .pc-state').evaluateAll(badges=>badges.length>0&&badges.every(b=>b.offsetHeight<=parseFloat(getComputedStyle(b).lineHeight)+8)));
 await click('.pc-pending [href$="/source"]');
 await wait('#pc-directory');
 assert.equal(await $('#project-catalog [href^="#temporary/report"],#pc-directory .pc-footer').count(),0);
 assert.doesNotMatch(await $('#pc-directory').innerText(),/复核目录|待核对目录中/);
 assert.equal(await $('[data-pc-check="court"]').count(),1);
 const limited=await p.evaluate(()=>{
   const data=serviceHubUI.data,m=projectModels(data).find(m=>m.id==='court');
   const examples=Array.from({length:5},(_,i)=>({path:'/data/runtime/court/dir-'+i,rule:'runtime',assigned:false}));
   const div=document.createElement('div');
   div.innerHTML=pcSource(data,{...m,dirs:{confirmed:0,possible:6,examples}});
   return div.querySelector('#pc-directory').textContent;
 });
 assert.match(limited,/仅列出前 5 条目录线索/);
 assert.match(limited,/归属待确认.*dir-4/s);
 assert.doesNotMatch(limited,/复核目录|待核对目录中/);
 assert.equal(await $('[data-pc-terminal],#project-terminal,script[src*="project_terminal"],link[href*="project_terminal"]').count(),0);
 const direct=$('#pc-directory [data-pc-copy="court"]');
 assert.ok(await direct.isVisible());
 assert.equal(await $('#pc-directory .pc-tree-actions button').count(),2);
 assert.equal(await direct.innerText(),'复制整改指令');
 await p.evaluate(width=>{
   window.copied=[];
   Object.defineProperty(navigator,'clipboard',{configurable:true,value:width===390?undefined:{
     writeText:async text=>window.copied.push(text)
   }});
   document.execCommand=cmd=>{
     if(cmd!=='copy')return false;
     const field=document.activeElement;
     window.copied.push(field.value.slice(field.selectionStart,field.selectionEnd));
     return true;
   };
 },w);
 await direct.click();
 await p.waitForFunction(()=>window.copied.length===1);
 const copied=await p.evaluate(()=>window.copied[0]);
 assert.match(copied,/整改指令 · 目录规范[\s\S]*court/);
 assert.match(copied,/本指令不授予变更权限/);
 assert.doesNotMatch(copied,/连接检查已过期|未读取备份记录/);
 assert.equal(await direct.innerText(),'已复制指令');
 assert.equal(await $('dialog[open]').count(),0);
 await layout('copy-instructions');
 await p.evaluate(()=>{
   Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async()=>{throw Error('denied')}}});
   document.execCommand=()=>false;
 });
 await direct.click();
 await wait('#project-prompt[open]');
 assert.equal(await $('#project-prompt textarea').evaluate(t=>t.value.slice(t.selectionStart,t.selectionEnd)),copied);
 assert.match(await $('#project-prompt .pc-scope').innerText(),/手动|长按复制/);
 await p.keyboard.press('Escape');
 await p.waitForFunction(()=>document.activeElement?.dataset.pcCopy==='court');
 await p.evaluate(()=>{delete navigator.clipboard;delete document.execCommand});
 await treeEntry.click();
 await dialog.locator('[data-review-mode=prompt]').click();
 const previewField=dialog.locator('textarea');
 assert.match(await previewField.inputValue(),/court/);
 assert.match(await previewField.inputValue(),/整改指令 · 目录规范/);
 assert.match(await previewField.inputValue(),/仅限本项目/);
 assert.match(await $('#pc-directory').innerText(),/项目执行器/);
 const recipients=dialog.locator('.pc-recipients button');
 if(await recipients.count()){
   const original=await previewField.inputValue();
   assert.ok(copied.includes(original));
   await recipients.last().click();
   assert.ok(copied.includes(await previewField.inputValue()));
   assert.match(await previewField.inputValue(),/仅限 XDocker 管理范围/);
   await recipients.first().click();
   assert.equal(await previewField.inputValue(),original);
 }
 await layout('remediation');
 assert.doesNotMatch(await previewField.inputValue(),/连接检查已过期|未读取备份记录/);
 await dialog.locator('[data-close]').click();
 assert.equal(await $('.pc-path .pc-state').first().textContent(),'位置不合规');
 assert.equal(await $('[data-hub-merge-project]').count(),0);
 await direct.waitFor();
 await layout('source-rules');
 await click('.pc-sections [href$="/summary"]');await wait('#pc-identity');
 await p.evaluate(()=>connectionState('offline','连接中断'));
 await wait('#shell-recheck');await layout('connection-error');
 await p.evaluate(()=>connectionState('connected','管理连接正常',true));
 assert.equal(await $('#shell-runtime').isVisible(),false);
 const followup='.pc-sections [href$="/followup"]';
 await click(followup);await wait('#pc-stage');
 assert.equal(await $('.pc-check').count(),0);
 await layout('followup');
 const readOnly=await p.evaluate(()=>{
   const data=serviceHubUI.data, model=projectModels(data).find(m=>m.id==='court');
   const view=projectProgress({...data,operations_enabled:false},model);
   const failed=projectProgress({...data,assessment:null},model);
   return {view,failed};
 });
 assert.match(readOnly.view,/只能查看/);assert.doesNotMatch(readOnly.view,/<form/);
 assert.match(readOnly.failed,/读取失败.*刷新/);assert.doesNotMatch(readOnly.failed,/<form/);
 await $('#pc-stage').selectOption('reported');
 await click('.pc-sections [href$="/summary"]');await wait('#pc-identity');
 await click('.pc-pending [href$="/source/protection"]');
 await wait('#pc-protection');
 assert.equal(await $('#pc-stage').count(),0);
 await click(followup);await wait('#pc-stage');
 assert.equal(await $('#pc-stage').inputValue(),'reported');
 await click('#pc-progress button');
 await wait('#pc-progress[data-number="'+(1440===w?1:390===w?2:3)+'"]');
 assert.match(await $('.pc-progress li').first().textContent(),/已处理/);
 await wait('.pc-progress [role=status]');
 assert.match(await $('.pc-review').innerText(),/待更新/);
 await click('[data-pc-check=court]');await wait('[data-pc-check=court]:enabled');
 assert.match(await $('#notice').textContent(),/已检查 1 个入口/);
 await click('#notice-close');
 await click('.pc-back');
 await wait('#project-court');assert.equal(await $('#pc-search').inputValue(),'court');
 await click('#tools-court summary');await wait('[data-hub-links="court"]:enabled');
 const merge='#tools-court [data-hub-merge-project="court"]';
 assert.equal(await $(merge).innerText(),'合并项目登记');
 await click(merge);await wait('#hub-merge-project-form [type=submit]:enabled');
 assert.equal(await $('#hub-merge-project-form h2').innerText(),'合并项目登记');
 assert.match(await $('[data-merge-summary]').innerText(),/court-api 的网站入口归到 项目 court/);
 await layout('merge-preview');
 await click('#hub-merge-project-form [data-merge-manual]');
 assert.equal(await $('#hub-merge-project-form [type=submit]').isDisabled(),true);
 await click('#hub-merge-project-form [value=craft]');
 await wait('#hub-merge-project-form [type=submit]:enabled');
 assert.match(await $('[data-merge-preview] h3').innerText(),/craft 的网站入口归到 项目 court/);
 await layout('merge-choice');await click('#hub-merge-project-form [data-hub-close]');
 assert.equal(await $('#pc-search').inputValue(),'court');
 await layout('projects');await click('[data-hub-links="court"]');await wait('#hub-alias-form');await layout('links');
 await click('[data-add-alias]');assert.equal(await $('[name=aliases]').inputValue(),'com.powerx.plugin.court');
 await click('dialog[open] [data-station-project][href$="queue"]');await wait('#station-queue');assert.match(await pager(),/共 75 项/);
 await p.evaluate(()=>location.hash='projects/list');
 await click('#tools-court summary');await click('[data-hub-links="court"]:enabled');
 await click('dialog[open] [data-project-services]');
 await wait('[data-hub-all-projects]');
 assert.equal(await $('[data-service-project]').count(),1);
 await click('[data-hub-all-projects]');
 assert.equal(await $('[data-service-project]').count(),3);
 await p.evaluate(()=>location.hash='projects/suggestions');
 await wait('[data-pg=suggest]');await layout('suggestions');
 await click('[data-pg=suggest]');await wait('#pg-dialog');await click('[data-dismiss]');
 await click('#view-projects-list');await click('[href="#projects/groups"]');await wait('[data-pg=save]');await layout('groups');
 const modalSave=async()=>{
   await click('#pg-dialog [type=submit]');
   await p.waitForSelector('#pg-dialog',{state:'detached'});
 };
 await click('[data-pg=save]');await wait('#pg-dialog');await layout('edit');
 await $('#pg-dialog input[name=title]').fill('Sample '+w);
 await $('#pg-dialog [value=craft]').check();
 await $('#pg-dialog [value=court]').check();
 await modalSave();
 await wait('.pg-card .wa-link');await click('.pg-card .wa-link');
 await wait('.wa-matrix');await layout('workspace');
 assert.match(await $('#project-catalog h3').first().innerText(),/工作区总览/);
 assert.equal(await $('.wa-grid,[data-audit],.wa-matrix [data-pc-prompt]').count(),0);
 await click('#wa-scope-2 summary');
 await p.getByText(/请核实以下项目是否应共用目录.*court-api/).waitFor(); // shares the directory across groups
 const reportURL=p.url();
 const scopeStates=await p.evaluate(()=>{
   const data=structuredClone(serviceHubUI.data);
   const org=data.identity.org,group=org.members.craft;
   const members=projectModels(data).map(m=>({...m,enabled:false}));
   const disabled=workspaceReport(data,group,members).level;
   org.members['missing-project']=group;
   const stale=workspaceReport(data,group,members).level;
   delete org.members['missing-project'];
   data.assessment.paths.court={state:'unavailable'};
   const models=projectModels(data),report=workspaceReport(data,group,models);
   return {disabled,stale,all:report.level,filtered:pcListRows(data,models.filter(m=>m.id==='craft'),models).includes('pc-state-critical')};
 });
 assert.deepEqual(scopeStates,{disabled:'na',stale:'attention',all:'critical',filtered:true});
 assert.equal(await $('.wa-matrix [data-member]').count(),2);
 const treeLink=await p.evaluate(()=>{
   const data=structuredClone(serviceHubUI.data),group=data.identity.org.members.craft;
   data.assessment.paths.craft={state:'ok',path:'/data/workspace/Craft',source:'/data/workspace/Craft'};
   data.assessment.backup={enabled:true,current:true,scanned:1,projects:{craft:{snapshots:{},trees:[
     {main:true,path:'/data/workspace/Craft'},...['one','two','three'].map(path=>({path:'/old/'+path,standard:false}))]}}};
   const div=document.createElement('div');
   div.innerHTML=workspacePage(data,group);
   const link=div.querySelector('[data-member=craft] .wa-next [href$="/source"]');
   return [link?.textContent,link?.hash,div.textContent.includes('/old/one')];
 });
 assert.deepEqual(treeLink,['3 个工作树位置待核实','#projects/detail/craft/source',false]);
 for(const section of ['identity','directory','protection','runtime']){
   const id='check-craft-'+section;
   const label=await $('#'+id+' strong').innerText();
   await click('#'+id);await checkDestination('craft',section,label);
   assert.match(await $('.pc-back').innerText(),/返回工作区总览/);
   await click('.pc-back');await wait('.wa-matrix');
   assert.equal(p.url(),reportURL);
   assert.equal(await p.evaluate(()=>document.activeElement.id),id);
 }
 await p.evaluate(()=>location.hash+='/trees');
 await p.waitForFunction(url=>location.href===url,reportURL);
 await click('.wa-back');await wait('[data-station-team][href$=queue]');
 await p.evaluate(()=>location.hash='projects/list');await wait('#pc-search');
 await $('#pc-search').fill('craft');await click('#pc-filters .primary');
 await wait('.wa-group .wa-link');
 assert.match(await $('.pc-group-title').innerText(),/共 2 个项目.*本页显示 1 个/s);
 const groupStatus=await $('.wa-summary .pc-state').innerText();
 await layout('workspace summary');
 await click('.pc-group-title');await wait('.pc-group-title[aria-expanded=false]');
 await click('.wa-group .wa-link');await wait('.wa-matrix');
 assert.equal(p.url(),reportURL);
 assert.equal(await $('#project-catalog .panel-head .pc-state').innerText(),groupStatus);
 assert.equal(await $('.wa-matrix [data-member]').count(),2);
 await click('#wa-member-court');await wait('#pc-detail-title');
 await click('.pc-sections [href$="/source"]');await wait('#pc-directory .pc-fields');
 await click('.pc-back');await wait('.wa-matrix');
 assert.equal(p.url(),reportURL);
 await click('.wa-back');await wait('.pc-group-title[aria-expanded=false]');
 assert.equal(await $('#pc-search').inputValue(),'craft');
 await click('.pc-group-title');await click('#project-craft');await wait('#pc-detail-title');
 assert.equal(await $('#pc-workspace,.pc-identity a,.project-center .wa-link').count(),0);
 assert.match(await $('.pc-identity').innerText(),/Sample/);
 assert.ok(await $('.pc-identity [data-pg=assign]').isVisible());
 await click('.pc-back');await wait('#pc-search');
 assert.equal(await $('#pc-search').inputValue(),'craft');
 await p.evaluate(()=>location.hash='projects/groups');await wait('[data-station-team][href$=queue]');
 await click('.pg-card [data-pg=save]');await wait('#pg-dialog');
 await $('#pg-dialog [value=court]').uncheck();await modalSave();
 await p.waitForFunction(()=>document.querySelector('.pg-card [data-pg=members]')?.textContent.startsWith('1 个项目'));
 await click('[data-station-team][href$=queue]');await wait('#station-queue');
 assert.match(await pager(),/共 77 项/);
 await $('[name=team]').selectOption('_none');await click('#station-queue .primary');await wait('#station-queue');
 assert.match(await pager(),/共 75 项/);
 await tab('history');await $('[name=group]').selectOption('team');
 await click('#station-filter .primary');await wait('[data-team-focus]');
 await click('[data-team-focus]');await wait('[data-history-focus]');await click('[data-history-focus]');
 await wait('[data-history-back]');await click('[data-history-back]');await wait('[data-team-back]');
 await click('[data-team-back]');await wait('[data-team-focus]');
 await p.evaluate(()=>location.hash='projects/groups');
 await wait('[data-team-link][href$=services]');
 await click('[data-team-link][href$=services]');await wait('#service-team');
 assert.equal(await $('[data-service-project]').count(),1);
 await p.evaluate(()=>location.hash='projects/groups');
 await wait('[data-team-link][href$="station/projects"]');
 await click('[data-team-link][href$="station/projects"]');await wait('[data-pg=policy]');
 await click('[data-pg=policy]');await wait('#pg-dialog');await layout('group policy');
 await $('#pg-dialog [name=mode]').selectOption('limit');
 await $('#pg-dialog [name=wait]').fill('42');await modalSave();
 await wait('.bc-row');assert.match(await $('.bc-row').first().innerText(),/42 秒/);
 await p.evaluate(()=>location.hash='projects/groups');
 await click('[data-team-link][href$=scope]');await wait('#scope-team');
 assert.equal(await $('[data-scope-pick]').count(),1);await layout('group coverage');
 await p.evaluate(()=>location.hash='projects/groups');
 await wait('[data-pg=save]:not([data-pg-id=""])');
 await click('[data-pg=save]:not([data-pg-id=""])');
 await $('#pg-dialog [value=craft]').uncheck();await modalSave();
 await wait('[data-pg=delete]');
 assert.equal(await p.evaluate(()=>{const data=serviceHubUI.data;return workspaceReport(data,Object.keys(data.identity.org.groups)[0],projectModels(data)).level}),'na');
 await click('[data-pg=delete]');await modalSave();
 await p.waitForSelector('[data-pg=delete]',{state:'detached'});
 // Same-name tasks are optional attribution, independent of registration compliance.
 assert.equal((await get('ownership-fixture',true))[0],200);
 await p.goto('http://workstation.test/?deep=1#projects/detail/court/source/protection');
 await p.waitForFunction(()=>document.activeElement.id==='pc-protection');
 await p.reload();
 await p.waitForFunction(()=>document.activeElement.id==='pc-protection');
 assert.ok(await $('#pc-protection').evaluate(el=>el.getBoundingClientRect().top<innerHeight));
 await p.goto('http://workstation.test/?ownership=1#projects/detail/court/summary/identity');
 await wait('#pc-identity');
 assert.doesNotMatch(await $('#pc-identity').innerText(),/任务标识|同名任务/);
 await click('[data-pc-host-check]');await wait('#view-preflight-overview');
 await click('.pc-back');await wait('#pc-identity');
 assert.ok(await p.evaluate(()=>{
   const previous=snapshot,backups=backupData;
   try{
     const item={name:'court-api',service:'api'},group={name:'court'};
     const target={...item,id:'log-target',project:group.name};
     snapshot={container_inventory_available:true,log_services:[target]};
     if(!envLogButton(group,item).includes('log-target')||envLogButton({name:'other'},item)||envLogButton({...group,conflict:true},item))return false;
     snapshot.log_services.push({...target,id:'duplicate'});
     if(envLogButton(group,item))return false;
     backupData={instances:['court-a','court-b'],backups:[],application_centers:[]};
     const html=deploymentBackups('court-a');
     return html.includes('court-a')&&!html.includes('court-b');
   }finally{snapshot=previous;backupData=backups;}
 }));
 await click('.pc-sections [href$="/resources"]');await wait('xd-inventory[view=environments]');
 await wait('xd-inventory [data-inspect]');
 assert.match(await $('.env-results').innerText(),/preview-01/);
 async function checkProjectPane(){
   const bounds=await p.evaluate(()=>{
     const box=s=>document.querySelector(s).getBoundingClientRect();
     const nav=box('.pc-detail-nav'),current=box('.pc-detail-nav [aria-current]'),pane=box('.pc-detail-pane');
     return {visible:current.left>=nav.left-1&&current.right<=nav.right+1,
       side:nav.right<=pane.left&&nav.top===pane.top&&nav.width<=200,
       strip:nav.height<=64&&nav.bottom<=pane.top};
   });
   assert.ok(bounds.visible && (w>760?bounds.side:bounds.strip),JSON.stringify(bounds));
 }
 await checkProjectPane();
 const filters=await $('.pc-detail-pane .env-filter select').evaluateAll(nodes=>nodes.map(el=>el.getBoundingClientRect().top));
 assert.equal(filters[0],filters[1]);
 assert.ok(await $('.env-results tbody tr').first().evaluate(el=>el.getBoundingClientRect().top+scrollY<innerHeight));
 await click('.pc-detail-nav [href$="/services"]');await wait('#pc-runtime');await checkProjectPane();
 await click('.pc-sections [href$="/source/protection"]');
 await click('[href$="/protection/instances"]');await wait('.pc-check .pc-note');await checkProjectPane();
 if(w<=720)await click('#sync-nav-toggle');
 await click('#workspace-navigation [data-tab=resources]');
 await click('#view-resources-environments');await wait('[data-env-owner]');
 assert.equal(await $('#view-resources-environments').count(),1);
 assert.equal(await $('#view-resources-environments').evaluate(el=>!!el.closest('.sidebar')),w>720);
 assert.equal(await $('#console-tools-list a[href="#services/logs"]').count(),0);
 assert.ok(await $('xd-inventory .env-bar a[href^="#services/"]').isVisible());
 await layout('resource navigation');
 await $('.env-filter input').fill('preview-01');await click('[data-env-owner]');
 await wait('.pc-back[href="#resources/environments"]');await click('.pc-back');
 await wait('[data-env-owner]');assert.equal(await $('.env-filter input').inputValue(),'preview-01');
 await click('[data-env-owner]');await wait('.env-tabs');
 await click('.env-tabs [href$="/capacity"]');await wait('[data-plan="2"]');
 await $('[data-plan="2"]').selectOption('2');
 await click('.env-plans summary');
 const branches=$('[data-slot$="-branch"]');
 assert.equal(await branches.count(),2);
 await branches.first().fill('develop');await branches.last().fill('develop');
 await $('[data-slot="2-0-owner"]').fill('A');await $('[data-slot="2-1-owner"]').fill('B');
 await click('.env-tabs [href$="/databases"]');await wait('xd-inventory[view=databases] .empty');await checkProjectPane();
 await click('.env-tabs [href$="/capacity"]');await wait('[data-slot="2-1-owner"]');await checkProjectPane();
 assert.equal(await $('[data-slot="2-1-owner"]').inputValue(),'B');
 await $('[data-plan="2"]').selectOption('4');await wait('.env-total .warn');
 await click('[data-reset-plan]');assert.equal(await branches.count(),0);
 await click('.env-tabs [href$="/jobs"]');await wait('[data-pc-jobs]');await checkProjectPane();
 assert.equal(await $('[data-pc-directory]').count(),0);
 assert.match(await $('.pc-job-hint').innerText(),/1 项.*Court/);
 await click('[data-pc-jobs]');await wait('.pc-jobs button');
 const confirm='.pc-job-review [type=submit]';
 assert.ok(await $(confirm).isDisabled());
 await click('.pc-jobs button');await wait('.pc-jobs summary');
 assert.match(await $('.pc-jobs').innerText(),/重型编译.*1 项/);
 await click('.pc-jobs summary');await wait('.pc-jobs details div div');
 assert.match(await $('.pc-jobs').innerText(),/ssh[\s\S]*fixture000[\s\S]*\/mock\/job/);
 assert.doesNotMatch(await $('.pc-jobs').innerText(),/wrong/);
 await layout('review jobs');
 await click('.pc-job-review .dialog-actions [data-hub-close]');
 assert.equal(writes,0);assert.ok(await $('[data-pc-jobs]').isVisible());
 staleDetail=true;
 await click('[data-pc-jobs]');await p.getByText(/任务或归属已变化/).waitFor();
 assert.ok(await $(confirm).isDisabled());await p.keyboard.press('Escape');
 await wait('body:not(:has(dialog[open])) [data-pc-jobs]');
 staleDetail=false;readOnlyDetail=true;
 await p.reload();await click('[data-pc-jobs]');await wait('.pc-jobs summary');
 assert.equal(await $(confirm).count(),0);
 await click('.pc-job-review .dialog-actions [data-hub-close]');
 assert.equal(writes,0);
 readOnlyDetail=false;await p.reload();
 await click('[data-pc-jobs]');await wait(confirm+':enabled');await click(confirm);
 await p.waitForSelector('[data-pc-jobs]',{state:'detached'});
 assert.equal(writes,1);
 const [,after]=await get('/api/service-hub?links=1&assessment=1');
 assert.deepEqual(after.identity.manual,{'old-name':'court',Court:'court'});
 assert.equal(after.assessment.tasks.court.total,76);
 assert.equal((await get('ownership-fixture',false))[0],200);
 console.log(w,'ok');await p.close()
}
assert.deepEqual(errors,[]);
}finally{await b.close();backend.stdin.end()}
})().catch(e=>{console.error(e);process.exitCode=1;backend.stdin.end()})
