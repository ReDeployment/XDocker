"""The environment inventory may read current evidence but never confer runtime rights."""
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'services/admin'))
import environment_inventory as inv
import test_admin


def row(name, wd='/deploy/instances/default', service='backend'):
    return dict(Id=name, Names=['/'+name], Labels={inv.COMPOSE+'project': 'app',
        inv.COMPOSE+'project.working_dir': wd, inv.COMPOSE+'service': service, 'secret': 'hidden'},
        State='running', Mounts=[dict(Type='bind', Source='/private', Destination='/opt/powerx-dev')],
        Ports=[dict(PublicPort=8080, PrivatePort=80, Type='tcp')])


class Inventory(unittest.TestCase):
    index = dict(directories={'/deploy': ['a']}, names={'a': 'App'})

    def test_separate_tasks_same_branch_and_conflicts(self):
        groups = inv.observe([row('a', '/tree1'), row('b', '/tree2'), row('c', '/deploy/test'),
                              row('d', '/deploy/../other')], self.index,
                             {'/tree1': (['a'], 'develop'), '/tree2': (['a'], 'develop'),
                              '/deploy/test': (['b'], 'feature')}, {})
        self.assertEqual(len(groups), 4)
        self.assertEqual([g['project'] for g in groups], ['a', 'a', '', ''])
        self.assertTrue(groups[2]['conflict'])
        self.assertNotIn('hidden', str(groups))
        self.assertNotIn('/private', str(groups))

    def test_release_requires_running_and_exact_mount(self):
        versions = {('a', '/deploy/instances/default', 'backend', '/private'): {'branch': 'task'}}
        rows = [row('one'), row('two'), row('three'), row('four', service='postgres')]
        rows[1]['Mounts'] = []
        rows[2]['State'] = 'exited'
        group, = inv.observe(rows, self.index, {}, versions)
        self.assertEqual([c['release'] for c in group['items']], [{'branch': 'task'}, None, None, None])
        self.assertEqual(group['items'][3]['db'], 'PostgreSQL')
        self.assertIsNone(group['items'][0]['memory'])

    def test_capacity_fails_closed_and_reserves_headroom(self):
        report = dict(at=15, fresh=False, host=dict(hostname=socket.gethostname(), cpu_percent=55,
                      cpu_logical=16, memory_available=15*inv.GIB))
        with patch.object(inv, 'report_read', return_value=report), patch.object(inv.shutil, 'disk_usage',
                return_value=SimpleNamespace(free=30*inv.GIB, total=100*inv.GIB)):
            self.assertIsNone(inv.capacity('unused'))
            report['fresh'] = True
            self.assertEqual(inv.capacity('unused'), dict(at=15, cpu=4, ram=0, disk=10))

    def test_untagged_database_with_custom_name(self):
        item = row('business')
        item['Mounts'] = [dict(Destination='/var/lib/postgresql/data')]
        self.assertEqual(inv.database(item, 'business', 'business'), '')
        item['Ports'] = [dict(PrivatePort=5432)]
        self.assertEqual(inv.database(item, 'business', 'business'), 'PostgreSQL')


class InventoryAPI(unittest.TestCase):
    setUp = test_admin.AdminTests.setUp
    post = test_admin.AdminTests.post
    login = test_admin.AdminTests.login

    def test_auth_and_read_only(self):
        url = '/api/resources/environments'
        self.assertEqual(self.client.get(url).status_code, 401)
        self.login()
        self.app.config['NATIVE_MODE'] = True
        with patch.object(self.docker, 'request', return_value=[row('item')]) as engine:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.json['groups']), 1)
            engine.assert_called_once_with('GET', '/containers/json?all=true', timeout=4)
            engine.side_effect = inv.DockerError('hidden')
            failure = self.client.get(url)
            self.assertEqual(failure.status_code, 503)
            self.assertNotIn('hidden', failure.text)
