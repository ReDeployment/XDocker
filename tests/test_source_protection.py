import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

import source_scope as scope
import source_inventory as inv
import source_protection as sp


class ProtectionTests(unittest.TestCase):
    def test_selection(self):
        self.assertEqual(inv.category('app/.env.local','ignored'),'private')
        self.assertEqual(inv.category('src/password.txt','tracked'),'private')
        self.assertEqual(inv.category('vendor/lib.go','tracked'),'source')
        self.assertIsNone(inv.category('src/.gomodcache/demo/cache.go','ignored'))
        self.assertIsNone(inv.category('.gomodcache/demo/.env','added'))
        self.assertEqual(inv.category('.gomodcache/fixture.go','tracked'),'source')
        self.assertEqual(inv.category('migrations/01.sql','ignored'),'private')
        self.assertIsNone(inv.category('node_modules/new.js','added'))
        self.assertIsNone(inv.category('uploads/avatars/id.png','added'))
        self.assertIsNone(inv.category('objects/info/commit-graph','git'))

    def test_settings_and_preview(self):
        from source_protection_api import checked_settings, preview, DEFAULTS
        for change in ({'daily_hour':24},{'days':0},{'hours':True},{'daily':1},{'path':'/' }):
            with self.assertRaises(ValueError):
                checked_settings({**DEFAULTS,**change})
        rows=[dict(disk='backup1',finished=1700000000-i*3600,snapshots={'source':str(i)}) for i in range(3)]
        self.assertEqual(preview(rows, DEFAULTS)['backup1'],dict(kept=3,review=0))

    def test_retention_protects_verified_and_only_copy(self):
        from source_protection_api import preview, DEFAULTS
        rows=[dict(disk='backup1',finished=1700000000-i,paths=['only'] if i==1 else ['common'],
                   snapshots={'source':str(i)}) for i in range(4)]
        report=preview(rows,DEFAULTS,[rows[2]])['backup1']
        self.assertEqual(report,dict(kept=3,review=1,candidates=['3']))

    def test_calendar(self):
        now=datetime(2026,12,17,3,30,tzinfo=sp.ZONE)
        record={'finished':now.timestamp()-3600}
        self.assertTrue(sp.due('backup1',record,now))
        self.assertFalse(sp.due('backup2',record,now))
        self.assertFalse(sp.due('backup2',{'finished':now.timestamp()-86400},now))
        self.assertTrue(sp.due('backup2',{'finished':now.timestamp()-86400},now.replace(hour=4)))

    def test_restore_escape(self):
        with self.assertRaises(ValueError):
            sp.inside(Path('/tmp'),'/var/../../etc/passwd')

    def test_no_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            top=Path(tmp).resolve()
            (top/'package.json').write_text('{}')
            (top/'new.ts').write_text('ok')
            (top/'.env').write_text('sample')
            (top/'uploads').mkdir()
            (top/'uploads/customer.txt').write_text('unrelated')
            (top/'link').symlink_to('/etc')
            inventory,files=inv.collect({'roots':[tmp],'include':[]})
            self.assertEqual(len(inventory['results']),1)
            self.assertEqual(files[top/'.env'][0],'private')
            self.assertIn(top/'link',files)
            self.assertNotIn(top/'uploads/customer.txt',files)
            self.assertEqual(len(files),4)

    def production_paths(self, tmp):
        # Only the fixture's parent is temporary. Classify the directories inside it.
        classify = scope.classification
        root = Path(tmp).resolve()
        def classify_workspace(row):
            return classify(dict(row,dir=str(Path('/workspace')/Path(row['dir']).relative_to(root))))
        self.enterContext(patch.object(scope, 'classification', side_effect=classify_workspace))

    def test_upstream_counts_are_independent_of_other_remote_refs(self):
        with tempfile.TemporaryDirectory() as tmp:
            def g(*args):
                subprocess.run(['git', '-C', tmp, '-c', 'user.name=Example', '-c', 'user.email=dev@example.org',
                                '-c', 'core.hooksPath=/dev/null', *args], check=True, capture_output=True)
            g('init', '-b', 'develop')
            g('commit', '--allow-empty', '-m', 'base')
            g('remote', 'add', 'origin', '/unused')
            g('checkout', '-b', 'other')
            g('commit', '--allow-empty', '-m', 'upstream only')
            g('update-ref', 'refs/remotes/origin/develop', 'HEAD')
            g('checkout', 'develop')
            g('commit', '--allow-empty', '-m', 'also on another remote branch')
            g('update-ref', 'refs/remotes/origin/other', 'HEAD')
            self.assertNotIn('upstreamAhead', inv.worktree_state(tmp))
            g('branch', '-u', 'origin/develop')
            row = inv.worktree_state(tmp)
            self.assertEqual((row['ahead'], row['upstreamAhead'], row['upstreamBehind']), (0, 1, 1))

    def test_verify_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.production_paths(tmp)
            root=Path(tmp).resolve()
            projects=root/'sources'
            repo=projects/'repo'
            tree=projects/'branch'
            empty=projects/'empty'
            repo.mkdir(parents=True)
            def g(*args):
                subprocess.run(['git','-C',str(repo),'-c','user.name=Example','-c','user.email=dev@example.org',
                                '-c','core.hooksPath=/dev/null',*args],check=True,capture_output=True)
            g('init','-b','main')
            (repo/'file').write_text('original')
            g('add','file')
            g('commit','-m','first')
            g('worktree','add','-b','feature',str(tree))
            (tree/'file').write_text('staged')
            subprocess.run(['git','-C',str(tree),'add','file'],check=True)
            (tree/'file').write_text('unstaged')
            (tree/'new.go').write_text('package new')
            g('init',str(empty))
            (empty/'README.md').write_text('no commits')
            config={'roots':[str(projects)],'include':[]}
            inventory,files=inv.collect(config)
            self.assertEqual(len(inventory['results']),3)
            self.assertIn(tree/'new.go', files)
            self.assertIn(tree/'.git',files)
            self.assertEqual(files[repo/'.git/config'][0],'private')
            # A paused primary checkout must not break its active linked tree.
            capture={}
            rule=dict(scope.DEFAULT,mode='paused')
            cfg=dict(config,_scope=dict(scope.EMPTY,projects={str(repo):rule}),_capture=capture)
            filtered,kept=inv.collect(cfg)
            self.assertEqual(len(capture['projects']),3)
            self.assertEqual(len(filtered['results']),2)
            self.assertIn(repo/'.git/config',kept)
            self.assertNotIn(repo/'file',kept)
            self.assertIn(tree/'.git',kept)
            self.assertEqual(inv.collect(cfg),(filtered,kept))
            cfg['_scope']['projects'][str(tree)]=dict(rule,mode='excluded')
            inactive,unrelated=inv.collect(cfg)
            self.assertNotIn(repo/'.git/config',unrelated)
            self.assertNotIn(str(repo/'.git'),inactive['common'])
            self.assertIn(empty/'README.md',unrelated)
            self.assertEqual((inventory,files),inv.collect(dict(config,_scope=scope.EMPTY)))
            evidence=root/'evidence'
            evidence.mkdir()
            sp.make_lists(evidence,inventory,files)
            target=root/'restored'
            target.mkdir()
            for p in [*files,evidence/'inventory.json',evidence/'manifest.jsonl']:
                copy=sp.inside(target,str(p))
                copy.parent.mkdir(parents=True, exist_ok=True)
                sp.shutil.copy2(p,copy,follow_symlinks=False)
            projects.rename(root/'unavailable')
            proof=sp.verify(target,str(evidence))
            self.assertEqual(proof['repositories'],2)
            self.assertEqual(proof['directories'],3)
            state=inv.worktree_state(sp.inside(target,str(tree)))
            self.assertEqual((state['staged'],state['modified'],state['new']),(1,1,1))

    def test_release_and_temporary_defaults_in_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.production_paths(tmp)
            workspace=Path(tmp).resolve()
            repo=workspace/'main'
            repo.mkdir()
            def git(*args):
                subprocess.run(['git','-C',str(repo),'-c','core.hooksPath=/dev/null',
                                '-c','user.name=Fixture','-c','user.email=dev@example.org',*args],
                               check=True,capture_output=True)
            git('init','-b','trunk')
            (repo/'app.py').write_text('tracked')
            git('add','app.py')
            git('commit','-m','fixture')
            dev=workspace/'trees/feature'
            release=workspace/'releases/v1/source'
            copy=workspace/'artifacts/job/source'
            for p in [release,dev,copy]:
                git('worktree','add','--detach',str(p))
                (p/'untracked.go').write_text('work')
                (p/'.env').write_text('fixture')
            capture={}
            policy=dict(roots=[str(workspace)],include=[str(copy)],_scope=scope.EMPTY,_capture=capture)
            selected,files=inv.collect(policy)
            self.assertEqual({r['dir'] for r in selected['results']},{str(repo),str(dev)})
            self.assertEqual({r['category'] for r in capture['projects']},{'project','tree','release','copy'})
            self.assertIn(repo/'.git/config',files)
            self.assertIn(dev/'.git',files)
            self.assertIn(dev/'untracked.go',files)
            self.assertFalse(any(p.is_relative_to(release) or p.is_relative_to(copy) for p in files))
            self.assertTrue(all(r['totals']['count']==0 for r in capture['projects'] if r['category'] in ('release','copy')))
            policy['_scope']=dict(scope.EMPTY,projects={str(release):scope.DEFAULT,
                str(copy):dict(scope.DEFAULT,mode='only',include=['*.py'])})
            selected,files=inv.collect(policy)
            self.assertEqual(len(selected['results']),4)
            self.assertIn(release/'.env',files)
            self.assertIn(copy/'app.py',files)
            self.assertNotIn(copy/'untracked.go',files)
            self.assertEqual(inv.collect(policy),(selected,files))
            self.assertEqual(scope.default_policy(dict(dir=str(workspace/'artifacts/runtime'),selected=2)),scope.DEFAULT)

    def test_validation_source_copies(self):
        root='/workspace/.sample-confirm-X7a1Cc/src/'
        for subdir in ('backend','web-admin'):
            row=dict(dir=root+subdir)
            self.assertEqual(scope.default_policy(row),scope.DEFAULT_OFF)
            self.assertEqual(scope.effective_policy(row,dict(projects={row['dir']:scope.DEFAULT})),scope.DEFAULT)
            self.assertEqual(scope.default_policy(dict(row,common='/repo/.git',gitdir='/repo/.git')),scope.DEFAULT)
        for path in ('/workspace/sample-confirm-X7a1Cc/src/backend','/workspace/.sample-confirm-X7a1Cc/docs'):
            self.assertEqual(scope.default_policy(dict(dir=path)),scope.DEFAULT)

    def test_default_off_preview_and_opt_in(self):
        self.addCleanup(os.umask,os.umask(0o077))
        from flask import Flask
        from source_protection_api import register_source_protection
        import time
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)/'source-protection'
            base.mkdir(mode=0o700)
            names=['/fixture/main','/fixture/releases/build/source','/fixture/artifacts/build/source']
            items=[['code.py',11,'code'],['.env',3,'private']]
            rows=[dict(dir=p,category='tree',remote=True,totals=scope.evaluate(items,scope.DEFAULT,[])) for p in names]
            # Simulate a pre-upgrade catalog with auto totals and an existing exclusion.
            sp.save(base/'catalog.json',dict(id='scan1',items={p:items for p in names}))
            sp.save(base/'report.json',dict(projects=rows,catalog='scan1',history=[],drills=[],latest={},
                                          enabled=True,heartbeat=time.time(),errors={}))
            manual=dict(scope.DEFAULT,mode='excluded')
            sp.save(base/'scope.json',dict(scope.EMPTY,projects={names[2]:manual}))
            app=Flask(__name__)
            app.config.update(NATIVE_MODE=True,NATIVE_OPERATIONS_ENABLED=True)
            register_source_protection(app,tmp,lambda *args:None)
            client=app.test_client()
            url='/api/source-protection'
            def get():
                return client.get(url).get_json()
            def payload(path,rule):
                return dict(path=path,policy=rule,revision=get()['revision'],catalog='scan1',confirmation='确认保存')
            self.assertEqual([r['policy']['mode'] for r in get()['projects']],['auto','default_off','excluded'])
            r=get()['projects'][1]
            self.assertEqual((r['category'],r['totals']['count'],r['totals']['skippedSize']),('release',0,14))
            result=client.post(url+'/scope-preview',json=payload(names[1],scope.DEFAULT_OFF)).get_json()
            self.assertEqual(result['files'],[['code.py',11,'code','default_off']])
            self.assertEqual(client.post(url+'/scope',json=payload(names[0],scope.DEFAULT_OFF)).status_code,400)
            self.assertEqual(client.post(url+'/scope',json=payload('',dict(exclude=['*.log']))).status_code,200)
            self.assertEqual(get()['projects'][1]['totals']['count'],0)
            self.assertEqual(client.post(url+'/scope',json=payload(names[1],scope.DEFAULT)).status_code,200)
            self.assertEqual(get()['projects'][1]['totals']['count'],2)
            self.assertEqual(client.post(url+'/scope',json=payload(names[1],scope.DEFAULT_OFF)).status_code,200)
            self.assertEqual(sp.read(base/'scope.json')['projects'],{names[2]:manual})
            self.assertEqual(get()['projects'][1]['totals']['count'],0)

    def test_scope_matches_and_security(self):
        for rule in ['/tmp','../x','.git/','a/../b','**/foo','src//x','[a]','']:
            with self.assertRaises(ValueError):
                scope.validate(dict(scope.DEFAULT,exclude=[rule]))
        with self.assertRaises(ValueError):
            scope.validate(dict(scope.DEFAULT,mode='only'))
        rules=dict(scope.DEFAULT,mode='only',include=['src/','*.md'],exclude=['src/tmp/'])
        self.assertEqual(scope.reason('src/a.go',rules,[]),'')
        self.assertEqual(scope.reason('a.md',rules,['*.md']),'global')
        self.assertEqual(scope.reason('src/tmp/a.md',rules,[]),'local')
        self.assertEqual(scope.reason('config.json',rules,[]),'outside')
        self.assertTrue(scope.matches('src/ui/v2/test.log',['logs/','*.log']))
        self.assertFalse(scope.matches('src/ui/v2/test.log',['src/*.log']))
        self.assertEqual(scope.kind_of('uploads/1.png','tracked'),'media')
        self.assertEqual(scope.kind_of('logs/last.log','private'),'private')
        self.assertEqual(scope.kind_of('docs/log/notes.md','source'),'docs')
        self.assertEqual(scope.kind_of('a.log.2','source'),'log')
        data=[('test.log', 0, 'log'),('notes.md', 1, 'docs')]
        self.assertEqual(scope.evaluate(data,scope.DEFAULT,['*.tgz'])['version'],'')
        changed=scope.evaluate(data,scope.DEFAULT,['*.log'])['version']
        self.assertTrue(changed)
        self.assertEqual(changed,scope.evaluate(data,scope.DEFAULT,['*.log','*.zip'])['version'])

    def test_scope_repeated_scan_and_projection(self):
        self.addCleanup(os.umask,os.umask(0o077))
        from flask import Flask
        from source_protection_api import register_source_protection
        with tempfile.TemporaryDirectory() as tmp:
            self.production_paths(tmp)
            base=Path(tmp)/'source-protection'
            base.mkdir(mode=0o700)
            project=Path(tmp)/'project'
            other=Path(tmp)/'second'
            for p in (project,other):
                p.mkdir()
                (p/'code.go').write_text('code')
                (p/'README.md').write_text('docs')
                (p/'.env').write_text('sensitive')
            cfg=dict(enabled=True,roots=[],include=[str(project),str(other)],host=sp.socket.gethostname(),
                     devices={k:{'uuid':k} for k in sp.DISKS})
            sp.save(base/'policy.json',cfg)
            sp.run(base,'scan')
            app=Flask(__name__)
            app.config.update(NATIVE_MODE=True,NATIVE_OPERATIONS_ENABLED=True)
            register_source_protection(app,tmp,lambda *args:None)
            client=app.test_client()
            url='/api/source-protection'
            def report():
                return client.get(url).get_json()
            def payload(mode):
                r=report()
                return dict(catalog=r['catalog'],revision=r['revision'],path=str(project),
                            policy=dict(scope.DEFAULT,mode=mode),confirmation='确认保存')
            data=payload('paused')
            result=client.post(url+'/scope-preview',json=data)
            self.assertEqual(result.get_json()['totals']['count'],0)
            self.assertNotIn('.env',result.get_data(as_text=True))
            self.assertEqual(client.post(url+'/scope',json=dict(data,path='/etc')).status_code,400)
            with (base/'runner.lock').open('a') as lock:
                sp.fcntl.flock(lock,sp.fcntl.LOCK_EX)
                self.assertEqual(client.post(url+'/scope',json=data).status_code,409)
            self.assertEqual(client.post(url+'/scope',json=data).status_code,200)
            self.assertEqual(client.post(url+'/scope',json=data).status_code,409)
            for mode in ('paused','excluded','only','auto'):
                data=payload(mode)
                if mode=='only':
                    data['policy']['include']=['missing']
                    self.assertEqual(client.post(url+'/scope',json=data).status_code,400)
                    data['policy']['include']=['*.go']
                self.assertEqual(client.post(url+'/scope',json=data).status_code,200)
                sp.run(base,'scan')
                row=next(r for r in report()['projects'] if r['dir']==str(project))
                self.assertEqual(row['policy']['mode'],mode)
                self.assertEqual(row['totals']['count'],0 if mode in scope.OFF else 1 if mode=='only' else 3)
                files=inv.collect(dict(cfg,_scope=sp.read(base/'scope.json')))[1]
                self.assertEqual(project/'code.go' in files,mode not in scope.OFF)
                self.assertEqual(project/'README.md' in files,mode=='auto')
                self.assertIn(other/'code.go',files)
            data=dict(payload('auto'),path='',policy=dict(exclude=['*.md']))
            self.assertEqual(len(client.post(url+'/scope-preview',json=data).get_json()['affected']),2)
            self.assertEqual(client.post(url+'/scope',json=data).status_code,200)
            self.assertEqual(report()['projects'][0]['totals']['count'],2)
            self.assertEqual(client.post(url+'/scope',json=dict(payload('auto'),path='',policy=dict(exclude=['*']))).status_code,400)
            self.assertEqual((base/'catalog.json').stat().st_mode&0o077,0)

    def test_batch_scope_atomic_preview_and_resume(self):
        self.addCleanup(os.umask,os.umask(0o077))
        from flask import Flask
        from source_protection_api import register_source_protection
        with tempfile.TemporaryDirectory() as tmp:
            self.production_paths(tmp)
            base=Path(tmp)/'source-protection'
            base.mkdir(mode=0o700)
            roots=[Path(tmp)/name for name in ('one','two','unrelated')]
            for p in roots:
                p.mkdir()
                (p/'file.py').write_text('pass')
                (p/'notes.md').write_text('local')
            sp.save(base/'policy.json',dict(enabled=True,roots=[],include=list(map(str,roots)),
                    host=sp.socket.gethostname(),devices={k:{'uuid':k} for k in sp.DISKS}))
            sp.save(base/'scope.json',dict(scope.EMPTY,projects={
                str(roots[0]):dict(scope.DEFAULT,mode='only',include=['*.py']),
                str(roots[1]):dict(scope.DEFAULT,exclude=['*.md'])}))
            sp.run(base,'scan')
            app=Flask(__name__)
            app.config.update(NATIVE_MODE=True,NATIVE_OPERATIONS_ENABLED=True)
            events=[]
            register_source_protection(app,tmp,lambda *args:events.append(args))
            client=app.test_client()
            url='/api/source-protection'
            def request_data(operation):
                d=client.get(url).get_json()
                return dict(catalog=d['catalog'],revision=d['revision'],indices=[0,1],operation=operation)
            def preview(data):
                return client.post(url+'/scope-preview',json=data)
            def save(data):
                return client.post(url+'/scope',json=dict(data,confirmation='确认保存')).status_code
            initial=(base/'scope.json').read_bytes()
            batch=request_data('excluded')
            for indices in ([],[True,1],[0,3],[0,-1],[1,1],[0,'1']):
                self.assertEqual(preview(dict(batch,indices=indices)).status_code,400)
            self.assertEqual(preview(dict(batch,operation='bad')).status_code,400)
            self.assertEqual(preview(dict(batch,path='')).status_code,400)
            self.assertEqual(save(dict(batch,indices=[0,1,2])),400)
            result=preview(batch).get_json()
            self.assertEqual([c['count'] for c in result['changes']],[0,0])
            self.assertTrue(all(c['risk'] for c in result['changes']))
            batch['preview']=result['preview']
            self.assertEqual(save(batch),409)
            batch['reviewed']=True
            self.assertEqual(save(dict(batch,indices=[1])),409)
            self.assertEqual(save(dict(batch,catalog='stale')),409)
            app.config['NATIVE_OPERATIONS_ENABLED']=False
            self.assertEqual(save(batch),409)
            app.config['NATIVE_OPERATIONS_ENABLED']=True
            with (base/'runner.lock').open('a') as lock:
                sp.fcntl.flock(lock,sp.fcntl.LOCK_EX)
                self.assertEqual(save(batch),409)
            self.assertEqual((base/'scope.json').read_bytes(),initial)
            self.assertEqual(save(batch),200)
            self.assertEqual(save(batch),409)
            self.assertEqual(len(events),1)
            sp.run(base,'scan')
            self.assertFalse(preview(request_data('paused')).get_json()['changes'])
            rows=client.get(url).get_json()['projects']
            self.assertEqual([r['totals']['count'] for r in rows],[0,0,2])
            resume=request_data('resume')
            resume['preview']=preview(resume).get_json()['preview']
            self.assertEqual(save(resume),200)
            sp.run(base,'scan')
            rows=client.get(url).get_json()['projects']
            self.assertEqual([r['totals']['count'] for r in rows],[1,1,2])
            self.assertEqual(rows[0]['policy']['mode'],'only')
            self.assertEqual(rows[1]['policy']['exclude'],['*.md'])

    def test_selected_files_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            (base/'script.py').write_text('ok')
            (base/'tls.key').write_text('fixture')
            (base/'user').mkdir()
            (base/'user/preferences.json').write_text('{}')
            (base/'model.bin').write_bytes(b'test')
            policy={'roots':[], 'include':[], 'selected':{str(base):{'code':True,'private':['tls.key']}}}
            inventory,files=inv.collect(policy)
            self.assertEqual(inventory['results'][0]['selected'],2)
            self.assertEqual(set(files),{base/'script.py',base/'tls.key'})
            self.assertEqual(files[base/'tls.key'][0],'private')
            policy['selected'][str(base)]['files']=['missing.py']
            self.assertTrue(inv.collect(policy)[0]['results'][0]['incomplete'])
            (base/'link').symlink_to(base/'user/preferences.json')
            for path in ('../test.py','/etc/hosts','link'):
                policy['selected'][str(base)]['files']=[path]
                with self.assertRaisesRegex(ValueError,'unsafe-selection'):
                    inv.collect(policy)

    def test_drift_report_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            p=root/'project'
            folder=root/'evidence'
            folder.mkdir()
            p.mkdir()
            policy={'roots':[],'include':[str(p)]}
            for name in ['keep.py','changed.py','gone.py','.env']:
                (p/name).write_text('old')
            sp.make_lists(folder,*inv.collect(policy))
            (p/'changed.py').write_text('changed')
            (p/'gone.py').unlink()
            (p/'added.py').write_text('new')
            (p/'.env').write_text('private')
            diff=sp.compare_workspace(policy,root,'/evidence')
            self.assertEqual((diff['changed'],diff['absent'],diff['added'],diff['unknown']),(1,1,1,0))
            self.assertNotIn('.env',json.dumps(diff))
            self.assertNotIn('private',json.dumps(diff))
            self.assertEqual((p/'changed.py').read_text(),'changed')

    def test_busy_poll_leaves_job_and_state_intact(self):
        self.addCleanup(os.umask,os.umask(0o077))
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            sp.save(base/'policy.json',dict(enabled=True,host=sp.socket.gethostname(),
                devices={k:{'uuid':k} for k in sp.DISKS}))
            sp.save(base/'request.json',{'snapshot':'c'*64})
            sp.save(base/'report.json',{'running':'backup1','heartbeat':1})
            with (base/'runner.lock').open('a') as active:
                sp.fcntl.flock(active,sp.fcntl.LOCK_EX)
                with patch('builtins.print') as notice:
                    sp.run(base,'tick')
                    notice.assert_called_once()
                with self.assertRaises(BlockingIOError):
                    sp.run(base,'backup2')
            self.assertEqual(sp.read(base/'report.json'),{'running':'backup1','heartbeat':1})
            self.assertEqual(sp.read(base/'request.json'),{'snapshot':'c'*64})
            self.assertFalse((base/'last-request.json').exists())

    def test_deferred_restore_stays_queued(self):
        self.addCleanup(os.umask,os.umask(0o077))
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            sp.save(base/'policy.json',dict(enabled=True,host=sp.socket.gethostname(),
                devices={k:{'uuid':k} for k in sp.DISKS}))
            sp.save(base/'request.json',{'snapshot':'a'*64})
            with patch.object(sp,'hold_reason',return_value='busy'):
                sp.run(base,'tick')
                sp.run(base,'tick')
            self.assertTrue((base/'request.json').exists())
            self.assertEqual(len(sp.read(base/'report.json')['events']),1)
            with patch.object(sp,'hold_reason',return_value=''),self.assertRaisesRegex(ValueError,'snapshot-expired'):
                sp.run(base,'tick')
            state=sp.read(base/'report.json')
            self.assertNotIn('deferred',state)
            self.assertEqual(state['events'][0]['status'],'失败')

    def test_generated_copy_does_not_enter_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.production_paths(tmp)
            root=Path(tmp).resolve()/'workspace'
            repo=root/'real'
            repo.mkdir(parents=True)
            (repo/'go.mod').write_text('real')
            cfg=dict(roots=[str(root)],include=[],_scope=scope.EMPTY,_backup=True)
            baseline=inv.collect(cfg)
            generated=root/'.craft-build-qkVdci/src/backend'
            generated.mkdir(parents=True)
            for name in ('go.mod','sample.go','.env'):
                (generated/name).write_text('sample')
            self.assertEqual(inv.collect(cfg),baseline)
            capture={}
            self.assertEqual(inv.collect(dict(cfg,_capture=capture)),baseline)
            self.assertEqual(len(capture['items'][str(generated)]),3)
            cfg['_scope']=dict(scope.EMPTY,projects={str(generated):scope.DEFAULT})
            self.assertIn(generated/'sample.go',inv.collect(cfg)[1])
            self.assertEqual(scope.classification(dict(dir=str(generated),common='/git',gitdir='/git')),'project')
            self.assertEqual(scope.classification(dict(dir=str(root/'.craft-build-work/src/project'))),'project')

    def fixture_job(self,kind='drill'):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        policy={'archive':str(Path(temp.name).resolve())}
        state={}
        folder=sp.new_archive(policy,'source-backup1' if kind=='stage' else 'source-restore-backup1')
        target=folder/'recovered'
        target.mkdir()
        (target/'copy').write_text('scratch')
        (folder/'verification.json').write_text('evidence')
        item=sp.cleanup.register(state,folder,kind,'backup1',{'source':'a'*64,'private':'b'*64})
        return policy,state,folder,target,item

    def test_release_verified_drill_only(self):
        cfg,state,job,target,item=self.fixture_job()
        (target/'link').symlink_to(job/'verification.json')
        state['drills']=[dict(resource=item['id'])]
        sp.cleanup.finish(cfg,item,True)
        sp.cleanup.release(cfg,item,None,immediate=True)
        sp.cleanup.compact(state)
        self.assertEqual(item['status'],'released')
        self.assertGreater(item['size'],0)
        self.assertIn('released',state['drills'][0])
        self.assertFalse(target.exists())
        self.assertEqual((job/'verification.json').read_text(),'evidence')

    def test_readonly_directory_release_never_chmods_link_destination(self):
        cfg,state,job,target,item=self.fixture_job()
        readonly=target/'readonly'
        readonly.mkdir()
        (readonly/'fixture').write_text('temporary')
        outside=job/'keep'
        outside.mkdir()
        (outside/'data').write_text('unchanged')
        (readonly/'external').symlink_to(outside,target_is_directory=True)
        readonly.chmod(0o555)
        outside.chmod(0o555)
        try:
            sp.cleanup.finish(cfg,item,True)
            sp.cleanup.release(cfg,item,None,immediate=True)
            self.assertEqual(item['status'],'released')
            self.assertFalse(target.exists())
            self.assertEqual(outside.stat().st_mode & 0o777,0o555)
            self.assertEqual((outside/'data').read_text(),'unchanged')
        finally:
            outside.chmod(0o755)
            if readonly.is_dir():
                readonly.chmod(0o755)

    def test_defer_failed_cleanup_and_check_pair(self):
        cfg,state,job,target,item=self.fixture_job()
        sp.cleanup.finish(cfg,item,False)
        self.assertEqual(item['due']-item['finished'],86400)
        sp.cleanup.release(cfg,item,None)
        self.assertTrue(target.exists())
        item['due']=0
        def missing(*args):
            raise ValueError('missing-receipt')
        sp.cleanup.release(cfg,item,missing)
        self.assertEqual(item['status'],'review')
        self.assertTrue(target.exists())

    def test_interrupted_job_and_failed_stage(self):
        cfg,state,job,target,item=self.fixture_job('stage')
        (job/'source.raw').write_text('names')
        (job/'source.errors').write_text('failed')
        sp.maintain(cfg,state,0)
        self.assertEqual(item['status'],'waiting')
        item['due']=0
        with patch.object(sp,'hold_reason',return_value=''):
            sp.maintain(cfg,state,1)
        self.assertEqual(item['status'],'released')
        self.assertFalse((job/'source.raw').exists())
        self.assertTrue((job/'source.errors').exists())
        self.assertTrue(target.is_dir())

    def test_changed_busy_and_unsafe_targets_are_not_removed(self):
        for reason in ('changed','busy','escape','symlink','replaced'):
            cfg,state,job,target,item=self.fixture_job()
            sp.cleanup.finish(cfg,item,True)
            if reason=='replaced':
                target.rename(job/'store')
                target.mkdir()
                (target/'copy').write_text('different')
                sp.cleanup.finish(cfg,item,True)
            if reason=='changed':
                (target/'copy').write_text('important')
            if reason=='escape':
                item['name']='../'+item['name']
            if reason=='symlink':
                target.rename(job/'store')
                target.symlink_to(job/'store')
            with patch.object(sp.cleanup,'in_use',return_value=reason=='busy'):
                sp.cleanup.release(cfg,item,lambda *a:None)
            self.assertIn(item['status'],['review','waiting'])
            self.assertTrue((target/'copy').exists())

    def test_manual_release_request_has_no_path(self):
        from flask import Flask
        from source_protection_api import register_source_protection
        cfg,state,job,target,item=self.fixture_job('manual')
        sp.cleanup.finish(cfg,item,True)
        sp.cleanup.release(cfg,item,None)
        self.assertTrue(target.exists())
        self.assertEqual(item['status'],'kept')
        state.update(enabled=True,heartbeat=sp.time.time())
        base=job/'source-protection'
        base.mkdir(mode=0o700)
        sp.save(base/'report.json',state)
        app=Flask(__name__)
        app.config.update(NATIVE_MODE=True,NATIVE_OPERATIONS_ENABLED=False)
        register_source_protection(app,str(job),lambda *a:None)
        client=app.test_client()
        request=dict(id=item['id'],confirmation=item['id'][:12])
        def post(**change):
            return client.post('/api/source-protection/release',json={**request,**change}).status_code
        self.assertEqual(post(),409)
        app.config['NATIVE_OPERATIONS_ENABLED']=True
        self.assertEqual(post(path=str(target)),400)
        self.assertEqual(post(confirmation='wrong'),400)
        self.assertEqual(post(),202)
        self.assertEqual(post(),409)
        queued=sp.read(base/'report.json')['temporary'][0]
        self.assertEqual(queued['status'],'queued')
        sp.cleanup.release(cfg,queued,lambda *a:None)
        self.assertFalse(target.exists())

    def test_monthly_reuses_only_exact_pair_in_same_month(self):
        now=datetime(2026,12,17,13,tzinfo=sp.ZONE)
        rec=dict(disk='backup1',snapshots={'source':'a','private':'b'})
        state=dict(drills=[dict(rec,at=now.timestamp())])
        self.assertTrue(sp.same_drill(state,rec,now))
        self.assertFalse(sp.same_drill(state,dict(rec,snapshots={'source':'a','private':'c'}),now))
        self.assertFalse(sp.same_drill(state,rec,now.replace(month=11)))

    def test_visibility_review(self):
        from code_sync import visibility_review
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/'review.json'
            self.assertEqual(visibility_review(file),{})
            sp.save(file,[dict(repository='Example/App',at=42,private=False,extra='excluded'),
                          dict(repository='Example/Unknown',at=42,private=None)])
            self.assertEqual(visibility_review(file),{'example/app':{'at':42,'private':False}})

    def test_restic_warning_stops_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            (folder/'example.py').write_text('example')
            def warned(config,disk,group,args,log,out):
                log.write_text('does not exist, skipping')
            with patch.object(sp,'restic',warned),patch.object(sp,'collect',return_value=({},{folder/'example.py':('source','tracked')})):
                with self.assertRaisesRegex(ValueError,'read-warnings'):
                    sp.backup({},'backup1',folder)


if __name__=='__main__':
    unittest.main()
