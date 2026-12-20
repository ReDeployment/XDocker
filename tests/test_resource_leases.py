"""No services or external paths. The scheduler and scopes are local fixtures."""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import xdocker_build_node as node

import resource_leases as leases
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

    def run_worker(self, busy):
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
            proc.return_value.wait.return_value = 0
            return node.worker('PowerX','test','terminal')

    def test_worker_registers_before_work_and_records_only_confirmed_cleanup(self):
        self.assertEqual(self.run_worker(False),0)
        resources = {r['kind']: r for r in self.view()}
        self.assertEqual(set(resources),{'job','artifact','cache'})
        self.assertTrue(resources['job']['removed'])
        self.assertFalse(Path(resources['job']['path']).exists())
        self.assertTrue((Path(resources['artifact']['path'])/'result.txt').exists())
        self.assertTrue(self.cache.is_dir())

    def test_worker_external_reference_keeps_workspace(self):
        self.assertEqual(self.run_worker(True),125)
        resources = {r['kind']: r for r in self.view()}
        self.assertEqual(set(resources),{'job','cache'})
        self.assertFalse(resources['job']['removed'])
        self.assertTrue((Path(resources['job']['path'])/'output/result.txt').exists())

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
