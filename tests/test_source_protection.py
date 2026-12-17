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
