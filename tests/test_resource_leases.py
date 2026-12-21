"""No services or external paths. The scheduler and scopes are local fixtures."""
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import xdocker_build_node as node

import resource_leases as leases
import workstation_resources as bridge
import temporary_scan as scan
from temporary_resources import preview
from temporary_scan import fingerprint
from workstation import database


class LeaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name).resolve()
        self.base = self.state/'runtime'
        self.base.mkdir(mode=0o700)
        self.cache = self.base/'go-cache'
        self.cache.mkdir(mode=0o700)
        self.owner = dict(id='a'*32, project='PowerX', source='terminal')
        self.user = dict(id='b'*32, project='Example', source='ci')
        self.now = int(time.time())
        with database(self.state, init=True) as db:
            for job in (self.owner, self.user):
                db.execute("INSERT INTO jobs(id,project,source,status,scope) VALUES(?,?,?,'running',?)",
                           (job['id'],job['project'],job['source'],'/xdockerwork.slice/xdjob-'+job['id']+'.scope'))
        self.mock = patch.object(leases, 'current_job', return_value=self.owner)
        self.current = self.mock.start()
        self.addCleanup(self.mock.stop)

    def make(self, kind='job'):
        path = self.base/('job.one' if kind == 'job' else 'artifacts-one')
        path.mkdir(mode=0o700)
        data = dict(project='PowerX', job_id=self.owner['id'], uid=os.getuid(), tool_id='t1',
                    sha256='0'*64, secret='never-export-this')
        key, name = ('workspace','.home-task.json') if kind == 'job' else ('destination','.xdocker-receipt.json')
        data[key] = str(path)
        (path/name).write_text(json.dumps(data))
        return path

    def view(self, rows=None, now=None):
        return leases.ledger_view(self.state, rows or [], now or int(time.time()))['entries']

    def run_worker(self, busy, code=0):
        key = self.owner['id']
        meta = dict(revision='a'*40, branch='feat/test', sha256='0'*64, files=1, size=2,
                    project='PowerX', source='terminal', kind='test', scope='.', command=['mock'])
        def unpack(stream, manifest, src):
            (src.parent/'output/result.txt').write_text('ok')
        with (patch.dict(os.environ, XDOCKER_JOB_ID=key),
              patch.object(Path, 'read_text', return_value='0::/xdockerwork.slice/xdjob-'+key+'.scope'),
              patch.object(node,'locations',return_value=(self.state,self.base)),
              patch.object(node,'metadata',return_value=meta),
              patch.object(node,'unpack',side_effect=unpack),
              patch.object(node.signal,'signal'), patch.object(node.sp,'Popen') as proc,
              patch.object(node,'referenced',return_value=busy)):
            proc.return_value.wait.return_value = code
            return node.worker('PowerX','test','terminal')

    def test_worker_registers_before_work_and_records_only_confirmed_cleanup(self):
        self.assertEqual(self.run_worker(False),0)
        resources = {r['kind']: r for r in self.view()}
        self.assertEqual(set(resources),{'job','artifact','cache'})
        self.assertTrue(resources['job']['removed'])
        self.assertFalse(Path(resources['job']['path']).exists())
        self.assertTrue((Path(resources['artifact']['path'])/'result.txt').exists())
        self.assertTrue(self.cache.is_dir())

    def test_failed_worker_tracks_outputs_preserves_failure_and_does_not_claim_removal(self):
        import temporary_tracking as tracking
        self.assertEqual(self.run_worker(False,23),23)
        job = next(r for r in self.view() if r['kind']=='job')
        self.assertIsNone(job['removed'])
        self.assertTrue((Path(job['path'])/'output/result.txt').is_file())
        file = tracking.history(self.state,dict(q='result.txt'))['items'][0]
        self.assertEqual(file['job'],self.owner['id'])
        self.assertEqual(file['origin'],'job')
        self.assertIsNone(file['ended'])
        snapshot = tracking.history(self.state,dict(scope='registry',q=job['resource']))
        self.assertEqual(snapshot['total'],1)
        self.assertEqual(snapshot['items'][0]['path'],job['path'])

    def test_tracking_index_outage_does_not_break_authoritative_registration(self):
        import temporary_tracking as tracking
        tracking.start(self.state)
        job = self.make()
        with patch.object(tracking,'registration',side_effect=OSError('blocked')):
            rid = leases.register(self.state,self.base,'job',job)
        self.assertEqual(self.view()[0]['resource'],rid)
        self.assertEqual(tracking.history(self.state,dict(scope='registry'))['total'],1)

    def test_worker_external_reference_keeps_workspace(self):
        self.assertEqual(self.run_worker(True),125)
        resources = {r['kind']: r for r in self.view()}
        self.assertEqual(set(resources),{'job','cache'})
        self.assertFalse(resources['job']['removed'])
        self.assertTrue((Path(resources['job']['path'])/'output/result.txt').exists())

    def framework_job(self):
        slot = 'c'*64
        path = self.base/('job.'+slot)
        path.mkdir(mode=0o700)
        st = path.stat()
        data = dict(path=str(path), uid=os.getuid(), xdocker_job_id=self.owner['id'],
                    project=self.owner['project'], task_id=slot, execution_id=str(uuid.uuid4()),
                    purpose='publisher-native',identity=f'{st.st_dev}:{st.st_ino}')
        marker = path/'.home-task.json'
        marker.write_text(json.dumps(data))
        marker.chmod(0o600)
        return path, marker, data

    def observer(self, snapshot=False):
        return bridge.Observer(self.state,self.base,'/test',self.owner['id'],self.owner['project'],snapshot)

    def test_verified_framework_receipt_and_source_update(self):
        observer = self.observer()
        path, marker, data = self.framework_job()
        with patch.object(bridge,'locked_files',return_value=[(path,path.stat())]):
            observer.collect()
            data['source_sha256'] = '1'*64
            marker.write_text(json.dumps(data))
            observer.collect()
            observer.collect()
        rows = self.view()
        self.assertEqual(sorted(r['kind'] for r in rows),['cache','job'])
        row = next(r for r in rows if r['kind']=='job')
        self.assertEqual(row['revision'],data['source_sha256'])
        self.assertEqual(row['tool'],data['execution_id'])
        with scan.directory(path) as fd:
            self.assertEqual(scan.receipt(fd,path,{self.owner['id']:self.owner})[0],self.owner)
        # The external tool, never XDocker, owns removal.
        marker.unlink()
        path.rmdir()
        observer.collect(final=True)
        self.assertTrue(next(r for r in self.view() if r['kind']=='job')['removed'])
        # Same deterministic path in a new execution, different resource identity.
        _, _, new = self.framework_job()
        observer.collect(final=True)
        self.assertEqual(len({r['resource'] for r in self.view() if r['kind']=='job'}),2)
        self.assertNotEqual(new['execution_id'],data['execution_id'])

    def test_complete_job_is_exclusive_idempotent_and_does_not_release_the_lease(self):
        path, marker, _ = self.framework_job()
        rid = leases.register(self.state,self.base,'job',path)
        other = leases.register(self.state,self.base,'cache',self.cache)
        artifact = leases.register(self.state,self.base,'artifact',self.make('artifact'))
        for resource in (rid, other, artifact, 'f'*32):
            with self.assertRaises(ValueError):
                leases.complete_job(self.state,self.base,resource)
        marker.unlink()
        path.rmdir()
        path.symlink_to(self.base/'nonexistent')
        with self.assertRaises(ValueError):
            leases.complete_job(self.state,self.base,rid)
        path.unlink()
        self.current.return_value = self.user
        with self.assertRaises(ValueError):
            leases.complete_job(self.state,self.base,rid)
        self.current.return_value = self.owner
        with patch.object(leases.time,'time',return_value=self.now):
            self.assertEqual(leases.complete_job(self.state,self.base,rid),rid)
        self.framework_job()
        new = leases.register(self.state,self.base,'job',path)
        with patch.object(leases.time,'time',return_value=self.now+10):
            self.assertEqual(leases.complete_job(self.state,self.base,rid),rid)
        rows = {r['resource']:r for r in self.view()}
        self.assertNotEqual(new,rid)
        self.assertEqual(rows[rid]['removed'],self.now)
        self.assertEqual(rows[rid]['active'],1)
        self.assertIsNone(rows[new]['removed'])
        self.assertTrue(path.exists())

    def test_finish_short_or_preexisting_slots_never_seen(self):
        observer = self.observer()
        for preexisting in (False,True):
            path, marker, _ = self.framework_job()
            if preexisting:
                observer = self.observer()
            leases.register(self.state,self.base,'job',path)
            marker.unlink()
            path.rmdir()
            self.current.return_value = self.user
            leases.finish_jobs(self.state,self.base,self.user['id'])
            self.assertEqual(sum(not r['removed'] for r in self.view()),1)
            self.current.return_value = self.owner
            observer.collect(final=True)
            self.assertTrue(all(r['removed'] for r in self.view()))
            self.assertFalse(observer.seen)
        self.assertEqual(len(self.view()),2)

    def test_interrupted_cleanup_only_reconciles_released_missing_job_from_inventory(self):
        path = self.make()
        leases.register(self.state,self.base,'job',path)
        (path/'.home-task.json').unlink()
        path.rmdir()
        with self.assertRaises(ValueError):
            leases.finish_jobs(self.state,self.base)
        self.current.return_value = dict(self.user,project='XDocker',source='inventory')
        leases.finish_jobs(self.state,self.base)
        self.assertFalse(self.view()[0]['removed'])
        with database(self.state,write=True) as db:
            db.execute("UPDATE jobs SET status='interrupted',ended=?",(self.now,))
        with patch.object(leases,'occupied',return_value=False):
            leases.reconcile(self.state)
        self.make()
        leases.finish_jobs(self.state,self.base)
        self.assertFalse(self.view()[0]['removed'])
        (path/'.home-task.json').unlink()
        path.rmdir()
        leases.finish_jobs(self.state,self.base)
        self.assertTrue(self.view()[0]['removed'])

    def test_registered_framework_source_no_longer_opens_the_slot(self):
        observer = self.observer()
        path, marker, data = self.framework_job()
        marker.write_text(json.dumps(dict(data,source_sha256='f'*64)))
        observer.collect(final=True)
        with patch.object(bridge,'directory',wraps=scan.directory) as opened:
            observer.collect(final=True)
            self.assertNotIn(path,[c.args[0] for c in opened.call_args_list])

    def test_old_slots_conflicts_and_malformed_receipts_not_claimed(self):
        watcher = self.observer()
        path, marker, data = self.framework_job()
        self.observer().collect(final=True)
        for change in [dict(identity='0:1'),dict(project='Other'),dict(task_id='f'*64),
                       dict(xdocker_job_id='f'*32),dict(job_id='f'*32),dict(source_sha256='bad'),
                       dict(execution_id='not-an-id'),dict(uid=os.getuid()+1)]:
            marker.write_text(json.dumps({**data,**change}))
            watcher.collect(final=True)
            with self.assertRaises(ValueError):
                leases.register(self.state,self.base,'job',path)
        marker.write_text(json.dumps(data))
        marker.chmod(0o644)
        watcher.collect(final=True)
        self.assertFalse(self.view())
        self.assertTrue(marker.exists())

    def test_framework_inside_snapshot_keeps_one_budget_and_one_reference(self):
        observer = self.observer(True)
        self.make()
        path, _, _ = self.framework_job()
        rid = leases.register(self.state,self.base,'job',path)
        observer.collect(final=True)
        self.assertEqual([(r['resource'],r['job']) for r in self.view()],[(rid,self.owner['id'])])

    def test_container_build_does_not_claim_host_cache(self):
        observer = self.observer()
        path, marker, data = self.framework_job()
        marker.write_text(json.dumps(dict(data,purpose='publisher-container')))
        with patch.object(bridge,'locked_files',return_value=[(path,path.stat())]):
            observer.collect()
        self.assertEqual([r['kind'] for r in self.view()],['job'])

    def test_non_framework_receipt_and_snapshot_boundary(self):
        observer, snapshot = self.observer(), self.observer(True)
        path = self.make()
        self.make('artifact')
        snapshot.collect(final=True)
        self.assertFalse(self.view())
        observer.collect(final=True)
        self.assertEqual(sorted(r['kind'] for r in self.view()),['artifact','job'])
        path.rename(self.base/'other')
        path.symlink_to(self.base/'other')
        observer.collect(final=True)
        self.assertTrue(all(not r['removed'] for r in self.view()))

    @unittest.skipUnless(sys.platform=='linux','Linux lock evidence')
    def test_real_lock_same_group_only(self):
        core = self.base/'powerx-core'
        core.mkdir(mode=0o700)
        (core/'go-cache').mkdir(mode=0o700)
        lock = core/'build.lock'
        lock.touch(mode=0o600)
        group = Path('/proc/self/cgroup').read_text().strip().split('::')[-1]
        observer = self.observer(True)
        observer.scope = group
        mock = self.state/'groups'
        folder = mock/group.lstrip('/')
        folder.mkdir(parents=True)
        with patch.object(bridge,'CGROOT',mock), subprocess.Popen(
                ['bash','-ec','exec 9<"$1"; flock -s 9; echo ready; read -r line','guard',str(lock)],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as child:
            try:
                self.assertEqual(child.stdout.readline().strip(),'ready')
                (folder/'cgroup.procs').write_text(str(child.pid))
                observer.collect()
                other = mock/'foreign'
                other.mkdir()
                (other/'cgroup.procs').write_text(str(child.pid))
                self.assertFalse(list(bridge.locked_files('/foreign')))
            finally:
                child.communicate('\n',timeout=3)
        self.assertEqual([r['path'] for r in self.view()],[str(core/'go-cache')])

    def test_coverage_from_all_leases_not_ui_window(self):
        with database(self.state,write=True) as db:
            db.execute("UPDATE jobs SET started=?, kind='test'",(self.now,))
            db.execute("INSERT INTO jobs(id,started) VALUES('old',?)",(self.now-90000,))
        leases.register(self.state,self.base,'cache',self.cache)
        leases.register(self.state,self.base,'job',self.make())
        with leases.registry(self.state,write=True) as db:
            db.execute('UPDATE leases SET released=?',(self.now,))
            db.executemany("INSERT INTO leases VALUES('fixture',?,'app','cli',?,?,?,NULL)",
                           ((str(i),self.now+1,self.now+1,self.now+1) for i in range(501)))
        data = leases.task_coverage(self.state,self.now)
        self.assertEqual({r['id']:sorted(r['kinds']) for r in data['tasks']},
                         {self.owner['id']:['cache','job'],self.user['id']:[]})
        self.assertFalse(data['limited'])

    def test_no_job_spoofing(self):
        self.mock.stop()
        with patch.dict(os.environ, XDOCKER_JOB_ID=self.owner['id']):
            with self.assertRaises(ValueError):
                leases.register(self.state, self.base, 'cache', self.cache)
            with patch.object(Path, 'read_text', return_value='0::/xdockerwork.slice/xdjob-'+self.owner['id']+'.scope'):
                self.assertEqual(leases.current_job(self.state), self.owner)
                with database(self.state, write=True) as db:
                    db.execute("UPDATE jobs SET status='waiting'")
                with self.assertRaises(ValueError):
                    leases.current_job(self.state)

    def test_shared_cache_and_explicit_return(self):
        rid = leases.register(self.state,self.base,'cache',self.cache)
        self.assertEqual(leases.register(self.state,self.base,'cache',self.cache),rid)
        self.current.return_value = self.user
        with self.assertRaises(ValueError):
            leases.operate(self.state,self.base,'release',rid)
        self.assertEqual(leases.register(self.state,self.base,'cache',self.cache),rid)
        leases.operate(self.state,self.base,'renew',rid)
        self.assertEqual([x['active'] for x in self.view()],[2,2])
        for _ in range(2):
            leases.operate(self.state,self.base,'release',rid)
        with self.assertRaises(ValueError):
            leases.operate(self.state,self.base,'renew',rid)
        self.assertEqual({x['job']: x['outcome'] for x in self.view()},
                         {self.owner['id']:'active', self.user['id']:'released'})
        self.assertEqual(self.view()[0]['active'],1)
        self.assertEqual((self.state/leases.STORE).stat().st_mode & 0o777,0o600)
        self.assertTrue(self.cache.is_dir())

    def test_artifact_reuse_and_identity(self):
        artifact = self.make('artifact')
        rid = leases.register(self.state,self.base,'artifact',artifact)
        self.current.return_value = self.user
        leases.operate(self.state,self.base,'acquire',rid)
        self.assertEqual(self.view()[0]['active'],2)
        self.assertNotIn('never-export-this',json.dumps(self.view()))
        with self.assertRaises(ValueError):
            leases.register(self.state,self.base,'artifact',artifact)
        artifact.rename(self.base/'old')
        self.make('artifact')
        with self.assertRaises(ValueError):
            leases.operate(self.state,self.base,'acquire',rid)

    def test_private_job_protected_until_disposal(self):
        job = self.make()
        rid = leases.register(self.state,self.base,'job',job)
        with self.assertRaises(ValueError):
            leases.operate(self.state,self.base,'release',rid)
        self.current.return_value = self.user
        with self.assertRaises(ValueError):
            leases.operate(self.state,self.base,'acquire',rid)
        with self.assertRaises(ValueError), leases.retiring(self.state,self.base,rid,job):
            self.fail('must not dispose another job')
        self.current.return_value = self.owner
        with self.assertRaises(ValueError), leases.retiring(self.state,self.base,rid,job):
            pass
        self.assertIsNone(self.view()[0]['removed'])
        with leases.retiring(self.state,self.base,rid,job):
            (job/'.home-task.json').unlink()
            job.rmdir()
        self.assertTrue(self.view()[0]['removed'])

    def test_no_unsafe_paths_or_receipts(self):
        job = self.make()
        alias = self.base/'job.link'
        alias.symlink_to(job)
        for path in (alias, self.state, self.cache, job/'..'/job.name, job/'job.copy'):
            with self.assertRaises((OSError, ValueError)):
                leases.register(self.state,self.base,'job',path)
        (job/'.home-task.json').unlink()
        (job/'.home-task.json').symlink_to(self.state/'usage.sqlite3')
        with self.assertRaises(OSError):
            leases.register(self.state,self.base,'job',job)
        with self.assertRaises(ValueError):
            leases.register(self.state,self.base,'cache',job)
        self.assertFalse(self.view())

    def test_monitor_expiry_recovery_and_history(self):
        job = self.make()
        leases.register(self.state,self.base,'job',job)
        late = self.now+120
        self.assertEqual(self.view(now=late)[0]['outcome'],'uncertain')
        with patch.object(leases.time, 'time', return_value=late), patch.object(leases,'occupied',return_value=True):
            leases.reconcile(self.state)
            self.assertEqual(self.view(now=late)[0]['outcome'],'active')
            with database(self.state,write=True) as db:
                db.execute("UPDATE jobs SET status='interrupted',ended=?",(late,))
            leases.reconcile(self.state)
            self.assertEqual(self.view(now=late)[0]['active'],1)
        with patch.object(leases,'occupied',return_value=False):
            leases.reconcile(self.state)
        with database(self.state,write=True) as db:
            db.execute('DELETE FROM jobs')
        self.assertEqual(self.view(now=late+864000)[0]['outcome'],'interrupted')
        self.assertTrue(job.exists())

    def test_report_settlement_is_project_scoped_and_never_renews(self):
        leases.register(self.state,self.base,'cache',self.cache)
        self.current.return_value = self.user
        leases.register(self.state,self.base,'cache',self.cache)
        def settle():
            with leases.registry(self.state,write=True) as db:
                leases.reconcile_open(self.state,db,project=self.owner['project'])
                return {row['job']:(row['released'],row['heartbeat']) for row in db.execute('SELECT * FROM leases')}
        with patch.object(leases.time,'time',return_value=self.now+120), patch.object(leases,'occupied',return_value=True):
            untouched = settle()
        self.assertTrue(all(end is None and beat < self.now+120 for end,beat in untouched.values()))
        with database(self.state,write=True) as db:
            db.execute("UPDATE jobs SET status='done',ended=?",(self.now,))
            db.execute("UPDATE jobs SET project='Other' WHERE id=?",(self.owner['id'],))
        with patch.object(leases,'occupied',return_value=False):
            self.assertEqual(settle(),untouched)
            with database(self.state,write=True) as db:
                db.execute("UPDATE jobs SET project=?,scope='/wrong.scope' WHERE id=?",
                           (self.owner['project'],self.owner['id']))
            self.assertEqual(settle(),untouched)
            with database(self.state,write=True) as db:
                db.execute("UPDATE jobs SET scope='/xdockerwork.slice/xdjob-'||id||'.scope' WHERE id=?",
                           (self.owner['id'],))
            after = settle()
        self.assertEqual(after[self.owner['id']][0],self.now)
        self.assertEqual(after[self.user['id']],untouched[self.user['id']])

    def test_pending_references_remain_when_job_missing(self):
        leases.register(self.state,self.base,'cache',self.cache)
        with database(self.state,write=True) as db:
            db.execute('DELETE FROM jobs')
        leases.reconcile(self.state)
        self.assertEqual(self.view(now=self.now+120)[0]['uncertain'],1)

    def test_nested_inventory_and_preview(self):
        job = self.make()
        dep = job/'node_modules'
        dep.mkdir()
        leases.register(self.state,self.base,'job',job)
        rows = [dict(id=p.name, path=str(p), identity=fingerprint(p.stat()), parent='' if p==job else job.name,
                     kind=kind, risks=['原有风险'], job=None, status='review', size=1, modified=self.now)
                for p,kind in ((job,'job'),(dep,'dependency'))]
        self.view(rows)
        self.assertTrue(all(r['status']=='hold' and '原有风险' in r['risks'] for r in rows))
        self.assertTrue(all(r['job']['id']==self.owner['id'] for r in rows))
        result = preview(dict(rows=rows,revision='test'),[dep.name])
        self.assertIn('仍有任务引用',result['items'][0]['risks'])
        rows[0]['identity'][1] += 1
        self.view(rows)
        self.assertIn('登记与盘点身份不符，需重新核对',rows[0]['risks'])
