/* Standalone acceptance: disposable loopback Flask, independent Chrome profile, no npm. */
'use strict';
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),cp=require('node:child_process'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),sleep=ms=>new Promise(r=>setTimeout(r,ms));
let fixture,chrome,ws,tmp;const pending=new Map(),exceptions=[];let serial=0,session;
const chromeBin=process.env.CHROME_BIN||['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome','/usr/bin/google-chrome','/usr/bin/chromium'].find(p=>fs.existsSync(p));
function rpc(method,params={},sid=session){return new Promise((resolve,reject)=>{const id=++serial;const timer=setTimeout(()=>{pending.delete(id);reject(Error('CDP timeout: '+method));},15000);pending.set(id,{resolve,reject,timer});ws.send(JSON.stringify({id,method,params,...(sid?{sessionId:sid}:{})}));});}
async function evaluate(expression){const r=await rpc('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});if(r.exceptionDetails)throw Error(r.exceptionDetails.text+': '+r.exceptionDetails.exception?.description);return r.result.value;}
async function until(expression){for(let i=0;i<150;i++){if(await evaluate(expression))return;await sleep(100);}throw Error('UI timeout: '+expression);}
async function click(selector){assert(await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});if(!e||e.disabled)return false;e.click();return true})()`),'Missing active control: '+selector);}
async function pane(name){await click(`[data-view="resources"][data-view-tab="${name}"]`);await until(`document.querySelector('#view-resources-panel')?.getAttribute('aria-labelledby')==='view-resources-${name}'`);}
async function form(values){await evaluate(`(()=>{const f=document.querySelector('#resource-form');for(const [k,v] of Object.entries(${JSON.stringify(values)}))f.elements.namedItem(k).value=v;f.requestSubmit(f.querySelector('button[type=submit]'));})()`);}
async function shot(name){if(process.env.RESOURCE_UI_ARTIFACTS){fs.mkdirSync(process.env.RESOURCE_UI_ARTIFACTS,{recursive:true});const r=await rpc('Page.captureScreenshot',{format:'png',captureBeyondViewport:false});fs.writeFileSync(path.join(process.env.RESOURCE_UI_ARTIFACTS,name+'.png'),Buffer.from(r.data,'base64'));}}
async function stop(child){if(!child||child.exitCode!==null)return;try{process.kill(-child.pid,'SIGINT');}catch{}for(let i=0;i<30&&child.exitCode===null;i++)await sleep(100);if(child.exitCode===null){try{process.kill(-child.pid,'SIGKILL');}catch{}}}
async function main(){
 assert(chromeBin,'Set CHROME_BIN');assert.equal(typeof WebSocket,'function','Node 22+ required');
 fixture=cp.spawn(process.env.PYTHON||'python3',['-B','tests/resource_browser_fixture.py'],{cwd:root,detached:true,stdio:['ignore','pipe','pipe'],env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});
 let lines='',errors='';fixture.stdout.on('data',b=>lines+=b);fixture.stderr.on('data',b=>errors+=b);
 for(let i=0;i<150&&!lines.includes('\n');i++){assert(fixture.exitCode===null,errors);await sleep(100);}assert(lines.includes('\n'),'Fixture failed: '+errors);
 const info=JSON.parse(lines.split('\n')[0]);tmp=fs.mkdtempSync(path.join(os.tmpdir(),'xdocker-resource-chrome-'));fs.chmodSync(tmp,0o700);
 chrome=cp.spawn(chromeBin,['--headless=new','--remote-debugging-port=0','--user-data-dir='+tmp,'--disable-background-networking','--disable-component-update','--no-first-run','--no-default-browser-check','about:blank'],{detached:true,stdio:'ignore'});
 const portFile=path.join(tmp,'DevToolsActivePort');for(let i=0;i<150&&!fs.existsSync(portFile);i++)await sleep(100);assert(fs.existsSync(portFile));
 const [port,wsPath]=fs.readFileSync(portFile,'utf8').trim().split('\n');ws=new WebSocket(`ws://127.0.0.1:${port}${wsPath}`);await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject;});
 ws.onmessage=e=>{const r=JSON.parse(e.data);if(r.id){const p=pending.get(r.id);if(!p)return;clearTimeout(p.timer);pending.delete(r.id);r.error?p.reject(Error(JSON.stringify(r.error))):p.resolve(r.result);}else if(r.method==='Runtime.exceptionThrown')exceptions.push(r.params.exceptionDetails.exception?.description||r.params.exceptionDetails.text);};
 const target=await rpc('Target.createTarget',{url:'about:blank'},null);session=(await rpc('Target.attachToTarget',{targetId:target.targetId,flatten:true},null)).sessionId;
 await rpc('Page.enable');await rpc('Runtime.enable');await rpc('Network.enable');await rpc('Network.setBlockedURLs',{urls:['https://*']});
 await rpc('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});await rpc('Page.navigate',{url:info.url});
 await until(`document.querySelector('#login-form')&&typeof renderResourcesPage==='function'`);
 await evaluate(`document.querySelector('#token').value=${JSON.stringify(info.fixture_token)};document.querySelector('#login-form').requestSubmit(document.querySelector('#login-form button[type=submit]'))`);
 await until(`resourcesUI.data?.report&&document.querySelector('.resource-kpis')`);
 assert(await evaluate(`(()=>{const b=document.querySelectorAll('#workspace-navigation [role=tab]');return b.length>1&&!document.querySelector('.resource-workspace [role=tablist]')&&b[0].id==='view-resources-overview'&&b[1].getBoundingClientRect().top>b[0].getBoundingClientRect().bottom})()`));
 assert.equal(await evaluate(`document.querySelectorAll('.resource-workspace [role=tabpanel]').length`),1);await shot('desktop-overview');
 assert(await evaluate(`document.querySelector('.resource-kpis').textContent.includes('GPU')`));
 await click('[data-resource-gpu-view]');await until(`location.hash==='#resources/gpu'&&document.querySelector('.resource-gpu-name')`);
 assert(await evaluate(`document.querySelector('#view-resources-panel').textContent.includes('512.0 MiB')&&document.querySelector('#view-resources-panel').textContent.includes('39.0 °C')&&document.querySelector('#view-resources-panel').textContent.includes('0.0%')&&document.querySelector('#view-resources-panel').textContent.includes('预留显存')`));
 await shot('desktop-gpu');
 await evaluate(`window.originalGPU=structuredClone(resourcesUI.data.report.gpu);const second=structuredClone(originalGPU.devices[0]);second.id='f'.repeat(64);second.name='AMD 第二张显卡';second.bus_id='0000:06:00.0';resourcesUI.data.report.gpu.devices.push(second);renderResourcesPage();const select=document.querySelector('#resource-gpu-select');select.value=second.id;select.dispatchEvent(new Event('change',{bubbles:true}));`);
 await pane('overview');await pane('gpu');assert.equal(await evaluate(`document.querySelector('#resource-gpu-select').value`),'f'.repeat(64));
 await evaluate(`resourcesUI.data.report.gpu.devices[1].temperature_celsius=null;resourcesUI.data.report.gpu.devices[1].state='partial';renderResourcesPage()`);
 assert(await evaluate(`document.querySelector('#view-resources-panel').textContent.includes('不可用')&&document.querySelector('.resource-alert').textContent.includes('部分 GPU')`));
 await pane('apps');assert(await evaluate(`document.querySelector('.resource-workspace').textContent.includes('部分 GPU')`));
 await evaluate(`resourcesUI.data.report.gpu=originalGPU;renderResourcesPage()`);
 await pane('overview');await click('[data-resource-storage-view]');await until(`document.querySelector('#view-resources-panel').textContent.includes('4 块物理硬盘')`);
 assert.equal(await evaluate(`document.querySelectorAll('#view-resources-panel [data-resource-storage-detail]').length`),10);
 assert.equal(await evaluate(`document.querySelector('.storage-logical').open`),false);await shot('desktop-storage');
 await checkIdleMounts('desktop');
 await checkSmartStates('desktop');
 await click('[data-resource-storage-detail]');await until(`document.querySelector('#storage-dialog')?.open`);
 assert(await evaluate(`document.querySelector('#storage-detail-panel').textContent.includes('/data')&&document.querySelector('#storage-detail-panel').textContent.includes('GiB')`));
 await shot('desktop-storage-capacity');await click('[data-resource-storage-tab="io"]');
 assert(await evaluate(`document.querySelector('#storage-detail-panel').textContent.includes('1.00 MiB/s')&&document.querySelector('#storage-detail-panel').textContent.includes('健康数据不可用')`));
 await loadRefresh();assert.equal(await evaluate(`document.querySelector('#storage-tab-io').getAttribute('aria-selected')`),'true');
 await click('[data-resource-storage-close]');await pane('gpu');await pane('storage');await click('[data-resource-storage-detail]');
 assert.equal(await evaluate(`document.querySelector('#storage-tab-io').getAttribute('aria-selected')`),'true');await click('[data-resource-storage-close]');
 await pane('discover');await click('[data-resource-bind]');await evaluate(`document.querySelector('[name=id]').value='browser-app';document.querySelector('[name=name]').value='浏览器应用'`);await click('[data-resource-close]');
 await pane('apps');await pane('discover');await click('[data-resource-bind]');assert.equal(await evaluate(`document.querySelector('[name=id]').value`),'browser-app');
 await form({id:'browser-app',name:'浏览器应用'});await until(`!document.querySelector('#resource-dialog').open&&resourcesUI.data.apps.length===1`);
 await pane('apps');assert(await evaluate(`document.querySelector('#view-resources-panel').textContent.includes('浏览器应用')`));
 await click('[data-resource-edit="browser-app"]');await evaluate(`document.querySelector('[name=name]').value='保留中的草稿'`);await click('[data-resource-close]');await loadRefresh();
 await pane('history');await until('!resourcesUI.historyLoading');await click('[data-resource-history]');await until(`document.querySelector('.resource-chart')`);await shot('desktop-history');
 await pane('apps');await click('[data-resource-edit="browser-app"]');assert.equal(await evaluate(`document.querySelector('[name=name]').value`),'保留中的草稿');await click('[data-resource-close]');
 await rpc('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
 for(const name of ['overview','gpu','storage','apps','discover','history']){
  await pane(name);assert(await evaluate(`document.documentElement.scrollWidth<=innerWidth+2`),'Narrow overflow '+name);
  assert(await evaluate(`document.querySelectorAll('.resource-workspace [role=tabpanel]').length===1`));
  assert(await evaluate(`(()=>{const list=document.querySelector('.resource-workspace [role=tablist]').getBoundingClientRect(),a=document.querySelector('.resource-workspace [role=tab][aria-selected=true]').getBoundingClientRect();return a.left>=list.left-1&&a.right<=list.right+1})()`),'Active tab outside navigation '+name);
 }
 assert(await evaluate(`(()=>{const b=document.querySelectorAll('.resource-workspace [role=tab]');return Math.abs(b[1].getBoundingClientRect().top-b[0].getBoundingClientRect().top)<2})()`));
 await pane('storage');await evaluate(`document.querySelector('#view-resources-panel').scrollIntoView({block:'start'})`);await shot('mobile-storage');
 await checkIdleMounts('mobile');
 await checkSmartStates('mobile');
 await click('[data-resource-storage-detail]');await click('[data-resource-storage-tab="capacity"]');
 assert(await evaluate(`document.querySelector('#storage-dialog').scrollWidth<=document.querySelector('#storage-dialog').clientWidth+2`));await shot('mobile-storage-capacity');
 await click('[data-resource-storage-tab="io"]');await evaluate(`document.querySelector('#storage-dialog').scrollTop=0`);assert(await evaluate(`Array.from(document.querySelectorAll('#storage-detail-panel .kpi')).every(k=>{const a=k.getBoundingClientRect(),b=k.querySelector('strong').getBoundingClientRect();return b.left>=a.left&&b.right<=a.right})`));await shot('mobile-storage-io');await click('[data-resource-storage-close]');
 await evaluate(`window.originalStorage=structuredClone(resourcesUI.data.report.storage);resourcesUI.data.report.storage.filesystems[1].available_bytes=1;renderResourcesPage()`);
 await pane('apps');assert(await evaluate(`document.querySelector('.resource-workspace').textContent.includes('可用空间低于 10%：/data')`));
 await pane('storage');await click('[data-resource-storage-detail]');assert(await evaluate(`document.querySelector('#storage-dialog [role=alert]').textContent.includes('/data')`));await click('[data-resource-storage-close]');
 await evaluate(`resourcesUI.data.report.storage={state:'unavailable',devices:[],filesystems:[],limit_reached:false};renderResourcesPage()`);
 assert(await evaluate(`document.querySelector('#view-resources-panel').textContent.includes('无法读取')`));
 await evaluate(`resourcesUI.data.report.storage=originalStorage;renderResourcesPage()`);
 await pane('gpu');await shot('mobile-gpu-navigation');await evaluate(`document.querySelector('#view-resources-panel').scrollIntoView({block:'start'})`);await shot('mobile-gpu');
 for(const state of ['not-collected','not-detected','unavailable']){await evaluate(`resourcesUI.data.report.gpu={state:${JSON.stringify(state)},devices:[],limit_reached:false};renderResourcesPage()`);assert(await evaluate(`!document.querySelector('#view-resources-panel').textContent.includes('0.0%')&&!!document.querySelector('.resource-alert')`));}
 await evaluate(`resourcesUI.data.report.gpu=originalGPU;renderResourcesPage()`);
 await pane('apps');await shot('mobile-apps');await click('[data-resource-edit="browser-app"]');assert.equal(await evaluate(`document.querySelector('[name=name]').value`),'保留中的草稿');await shot('mobile-editor');await click('[data-resource-close]');
 await evaluate(`resourcesUI.data.report.at-=200;resourcesUI.error='fixture-visible-error';renderResourcesPage()`);
 for(const name of ['overview','gpu','storage','apps','discover','history']){await pane(name);assert(await evaluate(`document.querySelector('.resource-workspace').textContent.includes('采集数据已过期')&&document.querySelector('.resource-workspace').textContent.includes('fixture-visible-error')`));}
 assert.equal(await evaluate(`resourcesUI.data.runtime_control`),false);assert.deepEqual(exceptions,[]);
 for(const [width,height] of [[1440,1000],[390,844],[320,720]]){
  await rpc('Emulation.setDeviceMetricsOverride',{width,height,deviceScaleFactor:1,mobile:width<720});
  await evaluate("location.hash='source-protection/overview'");
  await until("sourceUI.data?.connected && document.querySelector('#view-source-protection-overview')?.getAttribute('aria-selected')==='true'");
  await until('!sourceUI.loading');
  assert(await evaluate("sourceLastDrill('backup1',sourceUI.data.projects[0].dir) && !sourceVerified(sourceUI.data.latest.backup1)"));
  if(width<=720){
   assert(await evaluate("getComputedStyle(document.querySelector('#workspace-navigation')).display==='none'"));
   await click('#sync-nav-toggle');
   assert(await evaluate("getComputedStyle(document.querySelector('#workspace-navigation')).display!=='none'"));
   await click('#sync-nav-toggle');
  }
  await shot('protection-'+width);
  for(const tab of ['scope','storage','schedule','history','verify','retention','business','scope']){
   await click('[data-view="source-protection"][data-view-tab="'+tab+'"]');
   await until("document.querySelector('#view-source-protection-"+tab+"')?.getAttribute('aria-selected')==='true'");
   assert(await evaluate('document.documentElement.scrollWidth<=innerWidth+1'),'overflow '+width+' '+tab);
   if(tab==='verify'){
    assert(await evaluate("document.querySelector('.verify-switch').getBoundingClientRect().top>=document.querySelector('.source-view .vertical-tab-list').getBoundingClientRect().bottom || innerWidth>720"),'covered cleanup controls '+width);
    await click('[data-verify-pane="1"]');
    assert(await evaluate("!!document.querySelector('.cleanup-summary')"));
    await click('[data-verify-pane="0"]');
    await click('[data-source-diff]');
    await until("document.querySelector('#source-diff-dialog')?.open");
    assert(await evaluate("document.querySelector('#source-diff-dialog').textContent.includes('edited<script>.py')&&!document.querySelector('#source-diff-dialog script')"));
    await click('#source-diff-dialog button');
    await until("!document.querySelector('#source-diff-dialog')");
   }
  }
  const changeFilter=async(id,value)=>evaluate("(()=>{const e=document.getElementById("+JSON.stringify(id)+");e.value="+JSON.stringify(value)+";e.dispatchEvent(new Event('change',{bubbles:true}));return true})()");
  await evaluate("document.querySelector('#source-query').value='';document.querySelector('#source-query').dispatchEvent(new Event('input',{bubbles:true}))");
  if(await evaluate("sourceUI.data.projects[2].policy.mode==='default_off'")){
    assert(await evaluate("sourceUI.filter==='active'&&scopeFiltered(sourceUI.data).length===1"));
    await click('[data-scope-group="off"]');
    assert(await evaluate("scopeFiltered(sourceUI.data).length===16 && document.querySelector('#content').textContent.includes('默认不保护')"));
    await changeFilter('scope-category','copy');
    await click('[data-scope-content]');
    await until("document.querySelector('#scope-files')?.textContent.includes('默认不保护')");
    await click('#scope-close');await until("!document.querySelector('#scope-dialog')");
    await changeFilter('source-filter','all');
    for(const mode of ['auto','default_off']){
      await click('[data-scope-edit]');
      await evaluate("document.querySelector('#scope-mode').value='"+mode+"';document.querySelector('#scope-mode').dispatchEvent(new Event('input',{bubbles:true}))");
      await click('#scope-preview');await until("!document.querySelector('#scope-save').disabled");
      await click('#scope-save');
      await until("!sourceUI.loading&&sourceUI.data.projects[1].policy.mode==='"+mode+"'");
    }
    await click('[data-scope-group="review"]');await changeFilter('scope-category','release');
    await click('#scope-all');assert.equal(await evaluate("sourceUI.selected.size"),15);
    await click('#scope-batch');await changeFilter('batch-action','resume');await click('#batch-preview');
    await until("!document.querySelector('#batch-save').disabled");await click('#batch-save');
    await until("!sourceUI.loading&&sourceUI.data.projects[2].policy.mode==='auto'");
    assert(await evaluate("sourceUI.data.projects[1].policy.mode==='default_off'"));
  }
  await changeFilter('source-filter','all');
  await changeFilter('scope-repository','/fixture/app/.git');
  await changeFilter('scope-category','release');
  await click('[data-scope-pick]');
  assert(await evaluate("document.querySelector('#scope-page').indeterminate"));
  await click('#scope-page');
  assert.equal(await evaluate("sourceUI.selected.size"),12);
  await click('[data-source-delta="1"]');
  await click('[data-scope-pick]');
  assert.equal(await evaluate("sourceUI.selected.size"),13);
  await click('#scope-all');
  assert.equal(await evaluate("sourceUI.selected.size"),15);
  await changeFilter('scope-category','runtime');
  assert(await evaluate("document.querySelector('#scope-toolbar').textContent.includes('筛选外 15')"));
  await changeFilter('scope-category','release');
  await click('[data-view="source-protection"][data-view-tab="business"]');
  await click('[data-view="source-protection"][data-view-tab="scope"]');
  assert(await evaluate("document.querySelector('#scope-page').checked && document.documentElement.scrollWidth<=innerWidth+1"));
  await click('#scope-batch');
  await changeFilter('batch-action','excluded');
  await click('#batch-preview');
  await until("!document.querySelector('#batch-warning').hidden");
  assert(await evaluate("document.querySelector('#batch-save').disabled && document.querySelector('#scope-batch-dialog').scrollWidth<=document.querySelector('#scope-batch-dialog').clientWidth+1"));
  await shot('batch-'+width);
  await click('#batch-cancel');await until("!document.querySelector('#scope-batch-dialog')");
  assert(await evaluate("sourceUI.selected.size===15 && sourceUI.data.projects[2].policy.mode==='auto'"));
  for(const mode of ['paused','resume','excluded','resume']){
    await click('#scope-all');await click('#scope-batch');
    await changeFilter('batch-action',mode);await click('#batch-preview');
    if(mode!=='resume'){await until("!document.querySelector('#batch-warning').hidden");await click('#batch-reviewed');}
    await until("!document.querySelector('#batch-save').disabled");
    await click('#batch-save');
    await until("!document.querySelector('#scope-batch-dialog')&&!sourceUI.loading&&sourceUI.selected.size===0");
    assert(await evaluate("sourceUI.data.projects.slice(2).every(p=>p.policy.mode==='"+(mode==='resume'?'auto':mode)+"') && sourceUI.data.projects[0].policy.mode==='auto'"));
  }
  await click('#scope-all');await click('#scope-clear');
  assert.equal(await evaluate("sourceUI.selected.size"),0);
  await changeFilter('scope-category','');await changeFilter('scope-repository','');
  await evaluate("document.querySelector('#source-query').value='project';document.querySelector('#source-query').dispatchEvent(new Event('input',{bubbles:true}))");
  await click('[data-scope-content]');
  await until("document.querySelector('#scope-files').textContent.includes('test<script>.go')");
  assert(await evaluate("!document.querySelector('#scope-dialog script')&&!document.querySelector('#scope-dialog').textContent.includes('.env')&&document.querySelector('#scope-dialog').scrollWidth<=document.querySelector('#scope-dialog').clientWidth+1"));
  await evaluate("document.querySelector('#scope-kind').value='log';document.querySelector('#scope-kind').dispatchEvent(new Event('change'))");
  await until("document.querySelector('#scope-files').textContent.includes('logs/a.log')&&!document.querySelector('#scope-files').textContent.includes('.go')");
  await shot('scope-files-'+width);
  await click('#scope-close');await until("!document.querySelector('#scope-dialog')");
  await click('[data-scope-edit]');
  await evaluate("document.querySelector('#scope-mode').value='paused';document.querySelector('#scope-mode').dispatchEvent(new Event('input',{bubbles:true}))");
  await click('#scope-preview');await until("!document.querySelector('#scope-save').disabled");
  await click('#scope-save');await until("!sourceUI.loading && sourceUI.data.projects[0].policy.mode==='paused'");
  assert(await evaluate("!sourceFilter(sourceUI.data.projects[0],'missing')&&!sourcePair(sourceUI.data.projects[0],'backup1')"));
  await click('[data-scope-edit]');
  await evaluate("document.querySelector('#scope-mode').value='auto';document.querySelector('#scope-mode').dispatchEvent(new Event('input',{bubbles:true}))");
  await click('#scope-preview');await until("!document.querySelector('#scope-save').disabled");await click('#scope-save');
  await until("!sourceUI.loading && sourceUI.data.projects[0].policy.mode==='auto'");
  await click('[data-project-path]');
  await click('[data-source-restore]');
  await until("document.querySelector('#source-restore-dialog')?.open");
  await click('#source-restore-dialog button[type="button"]');
  await until("!document.querySelector('#source-restore-dialog')");
  await click('[data-view="source-protection"][data-view-tab="scope"]');
  assert.equal(await evaluate("document.querySelector('#source-query').value"),'project');
 }
 await click('[data-view="source-protection"][data-view-tab="schedule"]');
 await click('#edit-source-settings');
 await evaluate("document.querySelector('#source-settings-dialog input[name=days]').value='32';document.querySelector('#source-settings-dialog form').requestSubmit()");
 await until("sourceUI.data.settings?.days===32 && !sourceUI.loading");
 await click('[data-view="source-protection"][data-view-tab="scope"]');
 await click('[data-project-path]');await click('[data-source-restore]');
 await evaluate("document.querySelector('#source-restore-dialog input').value='aaaaaaaaaaaa';document.querySelector('#source-restore-dialog form').requestSubmit()");
 await until('sourceUI.data?.pending');
 assert.deepEqual(exceptions,[]);
 console.log(JSON.stringify({passed:true,sourceProtectionTabs:8,scopeControls:true,batchScope:true,defaultOptOut:true,isolatedRestoreQueued:true,desktop:'1440x1000',mobile:'390x844',panes:6,gpu:true,storage:true,automountStates:true,smartSensorStates:true,registration:true,history:true,drafts:true,staleVisible:true,runtimeMutation:false,consoleExceptions:0}));
}
async function checkSmartStates(size){
 await evaluate(`(()=>{window.savedSensorStorage=structuredClone(resourcesUI.data.report.storage);const s=resourcesUI.data.report.storage;s.devices.find(d=>d.name==='sdb').temperature_celsius=42;s.devices.find(d=>d.name==='sdb').health='warning';s.devices.find(d=>d.name==='sdb').sensor={state:'ready',source:'smart',alerts:['past-temperature-threshold']};s.devices.find(d=>d.name==='sdc').sensor={state:'sleeping',source:'smart',alerts:[]};renderResourcesPage()})()`);
 assert(await evaluate(`document.querySelector('[data-storage-device="sdb"]').textContent.includes('42.0 °C')&&document.querySelector('[data-storage-device="sdb"]').textContent.includes('SMART 历史告警')`));
 assert(await evaluate(`document.querySelector('[data-storage-device="sdc"]').textContent.includes('休眠，暂不读取')&&!document.querySelector('[data-storage-device="sdc"]').textContent.includes('0.0 °C')`));
 await pane('apps');assert(await evaluate(`document.querySelector('.resource-workspace').textContent.includes('SMART 历史告警')`));await pane('storage');
 await click('[data-storage-device="sdb"] [data-resource-storage-detail]');await click('[data-resource-storage-tab="io"]');
 assert(await evaluate(`document.querySelector('#storage-detail-panel').textContent.includes('曾有温度越阈值记录')&&document.querySelector('#storage-detail-panel').textContent.includes('42.0 °C')`));
 assert(await evaluate(`document.querySelector('#storage-detail-panel .stack-row').getBoundingClientRect().bottom<=innerHeight`),'Temperature is below the viewport');
 assert(await evaluate(`document.querySelector('#storage-dialog').scrollWidth<=document.querySelector('#storage-dialog').clientWidth+2`));await shot(size+'-smart-sensors');await click('[data-resource-storage-close]');
 await evaluate(`(()=>{const d=resourcesUI.data.report.storage.devices.find(d=>d.name==='sdb');d.health='unavailable';d.temperature_celsius=null;d.health_at=null;d.sensor={state:'idle-paused',source:'smart',alerts:[],last:{at:Date.now()/1000-3600,temperature_celsius:42,health:'warning',alerts:['past-temperature-threshold']}};renderResourcesPage()})()`);
 assert(await evaluate(`(()=>{const t=document.querySelector('[data-storage-device="sdb"]').textContent;return t.includes('空闲，暂停 SMART 采集')&&t.includes('上次温度 42.0 °C')&&!t.includes('0.0 °C')&&!t.includes('SMART 通过')})()`));
 await pane('apps');assert(await evaluate(`document.querySelector('.resource-workspace').textContent.includes('SMART 历史告警')`));await pane('storage');
 await click('[data-storage-device="sdb"] [data-resource-storage-detail]');
 assert.equal(await evaluate(`document.querySelector('#storage-tab-io').getAttribute('aria-selected')`),'true');
 assert(await evaluate(`document.querySelector('#storage-detail-panel').textContent.includes('上次温度 42.0 °C')&&document.querySelector('#storage-detail-panel').textContent.includes('空闲，暂停读取')`));
 assert(await evaluate(`document.querySelector('#storage-detail-panel .stack-row').getBoundingClientRect().bottom<=innerHeight`));
 await shot(size+'-smart-idle-paused');await click('[data-resource-storage-close]');
 await evaluate(`resourcesUI.data.report.storage.devices.find(d=>d.name==='sdb').sensor.last.health='failed';renderResourcesPage()`);
 assert(await evaluate(`document.querySelector('.resource-workspace').textContent.includes('有硬盘报告 SMART 告警')`));
 for(const [state,label] of [['permission-denied','SMART 读取权限不足'],['stale','SMART 采样已过期'],['timeout','SMART 读取超时']]){
  await evaluate(`resourcesUI.data.report.storage.devices.find(d=>d.name==='sdc').sensor.state=${JSON.stringify(state)};renderResourcesPage()`);
  assert(await evaluate(`document.querySelector('[data-storage-device="sdc"]').textContent.includes(${JSON.stringify(label)})`));
 }
 await evaluate(`(()=>{const d=resourcesUI.data.report.storage.devices.find(d=>d.name==='sdc');d.temperature_celsius=null;d.health='unavailable';d.sensor={state:'transport-blocked',source:'smart',alerts:[]};renderResourcesPage()})()`);
 assert(await evaluate(`(()=>{const t=document.querySelector('[data-storage-device="sdc"]').textContent;return t.includes('USB 驱动限制')&&t.includes('电源状态未确认')&&!t.includes('休眠')&&!t.includes('0.0 °C')&&!t.includes('SMART 通过')})()`));
 await pane('apps');assert(await evaluate(`document.querySelector('.resource-workspace').textContent.includes('温度与电源状态未确认')`));await pane('storage');
 await click('[data-storage-device="sdc"] [data-resource-storage-detail]');await click('[data-resource-storage-tab="io"]');
 assert(await evaluate(`document.querySelector('#storage-detail-panel').textContent.includes('电源状态未确认')&&document.querySelector('#storage-detail-panel .stack-row').getBoundingClientRect().bottom<=innerHeight`));
 assert(await evaluate(`document.querySelector('#storage-dialog').scrollWidth<=document.querySelector('#storage-dialog').clientWidth+2`));await shot(size+'-smart-transport-blocked');await click('[data-resource-storage-close]');
 await evaluate(`resourcesUI.data.report.storage=savedSensorStorage;storageUI.detail='';storageUI.view='capacity';renderResourcesPage()`);
}
async function checkIdleMounts(size){
 await evaluate(`(()=>{window.savedMountStorage=structuredClone(resourcesUI.data.report.storage);const s=resourcesUI.data.report.storage;s.filesystems=s.filesystems.filter(f=>!f.mounts.some(m=>m.path.startsWith('/mnt/backup')));for(const p of s.mount_plans){if(p.path==='/mnt/backup1')p.state='waiting';if(p.path==='/mnt/backup2')p.state='unmounted';}renderResourcesPage()})()`);
 assert(await evaluate(`document.querySelector('[data-storage-device="sdb"]').textContent.includes('/mnt/backup1')&&document.querySelector('[data-storage-device="sdb"]').textContent.includes('按需挂载，等待访问')`));
 assert(await evaluate(`document.querySelector('[data-storage-device="sdc"]').textContent.includes('/mnt/backup2')&&document.querySelector('[data-storage-device="sdc"]').textContent.includes('未挂载')`));
 await click('[data-storage-device="sdb"] [data-resource-storage-detail]');
 assert(await evaluate(`document.querySelector('#storage-detail-panel').textContent.includes('/mnt/backup1')&&document.querySelector('#storage-detail-panel').textContent.includes('等待访问')&&document.querySelector('#storage-detail-panel').textContent.includes('挂载后可读取')&&!document.querySelector('#storage-detail-panel').textContent.includes('可用 0')`));
 assert(await evaluate(`document.querySelector('#storage-dialog').scrollWidth<=document.querySelector('#storage-dialog').clientWidth+2`));await shot(size+'-automount-detail');
 await click('[data-resource-storage-tab="io"]');await click('[data-resource-storage-close]');await pane('apps');await pane('storage');await click('[data-storage-device="sdb"] [data-resource-storage-detail]');assert.equal(await evaluate(`document.querySelector('#storage-tab-io').getAttribute('aria-selected')`),'true');await click('[data-resource-storage-close]');
 await evaluate(`resourcesUI.data.report.storage.mount_plans=resourcesUI.data.report.storage.mount_plans.filter(p=>p.path!=='/mnt/backup2');renderResourcesPage()`);
 assert(await evaluate(`document.querySelector('[data-storage-device="sdc"]').textContent.includes('未配置挂载')`));
 await evaluate(`resourcesUI.data.report.storage.mount_configuration_available=false;renderResourcesPage()`);
 assert(await evaluate(`document.querySelector('[data-storage-device="sdc"]').textContent.includes('未发现已挂载文件系统')&&!document.querySelector('[data-storage-device="sdc"]').textContent.includes('未配置挂载')`));
 await evaluate(`resourcesUI.data.report.storage=savedMountStorage;storageUI.detail='';storageUI.view='capacity';renderResourcesPage()`);
 assert(await evaluate(`document.querySelector('[data-storage-device="sdb"]').textContent.includes('已挂载 · 按需挂载')`));
}
async function loadRefresh(){await evaluate('loadResources()');}
main().catch(async e=>{console.error(e.stack);if(ws&&session){try{console.error(JSON.stringify({exceptions,ui:await evaluate(`({login:document.querySelector('#login-error')?.textContent,content:document.querySelector('#content')?.innerText?.slice(0,1500),error:typeof resourcesUI==='object'?resourcesUI.error:'not loaded',formError:document.querySelector('#resource-form-error')?.textContent})`)}));await shot('failure');}catch{}}process.exitCode=1;}).finally(async()=>{if(ws)ws.close();await stop(chrome);await stop(fixture);if(fixture&&fixture.exitCode!==0){console.error('Fixture read-only assertion failed');process.exitCode=1;}if(tmp)fs.rmSync(tmp,{recursive:true,force:true});});
