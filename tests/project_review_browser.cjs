// A real Flask test client, actual static files and isolated CLI. No HTTP server, network or live credentials.
'use strict';
const {chromium}=require('playwright-core');
const {spawn}=require('node:child_process');
const {createInterface}=require('node:readline');
const {once}=require('node:events');
const assert=require('node:assert/strict');
const base='services/admin/static/';
const fallback={csrf:'test',revision:'0000000000000',engine:{Version:'none'},jobs:[],events:[],instances:[],
  services:[],sites:[],certificates:[],notifications:[],projects:[]};

async function exercise(browser,width){
  const child=spawn(process.env.PYTHON||'python3',['-B','tests/project_review_fixture.py'],{stdio:['pipe','pipe','inherit']});
  const done=once(child,'exit');
  const queue=[];
  createInterface({input:child.stdout}).on('line',line=>queue.shift()?.(JSON.parse(line)));
  function request(msg){
    return new Promise(resolve=>{queue.push(resolve);child.stdin.write(JSON.stringify(msg)+'\n');});
  }
  const page=await browser.newPage({viewport:{width,height:865},serviceWorkers:'block'});
  page.setDefaultTimeout(10000);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const $=s=>page.locator(s),click=s=>$(s).first().click();
  const see=async(s,part)=>$(s).filter({hasText:part}).first().waitFor();
  const close=async()=>{await page.keyboard.press('Escape');await $('#tmp-dialog[open]').waitFor({state:'hidden'});};
  const layout=async()=>{
    const result=await page.evaluate(()=>[document.documentElement,...document.querySelectorAll('dialog[open],.tmp-decision,.tmp-review-list')]
      .map(n=>[n.tagName,n.scrollWidth,n.clientWidth]).filter(a=>a[1]>a[2]+1));
    assert.deepEqual(result,[]);
  };
  await page.route('**/*',async route=>{
    const r=route.request(),url=new URL(r.url()),path=url.pathname;
    if(path==='/')return route.fulfill({path:base+'index.html'});
    if(path.startsWith('/assets/'))return route.fulfill({path:base+path.slice(8)});
    if(path.startsWith('/api/resources/temporary')){
      const reply=await request({path:path+url.search,...(r.method()==='POST'?{body:r.postDataJSON()}:{})});
      if(reply.status!==200)errors.push(JSON.stringify(reply));
      return route.fulfill(reply);
    }
    return route.fulfill({json:fallback});
  });
  const tools=async(command,phase)=>{
    const response=await request({tool:command});assert.equal(response.json.phase,phase);
    await click('[data-tmp="reload"]');
    await $('[data-tmp="reload"]:enabled').waitFor();
  };
  const start=async(selector)=>{
    await click(selector);
    await $('#tmp-project-open').waitFor();await layout();
    assert.equal(await $('#tmp-project-open [name=project]').inputValue(),'');
    await $('#tmp-project-open [name=project]').selectOption('beta');
    await see('#tmp-project-access','暂无复核凭据');
    await click('#tmp-project-open [name=confirmed]');
    await $('#tmp-project-open [name=project]').selectOption('alpha');
    await see('#tmp-project-access','Codex');
    assert.equal(await $('#tmp-project-open [name=confirmed]').isChecked(),false);
    await $('#tmp-project-open [name=owner]').fill('QA');
    await click('#tmp-project-open [name=confirmed]');
    await click('#tmp-project-open .primary');
    await $('#view-temporary-project-review[aria-selected=true]').waitFor();
    await see('.tmp-review-list','待领取');await layout();
    assert.equal(await $('[data-project-case]').count(),1);
  };
  try{
    await page.goto('http://review.test/#temporary/project-review');
    await see('.tmp-review-list','暂无复核单');await layout();
    await click('[data-project-help]');await layout();await close();
    await click('#view-temporary-cleanup');
    if(width<=760)await click('.tmp-filter-toggle');
    await $('#tmp-filter input').fill('job.review-sample');
    await click('#tmp-filter .primary');
    await click('#tmp-all');
    assert.equal(await $('[data-tmp-item]:checked').count(),2);
    await start('[data-project-start=batch]');
    await click('[data-project-case]');await layout();
    await click('#tmp-dialog details summary');
    assert.match(await $('.tmp-checklist').inputValue(),/范围内共 2 项/);
    await click('[data-project-op=relay]');
    await $('[name=executor]').selectOption('agy');
    await $('#tmp-project-relay [name=verdict]').selectOption('partial');
    await click('#tmp-project-children .tmp-check');
    for(const name of ['purpose','code','usage','recovery'])await $('#tmp-project-relay [name='+name+']').fill('已由项目维护者核查');
    await layout();await click('#tmp-project-relay .primary');
    await see('.tmp-review-list','人工转录');await click('[data-project-case]');
    await see('#tmp-dialog','父目录和其他内容继续保留');
    assert.equal(await $('[data-project-allow]').count(),0);
    await click('[data-project-op=reopen]');await click('#tmp-confirm .primary');
    await see('.tmp-review-list','待领取');
    await tools('claim','claimed');await see('.tmp-review-list','复核中');await see('.tmp-review-list','Codex');
    await tools('partial','partial');await see('.tmp-review-list','核验未通过');
    await click('[data-project-case]');await see('#tmp-dialog','专项流程');await layout();
    assert.equal(await $('[data-project-allow]').count(),0);await close();
    await click('#view-temporary-cleanup');
    assert.equal(await $('#tmp-filter input').inputValue(),'job.review-sample');
    await see('.tmp-list','随上层复核');await layout();
    await click('[data-tmp=clear]');await $('#tmp-filter input').fill('job.demo');await click('#tmp-filter .primary');
    await start('.tmp-list [data-project-start]');
    await tools('claim','claimed');await tools('all','all');
    await see('.tmp-review-list','待单独授权');
    await click('[data-project-case]');await click('[data-project-allow]');await layout();await close();
    await click('[data-project-case]');await click('[data-project-allow]');await click('#tmp-confirm .primary');
    await see('.tmp-review-list','限单项复查');
    await tools('complete','done');await see('.tmp-review-list','回执已核实');
    await click('[data-project-case]');await see('#tmp-dialog','fixture-verified');await layout();await close();
    await page.reload();await see('.tmp-review-list','回执已核实');
    await click('[data-project-filter=blocked]');assert.equal(await $('[data-project-case]').count(),1);
    await click('#view-temporary-reviews');await click('#view-temporary-project-review');
    assert.equal(await $('#tmp-filter [name=risk]').inputValue(),'blocked');
    await request({readOnly:true});await click('[data-tmp=reload]');await see('.tmp','只读权限');
    await click('[data-project-case]');assert.equal(await $('[data-project-op]').count(),0);
    await close();await click('#view-temporary-cleanup');assert.equal(await $('[data-project-start]').count(),0);
    await layout();assert.deepEqual(errors,[]);
    console.log('Project review through browser, API and CLI passed',width);
  }catch(e){
    console.error(width,errors,await $('.tmp [role=alert],dialog[open],.tmp-review-list').allTextContents());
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
