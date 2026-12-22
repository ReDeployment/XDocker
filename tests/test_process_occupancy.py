"""In-process /proc fixtures and a socket pair only. No real service or elevated privileges."""
import json
import os
from pathlib import Path
import runpy
import socket
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import process_probe as probe
import process_occupancy as occupancy
import reclaim
import temporary_scan as scan
import temporary_tracking as tracking


class OccupancyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = Path('/data/runtime/home-build-1000/job.unit')
        self.log = self.path/'tmp/a.tmp'
        self.user = os.getuid()
        self.pid = 987654
        self.proc = self.root/str(self.pid)
        (self.proc/'fd').mkdir(parents=True)
        (self.proc/'cwd').symlink_to(self.path)
        (self.proc/'exe').symlink_to('/usr/bin/node')
        (self.proc/'fd/3').symlink_to(self.log)
        (self.proc/'fd/4').symlink_to('/home/example/.ssh/private')
        (self.proc/'status').write_text('Uid:\t'+'\t'.join([str(self.user)]*4)+'\n')
        (self.proc/'comm').write_text('node\n')
        (self.proc/'stat').write_text('987654 (xxx) y) S '+'0 '*18+'1234 0 0\n')
        root = patch.object(probe, 'ROOT', self.root)
        root.start()
        self.addCleanup(root.stop)
        self.refs = occupancy.References()
        self.warnings = set()

    def test_direct_matches_files_and_ancestors_not_siblings(self):
        with patch.object(occupancy, 'supplement') as backup:
            self.refs.scan(self.warnings)
            backup.assert_not_called()
        self.assertEqual(self.warnings, set())
        self.assertEqual(self.refs.summary['direct'], 1)
        self.assertEqual(self.refs.matches(self.path), {self.pid:probe.CWD | probe.OPEN})
        self.assertFalse(self.refs.matches(self.path/'unrelated'))
        self.assertFalse(self.refs.matches('/home/example/.ssh/private'))
        row = dict(path=str(self.path), risks=set())
        scan.add_references([row], self.refs)
        self.assertEqual(row['processes'], [dict(pid=self.pid, fields=5, program='node')])
        self.assertIn('进程引用', row['risks'])
        self.assertNotIn('private', str(row))
        scanner = SimpleNamespace(files=[(str(self.log), '', None, 0, '')], refs=self.refs)
        self.assertIn('进程 PID 987654', tracking.file_references(scanner)[tracking.path_id(self.log)])
        with self.assertRaisesRegex(ValueError, '存在进程'):
            reclaim.mounted(self.path, self.refs, set())
        reclaim.mounted(self.path/'unrelated', self.refs, set())
        with self.assertRaisesRegex(ValueError,'超出进程'):
            reclaim.mounted(Path('/home/other/job.x'), self.refs, set())

    def test_denied_does_not_drop_other_links_or_authorize_reclaim(self):
        original = os.readlink
        def partial(path):
            if Path(path).name == 'cwd':
                raise PermissionError
            return original(path)
        with patch.object(probe.os,'readlink',side_effect=partial), \
                patch.object(occupancy,'supplement',side_effect=FileNotFoundError):
            self.refs.scan(self.warnings)
        self.assertEqual(self.refs.summary['helper'], 'absent')
        self.assertEqual(self.refs.summary['unknown'], 1)
        self.assertEqual(self.refs.summary['details'][0]['fields'], probe.CWD)
        self.assertEqual(self.refs.matches(self.log), {self.pid:probe.OPEN})
        self.assertIn(occupancy.WARNING, self.warnings)

    def test_assisted_success_protects_file_and_directory(self):
        salt = b'x'*16
        state, tags = probe.check(self.pid, 1234, self.user, salt)
        self.assertEqual(state, 'ok')
        self.assertNotIn('job.unit', str(tags))
        with patch.object(probe, 'inspect', return_value=7), \
                patch.object(occupancy, 'supplement', return_value=(salt, [(self.pid,1234,state,tags)])) as call:
            self.refs.scan(self.warnings)
        call.assert_called_once_with([(self.pid,1234)])
        self.assertEqual(self.refs.summary['assisted'], 1)
        self.assertEqual(self.refs.summary['verified'], [dict(pid=self.pid,program='node',fields=7)])
        self.assertEqual(self.refs.summary['unknown'], 0)
        self.assertFalse(self.warnings)
        with self.assertRaises(ValueError):
            reclaim.mounted(self.log, self.refs, set())
        with self.assertRaises(ValueError):
            reclaim.mounted(self.path, self.refs, set())

    def test_same_tick_and_same_account_required_on_both_sides(self):
        self.assertEqual(probe.identity(self.proc), (1234,b'S'))
        self.assertEqual(probe.check(self.pid,1235,self.user,b''), ('changed',{}))
        self.assertEqual(probe.check(self.pid,1234,self.user+1,b''), ('changed',{}))
        with patch.object(probe,'same_user',side_effect=[True,False]):
            self.assertEqual(probe.check(self.pid,1234,self.user,b''), ('changed',{}))
        with patch.object(probe,'identity',side_effect=[(1234,b'S'),(1235,b'S')]):
            self.assertEqual(probe.check(self.pid,1234,self.user,b''), ('changed',{}))
        (self.proc/'status').write_text('Uid: 0 1 2 3\n')
        self.assertEqual(probe.check(self.pid,1234,self.user,b''), ('changed',{}))

    def test_exited_leader_with_other_threads_is_not_counted_as_gone(self):
        (self.proc/'stat').write_text('987654 (xxx) Z '+'0 '*18+'1234 0 0\n')
        (self.proc/'task'/str(self.pid)).mkdir(parents=True)
        (self.proc/'task/998877').mkdir()
        self.refs.scan(self.warnings)
        self.assertIn(occupancy.WARNING, self.warnings)
        self.assertEqual(self.refs.summary['gone'],0)

    def test_process_disappeared_vs_live_missing_link(self):
        self.assertEqual(probe.check(self.pid+1,1234,self.user,b''), ('gone',{}))
        (self.proc/'cwd').unlink()
        self.assertEqual(probe.check(self.pid,1234,self.user,b''), ('changed',{}))
        self.refs.scan(self.warnings)
        self.assertIn(occupancy.WARNING, self.warnings)
        self.assertEqual(self.refs.summary['details'][0]['reason'], 'changed')

    def test_closing_descriptor_and_deleted_file(self):
        (self.proc/'fd/4').unlink()
        (self.proc/'fd/4').symlink_to(str(self.log)+' (deleted)')
        original = os.readlink
        def raced(path):
            if Path(path).name == '3':
                raise FileNotFoundError
            return original(path)
        with patch.object(probe.os,'readlink',side_effect=raced):
            self.refs.scan(self.warnings)
        self.assertFalse(self.warnings)
        self.assertEqual(self.refs.matches(self.log), {self.pid:probe.OPEN})
        self.assertEqual(self.refs.matches(str(self.log)+' (deleted)'), {self.pid:probe.OPEN})

    def test_probe_denied_timeout_bad_response_and_limit_stay_unknown(self):
        for cause, name in [(PermissionError,'permission'),(TimeoutError,'failed'),(ValueError,'failed')]:
            refs = occupancy.References()
            warnings = set()
            with patch.object(probe, 'inspect', return_value=7), patch.object(occupancy,'supplement',side_effect=cause):
                refs.scan(warnings)
            self.assertIn(occupancy.WARNING, warnings)
            self.assertEqual(refs.summary['helper'],name)
        with patch.object(probe,'LIMIT',0), patch.object(probe, 'inspect', return_value=7), \
                patch.object(occupancy, 'supplement', side_effect=TimeoutError):
            self.refs.scan(self.warnings)
        self.assertEqual(self.refs.summary['details'][0]['reason'],'limit')

    def test_supplement_changed_gone_and_denied_distinguished(self):
        items = [[11,111,'changed',{}], [22,222,'gone',{}], [33,333,'denied',{}]]
        with patch.object(occupancy, 'supplement', return_value=(b'', items)):
            self.refs.complete([(p,t,3) for p,t,*_ in items])
        self.assertEqual(self.refs.summary['gone'],1)
        self.assertEqual(self.refs.summary['unknown'],2)
        self.assertEqual([i['pid'] for i in self.refs.summary['details']],[11,33])

    def exchange(self, packet, caller=1000):
        a,b = socket.socketpair()
        with a, b, patch.object(probe, 'peer', return_value=caller):
            a.sendall(packet)
            a.shutdown(socket.SHUT_WR)
            probe.serve(b,1000)
            b.shutdown(socket.SHUT_WR)
            return probe.receive(a,probe.MAX_REPLY)

    def test_socket_returns_bound_opaque_tokens_only(self):
        request = probe.MAGIC + probe.PAIR.pack(self.pid,1234)
        with patch.object(probe,'same_user', return_value=True):
            reply = self.exchange(request)
        salt, rows = occupancy.decode(reply,[(self.pid,1234)])
        self.assertNotIn(b'job.unit',reply)
        self.assertNotIn(b'/data',reply)
        self.assertNotIn(b'private',reply)
        self.assertEqual(rows[0][3][probe.token(salt,self.log)],probe.OPEN)
        a, b = socket.socketpair()
        with a, b:
            self.assertEqual(probe.peer(a),os.getuid())

    def test_non_owner_malformed_and_duplicates_rejected(self):
        pair = probe.PAIR.pack(self.pid,1234)
        with self.assertRaises(PermissionError):
            self.exchange(probe.MAGIC+pair,1001)
        for body in (b'',b'/data',pair+pair,probe.PAIR.pack(0,1234),pair*(probe.LIMIT+1)):
            with self.assertRaises((ValueError,struct.error)):
                self.exchange(probe.MAGIC+body)

    def test_decoder_never_uses_partial_or_reordered_claims(self):
        row = [self.pid,1234,'ok',{}]
        for rows in ([], [row,row], [[self.pid,1235,'ok',{}]], [[self.pid,1234,'recycled',{}]],
                     [[self.pid,1234,'ok',{'/data/test':1}]], [[self.pid,1234,'ok',{'a'*64:8}]]):
            with self.assertRaises(ValueError):
                occupancy.decode(probe.MAGIC+json.dumps(['a'*32,rows]).encode(),[(self.pid,1234)])

    def test_no_arbitrary_comm_or_path_in_error_metadata(self):
        (self.proc/'comm').write_text('sensitive-line')
        with patch.object(probe,'inspect',return_value=7),patch.object(occupancy,'supplement',side_effect=OSError):
            self.refs.scan(self.warnings)
        self.assertNotIn('sensitive',str(self.refs.summary))
        self.assertNotIn('/data',str(self.refs.summary))

    def test_unit_only_a_fixed_python_and_local_socket(self):
        path = Path(__file__).resolve().parents[1]/'scripts/workstation-occupancy-unit.py'
        render = runpy.run_path(str(path))['render']
        service = render('service','a'*40,1000,'dev')
        self.assertIn('ExecStart=/usr/bin/python3 -ISB /usr/local/lib/xdocker-occupancy/',service)
        self.assertIn('RestrictAddressFamilies=AF_UNIX',service)
        self.assertIn('InaccessiblePaths=-/data',service)
        self.assertIn('NoNewPrivileges=yes',service)
        self.assertNotIn('sudo',service)
        unit = render('socket','a'*40,1000,'dev')
        self.assertIn('ListenStream='+occupancy.SOCKET,unit)
        self.assertIn('SocketMode=0660',unit)
        for values in [('dev',1000,'dev'),('a'*40,0,'dev'),('a'*40,1000,'n\nExecStart=x')]:
            with self.assertRaises(ValueError):
                render('service',*values)
