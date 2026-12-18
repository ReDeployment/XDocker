"""Console -> node contract with an isolated workstation and no external services."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import sys
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

from flask import Flask
import build_config as bc
import workstation as ws
import xdocker_build_node as node

spec = importlib.util.spec_from_file_location('workstation_run',node.RUNNER)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class BuildConfigTest(unittest.TestCase):
    route = '/api/resources/build-config'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base/'workstation'
        self.root.mkdir(mode=0o700)
        (self.root/'enabled').touch()
        with ws.database(self.root, init=True) as db:
            db.execute("INSERT INTO jobs(project,status,created) VALUES('tool','running',123)")
        self.config = base/'build-node.json'
        self.config.write_text(json.dumps(dict(state=str(self.root), runtime=str(base))))
        self.config.chmod(0o600)
        for module in (bc, node):
            ctx = patch.object(module,'NODE_CONFIG',self.config)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.app = Flask(__name__)
        self.app.config.update(NATIVE_MODE=True, NATIVE_OPERATIONS_ENABLED=True,
                               HOST_ROOT=str(Path(__file__).resolve().parents[1]), TESTING=True)
        self.audit = Mock()
        bc.register_build_config(self.app,base,self.audit)
        self.client = self.app.test_client()

    def save(self, action='project', name='tool', previous='initial', **fields):
        body = dict(action=action,previous=previous)
        if action != 'node':
            body['project'] = name
        if 'direct' in fields:
            body['direct'] = fields.pop('direct')
        if action != 'reset':
            body['rule'] = dict(bc.DEFAULT_RULE, **fields)
        return self.client.post(self.route,json=body)

    def test_empty_settings_do_not_imply_registration(self):
        data = self.client.get(self.route).get_json()
        self.assertEqual(data['config']['projects'],{})
        self.assertEqual(data['projects'],[dict(project='tool',jobs=1,running=1,waiting=0,last=123,sources=[])])
        self.assertEqual(bc.authorize(self.root,'tool','build',1800),1800)
        self.assertEqual(data['config']['node'],bc.DEFAULT_RULE)

    def test_caps_and_allowed_types_intersect_without_changing_scheduler(self):
        rev = self.save('node',wait=300,kinds=['test','build']).get_json()['config']['revision']
        result = self.save(previous=rev,wait=400,kinds=['test','pack'])
        self.assertEqual(result.status_code,200)
        self.assertEqual(bc.authorize(self.root,'tool','test',500),300)
        self.assertEqual(bc.authorize(self.root,'tool','test',0),0)
        for kind in ('pack','build'):
            with self.assertRaisesRegex(ValueError,'未开放'):
                bc.authorize(self.root,'tool',kind,100)
        with ws.database(self.root) as db:
            self.assertEqual(ws.policy(db),ws.DEFAULT)
            self.assertEqual(db.execute('SELECT status FROM jobs').fetchone()[0],'running')
        self.assertEqual(self.audit.call_count,2)

    def test_pause_precedes_scheduler_and_reset_restores_default(self):
        rev = self.save(enabled=False).get_json()['config']['revision']
        args = [node.PROTOCOL,socket.gethostname(),'run','tool','test','claude','50']
        # Transport and cgroup are mocked. Exercise the real CLI argument handoff.
        with patch.object(node,'os') as process, patch.object(node,'locations',return_value=(self.root,self.root)):
            process.getuid.return_value = 1000
            process.getenv.return_value = None
            node.main(args)
            process.execv.assert_called_once()
            command = process.execv.call_args.args[1]
        self.assertIn('claude',command)
        argv = [str(node.RUNNER),'--entered','0'*32,*command[command.index(str(node.RUNNER))+1:]]
        with patch.object(sys,'argv',argv), patch.object(runner,'check_scope',return_value='/mock'), \
                patch.object(runner,'Job') as jobs, patch.object(runner.signal,'signal'), \
                patch.object(runner.subprocess,'Popen') as child:
            with self.assertRaisesRegex(ValueError,'项目 tool 已暂停'):
                runner.main()
            jobs.assert_not_called()
            child.assert_not_called()
            self.assertEqual(bc.authorize(self.root,'Tool','test',20),20)
            self.assertEqual(self.save('reset',previous=rev).status_code,200)
            jobs.return_value.acquire.return_value = ''
            child.return_value.wait.return_value = 0
            self.assertEqual(runner.main(),0)
            jobs.assert_called_once()
            child.assert_called_once()
        self.assertEqual(self.client.get(self.route).get_json()['config']['projects'],{})

    def test_opt_in_applies_to_exact_project_for_all_sources_and_stays_in_sync(self):
        data = self.save(direct=True,kinds=['pack'],wait=12).get_json()['config']
        self.assertEqual(data['direct'],['tool'])
        self.assertEqual(bc.authorize(self.root,'tool','pack',120,direct=True),12)
        self.assertEqual(bc.authorize(self.root,'tool','pack',3,direct=True),3)
        self.assertEqual(bc.authorize(self.root,'Tool','test',120,direct=True),120)
        self.assertEqual(bc.authorize(self.root,'-legacy','test',120,direct=True),120)
        for source in ('px-plugin','publisher-bootstrap','ssh','agy'):
            with patch.object(sys,'argv',['runner','--state',str(self.root),'--entered','0'*32,
                       '--project','tool','--source',source,'--kind','test','--','unreachable']), \
                    patch.object(runner,'check_scope',return_value='/mock'), patch.object(runner,'Job') as jobs:
                with self.assertRaisesRegex(ValueError,'未开放任务类型'):
                    runner.main()
                jobs.assert_not_called()
        self.assertEqual(self.save(direct=False,previous='initial').status_code,409)
        data = self.save(previous=data['revision'],enabled=False).get_json()['config']
        self.assertEqual(data['direct'],['tool'])
        with self.assertRaisesRegex(ValueError,'项目 tool 已暂停'):
            bc.authorize(self.root,'tool','pack',120,direct=True)
        data = self.save('reset',previous=data['revision']).get_json()['config']
        self.assertEqual(data['direct'],[])
        self.assertEqual(bc.authorize(self.root,'tool','pack',120,direct=True),120)

    def test_default_legacy_scope_and_shared_node_limit(self):
        self.assertEqual(self.save(direct='false').status_code,400)
        self.assertEqual(self.save('node',direct=True).status_code,400)
        data = self.save('node',enabled=False).get_json()['config']
        self.assertEqual(bc.authorize(self.root,'tool','pack',120,direct=True),120)
        data = self.save(direct=True,previous=data['revision']).get_json()['config']
        with self.assertRaisesRegex(ValueError,'构建节点'):
            bc.authorize(self.root,'tool','pack',120,direct=True)
        self.save(direct=False,previous=data['revision'])
        self.assertEqual(bc.authorize(self.root,'tool','pack',120,direct=True),120)
        with self.assertRaisesRegex(ValueError,'构建节点'):
            bc.authorize(self.root,'tool','pack',120)

    def test_unset_job_id_does_not_allow_reentering_an_existing_scope(self):
        with patch.object(sys,'argv',['runner','--state',str(self.root),'--project','tool',
                    '--kind','pack','--','unreachable']), patch.object(runner,'os') as proc, \
                patch.object(Path,'read_text',return_value='0::/xdockerwork.slice/xdjob-'+'0'*32+'.scope'):
            proc.getenv.return_value = None
            with self.assertRaises(SystemExit):
                runner.main()
            proc.execvp.assert_not_called()

    def test_global_pause_cannot_be_overridden(self):
        rev = self.save('node',enabled=False).get_json()['config']['revision']
        self.assertEqual(self.save(previous=rev).status_code,200)
        with self.assertRaisesRegex(ValueError,'构建节点'):
            bc.authorize(self.root,'tool','test',0)

    def test_reject_stale_or_concurrent_changes(self):
        def submit(name):
            with self.app.test_client() as client:
                return client.post(self.route,json=dict(action='project',project=name,
                    previous='initial',rule=bc.DEFAULT_RULE)).status_code
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(submit,['plugin','core'])),[200,409])
        self.assertEqual(len(self.client.get(self.route).get_json()['config']['projects']),1)
        self.audit.assert_called_once()

    def test_schema_refuses_commands_and_invalid_fields(self):
        for rule in [dict(enabled=1),dict(command=['make']),dict(wait=True),dict(wait=86401),
                     dict(wait=-1),dict(kinds=[]),dict(kinds=['build','build']),dict(kinds=['shell'])]:
            self.assertEqual(self.save(**rule).status_code,400)
        self.assertEqual(self.save(name='../bad').status_code,400)
        self.assertEqual(self.client.post(self.route,json=dict(action='node',rule=bc.DEFAULT_RULE,
                         previous='initial',checkout='/tmp')).status_code,400)
        self.audit.assert_not_called()

    def test_readonly_and_wrong_user_config(self):
        self.app.config['NATIVE_OPERATIONS_ENABLED'] = False
        self.assertFalse(self.client.get(self.route).get_json()['writable'])
        self.assertEqual(self.save().status_code,403)
        self.app.config['NATIVE_OPERATIONS_ENABLED'] = True
        self.config.chmod(0o644)
        self.assertEqual(self.save().status_code,503)
        self.app.config['NATIVE_MODE'] = False
        self.assertFalse(self.client.get(self.route).get_json()['enabled'])
        self.assertEqual(self.save().status_code,403)
        self.audit.assert_not_called()

    def test_corrupt_settings_fail_closed(self):
        with ws.database(self.root,write=True) as db:
            db.execute('INSERT INTO settings VALUES(?,?)',(bc.BUILD_SETTINGS,'{}'))
        with self.assertRaises(ValueError):
            bc.authorize(self.root,'tool','test',300)
        self.assertEqual(self.save().status_code,503)
