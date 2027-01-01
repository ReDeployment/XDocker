"""Post-build contract with real directories, sqlite, CLI subprocess and simulated project tool."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import artifact_registry as api
import powerx_evidence as core
import resource_leases as lease
from temporary_scan import fingerprint

CLI = Path(__file__).resolve().parents[1]/'scripts/xdocker-resource'


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name).resolve()
        self.base = self.state/'build'
        self.base.mkdir(mode=0o700)
        self.root = self.state/'powerx-home'
        self.releases = self.root/'dev/backend/releases'
        self.releases.mkdir(parents=True, mode=0o700)
        self.key = self.state/'client'
        self.owner = dict(id='a'*32, project='PowerX', source='powerx-build')
        self.name = 'dev-'+'1'*12+'-e57ae5c5'
        self.dest = self.releases/self.name
        self.src = self.base/'artifacts-e57ae5c5'
        self.src.mkdir(mode=0o700)
        self.receipt = dict(project='PowerX', job_id=self.owner['id'], tool_id='job.e57ae5c5',
                            destination=str(self.src), sha256='1'*64, uid=os.getuid())
        (self.src/'.xdocker-receipt.json').write_text(json.dumps(self.receipt))
        with patch.object(lease, 'current_job', return_value=self.owner):
            rid = lease.register(self.state, self.base, 'artifact', self.src)
        self.source = dict(resource_id=rid, job_id=self.owner['id'], tool_id=self.receipt['tool_id'], revision='1'*64)
        self.grant()
        self.finish()
        self.transfer = dict(self.source, action='transfer', release=self.name)
        self.removal = dict(self.transfer, action='removed')
        self.refs = dict(action='references', current=None, previous=None, protected=[])

    def grant(self, **changes):
        args = dict(project='PowerX', instance='dev', component='backend', root=self.releases, client=self.key)
        return api.grant(self.state, self.base, **{**args, **changes})

    def finish(self, when=None):
        with lease.registry(self.state, write=True) as db:
            db.execute("UPDATE leases SET released=?,outcome='done'", (when or int(time.time()),))

    def end_before_monitor(self, job):
        ended = int(time.time())
        with lease.database(self.state, init=True) as db:
            db.execute("INSERT INTO jobs(id,project,status,ended,scope) VALUES(?,?,'done',?,?)",
                       (job['id'],job['project'],ended,'/user/xdockerwork.slice/xdjob-'+job['id']+'.scope'))
        with lease.registry(self.state,write=True) as db:
            db.execute('UPDATE leases SET released=NULL,outcome=NULL WHERE job=?', (job['id'],))
        return ended

    def call(self, data, generation=0, key=None, request=None):
        if data['action'] != 'status':
            data = dict(data, generation=generation, request_id=request or 'test-'+str(generation))
        return api.dispatch(self.state, self.base, key or self.key, data)

    def test_report_folders_require_matching_instance_version_and_inventory(self):
        import project_health as health
        self.root.chmod(0o700)
        (self.root/'.switch.lock').touch(mode=0o600)
        deployment = self.state/'deploy'
        instance = deployment/'instances/powerx-home'
        instance.mkdir(parents=True)
        self.dest.mkdir()
        link = self.releases.parent/'current'
        link.symlink_to('releases/'+self.name)
        for file, text in [('instance.path', str(instance)), ('versions.json', json.dumps(
                {'backend': {'current': {'name': self.name}}}))]:
            (self.root/file).write_text(text)
            (self.root/file).chmod(0o600)
        folder = self.root/'artifact-backend'
        folder.mkdir(mode=0o700)
        (self.root/'artifact-web-admin').mkdir(mode=0o700)  # no matching component registration
        with lease.registry(self.state, write=True) as db:
            db.execute("UPDATE artifact_clients SET adapter='core'")
        index = dict(directories={str(deployment): ['powerx-home']}, links={'powerx-home': 'powerx-home'},
                     org={'members': {}}, names={'powerx-home': 'PowerX'})
        row = dict(id='a', path=str(folder), kind='artifact', identity=fingerprint(folder.stat()),
                   parent='', project='', job=None)
        with patch.multiple(core, ROOT=self.root, CORE_DEPLOY=str(deployment)):
            with (self.root/'.switch.lock').open('rb') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertFalse(core.report_folders(self.state, index))
            folders = core.report_folders(self.state, index)
            self.assertEqual(list(folders), [str(folder)])
            self.assertEqual(core.report_component(folders, row, None), 'backend')
            for change in [dict(project='other'), dict(identity=[]), dict(changedDuringScan=True)]:
                self.assertIsNone(core.report_component(folders, dict(row, **change), None))
            self.assertIsNone(core.report_component(folders, row, {'project': 'other'}))
            item = dict(item='a', path=str(folder), rule='runtime', status='verify')
            view = dict(current=True, report=dict(items=[item], at=1))
            projects = [dict(id='powerx-home', enabled=True, delivery='image')]
            with patch.object(health, 'enabled', return_value=True), patch.object(
                    health, 'read_json', return_value=dict(rows=[row])), patch.object(
                    health.directory_rules, 'view', return_value=view), patch.object(
                    health, 'review_clues', side_effect=lambda *args: row.update(
                        routing=dict(candidates=['powerx-home'], status='suggested'))):
                def finding():
                    return health.directory_findings(self.state, index, projects)['rows']['powerx-home']
                self.assertEqual(finding(), dict(confirmed=0, possible=0, examples=[],
                    receipts=[dict(path=str(folder), component='backend')]))
                item.update(status='ok', project='powerx-home')
                os.utime(folder, (1, 1))
                self.assertEqual(finding(), dict(confirmed=0, possible=0, examples=[],
                    receipts=[dict(path=str(folder), component='backend')]))
                link.unlink()
                self.assertEqual(finding()['possible'], 1)
                item.update(status='verify')
                self.assertEqual(finding()['possible'], 1)
            link.symlink_to('releases/'+self.name)
            folder.rename(self.root/'other')
            folder.symlink_to(self.root/'other')
            self.assertFalse(core.report_folders(self.state, index))

    def test_full_lifecycle_and_protected_versions(self):
        self.src.rename(self.dest)
        before = self.call(dict(action='status',job_id=self.owner['id']))
        self.assertEqual(before['artifacts'][0]['resource_id'], self.source['resource_id'])
        first = self.call(self.transfer)
        self.assertEqual(self.call(dict(action='status',release=self.name))['artifacts'][0]['resource_id'],
                         first['resource_id'])
        self.assertEqual(first['origin'], str(self.src))
        self.assertEqual(first['path'], str(self.dest))
        self.assertTrue(self.call(self.transfer)['replayed'])
        for payload in [self.refs, self.removal, self.transfer]:
            with self.assertRaises(ValueError):
                self.call(payload, request='other')
        self.dest.rename(self.state/'temporarily-missing')
        with self.assertRaisesRegex(ValueError, '先报告'):
            self.call(self.removal, 1)
        (self.state/'temporarily-missing').rename(self.dest)
        for i, role in enumerate(['current','previous','protected'], 1):
            item = dict(self.refs, **{role:[self.name] if role=='protected' else self.name})
            self.call(item, i)
            rows = [dict(id='a',kind='release',identity=fingerprint(self.dest.stat()),path=str(self.dest),
                         parent='',risks=[],job=None),dict(id='b',kind='dependency',path=str(self.dest/'dep'),
                                                         parent='a',risks=[],job=None)]
            data = lease.ledger_view(self.state, rows, int(time.time()))
            self.assertEqual(data['lifecycle']['deliveries'][0]['roles'], [role])
            self.assertTrue(all(r['status']=='hold' for r in rows))
            self.assertNotIn(json.loads(self.key.read_text())['token'], json.dumps(data))
            with self.assertRaisesRegex(ValueError, '不能确认回收'):
                self.call(self.removal, i+1)
        self.call(self.refs, 4)
        with self.assertRaisesRegex(ValueError, '运行目录仍存在'):
            self.call(self.removal, 5)
        self.assertTrue(self.dest.is_dir())
        shutil.rmtree(self.dest)  # the project tool, never api.dispatch
        self.dest.symlink_to('missing')
        with self.assertRaises(ValueError):
            self.call(self.removal, 5)
        self.dest.unlink()
        result = self.call(self.removal, 5)
        self.assertTrue(result['removed'])
        self.assertEqual(self.call(self.removal,5)['removed'], result['removed'])
        self.assertEqual(self.call(self.transfer)['generation'],1)
        with self.assertRaises(ValueError):
            self.call(self.removal, 6)
        self.assertEqual(self.call(dict(action='status'))['generation'], 6)

    def test_cross_project_revoked_and_bad_grants(self):
        other = self.state/'other/releases'
        other.mkdir(mode=0o700,parents=True)
        new = self.state/'new'
        self.grant(project='B', root=other, client=new)
        self.src.rename(self.dest)
        with self.assertRaises(ValueError):
            self.call(self.transfer,key=new)
        with self.assertRaises(ValueError):
            self.grant(component='web',client=self.state/'unused')
        with self.assertRaises(ValueError):
            self.grant(root=self.base/'releases',client=self.state/'unused')
        with self.assertRaises(FileExistsError):
            self.grant(rotate=True)
        medium = self.state/'rotated'
        self.grant(rotate=True,client=medium)
        with self.assertRaises(ValueError):
            self.call(self.transfer)
        medium.chmod(0o644)
        with self.assertRaises(ValueError):
            self.call(self.transfer,key=medium)
        medium.chmod(0o600)
        os.link(medium,self.state/'clone')
        with self.assertRaises(ValueError):
            self.call(self.transfer,key=medium)
        (self.state/'clone').unlink()
        self.assertTrue(self.call(self.transfer,key=medium))

    def test_transfer_fails_closed(self):
        with self.assertRaises(ValueError):
            self.call(self.transfer)
        with lease.database(self.state, init=True):
            pass  # No corresponding scheduler record.
        with lease.registry(self.state, write=True) as db:
            db.execute('UPDATE leases SET released=NULL')
        self.src.rename(self.dest)
        with self.assertRaises(ValueError):
            self.call(self.transfer)
        self.finish()
        for change in [dict(resource_id='a'*32),dict(job_id='a'*16),dict(tool_id='different'),dict(revision='a'*64),
                       dict(release='..'),dict(release='/tmp/a'),dict(other=0)]:
            with self.assertRaises(ValueError):
                self.call(dict(self.transfer,**change))
        self.dest.rename(self.state/'real')
        self.dest.symlink_to(self.state/'real')
        with self.assertRaises(OSError):
            self.call(self.transfer)
        self.dest.unlink()
        shutil.copytree(self.state/'real', self.dest)
        with self.assertRaises(ValueError):
            self.call(self.transfer)
        shutil.rmtree(self.dest)
        (self.state/'real').rename(self.dest)
        (self.dest/'.xdocker-receipt.json').write_text(json.dumps(dict(self.receipt,extra=True)))
        with self.assertRaises(ValueError):
            self.call(self.transfer)

    def test_first_transfer_settles_only_after_scope_exit_and_rolls_back_on_conflict(self):
        ended = self.end_before_monitor(self.owner)
        self.src.rename(self.dest)
        status = dict(action='status',resource_id=self.source['resource_id'])
        with patch.object(lease,'occupied',return_value=True):
            with self.assertRaisesRegex(ValueError, '未确认构建结束'):
                self.call(self.transfer)
        with patch.object(lease,'occupied',return_value=False):
            self.assertIsNone(self.call(status)['released'])
            with self.assertRaisesRegex(ValueError, '不匹配'):
                self.call(dict(self.transfer,tool_id='wrong'))
            self.assertIsNone(self.call(status)['released'])
            result = self.call(self.transfer)
        self.assertEqual(result['released'],ended)
        self.assertEqual(result['resource_id'],self.source['resource_id'])
        with patch.object(api,'reconcile_open',side_effect=AssertionError('must not settle twice')):
            self.assertTrue(self.call(self.transfer)['replayed'])
            self.assertEqual(self.call(status)['released'],ended)
            with self.assertRaisesRegex(ValueError, '登记已变化'):
                self.call(self.transfer,request='late')

    def test_reference_snapshot_atomic_and_optimistic(self):
        self.src.rename(self.dest)
        self.call(self.transfer)
        self.call(dict(self.refs,current=self.name),1)
        for bad in [dict(protected='x'),dict(protected=['../x']),dict(protected=[self.name]*2),
                    dict(current=self.name, previous=self.name),dict(current='absent')]:
            with self.assertRaises((ValueError,OSError)):
                self.call(dict(self.refs,**bad),2)
        with self.assertRaisesRegex(ValueError, '请求编号'):
            self.call(self.refs,1)
        self.assertEqual(self.call(dict(action='status'))['references']['current'],self.name)
        self.releases.rename(self.state/'old')
        self.releases.mkdir(mode=0o700)
        with self.assertRaises(ValueError):
            self.call(self.refs,2)

    def test_cli_outside_original_job(self):
        cfg = self.state/'.config/xdocker/build-node.json'
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps(dict(runtime=str(self.base),state=str(self.state))))
        cfg.chmod(0o600)
        (self.state/'usage.sqlite3').touch()
        (self.state/'enabled').touch()
        self.src.rename(self.dest)
        def invoke(body):
            return subprocess.run([sys.executable,'-IB',str(CLI),'artifact','--client',str(self.key)],
                                  input=body,text=True,capture_output=True,env=dict(HOME=str(self.state)),timeout=10)
        result = invoke(json.dumps(dict(self.transfer, generation=0,request_id='cli-1')))
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['path'],str(self.dest))
        for raw in ['{"action":"status","action":"x"}', 'x'*70000, '{"action":"removed"}']:
            self.assertEqual(invoke(raw).returncode,125)

    def test_core_reconcile_checks_both_archives_and_live_state(self):
        archive = self.state/'archive'
        start, end = ['20261221-00000'+str(i)+'-dev-'+str(i)*32 for i in [1,2]]
        for name in [start,end]:
            (archive/name).mkdir(mode=0o700, parents=True)
        def store(path, data):
            path.write_text(json.dumps(data))
            path.chmod(0o600)
        now = int(time.time())
        c = dict(name=self.name,id='2'*64,digest='3'*64,receipt_sha256=api.digest(json.dumps(self.receipt).encode()),
                 provenance='matched',source_sha256='1'*64,upload_sha256='1'*64,job_id=self.owner['id'],
                 tool_id=self.receipt['tool_id'])
        header = dict(component='backend',result='committed',started=now,recorded=now)
        store(archive/start/'switch.json',dict(header,archive=start,action='update',candidate=c,
                                              job_id=self.owner['id'],source_directory=str(self.src)))
        proof = dict(header,archive=end,action='restore',updates=[start],retire=c,cleanup_target=c,cleanup='removed')
        store(archive/end/'switch.json',proof)
        (self.root/'.switch.lock').touch(mode=0o600)
        (self.releases/'older').mkdir(mode=0o700)
        (self.releases.parent/'current').symlink_to('releases/older')
        store(self.root/'versions.json',dict(backend=dict(current=dict(name='older'),previous=None)))
        self.src.rename(self.dest)
        update = dict(self.source, action='core-reconcile',update=start,cleanup=end)
        with patch.object(core,'ARCHIVE',archive),patch.object(core,'ROOT',self.root):
            self.call(dict(action='core-references'))
            with self.assertRaisesRegex(ValueError,'运行目录仍存在'):
                self.call(update,1)
            shutil.rmtree(self.dest)
            with (self.root/'.switch.lock').open() as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                with self.assertRaises(BlockingIOError):
                    self.call(update,1)
            store(self.root/'protected.json',dict(backend=[self.name]))
            with self.assertRaisesRegex(ValueError,'仍保留'):
                self.call(update,1)
            store(self.root/'protected.json',dict(backend=[]))
            for bad in [dict(cleanup='absent'), dict(cleanup_target=dict(c,digest='4'*64)),dict(updates=[])]:
                store(archive/end/'switch.json',dict(proof,**bad))
                with self.assertRaises(ValueError):
                    self.call(update,1)
            candidate = dict(update,cleanup=start)
            with self.assertRaises(ValueError):
                self.call(candidate,1)
            store(archive/end/'switch.json',proof)
            result = self.call(update,1)
            self.assertEqual(result['removed'],now)
            self.assertEqual(result['path'],str(self.dest))
            self.assertTrue(self.call(update,1)['replayed'])

    def test_framework_trace_is_separate_from_removed_job_and_keeps_old_refs_on_drift(self):
        project = 'com.powerx.plugins.example'
        base = self.state/'plugins'
        home = base/project
        home.mkdir(mode=0o700,parents=True)
        root = home/'backend/code/versions'
        root.mkdir(mode=0o700,parents=True)
        (home/'executions').mkdir(mode=0o700)
        version = '5'*64
        (root/version).mkdir(mode=0o700)
        (root.parent/'current').symlink_to('versions/'+version)
        config = home/'registration.json'
        slot = dict(current=dict(sha256=version,source_sha256='6'*64),container='7'*64)
        config.write_text(json.dumps(dict(plugin_id=project, schema=1, token='secret',components=dict(backend=slot))))
        config.chmod(0o600)
        src = self.base/('job.'+'8'*64)
        src.mkdir(mode=0o700)
        tool = 'f37a89a7-e55a-4a1e-874f-96d06b228c3c'
        job = dict(id='9'*32,project=project,source='px-plugin')
        st = src.stat()
        trace = dict(xdocker_job_id=job['id'],project=project,path=str(src),uid=os.getuid(),execution_id=tool,
                     task_id='8'*64,source_sha256='6'*64,purpose='home-backend',identity=f'{st.st_dev}:{st.st_ino}')
        marker = src/'.home-task.json'
        marker.write_text(json.dumps(trace))
        marker.chmod(0o600)
        with patch.object(lease,'current_job',return_value=job):
            job_rid = lease.register(self.state,self.base,'job',src)
            shutil.rmtree(src)
            lease.confirm_absent(self.state,self.base,job['id'],src,job_rid)
        self.end_before_monitor(job)
        trace.update(status='succeeded',finished_at='2026-12-21',artifact_sha256=version,cleanup_pending=False)
        record = home/'executions'/(tool+'.json')
        record.write_text(json.dumps(trace))
        record.chmod(0o600)
        key = self.state/'plugin'
        with patch.object(core, 'PLUGIN', base):
            self.grant(project=project,instance='home',root=root,adapter='framework',client=key)
            with patch.object(lease,'occupied',return_value=False):
                for change in (dict(xdocker_resource_id='0'*32),dict(xdocker_completion_pending=True),
                               dict(registration_pending='source')):
                    with self.subTest(change=change):
                        record.write_text(json.dumps(dict(trace,**change)))
                        with self.assertRaisesRegex(ValueError, '插件回执与登记不符'):
                            self.call(dict(action='sync'),0,key)
                        self.assertEqual(self.call(dict(action='status'),key=key)['generation'],0)
                record.write_text(json.dumps(dict(trace,xdocker_resource_id=job_rid)))
                linked = self.call(dict(action='sync'),0,key)['evidence']['linked']
            view = lease.ledger_view(self.state,[],int(time.time()))
            item = view['lifecycle']['deliveries'][0]
            self.assertEqual(linked,[item['resource']])
            self.assertNotEqual(item['resource'], job_rid)
            self.assertEqual(item['derived_from'], job_rid)
            self.assertEqual(item['roles'], ['current'])
            self.assertNotIn('secret',str(view))
            self.assertEqual(self.call(dict(action='sync'),1,key)['evidence']['linked'],[])
            self.assertFalse(core.collect_registered(self.state,self.base))
            (root.parent/'current').unlink()
            self.assertTrue(core.collect_registered(self.state,self.base))
            self.assertEqual(self.call(dict(action='status'),key=key)['references']['current'],version)
            with self.assertRaises(ValueError):
                self.call(self.refs,3,key)
            self.assertTrue((root/version).is_dir())

    def test_automatic_core_links_existing_id_without_inferring_a_delete(self):
        self.end_before_monitor(self.owner)
        self.src.rename(self.dest)
        (self.root/'.switch.lock').touch(mode=0o600)
        (self.releases.parent/'current').symlink_to('releases/'+self.name)
        info = dict(name=self.name,provenance='matched',job_id=self.owner['id'],tool_id=self.receipt['tool_id'],
                    source_sha256='1'*64,upload_sha256='1'*64,receipt_sha256=api.digest(json.dumps(self.receipt).encode()))
        p = self.root/'versions.json'
        p.write_text(json.dumps(dict(backend=dict(current=info))))
        p.chmod(0o600)
        with lease.registry(self.state,write=True) as db:
            db.execute("UPDATE artifact_clients SET adapter='core'")
        with patch.object(core,'ROOT',self.root), patch.object(lease,'occupied',return_value=False):
            self.assertEqual(self.call(dict(action='sync'))['evidence']['linked'],[self.source['resource_id']])
            self.assertEqual(self.call(dict(action='status'))['references']['current'],self.name)
            shutil.rmtree(self.dest)
            self.assertTrue(core.collect_registered(self.state,self.base))
            self.assertIsNone(self.call(dict(action='status', resource_id=self.source['resource_id']))['removed'])
