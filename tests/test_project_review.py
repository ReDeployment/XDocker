"""Only disposable fixtures. Exercise the browser API and the node client against one review ledger."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_admin
from host_metrics import atomic_json
import project_review as reviews
import resource_leases
import review_access
import review_guard
import temporary_resources as api
import temporary_scan as scan
import temporary_tracking as tracking

NOTES = dict(purpose='temporary build output',code='no source',usage='no references',recovery='can rebuild')


class ProjectReviewTests(unittest.TestCase):
    post = test_admin.AdminTests.post
    login = test_admin.AdminTests.login

    def setUp(self):
        test_admin.AdminTests.setUp(self)
        self.login()
        self.app.config.update(NATIVE_MODE=True,NATIVE_OPERATIONS_ENABLED=True)
        self.state = self.root/'state/workstation'
        self.state.mkdir(mode=0o700)
        (self.state/'enabled').touch()
        self.data = self.root/'data'
        self.base = self.data/'runtime'/('home-build-'+str(os.getuid()))
        self.base.mkdir(parents=True,mode=0o700)
        self.job = self.base/'job.demo'
        self.job.mkdir(parents=True,mode=0o700)
        self.file = self.job/'output.tmp'
        self.file.write_text('test')
        self.store = self.app.extensions['service_hub'].store
        with self.store.connection(write=True) as db:
            for project in ('alpha','beta'):
                db.execute("""INSERT INTO projects(id,revision,name,endpoint,domain,delivery,enabled)
                    VALUES(?,1,?,'none',?,'source',1)""",(project,project,project+'.example.test'))
        self.key = self.root/'project.key'
        self.grant = review_access.grant(self.state,self.base,'alpha','codex',self.key)
        fixture = patch.object(review_guard,'references',return_value=(defaultdict(set),set()))
        fixture.start()
        self.addCleanup(fixture.stop)
        self.collect()

    def collect(self):
        start = time.time_ns()
        scanner = scan.Inventory(self.data,{}, {},defaultdict(set),set(),set(),track=True)
        report = scanner.run()
        tracking.reconcile(self.state,scanner,report,start)
        atomic_json(self.state/'temporary-watch.json',dict(active=True,at=start//10**9))
        atomic_json(self.state/'temporary.json',report)
        self.report = report
        self.rows = {r['path']:r['id'] for r in report['rows']}
        self.root_id = self.rows[str(self.job)]

    def snapshot(self):
        result = self.client.get(api.ROUTE)
        self.assertEqual(result.status_code,200,result.json)
        return result.json

    def proposal(self, ids=None, file=False):
        selection = dict(ids=ids or [self.root_id],revision=self.report['revision'])
        preview = self.post(api.ROUTE,dict(action='file-preview' if file else 'preview',**selection))
        self.assertEqual(preview.status_code,200,preview.json)
        return dict(action='file-review-open' if file else 'review-open',project='alpha',confirmed=True,
                    owner='qa',reason='review only',days=7,token=preview.json['token'],**selection)

    def open(self, ids=None, file=False):
        result = self.post(api.ROUTE,self.proposal(ids,file))
        self.assertEqual(result.status_code,200,result.json)
        self.cid, = result.json['ids']
        return self.case()

    def case(self):
        return next(c for c in self.snapshot()['reviews']['cases'] if c['id']==self.cid)

    def admin(self, operation, **data):
        body = dict(action='review-action',id=self.cid,version=self.case()['version'],operation=operation,data=data)
        return self.post(api.ROUTE,body)

    def run_cli(self, action, **extra):
        data = dict(action=action,id=self.cid,version=self.case()['version'])
        return reviews.dispatch(self.state,self.key,{**data,**extra})

    def reply(self, verdict='all', targets=None):
        self.run_cli('claim')
        return self.run_cli('reply',verdict=verdict,targets=targets or [],evidence=NOTES)

    def authorize(self, target=None):
        return self.admin('authorize',target=target or self.root_id,confirm=True,revision=self.report['revision'])

    def test_scope_is_fenced_and_previews_cannot_replay(self):
        self.assertEqual(self.post(api.ROUTE,{**self.proposal(),'confirmed':False}).status_code,409)
        body = self.proposal()
        self.assertEqual(self.post(api.ROUTE,{**body,'path':'/tmp'}).status_code,400)
        self.assertEqual(self.post(api.ROUTE,{**body,'project':'missing'}).status_code,409)
        self.assertEqual(self.post(api.ROUTE,body,csrf=False).status_code,403)
        self.app.config['NATIVE_OPERATIONS_ENABLED'] = False
        self.assertEqual(self.post(api.ROUTE,body).status_code,403)
        self.app.config['NATIVE_OPERATIONS_ENABLED'] = True
        self.assertEqual(self.post(api.ROUTE,body).status_code,200)
        self.assertEqual(self.post(api.ROUTE,body).status_code,409)
        old = self.proposal()
        for key in ('project','confirmed'):
            del old[key]
        self.assertEqual(self.post(api.ROUTE,dict(old,action='decide',decision='retain')).status_code,409)

    def test_pinned_identity_and_project_scope(self):
        c = self.open()
        self.assertEqual(c['review']['phase'],'open')
        client = self.root/'beta.key'
        review_access.grant(self.state,self.base,'beta','claude',client)
        self.assertFalse(reviews.dispatch(self.state,client,dict(action='list'))['cases'])
        for command in (dict(action='show',id=self.cid),dict(action='claim',id=self.cid,version=c['version'])):
            with self.assertRaises(ValueError):
                reviews.dispatch(self.state,client,command)
        with self.assertRaises(ValueError):
            self.run_cli('claim',executor='claude')
        self.run_cli('claim')
        self.assertEqual(self.case()['review']['executor'],'codex')
        with self.assertRaises(ValueError):
            self.run_cli('claim',version=c['version'])
        other = self.root/'same-project.key'
        review_access.grant(self.state,self.base,'alpha','agy',other)
        with self.assertRaises(ValueError):
            reviews.dispatch(self.state,other,dict(action='reply',id=self.cid,version=c['version']+1,
                                                   verdict='keep',targets=[],evidence=NOTES))
        self.run_cli('reply',verdict='keep',targets=[],evidence=NOTES)
        self.assertEqual(self.authorize().status_code,409)
        raw = json.dumps(self.snapshot())
        self.assertNotIn(json.loads(self.key.read_text())['token'],raw)
        self.assertNotIn(self.grant['client_id'],raw)
        self.assertNotIn('signature',raw)

    def test_credential_permissions_and_revocation(self):
        self.open()
        with self.assertRaises(FileExistsError):
            review_access.grant(self.state,self.base,'alpha','codex',self.key)
        self.key.chmod(0o644)
        with self.assertRaises(ValueError):
            self.run_cli('claim')
        self.key.chmod(0o600)
        self.reply()
        review_access.revoke(self.state,self.grant['client_id'])
        self.assertEqual(self.authorize().status_code,409)
        with self.assertRaises(ValueError):
            reviews.dispatch(self.state,self.key,dict(action='list'))
        self.assertTrue(self.file.exists())

    def test_inbox_one_winner(self):
        c = self.open()
        claim = dict(action='claim',id=self.cid,version=c['version'])
        def attempt(_):
            try:
                return reviews.dispatch(self.state,self.key,claim)['phase']
            except ValueError:
                return 'lost'
        with ThreadPoolExecutor(max_workers=4) as group:
            self.assertEqual(sorted(group.map(attempt,range(4))),['claimed','lost','lost','lost'])
        self.run_cli('release')
        self.assertEqual(self.case()['review']['phase'],'open')

    def test_forwarded_is_a_local_note_not_a_claim_or_a_new_prompt(self):
        case = self.open()
        self.assertEqual(self.admin('forwarded',executor='codex').status_code,409)
        for _ in range(2):
            self.assertEqual(self.admin('forwarded').status_code,200)
        note = self.case()
        self.assertEqual(note['version'],case['version'])
        self.assertEqual(note['review']['phase'],'open')
        self.assertTrue(note['review']['forwarded'])
        self.assertEqual(len(note['review']['events']),len(case['review']['events'])+1)
        self.assertEqual(self.authorize().status_code,409)
        self.assertEqual(self.admin('relay',executor='maintainer',verdict='keep',
                                    evidence=NOTES,targets=[]).status_code,200)
        self.assertEqual(self.admin('forwarded').status_code,409)
        self.assertEqual(self.admin('reopen').status_code,200)
        self.assertNotIn('forwarded',self.case()['review'])
        self.assertEqual(self.admin('forwarded').status_code,200)
        self.run_cli('claim')
        self.assertEqual(self.admin('forwarded').status_code,409)
        self.assertTrue(self.file.exists())

    def test_no_authority_by_relay_or_expiry(self):
        self.open()
        self.assertEqual(self.admin('relay',executor='maintainer',verdict='all',
                                    evidence=NOTES,targets=[]).status_code,200)
        self.assertTrue(self.case()['review']['manual'])
        self.assertEqual(self.authorize().status_code,409)
        self.assertEqual(self.admin('reopen').status_code,200)
        due = self.case()['due']
        after = SimpleNamespace(time=lambda:due+1)
        with patch.object(api,'time',after),patch.object(reviews,'time',after):
            self.assertTrue(self.case()['overdue'])
            self.assertEqual(self.admin('forwarded').status_code,409)
            with self.assertRaises(ValueError):
                self.run_cli('claim')
            self.assertEqual(self.admin('withdraw').status_code,200)
        self.assertEqual(self.case()['status'],'retain')
        self.assertTrue(self.file.exists())

    def test_relay_preserves_retention_and_risks_without_authority(self):
        with self.store.connection(write=True) as db:
            db.execute("UPDATE projects SET directory=? WHERE id='alpha'", (str(self.data/'alpha'),))
        case = self.open()
        self.assertEqual(case['review']['directory'],str(self.data/'alpha'))
        self.assertTrue(self.snapshot()['reviews']['node'])
        self.assertNotIn('directory',self.snapshot()['reviews']['projects'][0])
        notes = dict(retained='keep source',risks='verify backups')
        reply = dict(executor='claude',verdict='all',targets=[],evidence=NOTES)
        for malformed in (None,{},['keep'],dict(notes,action='remove'),dict(notes,risks=''),
                          dict(notes,risks='x'*181),dict(notes,retained='two\nlines')):
            self.assertEqual(self.admin('relay',notes=malformed,**reply).status_code,409)
        self.assertEqual(self.admin('relay',notes=notes,manual=False,**reply).status_code,409)
        self.assertEqual(self.case()['version'],case['version'])
        self.assertEqual(self.admin('relay',notes=notes,**reply).status_code,200)
        self.assertEqual(self.case()['review']['notes'],notes)
        self.assertTrue(self.case()['review']['manual'])
        self.assertEqual(self.authorize().status_code,409)
        self.assertEqual(self.admin('reopen').status_code,200)
        self.assertNotIn('notes',self.case()['review'])
        retry = dict(action='review-action',operation='relay',id=case['id'],version=case['version'],data=reply)
        self.assertEqual(self.post(api.ROUTE,retry).status_code,409)
        with self.store.connection(write=True) as db:
            db.execute("UPDATE projects SET directory=? WHERE id='alpha'", (str(self.data/'new'),))
        changed = self.case()['review']
        self.assertTrue(changed['projectChanged'])
        self.assertNotIn('directory',changed)
        self.assertEqual(self.admin('relay',notes=notes,**reply).status_code,409)
        self.assertTrue(self.file.exists())
        self.assertFalse(self.snapshot()['reviews']['policy']['automatic'])

    def test_signed_reply_does_not_bypass_project_or_evidence_changes(self):
        self.open()
        self.reply()
        with self.store.connection(write=True) as db:
            db.execute("UPDATE projects SET revision=revision+1 WHERE id='alpha'")
        self.assertEqual(self.authorize().status_code,409)
        with self.assertRaises(ValueError):
            self.run_cli('release')
        self.assertEqual(self.admin('withdraw').status_code,200)

    def test_nested_recommendation_cannot_widen_or_repeat(self):
        cache = self.job/'source/backend/.cache/go-build'
        cache.mkdir(parents=True)
        (self.job/'source/.git').mkdir()
        self.collect()
        child = self.rows[str(cache)]
        c = self.open([child,self.root_id])
        self.assertEqual(len(c['review']['items']),2)
        self.assertEqual(self.post(api.ROUTE,self.proposal([child])).status_code,409)
        self.run_cli('claim')
        for invalid in ([self.root_id],['../etc'],[child,child],[]):
            with self.assertRaises(ValueError):
                self.run_cli('reply',verdict='partial',targets=invalid,evidence=NOTES)
        self.run_cli('reply',verdict='partial',targets=[child],evidence=NOTES)
        self.assertEqual(self.authorize().status_code,409)
        self.assertEqual(self.authorize(child).status_code,409)
        self.assertEqual(self.case()['review']['targets'],[child])
        self.assertTrue(self.case()['review']['checks'][0]['reasons'])
        self.assertTrue(cache.exists())

    def test_disappearance_alone_and_cli_replay(self):
        self.open()
        self.reply()
        approval = self.authorize()
        self.assertEqual(approval.status_code,200, (approval.json,self.case()))
        pre = self.run_cli('preflight',target=self.root_id)
        self.assertEqual(self.admin('withdraw').status_code,409)
        proof = dict(action='removed',id=self.cid,version=pre['version'],target=self.root_id,
                     execution=pre['execution'],identity=pre['identity'],receipt='project-test-id',removed_at=int(time.time()))
        with self.assertRaises(ValueError):
            reviews.dispatch(self.state,self.key,proof)
        self.file.unlink()
        self.job.rmdir()
        self.assertEqual(self.post(api.ROUTE,dict(action='case',operation='close',id=self.cid,
                                                version=pre['version'])).status_code,409)
        for wrong in (dict(execution='forged'),dict(identity='other'),dict(removed_at=pre['expires'])):
            with self.assertRaises(ValueError):
                reviews.dispatch(self.state,self.key,{**proof,**wrong})
        self.job.symlink_to(self.root/'missing')
        with self.assertRaises(ValueError):
            reviews.dispatch(self.state,self.key,proof)
        self.job.unlink()
        self.assertEqual(reviews.dispatch(self.state,self.key,proof)['phase'],'done')
        self.assertTrue(reviews.dispatch(self.state,self.key,proof)['replayed'])
        self.assertEqual(self.case()['review']['receipt'],'project-test-id')
        self.assertEqual(self.case()['status'],'closed')
        self.assertFalse(self.snapshot()['reviews']['policy']['automatic'])

    def test_changed_files_and_runtime_references_invalidate_a_permit(self):
        self.open()
        self.reply()
        self.assertEqual(self.authorize().status_code,200)
        with patch.object(review_guard,'references',return_value=({self.file:{'进程引用'}},set())):
            with self.assertRaises(ValueError):
                self.run_cli('preflight',target=self.root_id)
        self.assertEqual(self.case()['review']['phase'],'blocked')
        self.assertEqual(self.admin('reopen').status_code,200)
        self.reply()
        self.assertEqual(self.authorize().status_code,200)
        self.file.write_text('another file of different size')
        self.assertTrue(self.case()['review']['checks'][0]['reasons'])
        with self.assertRaises(ValueError):
            self.run_cli('preflight',target=self.root_id)
        self.assertEqual(self.file.read_text(),'another file of different size')

    def test_warning_or_new_lease_is_a_veto(self):
        self.open()
        self.reply()
        self.report['warnings'] = ['部分同用户进程不可见']
        atomic_json(self.state/'temporary.json',self.report)
        self.assertEqual(self.authorize().status_code,409)
        self.report['warnings'] = []
        atomic_json(self.state/'temporary.json',self.report)
        with resource_leases.registry(self.state,write=True) as db:
            db.execute("INSERT INTO resources(id,path,kind) VALUES('new',?,'cache')",(str(self.file),))
        self.assertEqual(self.authorize().status_code,409)

    def test_file_scope_and_private_content(self):
        files = self.client.get(api.ROUTE+'/history?scope=files').json['items']
        target = next(r['n'] for r in files if r['path']==str(self.file))
        self.open([target],file=True)
        self.assertEqual(self.case()['category'],'file-scratch')
        self.reply()
        self.assertEqual(self.authorize(target).status_code,200)
        self.file.rename(self.job/'moved.tmp')
        self.file.write_text('unrelated')
        with self.assertRaises(ValueError):
            self.run_cli('preflight',target=target)
        self.assertTrue(self.file.exists())

    def test_new_references_consume_permission_even_if_they_later_clear(self):
        self.open()
        self.reply()
        self.assertEqual(self.authorize().status_code,200)
        with patch.object(review_guard,'references',return_value=({self.job.parent:{'容器挂载'}},set())):
            with self.assertRaises(ValueError):
                self.run_cli('preflight',target=self.root_id)
        self.assertEqual(self.case()['review']['phase'],'blocked')
        with self.assertRaises(ValueError):
            self.run_cli('preflight',target=self.root_id)
        self.assertEqual(self.authorize().status_code,409)
        self.assertTrue(self.job.exists())

    def test_no_git_authorization_or_watcher_bypass(self):
        self.open()
        self.reply()
        atomic_json(self.state/'temporary-watch.json',dict(active=False,at=int(time.time())))
        self.assertEqual(self.authorize().status_code,409)
        atomic_json(self.state/'temporary-watch.json',dict(active=True,at=int(time.time())))
        (self.job.parent/'.git').mkdir()
        self.assertEqual(self.authorize().status_code,409)
        self.assertTrue(self.job.exists())

    def test_cannot_claim_a_different_registered_project(self):
        with self.store.connection(write=True) as db:
            db.execute("UPDATE projects SET directory=? WHERE id='beta'",(str(self.job),))
        other = self.base/'job.unowned'
        other.mkdir()
        self.collect()
        proposal = self.proposal([self.rows[str(other)],self.root_id])
        self.assertEqual(self.post(api.ROUTE,proposal).status_code,409)
        self.assertFalse(self.snapshot()['reviews']['cases'])

    def test_reapproval_requires_current_snapshot_and_policy(self):
        self.open()
        self.reply()
        self.assertEqual(self.authorize().status_code,200)
        self.collect()
        with self.assertRaises(ValueError):
            self.run_cli('preflight',target=self.root_id)
        self.assertEqual(self.case()['review']['phase'],'blocked')
        self.assertEqual(self.admin('reopen').status_code,200)
        self.reply()
        self.assertEqual(self.authorize().status_code,200)
        policy = self.snapshot()['reviews']['policy']
        values = {k:v for k,v in policy.items() if k not in ('enabledAt','automatic','revision')}
        values['mediaDays'] += 1
        self.assertEqual(self.post(api.ROUTE,dict(action='policy',previous=policy['revision'],values=values)).status_code,200)
        with self.assertRaises(ValueError):
            self.run_cli('preflight',target=self.root_id)

    def test_only_well_formed_temporary_outputs_allowed(self):
        items = [self.job/'release.dump',self.job/'.env',self.job/'private.tmp',self.job/'main.go']
        for item in items:
            item.write_text('placeholder')
        self.collect()
        self.open()
        self.reply()
        self.assertEqual(self.authorize().status_code,409)
        self.assertTrue(all(item.exists() for item in items))

    def test_cli_command_and_trusted_grant_boundary(self):
        self.open()
        (self.state/'usage.sqlite3').touch()
        cfg = self.root/'.config/xdocker/build-node.json'
        cfg.parent.mkdir(parents=True)
        atomic_json(cfg,dict(state=str(self.state),runtime=str(self.base)))
        program = Path(__file__).resolve().parents[1]/'scripts/xdocker-resource'
        env = dict(os.environ,HOME=str(self.root),XDOCKER_JOB_ID='0'*32)
        result = subprocess.run([program,'review','--client',self.key],input=b'{"action":"list"}',
                                env=env,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['cases'][0]['id'],self.cid)
        result = subprocess.run([program,'review-grant','--client',self.root/'invalid','--project','alpha',
                                 '--executor','agy'],env=env,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,125)
        self.assertFalse((self.root/'invalid').exists())
