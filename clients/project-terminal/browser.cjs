// Same Flask fixtures as workstation_browser_acceptance. No actual login, services or model calls.
const assert=require('node:assert/strict');
module.exports=async function(browser,get,fallback){
  const src='/data/workspace/Test/Court',base='services/admin/static/',errors=[];
  for(const width of [1440,390,320]){
    const page=await browser.newPage({viewport:{width,height:800}});
    page.setDefaultTimeout(5500);
    page.on('pageerror',e=>{console.warn(e);errors.push(e.message)});
    let failOnce=width===320,groupsPending=true,earlySessions=0;
    let stationLabel='Mac 本机',stationKey='mac',masterState='',macConsole,macResume=false,hold=false,legacyScreen=false,resumeRows=0;
    let requestedTools,holdMaster=false,masterRequests=0,offlineChecks=0;
    let masterExecutors=['codex','claude','gemini'],requested='',opened='';
    let state='interactive',macOnline=false,starts=0,keys='',rechecks=0,denied=true;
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
        if(data.session==='master'){
          assert.ok(masterExecutors.includes(requested));
          masterRequests++;requestedTools=data.tools;
          opened=requested;macConsole=ws;
          assert.equal(data.action,requested!=='codex'||masterState==='interactive'?'open':'resume');
          ws.send(JSON.stringify({state:'approval',seconds:120}));
          if(holdMaster)return;
          ws.send(JSON.stringify({state:'connected'}));
          ws.send(Buffer.from('\x1b[?2004h'+(requestedTools==='full'?'OpenAI Codex\r\n› Ask Codex to do anything\r\n? for shortcuts':'› ')));
          masterState='start';return;
        }
        if(data.session){
          assert.equal(data.session,legacyScreen&&!macResume?'screen':'tmux');
          ws.send(JSON.stringify({state:'approval',seconds:45}));macConsole=ws;
          if(!hold){
            ws.send(JSON.stringify({state:'history',text:'彩色会话首行\n\x1b[6n\n历史末行'}));
            ws.send(JSON.stringify({state:'connected'}));
            ws.send(Buffer.from('\x1b[?1049h› old prompt\r\n› 1. Sign in\r\x1b[2C'));
          }
          return;
        }
        if(!data.action)return;
        assert.equal(data.csrf,'test');assert.equal(data.source,src);assert.equal(data.id,'court');
        assert.equal(data.prompt,undefined);assert.equal(data.directory,undefined);
        if(data.action==='locations'){
          ws.send(JSON.stringify({state:'locations',stations:{local:'工作站',[stationKey]:stationLabel},defaultStation:'local'}));return;
        }
        if(data.station===stationKey){
          if(offlineChecks&&data.action==='status'){
            offlineChecks--;ws.send(JSON.stringify({state:'offline'}));return;
          }
          if(!macOnline){ws.send(JSON.stringify({state:'offline'}));return;}
          if(data.action==='status'){
            ws.send(JSON.stringify({state:macResume?'start':'interactive',legacyScreen,master:masterState?{toolChoice:true,executors:masterExecutors,state:data.executor==='codex'?masterState:'interactive',directory:'/Users/test/XDocker'}:undefined,executors:['codex','shell'],directory:'/Users/test/Court',entry:'remote.sh'}));return;
          }
          if(data.action==='resume'){
            requested=data.executor;resumeRows=data.rows;
            assert.ok(legacyScreen||macResume);
            ws.send(JSON.stringify({state:'select-session'}));return;
          }
          assert.equal(data.action,macResume?'resume':'open');
          ws.send(JSON.stringify({state:'approval',seconds:45}));
          if(hold){macConsole=ws;return;}
          if(denied){denied=false;ws.send(JSON.stringify({state:'declined'}));return}
          macConsole=ws;
          ws.send(JSON.stringify({state:'connected'}));
          ws.send(Buffer.from('\x1b[?1049h› old prompt\r\n› 1. Sign in\r\x1b[2C'));return;
        }
        assert.equal(data.station,'local');
        const executors=['codex','claude','shell'];
        assert.ok(executors.includes(data.executor));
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
    // The console no longer loads the terminal. Exercise the retained component in isolation.
    async function mountTerminal(){
      await page.locator('#pc-directory').waitFor();
      assert.equal(await page.locator('[data-pc-terminal],script[src*="project_terminal"]').count(),0);
      await page.addStyleTag({url:'/assets/project_terminal.css'});
      await page.addScriptTag({url:'/assets/project_terminal.js'});
      await page.evaluate(()=>{
        const button=document.createElement('button');
        button.dataset.pcTerminal='court';
        button.textContent='Terminal fixture';
        // Keep the fixture outside re-rendered project content and clear of the sidebar.
        button.style.cssText='position:fixed;right:12px;bottom:12px;z-index:1000';
        button.onclick=()=>openProjectTerminal('court',button);
        document.body.prepend(button);
      });
    }
    await mountTerminal();
    const click=sel=>page.locator(sel).first().click();
    await click('[data-pc-terminal]');
    assert.equal(page.url(),address);
    assert.equal(browser.contexts().flatMap(c=>c.pages()).length,1);
    const draft=panel.locator('#pt-draft');
    const place=panel.getByRole('combobox',{name:'运行位置'});
    const choice=panel.getByRole('combobox',{name:'执行器'});
    async function checkFit(){
      await page.waitForFunction(()=>{
        const rect=s=>document.querySelector('#project-terminal '+s).getBoundingClientRect();
        const host=rect('.pt-host'),grid=rect('.xterm-screen'),last=rect('.xterm-rows > :last-child');
        return grid.height>0&&grid.right<=host.right+1&&last.height>0&&last.bottom<=host.bottom+1&&
          grid.bottom<=host.bottom+1&&host.bottom<=rect('footer').top&&rect('footer').bottom<=innerHeight+1;
      });
    }
    await panel.getByText('打开 Codex',{exact:true}).click();
    await panel.locator('.xterm').waitFor();await panel.locator('[data-edit]').waitFor();
    assert.equal(starts,1);assert.equal(await draft.isVisible(),false);
    assert.equal(await panel.getByText('登录 Codex',{exact:true}).count(),0);
    const dims=await panel.evaluate(el=>[el.clientWidth,el.scrollWidth,el.querySelector('.pt-screen').getBoundingClientRect().top-el.querySelector('header').getBoundingClientRect().bottom,el.querySelector('footer').getBoundingClientRect().bottom]);
    console.log(width,'drawer width, scroll width, notice height, footer bottom',dims);
    assert.equal(dims[0],dims[1]);assert.ok(dims[3]<=801);
    assert.ok(dims[2]<2);
    await checkFit();
    await page.keyboard.type('abc');await page.waitForTimeout(150);
    assert.ok(keys.includes('abc'));assert.ok(!keys.includes(src));
    await click('[data-edit]');assert.ok((await draft.inputValue()).includes(src));
    await draft.fill('edited');await click('[data-edit]');
    await click('[data-close]');await click('[data-pc-terminal]');
    await panel.getByText('恢复会话',{exact:true}).click();
    await panel.locator('[data-edit]').waitFor();await click('[data-edit]');
    assert.equal(await draft.inputValue(),'edited');assert.equal(starts,1);
    assert.ok(!keys.includes('edited'));
    await page.waitForTimeout(150);await click('[data-paste]');await page.waitForTimeout(150);
    assert.ok(keys.includes('\x1b[200~edited\x1b[201~'));assert.ok(!keys.includes('\r'));
    assert.equal(await draft.isVisible(),false);
    if(width>650){await click('[data-full]');assert.equal((await panel.boundingBox()).width,width)}
    await click('[data-close]');state='busy';
    await click('[data-pc-terminal]');await panel.getByText('重新连接',{exact:true}).waitFor();
    state='interactive';await click('[data-go]');await panel.getByText('打开 Codex',{exact:true}).waitFor();
    assert.deepEqual(await choice.evaluate(select=>Array.from(select.options,o=>[o.value,o.disabled])),
      [['codex',false],['claude',false],['shell',false]]);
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
    await click('[data-settings]');
    await place.selectOption('mac');
    await panel.getByText(/未连接/).waitFor();
    assert.equal(starts,2);assert.equal(await draft.isVisible(),false);
    macOnline=true;await click('[data-go]');
    await panel.getByText('打开 Codex',{exact:true}).waitFor();
    assert.match(await panel.locator('.pt-directory').textContent(),/Users\/test\/Court/);
    assert.ok((await draft.inputValue()).includes('./remote.sh'));
    await draft.fill('mac draft');
    await click('[data-default]');
    assert.equal(await place.inputValue(),'mac');
    assert.equal(await choice.isEnabled(),true);
    assert.match(await panel.locator('.pt-directory').textContent(),/Users\/test\/Court/);
    await click('[data-go]');await panel.getByText(/未确认本次连接/).waitFor();
    assert.equal(await draft.inputValue(),'mac draft');
    await choice.selectOption('shell');
    await panel.getByText('打开 Shell',{exact:true}).click();
    await panel.locator('.xterm').waitFor();
    await page.waitForFunction(()=>!document.querySelector('#project-terminal [data-engine]').disabled);
    assert.equal(await panel.locator('[data-edit]').isVisible(),false);
    await click('[data-close]');await click('[data-pc-terminal]');
    await panel.getByText('打开 Shell',{exact:true}).waitFor();
    assert.equal(await place.inputValue(),'mac');
    await place.selectOption('local');
    await panel.getByText('恢复会话',{exact:true}).waitFor();
    assert.equal(await draft.inputValue(),'edited');
    await click('[data-close]');await click('[data-pc-terminal]');
    await panel.getByText('恢复会话',{exact:true}).waitFor();
    assert.equal(await place.inputValue(),'local');
    await click('[data-follow]');
    await panel.getByText('打开 Shell',{exact:true}).waitFor();
    legacyScreen=true;hold=true;
    await choice.selectOption('codex');
    await panel.getByText('新建彩色会话',{exact:true}).waitFor();
    await panel.getByText('恢复旧会话',{exact:true}).click();
    await panel.getByText(/确认恢复旧会话/).waitFor();
    const beforeResume=keys;
    assert.ok(resumeRows>100&&resumeRows<=150);
    macConsole.send(JSON.stringify({state:'connected'}));
    macConsole.send(Buffer.from('\x1b[?1049h\x1b[3J\x1b[H\x1b[?1000;1006h\x1b[?1002h\x1b[?1003h'));
    macConsole.send(Buffer.from('\x1b[19B恢复历史第一行\r\n'+
      Array.from({length:80},(_,i)=>'恢复历史-'+i+'\r\n').join('')));
    macConsole.send(Buffer.from('\x1b[1;7m### 回退办法\x1b[0m\r\n\x1b[1m特别说明\x1b[0m\r\n\x1b[2m/data/backups/a.md\x1b[0m\r\n'));
    macConsole.send(Buffer.from('\x1b['+resumeRows+';1H› '));
    await panel.locator('.pt-history .xterm-rows .pt-path').waitFor();
    await checkFit();
    const ink=await panel.locator('.xterm-rows').evaluate(el=>[...el.children].filter(row=>/回退办法|特别说明|backups/.test(row.textContent)).map(row=>
      [...new Set([...row.querySelectorAll('span')].filter(s=>s.textContent.trim()).map(s=>getComputedStyle(s).color))]));
    assert.deepEqual(ink,[['rgb(255, 222, 151)'],['rgb(255, 117, 151)'],['rgb(136, 239, 139)']]);
    const resumedRows=panel.locator('.xterm-rows'),resumedSlider=panel.locator('.scrollbar.vertical .slider');
    await resumedSlider.waitFor();
    const knob=await resumedSlider.boundingBox(),rail=await panel.locator('.scrollbar.vertical').boundingBox();
    await page.mouse.move(knob.x+knob.width/2,knob.y+knob.height/2);
    await page.mouse.down();await page.mouse.move(knob.x+3,rail.y+1,{steps:8});await page.mouse.up();
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('恢复历史第一行'));
    const line=await resumedRows.locator('div').first().boundingBox();
    await page.mouse.move(line.x+1,line.y+line.height/2);
    await page.mouse.down();await page.mouse.move(line.x+line.width-8,line.y+line.height/2,{steps:8});await page.mouse.up();
    const copySelected=panel.locator('[data-selection]');
    await copySelected.waitFor();
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await page.evaluate(()=>document.addEventListener('copy',e=>{window.copiedText=e.clipboardData.getData('text/plain')}));
    await copySelected.click();
    assert.equal(await page.evaluate(()=>window.copiedText?.trim()),'恢复历史第一行');
    await page.evaluate(()=>{window.copiedText=''});
    await page.keyboard.press('Control+c');
    assert.equal(await page.evaluate(()=>window.copiedText?.trim()),'恢复历史第一行');
    await panel.locator('[data-bottom]').click();
    await panel.locator('.xterm-rows .pt-path').waitFor();
    assert.equal(keys,beforeResume,'restored text, mouse and copy must not reach the PTY');
    // A resumed full-screen app can draw only its live grid. There is no
    // xterm slider in this case. Exercise real keyboard and pointer input.
    await click('[data-close]');await click('[data-pc-terminal]');
    await panel.getByText('恢复旧会话',{exact:true}).click();
    await panel.getByText(/确认恢复旧会话/).waitFor();
    macConsole.send(JSON.stringify({state:'connected'}));
    const stale=width===390;
    macConsole.send(Buffer.from('\x1b[?1049h\x1b[?1003h'+(stale?'previous repaint':'')+'\x1b['+resumeRows+';1H› '));
    await panel.locator('[data-previous]').waitFor();
    await page.waitForTimeout(300);
    await checkFit();
    const repaint=()=>macConsole.send(Buffer.from('\x1b[H实时回答\x1b[3;1H› Ask Codex to do anything\x1b[3;3H'));
    repaint();
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('实时回答'));
    assert.equal(await panel.locator('.pt-history').count(),stale?1:0);
    await panel.locator('.xterm-screen').hover();
    await page.mouse.wheel(0,-400);
    await page.waitForTimeout(250);
    assert.equal(keys.slice(beforeResume.length),'\x1b[5~');
    macConsole.send(Buffer.from('\x1b[H历史回答\x1b[3;1H\x1b[K\x1b[999;1HBack to bottom'));
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('历史回答'));
    await page.mouse.wheel(0,400);
    await page.waitForTimeout(150);
    await click('[data-previous]');await click('[data-next]');
    repaint();
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('实时回答'));
    await click('[data-read]');
    const readable=panel.locator('[data-readable]');
    assert.ok((await readable.inputValue()).includes('实时回答'));
    await page.keyboard.press('Control+a');
    assert.ok(await readable.evaluate(el=>el.selectionEnd>el.selectionStart));
    await click('[data-read]');
    await click('[data-compose]');
    const message=panel.locator('.pt-compose textarea');
    await message.fill('输入中文');
    await click('[data-collapse]');await click('[data-compose]');
    assert.equal(await message.inputValue(),'输入中文');
    await click('[data-insert]');
    await message.waitFor({state:'hidden'});
    await panel.locator('[data-settings]').focus();
    await panel.locator('.xterm-screen').click();
    assert.ok(await panel.locator('.xterm-helper-textarea').evaluate(el=>el===document.activeElement));
    await page.keyboard.type('abc');
    await page.keyboard.insertText('你好');
    await page.waitForTimeout(150);
    assert.equal(keys.slice(beforeResume.length),'\x1b[5~\x1b[6~\x1b[5~\x1b[6~\x1b[200~输入中文\x1b[201~abc你好');
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
    console.log(width,'single-grid Codex reattach, paging, text selection, focus and Chinese input OK');
    await click('[data-settings]');
    await place.selectOption('local');
    await panel.getByText('恢复会话',{exact:true}).waitFor();
    macResume=true;
    await click('[data-follow]');
    await panel.getByText('恢复旧会话',{exact:true}).waitFor();
    await panel.getByText('恢复彩色会话',{exact:true}).click();
    await panel.getByText(/确认恢复会话/).waitFor();
    await click('[data-cancel]');
    legacyScreen=false;
    await place.selectOption('local');
    await panel.getByText('恢复会话',{exact:true}).waitFor();
    await click('[data-follow]');
    await panel.getByText('恢复会话',{exact:true}).waitFor();
    assert.equal(await draft.inputValue(),'mac draft');
    const boxes=await panel.locator('.pt-locations select').evaluateAll(nodes=>nodes.map(n=>[n.offsetTop,n.offsetHeight]));
    assert.deepEqual(boxes[0],boxes[1]);
    const priorKeys=keys;
    await panel.getByText('恢复会话',{exact:true}).click();
    const retry=panel.getByRole('button',{name:'重新请求确认'});
    await panel.getByText(/请在「Mac 本机」确认恢复会话/).waitFor();
    await panel.getByRole('timer').filter({hasText:/剩余 4[0-4] 秒/}).waitFor();
    assert.equal(await panel.locator('.pt-screen').isVisible(),false);
    const cancel=panel.locator('[data-cancel]');
    assert.ok((await cancel.boundingBox()).y<800);
    await cancel.click();
    await retry.click();await cancel.waitFor();
    macConsole.send(JSON.stringify({state:'expired'}));
    await panel.getByText(/确认已超时/).waitFor();
    assert.equal(await draft.inputValue(),'mac draft');
    await retry.click();await cancel.waitFor();
    macConsole.send(JSON.stringify({state:'approval-error'}));
    await panel.getByText(/无法显示确认窗口/).waitFor();
    assert.equal(keys,priorKeys);
    hold=false;
    await retry.click();
    await panel.locator('.pt-history .xterm-screen').hover();
    await page.mouse.wheel(0,-480);
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('彩色会话首行'));
    await panel.locator('[data-bottom]').click();
    assert.equal(keys,priorKeys);
    await click('[data-edit]');
    const fill=panel.getByRole('button',{name:'填入 Codex',exact:true});
    await fill.waitFor();
    const before=keys;
    await fill.click();
    await panel.getByText(/尚未识别到对话输入框/).waitFor();
    assert.equal(await draft.inputValue(),'mac draft');
    assert.equal(await draft.isVisible(),true);
    assert.equal(keys,before);
    // screen may swallow the mode switch. Emulate Codex repainting its composer.
    macConsole.send(Buffer.from('\r\x1b[2K› Ask Codex to do anything\r\x1b[2C'));
    await draft.fill('注入\x1b[201~\n不能发送');
    await fill.click();
    await panel.getByText(/控制字符/).waitFor();
    await draft.fill('字'.repeat(8193));
    await fill.click();
    await panel.getByText(/24 KiB/).waitFor();
    assert.equal(keys,before);
    const prompt='核对目录\n'+('开发源码 🧭\n'.repeat(600))+'不要切换。';
    await draft.fill(prompt);
    const bounds=await panel.evaluate(el=>[el.clientWidth,el.scrollWidth,el.querySelector('footer').getBoundingClientRect().bottom]);
    assert.equal(bounds[0],bounds[1]);assert.ok(bounds[2]<=801);
    await fill.click();
    await panel.getByText(/请在 Codex 中核对/).waitFor();
    assert.equal(await draft.isVisible(),false);
    assert.ok(await panel.locator('.xterm-helper-textarea').evaluate(el=>el===document.activeElement));
    await page.waitForTimeout(150);
    assert.equal(keys.slice(before.length),'\x1b[200~'+prompt+'\x1b[201~');
    await checkFit();
    const latest=panel.locator('[data-bottom]'),grid=panel.locator('.xterm-rows');
    const sent=keys;
    // Exercise xterm's DOM renderer, including SGR 2 as used by Codex.
    macConsole.send(Buffer.from('\r\n\x1b[0m正文示例\r\n\x1b[2m灰色文字\r\n\x1b[0;90m/data/runtime\r\n'+
      '\x1b[0;33m警告\r\n\x1b[0;31m错误\r\n\x1b[0;1;2;7m### 回退办法\x1b[0m\r\n\x1b[0;7m反色标题\x1b[0m\r\n'));
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('反色标题'));
    const readColors=()=>grid.evaluate(el=>{
      const style=text=>{
        const row=Array.from(el.children).find(r=>r.textContent.includes(text));
        return getComputedStyle(row.querySelector('span'));
      };
      return {
        background:getComputedStyle(el.closest('.pt-screen')).backgroundColor,
        text:style('正文示例').color,dim:style('灰色文字').color,path:style('/data/runtime').color,
        heading:[style('### 回退办法').color,style('### 回退办法').backgroundColor],
        warning:style('警告').color,error:style('错误').color,
        inverse:[style('反色标题').color,style('反色标题').backgroundColor]
      };
    });
    const colors=await readColors();
    assert.equal(colors.background,'rgb(0, 0, 0)');
    assert.equal(colors.text,'rgb(187, 187, 187)');
    assert.deepEqual(colors.heading,[colors.background,colors.text]);
    assert.deepEqual(colors.inverse,colors.heading);
    // Check actual pixels inside the heading, not just the first span's CSS.
    async function checkHeading(){
      const row=grid.locator(':scope > div').filter({hasText:'### 回退办法'});
      const image=await row.screenshot();
      const counts=await page.evaluate(async png=>{
        const img=new Image();
        img.src='data:image/png;base64,'+png;
        await img.decode();
        const canvas=document.createElement('canvas');
        canvas.width=img.width;canvas.height=img.height;
        const ctx=canvas.getContext('2d');
        ctx.drawImage(img,0,0);
        const data=ctx.getImageData(5,1,80,canvas.height-2).data;
        let dark=0,light=0;
        for(let i=0;i<data.length;i+=4){
          if(data[i]<75)dark++;
          if(data[i]>160)light++;
        }
        return [dark,light];
      },image.toString('base64'));
      assert.ok(counts.every(n=>n>30),'heading needs ink and background: '+counts);
    }
    await checkHeading();
    const luminance=color=>{
      assert.match(color,/^rgb\(/,'terminal text must be opaque');
      const [r,g,b]=color.match(/\d+/g).map(c=>c/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4);
      return 0.2126*r+0.7152*g+0.0722*b;
    };
    for(const color of [colors.text,colors.dim,colors.path,colors.warning,colors.error]){
      assert.ok((luminance(color)+0.05)/0.05>=7,color);
    }
    assert.ok(luminance(colors.text)>luminance(colors.dim));
    assert.equal(new Set([colors.warning,colors.error,colors.text,colors.dim]).size,4);
    assert.ok((luminance(colors.inverse[1])+0.05)/(luminance(colors.inverse[0])+0.05)>=7);
    macConsole.send(Buffer.from('\x1b[38;2;255;222;151m标题\x1b[0m \x1b[38;2;255;117;151m重点\x1b[0m \x1b[38;2;136;239;139m路径\x1b[0m\r\n'));
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('标题 重点 路径'));
    const rgbText=await grid.locator(':scope > div').filter({hasText:'标题 重点 路径'}).evaluate(row=>
      [...row.querySelectorAll('span')].filter(el=>el.textContent.trim()).map(el=>getComputedStyle(el).color));
    assert.deepEqual([...new Set(rgbText)],['rgb(255, 222, 151)','rgb(255, 117, 151)','rgb(136, 239, 139)']);
    // Drag over dim text, ANSI colors and an inverse heading with mouse tracking requested.
    macConsole.send(Buffer.from('\x1b[?1000h\x1b[?1006h\x1b[?1002;1003h'));
    const rowBox=text=>grid.locator(':scope > div').filter({hasText:text}).boundingBox();
    const first=await rowBox('正文示例'),last=await rowBox('反色标题');
    await page.mouse.move(first.x+1,first.y+first.height/2);
    await page.mouse.down();
    await page.mouse.move(last.x+last.width/2,last.y+last.height/2,{steps:8});
    await page.mouse.up();
    const selection=panel.locator('.xterm-selection > div').first();
    await selection.waitFor();
    for(const focused of [true,false]){
      if(!focused)await panel.locator('[data-settings]').focus();
      const background=await selection.evaluate(el=>getComputedStyle(el).backgroundColor);
      const selected=await readColors();
      assert.equal(selected.inverse[1],background);
      for(const color of [selected.text,selected.dim,selected.path,selected.warning,selected.error,selected.inverse[0],selected.heading[0]]){
        const a=luminance(color),b=luminance(background);
        assert.ok((Math.max(a,b)+0.05)/(Math.min(a,b)+0.05)>=7,[color,background].join(' on '));
      }
    }
    await page.mouse.click(first.x+1,first.y+first.height/2);
    await selection.waitFor({state:'detached'});
    assert.deepEqual(await readColors(),colors);
    await checkHeading();
    await click('[data-settings]');
    const upload=xml=>panel.locator('[data-theme-file]').setInputFiles({
      name:'light.itermcolors',mimeType:'application/xml',buffer:Buffer.from(xml)
    });
    const rgb=(key,n)=>'<key>'+key+' Color</key><dict>'+['Red','Green','Blue'].map(c=>
      '<key>'+c+' Component</key><real>'+n+'</real>').join('')+'</dict>';
    const theme='<plist version="1.0"><dict>'+rgb('Foreground',0)+rgb('Background',1)+rgb('Ansi 1',0.2)+'</dict></plist>';
    await upload(theme);
    await panel.getByText('自定义配色',{exact:true}).waitFor();
    await click('[data-settings]');
    await checkFit();
    const light=await readColors();
    assert.equal(light.background,'rgb(255, 255, 255)');
    assert.deepEqual(light.heading,[light.background,'rgb(0, 0, 0)']);
    assert.equal(light.error,'rgb(51, 51, 51)');
    await checkHeading();
    await click('[data-settings]');
    await upload(theme.replace('>1</real>','>2</real>'));
    await panel.locator('[data-theme-error]').waitFor();
    assert.equal(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth),true);
    assert.equal(await panel.evaluate(()=>JSON.parse(localStorage.getItem('xdocker.terminal.palette')).background),'#ffffff');
    await click('[data-theme-reset]');await click('[data-settings]');await checkFit();
    assert.deepEqual(await readColors(),colors);
    await panel.locator('.xterm-helper-textarea').focus();
    await checkFit();
    macConsole.send(Buffer.from('\x1b[?1000h\x1b[?1006h\r\n'+
      Array.from({length:180},(_,i)=>'历史记录-'+i+'\r\n').join('')+'LAST-ROW'));
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('LAST-ROW'));
    await checkFit();
    assert.equal(await latest.isVisible(),false);
    await panel.locator('.xterm-screen').hover();
    await page.mouse.wheel(0,-480);
    await latest.waitFor();
    await page.waitForFunction(()=>!document.querySelector('.xterm-rows').textContent.includes('LAST-ROW'));
    const slider=panel.locator('.scrollbar.vertical .slider');
    const handle=await slider.boundingBox();
    assert.ok(handle&&handle.width>0&&handle.height>0);
    await page.mouse.move(handle.x+handle.width/2,handle.y+handle.height/2);
    const track=await panel.locator('.scrollbar.vertical').boundingBox();
    await page.mouse.down();await page.mouse.move(handle.x+3,track.y+1,{steps:8});await page.mouse.up();
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('历史记录-0'));
    macConsole.send(Buffer.from('\r\nNEW-ROW'));
    await page.waitForTimeout(100);
    assert.ok((await grid.textContent()).includes('历史记录-0'));
    await latest.click();
    await page.waitForFunction(()=>document.querySelector('.xterm-rows').textContent.includes('NEW-ROW'));
    await latest.waitFor({state:'hidden'});
    await page.keyboard.press('Shift+PageUp');
    await latest.waitFor();
    await page.keyboard.press('Shift+End');
    await latest.waitFor({state:'hidden'});
    await click('[data-settings]');await checkFit();
    await click('[data-settings]');await checkFit();
    if(width>650){await click('[data-full]');await checkFit();await click('[data-full]');}
    await page.setViewportSize({width,height:560});await checkFit();
    await page.setViewportSize({width,height:800});await checkFit();
    assert.equal(keys,sent,'scrolling must not send input to the program');
    await click('[data-edit]');
    assert.equal(await draft.inputValue(),prompt);
    await click('[data-edit]');
    assert.equal(keys.slice(before.length),'\x1b[200~'+prompt+'\x1b[201~');
    const consoleBeforeCheck=macConsole;
    await click('[data-recheck]');
    await panel.locator('[data-check-result]').filter({hasText:/已检查 1 个入口/}).waitFor();
    assert.equal(macConsole,consoleBeforeCheck);
    await panel.locator('.xterm').waitFor();
    await click('[data-close]');await panel.waitFor({state:'detached'});
    assert.equal(rechecks,1);assert.equal(page.url(),address);
    masterState='interactive';macOnline=macResume=true;hold=false;
    await click('[data-pc-terminal]');
    await panel.getByText('打开主会话',{exact:true}).waitFor();
    await page.keyboard.press('Escape');
    assert.ok(await panel.isVisible());
    assert.equal(await draft.isVisible(),false);
    assert.match(await panel.innerText(),/跨项目共用对话/);
    assert.equal(await place.isVisible(),false);
    assert.equal(await choice.isVisible(),true);
    assert.deepEqual(await choice.locator('option').allTextContents(),['Codex','Claude Code','Gemini CLI']);
    assert.equal(await choice.inputValue(),'codex');
    assert.equal((await choice.boundingBox()).height,(await panel.locator('[data-host]').boundingBox()).height);
    assert.equal(await panel.locator('[data-host]').textContent(),'Mac 本机');
    assert.equal(await panel.locator('[data-shared]').getAttribute('aria-pressed'),'true');
    assert.equal(await panel.locator('.pt-defaults').isVisible(),false);
    assert.ok(await panel.evaluate(el=>el.scrollWidth<=el.clientWidth));
    assert.ok(await panel.locator('.pt-scope').evaluate(el=>el.getBoundingClientRect().top-el.closest('dialog').querySelector('header').getBoundingClientRect().bottom<=16));
    const fullTools=panel.locator('[data-full-tools]'),phase=panel.locator('[data-phase]');
    assert.ok(await fullTools.isVisible()&&!await fullTools.isChecked());
    await fullTools.check();
    await click('[data-go]');await panel.getByText('正在启动',{exact:true}).waitFor();
    await panel.locator('.xterm-rows').filter({hasText:'OpenAI Codex'}).waitFor();
    assert.equal(requestedTools,'full');
    const initialKeys=keys;
    const paint=async(text,label)=>{
      macConsole.send(Buffer.from('\x1b[2J\x1b[H'+text));
      await phase.filter({hasText:label}).waitFor();
    };
    await paint('› Ask Codex to do anything\r\nWaiting for startup · esc cancel','正在启动');
    await page.keyboard.press('Enter');await page.keyboard.press('Enter');
    await page.keyboard.type('a');await message.waitFor();
    assert.equal(await message.inputValue(),'a');
    await message.fill('先核对现场');
    assert.ok(await panel.locator('[data-insert]').isDisabled());
    await paint('› Ask Codex to do anything\r\nGPT-6 · /tmp\r\n? for shortcuts','可以输入');
    assert.equal(keys,initialKeys);
    assert.equal(await message.inputValue(),'先核对现场');
    await click('[data-collapse]');
    await page.keyboard.press('Enter');await page.keyboard.press('Enter');
    await paint('• Working (2s · esc to interrupt)\r\n› ','正在处理');
    await page.waitForTimeout(100);assert.equal(keys,initialKeys+'\r');
    await paint('› 1. Continue\r\nenter submit','等待选择');
    await page.keyboard.press('Enter');await page.waitForTimeout(100);
    assert.equal(keys,initialKeys+'\r\r');
    await paint('› ','可以输入');
    console.log(width,'Codex startup, draft, Enter and interactive choices OK');
    await panel.locator('.xterm-helper-textarea').focus();
    await page.keyboard.press('Escape');await page.waitForTimeout(100);
    assert.ok(await panel.isVisible());assert.equal(keys,initialKeys+'\r\r\x1b');
    const oldKeys=keys;
    await panel.locator('[data-edit]').waitFor();await checkFit();
    await click('[data-edit]');
    assert.match(await draft.inputValue(),/委派项目子代理/);
    await click('[data-edit]');
    assert.equal(keys,oldKeys);
    await click('[data-compose]');await message.fill('核对登记');await click('[data-insert]');
    await message.waitFor({state:'hidden'});await page.waitForTimeout(120);
    assert.equal(keys.slice(oldKeys.length),'\x1b[200~[XDocker 项目 court] 核对登记\x1b[201~');
    const beforeExit=keys;
    await click('[data-compose]');await message.fill('未发送的核对要求');
    masterState='interactive';
    macConsole.send(Buffer.from('\x1b[?1049h启动时连接超时\x1b[?1049l'));
    macConsole.send(JSON.stringify({state:'ended'}));
    await panel.getByText('重新打开主会话',{exact:true}).waitFor();
    assert.match(await panel.locator('[data-readable]').inputValue(),/启动时连接超时/);
    assert.equal(await panel.locator('[data-readable]').isVisible(),true);
    assert.equal(await panel.locator('#pt-options').isVisible(),false);
    assert.equal(keys,beforeExit);
    await click('[data-go]');await panel.locator('[data-edit]').waitFor();
    assert.equal(requestedTools,undefined);
    await click('[data-compose]');assert.equal(await message.inputValue(),'未发送的核对要求');
    await click('[data-collapse]');
    await click('[data-compose]');await message.fill('断线时的草稿');
    macConsole.send(Buffer.from('保留中的输出'));
    const attempts=masterRequests;
    offlineChecks=1;holdMaster=true;
    await macConsole.close();
    const frame=panel.locator('[data-readable]');
    await frame.waitFor();
    assert.match(await frame.inputValue(),/保留中的输出/);
    await page.keyboard.press('Escape');
    await panel.getByText(/确认恢复会话/).waitFor();
    assert.equal(masterRequests,attempts+1);
    assert.match(await panel.getByRole('timer').innerText(),/剩余 1\d\d 秒/);
    assert.ok(await frame.isVisible());
    await page.keyboard.press('Escape');
    assert.ok(await panel.isVisible());
    macConsole.send(JSON.stringify({state:'expired'}));
    await panel.getByText(/确认已超时/).waitFor();
    await page.keyboard.press('Escape');await page.keyboard.press('Escape');
    assert.ok(await panel.isVisible());
    assert.equal(await panel.locator('#pt-options').isVisible(),false);
    assert.match(await frame.inputValue(),/保留中的输出/);
    await page.waitForTimeout(800);
    assert.equal(masterRequests,attempts+1);
    assert.equal(keys,beforeExit);
    holdMaster=false;
    await click('[data-go]');await message.waitFor();
    assert.equal(await message.inputValue(),'断线时的草稿');
    await click('[data-collapse]');await checkFit();
    assert.ok(!await frame.isVisible());
    assert.equal(keys,beforeExit);
    assert.equal(await fullTools.isVisible(),false);
    // A second drop immediately after attaching must not open a dialog loop.
    await macConsole.close();
    await panel.getByText('继续主会话',{exact:true}).waitFor();
    assert.equal(masterRequests,attempts+2);
    console.log(width,'master exit, Esc, offline retry, approval expiry, draft and manual resume OK');
    await click('[data-close]');await click('[data-pc-terminal]');
    await panel.getByText('继续主会话',{exact:true}).waitFor();
    await click('[data-project-only]');
    await draft.waitFor();assert.equal(await draft.inputValue(),prompt);
    assert.deepEqual(await place.locator('option').allTextContents(),['工作站','Mac 本机']);
    assert.equal(await place.inputValue(),'mac');
    await click('[data-follow]');
    await panel.getByText('继续主会话',{exact:true}).waitFor();
    await click('[data-close]');
    macOnline=false;
    await click('[data-pc-terminal]');
    await panel.getByText(/主会话暂不可用/).waitFor();
    assert.equal(await place.isVisible(),false);
    assert.equal(await panel.locator('[data-shared]').getAttribute('aria-pressed'),'true');
    macOnline=true;stationLabel='设计工作站';
    await click('[data-go]');
    await panel.getByText('继续主会话',{exact:true}).waitFor();
    assert.equal(await panel.locator('[data-host]').textContent(),'设计工作站');
    await click('[data-close]');
    stationKey='office-west';
    await page.evaluate(()=>localStorage.clear());await page.reload();await mountTerminal();
    await click('[data-pc-terminal]');
    await panel.getByText('继续主会话',{exact:true}).waitFor();
    assert.equal(await panel.locator('[data-host]').textContent(),'设计工作站');
    await click('[data-go]');await panel.locator('[data-edit]').waitFor();await checkFit();
    await click('[data-settings]');await click('[data-project-only]');
    await draft.waitFor();
    assert.deepEqual(await place.locator('option').allTextContents(),['工作站','设计工作站']);
    assert.equal(await place.inputValue(),'office-west');
    await click('[data-default]');
    await click('[data-close]');await click('[data-pc-terminal]');
    await draft.waitFor();assert.equal(await place.inputValue(),'office-west');
    await click('[data-shared]');await panel.getByText('继续主会话',{exact:true}).waitFor();
    await choice.selectOption('claude');
    await panel.getByText('打开主会话',{exact:true}).click();
    await panel.locator('[data-edit]').waitFor();await checkFit();
    assert.equal(opened,'claude');
    assert.equal(await panel.locator('[data-previous]').isVisible(),false);
    await click('[data-edit]');await draft.fill('Claude draft');await click('[data-edit]');
    await click('[data-close]');await click('[data-pc-terminal]');
    await panel.getByText('打开主会话',{exact:true}).waitFor();
    assert.equal(await choice.inputValue(),'claude');
    await choice.selectOption('gemini');
    await panel.getByText('打开主会话',{exact:true}).click();
    await panel.locator('[data-edit]').waitFor();await checkFit();
    assert.equal(opened,'gemini');
    await click('[data-edit]');assert.notEqual(await draft.inputValue(),'Claude draft');
    await click('[data-close]');masterExecutors=['codex'];
    await click('[data-pc-terminal]');
    await panel.getByText(/Gemini CLI 在此工作站不可用/).waitFor();
    assert.equal(await choice.inputValue(),'gemini');
    await choice.selectOption('codex');await panel.getByText('继续主会话',{exact:true}).waitFor();
    assert.equal(opened,'gemini');
    console.log(width,'master executor discovery, selection, drafts and missing executor OK');
    console.log(width,'session modes, registered stations, defaults and offline recovery OK');
    await page.close();
  }
  assert.deepEqual(errors,[]);
};
