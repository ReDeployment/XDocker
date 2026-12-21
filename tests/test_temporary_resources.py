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
