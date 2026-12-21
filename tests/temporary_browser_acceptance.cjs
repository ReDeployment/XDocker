// Intercept all requests. No listening sockets, external services or live data.
'use strict';
const {chromium}=require('playwright-core'), assert=require('node:assert/strict');
const base='services/admin/static/';
const rows=Array.from({length:47},(_,i)=>({
  id:'item-'+i, path:'/data/runtime/example/job.'+i+'-a-long-name-for-a-very-narrow-screen',
  project:'app',name:'示例项目',group:'a',workspace:'DemoWorkspace',size:100000-i,
  modified:1720000000,risks:['核实任务'],status:'review',kind:i===46?'tree':'job'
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
  const errors=[];let failed=true,previewed=0;
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(6000);
  const $=s=>page.locator(s),click=s=>$(s).first().click();
  const layout=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.route('**/*',route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==='/')return route.fulfill({path:base+'index.html'});
    if(path.startsWith('/assets/'))return route.fulfill({path:base+path.slice(8)});
    if(path==='/api/resources/temporary'){
      if(failed){failed=false;return route.fulfill({status:503,json:{error:'读取失败'}})}
      if(route.request().method()==='POST'){
        const body=route.request().postDataJSON();
        assert.equal(body.action,'preview');assert.equal(body.ids.length,21);previewed++;
        return route.fulfill({json:{size:123456,items:rows.filter(r=>body.ids.includes(r.id))}});
      }
      return route.fulfill({json:{enabled:true,writable:false,leases,coverage,status:{},report:{at:1720000000,revision:'test',rows}}});
    }
    return route.fulfill({json:fallback});
  });
  await page.goto('http://inventory.test/#temporary/overview');
  await $('.tmp [role=alert]').waitFor();
  await click('[data-tmp=reload]');await $('[data-tmp-group]').waitFor();
  assert.equal(await $('[data-tmp=scan]').count(),0);await layout();
  await click('[data-tmp-group]');await $('#tmp-filter').waitFor();
  assert.equal(await $('[data-tmp-item]').count(),20);await layout();
  await click('#tmp-all');await click('[data-tmp-page="2"]');
  await click('[data-tmp-item="item-20"]');
  await click('#view-temporary-leases');await layout();
  assert.equal(await $('[data-tmp-lease]').count(),20);
  await click('[data-tmp-page="2"]');await click('[data-tmp-lease]');
  assert.match(await $('#tmp-dialog').innerText(),/续租中断/);
  await layout();await page.keyboard.press('Escape');
  await $('#tmp-filter input').fill('agy');await click('#tmp-filter .primary');
  assert.equal(await $('[data-tmp-lease]').count(),1);
  await click('#view-temporary-overview');await click('#view-temporary-leases');
  assert.equal(await $('#tmp-filter input').inputValue(),'agy');
  await click('#view-temporary-trees');await click('#view-temporary-jobs');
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
  assert.ok(await $('[data-tmp=preview]').isDisabled());
  await click('#view-temporary-coverage');await layout();
  assert.match(await $('.tmp-strip').innerText(),/未见登记 46/);
  await $('#tmp-filter select[name=risk]').selectOption('missing');await click('#tmp-filter .primary');
  assert.equal(await $('[data-tmp-job]').count(),0);await click('[data-tmp-page="2"]');
  await click('[data-tmp=clear]');await $('#tmp-filter input').fill('agy');await click('#tmp-filter .primary');
  await click('[data-tmp-job]');assert.equal(await $('#tmp-filter input').inputValue(),'task-0');
  assert.equal(await $('[data-tmp-lease]').count(),1);
  await click('#view-temporary-coverage');assert.equal(await $('#tmp-filter input').inputValue(),'agy');
  await click('#view-temporary-policy');await layout();await click('#view-temporary-records');
  await page.reload();await $('#view-temporary-records[aria-selected=true]').waitFor();
  assert.equal(previewed,1);assert.deepEqual(errors,[]);console.log('Temporary resources OK',width);await page.close();
 }
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
