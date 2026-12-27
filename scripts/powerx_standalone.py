"""Operate an existing PowerX standalone deployment. Never provision or migrate it."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

SERVICES = ('postgres', 'redis', 'backend', 'web-admin', 'gateway')
PROJECT = 'powerx'
LABEL = 'com.docker.compose.'


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def check_registration(root, instance, compose):
    require(root.parts[-3:] == ('data', 'standalone', PROJECT), 'Unexpected deployment root.')
    record = instance / 'instance.json'
    env = instance / '.env'
    require(list(instance.parent.iterdir()) == [instance],
            'Expected exactly one registered default instance.')
    for path in (record, env, compose):
        require(path.is_file() and path.resolve() == path, 'Missing or redirected deployment file.')
    registration = json.loads(record.read_text())
    require(isinstance(registration, dict) and registration.get('app') == PROJECT
            and registration.get('project') == PROJECT and registration.get('enabled') is True,
            'Expected an enabled PowerX registration for project powerx.')
    # Compose reads the env file as data. Do not source it as shell code.
    names = re.findall(r'(?m)^[ \t]*(?:export[ \t]+)?COMPOSE_PROJECT_NAME\b(.*)$', env.read_text())
    require(len(names) == 1 and re.fullmatch(r"""\s*=\s*(powerx|'powerx'|"powerx")\s*(?:#.*)?""", names[0]),
            'Set COMPOSE_PROJECT_NAME=powerx once in instances/default/.env.')


def configured_mounts(cli):
    # Compare the deployed Compose file, including local development binds, without printing its contents.
    config = json.loads(subprocess.check_output([*cli, 'config', '--format', 'json'], stderr=subprocess.DEVNULL))
    require(config['name'] == PROJECT and set(config['services']) == set(SERVICES),
            'Unexpected standalone services or project.')
    result = {}
    for service, spec in config['services'].items():
        mounts = [(m['type'], m['source'], m['target'], not m.get('read_only', False))
                  for m in spec.get('volumes', [])]
        for secret in spec.get('secrets', []):
            source = config['secrets'][secret['source']]['file']
            target = Path('/run/secrets') / secret.get('target', secret['source'])
            mounts.append(('bind', source, str(target), False))
        result[service] = sorted(mounts)
    return result


def check_containers(instance, compose, data, configured):
    ids = subprocess.check_output(['docker', 'ps', '-aq', '--filter', 'label=' + LABEL + 'project=powerx'],
                                  text=True).split()
    require(len(ids) == len(SERVICES), 'Expected five existing PowerX containers. Check the deployment.')
    fields = ['project', 'project.working_dir', 'project.config_files', 'service']
    template = ','.join('{{json (index .Config.Labels "' + LABEL + key + '")}}' for key in fields)
    lines = subprocess.check_output(['docker', 'inspect', '--type', 'container', '--format',
                                     '[' + template + ',{{json .Mounts}}]', *ids],
                                    text=True).splitlines()
    expected = {
        ('postgres', '/var/lib/postgresql/data'): (data / 'postgres', True),
        ('redis', '/data'): (data / 'redis', True),
        ('backend', '/data'): (data / 'runtime', True),
        ('backend', '/app/storage/system-snapshots'): (data / 'system-snapshots', True),
        ('backend', '/etc/powerx'): (instance / 'config', True),
        ('gateway', '/etc/nginx/conf.d/default.conf'): (instance / 'gateway.conf', False),
        ('postgres', '/run/secrets/postgres-password'): (instance / 'config/postgres-password', False),
        ('redis', '/run/secrets/redis-password'): (instance / 'config/redis-password', False),
    }
    starting = configured is not None
    remaining = set(SERVICES)
    for line in lines:
        project, directory, config, service, mounts = json.loads(line)
        require((project, directory, config) == (PROJECT, str(instance), str(compose))
                and service in remaining, 'Container ownership conflict. Check Compose labels.')
        remaining.remove(service)
        if starting:
            actual = sorted((m['Type'], m['Source'], m['Destination'], m['RW']) for m in mounts)
            require(actual == configured[service], 'Container mounts differ from standalone configuration.')
        for mount in mounts:
            key = service, mount['Destination']
            if key in expected:
                source, writable = expected.pop(key)
                require(mount['Type'] == 'bind' and mount['Source'] == str(source) and mount['RW'] is writable,
                        'Unexpected PowerX data or configuration mount.')
            elif mount['Source'].startswith('/data/runtime/'):
                source = Path(mount['Source'])
                require(Path('/data/runtime/powerx') in source.parents and '..' not in source.parts,
                        'Unexpected PowerX runtime mount.')
                if starting:
                    require(source.is_dir() and source.resolve() == source, 'Missing or redirected runtime directory.')
    require(not remaining and not expected, 'Incomplete PowerX service or mount set.')
    if starting:
        for path in (data / 'postgres', data / 'redis', data / 'runtime', data / 'system-snapshots',
                     instance / 'config'):
            require(path.is_dir() and path.resolve() == path, 'Missing or redirected persistent directory.')
        gateway = instance / 'gateway.conf'
        require(gateway.is_file() and gateway.resolve() == gateway, 'Missing or redirected gateway configuration.')


def main(args):
    root = Path.cwd()
    instance = root / 'instances/default'
    data = root / 'data/instances/default'
    compose = root / 'apps/powerx/compose.yml'
    require(len(args) >= 2 and args[1] == 'default', 'Expected instance default.')
    check_registration(root, instance, compose)
    commands = {
        'status': ['ps', '--all'],
        'logs': ['logs', '--tail', '100', 'backend', 'web-admin', 'gateway'],
        'start': ['start', '--wait', '--wait-timeout', '300', *SERVICES],
        'stop': ['stop', *reversed(SERVICES)],
    }
    os.environ.update(COMPOSE_PROJECT_NAME=PROJECT, POWERX_DATA_DIR=str(data))
    cli = ['docker', 'compose', '-p', PROJECT, '--project-directory', str(instance),
           '--env-file', str(instance / '.env'), '-f', str(compose), '--profile', 'standalone']
    action = args[0]
    if action == 'compose':
        command = args[2:]
        require(command in (['config', '--quiet'], ['config', '--images'], ['config', '--format', 'json']),
                'Only read-only Compose configuration checks are available.')
    else:
        require(action in commands and len(args) == 2, 'Unsupported standalone action. No initialization or updates.')
        check_containers(instance, compose, data, configured_mounts(cli) if action == 'start' else None)
        command = commands[action]
    os.execvp('docker', [*cli, *command])


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
        sys.exit('Cannot verify the PowerX deployment. Check registration, configuration and Docker access.')
