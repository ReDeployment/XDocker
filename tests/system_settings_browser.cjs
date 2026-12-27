// Real Admin shell with intercepted requests. No listening ports or real updates.
'use strict';
const {chromium}=require('playwright-core');
const assert=require('node:assert/strict');
const base='services/admin/static/';
const fallback={csrf:'test',revision:'0'.repeat(40),engine:{Version:'none'},jobs:[],events:[],instances:[],services:[],sites:[],certificates:[],notifications:[],projects:[]};
const routeRoot='http://xdocker.test/';
(async()=>{
  const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true,args:['--no-proxy-server','--disable-dev-shm-usage']});
  try{
    for(const width of [1440,390,320]){
      const page=await browser.newPage({viewport:{width,height:850},serviceWorkers:'block'});
      page.setDefaultTimeout(6000);
      const errors=[];
      page.on('pageerror',e=>errors.push(e.message));
      const click=s=>page.locator(s).first().click();
      const wait=s=>page.locator(s).first().waitFor({state:'visible'});
      let fail=true,apply=0,checked=0,slow=true,missing=false;
      const env={enabled:true,writable:true,spec:{root:'/home/apple',paths:{}},revision:1,history:[],mounts:[],
        storage:{platform:'WSL2',areas:{root:{mount:'/',filesystem:'ext4',status:'可读写'},build:{mount:'/',filesystem:'ext4',status:'未创建或未挂载'}}},
        paths:{workspace:'/home/apple/workspace',build:'/home/apple/runtime/home-build-1000'},exists:{workspace:true},allowed:['/home/apple','/srv/xdocker']};
      const update={online:true,writable:true,source:'local',nextCheck:0,phase:'idle',current:'a'.repeat(40),policy:{mode:'notify',pin:'',channel:'stable',revision:0,start:2,end:4},status:{installable:true,installed:{sha:'a'.repeat(40),channel:'beta',sequence:2}},pending:''};
      await page.route('**/*',async route=>{
        const req=route.request(),path=new URL(req.url()).pathname;
        if(path==='/')return route.fulfill({path:base+'index.html'});
        if(path==='/assets/system_settings.js'){
          if(missing)return route.abort();
          if(slow)await new Promise(done=>setTimeout(done,650));
        }
        if(path.startsWith('/assets/'))return route.fulfill({path:base+path.slice(8)});
        const body=req.method()==='POST'?req.postDataJSON():{};
        if(path==='/api/resources/environment'){
          if(fail){fail=false;return route.fulfill({status:503,json:{error:'fixture'}});}
          if(body.action==='preview')return route.fulfill({json:{changes:[{key:'workspace',before:env.paths.workspace,after:'/srv/xdocker/workspace'}],blocked:[],message:'保留旧文件',proof:'preview'}});
          if(body.action==='apply'){
            assert.equal(body.proof,'preview');apply++;
            env.history.push({spec:env.spec,revision:1,at:1234567});env.spec=body.spec;env.revision++;env.paths.workspace='/srv/xdocker/workspace';
          }
          return route.fulfill({json:env});
        }
        if(path==='/api/resources/system-updates'){
          if(body.action==='policy')update.policy=body.values;
          if(body.action==='check'){
            checked++;update.status.checked=Math.floor(Date.now()/1000);update.nextCheck=update.status.checked+21600;
            update.status.candidate={sha:'b'.repeat(40),channel:'beta',sequence:3,summary:'工作环境支持磁盘体检 <preview>'};
          }
          if(body.action==='download'){assert.equal(body.target,update.status.candidate.sha);update.status.ready=body.target;}
          if(body.action==='install'){
            assert.equal(body.target,update.status.ready);
            update.status.previous=update.current;
            update.current=body.target;update.status.installed=update.status.candidate;
            update.status.candidate=null;update.status.ready=null;
          }
          if(body.action==='rollback'){
            assert.equal(body.target,update.status.previous);
            update.status.previous=update.current;update.current=body.target;update.status.installed=null;
          }
          return route.fulfill({json:update});
        }
        return route.fulfill({json:fallback});
      });
      async function layout(){
        const m=await page.evaluate(()=>{
          const top=document.querySelector('.workspace header').getBoundingClientRect().bottom;
          const start=document.querySelector('.system-settings').getBoundingClientRect().top;
          const p=document.querySelector('.system-settings .panel').getBoundingClientRect();
          return {width:innerWidth,scroll:document.documentElement.scrollWidth,gap:Math.round(start-top),first:Math.round(p.top)};
        });
        console.log(m);assert.equal(m.width,m.scroll);assert(m.first<500&&m.gap<48);
      }
      async function navigate(key){
        const toggle=page.locator('#sync-nav-toggle');
        if(await toggle.isVisible()&&await toggle.getAttribute('aria-expanded')==='false')await toggle.click();
        const link=page.locator('.sidebar [data-tab="'+key+'"]');
        if(!await link.isVisible())await link.evaluate(b=>b.closest('details').open=true);
        await link.click();
      }
      await page.goto(routeRoot+'#updates/policy');
      for(let pass=0;pass<2;pass++){
        if(pass)await page.reload();
        await wait('[data-system-action=policy]');
        await wait('#system-version');
        assert.equal(await page.locator('#notice-box').isVisible(),false);
        assert.match(await page.locator('#system-version').innerText(),/Beta 2/);
        await layout();
      }
      slow=false;
      if(width===1440){
        missing=true;
        await page.reload();await wait('#reload-settings');
        missing=false;
        await click('#reload-settings');await wait('[data-system-action=policy]');
      }
      await page.goto(routeRoot+'?start=workspace#environment');
      await click('[data-system-action=retry]');await wait('[data-system-action=edit]');
      await layout();
      await click('[data-system-action=edit]');
      await page.selectOption('[data-sys-root]',{label:'/srv/xdocker'});
      await page.fill('[data-sys-path=workspace]','workspace');
      await click('#view-environment-storage');await layout();
      assert.match(await page.locator('#content').innerText(),/WSL2[\s\S]*ext4[\s\S]*未创建或未挂载/);
      await click('[data-system-action=retry]');await wait('[data-system-action=retry]:enabled');
      await click('#view-environment-history');await click('#view-environment-edit');
      assert.equal(await page.inputValue('[data-sys-path=workspace]'),'workspace');
      await click('[data-system-action=preview]');await click('[data-system-action=apply]').catch(async e=>{console.error(await page.locator('#content').innerText(),errors);throw e;});
      await wait('[data-system-action=edit]');assert.equal(apply,1);
      await click('#view-environment-history');await click('[data-system-action=restore-0]');
      assert.equal(await page.inputValue('[data-sys-root]'),'/home/apple');
      await wait('#system-version');
      assert.equal(await page.locator('#system-version.has-update').count(),0);
      await click('#system-version');await wait('[data-system-action=check]');await layout();
      assert.match(await page.locator('.panel-head').innerText(),/Beta 2/);
      assert(await page.locator('.panel-head [data-system-action=check]').isVisible());
      assert.match(await page.locator('#content').innerText(),/最新可用版本[\s\S]*尚未检查[\s\S]*本地签名包[\s\S]*上次检查[\s\S]*下次自动检查/);
      await click('[data-system-action=check]');await wait('[data-system-action=check]:enabled');assert.equal(checked,1);
      await wait('[data-system-action=download]');
      assert.match(await page.locator('#content').innerText(),/工作环境支持磁盘体检 <preview>/);
      assert.equal(await page.locator('#content preview').count(),0);
      assert.match(await page.locator('#system-version').innerText(),/有新版本 Beta 3/);
      assert.equal(await page.locator('[data-tab=updates].has-update').count(),1);
      await page.goto(routeRoot+'?discovery=1#environment');
      await wait('#system-version.has-update');await wait('[data-system-action=edit]');await layout();
      assert.equal(checked,1);
      await click('#system-version');await wait('[data-system-action=download]');
      assert.match(await page.locator('#content').innerText(),/最新可用版本[\s\S]*Beta 3/);
      assert.doesNotMatch(await page.locator('#content').innerText(),/等待更新器下一次检查/);
      for(const [phase,title] of [['queued','等待更新器'],['download','正在下载'],['switching','正在切换'],['verifying','正在核对']]){
        update.phase=phase;update.pending='download';update.status.busy=phase!=='queued';
        await page.evaluate(()=>systemRequest('updates'));
        assert.match(await page.locator('.sys-progress').innerText(),new RegExp(title));
        assert(await page.locator('[data-system-action=check]').isDisabled());
        await layout();
      }
      update.pending='';update.status.busy=false;update.phase='available';
      await page.evaluate(()=>systemRequest('updates'));
      assert.equal(await page.locator('.sys-progress').count(),0);
      await click('[data-system-action=download]');
      await wait('[data-system-action=install]');
      page.once('dialog',dialog=>dialog.dismiss());
      await click('[data-system-action=install]');assert.equal(update.current,'a'.repeat(40));
      page.once('dialog',dialog=>dialog.accept());
      await click('[data-system-action=install]');await wait('[data-system-action=reload]');
      assert.equal(update.current,'b'.repeat(40));
      assert.match(await page.locator('#system-version').innerText(),/Beta 3/);
      assert.equal(await page.locator('#system-version.has-update').count(),0);
      await click('[data-system-action=reload]');await wait('[data-system-action=rollback]');
      page.once('dialog',dialog=>dialog.accept());
      await click('[data-system-action=rollback]');await wait('[data-system-action=reload]');
      assert.equal(update.current,'a'.repeat(40));
      await click('[data-system-action=reload]');await wait('[data-system-action=check]');
      await click('#view-updates-policy');
      await page.selectOption('[data-sys-setting=mode]','auto');
      const rects=await page.locator('.sys-fields input,.sys-fields select').evaluateAll(nodes=>nodes.map(n=>{const r=n.getBoundingClientRect();return [r.top,r.bottom,r.height];}));
      assert.equal(new Set(rects.map(r=>r[2])).size,1);
      if(width>760){assert.deepEqual(rects[0],rects[1]);assert.deepEqual(rects[2],rects[3]);}
      await page.fill('[data-sys-setting=start]','23');
      await page.evaluate(()=>refresh(true));
      assert.equal(await page.locator('[data-sys-setting=start]').evaluate(n=>n===document.activeElement),true);
      await click('#view-updates-history');await click('#view-updates-policy');
      assert.equal(await page.inputValue('[data-sys-setting=start]'),'23');
      page.once('dialog',dialog=>dialog.accept());
      await click('[data-system-action=policy]');await wait('[data-system-action=check]');
      assert.equal(update.policy.start,23);
      assert.deepEqual(errors,[]);await page.close();
    }
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1});
