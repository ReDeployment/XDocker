from concurrent.futures import ThreadPoolExecutor
import json
import os
import shutil
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from flask import Flask
import workstation as ws
from workstation_monitor import interval, Monitor


class WorkstationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/'workstation'
        self.root.mkdir()
        (self.root/'enabled').write_text('example')
        self.now = int(time.time())
        self.sample = dict(at=self.now,ready=True,free=20*ws.GIB,psi=0,sustained=0,disks={'/':81},wr=44,rd=12)
        with ws.database(self.root,init=True) as db:
            db.execute('INSERT INTO samples VALUES(?,?)',(self.now,json.dumps(self.sample)))

    def job(self, kind='build'):
        return ws.Job(self.root,'example','test',kind)

    def test_thresholds_and_age(self):
        def check(kind, **kwargs):
            return ws.block(kind,dict(self.sample,**kwargs),ws.DEFAULT,self.now)
        self.assertTrue(check('build',free=10*ws.GIB))
        self.assertFalse(check('test',free=10*ws.GIB))
        self.assertTrue(check('test',free=7*ws.GIB))
        self.assertTrue(check('pack',sustained=51))
        self.assertFalse(check('backup',sustained=51))
        self.assertTrue(check('backup',sustained=101))
        self.assertTrue(check('backup',psi=10))
        self.assertTrue(check('test',at=self.now-65))
        self.assertTrue(check('test',ready=False))
        self.assertEqual(len(ws.warnings(self.sample,ws.DEFAULT,self.now)),1)

    def test_parallel_admission_and_fifo(self):
        jobs = [self.job('test') for _ in range(6)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda j:j.acquire(),jobs))
        self.assertEqual(results.count(''),2)
        with ws.database(self.root) as db:
            queue = [r[0] for r in db.execute("SELECT id FROM jobs WHERE status='waiting' ORDER BY rowid")]
        jobs[results.index('')].finish(0)
        indexed = {j.key:j for j in jobs}
        self.assertTrue(indexed[queue[1]].acquire())
        self.assertFalse(indexed[queue[0]].acquire())

    def test_exclusive_and_interruption(self):
        backup,build = self.job('backup'),self.job()
        self.assertFalse(build.acquire())
        self.assertTrue(backup.acquire(poll=True))
        self.assertFalse(self.job('test').acquire())
        with ws.database(self.root,write=True) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM jobs').fetchone()[0],2)
            db.execute("UPDATE jobs SET owner=? WHERE id=?",(str(os.getpid())+'/old-boot/0',build.key))
        with patch.object(ws,'occupied',return_value=True):
            self.assertTrue(backup.acquire(poll=True))
        self.assertFalse(backup.acquire(poll=True))
        with ws.database(self.root) as db:
            self.assertEqual(db.execute('SELECT status FROM jobs WHERE id=?',(build.key,)).fetchone()[0],'interrupted')
        backup.finish(2)
        self.assertFalse(self.job('pack').acquire())

    def test_requests_not_consumed(self):
        import source_protection as sp
        base = self.root.parent/'source-protection'
        base.mkdir(mode=0o700)
        sp.save(base/'policy.json',dict(enabled=True,host=sp.socket.gethostname(),devices={k:{'uuid':k} for k in sp.DISKS}))
        sp.save(base/'request.json',{'snapshot':'a'*64})
        build = self.job()
        self.assertFalse(build.acquire())
        with patch.object(sp,'hold_reason',return_value=''):
            sp.run(base,'tick')
            self.assertTrue((base/'request.json').exists())
            self.assertIn('等待',sp.read(base/'report.json')['deferred']['reason'])
            build.finish(0)
            with self.assertRaisesRegex(ValueError,'snapshot-expired'):
                sp.run(base,'tick')
        self.assertFalse(self.job().acquire())

    def test_device_reset(self):
        old = ('1:0',10,10,2,1)
        self.assertEqual(interval(old,('1:0',11,23,5,10)),(1,13,3,True))
        self.assertFalse(interval(old,('1:0',0,0,0,0))[-1])
        self.assertFalse(interval(old,('2:0',11,23,5,10))[-1])

    def test_sustained_latency(self):
        monitor = Monitor(self.root,False)
        start = self.now//60*60+60
        with patch('workstation_monitor.device',side_effect=[('1:0',i,i,i,i*105) for i in range(5)]), \
             patch('workstation_monitor.time.time',side_effect=[start,start+10,start+20,start+30,start+95]), \
             patch('workstation_monitor.shutil.disk_usage',return_value=shutil.disk_usage('/')), \
             patch('workstation_monitor.service_rows',return_value=[]), \
             patch('workstation_monitor.process_rows',return_value=[]), \
             patch('workstation_monitor.pressure',return_value=0):
            for expected in (0,0,0,105,0):
                monitor.collect()
                with ws.database(self.root) as db:
                    self.assertEqual(ws.latest(db)['sustained'],expected)

    def test_api_policy_and_history(self):
        app = Flask(__name__)
        audit = []
        ws.register_workstation(app,self.root.parent,lambda *args:audit.append(args))
        api = app.test_client()
        path = '/api/resources/workstation'
        self.assertFalse(api.get(path).json['enabled'])
        app.config['NATIVE_MODE']=True
        self.assertEqual(api.post(path+'/policy',json={}).status_code,403)
        app.config['NATIVE_OPERATIONS_ENABLED']=True
        post = lambda p:api.post(path+'/policy',json=dict(previous=ws.DEFAULT,policy=dict(ws.DEFAULT,**p))).status_code
        for invalid in (dict(tests=True),dict(stop=12),dict(build=100),dict(warn=-1),dict(script='bad')):
            self.assertEqual(post(invalid),400)
        self.assertEqual(post(dict(tests=1)),200)
        self.assertEqual(post(dict(tests=2)),409)
        self.assertEqual(len(audit),1)
        self.assertEqual(api.get(path).json['policy']['tests'],1)
        self.assertEqual(api.get(path+'?layer=other').status_code,400)
        j=self.job()
        self.assertFalse(j.acquire())
        j.finish(0)
        with ws.database(self.root,write=True) as db:
            db.executemany('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',
                [(self.now,'process','A','abc',1,2,1,40),(self.now,'service','B','abc',2,4,1,1)])
        for layer, expected in [('process',2),('service',4),('job',None)]:
            data=api.get(path+'?history=1&layer='+layer).json
            h=data['history']
            self.assertNotIn('owner',data['jobs'][0])
            self.assertEqual(h['device']['wr'],44)
            self.assertEqual(len(h['rows']),1)
            if expected:
                self.assertEqual(h['projects'][0]['wr'],expected)
                self.assertEqual(h['trend'][0]['wr'],expected)
        self.assertEqual(api.get(path+'?history=1&q=no-match').json['history']['rows'],[])
