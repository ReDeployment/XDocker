"""Product CLI contract tests. No network, node services, or build containers."""
import gzip
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import xdocker_build_node as node

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader('build_client',str(ROOT/'scripts/xdocker-build'))
cli = importlib.util.module_from_spec(importlib.util.spec_from_loader('build_client',loader))
loader.exec_module(cli)


class ClientTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root/'project'
        self.repo.mkdir()
        old = Path.cwd()
        self.addCleanup(os.chdir,old)
        os.chdir(self.repo)
        self.config = self.root/'client.json'
        self.profile = dict(hostname='build-a',checkout='/opt/x docker',ssh='build-alias')
        self.save()
        env = patch.dict(os.environ,XDOCKER_BUILD_CONFIG=str(self.config),GIT_CONFIG_GLOBAL=os.devnull,
                         GIT_CONFIG_NOSYSTEM='1')
        env.start()
        self.addCleanup(env.stop)
        # Do not pass the parent test suite's admission id to mock client calls.
        path = self.repo/'.xdocker'
        path.mkdir()
        self.task = path/'build.yaml'
        self.task.write_text(json.dumps(dict(project='example',tasks=dict(check=dict(
            kind='test',dir='src',command=['python3','x.py','two words'])))))
        Path('src').mkdir()
        Path('src/x.py').write_text('original\n')
        Path('src/.env.local').write_text('ignore')
        Path('src/run.sh').write_text('#!/bin/sh\n')
        Path('src/run.sh').chmod(0o700)
        for argv in (['init','-q'],['add','.'],['-c','user.name=Fixture','-c','user.email=test@example.invalid',
                     '-c','commit.gpgsign=false','commit','-qm','initial']):
            subprocess.run(['git',*argv],check=True)

    def save(self):
        self.config.write_text(json.dumps(dict(default='lab',nodes=dict(lab=self.profile))))
        self.config.chmod(0o600)

    def invoke(self, args, nested=False):
        with patch.object(sys,'argv',['xdocker-build',*args]), \
             patch.dict(os.environ,{'XDOCKER_JOB_ID':'active' if nested else ''}), \
             patch.object(cli,'submit',return_value=37) as send, \
             patch.object(cli.sp,'call',return_value=0) as call, \
             patch('sys.stdout',new_callable=io.StringIO) as stdout:
            # Git helpers use check_output (run/Popen), never the client call mock.
            result = cli.main()
            return result,send,call,stdout.getvalue()

    def test_documented_project_and_protocol(self):
        spec = json.loads((ROOT/cli.TASK_FILE).read_text())
        self.assertEqual(spec['tasks']['check-cli']['kind'],'test')
        guide = (ROOT/'docs/guides/admin/xdocker-build.md').read_text()
        self.assertIn('xdocker-build run --task check-cli',guide)
        self.assertIn('xdocker-build jobs --project XDocker',guide)
        self.assertIn('xdocker-build node list',guide)
        self.assertEqual(cli.PROTOCOL,node.PROTOCOL)
        self.assertEqual(cli.KINDS,node.KINDS)
        result,_,_,text = self.invoke(['node','list','--json'])
        self.assertEqual(json.loads(text)[0]['name'],'lab')
        for args in (['doctor','--json'],['jobs','--project','example','--limit','12']):
            _,_,call,_ = self.invoke(args)
            target = call.call_args.args[0]
            self.assertEqual(target[0],'ssh')
            self.assertIn('-oStrictHostKeyChecking=yes',target)
            self.assertIn(args[0],target[-1])
            self.assertIn("'/opt/x docker/scripts/xdocker_build_node.py'",target[-1])

    def test_working_and_commit_separation(self):
        Path('src/x.py').write_text('working')
        Path('src/new.go').write_text('new')
        Path('src/app.db').touch()
        Path('src/node_modules').mkdir()
        Path('src/node_modules/lib.ts').touch()
        self.task.write_text(self.task.read_text().replace('two words','changed'))
        digests = set()
        for mode in ('committed','workspace'):
            args = ['run','--task','check','--source','ci']
            if mode=='committed':
                args += ['--ref','HEAD']
            rc,send,_,_ = self.invoke(args)
            self.assertEqual(rc,37)
            _,params,head,payload = send.call_args.args
            self.assertEqual(params,['run','example','test','ci','1800'])
            meta = node.metadata(io.BytesIO(head),'example','test','ci')
            self.assertEqual(meta['command'][-1],'changed' if mode=='workspace' else 'two words')
            self.assertEqual(meta['revision'].startswith('working@'),mode=='workspace')
            dest = self.root/mode
            dest.mkdir()
            node.unpack(io.BytesIO(payload.getvalue()),meta,dest)
            self.assertEqual((dest/'src/x.py').read_text(),'working' if mode=='workspace' else 'original\n')
            self.assertTrue(os.access(dest/'src/run.sh',os.X_OK))
            self.assertEqual((dest/'src/new.go').exists(),mode=='workspace')
            self.assertFalse((dest/'src/.env.local').exists())
            self.assertFalse((dest/'src/app.db').exists())
            self.assertFalse((dest/'src/node_modules').exists())
            digests.add(meta['sha256'])
        self.assertEqual(len(digests),2)

    def test_preview_never_connects(self):
        rc,send,call,text = self.invoke(['run','--dir','src','--list'])
        self.assertEqual(rc,0)
        self.assertEqual(set(text.splitlines()),{'src/run.sh','src/x.py'})
        send.assert_not_called()
        call.assert_not_called()
        Path('src/key.py').write_text('-----BEGIN PRIVATE KEY-----\n')
        with self.assertRaises(ValueError):
            self.invoke(['run','--task','check'])
        Path('src/key.py').unlink()
        Path('src/link.go').symlink_to('x.py')
        with self.assertRaises(ValueError):
            self.invoke(['run','--task','check'])

    def test_plain_yaml_and_argv(self):
        self.task.write_text('project: example\ntasks:\n  check:\n    kind: build\n    command: echo "a b"\n')
        _,send,_,_ = self.invoke(['run','--task','check'])
        self.assertEqual(json.loads(send.call_args.args[2])['command'],['echo','a b'])
        for source in ('terminal','ci','codex','claude','agy'):
            command = ['echo','a b','$(command)','--project','other','']
            _,send,_,_ = self.invoke(['run','--kind','pack','--source',source,'--',*command])
            self.assertEqual(send.call_args.args[1][3],source)
            self.assertEqual(json.loads(send.call_args.args[2])['command'],command)
            self.assertNotIn('$(command)',str(send.call_args.args[1]))

    def test_reject_implicit_routing_and_nested_submit(self):
        for args in (['--task','unknown'],['--dir','../bad','--list'],['--node','unknown','--list'],
                     ['--task','check','--','date'],['--task','check','--kind','test'],
                     ['--task','check','--wait','-1'],['--source','bad name','--task','check']):
            with self.assertRaises(ValueError):
                self.invoke(['run',*args])
        with self.assertRaises(ValueError):
            self.invoke(['run','--task','check'],nested=True)
        self.task.write_text('{"project":"x","node":"another"}')
        with self.assertRaises(ValueError):
            self.invoke(['run','--list'])
        self.profile['ssh']='-oProxyCommand=bad'
        self.save()
        with self.assertRaises(ValueError):
            cli.config()
        self.profile['ssh']='alias'
        self.save()
        self.config.chmod(0o666)
        with self.assertRaises(ValueError):
            cli.config()
        with patch.object(sys,'platform','darwin'),self.assertRaises(ValueError):
            cli.transport(dict(checkout='/opt/xd',local=True,hostname='lab'),['doctor'])

    def test_malformed_stream_rejected(self):
        line = lambda path: (json.dumps([path,False,1,hashlib.sha256(b'a').hexdigest()])+'\n').encode()
        record = line('src/ok')
        for i,(header,content) in enumerate([(line('../outside'),b'a'),(line('/tmp/escape'),b'a'),
                              (line('other/name'),b'a'),(line('src/.git/HEAD'),b'a'),(record,b'b'),
                              (record,b''),(record,b'a!')]):
            meta = dict(files=1,size=1,scope='src',sha256=hashlib.sha256(header).hexdigest())
            dest = self.root/str(i)
            dest.mkdir()
            with self.assertRaises(ValueError):
                node.unpack(io.BytesIO(gzip.compress(header+content)),meta,dest)
        self.assertFalse((self.root/'outside').exists())

    def test_reject_orphan_or_renamed_owners(self):
        (self.root/'cgroup.procs').write_text(str(os.getpid())+'\n99999999\n')
        self.assertTrue(node.referenced(self.repo,self.root))
        with patch.object(node,'NODE_CONFIG',self.config):
            self.config.write_text(json.dumps(dict(state=str(self.repo),runtime=str(self.root))))
            self.repo.chmod(0o700)
            with self.assertRaises(ValueError):
                node.locations()
            (self.repo/'enabled').touch()
            (self.repo/'usage.sqlite3').touch()
            self.assertEqual(node.locations(),(self.repo,self.root))
            self.config.chmod(0o644)
            with self.assertRaises(ValueError):
                node.locations()

    def test_busy_or_unverified_node_gets_no_payload(self):
        for code,notice in ((124,'排队超时'),(255,'SSH 连接失败'),(125,'节点未确认就绪')):
            proc = MagicMock()
            proc.stdout.readline.return_value = b''
            proc.wait.return_value = code
            with patch.object(cli.sp,'Popen') as start, patch('sys.stderr',new_callable=io.StringIO) as stderr:
                start.return_value.__enter__.return_value = proc
                self.assertEqual(cli.submit(self.profile,[],b'header',io.BytesIO(b'body')),code)
                self.assertIn(notice,stderr.getvalue())
                proc.stdin.write.assert_not_called()

    def test_read_only_job_query(self):
        with patch.object(node,'locations',return_value=(self.repo,self.root)):
            with self.assertRaises(node.sqlite3.OperationalError):
                node.status(['jobs','json','2',''])
        self.assertFalse((self.repo/'usage.sqlite3').exists())

    def test_short_layout_needs_explicit_client_and_node_support(self):
        _,send,_,_ = self.invoke(['run','--task','check','--artifact-layout','short'])
        self.assertEqual(send.call_args.args[1][0],'run-short')
        _,send,_,_ = self.invoke(['run','--task','check'])
        self.assertEqual(send.call_args.args[1][0],'run')

    def test_short_layout_matches_original_tool_id_preserving_the_full_receipt(self):
        (self.root/'artifacts-12345678').mkdir()
        (self.root/'job.abcdabcd').mkdir()
        with patch.object(node.secrets,'token_hex',side_effect=['12345678','abcdabcd','abc123ef']):
            job = node.workspace(self.root,'short')
        self.assertEqual(job.name,'job.abc123ef')
        out = job/'output'
        out.mkdir(mode=0o700)
        (out/'source.txt').write_text('mock')
        receipt = dict(job_id='e'*32,layout='short',tool_id=job.name)
        with patch.object(sys,'stderr',new_callable=io.StringIO) as err:
            node.export(job,receipt)
        dest = self.root/'artifacts-abc123ef'
        self.assertIn('Home artifacts: '+str(dest),err.getvalue().splitlines())
        self.assertEqual(json.loads((dest/'.xdocker-receipt.json').read_text())['job_id'],'e'*32)
        out.mkdir(mode=0o700)
        (out/'other').touch()
        with self.assertRaisesRegex(ValueError,'已存在'):
            node.export(job,receipt)

    def test_receipt_and_unsafe_outputs(self):
        job = self.root/'job.unique'
        out = job/'output'
        out.mkdir(mode=0o700,parents=True)
        (out/'link').symlink_to('/dev/null')
        receipt = dict(job_id='f'*32)
        with self.assertRaises(ValueError):
            node.export(job,receipt)
        (out/'link').unlink()
        (out/'text').write_text('hello')
        node.export(job,receipt)
        dest = self.root/('artifacts-'+receipt['job_id'])
        manifest = json.loads((dest/'.xdocker-receipt.json').read_text())
        self.assertEqual(manifest['artifacts'][0]['sha256'],hashlib.sha256(b'hello').hexdigest())
        self.assertNotIn('command',manifest)
