"""In-process tests for project identities and paginated workstation views."""
import json
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'services/admin'))
import workstation as ws
import test_admin
from native_services import default_policy


class ProjectHistoryTests(unittest.TestCase):
    setUp = test_admin.AdminTests.setUp
    post = test_admin.AdminTests.post
    login = test_admin.AdminTests.login
    url = '/api/resources/workstation'

    def prepare(self):
        self.login()
        self.app.config.update(NATIVE_MODE=True, NATIVE_OPERATIONS_ENABLED=True)
        self.hub = self.app.extensions['service_hub']
        policy = default_policy()
        policy['revision'] = 2
        for i, name in enumerate(['craft', 'court', 'court-api']):
            policy['endpoints'][name] = dict(scheme='http', host='127.0.0.1', port=3400+i,
                                             health_path='/healthz', expected_status=200)
        self.hub.import_policy(policy)
        for name in policy['endpoints']:
            directory = self.hub.root.parent / ('com.powerx.plugin.' + name.split('-')[0])
            directory.mkdir(exist_ok=True)
            self.hub.save(dict(id=name, revision=1, name='项目 '+name, endpoint=name,
                               domain=name+'.home.test', service=None, monitor=None,
                               delivery='source', tls=None, enabled=True, directory=str(directory)))
        self.root = self.hub.root.parent / 'workstation'
        self.root.mkdir(exist_ok=True)
        (self.root/'enabled').write_text('fixture')
        self.now = int(time.time()) - 2
        with ws.database(self.root, init=True) as db:
            sample = dict(at=self.now, ready=True, free=24*ws.GIB, psi=0, sustained=0,
                          disks={'/': 50}, rd=20, wr=800)
            db.execute('INSERT INTO samples VALUES(?,?)', (self.now, json.dumps(sample)))
            db.executemany('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)', [
                (self.now, 'process', 'craft' if i % 2 else 'com.powerx.plugin.craft',
                 f'actor{i:03}', 120-i, i, i/2, 4096-i) for i in range(120)])
            db.executemany('''INSERT INTO jobs(id,project,source,kind,status,created,started,ended,wr)
                VALUES(?,?,?,?,?,?,?,?,?)''', [
                (f'fixture{i:03}', 'court' if i % 2 else 'craft', 'ssh', 'build',
                 'failed' if i%2 else 'done', self.now-i, self.now-i, self.now, i)
                for i in range(151)])
            db.execute("INSERT INTO jobs(id,project,source,kind,status,created) VALUES('a','craft','cli','test','waiting',?)", (self.now,))

    def test_queue_past_100_and_multi_filter(self):
        self.prepare()
        first = self.client.get(self.url).json
        self.assertEqual(first['queue']['total'], 152)
        self.assertEqual(len(first['jobs']), 20)
        self.assertEqual(first['jobs'][0]['id'], 'a')
        with ws.database(self.root, write=True) as db:
            db.execute("INSERT INTO jobs(id,project,source,kind,status,created) VALUES('b','other','cli','test','waiting',?)", (self.now,))
        last = self.client.get(self.url+'?size=50&page=9&anchor='+str(first['queue']['anchor'])).json
        self.assertEqual(last['queue']['page'], 4)
        self.assertEqual([j['id'] for j in last['jobs']], ['fixture001','fixture000'])
        data = self.client.get(self.url+'?project=craft&project=court&source=ssh&kind=build&status=failed&period=24h&search=fixture00').json
        self.assertEqual([j['id'] for j in data['jobs']], ['fixture009','fixture007','fixture005','fixture003','fixture001'])
        data = self.client.get(self.url+f'?period=custom&from={self.now-1}&to={self.now}&project=court').json
        self.assertEqual(len(data['jobs']), 1)
        self.assertEqual(self.client.get(self.url+'?search=项目%20craft').json['queue']['total'],77)
        self.assertEqual(self.client.get(self.url+'?search=absent').json['queue']['total'],0)

    def test_history_combines_labels_and_keeps_whole_window(self):
        self.prepare()
        path = self.url+'?history=1&layer=process'
        report = self.client.get(path+'&group=project').json['history']
        self.assertEqual(report['paging']['total'], 1)
        self.assertEqual(report['projects'][0]['project'], 'craft')
        self.assertEqual(report['projects'][0]['wr'], sum(range(120)))
        for sort, first in [('wr',19), ('cpu',19), ('rd',100), ('peak',100)]:
            page = self.client.get(path+'&group=actor&focus=craft&page=6&sort='+sort).json['history']
            self.assertEqual(page['rows'][0]['actor'], f'actor{first:03}')
            self.assertEqual(page['device']['wr'], 800)
            self.assertEqual(page['trend'], report['trend'])
        jobs = self.client.get(self.url+'?history=1&layer=job&group=actor&focus=court&direction=asc').json['history']
        self.assertEqual(jobs['paging']['total'], 75)
        self.assertEqual(jobs['rows'][0]['id'], 'fixture001')

    def test_ambiguous_links_require_explicit_revocable_choice(self):
        self.prepare()
        url = '/api/service-hub/projects/court/aliases'
        def read():
            return self.client.get('/api/service-hub?links=1').json['identity']
        raw = 'com.powerx.plugin.court'
        index = read()
        self.assertNotIn(raw, index['links'])
        self.assertEqual(index['ambiguous'][raw], ['court', 'court-api'])
        body = dict(revision=index['revision'], aliases=[raw])
        self.assertEqual(self.post(url,body,csrf=False).status_code,403)
        self.app.config['NATIVE_OPERATIONS_ENABLED'] = False
        self.assertEqual(self.post(url,body).status_code,403)
        self.app.config['NATIVE_OPERATIONS_ENABLED'] = True
        self.assertEqual(self.post(url,dict(body,aliases=['craft'])).status_code,409)
        self.assertEqual(self.post(url,body).status_code,200)
        self.assertEqual(self.post(url,body).status_code,409)
        updated = read()
        self.assertEqual(updated['links'][raw], 'court')
        self.assertEqual(self.post('/api/service-hub/projects/court/remove',
                                   dict(revision=1, confirmation='项目 court')).status_code, 409)
        self.assertEqual(self.post(url,dict(revision=updated['revision'],aliases=[])).status_code,200)
        self.assertNotIn(raw,read()['links'])
        self.assertEqual(len(self.hub.listing()['project_groups']), 3)

    def test_unavailable_registry_preserves_raw_history(self):
        from unittest.mock import patch
        from registry_store import RegistryError
        self.prepare()
        with patch.object(self.hub.store, 'connection', side_effect=RegistryError('unavailable')):
            report = self.client.get(self.url+'?history=1&group=project').json
        self.assertTrue(any('原始标识' in alert for alert in report['alerts']))
        self.assertEqual(report['history']['paging']['total'], 2)

    def test_reject_invalid_sort_window_and_page(self):
        self.prepare()
        for query in ('size=21','page=0','status=fake','kind=bad','period=custom&from=89&to=88',
                      'period=bad','history=1&sort=untrusted','history=1&direction=wrong','history=1&group=other'):
            self.assertEqual(self.client.get(self.url+'?'+query).status_code,400,query)
