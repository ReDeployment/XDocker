// Same Flask fixtures as workstation_browser_acceptance. No actual login, services or model calls.
const assert=require('node:assert/strict');
module.exports=async function(browser,get,fallback){
  const src='/data/workspace/Test/Court',base='services/admin/static/',errors=[];
  for(const width of [1440,390,320]){
    const page=await browser.newPage({viewport:{width,height:800}});
    page.setDefaultTimeout(5500);
    page.on('pageerror',e=>{console.warn(e);errors.push(e.message)});
    let failOnce=width===320,groupsPending=true,earlySessions=0;
    let state='interactive',single=true,starts=0,keys='',rechecks=0;
    await page.route('**/*',async route=>{
      const req=route.request(),u=new URL(req.url()),path=u.pathname;
      if(path==='/')return route.fulfill({path:base+'index.html'});
      // A fast session can finish before the last deferred project script arrives.
      if(path==='/assets/project_groups.js'){
        if(failOnce){failOnce=false;groupsPending=false;return route.abort()}
        if(width!==320)await new Promise(resolve=>setTimeout(resolve,800));
        groupsPending=false;
      }
      if(path==='/api/session'&&groupsPending)earlySessions++;
      if(path.startsWith('/assets/'))return route.fulfill({path:base+path.slice(8)});
      if(path.startsWith('/api/terminal/')){
        const asset={'xterm.js':'xterm/lib/xterm.js','fit.js':'addon-fit/lib/addon-fit.js','xterm.css':'xterm/css/xterm.css'}[path.slice(14)];
        return route.fulfill({path:process.env.NODE_PATH+'/@xterm/'+asset});
      }
      if(path==='/api/service-hub'){
        const [status,json]=await get(path+u.search);
        json.operations_enabled=true;json.project_terminal=true;
        Object.assign(json.project_groups.find(p=>p.id==='court'),{delivery:'source',directory:src,enabled:true});
        if(json.identity)json.identity.org.members.court='team';
        if(json.assessment)json.assessment.paths.court={state:'valid',source:src,path:src,zone:'workspace'};
        return route.fulfill({status,json});
      }
      if(path.endsWith('/health'))rechecks++;
      return route.fulfill({json:fallback});
    });
    await page.routeWebSocket('**/api/terminal/socket',ws=>{
      assert.equal(ws.url(),(protocol==='https:'?'wss:':'ws:')+'//xdocker.home.test/api/terminal/socket');
      ws.onMessage(raw=>{
        if(typeof raw!=='string'){keys+=raw.toString();return}
        const data=JSON.parse(raw);
        if(!data.action)return;
        assert.equal(data.csrf,'test');assert.equal(data.source,src);assert.equal(data.id,'court');
        const executors=single?['codex']:['codex','claude'];
        assert.ok(executors.includes(data.executor));
        assert.equal(data.prompt,undefined);
        if(data.action==='status'){
          ws.send(JSON.stringify({state:data.executor==='claude'?'interactive':state,executors}));return;
        }
        if(data.action==='open'){
          if(data.executor==='codex'){starts++;state='start';}
        }else{
          assert.equal(data.action,'resume');assert.equal(data.executor,'codex');
        }
        ws.send(JSON.stringify({state:'connected'}));
        ws.send(Buffer.from('\x1b[?2004hfixture'));
      });
    });
    const suffix='#projects/detail/court/source',panel=page.locator('#project-terminal[open]');
    const protocol=width===390?'https:':'http:';
    const address=protocol+'//xdocker.home.test/'+suffix;
    await page.goto(address);
    if(width===320){
      await page.getByRole('button',{name:'重新加载页面'}).click();
      await page.waitForLoadState('domcontentloaded');
    }
    assert.equal(groupsPending,false);
    assert.doesNotMatch(await page.locator('#notice').textContent(),/is not defined/);
    assert.equal(earlySessions,0);
    await page.locator('[data-pc-terminal]').first().waitFor({timeout:3500});
    const click=sel=>page.locator(sel).first().click();
    await click('[data-pc-terminal]');
    assert.equal(page.url(),address);
    assert.equal(browser.contexts().flatMap(c=>c.pages()).length,1);
    const draft=panel.locator('#pt-draft');
    await panel.locator('.xterm').waitFor();await panel.locator('[data-edit]').waitFor();
    assert.equal(starts,1);assert.equal(await draft.isVisible(),false);
    assert.equal(await panel.getByText('登录 Codex',{exact:true}).count(),0);
    const dims=await panel.evaluate(el=>[el.clientWidth,el.scrollWidth,el.querySelector('.pt-screen').getBoundingClientRect().top-el.querySelector('header').getBoundingClientRect().bottom,el.querySelector('footer').getBoundingClientRect().bottom]);
    console.log(width,'drawer width, scroll width, notice height, footer bottom',dims);
    assert.equal(dims[0],dims[1]);assert.ok(dims[3]<=801);
    await page.keyboard.type('abc');await page.waitForTimeout(150);
    assert.ok(keys.includes('abc'));assert.ok(!keys.includes(src));
    await click('[data-edit]');assert.ok((await draft.inputValue()).includes(src));
    await draft.fill('edited');await click('[data-edit]');
    await click('[data-close]');await click('[data-pc-terminal]');
    await panel.locator('[data-edit]').waitFor();await click('[data-edit]');
    assert.equal(await draft.inputValue(),'edited');assert.equal(starts,1);
    assert.ok(!keys.includes('edited'));
    await page.waitForTimeout(150);await click('[data-paste]');await page.waitForTimeout(150);
    assert.ok(keys.includes('\x1b[200~edited\x1b[201~'));assert.ok(!keys.includes('\r'));
    assert.equal(await draft.isVisible(),false);
    if(width>650){await click('[data-full]');assert.equal((await panel.boundingBox()).width,width)}
    await click('[data-close]');single=false;state='busy';
    await click('[data-pc-terminal]');await panel.getByText('重新连接',{exact:true}).waitFor();
    state='interactive';await click('[data-go]');await panel.getByText('打开 Codex',{exact:true}).waitFor();
    const choice=panel.getByRole('combobox',{name:'执行器'});
    assert.deepEqual(await choice.evaluate(select=>Array.from(select.options,o=>[o.value,o.disabled])),
      [['codex',false],['claude',false],['gemini',true],['opencode',true]]);
    await choice.selectOption('claude');
    await panel.getByText('打开 Claude Code',{exact:true}).click();
    await panel.locator('[data-edit]').waitFor();
    assert.equal(starts,1);
    await click('[data-close]');await click('[data-pc-terminal]');
    await panel.getByText('打开 Claude Code',{exact:true}).waitFor();
    await choice.selectOption('codex');
    await panel.getByText('打开 Codex',{exact:true}).click();
    await panel.locator('[data-edit]').waitFor();
    assert.equal(starts,2);
    await click('[data-close]');await click('[data-pc-terminal]');
    await panel.getByText('恢复会话',{exact:true}).click();await panel.locator('[data-edit]').waitFor();
    assert.equal(starts,2);
    await click('[data-recheck]');await panel.waitFor({state:'detached'});await page.waitForTimeout(200);
    assert.equal(rechecks,1);assert.equal(page.url(),address);await page.close();
  }
  assert.deepEqual(errors,[]);
};
