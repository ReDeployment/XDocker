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
  const errors=[],writes=[];
  let failRead=false;
  await page.addInitScript(()=>{
    // Exercise HTTP and blocked clipboard fallbacks without touching the host clipboard.
    Object.defineProperty(navigator,'clipboard',{value:undefined,configurable:true});
    document.execCommand=command=>{
      if(command!=='copy')throw Error('unexpected clipboard command');
      const a=document.activeElement;
      window.copied=a.value.slice(a.selectionStart,a.selectionEnd);
      return !window.denyCopy;
    };
  });
  page.on('pageerror',e=>errors.push(e.message));
  const $=s=>page.locator(s),click=s=>$(s).first().click();
  const capture=async name=>{
    if(process.env.REVIEW_SCREENSHOTS)await page.screenshot({path:process.env.REVIEW_SCREENSHOTS+'/'+name+'-'+width+'.jpg',quality:80});
  };
  const see=async(s,part)=>$(s).filter({hasText:part}).first().waitFor();
  const close=async()=>{await page.keyboard.press('Escape');await $('#tmp-dialog[open]').waitFor({state:'hidden'});};
  const layout=async()=>{
    const result=await page.evaluate(()=>[document.documentElement,...document.querySelectorAll('dialog[open],.tmp-decision,.tmp-review-list,.tmp-handoff-actions,#tmp-reply,.tmp-review-tools')]
      .map(n=>[n.tagName,n.scrollWidth,n.clientWidth]).filter(a=>a[1]>a[2]+1));
    assert.deepEqual(result,[]);
  };
  await page.route('**/*',async route=>{
    const r=route.request(),url=new URL(r.url()),path=url.pathname;
    if(path==='/')return route.fulfill({path:base+'index.html'});
    if(path.startsWith('/assets/'))return route.fulfill({path:base+path.slice(8)});
    if(path.startsWith('/api/resources/temporary')){
      if(r.method()==='POST')writes.push(r.postDataJSON());
      else if(failRead){failRead=false;return route.fulfill({status:503,json:{error:'测试读取中断'}});}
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
  const start=async(selector,retry=false)=>{
    await click(selector);
    await $('#tmp-project-open').waitFor();await layout();
    assert.equal(await $('#tmp-project-open [name=project]').inputValue(),'');
    await $('#tmp-project-open [name=project]').selectOption('beta');
    await see('#tmp-project-access','手动转发无需复核凭据');
    await click('#tmp-prompt-preview summary');
    await page.waitForFunction(()=>document.querySelector('#tmp-draft-text').value.includes('beta'));
    assert.equal(await $('#tmp-draft-text').inputValue().then(t=>t.includes('复核单号')),false);
    await click('#tmp-project-open [name=confirmed]');
    await $('#tmp-project-open [name=project]').selectOption('alpha');
    await see('#tmp-project-access','Codex');
    assert.match(await $('#tmp-draft-text').inputValue(),/alpha/);
    await click('#tmp-prompt-preview summary');
    assert.equal(await $('#tmp-project-open [name=confirmed]').isChecked(),false);
    await $('#tmp-project-open [name=owner]').fill('QA');
    const sizes=await $('#tmp-project-open [name=owner],#tmp-project-open [name=days]').evaluateAll(
      inputs=>inputs.map(i=>[i.getBoundingClientRect().top,i.getBoundingClientRect().height]));
    assert.equal(sizes[0][1],sizes[1][1]);
    if(width>660)assert.equal(sizes[0][0],sizes[1][0]);
    await click('#tmp-project-open [name=confirmed]');
    failRead=retry;
    await click('#tmp-project-open .primary');
    if(retry){
      await see('[data-tmp-pending]','无需重复提交');
      await click('[data-tmp=reload]');
    }
    await $('#view-temporary-project-review[aria-selected=true]').waitFor();
    await see('.tmp-review-list','待领取');await layout();
    await $('#tmp-handoff-text').waitFor();
    assert.equal(await $('.tmp-review-list [data-handoff-copy]').count(),1);
  };
  try{
    await page.goto('http://review.test/#temporary/project-review');
    await see('.tmp-review-list','暂无复核单');await layout();
    await click('[data-project-help]');await layout();await close();
    await click('#view-temporary-report');
    await click('.tmp-filter-toggle');
    await $('#tmp-filter input').fill('job.review-sample');
    await click('#tmp-filter .primary');
    await click('#tmp-all');
    assert.equal(await $('[data-tmp-item]:checked').count(),2);
    await start('[data-project-start=batch]',true);
    const prompt=await $('#tmp-handoff-text').inputValue();
    assert.match(prompt,/只读复核/);
    assert.match(prompt,/1\. "source\/backend\/\.cache\/go-build"/);
    assert.match(prompt,/禁止修改、移动、删除/);
    await click('#tmp-dialog [data-handoff-copy]');
    await see('#tmp-copy-status','指令已复制');
    await capture('prompt');
    assert.equal(await page.evaluate(()=>window.copied),prompt);
    await see('.tmp-review-list','待转发');
    await click('#tmp-dialog [data-project-op=forwarded]');
    await see('[data-tmp-message]','已标记转发');
    await see('.tmp-review-list','待回复');
    await click('[data-tmp=reload]');await $('[data-tmp=reload]:enabled').waitFor();
    await see('.tmp-review-list','待回复');
    await page.evaluate(()=>window.denyCopy=true);
    await click('.tmp-review-list [data-handoff-copy]');
    await see('#tmp-copy-status','指令已全选');
    assert.equal(await page.evaluate(()=>window.copied),prompt);
    await click('#tmp-dialog [data-handoff-paste]');
    const header=prompt.slice(prompt.lastIndexOf('复核单号：')).split('\n').slice(0,3).join('\n');
    const body=header+'\n反馈来源：Claude\n复核结论：建议部分回收\n可回收项：1\n原任务及用途：构建缓存\n代码安全检查：需保留未推送源码\n运行及共享依赖：未观察到占用\n重建或恢复依据：可按锁文件重建\n必须保留的内容：源码仓库\n尚未确认的风险：核实备份 <b>纯文本</b>';
    const input=$('#tmp-reply-text'),submit=$('#tmp-reply-save');
    assert.equal(await submit.isDisabled(),true);
    for(const [bad,reason] of [
      [body.replace('复核单号：','复核单号：other-'),'单号或项目'],
      [body.replace('项目标识：alpha','项目标识：beta'),'单号或项目'],
      [body.replace('复核版本：','复核版本：10'),'其他版本'],
      [body.replace('Claude','unknown'),'反馈来源'],
      [body.replace('可回收项：1','可回收项：0'),'有效的子项'],
      [body.replace('可回收项：1','可回收项：1，1'),'重复'],
      [body.replace('可回收项：1','可回收项：/tmp'),'有效的子项'],
      [body.replace('部分回收','整体回收'),'不一致'],
      [body+'\n反馈来源：AGY','重复'],
      [body+'\noperation：authorize','只粘贴'],
      [body.replace('源码仓库','【请填写】'),'请补充'],
      [body.replace('源码仓库','a'.repeat(181)),'180'],
      [body.replace('源码仓库','含\u202e控制符'),'可显示']
    ]){
      await input.fill(bad);await see('#tmp-reply-error',reason);
      assert.equal(await submit.isDisabled(),true);
      assert.equal(await input.inputValue(),bad);
    }
    await input.fill('```text\n'+body+'\n```');
    await see('#tmp-reply-preview','Claude · 建议部分回收');
    await see('#tmp-reply-preview','/source/backend/.cache/go-build');
    assert.equal(await $('#tmp-reply-preview b').count(),0);
    assert.equal(await submit.isEnabled(),true);
    await layout();await capture('paste');
    await click('#tmp-reply [data-project-case]');
    await click('#tmp-dialog [data-handoff-paste]');
    await see('#tmp-reply-preview','核实备份');
    await click('[data-reply-clear]');assert.equal(await input.inputValue(),'');
    await input.fill(body);
    assert.deepEqual(writes.map(r=>r.action),['preview','review-open','review-action']);
    assert.equal(writes[2].operation,'forwarded');assert.deepEqual(writes[2].data,{});
    await click('#tmp-reply-save');
    await see('.tmp-review-list','人工转录');await see('.tmp-review-list','已回复待处理');
    assert.equal(writes[3].operation,'relay');
    assert.deepEqual(Object.keys(writes[3].data).sort(),['evidence','executor','notes','targets','verdict']);
    assert.equal(writes[3].data.executor,'claude');
    assert.equal(writes[3].data.targets.length,1);
    assert.equal(writes[3].data.notes.retained,'源码仓库');
    assert.ok(!JSON.stringify(writes[3]).includes('复核单号'));
    await click('[data-tmp=reload]');await $('[data-tmp=reload]:enabled').waitFor();
    await see('.tmp-review-list','人工转录');await click('[data-project-case]');
    await see('#tmp-dialog','核实备份');await see('#tmp-dialog','源码仓库');
    assert.equal(await $('[data-project-allow],[data-handoff-paste]').count(),0);
    await click('[data-project-op=reopen]');await click('#tmp-confirm .primary');
    await see('.tmp-review-list','待领取');
    await click('.tmp-review-list [data-handoff-paste]');
    assert.equal(await input.inputValue(),'');await input.fill(body);
    await see('#tmp-reply-error','其他版本');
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
    await click('#view-temporary-report');
    assert.equal(await $('#tmp-filter input').inputValue(),'job.review-sample');
    await see('.tmp-list','随上层复核');await layout();
    await click('[data-tmp=clear]');await $('#tmp-filter input').fill('job.demo');await click('#tmp-filter .primary');
    await start('.tmp-list [data-project-start]');
    assert.match(await $('#tmp-handoff-text').inputValue(),/本单没有独立子项/);
    await close();
    await tools('claim','claimed');await tools('all','all');
    await see('.tmp-review-list','待单独授权');
    await click('[data-project-case]');await click('[data-project-allow]');await layout();await close();
    await click('[data-project-case]');await click('[data-project-allow]');await click('#tmp-confirm .primary');
    await see('.tmp-review-list','限单项复查');
    await tools('complete','done');await see('.tmp-review-list','回执已核实');
    await click('[data-project-case]');await see('#tmp-dialog','fixture-verified');await layout();await close();
    await page.reload();await see('.tmp-review-list','回执已核实');
    await click('[data-project-filter=finished]');await see('.tmp-review-list','已完成');
    await $('#tmp-filter [name=risk]').selectOption('blocked');await click('#tmp-filter .primary');assert.equal(await $('[data-project-case]').count(),1);
    await click('#view-temporary-trash');await click('[href="#temporary/reviews"]');await click('#view-temporary-project-review');
    assert.equal(await $('#tmp-filter [name=risk]').inputValue(),'blocked');
    // Unconnected project, independent scopes. Switching rows never reuses the previous prompt or reply.
    await click('#view-temporary-report');
    if(!await $('#tmp-filter input').isVisible())await click('.tmp-filter-toggle');
    await $('#tmp-filter input').fill('job.pair-');await click('#tmp-filter .primary');
    await click('#tmp-all');await click('[data-project-start=batch]');
    await $('#tmp-project-open [name=project]').selectOption('beta');
    await click('#tmp-prompt-preview summary');
    await $('#tmp-draft-scope').selectOption('1');
    assert.ok((await $('#tmp-draft-text').inputValue()).includes(await $('#tmp-draft-scope option:checked').innerText().then(t=>t.slice(3))));
    await layout();await click('#tmp-prompt-preview summary');
    await $('#tmp-project-open [name=owner]').fill('QA');await click('#tmp-project-open [name=confirmed]');
    await click('#tmp-project-open .primary');
    await see('.tmp-review-list','job.pair-second');
    assert.equal(await $('#tmp-filter [name=risk]').inputValue(),'batch');
    assert.equal(await $('.tmp-review-list [data-handoff-copy]').count(),2);
    await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{value:{writeText:async t=>window.copied=t}}));
    let preceding='';
    for(const [n,name] of ['first','second'].entries()){
      const row=$('.tmp-review-list li').filter({hasText:'job.pair-'+name});
      await row.locator('[data-handoff-copy]').click();
      await see('#tmp-copy-status','指令已复制');await layout();
      const selected=await page.evaluate(()=>window.copied);
      assert.ok(selected.includes('job.pair-'+name)&&selected.includes('data/Beta')&&!selected.includes('job.review-sample'));
      await click('#tmp-dialog [data-handoff-paste]');assert.equal(await input.inputValue(),'');
      if(preceding){await input.fill(preceding);await see('#tmp-reply-error','单号或项目');}
      const reply=selected.slice(selected.lastIndexOf('复核单号：')).split('\n').slice(0,3).join('\n')+
        '\n反馈来源：'+(n?'AGY':'Codex')+'\n复核结论：'+(n?'建议整体回收':'建议保留')+
        '\n可回收项：'+(n?'全部':'无')+'\n原任务及用途：构建目录\n代码安全检查：无独有代码\n运行及共享依赖：未发现占用\n重建或恢复依据：可重建\n必须保留的内容：保留备份\n尚未确认的风险：核实日志';
      await input.fill(reply);await see('#tmp-reply-preview',n?'建议整体回收':'建议保留');
      if(!n){preceding=reply;await close();continue;}
      await click('#tmp-reply-save');await see('.tmp-review-list','AGY · 人工转录');
      await row.locator('[data-project-case]').click();
      assert.equal(await $('#tmp-dialog [data-project-allow]').count(),0);
      await close();
    }
    await click('.tmp-review-list [data-handoff-paste]');assert.equal(await input.inputValue(),preceding);
    await click('#tmp-reply-save');await see('.tmp-review-list','Codex · 人工转录');
    await page.reload();await see('.tmp-review-list','AGY · 人工转录');await see('.tmp-review-list','Codex · 人工转录');
    await request({readOnly:true});await click('[data-tmp=reload]');await see('.tmp','只读权限');
    await click('[data-project-case]');assert.equal(await $('[data-project-op],[data-handoff-copy],[data-handoff-paste]').count(),0);
    await close();await click('#view-temporary-report');assert.equal(await $('[data-project-start]').count(),0);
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
