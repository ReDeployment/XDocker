"""Only local fixtures, no systemd jobs, containers or external services."""
from collections import defaultdict
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'services/admin'))
import test_admin
from host_metrics import atomic_json, read_json
import temporary_resources as api
import temporary_scan as scan
from workstation import database


class TemporaryTests(unittest.TestCase):
    setUp = test_admin.AdminTests.setUp
    post = test_admin.AdminTests.post
    login = test_admin.AdminTests.login

    def prepare(self):
        self.login()
        self.app.config.update(NATIVE_MODE=True, NATIVE_OPERATIONS_ENABLED=True)
        self.station = self.root/'state/workstation'
        self.station.mkdir(mode=0o700)
        (self.station/'enabled').write_text('fixture')
        self.data = self.root/'data'
        self.build = self.data/'runtime'/('home-build-'+str(os.getuid()))
        self.job = self.build/'job.one'
        self.dep = self.job/'node_modules'
        self.dep.mkdir(parents=True)
        (self.dep/'lib').write_bytes(b'lib')
        self.projects, self.jobs = {}, {}
        self.refs = defaultdict(set)
        self.mounts = set()

    def collect(self):
        result = scan.Inventory(self.data, self.projects, self.jobs, self.refs, self.mounts, set()).run()
        atomic_json(self.station/'temporary.json', result)
        return result

    def test_no_symlink_mount_or_shared_cache_walk(self):
        self.prepare()
        (self.build/'go-cache').mkdir()
        (self.build/'powerx-core').mkdir()
        outside = self.root/'private'
        outside.mkdir()
        (outside/'forbidden.dump').write_bytes(b'x'*10000)
        (self.build/'alias').symlink_to(outside)
        (self.job/'link').symlink_to(outside)
        (self.job/'mount').mkdir()
        self.mounts.add(self.job/'mount')
        result = self.collect()
        self.assertEqual(len(result['rows']), 2)
        self.assertIn('扫描不完整', result['rows'][0]['risks'])
        self.assertNotIn('forbidden', json.dumps(result))
        self.assertNotIn('含数据、配置或回退线索', result['rows'][0]['risks'])
        self.assertTrue(all(r['status']=='hold' for r in result['rows']))

    def test_worktree_and_deployment(self):
        self.prepare()
        p = self.data/'workspace/A/worktrees/checkout'
        p.mkdir(parents=True)
        (p/'.git').write_text('gitdir: /not/followed')
        self.projects[str(p)] = dict(category='tree', changed=1, ahead=2, remote='not-in-report')
        release = self.data/'runtime/example/releases/v1'
        release.mkdir(parents=True)
        (release/'archive.dump').write_bytes(b'x')
        rows = self.collect()['rows']
        self.assertEqual(sum(r['kind']=='tree' for r in rows), 1)
        self.assertFalse(any('not-in-report' in str(r) for r in rows))
        self.assertTrue(all(r['status']=='hold' for r in rows if r['kind'] in ('tree','release')))

    def test_receipt_and_references(self):
        self.prepare()
        receipt = self.job/'.home-task.json'
        receipt.write_text(json.dumps(dict(workspace=str(self.job), project='App', job_id='token',
                                           command='hidden-command')))
        self.jobs['token'] = dict(project='App', id='token', status='running', ended=None)
        rows = self.collect()['rows']
        self.assertTrue(all('运行中' in r['risks'] for r in rows))
        self.assertNotIn('hidden-command', str(rows))
        self.jobs['token'].update(status='failed', ended=int(time.time()))
        self.assertIn('仍在保留期', self.collect()['rows'][0]['risks'])
        self.jobs['token'].update(project='unauthorized')
        self.assertIsNone(self.collect()['rows'][0]['job'])
        self.refs[self.dep/'lib'].add('进程引用')
        self.assertTrue(all('进程引用' in r['risks'] for r in self.collect()['rows']))

    def test_id_only_preview_overlap_and_replacement(self):
        self.prepare()
        data = self.collect()
        parent, child = data['rows']
        payload = dict(action='preview', revision=data['revision'], ids=[child['id'], parent['id']])
        self.assertEqual(self.post(api.ROUTE,payload,csrf=False).status_code,403)
        r = self.post(api.ROUTE,payload)
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json['size'],parent['size'])
        self.assertTrue(r.json['items'][0]['overlap'])
        self.assertTrue((self.dep/'lib').exists())
        self.dep.rename(self.job/'saved')
        self.dep.symlink_to(self.root)
        self.assertEqual(self.post(api.ROUTE,payload).json['items'][0]['status'],'hold')
        for change in (dict(ids=['/etc']),dict(ids=[]),dict(ids=[child['id']]*2),
                       dict(action='delete'),dict(path='/tmp')):
            self.assertEqual(self.post(api.ROUTE,{**payload, **change}).status_code,400)
        self.collect()
        self.assertEqual(self.post(api.ROUTE,payload).status_code,409)

    def test_coverage_is_read_only_and_distinguishes_missing_history(self):
        self.prepare()
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=False)
        self.assertIsNone(self.client.get(api.ROUTE).json['coverage'])
        with database(self.station, init=True) as db:
            db.execute("""INSERT INTO jobs(id,project,source,kind,started,status)
                       VALUES('task','example','cli','build',?,'running')""",(int(time.time()),))
        data = self.client.get(api.ROUTE).json
        self.assertEqual(data['coverage']['tasks'][0]['kinds'],[])
        self.assertNotIn('scope',data['coverage']['tasks'][0])
        self.assertFalse((self.station/'resources.sqlite3').exists())

    def test_bad_registry_blocks_preview(self):
        self.prepare()
        result = self.collect()
        (self.station/'resources.sqlite3').write_bytes(b'broken')
        data = self.client.get(api.ROUTE).json
        self.assertIn('暂不可用',data['leases']['error'])
        self.assertTrue(all(x['status']=='hold' for x in data['report']['rows']))
        payload = dict(action='preview',revision=result['revision'],ids=[result['rows'][0]['id']])
        self.assertEqual(self.post(api.ROUTE,payload).status_code,503)

    def test_workspace_links_and_ambiguous_directory(self):
        self.prepare()
        rows = self.collect()['rows']
        index = dict(names={'app':'应用'}, links={'app':'app'}, directories={str(self.job):['app']},
                     org=dict(members={'app':'A'},groups={'A':dict(name='AppWorkspace')}))
        api.grouped(rows,index)
        self.assertEqual([r['workspace'] for r in rows],['AppWorkspace']*2)
        index['directories'][str(self.job)] = ['app', 'other']
        api.grouped(rows,index)
        self.assertTrue(all(r['group']=='_none' for r in rows))

    def test_infer_only_workspace_from_common_root(self):
        self.prepare()
        rows = self.collect()['rows']
        for row in rows:
            row['path'] = '/data/runtime/padelu/dev/artifacts/task'
        index = dict(names={}, links={}, directories={'/data/runtime/padelu/server':['one','two']},
                     org=dict(members={'one':'A','two':'A'},groups={'A':dict(name='PadelUWorkspace')}))
        api.grouped(rows,index)
        self.assertTrue(all(r['inferred'] and r['group']=='A' and not r['project'] for r in rows))
        index['org']['members']['two'] = 'B'
        api.grouped(rows,index)
        self.assertTrue(all(r['group']=='_none' for r in rows))

    def test_read_only_manual_trigger_and_scheduled_retry(self):
        self.assertEqual(self.client.get(api.ROUTE).status_code,401)
        self.prepare()
        self.collect()
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=False)
        self.assertEqual(self.post(api.ROUTE,{'action':'scan'}).status_code,403)
        self.assertTrue(self.client.get(api.ROUTE).json['report']['rows'])
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=True)
        self.assertEqual(self.post(api.ROUTE,{'action':'scan'}).status_code,202)
        self.assertEqual(self.post(api.ROUTE,{'action':'scan'}).status_code,409)
        with patch.object(api.subprocess,'Popen') as popen:
            proc = popen.return_value.__enter__.return_value
            proc.poll.return_value = proc.wait.return_value = 124
            api.schedule(self.station,False,None)
            api.schedule(self.station,False,None)
            self.assertEqual(popen.call_count,1)
            self.assertTrue(popen.call_args.args[0][2].endswith('/scripts/workstation-run.py'))
        self.assertTrue(read_json(self.station/'temporary-state.json')['error'])
        self.assertTrue(self.client.get(api.ROUTE).json['report']['rows'])

    def scan_files(self):
        import temporary_tracking as tracking
        start = time.time_ns()
        scanner = scan.Inventory(self.data,self.projects,self.jobs,self.refs,self.mounts,set(),track=True)
        report = scanner.run()
        tracking.reconcile(self.station,scanner,report,start)
        atomic_json(self.station/'temporary.json',report)
        return report

    def test_sibling_sandboxes_and_nested_backup_protection(self):
        self.prepare()
        old = self.data/'workspace/.example-v110-code.a1B2c3'
        stage = self.data/'workspace/X/ExampleWorkspace/.runtime/profile-acceptance'
        repo = stage.parent.parent/'app'
        output = repo/'backend/test-results'
        service = stage.parent/'home'
        backup = self.data/'runtime/example/dev/job-backup.a1B2c3'
        test = self.data/'runtime/example/test/revenue-e2e'
        for p in (old,stage,output,service,backup,test):
            p.mkdir(parents=True)
        self.projects[str(old)] = dict(category='copy')
        self.projects[str(repo)] = dict(category='project')
        self.refs[stage/'db'].update(('容器挂载','容器 demo（运行中）'))
        self.refs[stage/'trace'].update(('进程引用','进程 PID 123'))
        (output/'case.png').write_text('fixture')
        (output/'secret-token.txt').write_text('sensitive')
        self.scan_files()
        result = self.client.get(api.ROUTE).json
        rows = {Path(r['path']):r for r in result['report']['rows']}
        self.assertEqual(rows[old]['kind'],'copy')
        self.assertEqual(rows[stage]['decision'],'active')
        self.assertCountEqual(rows[stage]['holders'],['容器 demo（运行中）','进程 PID 123'])
        self.assertNotIn(service,rows)
        self.assertNotIn(repo,rows)
        self.assertEqual(rows[backup]['decision'],'protected')
        self.assertTrue(rows[backup]['backupEvidence'])
        self.assertIn(test,rows)
        self.assertEqual(rows[output]['files']['media'][0],1)
        self.assertEqual(rows[output]['files']['protected'][0],1)
        self.assertNotIn('secret-token',str(result))
        self.assertFalse(any(r['eligible'] for r in rows.values()))

    def test_feature_names_do_not_hide_resources_or_expose_nested_business_log_paths(self):
        self.prepare()
        root = self.data/'workspace/X/ExampleWorkspace/.runtime/build-check'
        checkout = root/'private-nav'
        checkout.mkdir(parents=True)
        self.projects[str(checkout)] = dict(category='copy')
        auth = self.data/'runtime/testapp/dev/verification/login-auth-refresh'
        auth.mkdir(parents=True)
        payments = self.job/'backend/logs/order/paid'
        payments.mkdir(parents=True)
        (payments/'report-sensitive.json').write_text('sensitive')
        result = self.scan_files()
        paths = {Path(r['path']):r for r in result['rows']}
        self.assertIn(auth,paths)
        self.assertEqual(paths[checkout]['parent'],paths[root]['id'])
        self.assertEqual(paths[self.job]['files']['protected'][0],1)
        self.assertNotIn('report-sensitive',str(self.client.get(api.ROUTE+'/history').json))

    def test_distinguish_scratch_from_bundled_content_and_staged_attachments(self):
        import temporary_tracking as tr
        self.prepare()
        root = self.job/'output'
        for area in ('app/tmp/ai-craft/mail-attachments-staging/tenant-001/email',
                     'docs/contracts/evidence', 'backend/internal/testdata/demo/output', 'fixtures',
                     'gomodcache', 'playwright_chromiumdev_profile-abc/Default',
                     'python/lib/python3.11/site-packages'):
            p = root/area
            p.mkdir(parents=True)
            (p/'report-hidden.png').write_bytes(b'data')
        (root/'screen.png').write_bytes(b'test')
        before = self.scan_files()
        row = next(r for r in before['rows'] if r['path']==str(self.job))
        self.assertEqual(row['files']['media'][0],1)
        self.assertEqual(row['files']['protected'][0],7)
        self.assertEqual({k:v[0] for k,v in row['protectedGroups'].items()},
                         dict(source=3,environment=3,business=1))
        self.assertIn('含业务数据或附件暂存区',row['risks'])
        self.assertEqual(row['status'],'hold')
        tr.capture_job(self.station,self.job,'b'*32,'Demo')
        current = tr.history(self.station,dict(scope='files'))
        self.assertEqual(current['total'],1)
        self.assertEqual(Path(current['items'][0]['path']),root/'screen.png')
        with tr.index(self.station) as db:
            self.assertFalse(db.execute("SELECT 1 FROM seen WHERE path LIKE '%report-hidden%'").fetchone())

    def test_delivery_files_are_counted_with_the_parent_and_old_events_are_preserved(self):
        import temporary_tracking as tr
        self.prepare()
        out = self.job/'output'
        page = out/'hosted/web-admin/dist/index.html'
        other = out/'.output/public/report.html'
        for path in (page,other,out/'test-results/result.html'):
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b'sample')
        tr.start(self.station)
        # An earlier watcher classified a built site as a report, never confirmed by a scan.
        st = page.stat()
        with patch.object(tr,'visible_file',return_value=True), tr.index(self.station,write=True) as db:
            old = tr.observe(db,str(page),'report',scan.fingerprint(st),st.st_blocks*512,
                             time.time_ns(),'event',file=True)
        self.assertEqual(tr.summary(self.station)['pending'],0)
        self.assertEqual(tr.history(self.station,dict(scope='pending'))['total'],0)
        report = self.scan_files()
        tr.advise(report,int(time.time()))
        row = next(r for r in report['rows'] if r['path']==str(self.job))
        self.assertEqual(row['protectedGroups']['delivery'][0],2)
        self.assertIn('含构建交付文件',row['risks'])
        self.assertEqual(row['decision'],'protected')
        tr.capture_job(self.station,self.job,'b'*32,'Demo')
        self.assertEqual([i['path'] for i in tr.history(self.station,dict(scope='files'))['items']],
                         [str(out/'test-results/result.html')])
        with tr.index(self.station) as db:
            self.assertEqual(dict(tr.current(db,str(page))),dict(old))

    def test_old_protected_detail_stays_private_even_on_search_or_id_replay(self):
        import temporary_tracking as tr
        self.prepare()
        path = self.job/'tmp/attachments'
        path.mkdir(parents=True)
        doc = path/'old-upload.png'
        doc.write_bytes(b'test')
        (self.job/'tmp/result.png').write_bytes(b'ok')
        with patch.object(scan,'summary_group',return_value=None), patch.object(scan,'visible_file',return_value=True), \
                patch.object(tr,'visible_file',return_value=True):
            report = self.scan_files()
            previous = tr.history(self.station,dict(q=doc.name))['items'][0]
        for scope in ('all','files','present'):
            self.assertEqual(self.client.get(api.ROUTE+'/history',query_string=dict(scope=scope,q=doc.name)).json['total'],0)
        data = self.client.get(api.ROUTE+'/history?scope=files').json
        self.assertEqual(data['total'],1)
        self.assertEqual(tr.summary(self.station)['files'],1)
        # A hidden ID is indistinguishable from an unknown ID on the preview endpoint.
        preview = dict(action='file-preview',revision=report['revision'])
        hidden = self.post(api.ROUTE,dict(preview,ids=[previous['n']]))
        unknown = self.post(api.ROUTE,dict(preview,ids=[2**62]))
        self.assertEqual(hidden.status_code,400)
        self.assertEqual(hidden.json,unknown.json)
        self.assertNotIn('token',hidden.json)
        self.assertNotIn(doc.name,str(hidden.json))
        self.scan_files()
        with tr.index(self.station) as db:
            self.assertEqual(tr.current(db,str(doc))['n'],previous['n'])

    @unittest.skipUnless(sys.platform=='linux','native Linux observer')
    def test_observer_hides_attachments_and_source_but_keeps_test_outputs(self):
        import temporary_tracking as tr
        from temporary_watch import Observer
        self.prepare()
        out = self.job/'output'
        (out/'docs').mkdir(parents=True)
        (out/'dist').mkdir()
        tr.start(self.station)
        ob = Observer(self.station,self.data)
        self.addCleanup(ob.close)
        ob.refresh()
        (out/'docs/test-hidden.json').write_bytes(b'ignore')
        (out/'dist/index.html').write_bytes(b'ignore')
        (out/'.output').mkdir()
        (out/'.output/index.html').write_bytes(b'ignore')
        (out/'mail-attachments-staging').mkdir()
        (out/'mail-attachments-staging/hidden.png').write_bytes(b'ignore')
        (out/'test-results').mkdir()
        (out/'test-results/screen.png').write_bytes(b'keep')
        ob.poll(.2)
        (out/'mail-attachments-staging/hidden2.png').write_bytes(b'ignore')
        (out/'.output/report.html').write_bytes(b'ignore')
        ob.poll(.2)
        with tr.index(self.station) as db:
            self.assertEqual([r['path'] for r in db.execute('SELECT path FROM seen WHERE file=1')],
                             [str(out/'test-results/screen.png')])

    def test_index_old_cache_backfill_arrivals_reuse_and_private_paths(self):
        import temporary_tracking as tr
        self.assertEqual(self.client.get(api.ROUTE+'/history').status_code,401)
        self.prepare()
        previous = self.collect()
        out = self.job/'tmp'
        out.mkdir()
        media = out/'case.png'
        for path in (media,out/'report.json',self.build/'standalone.part',out/'server.env.json',out/'token.png',
                     self.dep/'test.json',out/'main.py'):
            path.write_text('never-publish')
        (out/'linked.tmp').symlink_to(media)
        (self.job/'logs').mkdir()
        (self.job/'logs/test.log').write_text('secret-content')
        first = self.scan_files()
        self.assertEqual(first['rows'][0]['firstSeen'],previous['at'])
        self.assertEqual(first['rows'][0]['origin'],'baseline')
        route = api.ROUTE+'/history'
        data = self.client.get(route+'?scope=files').json
        self.assertEqual({Path(r['path']).name for r in data['items']},
                         {'case.png','report.json','test.log','standalone.part'})
        self.assertNotIn('secret-content',str(data))
        self.assertNotIn('never-publish',str(data))
        oldid = next(r['n'] for r in data['items'] if r['path']==str(media))
        self.assertEqual(self.client.get(route+'?parent='+first['rows'][0]['id']).json['total'],3)
        self.assertEqual(self.client.get(route+'?q=%25').json['total'],0)
        self.assertEqual((self.station/tr.STORE_NAME).stat().st_mode & 0o777,0o600)
        media.rename(out/'renamed.png')
        media.write_text('different')
        (out/'report.json').unlink()
        self.scan_files()
        self.scan_files()
        new = self.client.get(route+'?period=arrivals').json
        self.assertEqual(new['total'],2)
        self.assertEqual({r['origin'] for r in new['items']},{'scan'})
        gone = self.client.get(route+'?scope=gone').json['items']
        self.assertEqual({r['result'] for r in gone},{'missing','replaced'})
        self.assertTrue(any(r['n']==oldid for r in gone))
        self.assertTrue(all('removed' not in r for r in gone))
        self.assertEqual(tr.summary(self.station)['gone'],2)
        for arg in ('size=500','q='+('x'*257),'parent=/etc','scope=arbitrary','page=0','path=abc',
                    'scope=registry&period=baseline','kind=nope','period=nope'):
            self.assertEqual(self.client.get(route+'?'+arg).status_code,400)

    def test_history_file_review_only_ids_no_mutation_and_proposal_expiry(self):
        self.prepare()
        f = self.job/'test.log'
        f.write_bytes(b'fail')
        report = self.scan_files()
        row = self.client.get(api.ROUTE+'/history?scope=files').json['items'][0]
        preview = dict(action='file-preview',revision=report['revision'],ids=[row['n']])
        for ids in ([str(f)],[True],[],[row['n']]*2,[0]):
            self.assertEqual(self.post(api.ROUTE,{**preview,'ids':ids}).status_code,400)
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=False)
        self.assertNotIn('token',self.post(api.ROUTE,preview).json)
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=True)
        checked = self.post(api.ROUTE,preview).json
        self.assertFalse(checked['items'][0]['eligible'])
        decide = dict(**{**preview,'action':'file-decide'},owner='Example',reason='核实测试日志',days=2,
                      token=checked['token'],decision='project')
        self.assertEqual(self.post(api.ROUTE,{**decide,'decision':'isolate'}).status_code,409)
        self.assertEqual(self.post(api.ROUTE,decide,csrf=False).status_code,403)
        self.assertEqual(self.post(api.ROUTE,decide).status_code,200)
        self.assertEqual(self.post(api.ROUTE,decide).status_code,409)
        case = self.client.get(api.ROUTE).json['reviews']['cases'][0]
        self.assertEqual(case['category'],'file-scratch')
        self.assertEqual(f.read_bytes(),b'fail')
        close = dict(action='case',id=case['id'],version=case['version'],operation='close')
        self.assertEqual(self.post(api.ROUTE,close).status_code,409)
        checked = self.post(api.ROUTE,preview).json
        f.rename(self.job/'saved')
        f.symlink_to(self.job/'saved')
        self.assertEqual(self.post(api.ROUTE,{**decide,'token':checked['token']}).status_code,409)
        self.assertEqual(self.post(api.ROUTE,close).status_code,409)
        f.unlink()
        self.assertEqual(self.post(api.ROUTE,close).status_code,200)

    def test_migration_partial_evidence_does_not_enroll_archive_or_copy_private_names(self):
        self.prepare()
        folder = self.data/'backups/migrations/Example/20260101-000001-upgrade/rollback'
        folder.mkdir(parents=True)
        part = folder/'home-files.tar.zst.part'
        part.write_bytes(b'unfinished')
        (folder/'complete.log').write_bytes(b'x')
        (folder/'report.json').write_bytes(b'x')
        (folder/'token.part').write_bytes(b'x')
        self.refs[part].update(('进程引用','进程 PID 456'))
        report = self.scan_files()
        self.assertFalse(any('/migrations/' in r['path'] for r in report['rows']))
        files = self.client.get(api.ROUTE+'/history?scope=files').json
        self.assertEqual(files['total'],1)
        data = files['items'][0]
        self.assertEqual(data['path'],str(part))
        self.assertTrue(data['protected'])
        self.assertEqual(data['reviewAt'],int(part.stat().st_mtime)+24*3600)
        self.assertIn('进程 PID 456',data['holders'])
        self.assertEqual(part.read_bytes(),b'unfinished')

    def test_new_observation_only_withdraws_old_advice_and_does_not_rewrite_scan(self):
        import temporary_tracking as tr
        self.prepare()
        folder = self.build/'job.previous'
        folder.mkdir()
        p = folder/'trace.log'
        p.write_text('log')
        report = self.scan_files()
        row = next(r for r in report['rows'] if r['path']==str(folder))
        self.assertEqual(row['status'],'review')
        with tr.index(self.station,write=True) as db:
            tr.ended(db,str(p),time.time_ns())
        updated = self.client.get(api.ROUTE).json
        new = next(r for r in updated['report']['rows'] if r['id']==row['id'])
        self.assertEqual(new['decision'],'unknown')
        self.assertIn('盘点后文件有变动',new['risks'][0])
        self.assertFalse(new['eligible'])
        preview = self.post(api.ROUTE,dict(action='preview',revision=report['revision'],ids=[row['id']]))
        self.assertEqual(preview.json['items'][0]['status'],'hold')
        self.assertEqual(read_json(self.station/'temporary.json'),report)
        with tr.index(self.station,write=True) as db:
            tr.ended(db,str(folder),time.time_ns())
        tr.protect_changes(self.station,report)
        self.assertIn('消失或替换',row['risks'][0])

    def test_extra_scopes_confined_to_private_node_configuration(self):
        from temporary_scope import configured
        self.prepare()
        p = self.data/'workspace/X/staging-special'
        (p/'result').mkdir(parents=True)
        target = self.station/'temporary-scopes.json'
        for raw in ('/etc',str(p/'../outside'),str(p/'db'),str(p/'secrets'),str(self.build/'job.one')):
            atomic_json(target,{'roots':[{'kind':'scratch','path':raw}]})
            with self.assertRaises(ValueError):
                configured(self.station,self.data)
        atomic_json(target,{'roots':[{'kind':'scratch','path':str(p)}]})
        found = scan.discover(self.data,{},set(),extra=configured(self.station,self.data))
        self.assertIn(p/'result',found)
        target.chmod(0o644)
        with self.assertRaises(ValueError):
            configured(self.station,self.data)

    @unittest.skipUnless(sys.platform=='linux','native Linux observer')
    def test_observer_short_lived_task_moved_file_overflow_and_late_scan(self):
        import temporary_tracking as tr
        import temporary_watch as changes
        self.prepare()
        tr.start(self.station)
        ob = changes.Observer(self.station,self.data)
        self.addCleanup(ob.close)
        ob.refresh()
        start = time.time_ns()
        ephemeral = self.build/'job.short'
        ephemeral.mkdir()
        ephemeral.rmdir()
        ob.poll(0.2)
        row = tr.history(self.station,dict(scope='gone',q='job.short'))['items'][0]
        self.assertEqual(row['origin'],'event')
        self.assertEqual(row['result'],'missing')
        with tr.index(self.station,write=True) as db:
            self.assertIsNone(tr.observe(db,str(ephemeral),'job',[0,0,0,0],0,start,'scan',scanned=True))
        output = self.job/'output'
        output.mkdir()
        (output/'screen.png').write_bytes(b'1')
        ob.poll(0.2)
        (output/'screen.png').write_bytes(b'2')
        (output/'secret.json').write_bytes(b'3')
        (output/'alias.tmp').symlink_to(output/'secret.json')
        ob.poll(0.2)
        self.assertEqual(tr.history(self.station,dict(scope='files'))['total'],1)
        (output/'screen.png').rename(output/'another.png')
        ob.poll(0.2)
        self.assertEqual(tr.history(self.station,dict(q='screen.png'))['items'][0]['result'],'moved')
        self.assertEqual(tr.history(self.station,dict(scope='present',kind='media'))['total'],1)
        ob.event(-1,changes.OVERFLOW,'')
        ob.status()
        self.assertTrue(tr.summary(self.station)['watch']['lost'])
        self.assertTrue(tr.summary(self.station)['watch']['running'])
        ob.status(False)
        self.assertFalse(tr.summary(self.station)['watch']['running'])

    @unittest.skipUnless(sys.platform=='linux','native Linux observer')
    def test_post_registration_events_follow_verified_owner_not_reused_slot(self):
        import resource_leases as leases
        import temporary_tracking as tr
        from temporary_watch import Observer
        self.prepare()
        self.build.chmod(0o700)
        tr.start(self.station)
        ob = Observer(self.station,self.data)
        self.addCleanup(ob.close)
        ob.refresh()
        path = self.build/'job.stable'
        job = dict(id='a'*32,project='Demo',source='cli')
        path.mkdir(mode=0o700)
        (path/'.home-task.json').write_text(json.dumps(dict(project='Demo',path=str(path),uid=os.getuid(),
                                                        job_id=job['id'],tool_id='receipt',revision='a'*40)))
        with patch.object(leases,'current_job',return_value=job):
            rid = leases.register(self.station,self.build,'job',path)
        ob.poll(.2)
        (path/'test.log').write_text('ok')
        ob.poll(.2)
        result = tr.history(self.station,dict(scope='files',q=job['id']))
        self.assertEqual(result['total'],1)
        self.assertEqual(result['items'][0]['project'],'Demo')
        self.assertEqual(tr.history(self.station,dict(scope='registry',q=job['id']))['items'][0]['resource'],rid)
        path.rename(self.build/'job.old')
        path.mkdir(mode=0o700)
        ob.poll(.2)
        (path/'other.log').write_text('unknown')
        ob.poll(.2)
        other = tr.history(self.station,dict(scope='files',q='other.log'))['items'][0]
        self.assertEqual(other['job'],'')
        self.assertEqual(other['project'],'')

    @unittest.skipUnless(sys.platform=='linux','native Linux observer')
    def test_private_change_only_marks_the_parent_and_tmp_is_not_a_separate_job(self):
        import temporary_tracking as tr
        from temporary_watch import Observer
        self.prepare()
        folder = self.build/'job.alone'
        folder.mkdir()
        original = self.scan_files()
        ob = Observer(self.station,self.data)
        self.addCleanup(ob.close)
        ob.refresh()
        (folder/'tmp').mkdir()
        ob.poll(.2)
        original = self.scan_files()
        (folder/'tmp'/'test-secret.json').write_text('never-read')
        ob.poll(.2)
        tr.protect_changes(self.station,original)
        row = next(r for r in original['rows'] if r['path']==str(folder))
        self.assertTrue(row['changedSinceScan'])
        self.assertFalse(row['eligible'])
        self.assertEqual(tr.history(self.station,dict(q='job.alone'))['total'],1)
        self.assertEqual(tr.history(self.station,dict(q='test-secret'))['total'],0)

    @unittest.skipUnless(sys.platform=='linux','native Linux observer')
    def test_observer_rechecks_unreadable_nested_output_on_every_refresh(self):
        import temporary_tracking as tr
        import temporary_watch as changes
        self.prepare()
        out = self.job/'artifacts'
        out.mkdir()
        tr.start(self.station)
        ob = changes.Observer(self.station,self.data)
        self.addCleanup(ob.close)
        original = changes.directory
        def restrict(p):
            if p==out:
                raise PermissionError()
            return original(p)
        # Simulate denied access even when the test process is privileged.
        with patch.object(changes,'directory',side_effect=restrict):
            for _ in range(3):
                ob.refresh()
                self.assertIn(str(out),ob.omitted)
                self.assertNotIn(out,ob.roots)
        ob.refresh()
        self.assertNotIn(str(out),ob.omitted)
        self.assertIn(out,ob.roots)
        count = len(ob.handles)
        with patch.object(changes,'LIMIT',count):
            ob.refresh()
            self.assertNotIn('监听目录达到上限',ob.gaps)
        self.assertEqual(len(ob.handles),count)
        (out/'case.png').write_bytes(b'new')
        ob.poll(.2)
        self.assertEqual(tr.history(self.station,dict(q='case.png'))['total'],1)
        with patch.object(changes,'directory',side_effect=restrict):
            ob.refresh()
            self.assertNotIn(out,ob.roots)
            self.assertIn(str(out),ob.omitted)
            (out/'hidden.png').write_bytes(b'unreadable')
            ob.poll(.2)
            self.assertEqual(tr.history(self.station,dict(q='hidden.png'))['total'],0)

    @unittest.skipUnless(sys.platform=='linux','native Linux observer')
    def test_observer_follows_in_scope_move_and_detaches_when_output_leaves(self):
        import temporary_tracking as tr
        from temporary_watch import Observer
        self.prepare()
        old = self.job/'output'/'screens'
        old.mkdir(parents=True)
        tr.start(self.station)
        ob = Observer(self.station,self.data)
        self.addCleanup(ob.close)
        ob.refresh()
        new = old.with_name('revised')
        old.rename(new)
        ob.poll(.2)
        (new/'preview.png').write_bytes(b'ok')
        ob.poll(.2)
        self.assertEqual(tr.history(self.station,dict(q='preview.png'))['items'][0]['path'],str(new/'preview.png'))
        other = self.root/'elsewhere'
        new.rename(other)
        ob.poll(.2)
        self.assertNotIn(new,ob.roots)
        self.assertEqual(tr.history(self.station,dict(q='preview.png',scope='gone'))['items'][0]['result'],'parent')
        (other/'outside.png').write_bytes(b'elsewhere')
        ob.poll(.2)
        self.assertFalse(tr.history(self.station,dict(q='outside.png'))['total'])

    def test_scan_reports_nested_output_gap_without_naming_private_files(self):
        self.prepare()
        (self.job/'artifacts').mkdir()
        (self.job/'artifacts'/'secret-log.tmp').write_bytes(b'private')
        original = os.open
        def restrict(p,*args,**kwargs):
            if p=='artifacts' and 'dir_fd' in kwargs:
                raise PermissionError()
            return original(p,*args,**kwargs)
        with patch.object(scan.os,'open',side_effect=restrict):
            report = self.scan_files()
        self.assertIn(str(self.job/'artifacts'),report['tracking']['omitted'])
        self.assertNotIn('secret-log',str(report))
        self.assertNotIn(str(self.job/'artifacts'),self.scan_files()['tracking']['omitted'])

    def test_tracking_does_not_follow_replaced_parent_or_equate_gaps_with_absence(self):
        self.prepare()
        child = self.job/'tmp'
        child.mkdir()
        (child/'temp.log').write_text('x')
        self.scan_files()
        child.rename(self.job/'archive')
        child.symlink_to(self.root)
        self.scan_files()
        gone = self.client.get(api.ROUTE+'/history?scope=gone').json
        self.assertEqual(gone['total'],0)
        self.assertFalse((self.station/'resources.sqlite3').exists())
