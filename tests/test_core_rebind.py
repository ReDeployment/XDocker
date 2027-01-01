"""Isolated deployment, original receipts and both sqlite registries. No running services."""
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import artifact_registry as api
import powerx_evidence as core
from resource_leases import registry
from temporary_scan import fingerprint


class CoreRebindTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.state = base/'workstation'
        self.state.mkdir(mode=0o700)
        adapter = patch.multiple(core, ROOT=base/'powerx-home', CORE_DEPLOY=str(base/'standalone/powerx-home'))
        adapter.start()
        self.addCleanup(adapter.stop)
        self.old, self.new = core.layouts()
        root = self.old.runtime
        root.mkdir(mode=0o700)
        self.old.config.mkdir(parents=True)
        (root/'.switch.lock').touch(mode=0o600)
        self.write(root/'instance.path', str(self.old.config))
        self.hub = base/'registry.sqlite3'
        with closing(sqlite3.connect(self.hub)) as db, db:
            db.executescript('CREATE TABLE projects(id,directory,delivery,enabled); CREATE TABLE project_entries(entry,project);')
            db.execute("INSERT INTO projects VALUES(?,?,'image',1)", (self.old.project, str(self.old.deployment)))
        versions = {}
        with registry(self.state, create=True) as db:
            for component, total, bound in [('backend',6,4), ('web-admin',4,2)]:
                releases = root/'dev'/component/'releases'
                releases.mkdir(parents=True, mode=0o700)
                (root/('artifact-'+component)).mkdir(mode=0o700)
                (releases.parent/'current').symlink_to('releases/v0')
                st = releases.stat()
                db.execute("""INSERT INTO artifact_clients
                    (id,project,instance,component,root,dev,ino,credential,adapter,generation,report_generation,reported)
                    VALUES(?,'PowerX','dev',?,?,?,?,?,'core',8,8,1)""",
                    (component, component, str(releases), st.st_dev, st.st_ino, 'dummy-'+component))
                slots = versions[component] = {}
                for n in range(total):
                    name = 'v'+str(n)
                    path = releases/name
                    path.mkdir(mode=0o700)
                    rid = ('a' if component == 'backend' else 'b')*31+str(n)
                    origin = str(base/('artifacts-'+rid))
                    receipt = dict(project='PowerX', uid=os.getuid(), tool_id='job.'+rid, job_id=rid,
                                   sha256='f'*64, destination=origin, scope=component)
                    proof = self.write(path/'.xdocker-receipt.json', json.dumps(receipt))
                    if n >= bound:
                        continue
                    st = path.stat()
                    db.execute("INSERT INTO resources VALUES(?,?,?,?,?,'artifact',?,0,?,?,NULL)",
                               (rid, str(path), st.st_dev, st.st_ino, st.st_uid, rid, receipt['sha256'], receipt['tool_id']))
                    db.execute("INSERT INTO leases VALUES(?,?,'PowerX','build',0,1,1,'done')", (rid, rid))
                    db.execute('INSERT INTO deliveries VALUES(?,?,?,?,2,3,?,NULL)', (rid, component, origin, name, proof))
                    if n < 2:
                        role = ['current','previous'][n]
                        slots[role] = dict(name=name, resource_id=rid, receipt_sha256=proof)
                        db.execute('INSERT INTO release_refs VALUES(?,?,?)', (component, role, name))
            db.execute("INSERT INTO release_refs VALUES('backend','protected','v2')")
        self.write(root/'versions.json', json.dumps(versions))
        self.write(root/'protected.json', '{"backend":["v2"]}')

    def write(self, path, text):
        path.write_text(text)
        path.chmod(0o600)
        return api.digest(text.encode())

    def move(self, source, target):
        target.config.mkdir(parents=True, exist_ok=True)
        source.runtime.rename(target.runtime)
        self.write(target.runtime/'instance.path', str(target.config))

    def records(self):
        with registry(self.state) as db:
            return {table: [tuple(r) for r in db.execute('SELECT * FROM '+table+' ORDER BY rowid')]
                    for table in ['artifact_clients','deliveries','leases','resources','release_refs','artifact_events']}

    def test_preflight_roundtrip_and_replay(self):
        before = self.records()
        check = api.rebind_core(self.state)
        self.assertEqual(self.records(), before)
        self.assertEqual(sum(len(p['versions']) for p in check['plan']['components'].values()), 10)
        token = check['digest']
        with self.assertRaises(OSError):
            api.rebind_core(self.state, confirm=token)
        self.move(self.old, self.new)
        self.assertFalse(api.rebind_core(self.state, confirm=token)['replayed'])
        after = self.records()
        self.assertTrue(api.rebind_core(self.state, confirm=token)['replayed'])
        self.assertEqual(after, self.records())
        self.assertEqual(len(after['artifact_events']), 2)
        for t in ('deliveries','leases','release_refs'):
            self.assertEqual(before[t], after[t])
        self.assertEqual(len(after['resources']), 6)
        for old, new in zip(before['resources'], after['resources']):
            self.assertEqual(new, (old[0], old[1].replace(str(self.old.runtime), str(self.new.runtime)), *old[2:]))
        index = dict(names={'powerx':'PowerX'}, directories={str(self.new.deployment): ['powerx']})
        folders = core.report_folders(self.state, index)
        self.assertEqual(len(folders), 2)
        for path, (component, identity, project) in folders.items():
            self.assertEqual(project, 'powerx')
            row = dict(path=path, identity=identity, kind='artifact', project=project)
            self.assertEqual(core.report_component(folders, row, None), component)
            self.assertIsNone(core.report_component(folders, dict(row, project='powerx-home'), None))
        index['names']['powerx-home'] = 'PowerX'
        self.assertFalse(core.report_folders(self.state, index))
        reverse = api.rebind_core(self.state, reverse=True)
        self.move(self.new, self.old)
        api.rebind_core(self.state, reverse=True, confirm=reverse['digest'])
        restored = self.records()
        self.assertEqual(before['resources'], restored['resources'])
        self.assertEqual(len(restored['artifact_events']), 4)
        self.assertEqual([r[:8] for r in before['artifact_clients']], [r[:8] for r in restored['artifact_clients']])

    def test_report_ownership_survives_receipt_changes_but_not_directory_replacement(self):
        token = api.rebind_core(self.state)['digest']
        self.move(self.old, self.new)
        api.rebind_core(self.state, confirm=token)
        index = dict(names={'powerx': 'PowerX'}, directories={str(self.new.deployment): ['powerx']})
        folder = self.new.runtime/'artifact-web-admin'
        os.utime(folder, (1, 1))  # Ensure even coarse timestamps differ after writing.
        row = dict(path=str(folder), kind='artifact', identity=fingerprint(folder.stat()), project='')

        def component(**changes):
            return core.report_component(core.report_folders(self.state, index), dict(row, **changes), None)

        marker = folder/'20270101-123037-dev-0123456789abcdef0123456789abcdef'
        marker.write_text('{}')
        self.assertNotEqual(row['identity'][3], fingerprint(folder.stat())[3])
        self.assertEqual(component(), 'web-admin')
        self.assertTrue(marker.exists())
        marker.unlink()
        self.assertEqual(component(), 'web-admin')
        for identity in [row['identity'][:3], [*row['identity'][:3], None], None]:
            self.assertIsNone(component(identity=identity))
        for field in range(3):
            other = row['identity'].copy()
            other[field] += 1
            self.assertIsNone(component(identity=other))
        self.assertIsNone(component(changedDuringScan=True))
        self.assertIsNone(component(job='other'))
        folder.rename(folder.with_name('original'))
        folder.mkdir(mode=0o700)
        self.assertIsNone(component())

    def test_second_component_failure_rolls_back_and_can_resume(self):
        token = api.rebind_core(self.state)['digest']
        before = self.records()
        self.move(self.old, self.new)
        with registry(self.state, write=True) as db:
            db.execute("""CREATE TRIGGER fail BEFORE UPDATE OF root ON artifact_clients WHEN OLD.component='web-admin'
                          BEGIN SELECT RAISE(ABORT,'interrupted'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            api.rebind_core(self.state, confirm=token)
        self.assertEqual(self.records(), before)
        with registry(self.state, write=True) as db:
            db.execute('DROP TRIGGER fail')
        self.assertTrue(api.rebind_core(self.state, confirm=token)['applied'])

    def test_reject_stale_plan_and_replaced_legacy_version(self):
        token = api.rebind_core(self.state)['digest']
        self.move(self.old, self.new)
        legacy = self.new.runtime/'dev/backend/releases/v5'
        legacy.rename(self.state/'original')
        legacy.mkdir(mode=0o700)
        before = self.records()
        with self.assertRaises(ValueError):
            api.rebind_core(self.state, confirm=token)
        self.assertEqual(self.records(), before)
        legacy.rmdir()
        (self.state/'original').rename(legacy)
        with registry(self.state, write=True) as db:
            db.execute("UPDATE artifact_clients SET generation=generation+1 WHERE component='backend'")
        with self.assertRaises(ValueError):
            api.rebind_core(self.state, confirm=token)

    def test_conflicts_and_incomplete_evidence(self):
        root = self.old.runtime
        with (root/'.switch.lock').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                api.rebind_core(self.state)
        for path in [root/'pending.json', root/'artifact-backend/record', self.new.runtime]:
            path.touch()
            with self.assertRaises(ValueError):
                api.rebind_core(self.state)
            path.unlink()
        marker = root/'instance.path'
        self.write(marker, str(self.new.config))
        with self.assertRaises(ValueError):
            api.rebind_core(self.state)
        self.write(marker, str(self.old.config))
        with closing(sqlite3.connect(self.hub)) as db, db:
            db.execute("INSERT INTO projects VALUES('powerx','other','image',1)")
        with self.assertRaises(ValueError):
            api.rebind_core(self.state)

    def test_preserve_removed_history_and_reject_target_collision(self):
        target = self.new.runtime/'dev/backend/releases/v9'
        with registry(self.state, write=True) as db:
            db.execute("INSERT INTO resources VALUES('other',?,1,2,3,'artifact','old',0,'','',NULL)", (str(target),))
        with self.assertRaises(ValueError):
            api.rebind_core(self.state)
        with registry(self.state, write=True) as db:
            db.execute("UPDATE resources SET removed=1 WHERE id='other'")
            db.execute("INSERT INTO deliveries VALUES('other','backend','old','v9',1,1,'old',NULL)")
        before = self.records()
        token = api.rebind_core(self.state)['digest']
        self.move(self.old, self.new)
        api.rebind_core(self.state, confirm=token)
        after = self.records()
        self.assertEqual(before['resources'][-1], after['resources'][-1])
        self.assertEqual(before['deliveries'], after['deliveries'])

    def test_protection_and_instance_evidence(self):
        root = self.old.runtime
        extra = self.old.config.parent/'another'
        extra.mkdir()
        with self.assertRaises(ValueError):
            api.rebind_core(self.state)
        extra.rmdir()
        self.write(root/'protected.json', '{}')
        with self.assertRaises(ValueError):
            api.rebind_core(self.state)

    def test_no_project_api_and_tampered_receipt(self):
        self.assertNotIn('core-rebind', api.FIELDS)
        path = self.old.runtime/'dev/web-admin/releases/v1/.xdocker-receipt.json'
        self.write(path, path.read_text()+' ')
        with self.assertRaises(ValueError):
            api.rebind_core(self.state)
