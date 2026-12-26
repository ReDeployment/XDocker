"""Bounded discovery rules shared by the periodic inventory and Linux change observer.

Names select things to examine. They never confer project ownership or removal rights.
"""
from functools import lru_cache
from pathlib import Path
import os
import re

GROUPS = {'artifacts', 'preview-artifacts', 'release-artifacts', 'releases', 'verification',
          'test-results', 'playwright-report', 'test-reports', 'screenshots', 'traces'}
DEPENDENCIES = {'node_modules', '.venv', 'venv', 'go-build', 'gocache'}
EXCLUDE = {'go-cache', 'powerx-core', 'go-mod', '.pnpm-store', 'node_modules', 'shared', 'cache'}
HIDDEN = {'.git', '.ssh', '.aws', '.env', '.gnupg', '.local', '.docker', '.kube', '.config',
          '.cache', '.changes', '.migrations', '.runtime', '.idea', '.vscode', '.codex',
          '.pnpm-store', '.pnpm', '.npm', '.venv', '.recoverable-trash', '.gitlab', '.github'}
PRIVATE = re.compile(r'(?i)(?:^|[-_.])(?:passw(?:or)?d|token|cookie|secret|credential[s]?|'
                     r'private|credentials?|secret[s]?|\.?env|oauth|auth|rsa|apikey|accesskey|kms)(?:[-_.]|$)')
SPECIAL = re.compile(r'(?i)(?:^|[._-])(?:build|test|tests|verify|verification|audit|retirement|'
                     r'authoring|acceptance|temp|tmp|diagnostics?|smoke|trial|bench|export|preview|'
                     r'e2e|uat|installer|transfer|migration|rehearsal|backup|upgrade|artifacts?|scratch|'
                     r'trace|screenshots?|playwright|review|rollback|autobackup|reports?)(?:[-_.]|$)')
SLOT = re.compile(r'\.[A-Za-z0-9_-]{6,12}$')
AVOID = {'data','databases','database','db','postgres','pgdata','mysql','redis','uploads','volumes',
         'keys','private','config','conf','secrets','kms','storage','certificates','node_modules','logs',
         'go-cache','go-mod','go-build','venv','gocache','cache','caches','current','previous','toolchain'}
STAGING = {'tmp','temp','scratch','output','reports','test-results','playwright-report','test-reports',
           'screenshots','traces','verification','videos','artifacts','logs','evidence'}
ENVIRONMENTS = {'dev','home','test','stage','staging','development','qa','sandbox','local'}
KINDS = {'scratch': {'.tmp','.log','.out','.trace','.temp'},
         'media': {'.png','.jpg','.jpeg','.webp','.webm','.mp4'},
         'report': {'.xml','.txt','.log','.json','.html','.har','.junit'},
         'partial': {'.part','.partial','.crdownload'}}
TEMP_OUTPUT = re.compile(r'(?i)(?:^|[-_.])(?:test|screenshot|snapshot|e2e|trace|playwright|'
                         r'coverage|report|result|junit|benchmark|recording|temp|tmp|verify)(?:[-_.]|$)')


# These folders often live *inside* a scratch directory. A report-looking filename there
# does not establish that it is a generated report. Preserve counts without listing names.
SUMMARY_GROUPS = {
    'delivery': frozenset({'dist','.output'}),
    'source': frozenset({'testdata','test-data','test_data','fixtures','__fixtures__','__snapshots__',
                         'docs','examples','samples','mockdata','assets','static','public'}),
    'environment': frozenset({'gomodcache','gomod','go-mod','gopath','go-cache','go-build','gocache',
                              'node_modules','.pnpm-store','site-packages','dist-packages','venv','.venv',
                              '.cache','__pycache__','shared_proto_db','vendor','browser-profile'}),
    'business': frozenset({'attachments','mail-attachments','attachments-staging','mail-attachments-staging',
                           'uploads','user-uploads','customer','customers','tenants','accounts','orders',
                           'order','payments','paid','billing','payment','userdata','user-data'})
}
SUMMARY_NAMES = {name:category for category,names in SUMMARY_GROUPS.items() for name in names}


def summary_group(name):
    lower = name.lower()
    if lower.startswith(('playwright_chromiumdev_profile-','playwright_firefoxdev_profile-',
                         'playwright_webkitdev_profile-')) or lower.endswith(('.dist-info','.egg-info')):
        return 'environment'
    if lower.startswith(('tenant-','tenant_','mail-attachments-')):
        return 'business'
    return SUMMARY_NAMES.get(lower)


@lru_cache(maxsize=4096)
def summary_parent(folder):
    return any(summary_group(part) for part in folder.split('/') if part)


def visible_file(path):
    """Applies to retained observations from earlier builds too. No rewrite of the old evidence."""
    return not summary_parent(os.fspath(path).rpartition('/')[0])


def safe_name(name):
    return (bool(name) and len(name)<=255 and name.isprintable() and not PRIVATE.search(name)
            and name not in HIDDEN and name not in ('.','..'))


def safe_directory(name):
    """A feature name like auth-refresh is not a credential. Still suppress private subtrees."""
    return (bool(name) and len(name)<=255 and name.isprintable() and name not in HIDDEN
            and name not in ('.','..') and name.lower() not in {'token','auth','private','credentials','keys',
                 'secrets','secret','cookies','certs','vault','password','env'} and
            not name.startswith(('.env.','.ssh.','.secret','.token')))


def file_type(name, dedicated=False):
    """Do not expose general config documents or arbitrary source filenames as temporary files."""
    if not safe_name(name) or name.startswith('.home-task') or name.startswith('.xdocker-'):
        return None
    ext = os.path.splitext(name)[1].lower()
    for kind, extensions in KINDS.items():
        if ext in extensions and (dedicated or kind in {'scratch','partial'} or TEMP_OUTPUT.search(name)):
            return kind
    return None


ARCHIVE_LEVELS = {'migrations','archive-project','archive-run','recovery'}
RECOVERY_DIRS = {'rollback','backups','backup','restore','recovery','archives','files','database','databases'}


def boundary_type(name,modes):
    """A migration boundary exposes only incomplete archive names, never the rest of its contents."""
    if modes & ARCHIVE_LEVELS:
        return 'partial' if file_type(name)=='partial' else None
    return file_type(name,bool(modes & {'build','scratch','artifact','output'}))


def candidate(name, mode):
    """Return a directory kind or None for a child of a *known* root."""
    if not safe_directory(name):
        return None
    if mode == 'build':
        if name in EXCLUDE:
            return None
        return 'artifact' if name.startswith(('artifacts-', 'release.')) else 'job'
    if name.lower() in AVOID or name.startswith('home-build-'):
        return None
    if mode in ('tree','release','artifact','scratch'):
        return {'scratch':'job'}.get(mode, mode)
    if mode == 'sandbox':
        if name in ('home','prod','production','dev','stage','test','runtime') or name.endswith('-home'):
            return None
        return 'copy'
    if name in ('tmp','temp') or mode=='project' and name in GROUPS-{'releases'}:
        return 'artifact'
    if name in GROUPS or name == 'worktrees':
        return None
    if mode in ('workspace','sibling','project'):
        if name.startswith('.') and (SPECIAL.search(name) or
                (mode != 'project' and '-' in name and re.match(r'^\.[A-Za-z0-9]',name))):
            return 'copy'
        if mode!='project' and (re.match(r'^(?:job\.|artifacts-|tmp[-.]|test[-.]|build[-.])',name)
                or SPECIAL.search(name) and (SLOT.search(name) or re.search(r'20\d{6}',name))):
            return 'copy'
    if mode in ('environment','runtime') and (SPECIAL.search(name) or SLOT.search(name)):
        return 'artifact'
    return None


def configured(state, data):
    """Optional exact, node-private discovery roots. No user-supplied path on any HTTP route."""
    from host_metrics import read_json
    try:
        cfg = read_json(state/'temporary-scopes.json', 32768)
    except FileNotFoundError:
        return {}
    if not isinstance(cfg,dict) or set(cfg)!={'roots'} or not isinstance(cfg['roots'],list) or len(cfg['roots'])>32:
        raise ValueError('盘点目录配置无效')
    from workstation_paths import layout
    env = layout(data)
    result = {}
    for item in cfg['roots']:
        if (not isinstance(item,dict) or set(item)!={'path','kind'} or not isinstance(item['path'],str)
                or item['kind'] not in ('scratch','artifact','tree')):
            raise ValueError('盘点目录配置无效')
        p = Path(item['path'])
        if env.scope(p) not in ('workspace','runtime') or not p.is_absolute() or str(p)!=item['path']:
            raise ValueError('超出盘点范围')
        parts = env.relative(p).parts
        if (not 3 <= len(parts) <= 10 or parts[0] not in ('workspace','runtime') or
                any(not safe_name(s) or s.lower() in AVOID or s.startswith('home-build-')
                    for s in parts[1:]) or p in result):
            raise ValueError('仅支持项目下专用的临时工作区')
        result[p] = item['kind']
    return result
