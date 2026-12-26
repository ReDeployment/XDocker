"""Fixture-only coverage of metadata boundaries. No privilege, external store or real service."""
from collections import defaultdict
import json
import os
from pathlib import Path
import runpy
import socket
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import directory_coverage as coverage
import directory_probe as probe
import temporary_resources as api
import temporary_scan as scan
import temporary_tracking as tracking
from host_metrics import atomic_json


class DirectoryCheck(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.data = Path(t.name)/'data'
        self.output = self.data/'workspace/X/DevWorkspace/.runtime/acceptance/artifacts'
        self.output.mkdir(parents=True)
        self.parts = self.output.relative_to(self.data).parts
        self.expected = probe.identity(self.output.stat())
        self.uid = os.getuid()
        self.base = self.data/'runtime'/('home-build-'+str(self.uid))/'job.test'
        self.info = SimpleNamespace(st_mode=stat.S_IFDIR|0o700, st_uid=0, st_dev=1, st_ino=22,
                                    st_mtime_ns=100, st_ctime_ns=200)
        self.response = ['ok',dict(files=5,directories=1,bytes=16384,protected=2,newest=12345678)]

    def exchange(self, body, caller=1000):
        a, b = socket.socketpair()
        with a,b,patch.object(probe,'peer',return_value=caller):
            a.sendall(probe.PREFIX+json.dumps(body).encode())
            a.shutdown(socket.SHUT_WR)
            probe.serve(b,1000)
            b.shutdown(socket.SHUT_WR)
            return probe.receive(a,probe.MAX_REPLY)

    def test_request_schema_uid_and_path_limits(self):
        request = [['/'.join(self.parts), self.expected]]
        with self.assertRaises(PermissionError):
            self.exchange(request,caller=1010)
        for invalid in [[],request*129, [['/'.join(self.parts),[True]*5]], [['../etc', self.expected]],
                        [['runtime/a/verification', [1]*3]], {'path': 'hi'}]:
            with self.assertRaises((TypeError,ValueError)):
                self.exchange(invalid)
        for bad in ('../data','/data/runtime/a/test-results','workspace/project/private/artifacts',
                    'workspace/.test-dir/.git/reports','workspace/.test-dir/postgres/artifacts',
                    'workspace/.test-dir/uploads/reports','workspace/.test-dir/.env/reports',
                    'workspace/.test-dir/media/reports','workspace/.test-dir/data/artifacts',
                    'runtime/service/../../../reports','backups/migrations/reports','runtime/project',
                    'workspace/Repo/reports','runtime/home-build-111/job.one/output',
                    'runtime/.foo/validation-20230101','runtime/app/backup-test-20230101',
                    'runtime/app/data/unknown', 'runtime/app/production/keys/output'):
            self.assertFalse(probe.permitted(bad.split('/'),1000),bad)
        for ok in ('runtime/app/gpu-validation-20261211','runtime/home-build-1000/job.foo/output',
                   'workspace/.test-copy/dev/reports','worktrees/repo/abc/test-results'):
            self.assertTrue(probe.permitted(ok.split('/'),1000),ok)

    def test_sizes_only_links_private_hard_links_and_wrong_identity(self):
        target = self.output/'screen.png'
        target.write_bytes(b'never-return-text')
        (self.output/'secret-token.txt').write_bytes(b'private')
        (self.output/'file.sqlite3').write_bytes(b'private')
        (self.output/'uploads').mkdir()
        (self.output/'uploads/user.png').write_bytes(b'private')
        (self.output/'video').mkdir()
        (self.output/'video/out.webm').write_bytes(b'frames')
        (self.output/'ptr').symlink_to(self.data)
        os.link(self.output/'file.sqlite3',self.output/'aliased')
        ident = probe.identity(self.output.stat())
        with patch.object(probe,'ROOT',self.data),patch.object(probe,'private_root',return_value=True):
            status, totals = probe.measure(self.parts,self.uid,ident,[40])
            self.assertEqual(status,'ok')
            self.assertEqual(totals['files'],2)
            self.assertEqual(totals['directories'],1)
            self.assertEqual(totals['protected'],5)
            self.assertEqual(totals['bytes'],(target.stat().st_blocks+(self.output/'video/out.webm').stat().st_blocks)*512)
            self.assertEqual(probe.measure(self.parts,self.uid,ident,[1]),['limit',{}])
            self.assertEqual(probe.measure(self.parts,self.uid,[0]*5,[40]),['changed',{}])
            with patch.object(probe,'mount',side_effect=[1,2]):
                self.assertEqual(probe.measure(self.parts,self.uid,ident,[40]),['unavailable',{}])
        with patch.object(probe,'measure',return_value=['ok',totals]):
            raw = self.exchange([['/'.join(self.parts),ident]])
            self.assertEqual(raw,[['ok',totals]])
            for value in ('screen','never-return','uploads','video','/data','artifacts'):
                self.assertNotIn(value,str(raw))

    def test_linked_parent_and_policy_rejected(self):
        link = self.output.parent/'jump'
        link.symlink_to(self.output.parent)
        with patch.object(probe,'ROOT',self.data):
            self.assertFalse(probe.private_root(SimpleNamespace(st_mode=stat.S_IFDIR|0o700,st_uid=101)))
            self.assertEqual(probe.measure([*self.parts[:-1],'jump','artifacts'],self.uid,self.expected,[4]),
                             ['unavailable',{}])
            with patch.object(probe,'private_root',return_value=False):
                self.assertNotEqual(probe.measure(self.parts,self.uid,self.expected,[4])[0],'ok')

    def test_file_mount_and_service_area_are_not_measured(self):
        (self.output/'visible.txt').write_bytes(b'test')
        (self.output/'data').mkdir()
        (self.output/'data/evidence.png').write_bytes(b'excluded')
        ident=probe.identity(self.output.stat())
        with patch.object(probe,'ROOT',self.data),patch.object(probe,'private_root',return_value=True), \
                patch.object(probe,'mount',side_effect=lambda fd: 2 if stat.S_ISREG(os.fstat(fd).st_mode) else 1):
            state,totals=probe.measure(self.parts,self.uid,ident,[20])
        self.assertEqual(state,'ok')
        self.assertEqual(totals['protected'],2)
        self.assertEqual(totals['bytes'],0)
        self.assertEqual(totals['files'],0)

    def test_denied_top_level_scope_deduplicated_and_unnamed(self):
        self.base.mkdir(parents=True)
        real=scan.directory
        def fake(path):
            if path==self.base:
                raise PermissionError
            return real(path)
        with patch.object(scan,'directory',side_effect=fake):
            scan_result=scan.Inventory(self.data,{}, {},defaultdict(set),set(),set(),track=True).run()
        result=scan_result['directoryCheck']
        self.assertEqual(result['unknown'],1)
        self.assertEqual(result['items'][0]['reasons'],{'permission':1})
        self.assertNotIn('job.test',str(result))
        self.assertIn(coverage.INCOMPLETE,scan_result['warnings'])

    def test_client_rejects_invalid_aggregate_or_socket(self):
        info=SimpleNamespace(st_mode=stat.S_IFSOCK|0o660,st_uid=0)
        with patch.object(coverage.os,'lstat',return_value=info),patch.object(coverage.socket,'socket'), \
                patch.object(probe,'peer',return_value=0):
            for bad in ([],[['ok',{}]],[['other',{}]],[['ok',dict(self.response[1],files=-1)]],
                        [['ok',dict(self.response[1],files=True)]],[['ok',dict(self.response[1],path='/etc')]]):
                with patch.object(probe,'receive',return_value=bad),self.assertRaises(ValueError):
                    coverage.supplement([['p',[]]])
            info.st_uid = 1000
            with self.assertRaises(PermissionError):
                coverage.supplement([['p',[]]])

    def row(self, path, parent=None):
        return dict(id=path.name,path=str(path),kind='copy',size=32,modified=0,job=None,
                    parent=parent['id'] if parent else '',risks=set(),git=None)

    def finish(self, result, old=None):
        root = self.row(self.output.parent.parent)
        row = self.row(self.output.parent,root)
        child = self.row(self.output.parent/'node_modules',row)
        rows = [root,row,child]
        warnings = set()
        test = coverage.Coverage(self.data,warnings)
        with patch.object(coverage.os,'getuid',return_value=1000),patch.object(coverage,'boundary_stat',return_value=self.info), \
                patch.object(probe,'ROOT',self.data),patch.object(coverage,'supplement',side_effect=[result] if isinstance(result,list) else result) as probe_request:
            self.assertTrue(test.boundary(self.output,row))
            self.assertTrue(test.boundary(self.output,row))  # Multiple discovery passes.
            for key in ('config','postgres','uploads','logs','runtime'):
                self.assertTrue(test.boundary(self.output.parent/key,row))
            snapshot=test.finish(rows,old)
            self.assertEqual(len(probe_request.call_args[0][0]),1)
        scan.add_references(rows,defaultdict(set))
        for r in rows:
            scan.classify(r,1000)
        tracking.advise(dict(rows=rows),1000)
        return rows,snapshot,warnings

    def test_assisted_output_protected_parent_and_unscanned_service_data(self):
        rows,summary,warnings=self.finish([self.response])
        self.assertEqual((summary['measured'],summary['protected'],summary['unknown']),(1,5,0))
        self.assertEqual(summary['bytes'],16384)
        self.assertEqual(len(summary['settled']),6)
        self.assertEqual(len(summary['items']),1)
        self.assertEqual([r['size'] for r in rows],[16416,16416,32])
        self.assertTrue(all('扫描不完整' not in r['risks'] and r['decision']=='protected' for r in rows))
        self.assertIn(coverage.INHERITED,rows[2]['risks'])
        self.assertFalse(warnings)
        repeated = self.finish([self.response],summary)[1]
        self.assertFalse(repeated['items'][0]['changed'])
        new = self.finish([['ok',dict(self.response[1],files=6)]],summary)[1]
        self.assertTrue(new['items'][0]['changed'])

    def test_missed_probe_is_a_real_gap_no_silent_reclassification(self):
        for failure in (TimeoutError,PermissionError,FileNotFoundError,[['changed',{}]],[['limit',{}]]):
            rows,summary,warnings=self.finish(failure)
            self.assertIn(coverage.INCOMPLETE,warnings)
            self.assertEqual(summary['unknown'],1)
            self.assertEqual(summary['bytes'],0)
            self.assertIn('扫描不完整',rows[0]['risks'])
            self.assertIn(coverage.PARTIAL_PARENT,rows[2]['risks'])
            self.assertNotIn('扫描不完整',rows[2]['risks'])
            self.assertTrue(all(r['status']=='hold' for r in rows))

    def test_changed_during_measurement_does_not_count(self):
        c=coverage.Coverage(self.data,set())
        with patch.object(coverage.os,'getuid',return_value=1000):
            self.assertTrue(c.boundary(self.output,None,self.info))
            with patch.object(coverage,'supplement',return_value=[self.response]):
                summary=c.finish([])
        self.assertEqual(summary['unknown'],1)
        self.assertEqual(summary['measured'],0)
        self.assertFalse(summary['settled'])

    def test_unsupported_boundary_never_proves_safe(self):
        with patch.object(coverage.os,'getuid',return_value=1000):
            for path in (self.data/'backups/migrations/abc',self.data/'apps/x/db',self.data/'workspace/../reports'):
                self.assertFalse(coverage.category(path,self.info,self.data))
            self.info.st_uid=1000
            self.assertFalse(coverage.category(self.output,self.info,self.data))

    def test_inherited_members_do_not_inflate_unknown(self):
        (self.base/'node_modules').mkdir(parents=True)
        stop=self.base/'mnt'
        stop.mkdir()
        data=scan.Inventory(self.data,{}, {},defaultdict(set),{stop},set(),track=True).run()
        self.assertEqual(data['directoryCheck']['unknown'],1)
        self.assertEqual(data['directoryCheck']['parentUnknown'],1)
        self.assertFalse(data['directoryCheck']['inherited'])
        self.assertEqual(data['directoryCheck']['items'][0]['reasons'],{'mount':1})

    def test_receipt_mismatch_detail_preserves_blocker_and_hides_unverified_path(self):
        self.base.mkdir(parents=True)
        for user,wrong,issue,detail in [(self.uid,True,'path','路径与当前目录'),(self.uid+1,False,'owner','账号与执行账号'),
                                         (self.uid+1,True,'both','路径和账号')]:
            receipt=dict(uid=user,path='/untrusted/not-for-display' if wrong else str(self.base))
            (self.base/'.home-task.json').write_text(json.dumps(receipt))
            report=scan.Inventory(self.data,{}, {},defaultdict(set),set(),set()).run()
            tracking.advise(report,100)
            row=report['rows'][0]
            self.assertEqual(row['receiptMismatch'],issue)
            self.assertIn('回执路径或属主不符',row['risks'])
            self.assertEqual(row['status'],'hold')
            self.assertEqual(row['decision'],'unknown')
            self.assertIsNone(row['job'])
            self.assertIn(detail,row['step'])
            self.assertNotIn('not-for-display',str(report))

    def test_unverified_watch_boundary_remains_a_gap(self):
        state=self.data/'state'
        state.mkdir()
        info=dict(active=True,since=100,periodic=['sample'],gaps=[])
        atomic_json(state/'temporary-watch.json',info)
        watch=tracking.summary(state,dict(directoryCheck=dict(settled=[])))['watch']
        self.assertEqual(watch['pendingBoundaries'],1)
        self.assertTrue(watch['gaps'])
        watch=tracking.summary(state,dict(directoryCheck=dict(settled=['sample'])))['watch']
        self.assertFalse(watch['gaps'])
        self.assertEqual(watch['periodicCount'],1)
        self.assertNotIn('periodic',watch)

    def test_systemd_unit_uses_one_local_request_without_ptrace(self):
        render=runpy.run_path(str(Path(__file__).resolve().parents[1]/'scripts/workstation-occupancy-unit.py'))['render']
        srv=render('service','a'*40,1000,'dev','directory')
        self.assertIn('ProtectSystem=strict',srv)
        self.assertIn('/directory_probe.py 1000',srv)
        self.assertIn('CapabilityBoundingSet=CAP_DAC_READ_SEARCH\n',srv)
        self.assertNotIn('CAP_SYS_PTRACE',srv)
        self.assertIn('NoNewPrivileges=yes',srv)
        self.assertIn('PrivateNetwork=yes',srv)
        unit=render('socket','a'*40,1000,'dev','directory')
        self.assertIn('ListenStream='+coverage.SOCKET,unit)
        self.assertIn('Accept=yes',unit)
        self.assertIn('SocketMode=0660',unit)
        with self.assertRaises(ValueError):
            render('service','a'*40,1000,'dev','arbitrary')

    def test_routing_hints_never_claim_an_owner(self):
        keys=['sports','sports-api','mixed','beta']
        projects=[dict(id=k,name=k,group=('B' if k=='beta' else '_none' if k=='mixed' else 'A')) for k in keys]
        index=dict(names={k:k for k in keys},links={k:k for k in keys},
                   directories={'/data/runtime/sports/services':['sports','mixed'],
                                '/home/test/workspace/X/Office':['sports','sports-api']},
                   org=dict(groups={'A':{'name':'SportsWorkspace'},'B':{'name':'BetaWorkspace'}},
                            members={'sports':'A','sports-api':'A','beta':'B'}))
        rows=[self.row(Path(p)) for p in ('/data/runtime/sports/dev/artifacts/prior',
              '/data/workspace/X/Office/test-results','/data/runtime/sports/services/other',
              '/data/runtime/home-build-1000/job.sports','/data/workspace/Other/name',
              '/data/runtime/sports/services/conflict')]
        rows[-1].update(job={'project':'beta'},decision='review')
        rows[-2].update(projectReview='existing',decision='review')
        api.grouped(rows,index)
        api.review_clues(rows,index,projects,dict(current=True,report={'items':[
                    {'item':'name','hint':{'project':'sports','via':'git'}}]}))
        self.assertEqual(rows[0]['workspace'],'SportsWorkspace')
        self.assertEqual(rows[0]['routing']['candidates'],['sports'])
        self.assertEqual(rows[1]['routing']['status'],'multiple')
        self.assertEqual(rows[2]['routing']['candidates'],['mixed','sports'])
        self.assertEqual(rows[3]['routing']['status'],'missing')
        self.assertEqual(rows[4]['routing']['via'],'git')
        self.assertTrue(all(not r['project'] for r in rows[:-1]))
        self.assertEqual(rows[-1]['routing']['status'],'blocked')
        self.assertEqual(rows[-1]['decision'],'unknown')
        self.assertEqual(rows[-2]['decision'],'waiting')
        self.assertFalse(any(r.get('eligible') for r in rows))
