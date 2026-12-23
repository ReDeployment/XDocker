// Intercept all requests. No listening sockets, external services or live data.
'use strict';
const {chromium}=require('playwright-core'), assert=require('node:assert/strict');
const base='services/admin/static/';
const rows=Array.from({length:47},(_,i)=>({
  id:'item-'+i, path:'/data/runtime/example/job.'+i+'-a-long-name-for-a-very-narrow-screen',
  job:i===0?{id:'task-0',status:'done'}:null,
  project:i===1?'':'app',routing:i===1?{status:'suggested',candidates:['beta']}:null,name:'示例项目',group:'a',workspace:'DemoWorkspace',size:100000-i,
  modified:1720000000,firstSeen:1720000001,origin:i?'event':'baseline',decision:i?'review':'active',
  holders:i?[]:['容器 demo（运行中）'],step:i?'核实归属':'等待使用者归还',files:{media:[1,4096],protected:[6,24576]},
  protectedGroups:{business:[1,4096],source:[2,8192],environment:[3,12288]},risks:['核实任务'],status:'review',kind:i===46?'tree':'job'
}));
const leases={at:1720000000,entries:rows.map((_,i)=>({resource:'cache',path:'/runtime/go-cache',
  kind:'cache',job:'task-'+i,project:'demo',source:i?'terminal':'agy',active:1,uncertain:1,
  heartbeat:1720000000,started:1720000000,outcome:i===0?'active':i===1?'uncertain':'done',released:i>1?1720000000:null}))};
const coverage={at:1720000000,tasks:rows.map((_,i)=>({id:'task-'+i,source:i?'terminal':'agy',
  project:'demo',kind:'test',status:'done',started:1720000000,kinds:i?[]:['cache']}))};
const fallback={csrf:'test',revision:'0000000000000',engine:{Version:'none'},jobs:[],events:[],instances:[],
  services:[],sites:[],certificates:[],notifications:[],projects:[]};
(async()=>{
 const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true,args:['--no-proxy-server','--disable-dev-shm-usage']});
 try{
 for(const width of [1440,390,320]){
  const page=await browser.newPage({viewport:{width,height:860},serviceWorkers:'block'});
  const errors=[];let failed=true,previewed=0,write=false,decisions=0,policies=0,conflict=true;
  let closed=0,blockRefresh=false,resumeRefresh;
  const paused=new Promise(resolve=>{resumeRefresh=resolve});
  const reviews={cases:[],logs:[],policy:{failedHours:24,mediaDays:3,reportDays:7,artifactDays:7,releases:5,backupDays:14,partialHours:24,isolationHours:24,automatic:false,revision:0}};
  leases.lifecycle={clients:[{id:'core',project:'PowerX',root:'/runtime/dev/releases',component:'backend',
    instance:'dev',reported:1720000000,generation:2,adapter:'core',references:{current:'v55',previous:'v54',protected:['v51']}}],
    deliveries:[{resource:'a'.repeat(32),client:'core',version:'v55',owner:'1'.repeat(32),tool:'job.demo',origin:'/tmp/demo',revision:'b'.repeat(64)},
      {resource:'c'.repeat(32),client:'core',version:'v52',removed:1720000000,origin:'/tmp/demo2'}],
    events:[{at:1720000000,action:'sync',request_id:'ui-sync',project:'PowerX',generation:2,component:'backend'}]};
  const tracking={ready:true,watch:{running:true,watched:8},scan:1720000000,arrivals:46,baselineCount:1,files:25,pending:0};
  const tracked=Array.from({length:25},(_,i)=>({n:i+1,path:rows[0].path+'/test-'+i+'.png',file:1,kind:'media',parent:rows[0].id,scanned:1720000000,
    first:1710000000,last:1720000000,origin:i?'event':'baseline',size:1024,ended:i===2?1720000005:null}));
  let failJournal=true,fileReviews=0;
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(6000);
  const $=s=>page.locator(s),click=s=>$(s).first().click();
  const routeTo=async key=>{
    await page.evaluate(key=>location.hash='temporary/'+key,key);
    await $('.tmp[data-temp-view="'+key+'"]').waitFor();
  };
  const layout=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.route('**/*',route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==='/')return route.fulfill({path:base+'index.html'});
    if(path.startsWith('/assets/'))return route.fulfill({path:base+path.slice(8)});
    if(path==='/api/resources/temporary/history'){
      if(failJournal){failJournal=false;return route.fulfill({status:503,json:{error:'追踪暂时不可用'}});}
      const q=new URL(route.request().url()).searchParams;
      const start=(Number(q.get('page'))-1)*Number(q.get('size'));
      const filtered=tracked.filter(x=>!q.get('period')||x.origin===q.get('period'));
      const records=q.get('scope')==='registry'?[{path:'/test/job.original',resource:'a'.repeat(32),origin:'registry',removed:1710000000,kind:'job'}]:filtered;
      return route.fulfill({json:{ready:true,items:records.slice(start,start+Number(q.get('size'))),
        total:records.length,page:Number(q.get('page')),size:Number(q.get('size'))}});
    }
    if(path==='/api/resources/temporary'){
      if(failed){failed=false;return route.fulfill({status:503,json:{error:'读取失败'}})}
      if(route.request().method()==='POST'){
        const body=route.request().postDataJSON();
        if(body.action==='file-preview'){
          assert.deepEqual(body.ids,[1,21]);
          return route.fulfill({json:{token:write?'issued':null,items:body.ids.map(n=>({...tracked[n-1],id:n,risks:['仅复核']}))}});
        }
        if(body.action==='file-decide'){
          assert.equal(body.decision,'project');assert.equal(body.token,'issued');assert.deepEqual(body.ids,[1,21]);
          fileReviews++;
          return route.fulfill({json:{queued:false,count:2}});
        }
        if(body.action==='preview'){
          assert.equal(body.ids.length,write?1:21);previewed++;
          return route.fulfill({json:{token:write?'ticket':null,size:123456,items:rows.filter(r=>body.ids.includes(r.id)).map(r=>({...r,eligible:write}))}});
        }
        assert.ok(write);
        if(body.action==='policy'){
          assert.equal(body.values.mediaDays,5);
          assert.equal(body.previous,0);assert.equal(body.values.automatic,undefined);
          Object.assign(reviews.policy,body.values,{revision:1});policies++;
          return route.fulfill({json:{policy:reviews.policy}});
        }
        if(body.action==='decide'){
          assert.equal(body.token,'ticket');assert.equal(body.revision,'test');assert.equal(body.decision,'project');
          assert.equal(body.owner,'Core');assert.equal(body.reason,'待核对切换结果');
          if(conflict){conflict=false;return route.fulfill({status:409,json:{error:'预览已过期'}});}
          decisions++;
          reviews.cases=[{id:'review1',version:1,status:'project',path:rows[0].path,owner:body.owner,reason:body.reason,
            size:1000,changed:1720000000,project:'PowerX',detail:'已登记'}];
          return route.fulfill({json:{count:1}});
        }
        if(body.action==='case'){
          assert.deepEqual(body,{action:'case',id:'review1',version:1,operation:'close'});
          Object.assign(reviews.cases[0],{version:2,status:'closed',detail:'已核实路径消失'});
          closed++;blockRefresh=true;
          return route.fulfill({json:{queued:false}});
        }
        throw Error('unexpected action '+body.action);
      }
      if(blockRefresh){
        blockRefresh=false;
        return paused.then(()=>route.fulfill({status:503,json:{error:'刷新暂时失败'}}));
      }
      const warnings=write?['部分同用户进程不可见']:[];
      return route.fulfill({json:{enabled:true,writable:write,leases,coverage,reviews,tracking,status:{},report:{at:1720000000,revision:'test',warnings,rows}}});
    }
    return route.fulfill({json:fallback});
  });
  await page.goto('http://inventory.test/#temporary/overview');
  await $('.tmp [role=alert]').waitFor();
  await click('[data-tmp=reload]');await $('[data-tmp-group]').waitFor();
  assert.equal(await $('[data-tmp=scan]').count(),0);await layout();
  await click('#view-temporary-report');await click('[data-tmp=guide]');await layout();assert.match(await $('#tmp-dialog').innerText(),/文件追踪/);
  await click('#tmp-dialog [data-tmp-nav="report"]');
  await click('.tmp-filter-toggle');
  await $('#tmp-filter').waitFor();await layout();
  const check=await page.evaluate(()=>{
    const a={path:'/data/test',size:1024};
    const [item]=tempInspection([],{items:[{status:'issue',path:'/data/test',rule:'output',key:'x'}]});
    return [tempMeasured([a,a,{path:'/data/test/a/b',size:900}]),tempInspectionRow(item,new Set(),{})];
  });
  assert.equal(check[0],'1.0 KiB');assert.match(check[1],/查看依据/);
  assert.doesNotMatch(check[1],/data-tmp-item|data-project-start|data-tmp-single/);
  await $('#tmp-filter [name=project]').selectOption('beta');await click('#tmp-filter .primary');
  assert.equal(await $('[data-tmp-item]').count(),1);
  assert.match(await $('.tmp-inspection').innerText(),/beta（待确认）/);
  await click('#tmp-filter [data-tmp=clear]');
  await $('#tmp-filter select[name=period]').selectOption('baseline');await click('#tmp-filter .primary');
  assert.equal(await $('[data-tmp-item]').count(),1);
  await click('[data-tmp-detail]');await layout();
  assert.match(await $('#tmp-dialog').innerText(),/容器 demo/);
  assert.equal(await $('#tmp-dialog a[href="#workstation/queue/task-0"]').count(),1);
  assert.match(await $('#tmp-dialog').innerText(),/业务或附件暂存 1 项.*源码、文档与样例 2 项.*依赖缓存与浏览器环境 3 项/);
  await click('[data-tmp-files]');await $('[data-tmp=retry-history]').waitFor();await click('[data-tmp=retry-history]');
  await $('[data-file-check="1"]').waitFor();await layout();
  assert.equal(await $('[data-file-check]').count(),19);
  assert.match(await $('.tmp').first().innerText(),/仅统计，不列明细/);
  await click('[data-tmp=range]');await layout();await page.keyboard.press('Escape');
  await click('[data-file-check="1"]');await click('[data-tmp-page="2"]');
  await click('[data-file-check="21"]');await click('[data-tmp=file-preview]');
  await $('#tmp-dialog[open]').waitFor();assert.equal(await $('#tmp-decision').count(),0);
  await page.keyboard.press('Escape');
  await routeTo('report');
  await page.evaluate(()=>location.hash='temporary/report/task-0');
  await $('.tmp[data-temp-view="task-task-0"]').waitFor();
  assert.equal(await $('[data-tmp-item]').count(),1);
  assert.equal(await $('[data-tmp-item="item-0"]').count(),1);
  await click('.tmp-inspect-links a[href="#temporary/report"]');await $('.tmp[data-temp-view="report"]').waitFor();
  assert.equal(await $('#tmp-filter [name=period]').inputValue(),'baseline');
  await routeTo('overview');await click('[data-tmp-group]');await $('#tmp-filter').waitFor();
  assert.equal(await $('[data-tmp-item]').count(),20);await layout();
  await click('#tmp-all');await click('[data-tmp-page="2"]');
  await click('[data-tmp-item="item-20"]');
  await routeTo('leases');await layout();
  assert.equal(await $('[data-tmp-lease]').count(),20);
  await click('[data-tmp-page="2"]');await click('[data-tmp-lease]');
  assert.match(await $('#tmp-dialog').innerText(),/续租中断/);
  await layout();await page.keyboard.press('Escape');
  await $('#tmp-filter input').fill('agy');await click('#tmp-filter .primary');
  assert.equal(await $('[data-tmp-lease]').count(),1);
  await routeTo('overview');await routeTo('leases');
  assert.equal(await $('#tmp-filter input').inputValue(),'agy');
  await routeTo('trees');await routeTo('jobs');await click('#view-temporary-report');
  assert.equal(await $('[data-tmp-item="item-20"]').isChecked(),true);
  await click('[data-tmp=preview]');
  await $('#tmp-dialog[open]').waitFor().catch(async e=>{
    console.error('preview failed',width,errors,await $('.tmp [role=alert],.tmp-strip').allTextContents());
    throw e;
  });
  assert.match(await $('#tmp-dialog').innerText(),/实际释放 0 B/);
  await layout();await page.keyboard.press('Escape');
  await click('[data-tmp-detail]');await $('#tmp-dialog[open]').waitFor();
  await click('#tmp-dialog button');
  await $('#tmp-filter input').fill('no-such-row');
  await click('#tmp-filter .primary');await $('.tmp-list .empty').waitFor();
  await click('[data-tmp=clear]');await click('[data-tmp=unselect]');
  assert.equal(await $('[data-tmp=preview]').count(),0);
  await routeTo('coverage');await layout();
  assert.match(await $('.tmp-strip').innerText(),/未见登记 46/);
  await $('#tmp-filter select[name=risk]').selectOption('missing');await click('#tmp-filter .primary');
  assert.equal(await $('[data-tmp-job]').count(),0);await click('[data-tmp-page="2"]');
  await click('[data-tmp=clear]');await $('#tmp-filter input').fill('agy');await click('#tmp-filter .primary');
  await click('[data-tmp-job]');await $('.tmp[data-temp-view=leases]').waitFor();assert.equal(await $('#tmp-filter input').inputValue(),'task-0');
  assert.equal(await $('[data-tmp-lease]').count(),1);
  await routeTo('coverage');assert.equal(await $('#tmp-filter input').inputValue(),'agy');
  await routeTo('policy');await layout();await routeTo('records');
  await page.reload();await $('.tmp[data-temp-view=records]').waitFor();
  assert.equal(previewed,1);
  await routeTo('versions');await layout();
  assert.equal(await $('[data-tmp-version]').count(),4);
  await click('[data-tmp-version="0"]');await layout();
  assert.match(await $('#tmp-dialog').innerText(),/当前运行/);await page.keyboard.press('Escape');
  await $('#tmp-filter select[name=risk]').selectOption('removed');await click('#tmp-filter .primary');
  assert.equal(await $('[data-tmp-version]').count(),1);
  await click('[data-tmp=events]');assert.match(await $('#tmp-dialog').innerText(),/ui-sync/);await page.keyboard.press('Escape');
  await routeTo('reviews');await layout();assert.equal(await $('[data-tmp-review]').count(),0);
  await routeTo('policy');assert.ok(await $('#tmp-policy input').first().isDisabled());
  assert.match(await $('.tmp').first().innerText(),/按最晚到期时间执行/);
  assert.match(await $('.tmp').first().innerText(),/恢复原位置无需等到期/);
  assert.match(await $('[data-tmp-eligibility]').innerText(),/没有由 XDocker 分配的托管目录/);
  write=true;await click('[data-tmp=reload]');await $('[data-tmp=scan]').waitFor();
  assert.match(await $('[data-tmp-eligibility]').innerText(),/暂停隔离和移除/);
  await $('#tmp-policy [name=mediaDays]').fill('5');
  await routeTo('jobs');await routeTo('policy');
  assert.equal(await $('#tmp-policy [name=mediaDays]').inputValue(),'5');await layout();
  await click('#tmp-policy .primary');await click('#tmp-confirm .primary');await $('[data-tmp-message]').waitFor();
  await $('#tmp-dialog[open]').waitFor({state:'hidden'});
  assert.equal(policies,1);assert.equal(reviews.policy.automatic,false);
  await routeTo('jobs');await click('[data-tmp-item]');await click('[data-tmp=preview]');
  const review=async()=>{
    await $('#tmp-decision [name=owner]').fill('Core');await $('#tmp-decision [name=reason]').fill('待核对切换结果');
    await $('#tmp-decision [name=decision]').selectOption('project');await layout();await click('#tmp-decision .primary');
  };
  await review();await $('#tmp-dialog [role=alert]').waitFor();
  assert.equal(await $('#tmp-decision [name=owner]').inputValue(),'Core');
  await page.keyboard.press('Escape');await click('[data-tmp=preview]');await review();
  await $('[data-tmp-review]').waitFor();await layout();await click('[data-tmp-review]');
  assert.match(await $('#tmp-dialog').innerText(),/待核对切换结果/);
  await click('#tmp-dialog details summary');await click('[data-tmp=select-checklist]');
  assert.ok((await $('.tmp-checklist').inputValue()).includes(rows[0].path));
  assert.match(await $('.tmp-checklist').inputValue(),/不授权删除/);await layout();
  await click('[data-case-op=close]');await click('#tmp-confirm .primary');
  await $('[data-tmp-pending][aria-busy=true]').waitFor();
  assert.equal(await $('[data-tmp-review]').count(),0);await layout();
  assert.ok(await $('[data-tmp=scan]').isDisabled());resumeRefresh();
  await $('[data-tmp-pending][aria-busy=false]').waitFor();
  assert.match(await $('[data-tmp-pending]').innerText(),/无需重复提交/);
  assert.equal(await $('[data-tmp-review]').count(),0);await layout();
  await click('[data-tmp=reload]');await $('[data-tmp-review]').waitFor();
  await click('[data-tmp-review]');assert.match(await $('#tmp-dialog').innerText(),/已核实路径消失/);
  assert.equal(await $('[data-case-op]').count(),0);assert.equal(closed,1);
  await page.keyboard.press('Escape');
  await routeTo('jobs');await click('[data-tmp-item]');await click('[data-tmp=preview]');
  await $('#tmp-decision [name=owner]').fill('Core');await $('#tmp-decision [name=reason]').fill('申请隔离');
  await $('#tmp-decision [name=decision]').selectOption('isolate');await click('#tmp-decision .primary');
  await $('#tmp-confirm').waitFor();await click('[data-tmp=dismiss]');await layout();
  assert.equal(decisions,1);
  reviews.cases=[{id:'held',version:2,status:'isolated',owner:'Core',path:rows[0].path,reason:'保留期检查',
    due:Math.floor(Date.now()/1000)+86400,isolated:'/data/demo/.xdocker-isolated-sample',size:1024}];
  await routeTo('reviews');await click('[data-tmp=reload]');
  await click('[data-tmp-review="held"]');await layout();
  assert.equal(await $('[data-case-op=restore]').count(),1);
  assert.equal(await $('[data-case-op=purge]').count(),0);
  await page.keyboard.press('Escape');
  await click('#view-temporary-trash');await click('[data-tmp-review="held"]');
  assert.equal(await $('[data-case-op=restore]').count(),1);await page.keyboard.press('Escape');
  await routeTo('tracking');await $('[data-file-check="1"]').waitFor();
  await click('[data-file-check="1"]');await click('[data-tmp-page="2"]');await click('[data-file-check="21"]');
  await click('[data-tmp=file-preview]');await $('#tmp-decision').waitFor();await layout();
  assert.equal(await $('#tmp-decision option[value=isolate]').count(),0);
  await review();await $('.tmp[data-temp-view=reviews]').waitFor();assert.equal(fileReviews,1);
  await routeTo('tracking');await $('[data-file-check="21"]').waitFor();
  assert.equal(await $('[data-file-check="21"]').isChecked(),false);
  await $('#tmp-filter select[name=scope]').selectOption('registry');await click('#tmp-filter .primary');
  await $('[data-trace-detail]').first().waitFor();
  assert.match(await $('.tmp-traces').innerText(),/已确认回收/);
  await click('[data-trace-detail]');await layout();await page.keyboard.press('Escape');
  await page.reload();await $('.tmp[data-temp-view=tracking]').waitFor();await layout();
  await routeTo('versions');assert.equal(await $('[data-tmp-version]').count(),4);
  assert.deepEqual(errors,[]);console.log('Temporary resources and retention OK',width);await page.close();
 }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
