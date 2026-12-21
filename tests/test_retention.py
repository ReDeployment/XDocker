"""Retention tests use an isolated registry and disposable files. No host services are started."""
from collections import defaultdict
import json
import os
from pathlib import Path
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

import test_admin
import reclaim
import retention
import resource_leases as leases
import temporary_resources as api
import temporary_scan as scan
from host_metrics import atomic_json


class RetentionTests(unittest.TestCase):
    setUp = test_admin.AdminTests.setUp
    post = test_admin.AdminTests.post
    login = test_admin.AdminTests.login

    def prepare(self):
        self.login()
        self.app.config.update(NATIVE_MODE=True,NATIVE_OPERATIONS_ENABLED=True)
        self.state = self.root/'state/workstation'
        self.state.mkdir(mode=0o700)
        (self.state/'enabled').touch()
        self.data = self.root/'data'
        self.base = self.data/'runtime'/('home-build-'+str(os.getuid()))
        self.base.mkdir(mode=0o700,parents=True)
        self.owner = dict(id='b'*32,project='demo',source='agent')
        self.now = int(time.time())
        self.refs = defaultdict(set)
        self.warnings = set()
        self.jobs = {}
        self.mounts = set()
        observer = patch.object(reclaim,'references',return_value=(self.refs,self.mounts))
        observer.start()
        self.addCleanup(observer.stop)

    def allocate(self, category='scratch', outcome='done', live=False, name='one.tmp'):
        with patch.object(reclaim,'current_job',return_value=self.owner),patch.object(
                    leases,'current_job',return_value=self.owner):
            item = reclaim.allocate(self.state,self.base,category,'fixture','f'*40)
        self.rid = item['resource_id']
        self.job = Path(item['path']).parent
        self.file = self.job/'tmp'/name
        self.file.write_text('disposable')
        for path in (self.job,self.job/'tmp',self.job/'.home-task.json',self.file):
            os.utime(path,(self.now-2,self.now-2))
        when = self.now-1
        with leases.registry(self.state,write=True) as db:
            if not live:
                db.execute('UPDATE leases SET released=?,outcome=? WHERE resource=?',(when,outcome,self.rid))
        self.jobs[self.owner['id']] = dict(self.owner,status='running' if live else outcome,ended=None if live else when)
        return self.job

    def collect(self, offset=0):
        with patch('time.time',return_value=self.now+offset):
            report = scan.Inventory(self.data,{},self.jobs,self.refs,self.mounts,self.warnings).run()
            reclaim.process(self.state,self.base,report,True)
            atomic_json(self.state/'temporary.json',report)
            self.report = report
        with patch.object(api,'time',SimpleNamespace(time=lambda:self.now+offset)):
            return self.client.get(api.ROUTE).json

    def preview(self, ids=None):
        self.ids = ids or [r['id'] for r in self.report['rows']]
        self.selection = dict(revision=self.report['revision'], ids=self.ids)
        reply = self.post(api.ROUTE,dict(self.selection,action='preview'))
        self.assertEqual(reply.status_code,200,reply.json)
        return reply.json

    def decision(self, token, choice='isolate', **changes):
        data = dict(self.selection,action='decide',token=token,decision=choice,days=7,
                    owner='maintainer',reason='fixture-only')
        return self.post(api.ROUTE,{**data,**changes})

    def case(self):
        result = self.client.get(api.ROUTE).json
        return result['reviews']['cases'][0]

    def request_case(self, op, c=None):
        c = c or self.case()
        return self.post(api.ROUTE,dict(action='case',operation=op,id=c['id'],version=c['version']))

    def isolate(self):
        self.allocate()
        self.collect()
        result = self.preview()
        self.assertTrue(result['items'][0]['eligible'],result)
        self.assertEqual(self.decision(result['token']).status_code,202)
        self.assertTrue(self.file.exists())
        self.collect()
        case = self.case()
        self.assertEqual(case['status'],'isolated',case)
        self.assertFalse(self.job.exists())
        self.assertTrue((Path(case['isolated'])/'tmp/one.tmp').exists())
        return case

    def test_isolation_is_not_job_removal(self):
        self.prepare()
        self.isolate()
        with patch.object(leases,'current_job',return_value=self.owner):
            with self.assertRaises(ValueError):
                leases.complete_job(self.state,self.base,self.rid)
            leases.finish_jobs(self.state,self.base,self.owner['id'])
        with patch.object(leases,'current_job',return_value=dict(project='XDocker',source='inventory')):
            leases.finish_jobs(self.state,self.base)
        with leases.registry(self.state) as db:
            self.assertIsNone(db.execute('SELECT removed FROM resources WHERE id=?',(self.rid,)).fetchone()[0])
        self.assertEqual(self.case()['status'],'isolated')

    def test_manual_restore_no_data_loss(self):
        self.prepare()
        c = self.isolate()
        self.assertEqual(self.request_case('purge').status_code,409)
        self.assertEqual(self.request_case('restore').status_code,202)
        self.assertEqual(self.request_case('restore',c).status_code,409)
        self.collect()
        self.assertEqual(self.case()['status'],'retain',self.case())
        self.assertEqual(self.file.read_text(),'disposable')
        self.assertFalse(Path(c['isolated']).exists())
        self.assertFalse(self.preview()['items'][0]['eligible'])

    def test_manual_purge_following_second_check(self):
        self.prepare()
        c = self.isolate()
        with patch.object(api,'time',SimpleNamespace(time=lambda:self.now+90000)):
            self.assertEqual(self.request_case('purge').status_code,202)
        self.collect(90000)
        self.assertEqual(self.case()['status'],'removed',self.case())
        self.assertFalse(Path(c['isolated']).exists())
        with leases.registry(self.state) as db:
            self.assertEqual(db.execute('SELECT removed FROM resources WHERE id=?',(self.rid,)).fetchone()[0],
                             self.now+90000)

    def test_manual_hold_historical_and_close(self):
        self.prepare()
        old = self.base/'job.legacy'
        old.mkdir()
        (old/'source.go').write_text('keep')
        self.collect()
        result = self.preview()
        self.assertFalse(result['items'][0]['eligible'])
        self.assertEqual(self.decision(result['token']).status_code,409)
        self.assertEqual(self.decision(result['token'],'project',owner='').status_code,409)
        self.assertEqual(self.decision(result['token'],'project').status_code,200)
        self.assertEqual(self.case()['owner'],'maintainer')
        self.assertEqual(self.request_case('close').status_code,409)
        self.assertTrue((old/'source.go').exists())
        old.rename(self.data/'saved')
        self.assertEqual(self.request_case('close').status_code,200)
        self.assertEqual(self.case()['status'],'closed')
        self.assertTrue((self.data/'saved/source.go').exists())

    def test_identity_change_and_no_partial_batch(self):
        self.prepare()
        self.allocate()
        old = self.base/'job.legacy'
        old.mkdir()
        self.collect()
        tok = self.preview()['token']
        self.assertEqual(self.decision(tok).status_code,409)
        self.assertFalse(self.client.get(api.ROUTE).json['reviews']['cases'])
        old.rename(self.data/'backup')
        old.mkdir()
        self.assertEqual(self.decision(tok,'retain').status_code,409)
        self.assertFalse(self.client.get(api.ROUTE).json['reviews']['cases'])

    def test_single_use_stale_token_read_only_and_cancel(self):
        self.prepare()
        self.allocate()
        self.collect()
        tok = self.preview()['token']
        with patch('time.time',return_value=self.now+301):
            self.assertEqual(self.decision(tok,'project').status_code,409)
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=False)
        self.assertNotIn('token',self.preview())
        self.assertEqual(self.decision(tok).status_code,403)
        self.app.config.update(NATIVE_OPERATIONS_ENABLED=True)
        self.assertEqual(self.decision(tok).status_code,202)
        self.assertEqual(self.decision(tok).status_code,409)
        self.assertEqual(self.request_case('cancel').status_code,200)
        self.collect()
        self.assertTrue(self.file.exists())
        self.assertEqual(self.case()['status'],'retain')

    def test_guard_against_mutation_links_and_mounted_paths(self):
        self.prepare()
        self.allocate()
        self.collect()
        self.assertEqual(self.decision(self.preview()['token']).status_code,202)
        self.file.write_text('changed even though the parent is unchanged')
        self.collect()
        self.assertEqual(self.case()['status'],'blocked')
        self.assertTrue(self.file.exists())
        secret = self.data/'secret'
        secret.write_text('preserve')
        self.file.unlink()
        self.file.symlink_to(secret)
        self.collect(9*scan.DAY)
        self.assertNotIn('seal',self.report['rows'][0])
        self.file.unlink()
        os.link(secret,self.file)
        self.collect(10*scan.DAY)
        self.assertNotIn('seal',self.report['rows'][0])
        self.file.unlink()
        self.file.write_text('ok')
        self.refs[self.file].add('服务引用')
        self.mounts.add(self.job/'tmp')
        self.collect()
        self.assertFalse(self.preview()['items'][0]['eligible'])
        self.assertEqual(secret.read_text(),'preserve')

    def test_live_lease_and_incomplete_observation(self):
        self.prepare()
        self.allocate(live=True)
        self.collect()
        self.assertFalse(self.preview()['items'][0]['eligible'])
        with leases.registry(self.state,write=True) as db:
            db.execute("UPDATE leases SET released=?,outcome='done'",(self.now,))
        self.jobs.clear()
        self.warnings.add('部分同用户进程不可见')
        self.collect()
        self.assertFalse(self.preview()['items'][0]['eligible'])
        self.warnings.clear()
        self.collect()
        self.assertTrue(self.preview()['items'][0]['eligible'])
        self.assertEqual(self.decision(self.preview()['token']).status_code,202)
        self.refs[self.file].add('进程引用')
        self.collect()
        self.assertEqual(self.case()['status'],'blocked')
        self.assertTrue(self.file.exists())

    def test_policy_minimum_conflict_and_no_web_enable(self):
        self.prepare()
        self.collect()
        payload = dict(action='policy',previous=0,values=dict(retention.MINIMUM))
        for key,value in retention.MINIMUM.items():
            self.assertEqual(self.post(api.ROUTE,dict(payload,values=dict(payload['values'],**{key:value-1}))).status_code,409)
        self.assertEqual(self.post(api.ROUTE,dict(payload,automatic=True)).status_code,400)
        result = self.post(api.ROUTE,payload)
        self.assertEqual(result.status_code,200,result.json)
        self.assertFalse(result.json['policy']['automatic'])
        self.assertEqual(self.post(api.ROUTE,payload).status_code,409)

    def test_auto_only_future_disposable_and_not_manual_or_failed_too_soon(self):
        self.prepare()
        old = self.allocate()
        self.collect(8*scan.DAY)
        self.assertTrue(old.is_dir())
        with patch('time.time',return_value=self.now+5):
            retention.change_policy(self.state,0,automatic=True)
        self.owner = dict(self.owner,id='c'*32)
        with patch('time.time',return_value=self.now+10):
            new = self.allocate(outcome='failed')
        self.collect(3600)
        self.assertTrue(new.is_dir())
        self.collect(2*scan.DAY)
        self.assertFalse(new.exists())
        self.assertTrue(old.exists())
        self.assertEqual(self.case()['mode'],'auto')
        self.collect(4*scan.DAY)
        self.assertEqual(self.case()['status'],'removed',self.case())
        self.assertTrue(old.is_dir())

    def test_media_report_and_pending_rollback(self):
        self.prepare()
        self.allocate('media',name='page.png')
        self.owner = dict(self.owner,id='d'*32)
        self.allocate('report',name='tests.xml')
        d = self.collect(4*scan.DAY)
        self.assertEqual([r['category'] for r in d['report']['rows'] if r['eligible']],['media'])
        d = self.collect(8*scan.DAY)
        self.assertEqual(len([r for r in d['report']['rows'] if r['eligible']]),2)
        self.assertFalse(d['reviews']['cases'])

    def test_failure_and_payload_deadlines_use_the_later_time(self):
        config = dict(retention.MINIMUM, failedHours=240)
        job = dict(status='failed', ended=120)
        for kind, category, days in [('job','media',3), ('job','report',7), ('artifact',None,7)]:
            with self.subTest(kind=kind, category=category):
                row = dict(kind=kind,category=category,modified=100,job=job)
                self.assertEqual(retention.retention_due(row,config),120+10*scan.DAY)
                self.assertEqual(retention.retention_due(row,retention.MINIMUM),120+days*scan.DAY)
                self.assertEqual(retention.retention_due(dict(row,modified=240),config),240+10*scan.DAY)
                done = dict(row,job=dict(job,status='done'))
                self.assertEqual(retention.retention_due(done,config),120+days*scan.DAY)

    def test_extended_failure_period_prevents_early_isolation(self):
        self.prepare()
        with patch('time.time',return_value=self.now-100):
            retention.change_policy(self.state,0,automatic=True)
        retention.change_policy(self.state,1,dict(retention.MINIMUM,failedHours=240))
        self.allocate('media',outcome='failed',name='failure.png')
        report = self.collect(4*scan.DAY)
        r = report['report']['rows'][0]
        self.assertFalse(r['eligible'])
        self.assertEqual(r['reviewAt'],self.now-1+10*scan.DAY)
        self.assertFalse(report['reviews']['cases'])
        self.assertTrue(self.file.exists())
        self.collect(10*scan.DAY)
        self.assertEqual(self.case()['status'],'isolated')

    def test_extended_hold_blocks_purge_but_allows_verified_restore(self):
        self.prepare()
        with patch('time.time',return_value=self.now-100):
            retention.change_policy(self.state,0,automatic=True)
        self.allocate('media',name='screen.png')
        self.collect(4*scan.DAY)
        retention.change_policy(self.state,1,automatic=False)
        retention.change_policy(self.state,2,dict(retention.MINIMUM,mediaDays=14))
        c = self.case()
        self.assertEqual(c['status'],'isolated')
        self.assertEqual(c['due'],self.now-1+14*scan.DAY)
        staged = Path(c['isolated'])/'tmp/screen.png'
        with patch.object(api,'time',SimpleNamespace(time=lambda:self.now+6*scan.DAY)):
            self.assertEqual(self.request_case('purge',c).status_code,409)
            self.assertEqual(self.request_case('restore',c).status_code,202)
        self.refs[staged].add('进程引用')
        self.collect(6*scan.DAY)
        self.assertTrue(staged.exists())
        self.assertEqual(self.case()['status'],'isolated')
        self.refs.clear()
        with patch.object(api,'time',SimpleNamespace(time=lambda:self.now+6*scan.DAY+1)):
            self.assertEqual(self.request_case('restore').status_code,202)
        self.collect(6*scan.DAY+2)
        self.assertFalse(staged.exists())
        self.assertEqual(self.case()['status'],'retain')
        self.assertEqual(self.file.read_text(),'disposable')

    def test_auto_purge_rechecks_updated_retention_after_isolation(self):
        self.prepare()
        with patch('time.time',return_value=self.now-100):
            retention.change_policy(self.state,0,automatic=True)
        self.allocate('media',outcome='failed',name='failure.png')
        self.collect(4*scan.DAY)
        retention.change_policy(self.state,1,dict(retention.MINIMUM,failedHours=240))
        self.jobs.clear()  # The independent resource ledger outlives the scheduler record.
        self.collect(6*scan.DAY)
        c = self.case()
        self.assertEqual(c['status'],'isolated')
        self.assertEqual(c['mode'],'auto')
        self.assertEqual(c['due'],self.now-1+10*scan.DAY)
        self.assertTrue((Path(c['isolated'])/'tmp/failure.png').exists())
        self.collect(10*scan.DAY)
        self.assertEqual(self.case()['status'],'removed')
        self.assertIsNone(self.case()['due'])

    def test_policy_extension_after_queueing_is_checked_before_purge(self):
        self.prepare()
        with patch('time.time',return_value=self.now-100):
            retention.change_policy(self.state,0,automatic=True)
        self.allocate('report',name='output.xml')
        self.collect(8*scan.DAY)
        c = self.case()
        with patch.object(api,'time',SimpleNamespace(time=lambda:self.now+10*scan.DAY)):
            self.assertEqual(self.request_case('purge',c).status_code,202)
        retention.change_policy(self.state,1,dict(retention.MINIMUM,reportDays=30))
        self.collect(10*scan.DAY)
        self.assertEqual(self.case()['status'],'isolated')
        self.assertEqual(self.case()['mode'],'manual')
        self.assertEqual(self.case()['due'],self.now-1+30*scan.DAY)
        self.assertTrue((Path(c['isolated'])/'tmp/output.xml').exists())

    def test_restart_after_atomic_move_rechecks_without_deletion(self):
        self.prepare()
        c = self.isolate()
        with leases.registry(self.state,write=True) as db:
            db.execute("UPDATE review_cases SET status='working',queued='isolate',isolated_at=NULL")
        self.collect()
        self.assertEqual(self.case()['status'],'isolated')
        self.assertTrue((Path(c['isolated'])/'tmp/one.tmp').exists())
        with leases.registry(self.state,write=True) as db:
            db.execute("UPDATE review_cases SET status='working',queued='purge'")
        self.job.mkdir(mode=0o700)
        self.collect()
        self.assertEqual(self.case()['status'],'uncertain')
        self.assertTrue(self.job.is_dir())
        self.assertTrue((Path(c['isolated'])/'tmp/one.tmp').exists())

    def test_auto_disabled_while_quarantined_and_cannot_adopt_existing_tree(self):
        self.prepare()
        with patch('time.time',return_value=self.now-100):
            retention.change_policy(self.state,0,automatic=True)
        self.allocate()
        imitation = self.base/'job.imitation'
        imitation.mkdir(mode=0o700)
        (imitation/'tmp').mkdir(mode=0o700)
        record = json.loads((self.job/reclaim.MARKER).read_bytes())
        (imitation/reclaim.MARKER).write_text(json.dumps(dict(record,path=str(imitation))))
        self.collect(1)
        case = self.case()
        self.assertEqual(case['status'],'isolated')
        retention.change_policy(self.state,1,automatic=False)
        self.collect(10*scan.DAY)
        self.assertEqual(self.case()['status'],'isolated')
        self.assertTrue(Path(case['isolated']).exists())
        self.assertTrue(imitation.exists())

    def test_unsafe_payload_no_eligibility(self):
        self.prepare()
        self.allocate()
        for name in ('service.db','app.py','source.go','keep.part.log','token.log','password.tmp','secret.tmp'):
            test = self.file.parent/name
            test.write_text('sample')
            self.collect()
            self.assertFalse(self.preview()['items'][0]['eligible'])
            test.unlink()
        self.file.chmod(0o700)
        self.collect()
        self.assertFalse(self.preview()['items'][0]['eligible'])

    def test_retention_hints_conservative(self):
        self.prepare()
        old = self.base/'job.historical'
        old.mkdir()
        (old/'data.dump').touch()
        part = old/'data.part'
        part.touch()
        os.utime(part,(self.now-90000,self.now-90000))
        for i in range(6):
            (self.data/'runtime/Example/releases'/str(i)).mkdir(parents=True)
        rows = self.collect()['report']['rows']
        entry = next(r for r in rows if r['path']==str(old))
        self.assertEqual(entry['partialAt'],self.now-3600)
        self.assertIn('14',entry['archive'])
        self.assertEqual(sum(any(k.startswith('近期发布') for k in r['risks']) for r in rows),5)
        self.assertTrue(all(r['status']=='hold' and not r['eligible'] for r in rows))

    def test_verified_queue_identity_required(self):
        self.prepare()
        with scan.database(self.state,init=True):
            pass
        with patch('resource_leases.current_job',return_value=dict(source='other',project='XDocker')), \
             patch.object(scan,'references',return_value=(self.refs,self.mounts)), \
             patch.object(reclaim,'process') as process:
            scan.collect(self.state,self.data,True,operations=True)
            process.assert_not_called()
        with patch('resource_leases.current_job',return_value=dict(source='inventory',project='XDocker')), \
             patch.object(scan,'references',return_value=(self.refs,self.mounts)), \
             patch.object(reclaim,'process') as process:
            scan.collect(self.state,self.data,True,operations=True)
            process.assert_called_once()
