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

    def test_assessment_uses_main_projects_and_ignores_missing_sources(self):
        self.prepare()
        url = '/api/service-hub?links=1'
        self.assertNotIn('assessment', self.client.get(url).json)
        self.assertNotIn('assessment', self.client.get('/api/service-hub?assessment=1').json)
        with ws.database(self.root, write=True) as db:
            db.execute("UPDATE jobs SET project='com.powerx.plugin.craft' WHERE id='fixture000'")
        data = self.client.get(url+'&assessment=1').json
        checks = data['assessment']
        self.assertEqual(checks['tasks']['craft']['total'], 77)
        self.assertEqual(checks['tasks']['craft']['active'], 1)
        self.assertEqual(checks['tasks']['court']['failed'], 75)
        self.assertIsNone(checks['backup'])
        self.assertIsNone(checks['directory'])
        self.assertEqual(checks['paths']['court']['path'], checks['paths']['court-api']['path'])
        self.assertNotEqual(checks['paths']['craft']['path'], checks['paths']['court']['path'])
        self.assertTrue(all(not p['health'] for p in data['projects']))

    def test_project_health_projection_honors_scope_version_and_hides_other_paths(self):
        self.prepare()
        folder = self.hub.root.parent/'source-protection'
        folder.mkdir(mode=0o700,exist_ok=True)
        folder.chmod(0o700)
        path = str(self.hub.root.parent/'com.powerx.plugin.craft')
        from host_metrics import atomic_json
        pair = dict(source='private-source-id', private='private-config-id')
        rec = dict(finished=self.now, paths=[path],scope_versions={path:'v1'}, snapshots=pair)
        atomic_json(folder/'report.json',dict(enabled=True, heartbeat=self.now,
            projects=[dict(dir=path, selected=2, totals={'version':'v1'}, changed=2, ahead=1),
                      dict(dir='/private/not-registered',changed=33)],
            drills=[dict(disk='backup1', snapshots=pair, at=self.now),
                    dict(disk='backup1', snapshots=dict(pair, private='other'), at=self.now+1),
                    dict(disk='backup2', snapshots=pair, at=self.now+2)],
            errors={'backup2':'internal detail'}, latest={'backup1':rec,'backup2':dict(rec,scope_versions={path:'v0'})}))
        data = self.client.get('/api/service-hub?links=1&assessment=1').json['assessment']['backup']
        self.assertEqual(data['projects']['craft']['snapshots'], {'backup1':self.now})
        self.assertEqual(data['projects']['craft']['verified'], {'backup1':self.now})
        self.assertNotIn('private-config-id', json.dumps(data))
        self.assertEqual(data['errors'],['backup2'])
        self.assertNotIn('/private/',json.dumps(data))
        self.assertNotIn('internal detail',json.dumps(data))

    def test_standalone_uses_project_and_instance_independently(self):
        import project_health as health
        from unittest.mock import patch
        self.prepare()
        base = self.hub.root.parent
        root = base/'standalone'
        source = base/'PowerX'
        (source/'.git').mkdir(parents=True)
        with patch.multiple(health, STANDALONE=root, CORE_REPO=str(source), RUNTIME=base/'runtime'):
            for key, role in [('powerx', 'default'), ('padelu', 'dev'), ('smart-home', 'prod')]:
                deployment = root/key
                instance = deployment/'instances'/role
                instance.mkdir(parents=True)
                runtime = base/'runtime'/key
                runtime.mkdir(parents=True)
                marker = runtime/'instance.path'
                marker.write_text(str(instance))
                def inspect():
                    loc = dict(path=str(deployment), state='valid')
                    health.source_locations([dict(id=key, delivery='image')], {key:loc})
                    return loc
                loc = inspect()
                self.assertEqual(loc['instance'], str(instance))
                self.assertEqual(loc['runtime'], str(runtime))
                self.assertNotIn('naming', loc)
                self.assertEqual(loc.get('source'), str(source) if key == 'powerx' else None)
                marker.write_text(str(root/'powerx/instances/default') if key != 'powerx' else str(source))
                self.assertFalse(inspect()['linked'])
                marker.unlink()
                marker.symlink_to(source)
                self.assertFalse(inspect()['linked'])
            loc = dict(path=str(root/'padelu'), state='valid')
            health.source_locations([dict(id='other', delivery='image')], {'other':loc})
            self.assertTrue(loc['nameConflict'])
            self.assertNotIn('runtime', loc)

    def test_workspace_evidence_separates_deployment_and_filters_siblings(self):
        import project_health as health
        from unittest.mock import patch
        self.prepare()
        base = self.hub.root.parent
        runtime = base/'runtime/powerx-home'
        deployment = base/'standalone/powerx-home'
        source = base/'PowerX'
        instance = deployment/'instances/powerx-home'
        instance.mkdir(parents=True)
        runtime.mkdir(parents=True)
        (source/'.git').mkdir(parents=True)
        marker = runtime/'instance.path'
        project = dict(id='powerx-home', delivery='image')
        paths = {'powerx-home': dict(path=str(deployment), state='valid')}
        with patch.object(health.powerx_evidence, 'CORE_DEPLOY', str(deployment)), patch.multiple(
                health, CORE_REPO=str(source), RUNTIME=runtime.parent):
            marker.write_text('wrong')
            health.source_locations([project], paths)
            self.assertFalse(paths['powerx-home']['linked'])
            target = deployment.parent/'powerx'
            self.assertEqual(paths['powerx-home']['naming'], dict(project='powerx', deployment=str(target),
                             instance=str(target/'instances/default'), runtime=str(runtime.parent/'powerx')))
            self.assertNotIn('source', paths['powerx-home'])
            marker.write_text(str(instance)+'\n')
            health.source_locations([project], paths)
            self.assertEqual(paths['powerx-home']['source'], str(source))
            self.assertEqual(paths['powerx-home']['integration'], 'develop')
            self.assertEqual(paths['powerx-home']['taskRoot'], '/data/worktrees/PowerX')
        row = dict(common=str(source/'.git'), branch='feature', head='a'*40, ahead=1, changed=2,
                   upstream='origin/feature', upstreamAhead=3, upstreamBehind=4, snapshots={}, off=False, incomplete=False)
        report = dict(rows={str(source): row, str(base/'PowerX-develop'): dict(row, branch='develop'),
                            '/data/worktrees/PowerX/task': dict(row, branch='(detached)'),
                            '/private/other': dict(row, common='/private/other/.git')})
        health.bind_inventory(report, paths)
        trees = report['projects']['powerx-home']['trees']
        self.assertEqual((trees[0]['ahead'], trees[0]['upstreamAhead'], trees[0]['upstreamBehind']), (1, 3, 4))
        self.assertEqual([(t['main'], t['standard']) for t in trees],
                         [(True, False), (False, False), (False, True)])
        self.assertNotIn('/private', json.dumps(report))

    def test_unassigned_task_is_only_a_hint(self):
        import project_health as health
        self.prepare()
        with ws.database(self.root, write=True) as db:
            db.execute("UPDATE jobs SET project='PowerX' WHERE id='fixture000'")
        index = dict(names={'powerx-home':'PowerX'}, links={}, ambiguous={})
        hints = {}
        self.assertNotIn('powerx-home', health.scheduled(self.root, index, self.now+3, hints))
        self.assertEqual(hints, {'powerx-home':[dict(label='PowerX', total=1)]})
        index['names']['other'] = 'powerx'
        hints = {}
        health.scheduled(self.root, index, self.now+3, hints)
        self.assertFalse(hints)

    def test_progress_does_not_resolve_health_or_edit_the_registry(self):
        self.prepare()
        route = '/api/service-hub/projects/craft/follow-up'
        form = dict(revision=1, number=0, stage='sent')
        self.app.config['NATIVE_OPERATIONS_ENABLED'] = False
        self.assertEqual(self.post(route, form).status_code, 403)
        self.app.config['NATIVE_OPERATIONS_ENABLED'] = True
        self.assertEqual(self.post(route, dict(form, stage='delete')).status_code, 409)
        self.assertEqual(self.post(route, dict(form, revision=2)).status_code, 409)
        self.assertEqual(self.post(route, form).status_code, 200)
        self.assertEqual(self.post(route, form).status_code, 409)
        self.assertEqual(self.post(route, dict(form, number=1, stage='reported')).status_code, 200)
        fresh = self.client.get('/api/service-hub?links=1&assessment=1').json
        self.assertEqual([r['stage'] for r in fresh['assessment']['progress']['craft']], ['reported', 'sent'])
        self.assertTrue(all(p['revision']==1 and not p['health'] for p in fresh['projects']))

    def test_source_task_requires_full_id_and_failure_count_is_global(self):
        self.prepare()
        data = self.client.get(self.url+'?id=fixture102').json
        self.assertEqual([j['id'] for j in data['jobs']], ['fixture102'])
        self.assertEqual(data['failed_24h'],75)
        self.assertEqual(self.client.get(self.url+'?id=fixture10').json['jobs'],[])
        self.assertEqual(self.client.get(self.url+'?id=craft').json['jobs'],[])
        self.assertEqual(self.client.get(self.url+'?id='+'x'*81).status_code,400)
        with ws.database(self.root,write=True) as db:
            db.execute("UPDATE jobs SET created=? WHERE id='fixture101'",(self.now-90000,))
        self.assertEqual(self.client.get(self.url+'?status=waiting').json['failed_24h'],74)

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

    def test_history_keeps_late_samples_out_of_paging_and_group_details(self):
        self.prepare()
        team = self.group_change('save', id='', name='Tools', projects=['craft'])
        path = self.url+'?history=1&team='+team
        report = self.client.get(path+'&group=team&snapshot=latest').json['history']
        with ws.database(self.root, write=True) as db:
            stamp = self.now + 1
            db.execute('INSERT INTO samples VALUES(?,?)', (stamp, json.dumps(dict(ws.latest(db), at=stamp, rd=8, wr=900))))
            db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',
                       (self.now-60, 'process', 'craft', 'late', 1, 2000, 1, 4096))
        fixed = path+'&end='+str(report['end'])+'&snapshot='+report['snapshot']
        for view in ('team', 'project', 'actor&page=6'):
            result = self.client.get(fixed+'&group='+view).json['history']
            self.assertEqual(result['device'], report['device'])
            self.assertEqual(result['trend'], report['trend'])
            self.assertEqual(result['snapshot'], report['snapshot'])
        refreshed = self.client.get(path+'&group=team&snapshot=latest').json['history']
        self.assertEqual(refreshed['device']['wr'], 1700)
        self.assertEqual(refreshed['projects'][0]['wr'], sum(range(120))+2000)
        self.assertNotEqual(refreshed['snapshot'], report['snapshot'])
        for value in ('', '-1-123', '1-x', '1-2-3', '1-'+'9'*20):
            self.assertEqual(self.client.get(path+'&snapshot='+value).status_code, 400)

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

    groups = '/api/service-hub/groups'

    def organization(self):
        return self.client.get('/api/service-hub?links=1').json['identity']['org']

    def group_change(self, action, **fields):
        payload = dict(action=action, revision=self.organization()['revision'], **fields)
        response = self.post(self.groups, payload)
        self.assertEqual(response.status_code, 200, response.json)
        return response.json['id']

    def test_membership_is_exclusive_reclassifies_history_and_does_not_touch_entries(self):
        self.prepare()
        before = self.hub.listing()['projects']
        initial = self.organization()
        key = self.group_change('save', id='', name='Business', projects=['craft','court'])
        self.assertEqual(self.client.get(self.url+'?team='+key).json['queue']['total'], 152)
        self.assertEqual(self.client.get(self.url+'?team='+key+'&project=court').json['queue']['total'],75)
        self.assertEqual(self.client.get(self.url+'?team=unknown').status_code,400)
        path = self.url+'?history=1&group=team'
        stats = self.client.get(path).json['history']
        self.assertEqual(stats['projects'][0]['project'], key)
        self.assertEqual(stats['projects'][0]['wr'], sum(range(120)))
        self.assertEqual(stats['device']['wr'],800)
        other = self.group_change('save', id='', name='Second', projects=['court'])
        self.assertEqual(self.organization()['members'], {'court':other,'craft':key})
        self.assertEqual(self.client.get(self.url+'?team='+key).json['queue']['total'],77)
        counts = self.client.get(path+'&layer=job').json['history']['projects']
        self.assertEqual({p['project']:p['jobs'] for p in counts},{key:76,other:75})
        self.assertEqual(sum(row['wr'] for row in counts), sum(range(151)))
        self.group_change('assign', id='', projects=['court'])
        self.assertEqual(self.client.get(self.url+'?team=_none').json['queue']['total'],75)
        self.group_change('delete', id=other)
        self.group_change('tags', project='craft',tags=['Go','Go','Frontend'])
        self.assertEqual(self.organization()['tags']['craft'],['Frontend','Go'])
        self.assertEqual(self.hub.listing()['projects'],before)
        self.assertEqual(self.post(self.groups,dict(action='restore',revision=initial['revision'])).status_code,409)

    def test_group_writes_require_permission_and_valid_projects(self):
        self.prepare()
        rev = self.organization()['revision']
        body=dict(action='save',revision=rev,id='',name='Example',projects=['craft'])
        self.assertEqual(self.post(self.groups,body,csrf=False).status_code,403)
        self.app.config['NATIVE_OPERATIONS_ENABLED']=False
        self.assertEqual(self.post(self.groups,body).status_code,403)
        self.app.config['NATIVE_OPERATIONS_ENABLED']=True
        for patch in [dict(projects=['craft','unknown']),dict(projects=['craft','craft']),
                      dict(name=' '),dict(rule={}),dict(id='bad')]:
            self.assertEqual(self.post(self.groups,dict(body,**patch)).status_code,409)
        self.assertEqual(self.organization()['members'],{})
        key=self.group_change('save',id='',name='A',projects=['court'])
        for fields in [dict(action='delete',id=key),dict(action='save',id='',name='a',projects=[]),
                       dict(action='policy',id=key,rule=dict(enabled=True,kinds=[],wait=-1))]:
            self.assertEqual(self.post(self.groups,dict(fields,revision=self.organization()['revision'])).status_code,409)

    def test_suggestions_never_assign_or_disclose_remotes(self):
        self.prepare()
        for name,url in [('court','git@host.test:owner/plugin.git'),('craft','https://user:secret@host.test/owner/plugin.git')]:
            git = self.hub.root.parent / ('com.powerx.plugin.'+name) / '.git'
            git.mkdir()
            (git/'config').write_text('[remote "origin"]\nurl = '+url+'\n')
        url='/api/service-hub?links=1&suggestions=1'
        result=self.client.get(url).json['suggestions']
        self.assertNotIn('secret',str(result))
        self.assertTrue(any('directory' in row['reasons'] for row in result))
        match=next(row for row in result if 'repository' in row['reasons'])
        self.group_change('ignore', key=match['key'])
        self.assertNotIn(match,self.client.get(url).json['suggestions'])
        self.group_change('restore')
        self.assertIn(match,self.client.get(url).json['suggestions'])
        self.group_change('signals',signals=[])
        self.assertEqual(self.client.get(url).json['suggestions'],[])
        self.assertEqual(self.organization()['members'],{})

    def test_group_rule_intersects_limits_without_enrolling_direct_jobs(self):
        import build_config as bc
        self.prepare()
        group = self.group_change('save',id='',name='Example',projects=['craft'])
        self.group_change('policy',id=group,rule=dict(enabled=True,kinds=['test'],wait=35))
        self.assertEqual(bc.authorize(self.root,'com.powerx.plugin.craft','test',90),35)
        self.assertEqual(bc.authorize(self.root,'craft','test',20),20)
        self.assertEqual(bc.authorize(self.root,'court','build',90),90)
        with self.assertRaises(ValueError):
            bc.authorize(self.root,'craft','build',90)
        self.assertEqual(bc.authorize(self.root,'craft','build',90,direct=True),90)
        with ws.database(self.root,write=True) as db:
            settings = dict(revision='1',node=dict(bc.DEFAULT_RULE,wait=45),
                            projects={'craft':dict(bc.DEFAULT_RULE,wait=25)})
            db.executemany('INSERT INTO settings VALUES(?,?)',
                           [(bc.BUILD_SETTINGS,json.dumps(settings)),(bc.DIRECT_PROJECTS,'["craft"]')])
        self.assertEqual(bc.authorize(self.root,'craft','test',90,direct=True),25)
        self.group_change('policy',id=group,rule=dict(bc.DEFAULT_RULE,enabled=False))
        with self.assertRaises(ValueError):
            bc.authorize(self.root,'craft','test',90,direct=True)
        self.group_change('policy',id=group,rule=None)
        self.assertEqual(bc.authorize(self.root,'craft','test',90),25)
