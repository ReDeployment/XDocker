"""Directory compliance on disposable paths with the actual scanner and authenticated admin API."""
import stat
import time
import unittest
from unittest.mock import patch

import test_project_review
from host_metrics import atomic_json, read_json
import directory_observations as observations
import directory_report as reports
import directory_rules as rules
import resource_leases as leases
import temporary_resources as api
import temporary_scan as scan
import temporary_tracking as tracking
from workstation import database


class DirectoryTests(unittest.TestCase):
    post = test_project_review.ProjectReviewTests.post
    login = test_project_review.ProjectReviewTests.login
    collect = test_project_review.ProjectReviewTests.collect
    snapshot = test_project_review.ProjectReviewTests.snapshot

    def setUp(self):
        test_project_review.ProjectReviewTests.setUp(self)
        with database(self.state, init=True), leases.registry(self.state, create=True):
            pass
        workspace = self.data/'workspace/X/AlphaWorkspace'
        self.repo = workspace/'Alpha'
        self.copy = workspace/'.dataset-build.sample'
        self.tree = self.data/'runtime/example/releases/version/source'
        self.good = self.data/'worktrees/Alpha/valid'
        self.archives = self.data/'backups/migrations/Alpha'
        self.legacy = self.base/'old-layout'
        for p in (self.repo, self.copy/'source/.git', self.copy/'source/node_modules', self.legacy,
                  self.tree, self.good, self.archives/'20261222-121500-example', self.archives/'20261332-252525-bad'):
            p.mkdir(parents=True)
        self.marker = self.copy/'source/src.py'
        self.marker.write_text('Do not disclose fixture contents')
        with self.store.connection(write=True) as db:
            db.execute("UPDATE projects SET directory=? WHERE id='alpha'", (str(self.repo),))
        self.source = self.state.parent/'source-protection'
        self.source.mkdir(mode=0o700)
        paths = [['src/p%d.py' % n,10,'code'] for n in range(32)]
        self.names = {str(self.repo):paths, str(self.copy/'source'):paths}
        self.projects = [
            dict(dir=str(self.repo), category='project'),
            dict(dir=str(self.copy/'source'), category='copy', common=str(self.copy/'source/.git'),
                 gitdir=str(self.copy/'source/.git')),
            *[dict(dir=str(p),category=kind,common=str(self.repo/'.git'),
                   gitdir=str(self.repo/'.git/worktrees'/p.name)) for p,kind in
              [(self.tree,'copy'), (self.good,'tree')]]]
        self.save_source()

    def save_source(self):
        atomic_json(self.source/'report.json',dict(scanned=int(time.time()), catalog='abc', projects=self.projects))
        atomic_json(self.source/'catalog.json',dict(id='abc',items=self.names))

    def inspect(self, mounts=None):
        with patch.object(scan,'references',return_value=({},mounts or set())):
            scan.collect(self.state,self.data,False)
        self.inventory = read_json(self.state/'temporary.json')
        self.view = rules.view(self.state,self.inventory)
        self.assertTrue(self.view['current'], 'collector failed to publish the matching snapshot')
        self.result = self.view['report']
        self.rows = self.result['items']
        return self.result

    def item(self, path, rule=None):
        matches = [x for x in self.rows if x['path']==str(path) and (not rule or x['rule']==rule)]
        self.assertEqual(len(matches),1, matches)
        return matches[0]

    def exception(self, row):
        return dict(action='directory-except',key=row['key'],previous=self.view['settings']['revision'],
                    revision=self.result['revision'],project='Alpha',owner='ops',reason='existing runtime',days=30)

    def test_occupancy_history_preserves_counts_without_process_details(self):
        import process_occupancy
        refs = process_occupancy.References()
        refs.summary.update(direct=7, assisted=1, verified=[dict(pid=23567,program='node',fields=5)])
        with patch.object(scan,'references',return_value=(refs,set())):
            scan.collect(self.state,self.data,False)
        live = read_json(self.state/'temporary.json')
        history = rules.view(self.state,live)['report']['occupancy']
        self.assertEqual(live['occupancy']['verified'][0]['pid'],23567)
        self.assertEqual((history['direct'],history['assisted'],history['unknown']),(7,1,0))
        self.assertNotIn('details',history)
        self.assertNotIn('verified',history)

    def test_task_path_requires_the_same_repository_and_one_task(self):
        info = dict(common=str(self.repo/'.git'), gitdir=str(self.repo/'.git/worktrees/valid'))
        for path, expected in [(self.good, 'ok'), (self.good/'nested', 'issue'),
                               (self.data/'worktrees/Other/task', 'issue')]:
            row = dict(path=str(path), kind='tree', parent='')
            self.assertEqual(list(reports.inspect(row, 'worktrees', info, None, True, self.data)),
                             [('tree', expected)])

    def test_outer_counts_and_evidence_only(self):
        report = self.inspect()
        self.assertEqual(self.item(self.tree)['rule'],'tree')
        self.assertEqual(self.item(self.tree)['hint']['via'],'git')
        self.assertEqual(self.item(self.good)['status'],'ok')
        self.assertEqual(self.item(self.repo)['status'],'ok')
        self.assertEqual(self.item(self.copy)['status'],'verify')
        self.assertEqual(self.item(self.copy)['hint'],dict(via='catalog',child=True,project='alpha',
                                                         matches=32,compared=32,name='alpha'))
        self.assertNotIn('project',self.item(self.copy))
        self.assertEqual(self.item(self.copy)['children'],2)
        self.assertEqual(self.item(self.legacy,'registry')['status'],'issue')
        self.assertEqual(self.item(self.legacy,'layout')['status'],'issue')
        self.assertEqual(self.item(self.job)['rule'],'registry')
        self.assertEqual(self.item(self.tree.parent)['rule'],'runtime')
        self.assertEqual(report['totals']['archivesOK'],1)
        self.assertEqual(self.item(self.archives/'20261332-252525-bad')['status'],'issue')
        outer = [r for r in self.inventory['rows'] if not r['parent']]
        self.assertEqual(report['totals']['outer'],len(outer))
        self.assertEqual(report['totals']['size'],sum(r['size'] for r in outer))
        self.assertTrue(self.item(self.tree)['nested'])
        self.assertNotIn('Do not disclose',str(report))
        self.assertNotIn('src/p0',str(report))
        self.assertTrue(all('hint' not in r and 'lease' not in r for r in self.inventory['rows']))
        self.assertFalse(any(r.get('eligible') for r in self.inventory['rows']))
        self.assertEqual(self.marker.read_text(),'Do not disclose fixture contents')
        self.assertFalse(self.snapshot()['reviews']['policy']['automatic'])

    def test_closed_during_inventory_retains_original_evidence_without_reopening(self):
        original = tracking.reconcile
        path = str(self.legacy)

        def late(state, scanner, report, started):
            tracking.start(state)
            row = next(x for x in report['rows'] if x['path']==path)
            with tracking.index(state, write=True) as db:
                tracking.observe(db, path, 'job', row['identity'], None, started-100, 'job', job='first')
                tracking.ended(db, path, started+10)
            original(state, scanner, report, started)

        with patch.object(tracking, 'reconcile', side_effect=late):
            self.inspect()
        item = self.item(self.legacy, 'layout')
        self.assertTrue(item['changedDuringScan'])
        self.assertEqual(item['status'], 'verify')
        self.assertEqual(item['origin'], 'job')
        self.assertFalse(item.get('canExcept'))
        self.assertEqual(self.item(self.legacy, 'registry')['status'], 'verify')
        row = next(x for x in self.snapshot()['report']['rows'] if x['path']==path)
        self.assertTrue(row['changedSinceScan'])
        self.assertFalse(row['eligible'])
        self.assertEqual(row['decision'], 'unknown')
        self.assertEqual(self.post(api.ROUTE, self.exception(item)).status_code,409)
        with tracking.index(self.state) as db:
            self.assertIsNone(tracking.current(db, path))
            record = db.execute('SELECT * FROM seen WHERE n=?', (row['historyId'],)).fetchone()
            self.assertIsNotNone(record['ended'])
            self.assertEqual(record['job'], 'first')
            self.assertEqual(record['scanned'], 0)

    def test_history_link_lists_exact_directory_before_more_recent_children(self):
        path = str(self.legacy)
        with tracking.index(self.state, write=True) as db:
            for i in range(25):
                name = path+('/child'+str(i) if i else '')
                tracking.observe(db, name, 'artifact', [4,5+i,6,7], None, 100+i, 'job')
        query = dict(scope='directories', q=path)
        first = tracking.history(self.state,query)
        self.assertEqual(first['items'][0]['path'],path)
        self.assertEqual(first['total'],25)
        second = tracking.history(self.state,dict(query,page='2'))
        self.assertEqual(len({i['path'] for i in first['items']+second['items']}),25)
        self.assertTrue(tracking.history(self.state,dict(scope='all',q=path))['items'][0]['path'].endswith('child24'))

    def test_newer_occupant_does_not_supply_tracking_identity_to_scan(self):
        path = str(self.legacy)
        initial = dict(path=path, identity=[4,5,6,7], kind='job', size=0, risks=[], job=dict(id='original'))
        with tracking.index(self.state, write=True) as db:
            old = tracking.observe(db, path, 'job', initial['identity'], None, 100, 'job', job='original')
            tracking.ended(db, path, 200)
            new = tracking.observe(db, path, 'job', [4,8,6,7], None, 220, 'event', job='second')
            row = dict(initial)
            tracking.link_observation(db, row, 150, 'scan')
            self.assertEqual(row['historyId'], old['n'])
            self.assertEqual(tracking.current(db, path)['n'], new['n'])
            for mismatch in (dict(identity=[4,9,6,7]), dict(job=dict(id='different'))):
                row = dict(initial, **mismatch)
                tracking.link_observation(db, row, 150, 'scan')
                self.assertNotIn('historyId',row)
                self.assertNotIn('origin',row)
                self.assertEqual(row['status'],'hold')
                self.assertTrue(row['changedDuringScan'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM seen WHERE path=?',(path,)).fetchone()[0],2)

    def test_metadata_does_not_walk_mounts_business_volumes_or_private_paths(self):
        for folder in (self.repo/'reports', self.repo.parent/'private', self.repo.parent/'other',
                       self.repo.parent/'customer', self.repo.parent/'secret-key',
                       self.data/'docker/volumes',self.data/'databases/pgdata', self.repo/'.cache/go-build/00'):
            folder.mkdir(parents=True)
            (folder/'secret-token').write_text('not available')
        (self.repo/'.cache/go-build/trim.txt').touch()
        (self.repo/'backend').symlink_to(self.repo)
        self.inspect({self.repo/'reports'})
        self.assertEqual(self.item(self.repo/'.cache/go-build')['rule'],'cache')
        self.assertEqual(self.item(self.repo.parent/'other')['rule'],'unknown')
        paths = '\n'.join(i['path'] for i in self.rows)
        for part in ('/private','/reports','/customer','/secret','/docker','/databases','/backend/'):
            self.assertNotIn(part,paths)
        self.assertTrue(self.result['partial'])
        self.assertFalse(any('/.cache/' in i['path'] for i in self.inventory['rows']))

    def test_ambiguous_or_stale_catalog_never_suggests(self):
        peer = self.repo.parent/'Alpha2'
        peer.mkdir()
        self.projects.append(dict(dir=str(peer),category='project'))
        self.names[str(peer)] = self.names[str(self.repo)]
        self.save_source()
        self.inspect()
        self.assertNotIn('hint', self.item(self.copy))
        atomic_json(self.source/'catalog.json',dict(id='different'))
        self.inspect()
        self.assertNotIn('hint', self.item(self.copy))
        self.assertTrue(self.result['partial'])

    def test_catalogued_source_under_docs_does_not_open_arbitrary_siblings(self):
        project=self.repo/'docs/example-app'
        project.mkdir(parents=True)
        (project.parent/'unrelated').mkdir()
        self.projects.append(dict(dir=str(project),category='project'))
        self.save_source()
        self.inspect()
        self.assertEqual(self.item(project)['rule'],'source')
        self.assertFalse(any(i['path'].endswith('/unrelated') for i in self.rows))

    def test_missing_registry_is_uncertainty_not_violation(self):
        with patch.object(reports,'ledger_view',side_effect=OSError):
            self.inspect()
        self.assertEqual(self.item(self.job)['status'],'verify')
        self.assertTrue(self.result['partial'])

    def test_disappearance_replacement_and_scope_changes(self):
        first = self.inspect()
        self.assertIsNone(first['previousAt'])
        self.job.rename(self.base/'job.moved')
        self.job.mkdir()
        self.inspect()
        self.assertEqual(self.item(self.job)['change'],'new')
        self.assertEqual(self.item(self.copy)['change'],'ongoing')
        self.assertEqual(self.result['changes']['fixed'],0)
        self.assertIn(str(self.job),[r['path'] for r in self.result['unseen']])
        self.assertTrue(all('item' not in r for r in self.result['unseen']))
        self.inspect()
        self.assertEqual(self.result['unseen'][0]['misses'],2)
        self.assertEqual(self.item(self.job)['origin'],'scan')
        saved = self.post(api.ROUTE,dict(action='directory-policy',previous=0,scopes=['workspace'],checks=[]))
        self.assertEqual(saved.status_code,202)
        self.assertTrue(read_json(self.state/'temporary-state.json')['requested'])
        self.assertFalse(self.snapshot()['directory']['current'])
        self.inspect()
        self.assertIsNone(self.result['previousAt'])
        self.assertEqual(set(i['area'] for i in self.rows),{'workspace'})
        self.assertIn(str(self.job), [i['path'] for i in self.inventory['rows']])

    def test_require_positive_evidence_and_complete_reports_for_fixed(self):
        old=dict(key='a',rule='registry',area='build',path='/path',status='issue')
        before=dict(partial=False,items=[old])
        for warnings,partial,expected in ((set(),False,1),({'unknown'},False,0),(set(),True,0)):
            before['partial']=partial
            changes,_=reports.compare([dict(old,status='ok')],before,42,warnings)
            self.assertEqual(changes['fixed'],expected)
        changes,_=reports.compare([dict(old,status='exception')],before,42,set())
        self.assertEqual(changes['fixed'],0)

    def test_get_cached_reports_never_scans(self):
        r = self.inspect()
        with patch.object(scan,'collect',side_effect=AssertionError),patch.object(observations.Metadata,'collect',side_effect=AssertionError):
            self.assertEqual(self.snapshot()['directory']['report'],r)
            status=self.client.get(api.ROUTE+'/reports')
            self.assertEqual(status.json['revision'],r['revision'])
            self.assertEqual(self.client.get(api.ROUTE+'/reports?revision='+r['revision']).json['report'],r)
            self.assertEqual(self.client.get(api.ROUTE+'/reports?revision='+'0'*32).status_code,404)
            for query in ('path=/etc','revision=../secrets','revision=&file=temporary'):
                self.assertEqual(self.client.get(api.ROUTE+'/reports?'+query).status_code,400)
        self.assertFalse((self.state/'temporary-state.json').exists())

    def test_policies_require_csrf_permission_cas_and_fixed_scopes(self):
        change = dict(action='directory-policy',previous=0,scopes=['build'],checks=['outputs'])
        self.assertEqual(self.post(api.ROUTE,change,csrf=False).status_code,403)
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=False)
        self.assertEqual(self.post(api.ROUTE,change).status_code,403)
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=True)
        for value in ([],['workspace','workspace'],['/data'],['/etc'],[42]):
            self.assertEqual(self.post(api.ROUTE,dict(change,scopes=value)).status_code,409)
        self.assertEqual(self.post(api.ROUTE,dict(change,path='/data')).status_code,400)
        self.assertEqual(self.post(api.ROUTE,dict(change,previous=False)).status_code,409)
        self.assertFalse((self.state/rules.POLICY).exists())
        self.assertEqual(self.post(api.ROUTE,change).status_code,202)
        self.assertEqual(self.post(api.ROUTE,change).status_code,409)
        atomic_json(self.state/'temporary-state.json',dict(started=int(time.time())))
        self.assertEqual(self.post(api.ROUTE,dict(change,previous=1,checks=[])).status_code,409)
        self.assertEqual(stat.S_IMODE((self.state/rules.POLICY).stat().st_mode),0o600)

    def test_on_demand_inspection_runs_through_scheduler_without_operations(self):
        when = int(time.time())+1800
        atomic_json(self.state/'temporary-state.json',dict(next=when))
        action = dict(action='directory-scan')
        self.assertEqual(self.post(api.ROUTE,action,csrf=False).status_code,403)
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=False)
        self.assertEqual(self.post(api.ROUTE,action).status_code,403)
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=True)
        self.assertEqual(self.post(api.ROUTE,action).status_code,202)
        self.assertEqual(self.post(api.ROUTE,action).status_code,409)
        with patch.object(api.subprocess,'Popen') as popen:
            proc = popen.return_value.__enter__.return_value
            proc.poll.return_value = proc.wait.return_value = 0
            api.schedule(self.state, False, None, operations=True)
            api.schedule(self.state, False, None, operations=True)
            self.assertEqual(popen.call_count,1)
            cmd = popen.call_args.args[0]
            self.assertTrue(cmd[2].endswith('workstation-run.py'))
            self.assertEqual(cmd[cmd.index('--wait')+1], '900')
            self.assertEqual(cmd[-1],'--inspect')
            self.assertNotIn('--operations',cmd)
        info = read_json(self.state/'temporary-state.json')
        self.assertEqual(info['next'],when)
        self.assertTrue(info['records'][0]['inspection'])
        with patch.object(scan,'references',return_value=({},set())), patch('reclaim.process') as reclaim, \
                patch('powerx_evidence.collect_registered') as sync, patch('resource_leases.finish_jobs') as finish:
            scan.collect(self.state,self.data,False,operations=True,inspection=True)
            reclaim.assert_not_called()
            sync.assert_not_called()
            finish.assert_not_called()
        self.assertTrue(self.snapshot()['directory']['current'])
        self.assertTrue(self.marker.is_file())

    def test_server_reports_same_remaining_wait_for_all_scan_actions(self):
        path = self.state/'temporary-state.json'
        now = int(time.time())
        atomic_json(path, dict(records=[dict(at=now-40)],next=now+7200))
        with patch.object(api.time,'time',return_value=now):
            self.assertEqual(self.snapshot()['status']['scanWait'],20)
            self.assertEqual(self.client.get(api.ROUTE+'/reports').json['scanWait'],20)
            for action in ('scan','directory-scan'):
                reply=self.post(api.ROUTE,dict(action=action))
                self.assertEqual(reply.status_code,409)
                self.assertIn('20 秒',reply.json['error'])
            self.assertNotIn('requested',read_json(path))
        with patch.object(api.time,'time',return_value=now+20):
            self.assertEqual(self.snapshot()['status']['scanWait'],0)
            self.assertEqual(self.post(api.ROUTE,dict(action='directory-scan')).status_code,202)
            self.assertEqual(read_json(path)['next'],now+7200)

    def test_queue_timeout_retries_inspection_once_without_advancing_normal_scan(self):
        path = self.state/'temporary-state.json'
        now = int(time.time())
        atomic_json(path, dict(next=now+7200, requested=now, inspection=True))
        with patch.object(api.subprocess, 'Popen') as popen, patch.object(api.time, 'time') as clock:
            proc = popen.return_value.__enter__.return_value
            proc.poll.return_value = proc.wait.return_value = 124
            clock.return_value = now
            api.schedule(self.state, False, None, operations=True)
            self.assertEqual(self.client.get(api.ROUTE+'/reports').json['inspectionRetry'], now+900)
            clock.return_value = now+899
            api.schedule(self.state, False, None, operations=True)
            self.assertEqual(popen.call_count, 1)
            clock.return_value = now+900
            api.schedule(self.state, False, None, operations=True)
            clock.return_value = now+1800
            api.schedule(self.state, False, None, operations=True)
            self.assertEqual(popen.call_count, 2)
            self.assertTrue(all(c.args[0][-1]=='--inspect' for c in popen.call_args_list))
            self.assertNotIn('inspectionRetry', read_json(path))
            self.assertEqual(read_json(path)['next'], now+7200)
            clock.return_value = now+7200
            api.schedule(self.state, False, None, operations=True)
            cmd = popen.call_args.args[0]
            self.assertEqual(cmd[cmd.index('--wait')+1], '120')
            self.assertEqual(cmd[-1], '--operations')

    def test_nearer_regular_scan_or_explicit_request_supersedes_inspection_retry(self):
        path = self.state/'temporary-state.json'
        now = int(time.time())
        with patch.object(api.subprocess, 'Popen') as popen:
            proc = popen.return_value.__enter__.return_value
            proc.poll.return_value = proc.wait.return_value = 124
            atomic_json(path, dict(next=now+300, requested=now, inspection=True))
            api.schedule(self.state, False, None, operations=True)
            self.assertNotIn('inspectionRetry', read_json(path))
            self.assertEqual(read_json(path)['next'], now+300)
            atomic_json(path, dict(next=now+7200, requested=now, inspectionRetry=now-5))
            proc.poll.return_value = proc.wait.return_value = 0
            api.schedule(self.state, False, None, operations=True)
            self.assertEqual(popen.call_args.args[0][-1], '--operations')
            self.assertNotIn('inspectionRetry', read_json(path))

    def test_slow_inspection_lock_and_feedback_match_only_this_inventory(self):
        start = int(time.time())-950
        path = self.state/'temporary-state.json'
        atomic_json(path, dict(started=start, inspecting=True, requested=False))
        self.assertEqual(self.post(api.ROUTE, dict(action='directory-scan')).status_code, 409)
        self.assertFalse(api.active(dict(started=start), int(time.time())))
        with database(self.state, write=True) as db:
            db.executemany("""INSERT INTO jobs(id,project,kind,source,status,created,reason)
                VALUES(?,?,'build',?,'waiting',?,?)""",
                [('stale','XDocker','inventory',start-1,'stale'), ('active','XDocker','inventory',start,'等待构建、打包或备份完成'),
                 ('unrelated','XDocker','ssh',start+1,'unrelated'), ('other','Other','inventory',start+2,'other')])
        status = self.snapshot()['status']
        self.assertEqual(status['phase'], 'waiting')
        self.assertEqual(status['reason'], '等待构建、打包或备份完成')
        self.assertNotIn('phase', read_json(path))
        with database(self.state, write=True) as db:
            db.execute("UPDATE jobs SET status='running', reason='' WHERE id='active'")
        self.assertEqual(self.client.get(api.ROUTE+'/reports').json['phase'], 'running')
        with database(self.state, write=True) as db:
            db.execute("UPDATE jobs SET status='done' WHERE id='active'")
        self.assertNotIn('phase', self.client.get(api.ROUTE+'/reports').json)

    def test_normal_job_request_is_not_downgraded_by_config_change(self):
        self.assertEqual(self.post(api.ROUTE,dict(action='scan')).status_code,202)
        self.assertEqual(self.post(api.ROUTE,dict(action='directory-policy',previous=0,
                                                 scopes=['build'],checks=[])).status_code,202)
        with patch.object(api.subprocess,'Popen') as popen:
            proc = popen.return_value.__enter__.return_value
            proc.poll.return_value = proc.wait.return_value = 0
            api.schedule(self.state,False,None,operations=True)
            self.assertEqual(popen.call_args.args[0][-1],'--operations')

    def test_exceptions_exact_identity_only_and_expiry(self):
        self.inspect()
        invalid=self.exception(self.item(self.legacy,'registry'))
        self.assertEqual(self.post(api.ROUTE,invalid).status_code,409)
        change = self.exception(self.item(self.legacy,'layout'))
        for days in (0,366,False,'7'):
            self.assertEqual(self.post(api.ROUTE,dict(change,days=days)).status_code,409)
        self.assertEqual(self.post(api.ROUTE,dict(change,revision='0'*32)).status_code,409)
        self.assertEqual(self.post(api.ROUTE,change).status_code,202)
        self.inspect()
        self.assertEqual(self.item(self.legacy,'layout')['status'],'exception')
        self.assertEqual(self.item(self.legacy,'registry')['status'],'issue')
        self.assertEqual(self.result['changes']['fixed'],0)
        saved = rules.policy(self.state)
        saved['exceptions'][0]['until']=int(time.time())-1
        atomic_json(self.state/rules.POLICY,saved)
        self.inspect()
        self.assertEqual(self.item(self.legacy,'layout')['status'],'issue')
        self.assertEqual(self.post(api.ROUTE,dict(action='directory-revoke',previous=1,key=change['key'])).status_code,202)
        self.assertFalse(rules.policy(self.state)['exceptions'])

    def test_cannot_approve_replaced_path_or_inherit_exception(self):
        self.inspect()
        change=self.exception(self.item(self.copy))
        moved=self.copy.parent/'.dataset-build.moved'
        self.copy.rename(moved)
        self.copy.mkdir()
        self.assertEqual(self.post(api.ROUTE,change).status_code,409)
        self.copy.rmdir()
        moved.rename(self.copy)
        self.assertEqual(self.post(api.ROUTE,change).status_code,202)
        self.copy.rename(moved)
        self.copy.mkdir()
        self.inspect()
        self.assertNotEqual(self.item(self.copy)['status'],'exception')

    def test_private_history_rotation_and_failed_publication(self):
        first=self.inspect()
        before=rules.index(self.state)
        with patch.object(rules,'atomic_json', side_effect=OSError('fixture write failure')):
            with self.assertRaises(OSError):
                rules.save_snapshot(self.state,dict(first,revision='f'*32),before)
        self.assertEqual(rules.snapshot(self.state,rules.index(self.state)),first)
        for n in range(1,36):
            rules.save_snapshot(self.state,dict(first,revision=format(n,'032x')),rules.index(self.state))
        history=rules.index(self.state)
        self.assertEqual(len(history),30)
        self.assertNotIn(first['revision'],[i['revision'] for i in history])
        self.assertEqual(len(list(self.state.glob('directory-report-*.json'))),31)
        for record in history:
            self.assertEqual(rules.snapshot(self.state,history,record['revision'])['revision'],record['revision'])
        for path in self.state.glob('directory-*.json'):
            self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o600)
        with patch.object(reports,'publish',side_effect=OSError):
            with patch.object(scan,'references',return_value=({},set())):
                scan.collect(self.state,self.data,False)
        self.assertFalse(self.snapshot()['directory']['current'])
        self.assertTrue(self.snapshot()['directory']['failed'])
        self.assertTrue(self.file.is_file())
