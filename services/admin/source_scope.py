"""Narrow an existing inventory. No HTTP-supplied path is ever opened."""
from fnmatch import fnmatchcase
from hashlib import sha256
import json
import re

DEFAULT = dict(mode='auto', include=[], exclude=[])
DEFAULT_OFF = dict(DEFAULT, mode='default_off')
OFF = ('paused', 'excluded', 'default_off')
EMPTY = dict(revision='initial', projects={}, exclude=[])


def validate(value, global_only=False):
    fields = {'exclude'} if global_only else set(DEFAULT)
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError('invalid-scope')
    if not global_only and value['mode'] not in ('auto', 'only', 'paused', 'excluded'):
        raise ValueError('invalid-mode')
    for key in fields - {'mode'}:
        rules = value[key]
        if not isinstance(rules, list) or len(rules) > 64:
            raise ValueError('invalid-patterns')
        for s in rules:
            if (not isinstance(s, str) or not 1 <= len(s) <= 240 or s.strip() != s
                    or re.search(r'[\x00-\x1f\\\[\]]', s) or '**' in s or s.count('*') > 6
                    or any(k in ('', '.', '..', '.git') for k in s.removesuffix('/').split('/'))):
                raise ValueError('invalid-pattern')
    if value.get('mode') == 'only' and not value['include']:
        raise ValueError('include-required')
    return value


def checked(config):
    validate(dict(exclude=config['exclude']), True)
    if not isinstance(config['projects'], dict) or not isinstance(config['revision'], str):
        raise ValueError('invalid-scope')
    for rule in config['projects'].values():
        validate(rule)
    return config


def generated_copy(path):
    # Match only randomized staging roots and their source subtrees.
    return re.search(r'/\.(?:sample-confirm|craft-build)-[A-Za-z0-9]{6,12}/src/', str(path)) is not None


def classification(row):
    if 'selected' in row:
        return 'runtime'
    # Validation jobs unpack a pair of source trees below a random workspace.
    # Do not opt a real Git checkout out on the basis of a similar name.
    if not row.get('common') and generated_copy(row['dir']):
        return 'copy'
    if re.search(r'/(?:artifacts(?:-|/)|\.runtime/|\.dataset-build\.|\.powerx-|tmp/)|\.rollback-', row['dir']):
        return 'copy'
    if row.get('gitdir') != row.get('common') or row.get('category') in ('tree', 'release'):
        return 'release' if '/releases/' in row['dir'] else 'tree'
    return 'project'


def default_policy(row):
    # A worktree may share a Git store with active code. Only its own files opt out.
    return DEFAULT_OFF if classification(row) in ('copy', 'release') else DEFAULT


def effective_policy(row, config):
    return config['projects'].get(row['dir'], default_policy(row))


def inactive_totals(totals):
    # Old catalogs can predate the opt-in policy. Do not present stale selected counts.
    return dict(count=0, size=0, private=0, types={}, version='',
                skipped=totals['count'] + totals['skipped'],
                skippedSize=totals['size'] + totals['skippedSize'])


def kind_of(name, group):
    if group == 'private':
        return 'private'
    name = name.lower()
    ext = name.rsplit('.', 1)[-1]
    if re.search(r'\.log(?:\.\d+)?$', name):
        return 'log'
    if ext in ('db', 'sqlite', 'sqlite3', 'dump', 'pgdump', 'db-wal', 'db-shm', 'bak'):
        return 'database'
    if ext in ('zip', 'gz', 'tar', 'tgz', 'rar', 'zst', '7z', 'xz'):
        return 'archive'
    if 'uploads' in name.split('/') or ext in ('jpg','jpeg','png','gif','webp','mp4','mov','mp3','wav','webm'):
        return 'media'
    if ext in ('md', 'mdx', 'rst', 'txt', 'pdf', 'docx'):
        return 'docs'
    if ext == 'sql':
        return 'sql'
    if ext in 'go py ts tsx mts js jsx vue mjs cjs swift rs sh bash zsh css scss html yaml yml json toml ini tmpl proto xml mod sum dart java kt rb php graphql gql less sass lock patch diff gradle properties hpp h c cpp ps1'.split():
        return 'code'
    return 'other'


def matches(name, patterns):
    # Bare names match anywhere. Paths are root-relative, * and ? never cross /.
    if not patterns:
        return False
    parts = name.split('/')
    for pattern in patterns:
        directory = pattern.endswith('/')
        pattern = pattern.removesuffix('/')
        if '/' not in pattern:
            if any(fnmatchcase(s, pattern) for s in (parts[:-1] if directory else parts[-1:])):
                return True
        else:
            keys = pattern.split('/')
            if (len(parts) > len(keys) if directory else len(parts) == len(keys)):
                if all(fnmatchcase(s, k) for s, k in zip(parts, keys)):
                    return True
    return False


def reason(name, rule, globally):
    if rule['mode'] in OFF:
        return rule['mode']
    if matches(name, globally):
        return 'global'
    if matches(name, rule['exclude']):
        return 'local'
    if rule['mode'] == 'only' and not matches(name, rule['include']):
        return 'outside'
    return ''


def evaluate(items, rule, globally, visit=None):
    total = dict(count=0, size=0, skipped=0, skippedSize=0, private=0, types={})
    omitted = []
    for name, size, kind in items:
        why = reason(name, rule, globally)
        if why:
            omitted.append(name)
            total['skipped'] += 1
            total['skippedSize'] += size
        else:
            total['count'] += 1
            total['size'] += size
            if kind == 'private':
                total['private'] += 1
            row = total['types'].setdefault(kind, [0, 0])
            row[0] += 1
            row[1] += size
        if visit:
            visit(name, size, kind, why)
    if rule['mode'] == 'default_off':
        return inactive_totals(total)
    # Compare effective omissions. A global edit need not invalidate every receipt.
    total['version'] = sha256(json.dumps(sorted(omitted)).encode()).hexdigest()[:20] if omitted else ''
    return total
