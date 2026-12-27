"""Isolated state, disposable keys, no live systemd, GitHub, Docker or gateway."""
import base64
import io
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'scripts'),str(ROOT/'services/admin')]
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.exceptions import InvalidSignature
import test_admin
import workstation_paths as paths
import workstation
import system_updates as api
import xdocker_release as release
from xdocker_update import Updater
from host_metrics import atomic_json, private_directory, read_json
import directory_rules
import process_probe
import temporary_scan
import project_health
import build_config

ENV = '/api/resources/environment'
UPDATES = '/api/resources/system-updates'


class EnvironmentTests(unittest.TestCase):
    setUp = test_admin.AdminTests.setUp
    post = test_admin.AdminTests.post
    login = test_admin.AdminTests.login

    def test_storage_reads_most_specific_mount_without_preparing_directories(self):
        proc = self.root/'proc'
        (proc/'sys/kernel').mkdir(parents=True)
        (proc/'sys/kernel/osrelease').write_text('6.18-microsoft-standard-WSL2')
        (proc/'self').mkdir()
        mount = self.root/'test volume'
        mount.mkdir()
        (mount/'workspace').mkdir()
        info = proc/'self/mountinfo'
        escaped = str(mount).replace(' ', r'\040')
        info.write_text(f'22 1 8:1 / {escaped}/workspace ro - ext4 /dev/sda rw\n'
                        '1 0 8:2 / / rw - ext4 /dev/sdb rw\n')
        report = paths.storage(paths.layout(mount), proc)
        self.assertEqual(report['platform'], 'WSL2')
        self.assertEqual(report['areas']['workspace']['status'], '只读挂载')
        self.assertEqual(report['areas']['root']['mount'], '/')
        self.assertEqual(report['areas']['build']['status'], '未创建或未挂载')
        self.assertFalse((mount/'runtime').exists())
        info.unlink()
        self.assertEqual(paths.storage(paths.layout(mount), proc)['areas']['root']['status'], '挂载信息不可用')

    def prepare(self):
        self.login()
        self.app.config.update(NATIVE_MODE=True,NATIVE_OPERATIONS_ENABLED=True)
        self.station = self.root/'state/workstation'
        self.a,self.b = self.root/'office', self.root/'home'
        for base in (self.a,self.b):
            for p in paths.layout(base).paths().values():
                Path(p).mkdir(mode=0o700,parents=True,exist_ok=True)
        self.env = paths.initialize(self.station,dict(root=str(self.a)),[str(self.b)])
        self.body = dict(action='preview',revision=1,spec=dict(root=str(self.b)))

    def test_home_and_office_no_global_root(self):
        self.prepare()
        self.assertEqual(self.env.workspace,self.a/'workspace')
        self.assertEqual(paths.load(self.station),self.env)
        self.assertEqual(self.env.migrations,self.a/'backups/migrations')
        checkout = self.env.workspace/'naco-airside'
        checkout.mkdir()
        self.assertEqual(project_health.location(dict(delivery='source',directory=str(checkout)),self.env)['state'],'valid')
        self.assertEqual(self.client.get(ENV).json['paths']['build'],str(self.env.build))
        (self.env.build/'job.abcdef').mkdir()
        found = temporary_scan.discover(self.env,{},set())
        self.assertIn(self.env.build/'job.abcdef',found)
        tags={}
        nonce=os.urandom(16)
        process_probe.mark(tags,nonce,str(checkout/'main.py'),1,self.env.scopes())
        self.assertIn(process_probe.token(nonce,str(checkout)),tags)
        self.assertNotIn(process_probe.token(nonce,str(self.a)),tags)
        for spec in ({'root':'/'},{'root':'/etc/foo'},{'root':'/home/../data'},
                     {'root':str(self.a),'paths':{'runtime':'workspace/tmp'}}):
            with self.assertRaises(ValueError):
                paths.resolve(spec)
        link=self.a/'linked'
        link.symlink_to(checkout)
        with self.assertRaises(ValueError):
            paths.resolve(dict(root=str(link)))

    def test_preview_apply_history_stale_and_preservation(self):
        self.prepare()
        original=self.env.workspace/'private.txt'
        original.write_text('preserve')
        self.assertEqual(self.post(ENV,self.body,csrf=False).status_code,403)
        self.assertEqual(self.post(ENV,dict(self.body,spec={'root':str(self.root)})).status_code,400)
        self.assertEqual(self.post(ENV,dict(self.body,spec={'root':str(self.b),'paths':{'workspace':'unapproved'}})).status_code,400)
        preview=self.post(ENV,self.body).json
        self.assertEqual(len(preview['changes']),6)
        self.assertEqual(self.post(ENV,dict(self.body,action='apply',proof='bad')).status_code,409)
        apply=dict(self.body,action='apply',proof=preview['proof'])
        result=self.post(ENV,apply)
        self.assertEqual(result.status_code,200,result.json)
        self.assertEqual(result.json['revision'],2)
        self.assertEqual(self.post(ENV,apply).status_code,409)
        self.assertEqual(original.read_text(),'preserve')
        old=result.json['history'][0]['spec']
        back=dict(self.body,spec=old,revision=2)
        proof=self.post(ENV,back).json['proof']
        self.assertEqual(self.post(ENV,dict(back,action='apply',proof=proof)).json['spec'],old)
        self.app.config['NATIVE_OPERATIONS_ENABLED']=False
        self.assertEqual(self.post(ENV,back).status_code,403)

    def test_running_blocks_and_node_tracks_change(self):
        self.prepare()
        (self.station/'enabled').write_text('auto')
        config=self.root/'node.json'
        atomic_json(config,dict(state=str(self.station),runtime=str(self.env.build)))
        with workstation.database(self.station,init=True) as db:
            db.execute("INSERT INTO jobs(id,status) values('fixture','running')")
        self.assertTrue(self.post(ENV,self.body).json['blocked'])
        with workstation.database(self.station,write=True) as db:
            db.execute("UPDATE jobs SET status='done'")
        preview=self.post(ENV,self.body).json
        reply=self.post(ENV,dict(self.body,action='apply',proof=preview['proof']))
        self.assertEqual(reply.status_code,200,reply.json)
        self.assertEqual(build_config.locations(config)[1],paths.layout(self.b).build)
        atomic_json(config,dict(state=str(self.station)))
        self.assertEqual(build_config.locations(config)[1],paths.layout(self.b).build)
        self.assertTrue(read_json(self.station/'temporary-state.json')['inspection'])
        self.assertFalse(directory_rules.view(self.station,{'environmentRevision':1})['current'])

    def test_install_opt_in_and_split_storage(self):
        self.prepare()
        area = self.root/'naco'
        area.mkdir()
        spec = dict(root=str(area),paths=dict(workspace='src',build='scratch-{uid}',migrations='archive'))
        env = paths.resolve(spec)
        self.assertFalse(env.workspace.exists())
        paths.prepare(env)
        self.assertEqual(env.build.stat().st_mode&0o777,0o700)
        self.assertEqual(env.build.name,'scratch-'+str(os.getuid()))
        self.assertEqual(env.migrations,area/'archive')
        self.assertTrue(all(Path(p).is_dir() for p in env.paths().values()))
        self.assertTrue(directory_rules.standard_task_tree(str(env.worktrees/'naco-airside/change'),
                        str(env.workspace/'naco-airside/.git'),env))
        (area/'workspace').mkdir()
        with patch.object(paths,'DEFAULT',area),patch.object(paths.os.path,'ismount',return_value=True):
            self.assertEqual(paths.recommended(),area)

    def test_update_source_and_check_schedule_are_instance_local(self):
        self.prepare()
        folder=private_directory(self.root/'state/updates')
        sha='a'*40
        profile=self.root/'.config/xdocker/update.json'
        profile.parent.mkdir(parents=True)
        now=int(time.time())
        status=dict(current=sha,kind='native',revision=0,heartbeat=now,checked=now-10)
        atomic_json(folder/'status.json',status)
        cfg=dict(kind='native',state=str(folder.parent),publicKey='private-config-field',feed='/private-feed')
        atomic_json(profile,cfg)
        with patch.object(Path,'home',return_value=self.root),patch.dict(os.environ,XDOCKER_REVISION=sha):
            data=self.client.get(UPDATES).json
            self.assertEqual(data['source'],'local')
            self.assertNotIn('private-config-field',str(data))
            self.assertNotIn('/private-feed',str(data))
            self.assertEqual(data['nextCheck'],now-10+21600)
            atomic_json(profile,dict(cfg,feed=''))
            self.assertEqual(api.snapshot(folder,True)['source'],'github')
            atomic_json(profile,dict(cfg,state='/another-instance'))
            self.assertEqual(api.snapshot(folder,True)['source'],'unknown')
            for change in (dict(held=True),dict(heartbeat=now-600)):
                atomic_json(folder/'status.json',dict(status,**change))
                self.assertIsNone(api.snapshot(folder,True)['nextCheck'])
            atomic_json(folder/'status.json',status)
            atomic_json(folder/'policy.json',dict(api.DEFAULT,mode='manual'))
            self.assertIsNone(api.snapshot(folder,True)['nextCheck'])
            atomic_json(folder/'policy.json',dict(api.DEFAULT,revision=1))
            self.assertEqual(api.snapshot(folder,True)['nextCheck'],0)

    def test_phase_reflects_only_observed_progress(self):
        candidate=dict(sha='b'*40)
        status=dict(current='a'*40,candidate=candidate,installable=True)
        def phase(action='',maintenance=False,current='a'*40):
            return api.update_phase(status,action,maintenance,current,dict(api.DEFAULT,mode='auto'))
        self.assertEqual(phase(),'available')
        self.assertEqual(phase('download'),'queued')
        status.update(ready=candidate['sha'])
        self.assertEqual(phase(),'scheduled')
        status.update(busy=True)
        self.assertEqual(phase('download'),'download')
        self.assertEqual(phase('install',True),'switching')
        self.assertEqual(phase('install',True,candidate['sha']),'verifying')
        status.update(busy=False,error='blocked')
        self.assertEqual(phase(),'failed')
        self.assertEqual(phase(maintenance=True),'recovery')

    def test_intents_only_and_busy(self):
        self.prepare()
        sha='a'*40
        folder=private_directory(self.root/'state/updates')
        atomic_json(folder/'status.json',dict(current=sha,heartbeat=int(time.time()),revision=0))
        req=dict(action='check',current=sha,revision=0,target=sha)
        with patch.dict(os.environ,XDOCKER_REVISION=sha):
            self.assertTrue(self.client.get(UPDATES).json['online'])
            self.assertEqual(self.post(UPDATES,dict(req,url='https://example.invalid')).status_code,400)
            self.assertEqual(self.post(UPDATES,req,csrf=False).status_code,403)
            self.assertEqual(self.post(UPDATES,req).status_code,202)
            self.assertEqual(self.post(UPDATES,req).status_code,409)
            self.assertEqual(read_json(folder/'request.json')['target'],sha)


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.key=Ed25519PrivateKey.generate()
        self.profile=dict(state=str(self.root/'state'),store=str(self.root/'versions'),kind='native',
                          publicKey=base64.b64encode(self.key.public_key().public_bytes_raw()).decode(),
                          allowInstall=True,unit='xdocker-fixture.service',port=19081,feed=str(self.root/'feed'))
        self.worker=Updater(self.profile)
        self.first=self.fixture(1)
        self.second=self.fixture(2)

    def fixture(self,n,extra=None):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w') as z:
            for name in release.REQUIRED:
                z.writestr(name,b'fixture')
            if extra:
                z.writestr(extra,b'blocked')
        sha=str(n)*40
        tag=f'xdocker-stable-{n}-{sha}'
        m=dict(repo=release.REPOSITORY,tag=tag,sha=sha,sequence=n,channel='stable',schema=1,
               archive=release.digest(buf.getvalue()),requirements=release.digest(b'fixture'),
               compatibility='admin-v1-no-migration',image='sha256:'+str(n)*64)
        envelope=dict(manifest=m,signature=base64.b64encode(self.key.sign(release.canonical(m))).decode())
        folder=self.root/'feed'/tag
        folder.mkdir(parents=True)
        (folder/release.ARCHIVE).write_bytes(buf.getvalue())
        (folder/'release.json').write_text(json.dumps(envelope))
        return envelope

    def start(self):
        m=self.worker.stage(self.first)
        self.worker.link.symlink_to(m['sha'])
        atomic_json(self.worker.state/'native-runtime.json',dict(schema=1,checkout=str(self.worker.link)))
        atomic_json(self.worker.folder/'policy.json',dict(api.DEFAULT,mode='auto',start=0,end=23))

    def test_trust_and_window(self):
        self.assertTrue(api.in_window(dict(start=23,end=2),0))
        self.assertFalse(api.in_window(dict(start=23,end=2),2))
        with self.assertRaises(ValueError):
            api.policy(dict(api.DEFAULT,channel='pinned',pin='main'))
        with self.assertRaises(ValueError):
            self.worker.stage(self.fixture(3,'../outside'))
        with self.assertRaises(ValueError):
            self.worker.stage(self.second,b'corrupt')
        self.second['manifest']['channel']='development'
        with self.assertRaises(InvalidSignature):
            self.worker.stage(self.second)
        self.assertFalse((self.root/'outside').exists())

    def test_existing_checkout_requires_idle_and_keeps_identity(self):
        w=self.worker
        checkout = self.root/'office'
        req = checkout/release.REQ
        req.parent.mkdir(parents=True)
        req.write_bytes(b'fixture')
        original=dict(schema=1,checkout=str(checkout))
        binding=w.state/'native-runtime.json'
        atomic_json(binding,original)
        (w.state/'access-token').write_text('unchanged')
        blob=(self.root/'feed'/self.first['manifest']['tag']/release.ARCHIVE).read_bytes()
        def host(*argv):
            if 'LoadState' in argv:return 'loaded'
            if 'ActiveState' in argv:return 'inactive'
            if 'rev-parse' in argv:return 'c'*40
            if 'status' in argv:return ''
            raise AssertionError(argv)
        with patch.object(w,'run',side_effect=['loaded','active']),self.assertRaises(ValueError):
            w.adopt(self.first,blob,'c'*40)
        with patch.object(w,'run',side_effect=host):
            with self.assertRaises(ValueError):
                w.adopt(self.first,blob,'d'*40)
            self.assertEqual(read_json(binding),original)
            archive = w.adopt(self.first,blob,'c'*40)
            self.assertEqual(read_json(archive/'native-runtime.json'),original)
            self.assertEqual(w.current()['sha'],'1'*40)
            self.assertEqual(w.undo_adoption(),str(archive))
        self.assertEqual(read_json(binding),original)
        self.assertEqual((w.state/'access-token').read_text(),'unchanged')
        self.assertEqual(req.read_bytes(),b'fixture')

    def test_system_unit_uses_only_preapproved_restart(self):
        self.start()
        w=self.worker
        w.cfg.update(scope='system',sudoRestart=True)
        with patch.object(w,'run') as run, patch.object(w,'health',return_value=None):
            w.activate(w.current(),None)
            run.assert_called_once_with('/usr/bin/sudo','-n','/usr/bin/systemctl','--no-ask-password',
                                        'restart','xdocker-fixture.service')

    def test_auto_and_explicit_rollback(self):
        self.start()
        w=self.worker
        with patch.object(w,'run') as calls,patch.object(w,'health',return_value=None),patch('xdocker_update.in_window',return_value=True):
            w.tick()
            self.assertEqual(w.current()['sha'],'2'*40)
            calls.assert_called_with('systemctl','--user','restart','xdocker-fixture.service')
            atomic_json(w.folder/'request.json',dict(action='rollback',revision=0,current='2'*40,target='1'*40,at=int(time.time())))
            w.tick()
            self.assertEqual(w.current()['sha'],'1'*40)
            self.assertTrue(read_json(w.folder/'status.json')['held'])
            w.tick()
            self.assertEqual(calls.call_count,4)

    def test_failed_health_restores_and_stops_auto(self):
        self.start()
        w=self.worker
        def health(sha,*args):
            if sha=='2'*40:
                raise ValueError('unhealthy')
        with patch.object(w,'run'),patch.object(w,'health',side_effect=health),patch('xdocker_update.time.sleep'), \
                patch('xdocker_update.in_window',return_value=True),self.assertRaises(RuntimeError):
            w.tick()
        self.assertEqual(w.current()['sha'],'1'*40)
        self.assertFalse((w.folder/'maintenance').exists())
        self.assertFalse(w.journal.exists())
        self.assertTrue(read_json(w.folder/'status.json')['held'])

    def test_gateway_marker_uses_listener_and_admin_uses_domain(self):
        w=self.worker
        w.cfg['gateway']=dict(port=80,listen='192.0.2.10',host='xdocker.office.test')
        sha='1'*40
        with patch('xdocker_update.probe',side_effect=[sha,'old-plan',sha]) as request:
            self.assertEqual(w.health(sha,'old-plan'),'old-plan')
            self.assertEqual(request.call_args_list[1].args,(80,'/__xdocker_gateway_status','X-XDocker-Plan',204,'192.0.2.10'))
            self.assertEqual(request.call_args_list[2].args,(80,'/healthz','X-XDocker-Revision',200,'192.0.2.10','xdocker.office.test'))
        w.cfg['gateway']=dict(port=8088,listen='0.0.0.0')
        with patch('xdocker_update.probe',side_effect=[sha,'other']) as request, self.assertRaises(ValueError):
            w.health(sha,'old-plan')
        self.assertEqual(request.call_args.args[-1],'127.0.0.1')

    def test_recovery_after_host_interruption(self):
        self.start()
        w=self.worker
        target=w.stage(self.second)
        atomic_json(w.journal,dict(previous='1'*40,target='2'*40,plan=None))
        atomic_json(w.folder/'maintenance',dict(current='1'*40))
        with patch.object(w,'run'),patch.object(w,'health',return_value=None):
            w.activate(target,None)
            w.tick()
        self.assertEqual(w.current()['sha'],'1'*40)
        self.assertTrue(read_json(w.folder/'status.json')['held'])
        self.assertFalse(w.journal.exists())

    def test_unsigned_repo_content_does_not_enter_package(self):
        files={str(p.relative_to(ROOT)):p.read_bytes() for part in ('scripts','services/admin')
               for p in (ROOT/part).rglob('*') if p.is_file() and release.runtime(str(p.relative_to(ROOT)))}
        expected=set(files)
        files['services/admin/.env']=b'secret'
        files['services/admin/static/config.local.json']=b'private'
        files['scripts/token.key']=b'private'
        objects={str(i):raw for i,raw in enumerate(files.values())}
        sha='a'*40
        def git(args):
            if args[1]=='rev-parse':
                return sha.encode()
            if args[1]=='ls-tree':
                return '\n'.join(f'100644 blob {i}\t{p}' for i,p in enumerate(files)).encode()
            if args[1]=='show':
                return files[release.REQ]
            return objects[args[-1]]
        out=self.root/'signed'
        with patch.object(release.subprocess,'check_output',side_effect=git):
            release.package(sha,'stable',50,'',self.key,out,summary='工作环境支持分盘')
        m=release.verify(json.loads((out/'release.json').read_bytes()),self.key.public_key())
        self.assertEqual(m['summary'],'工作环境支持分盘')
        tampered=json.loads((out/'release.json').read_bytes())
        tampered['manifest']['summary']='evil'
        with self.assertRaises(InvalidSignature):
            release.verify(tampered,self.key.public_key())
        dest=self.root/'unpack'
        release.unpack((out/release.ARCHIVE).read_bytes(),m,dest)
        self.assertEqual({str(p.relative_to(dest)) for p in dest.rglob('*') if p.is_file()},expected|{'REVISION'})
        # Use the real unpacked installer through the same stable link as the user service.
        link=self.root/'current'
        link.symlink_to(dest)
        account=self.root/'apple'
        account.mkdir()
        state=self.root/'app-state'
        args=[sys.executable,'-IB',str(link/'scripts/admin-native.py'),'init','--state',str(state),
              '--workspace-root',str(account),'--prepare-directories']
        for _ in range(2):
            result=json.loads(subprocess.check_output(args))
            self.assertEqual(result['paths']['workspace'],str(account/'workspace'))
            self.assertEqual(read_json(state/'native-runtime.json')['checkout'],str(link))
        self.assertTrue((account/'workspace').is_dir())
        self.assertFalse((state/'workstation/enabled').exists())
        self.assertFalse(list(dest.rglob('__pycache__')))

    def test_docker_only_admin_and_preserve_other_settings(self):
        checkout=self.root/'checkout'
        w=Updater(dict(self.profile,kind='docker',checkout=str(checkout),store=str(self.root/'docker'),
                       state=str(checkout/'data/admin')))
        w.env.parent.mkdir(parents=True)
        w.env.write_text('EXTRA=preserve\nADMIN_IMAGE='+release.IMAGE+self.first['manifest']['image']+'\nADMIN_DEPLOY_REVISION='+'1'*40+'\n')
        w.env.chmod(0o600)
        with patch.object(w,'run') as calls,patch.object(w,'verify_image'),patch.object(w,'health',return_value=None):
            w.switch(w.stage(self.first),w.stage(self.second))
            self.assertIn('EXTRA=preserve',w.env.read_text())
            self.assertEqual(w.current()['sha'],'2'*40)
            self.assertIn('--no-deps',calls.call_args.args)
            self.assertEqual(calls.call_args.args[-1],'admin')
