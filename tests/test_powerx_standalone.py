"""Exercise the standalone entry point without starting Docker services."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StandaloneTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / 'data/standalone/powerx'
        self.instance = self.root / 'instances/default'
        self.data = self.root / 'data/instances/default'
        self.compose = self.root / 'apps/powerx/compose.yml'
        for directory in (self.root / 'scripts', self.instance / 'config', self.compose.parent):
            directory.mkdir(parents=True)
        for name in ('apps.sh', 'powerx_standalone.py'):
            shutil.copy(ROOT / 'scripts' / name, self.root / 'scripts')
        shutil.copy(ROOT / 'apps/powerx/compose.yml', self.compose)
        (self.instance / 'gateway.conf').touch()
        (self.instance / 'instance.json').write_text('{"app":"powerx","project":"powerx","enabled":true}')
        self.env = self.instance / '.env'
        self.env.write_text('COMPOSE_PROJECT_NAME=powerx\nPOWERX_DATA_DIR=./wrong\n'
                            'POWERX_BACKEND_IMAGE=example/backend:test\nPOWERX_WEB_IMAGE=example/web:test\n')
        for directory in ('runtime', 'system-snapshots', 'postgres', 'redis'):
            (self.data / directory).mkdir(parents=True)
        self.rows = []
        for service in ('postgres', 'redis', 'backend', 'web-admin', 'gateway'):
            self.rows.append(['powerx', str(self.instance), str(self.compose), service, []])
        for index, source, target, writable in (
            (0, self.data / 'postgres', '/var/lib/postgresql/data', True),
            (1, self.data / 'redis', '/data', True),
            (2, self.data / 'runtime', '/data', True),
            (2, self.data / 'system-snapshots', '/app/storage/system-snapshots', True),
            (2, self.instance / 'config', '/etc/powerx', True),
            (4, self.instance / 'gateway.conf', '/etc/nginx/conf.d/default.conf', False),
            (0, self.instance / 'config/postgres-password', '/run/secrets/postgres-password', False),
            (1, self.instance / 'config/redis-password', '/run/secrets/redis-password', False),
        ):
            self.rows[index][-1].append(dict(Type='bind', Source=str(source), Destination=target, RW=writable))
        self.config = {'name': 'powerx', 'services': {}, 'secrets': {}}
        for _, _, _, name, mounts in self.rows:
            service = {'volumes': [], 'secrets': []}
            self.config['services'][name] = service
            for mount in mounts:
                target = mount['Destination']
                if target.startswith('/run/secrets/'):
                    key = Path(target).name
                    service['secrets'].append({'source': key})
                    self.config['secrets'][key] = {'file': mount['Source']}
                else:
                    service['volumes'].append(dict(type='bind', source=mount['Source'],
                                                   target=target, read_only=not mount['RW']))
        docker = self.root / 'docker'
        docker.write_text('''#!/bin/sh
case "$1" in
  ps) [ "$*" = "ps -aq --filter label=com.docker.compose.project=powerx" ] || exit 2
      echo "1 2 3 4 5" ;;
  inspect) cat rows ;;
  compose) case "$*" in
    *" config --format json") cat config.json ;;
    *) echo "$COMPOSE_PROJECT_NAME|$POWERX_DATA_DIR|$*" >> calls ;;
    esac ;;
  *) exit 2 ;;
esac
''')
        docker.chmod(0o700)

    def invoke(self, *args, ok=True, real=False):
        (self.root / 'config.json').write_text(json.dumps(self.config))
        (self.root / 'rows').write_text(''.join(json.dumps(row) + '\n' for row in self.rows))
        env = dict(os.environ, COMPOSE_PROJECT_NAME='other', POWERX_DATA_DIR='/wrong')
        if not real:
            env['PATH'] = str(self.root) + os.pathsep + env['PATH']
        result = subprocess.run(['sh', 'scripts/apps.sh', *args], cwd=self.root,
                                text=True, env=env, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        if not ok:
            self.assertFalse((self.root / 'calls').exists())
        return result.stdout

    def test_read_only_preview_before_containers_exist(self):
        self.rows.clear()
        self.assertNotIn('init', self.invoke('help'))
        self.invoke('compose', 'default', 'config', '--quiet')
        self.invoke('compose', 'default', 'config', '--images')
        calls = (self.root / 'calls').read_text().splitlines()
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].endswith('--profile standalone config --quiet'))
        self.assertTrue(calls[1].endswith('--profile standalone config --images'))

    def test_legacy_instance_keeps_its_project(self):
        old = self.root.with_name('powerx-home')
        self.root.rename(old)
        self.root = old
        instance = old / 'instances/powerx-home'
        (old / 'instances/default').rename(instance)
        (instance / 'instance.json').write_text('{"app":"powerx","project":"powerx-home","enabled":true}')
        env = instance / '.env'
        env.write_text(env.read_text().replace('NAME=powerx', 'NAME=powerx-home'))
        self.invoke('status', 'powerx-home')
        calls = (old / 'calls').read_text()
        self.assertIn(f"powerx-home|{old}/data/instances/powerx-home|compose -p powerx-home --project-directory {instance}", calls)
        self.assertNotIn('--profile standalone', calls)

    def test_existing_services_only(self):
        for action in ('start', 'status', 'logs', 'stop'):
            self.invoke(action, 'default')
        prefix = (f'powerx|{self.data}|compose -p powerx --project-directory {self.instance} '
                  f'--env-file {self.env} -f {self.compose} --profile standalone ')
        self.assertEqual((self.root / 'calls').read_text().splitlines(), [
            prefix + 'start --wait --wait-timeout 300 postgres redis backend web-admin gateway',
            prefix + 'ps --all', prefix + 'logs --tail 100 backend web-admin gateway',
            prefix + 'stop gateway web-admin backend redis postgres'])

    def test_never_provision_or_redirect(self):
        for action in ('init', 'migrate', 'credentials', 'setup-values'):
            self.invoke(action, 'default', ok=False)
        self.invoke('init', 'powerx', ok=False)
        self.assertFalse((self.root / 'instances/powerx').exists())
        for args in (['up'], ['-p', 'other', 'config'], ['config', '--project-directory', '/tmp']):
            self.invoke('compose', 'default', *args, ok=False)

    def test_reject_conflicting_evidence(self):
        for column, value in enumerate(['other', '/other', '/other.yml', 'gateway']):
            previous = self.rows[0][column]
            self.rows[0][column] = value
            self.invoke('stop', 'default', ok=False)
            self.rows[0][column] = previous
        self.rows[0][-1][0]['Source'] = '/wrong'
        self.invoke('start', 'default', ok=False)
        self.rows.pop(0)
        self.invoke('status', 'default', ok=False)

    def test_drift_in_custom_mounts_blocks_start(self):
        self.config['services']['backend']['volumes'].append(
            dict(type='bind', source='/data/runtime/powerx/dev/backend', target='/opt/powerx-dev', read_only=True))
        self.invoke('start', 'default', ok=False)

    def test_missing_data_not_created(self):
        path = self.data / 'postgres'
        path.rmdir()
        self.invoke('start', 'default', ok=False)
        self.assertFalse(path.exists())
        path.symlink_to(self.data / 'runtime')
        self.invoke('start', 'default', ok=False)

    def test_require_explicit_registration(self):
        original = self.env.read_text()
        for value in ('', 'COMPOSE_PROJECT_NAME=default', original + 'COMPOSE_PROJECT_NAME=powerx'):
            self.env.write_text(value)
            self.invoke('compose', 'default', 'config', '--quiet', ok=False)
        self.env.write_text(original)
        record = self.instance / 'instance.json'
        for key, value in [('app', 'other'), ('project', 'default'), ('enabled', False)]:
            registration = dict(app='powerx', project='powerx', enabled=True)
            registration[key] = value
            record.write_text(json.dumps(registration))
            self.invoke('status', 'default', ok=False)

    @unittest.skipUnless(shutil.which('docker') and os.getenv('XDOCKER_TEST_NO_DOCKER') != '1',
                         'Docker Compose CLI required for config only')
    def test_render_real_compose_without_creating_containers(self):
        config = json.loads(self.invoke('compose', 'default', 'config', '--format', 'json', real=True))
        self.assertEqual(config['name'], 'powerx')
        self.assertEqual(config['networks']['ingress']['name'], 'powerx_ingress')
        services = config['services']
        self.assertEqual(set(services), {'backend', 'web-admin', 'gateway', 'postgres', 'redis'})
        for service, target, source in (
            ('backend', '/etc/powerx', self.instance / 'config'),
            ('backend', '/data', self.data / 'runtime'),
            ('backend', '/app/storage/system-snapshots', self.data / 'system-snapshots'),
            ('postgres', '/var/lib/postgresql/data', self.data / 'postgres'),
            ('redis', '/data', self.data / 'redis'),
            ('gateway', '/etc/nginx/conf.d/default.conf', self.instance / 'gateway.conf'),
        ):
            paths = {v['target']: v['source'] for v in services[service]['volumes']}
            self.assertEqual(paths[target], str(source))
