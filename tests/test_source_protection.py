import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

import source_inventory as inv
import source_protection as sp


class ProtectionTests(unittest.TestCase):
    def test_selection(self):
        self.assertEqual(inv.category('app/.env.local','ignored'),'private')
        self.assertEqual(inv.category('src/password.txt','tracked'),'private')
        self.assertEqual(inv.category('vendor/lib.go','tracked'),'source')
        self.assertEqual(inv.category('migrations/01.sql','ignored'),'private')
        self.assertIsNone(inv.category('node_modules/new.js','added'))
        self.assertIsNone(inv.category('uploads/avatars/id.png','added'))
        self.assertIsNone(inv.category('objects/info/commit-graph','git'))

    def test_settings_and_preview(self):
        from source_protection_api import checked_settings, preview, DEFAULTS
        for change in ({'daily_hour':24},{'days':0},{'hours':True},{'daily':1},{'path':'/' }):
            with self.assertRaises(ValueError):
                checked_settings({**DEFAULTS,**change})
        rows=[dict(disk='backup1',finished=1700000000-i*3600,snapshots={'source':str(i)}) for i in range(3)]
        self.assertEqual(preview(rows, DEFAULTS)['backup1'],dict(kept=3,review=0))

    def test_retention_protects_verified_and_only_copy(self):
        from source_protection_api import preview, DEFAULTS
        rows=[dict(disk='backup1',finished=1700000000-i,paths=['only'] if i==1 else ['common'],
                   snapshots={'source':str(i)}) for i in range(4)]
        report=preview(rows,DEFAULTS,[rows[2]])['backup1']
        self.assertEqual(report,dict(kept=3,review=1,candidates=['3']))

    def test_calendar(self):
        now=datetime(2026,12,17,3,30,tzinfo=sp.ZONE)
        record={'finished':now.timestamp()-3600}
        self.assertTrue(sp.due('backup1',record,now))
        self.assertFalse(sp.due('backup2',record,now))
        self.assertFalse(sp.due('backup2',{'finished':now.timestamp()-86400},now))
        self.assertTrue(sp.due('backup2',{'finished':now.timestamp()-86400},now.replace(hour=4)))

    def test_restore_escape(self):
        with self.assertRaises(ValueError):
            sp.inside(Path('/tmp'),'/var/../../etc/passwd')

    def test_no_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            top=Path(tmp).resolve()
            (top/'package.json').write_text('{}')
            (top/'new.ts').write_text('ok')
            (top/'.env').write_text('sample')
            (top/'uploads').mkdir()
            (top/'uploads/customer.txt').write_text('unrelated')
            (top/'link').symlink_to('/etc')
            inventory,files=inv.collect({'roots':[tmp],'include':[]})
            self.assertEqual(len(inventory['results']),1)
            self.assertEqual(files[top/'.env'][0],'private')
            self.assertIn(top/'link',files)
            self.assertNotIn(top/'uploads/customer.txt',files)
            self.assertEqual(len(files),4)

    def test_verify_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            projects=root/'sources'
            repo=projects/'repo'
            tree=projects/'branch'
            empty=projects/'empty'
            repo.mkdir(parents=True)
            def g(*args):
                subprocess.run(['git','-C',str(repo),'-c','user.name=Example','-c','user.email=dev@example.org',
                                '-c','core.hooksPath=/dev/null',*args],check=True,capture_output=True)
            g('init','-b','main')
            (repo/'file').write_text('original')
            g('add','file')
            g('commit','-m','first')
            g('worktree','add','-b','feature',str(tree))
            (tree/'file').write_text('staged')
            subprocess.run(['git','-C',str(tree),'add','file'],check=True)
            (tree/'file').write_text('unstaged')
            (tree/'new.go').write_text('package new')
            g('init',str(empty))
            (empty/'README.md').write_text('no commits')
            config={'roots':[str(projects)],'include':[]}
            inventory,files=inv.collect(config)
            self.assertEqual(len(inventory['results']),3)
            self.assertIn(tree/'new.go', files)
            self.assertIn(tree/'.git',files)
            self.assertEqual(files[repo/'.git/config'][0],'private')
            evidence=root/'evidence'
            evidence.mkdir()
            sp.make_lists(evidence,inventory,files)
            target=root/'restored'
            target.mkdir()
            for p in [*files,evidence/'inventory.json',evidence/'manifest.jsonl']:
                copy=sp.inside(target,str(p))
                copy.parent.mkdir(parents=True, exist_ok=True)
                sp.shutil.copy2(p,copy,follow_symlinks=False)
            projects.rename(root/'unavailable')
            proof=sp.verify(target,str(evidence))
            self.assertEqual(proof['repositories'],2)
            self.assertEqual(proof['directories'],3)
            state=inv.worktree_state(sp.inside(target,str(tree)))
            self.assertEqual((state['staged'],state['modified'],state['new']),(1,1,1))

    def test_selected_files_and_privacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            (base/'script.py').write_text('ok')
            (base/'tls.key').write_text('fixture')
            (base/'user').mkdir()
            (base/'user/preferences.json').write_text('{}')
            (base/'model.bin').write_bytes(b'test')
            policy={'roots':[], 'include':[], 'selected':{str(base):{'code':True,'private':['tls.key']}}}
            inventory,files=inv.collect(policy)
            self.assertEqual(inventory['results'][0]['selected'],2)
            self.assertEqual(set(files),{base/'script.py',base/'tls.key'})
            self.assertEqual(files[base/'tls.key'][0],'private')
            policy['selected'][str(base)]['files']=['missing.py']
            self.assertTrue(inv.collect(policy)[0]['results'][0]['incomplete'])
            (base/'link').symlink_to(base/'user/preferences.json')
            for path in ('../test.py','/etc/hosts','link'):
                policy['selected'][str(base)]['files']=[path]
                with self.assertRaisesRegex(ValueError,'unsafe-selection'):
                    inv.collect(policy)

    def test_drift_report_and_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            p=root/'project'
            folder=root/'evidence'
            folder.mkdir()
            p.mkdir()
            policy={'roots':[],'include':[str(p)]}
            for name in ['keep.py','changed.py','gone.py','.env']:
                (p/name).write_text('old')
            sp.make_lists(folder,*inv.collect(policy))
            (p/'changed.py').write_text('changed')
            (p/'gone.py').unlink()
            (p/'added.py').write_text('new')
            (p/'.env').write_text('private')
            diff=sp.compare_workspace(policy,root,'/evidence')
            self.assertEqual((diff['changed'],diff['absent'],diff['added'],diff['unknown']),(1,1,1,0))
            self.assertNotIn('.env',json.dumps(diff))
            self.assertNotIn('private',json.dumps(diff))
            self.assertEqual((p/'changed.py').read_text(),'changed')

    def test_busy_poll_leaves_job_and_state_intact(self):
        self.addCleanup(os.umask,os.umask(0o077))
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            sp.save(base/'policy.json',dict(enabled=True,host=sp.socket.gethostname(),
                devices={k:{'uuid':k} for k in sp.DISKS}))
            sp.save(base/'request.json',{'snapshot':'c'*64})
            sp.save(base/'report.json',{'running':'backup1','heartbeat':1})
            with (base/'runner.lock').open('a') as active:
                sp.fcntl.flock(active,sp.fcntl.LOCK_EX)
                with patch('builtins.print') as notice:
                    sp.run(base,'tick')
                    notice.assert_called_once()
                with self.assertRaises(BlockingIOError):
                    sp.run(base,'backup2')
            self.assertEqual(sp.read(base/'report.json'),{'running':'backup1','heartbeat':1})
            self.assertEqual(sp.read(base/'request.json'),{'snapshot':'c'*64})
            self.assertFalse((base/'last-request.json').exists())

    def test_deferred_restore_stays_queued(self):
        self.addCleanup(os.umask,os.umask(0o077))
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp).resolve()
            sp.save(base/'policy.json',dict(enabled=True,host=sp.socket.gethostname(),
                devices={k:{'uuid':k} for k in sp.DISKS}))
            sp.save(base/'request.json',{'snapshot':'a'*64})
            with patch.object(sp,'hold_reason',return_value='busy'):
                sp.run(base,'tick')
                sp.run(base,'tick')
            self.assertTrue((base/'request.json').exists())
            self.assertEqual(len(sp.read(base/'report.json')['events']),1)
            with patch.object(sp,'hold_reason',return_value=''),self.assertRaisesRegex(ValueError,'snapshot-expired'):
                sp.run(base,'tick')
            state=sp.read(base/'report.json')
            self.assertNotIn('deferred',state)
            self.assertEqual(state['events'][0]['status'],'失败')

    def test_visibility_review(self):
        from code_sync import visibility_review
        with tempfile.TemporaryDirectory() as tmp:
            file=Path(tmp)/'review.json'
            self.assertEqual(visibility_review(file),{})
            sp.save(file,[dict(repository='Example/App',at=42,private=False,extra='excluded'),
                          dict(repository='Example/Unknown',at=42,private=None)])
            self.assertEqual(visibility_review(file),{'example/app':{'at':42,'private':False}})

    def test_restic_warning_stops_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            def warned(config,disk,group,args,log,out):
                log.write_text('does not exist, skipping')
            with patch.object(sp,'restic',warned),patch.object(sp,'collect',return_value=({},{})):
                with self.assertRaisesRegex(ValueError,'read-warnings'):
                    sp.backup({},'backup1',folder)


if __name__=='__main__':
    unittest.main()
