// Exercise actual HTML/JS and the in-process Flask API. Browser traffic never leaves this fixture.
'use strict';
const {chromium}=require('playwright-core');
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {once}=require('node:events');
const assert=require('node:assert/strict');
const base='services/admin/static/';
const fallback={csrf:'fixture',revision:'0000000000000',engine:{Version:'none'},jobs:[],events:[],instances:[],
  services:[],sites:[],certificates:[],notifications:[],projects:[]};

async function exercise(browser,width){
  const child=spawn(process.env.PYTHON||'python3',['-B','tests/project_review_fixture.py','--directory'],{stdio:['pipe','pipe','inherit']});
  const done=once(child,'exit');
  const queue=[];
  createInterface({input:child.stdout}).on('line',line=>queue.shift()?.(JSON.parse(line)));
  const request=msg=>new Promise(resolve=>{queue.push(resolve);child.stdin.write(JSON.stringify(msg)+'\n');});
  const page=await browser.newPage({viewport:{width,height:860},serviceWorkers:'block'});
  page.setDefaultTimeout(8000);
  const errors=[],posts=[];
  page.on('pageerror',e=>errors.push(e.message));
  const $=s=>page.locator(s),click=s=>$(s).first().click();
  const see=async(s,part)=>$(s).filter({hasText:part}).first().waitFor();
  const close=async()=>{await page.keyboard.press('Escape');await $('#tmp-dialog[open]').waitFor({state:'hidden'});};
  const open=async key=>{
    const href='#temporary/'+key;
    if(!await $('.tmp a[href="'+href+'"]').count())await click('#view-temporary-report');
    await click('.tmp a[href="'+href+'"]');
    await $('.tmp[data-temp-view="'+key+'"]').waitFor();
  };
  const layout=async()=>{
    const result=await page.evaluate(()=>[document.documentElement,...document.querySelectorAll(
      '.dir-panel,dialog[open],.dir-stats,.dir-groups,.dir-filter,#dir-settings,#dir-exception,.tmp-decision,.tmp-checks,.tmp-cleanup-filters,.tmp-boundary')]
      .map(n=>[n.id||n.className||n.tagName,n.scrollWidth,n.clientWidth]).filter(a=>a[1]>a[2]+1));
    assert.deepEqual(result,[]);
  };
  const reload=async()=>{await click('[data-tmp="reload"]');await $('[data-tmp="reload"]:enabled').waitFor();};
  let fail=false,empty=false,queueState=null,unmatched=false,occupancy='legacy';
  await page.route('**/*',async route=>{
    const r=route.request(),url=new URL(r.url()),path=url.pathname;
    if(path==='/')return route.fulfill({path:base+'index.html'});
    if(path.startsWith('/assets/'))return route.fulfill({path:base+path.slice(8)});
    if(!path.startsWith('/api/resources/temporary'))return route.fulfill({json:fallback});
    if(fail){fail=false;return route.fulfill({status:503,json:{error:'体检记录暂不可读'}});}
    const msg={path:path+url.search};
    if(r.method()==='POST'){msg.body=r.postDataJSON();posts.push(msg.body.action);}
    const reply=await request(msg);
    if(reply.json.directory&&occupancy!=='legacy'){
      const report=reply.json.report,failed=occupancy==='failed';
      const details=failed?Array.from({length:9},(_,i)=>({pid:500+i,fields:7,program:'sshd',reason:'denied'})):[];
      const verified=failed?[]:Array.from({length:9},(_,i)=>({pid:4321+i,fields:7,program:'node'}));
      report.occupancy={at:report.at,direct:28,assisted:verified.length,verified,gone:1,unknown:details.length,details,helper:failed?'absent':'ready'};
      if(failed){
        report.warnings.push('同账号进程占用未全部核实，暂停隔离和移除');
        reply.json.warnings.push(...report.warnings);
      }
      const row=report.rows.find(r=>r.path.endsWith('/.dataset-build.sample'));
      const outputs=Array.from({length:8},(_,n)=>({path:n?'/data/runtime/example/verification-'+n:row.path,
        item:n?'':row.id,measured:1,protected:n?0:3,categories:n?{}:{private:2,database:1},files:3,bytes:4096,
        unknown:!n&&failed?1:0,reasons:n||!failed?{}:{unavailable:1},changed:!n}));
      report.directoryCheck={measured:8,protected:3,unknown:failed?1:0,items:outputs,inherited:2,helper:failed?'absent':'ready'};
      if(failed||occupancy==='changing'){
        const warning='部分目录扫描不完整，占用仅供参考';
        reply.json.warnings.push(warning);
        reply.json.directory.report.warnings.push(warning);
        if(failed)reply.json.warnings.push('部分目录未能核实，暂停隔离和移除');
        else{
          outputs[0].reasons={changed:2};outputs[0].unknown=2;
          report.directoryCheck.unknown=2;
        }
      }
      row.directoryCheck={measured:1,protected:3,unknown:0,bytes:4096};
      // The review shortcut and full list must use the same scope, including nested resources.
      report.rows.find(i=>i.parent===row.id).decision='review';
      row.processCount=1;row.processes=[{pid:4321,fields:5,program:'node'}];row.risks.push('进程引用');
    }
    if(empty&&reply.json.directory){reply.json.directory.report=null;reply.json.directory.current=false;}
    if(queueState&&reply.json.directory)Object.assign(reply.json.status,queueState);
    if(unmatched&&reply.json.directory){
      const report=reply.json.directory.report;
      // The earlier policy edit leaves only the source workspace in scope.
      const sample=report.items.find(i=>i.rule==='copy'&&i.path.endsWith('/.dataset-build.sample'));
      sample.origin='';sample.changedDuringScan=true;
      report.totals.origins.unknown=1;
    }
    return route.fulfill(reply);
  });
  try{
    await page.goto('http://inspection.test/#temporary');
    await see('.dir-panel','目录体检');
    assert.deepEqual(await $('.tmp [role=tab] span').allTextContents(),['目录体检','项目复核','回收站']);
    assert.equal(await $('.tmp-inspect-metrics button').count(),4);
    assert.equal(await $('.tmp-cleanup-filters').isVisible(),false);
    await click('[data-tmp-range=issues]');
    await see('.tmp-inspection','源码区疑似临时副本');
    const outer=$('.tmp-inspection li').filter({hasText:'源码区疑似临时副本'}).first();
    await outer.locator('[data-dir-item]').first().click();await see('dialog','可能归属 alpha');await close();
    await click('[data-tmp-range=new]');await layout();
    await click('[data-tmp-range=baseline]');await layout();
    await click('[data-tmp-range=""]');
    await see('.dir-panel','源码区疑似临时副本');
    await layout();
    assert.equal(await $('.tmp .vertical-tab-list [aria-selected=true]').getAttribute('data-view-tab'),'report');
    const box=await $('.dir-panel').boundingBox();
    assert.ok(box.y<650,JSON.stringify(box));
    await click('.dir-panel [data-tmp=guide]');await see('dialog','如何清理临时资源');
    await see('dialog','手动清理托管目录');await layout();await close();
    const delivery=await page.evaluate(()=>{
      const record={kind:'artifact',job:'job1',origin:'job',project:'alpha',path:'/data/sample'};
      const item={owner:'job1',origin:record.path,project:'alpha',client:'demo',resource:'receipt',
        roles:['current'],path:'/data/runtime/alpha/releases/one',version:'one'};
      const invoke=(row=record,deliveries=[item],issue='')=>Object.fromEntries(tempDeliveryEvidence(row,{
        clients:[{id:'demo',project:'alpha',component:'backend',issue}],deliveries}));
      return [invoke()['版本状态'],invoke({...record,job:'another'}),invoke(record,[item,item]),
        invoke({...record,path:'/another'}),invoke({...record,origin:'event'}),
        invoke(record,[item],'unavailable')['版本状态'],invoke({...record,resource:'receipt',path:item.path})['移交位置']];
    });
    assert.deepEqual(delivery,['当前运行',{},{},{},{},'引用待核实，继续保留','/data/runtime/alpha/releases/one']);
    if(width<=720)assert.ok((await $('.tmp .vertical-tab-list').boundingBox()).height<80);
    if(width<=720){
      await click('#sync-nav-toggle');await $('#workspace-navigation').waitFor();await layout();
      await click('#sync-nav-toggle');await $('#workspace-navigation').waitFor({state:'hidden'});
      await $('#view-temporary-report').focus();await page.keyboard.press('ArrowRight');
      await $('#view-temporary-project-review[aria-selected=true]').waitFor();
      await page.keyboard.press('ArrowLeft');await $('#view-temporary-report[aria-selected=true]').waitFor();
    }
    await reload();assert.equal(posts.length,0);
    queueState={scanWait:3};await reload();
    assert.equal(await $('[data-tmp=scan]').isDisabled(),true);await see('[data-tmp=scan]','秒后可复查');
    await click('.tmp-occupancy-entry button');await see('[data-occupancy=check]','秒后可复查');
    assert.equal(await $('[data-occupancy=check]').isDisabled(),true);await close();queueState=null;
    await click('.tmp-occupancy-entry button');await see('dialog','旧记录没有进程明细');await close();
    occupancy='failed';await reload();await see('.tmp-occupancy-entry','28 / 37');
    await see('.tmp>.station-alert','只读补查未完成');
    await see('.tmp>.station-alert','已暂停隔离和移除');
    assert.equal(await $('.tmp .station-alert').filter({hasText:'部分目录扫描不完整'}).count(),0);
    queueState={scanWait:2};await reload();await click('.tmp-boundary-entry button');
    await see('dialog','未启用目录补查组件');await layout();
    await see('[data-boundary=check]','秒后可复查');
    assert.equal(await $('[data-boundary=check]').isDisabled(),true);
    await $('[data-boundary=check]:enabled').waitFor();
    assert.equal(await $('[data-boundary=check]').innerText(),'重新核验目录');
    assert.equal(await $('[data-tmp=scan]').innerText(),'立即体检');
    assert.deepEqual(posts,[]);queueState=null;
    await click('[data-boundary=protected]');await see('dialog','私有配置 2 处');await layout();
    await click('[data-boundary=item]');await see('dialog','已补查 1 处');
    await click('[data-boundary=back]');await see('.tmp-boundary','数据库 1 处');await close();
    await see('.station-alert','9 个进程的占用未核实');
    await click('.tmp-occupancy-entry button');await see('dialog','组件');
    await see('dialog','sshd · PID 500');await see('dialog','工作目录、运行程序、打开的文件');await layout();
    await click('[data-occupancy=next]');await see('dialog','PID 508');await layout();
    await click('[data-occupancy=held]');await see('dialog','PID 4321');
    await click('[data-occupancy=item]');await see('dialog','node · PID 4321（工作目录、打开的文件）');await layout();
    await click('[data-occupancy=back]');await see('dialog','进程占用核验');await close();
    await click('#view-temporary-report');await click('.tmp-occupancy-entry button');
    await click('[data-occupancy=check]');await see('[data-tmp-message]','等待只读体检完成');
    await click('.tmp-occupancy-entry button');assert.equal(await $('[data-occupancy=check]').isDisabled(),true);
    await close();assert.deepEqual(posts,['directory-scan']);posts.length=0;
    occupancy='ok';await request({rescan:true});await reload();
    await see('[data-tmp-message]','同账号进程均已核实');await see('.tmp-occupancy-entry','37 / 37');
    await click('#view-temporary-report');await click('.tmp-occupancy-entry button');await see('dialog','补查通过 9 个');
    await click('[data-occupancy=verified]');await see('dialog','有占用记录');await see('dialog','未匹配本次盘点的目录');
    await click('[data-occupancy=next]');await see('dialog','PID 4329');await layout();
    await click('[data-occupancy=unknown]');await see('dialog','已全部核实');await layout();await close();
    occupancy='changing';await reload();
    await see('.tmp>.station-alert','2 处目录在核验期间发生变化');
    await see('.tmp>.station-alert','请等任务稳定后重新核验');
    assert.equal(await $('.tmp .station-alert').filter({hasText:'部分目录扫描不完整'}).count(),0);
    await click('.tmp-boundary-entry button');await see('dialog','核验期间发生变化 2 处');await layout();await close();
    await open('changes');await $('#dir-period').selectOption({index:1});
    await see('.dir-panel','正在查看历史快照');
    assert.equal(await $('.tmp .station-alert').filter({hasText:'请等任务稳定'}).count(),0);
    await click('[data-dir-home]');await click('#view-temporary-report');
    await see('.tmp>.station-alert','2 处目录在核验期间发生变化');
    occupancy='ok';await reload();
    assert.equal(await $('.tmp .station-alert').filter({hasText:'请等任务稳定'}).count(),0);
    await click('.tmp-boundary-entry button');await see('dialog','与上次统计有变化');await layout();
    await click('[data-boundary=next]');await see('dialog','2 / 2');await click('[data-boundary=prev]');
    await click('[data-boundary=unknown]');await see('dialog','本次没有待核实');await close();
    const pendingReviews=Number((await $('.tmp-inspect-metrics [data-tmp-phase="review"]').innerText()).match(/\d+/)[0]);
    await click('.tmp-inspect-metrics [data-tmp-phase="review"]');
    {
      await see('.tmp-filter-toggle','待项目确认');assert.equal(await $('#tmp-filter').isVisible(),false);
      await layout();await click('.tmp-filter-toggle');
    }
    await see('.tmp-cleanup-filters','项目归属');await layout();
    assert.equal(await $('#tmp-filter [name=risk]').inputValue(),'review');
    await see('.ws-pager','共 '+pendingReviews+' 项');
    await click('#tmp-filter [data-tmp=clear]');
    const controls=await $('#tmp-filter').evaluate(node=>[...node.querySelectorAll('input,select,button')].map(el=>{
      const {y,height}=el.getBoundingClientRect();return [y,height];
    }));
    assert.ok(controls.every(v=>Math.abs(v[1]-controls[0][1])<1));
    if(width>=1100)for(const row of [controls.slice(0,4),controls.slice(4,8),controls.slice(8)])assert.ok(row.every(v=>Math.abs(v[0]-row[0][0])<1));
    await $('#tmp-filter [name=routing]').selectOption('suggested');
    if(width<=760){
      await click('.tmp-filter-toggle');await see('.tmp-filter-toggle','未应用的筛选');
      await click('.tmp-filter-toggle');assert.equal(await $('#tmp-filter [name=routing]').inputValue(),'suggested');
    }
    await click('#tmp-filter .primary');
    await open('changes');await open('tracking');await click('[data-tmp=range]');await click('dialog [data-boundary=open]');
    await click('[data-boundary=check]');await see('[data-tmp-message]','已申请重新核验目录');
    assert.deepEqual(posts,['directory-scan']);posts.length=0;await request({rescan:true});await reload();
    await see('[data-tmp-message]','目录核验已完成');
    await click('#view-temporary-report');assert.equal(await $('#tmp-filter [name=routing]').inputValue(),'suggested');
    await open('issues');
    const groupNav=await $('.ws-settings a').evaluateAll(links=>links.map(a=>a.getBoundingClientRect().top));
    assert.equal(groupNav.length,3);
    assert.ok(Math.max(...groupNav)-Math.min(...groupNav)<1,JSON.stringify({width,groupNav}));
    await click('[data-dir-rule=copy]');await click('[data-dir-item]');
    await see('dialog','可能归属 alpha');
    await see('dialog','内含 2 项');
    await see('dialog','PID 4321');
    await layout();await click('dialog [data-project-start]');
    await see('#tmp-project-open','目录体检提供的线索');
    assert.equal(await $('#tmp-project-open [name=project]').inputValue(),'');
    await layout();await close();
    assert.deepEqual(posts,['preview']);
    await click('[data-dir-back]');await click('[data-dir-rule=registry]');
    assert.equal(await $('[data-dir-item]').count(),20);
    await layout();
    if(width>=1100){
      const rects=await $('.dir-filter input,.dir-filter select,.dir-filter button').evaluateAll(xs=>xs.map(n=>{
        const b=n.getBoundingClientRect();return [b.top,b.bottom];
      }));
      for(const [a,b] of rects)assert.ok(Math.abs(a-rects[0][0])<1&&Math.abs(b-rects[0][1])<1,JSON.stringify(rects));
    }
    await click('[data-tmp-page="2"]');await see('.ws-pager','第 2');
    await $('#tmp-filter input').fill('browser-');
    await open('changes');await see('.dir-panel','本期与上期对比');await layout();
    await click('[data-dir-origin=arrivals]');await see('.dir-panel','job.browser-');
    await click('[data-dir-back]');await $('#dir-period').selectOption({index:1});
    await see('.dir-panel','正在查看历史快照');
    await see('.dir-panel','旧报告未记录明细');assert.equal(await $('.tmp-occupancy-entry').count(),0);
    assert.equal(await $('.tmp-boundary-entry').count(),0);
    await click('[data-dir-every]');await click('[data-dir-item]');
    assert.equal(await $('dialog [data-dir-except],dialog [data-project-start],dialog [data-tmp-detail]').count(),0);
    await close();await click('[data-dir-back]');await click('[data-dir-home]');
    await open('issues');
    assert.equal(await $('#tmp-filter input').inputValue(),'browser-');await see('.ws-pager','第 2');
    await $('#tmp-filter input').fill('no-match-exists');await click('#tmp-filter .primary');
    await see('.dir-panel','没有匹配的记录');await click('[data-dir-reset]');
    await click('[data-dir-back]');await click('[data-dir-rule=layout]');await click('[data-dir-item]');
    await click('[data-dir-except]');await layout();
    await $('#dir-exception [name=project]').fill('Example – long project name');
    await $('#dir-exception [name=owner]').fill('QA');
    await $('#dir-exception [name=reason]').fill('运行区只读演练，不更改文件');
    await click('#dir-exception .primary');await see('.tmp','已保存并申请重新体检');
    await see('.dir-panel','暂不提供基于旧报告的操作');
    await click('#view-temporary-report');await see('.dir-panel','等待重新体检');
    assert.equal(await $('[data-tmp-item],[data-project-start],[data-tmp-single]').count(),0);
    await open('issues');
    await click('[data-dir-item]');assert.equal(await $('dialog [data-dir-except]').count(),0);await close();
    await request({rescan:true});await reload();await click('[data-dir-back]');
    await click('[data-dir-status=exception]');await see('.dir-groups','old-layout');
    await open('standards');await layout();await click('[data-dir-revoke]');
    await click('#tmp-confirm .primary');await see('.tmp','已保存并申请重新体检');
    await request({rescan:true});await reload();
    await click('[data-dir-config]');
    for(const el of await $('#dir-settings [name=scopes]').all())await el.uncheck();
    await click('#dir-settings .primary');await see('.dir-error','至少选择');await layout();
    await $('#dir-settings [value=workspace]').check();
    await close();await open('changes');await open('records');await open('standards');
    await click('[data-dir-config]');assert.equal(await $('#dir-settings [name=scopes]:checked').count(),1);
    await click('#dir-settings .primary');await see('.tmp','已保存并申请重新体检');
    await request({rescan:true});await reload();await click('#view-temporary-report');
    await open('issues');await click('[data-dir-back]');await see('.dir-panel','源码区疑似临时副本');
    assert.equal(await $('[data-dir-rule=registry]').count(),0);
    fail=true;await reload();await see('.station-alert','体检记录暂不可读');await reload();
    empty=true;await reload();await see('.dir-panel','等待首次目录体检');
    queueState={started:1,phase:'waiting',reason:'等待构建、打包或备份完成'};
    await reload();await see('#directory-live','排队中 · 等待构建、打包或备份完成');
    assert.equal(await $('[data-tmp=scan]').isDisabled(),true);await layout();
    queueState={started:1,phase:'running'};await reload();await see('#directory-live','正在检查目录');
    queueState={inspectionRetry:Math.floor(Date.now()/1000)+900};await reload();await see('#directory-live','仅体检重试预计');
    queueState=null;empty=false;await reload();
    await click('[data-tmp=scan]');await see('.tmp','等待工作站调度');await request({rescan:true});await reload();
    unmatched=true;await reload();await open('changes');
    await click('[data-dir-origin=unknown]');await see('.dir-groups','盘点期间已变化');
    await click('[data-dir-item]');await see('dialog','路径消失不能确认已回收');
    assert.equal(await $('dialog [data-dir-except],dialog [data-project-start]').count(),0);
    await click('dialog [data-tmp-scope=directories]');await $('[data-trace-detail]').first().waitFor();
    assert.ok((await $('#tmp-filter input[name=q]').inputValue()).endsWith('/.dataset-build.sample'));
    assert.equal(await $('.tmp-traces li strong').first().innerText(),'.dataset-build.sample');
    await layout();unmatched=false;await open('issues');
    await request({readOnly:true});await reload();
    assert.equal(await $('[data-tmp=scan]').count(),0);
    await click('.tmp-occupancy-entry button');await see('dialog','只读权限');
    assert.equal(await $('[data-occupancy=check]').count(),0);await close();
    await click('.tmp-boundary-entry button');await see('dialog','只读权限');assert.equal(await $('[data-boundary=check]').count(),0);await close();
    await click('[data-dir-rule=copy]');await click('[data-dir-item]');
    assert.equal(await $('dialog [data-dir-except],dialog [data-project-start]').count(),0);
    await close();await open('standards');assert.equal(await $('[data-dir-config]').count(),0);
    await page.reload();await see('.dir-panel','规范与范围');await layout();
    assert.deepEqual(posts,['preview','directory-except','directory-revoke','directory-policy','directory-scan']);
    assert.deepEqual(errors,[]);
    console.log('Directory report browser and Flask OK',width);
  }catch(e){
    console.error(width,errors,posts,(await $('.tmp').innerText()).slice(0,700));
    throw e;
  }finally{
    await page.close();child.stdin.end();const [code]=await done;assert.equal(code,0);
  }
}

(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true,args:['--no-proxy-server','--disable-dev-shm-usage']});
  try{for(const width of [1440,390,320])await exercise(browser,width);}
  finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
