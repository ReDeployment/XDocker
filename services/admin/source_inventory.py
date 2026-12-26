"""Home source inventory. Never fetch, checkout, stage or follow a source symlink."""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess

import source_scope as scope

EXCLUDE = set("""
.git .cache node_modules .pnpm-store .nuxt .output .next .yarn .venv venv site-packages
__pycache__ .pytest_cache .mypy_cache .ruff_cache .turbo .local .runtime .tools .px-plugin
go-cache go-build .gomodcache .go-cache .gocache .gocache-home .go-build .gradle .tox .data .migrations
artifacts .artifacts volumes uploads backups pgdata postgres-data mysql-data .publisher-dependencies
playwright-report test-results .npm .pnpm .vite .tmp tmp logs coverage dist target
ingestion-packages
""".split())
FORMATS = set("go py ts tsx mts js jsx vue mjs cjs sql swift rs sh bash zsh css scss html md yaml yml json toml ini tmpl proto xml mod sum dart java kt rb php graphql gql less sass lock patch diff gradle properties txt gitignore mdx hpp h c cpp ps1".split())
RUNTIME = set("log sqlite sqlite3 db db-wal db-shm dump pgdump bak tgz zip gz zst tar rar out so dylib exe class pyc part pid sock tmp bin".split())
PRIVATE = re.compile(r"(^|/)(\.env($|\.)|\.netrc|\.npmrc|\.pypirc|id_rsa|id_ed25519|\.ssh/|private/|certs?/|config\.|\.git-credentials)|secret|credential|password|\.(key|pem|p12|pfx)$", re.I)
MARKERS = {'go.mod', 'pyproject.toml', 'package.json', 'Cargo.toml', 'composer.json', 'pom.xml', 'pubspec.yaml'}


def excluded(part):
    return part in EXCLUDE or part.startswith(('.venv-', '.output-', '.nuxt-', '.go-cache-', '.gocache-'))


def category(relative, kind):
    p = Path(relative)
    if kind == 'git':
        if relative == 'objects/info/commit-graph' or relative.startswith('objects/info/commit-graphs/'):
            return None
        if p.name.endswith('.lock') or p.name.startswith('tmp_'):
            return None
        if p.name in ('config', 'config.worktree') or 'hooks' in p.parts:
            return 'private'
        return 'source'
    if kind != 'tracked':
        if any(excluded(k) for k in p.parts[:-1]) or p.name == '.DS_Store':
            return None
        if p.suffix.lower()[1:] in RUNTIME or p.name.startswith('court-mate-plugin.'):
            return None
        if 'build' in p.parts[:-1] and p.suffix[1:] not in FORMATS:
            return None
    if PRIVATE.search(relative):
        return 'private'
    if kind == 'ignored':
        return 'private' if p.suffix[1:] in FORMATS or p.name in ('Dockerfile', 'Makefile') else None
    if kind != 'tracked' and ('config' in p.parts or 'local' in p.name) and p.suffix in ('.toml', '.ini', '.yaml', '.yml', '.json'):
        return 'private'
    return 'source'


def git(root, *args, optional=False):
    env = dict(PATH='/usr/bin:/bin', HOME='/nonexistent', GIT_CONFIG_NOSYSTEM='1',
               GIT_CONFIG_GLOBAL='/dev/null', GIT_OPTIONAL_LOCKS='0',
               GIT_NO_LAZY_FETCH='1', GIT_TERMINAL_PROMPT='0', GIT_ALLOW_PROTOCOL='')
    proc = subprocess.run(['git', '-C', str(root), '-c', 'core.hooksPath=/dev/null',
                           '-c', 'core.commitGraph=false', '-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false',
                           '-c', 'core.pager=cat', *args],
                          capture_output=True, env=env, timeout=120)
    if proc.returncode:
        if optional:
            return ''
        raise ValueError('git-' + args[0])
    return os.fsdecode(proc.stdout).rstrip('\n')


def allowed(path, roots):
    return path.is_absolute() and path.resolve() == path and any(path.is_relative_to(root) for root in roots)


def checksum(path):
    before = path.lstat()
    if stat.S_ISLNK(before.st_mode):
        return 'link-' + hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()
    if not stat.S_ISREG(before.st_mode):
        raise ValueError('unexpected-file-type')
    h = hashlib.sha256()
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    after = path.lstat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError('source-changed')
    return h.hexdigest()


def worktree_state(path):
    head = git(path, 'rev-parse', '--verify', 'HEAD', optional=True)
    branch = git(path, 'symbolic-ref', '--short', '-q', 'HEAD', optional=True)
    origin = git(path, 'config', '--get', 'remote.origin.url', optional=True)
    status = git(path, 'status', '--porcelain=v1', '-z', '--no-renames', '--untracked-files=all',
                 '--ignore-submodules=all').split('\0')
    flags = [row[:2] for row in status if row]
    upstream = git(path, 'rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{u}', optional=True)
    ahead = int(git(path, 'rev-list', '--count', 'HEAD', '--not', '--remotes')) if head else None
    # ahead protects commits absent from *all* remote refs. Upstream divergence is different.
    comparison = git(path, 'rev-list', '--left-right', '--count', 'HEAD...@{u}',
                     optional=True).split() if head and upstream else []
    divergence = {}
    if len(comparison) == 2 and all(n.isdecimal() for n in comparison):
        divergence = dict(upstreamAhead=int(comparison[0]), upstreamBehind=int(comparison[1]))
    return dict(dir=str(path), head=head, branch=branch or '(detached)', remote=bool(origin),
                staged=sum(flag[0] not in ' ?' for flag in flags),
                modified=sum(flag[1] not in ' ?' for flag in flags), new=flags.count('??'),
                changed=len(flags), upstream=upstream, ahead=ahead, **divergence)


def discover(roots, explicit, missing):
    """Discover local projects, including linked working copies outside the scan roots."""
    found = set()
    for base in roots:
        if not allowed(base, roots) or not base.is_dir():
            raise ValueError('source-root-unavailable')
        for folder, dirs, names in os.walk(base, onerror=lambda e: missing.add(e.filename)):
            path = Path(folder)
            has_git = '.git' in dirs or '.git' in names
            if has_git or (MARKERS.intersection(names) and not any(p in found for p in path.parents)):
                found.add(path)
            dirs[:] = [d for d in dirs if not excluded(d) and d not in
                       ('data', 'vendor', 'build', 'db', 'database', 'storage', 'local-development', 'artifacts',
                        'CRMData', 'EcommerceData', 'MarketplaceData') and
                       not d.startswith(('.powerx-', '.court-mate-', '.dataset-build.'))]
    for p in explicit:
        if p.is_dir() and allowed(p, [*roots, *explicit]):
            found.add(p)
        else:
            missing.add(str(p))
    return found


def collect(config):
    roots = [Path(s) for s in config['roots']]
    explicit = [Path(s) for s in config['include']]
    # Runtime entries may share a directory with uploads, keys and binaries.
    # Only the administrator's explicit allowlist applies to these paths.
    selected = {Path(p): rules for p, rules in config.get('selected', {}).items()}
    boundary = roots + explicit
    missing, files, rows, common = set(), {}, [], {}
    projects = discover(roots, explicit, missing)
    project_rules = scope.checked(config['_scope']) if '_scope' in config else None
    # Collect candidate names for the UI. The consistency recheck only needs
    # included files. Never relax checks for a Git checkout or an explicit opt-in.
    def skip_copy(p):
        return (project_rules is not None and scope.generated_copy(p) and not os.path.lexists(p/'.git')
                and scope.effective_policy(dict(dir=str(p)), project_rules)['mode'] in scope.OFF)

    for base, rules in selected.items():
        if not allowed(base, [base]) or not base.is_dir():
            missing.add(str(base))
            continue
        if base in projects or any(base.is_relative_to(p) for p in boundary):
            raise ValueError('overlapping-selection')
        paths = set()
        if rules.get('code'):
            for folder, dirs, names in os.walk(base, onerror=lambda e: missing.add(e.filename)):
                dirs[:] = [d for d in dirs if not excluded(d) and d not in
                           {'user', 'input', 'output', 'models', 'temp', 'storage', 'data', 'vendor'}
                           and not (Path(folder)/d).is_symlink()]
                for name in names:
                    p = Path(folder)/name
                    if p.suffix[1:].lower() in FORMATS and not p.is_symlink():
                        paths.add(str(p.relative_to(base)))
        private = set(rules.get('private', []))
        paths.update(private)
        paths.update(rules.get('files', []))
        count = 0
        for name in sorted(paths):
            p = base/name
            if (Path(name).is_absolute() or '..' in Path(name).parts or p.resolve() != p
                    or '.git' in Path(name).parts):
                raise ValueError('unsafe-selection')
            if not p.is_file():
                missing.add(str(p))
                continue
            group = 'private' if name in private else category(name, 'files')
            if group is None:
                raise ValueError('invalid-selection')
            files[p] = (group, 'files')
            count += 1
        if count:
            rows.append(dict(dir=str(base), remote=False, branch='指定文件', head='',
                             changed=None, ahead=None, selected=count,
                             incomplete=any(Path(m).is_relative_to(base) for m in missing)))
        else:
            missing.add(str(base))

    def add(base, relative, kind):
        p = base / relative
        group = category(relative, kind)
        if not group or p in files:
            return
        if not p.is_relative_to(base) or '..' in p.parts or p.parent.resolve() != p.parent:
            raise ValueError('unsafe-source')
        try:
            mode = p.lstat().st_mode
        except FileNotFoundError:
            return  # A tracked deletion must remain absent.
        if stat.S_ISREG(mode) or stat.S_ISLNK(mode):
            files[p] = (group, kind)

    def walk(base, kind):
        for here, ds, fs in os.walk(base, onerror=lambda e: missing.add(e.filename)):
            folder = Path(here)
            if kind != 'git':
                ds[:] = [d for d in ds if not excluded(d) and d not in
                         ('vendor', 'build', 'data', 'storage', 'bin', 'releases', 'out', 'output')
                         and folder/d not in projects and not os.path.lexists(folder/d/'.git')]
            for name in [*fs, *(d for d in ds if (folder/d).is_symlink())]:
                add(base, str((folder/name).relative_to(base)), kind)

    todo = set(projects)
    while todo:
        p = todo.pop()
        if not os.path.lexists(p/'.git'):
            if not (config.get('_backup') and '_capture' not in config and skip_copy(p)):
                walk(p, 'files')
            rows.append(dict(dir=str(p), remote=False, branch='文件目录', head='', changed=None, ahead=None))
            continue
        if (p/'.git').is_symlink():
            missing.add(str(p))
            continue
        shared = Path(git(p, 'rev-parse', '--path-format=absolute', '--git-common-dir'))
        local = Path(git(p, 'rev-parse', '--absolute-git-dir'))
        if not all(allowed(x, boundary) for x in [shared, local]) or not local.is_relative_to(shared):
            missing.add(str(p))
            continue
        if shared not in common:
            trees = [Path(s[9:]) for s in git(p, 'worktree', 'list', '--porcelain', '-z').split('\0') if s.startswith('worktree ')]
            for tree in trees:
                if not tree.is_dir() or not allowed(tree, boundary):
                    missing.add(str(tree))
                elif tree not in projects:
                    projects.add(tree)
                    todo.add(tree)
            common[shared] = git(p, 'for-each-ref', '--format=%(refname) %(objectname)')
            walk(shared, 'git')
        row = worktree_state(p)
        row.update(common=str(shared), gitdir=str(local))
        rows.append(row)
        if (p/'.git').is_file():
            add(p, '.git', 'git')
        for kind, opts in [('tracked', ['--cached']), ('added', ['--others', '--exclude-standard'])]:
            for name in git(p, 'ls-files', '-z', *opts).split('\0'):
                if name:
                    add(p, name, kind)
        walk(p, 'ignored')
    for shared in common:
        alt = shared/'objects/info/alternates'
        if alt.exists():
            for line in alt.read_text().splitlines():
                if (shared/'objects'/line).resolve() not in {p/'objects' for p in common}:
                    missing.add(str(alt))
    # A disappearing, opted-out copy must not invalidate an otherwise stable
    # backup in the second inventory pass.
    missing = {name for name in missing if not (scope.generated_copy(name)
               and any(Path(name).is_relative_to(p) and skip_copy(p) for p in projects))}
    if not files or not rows:
        raise ValueError('empty-inventory')
    inventory = dict(results=sorted(rows, key=lambda r:r['dir']), common={str(p):v for p,v in common.items()},
                     missing=sorted(missing))
    return apply_scope(inventory, files, config) if '_scope' in config else (inventory, files)


def apply_scope(inventory, files, config):
    rules = scope.checked(config['_scope'])
    rows = inventory['results']
    roots = {Path(row['dir']): row for row in rows}
    common = {Path(p) for p in inventory['common']}
    candidates = {p: [] for p in roots}
    meta, sizes, kept = {}, {}, {}
    for path, (group, kind) in files.items():
        if kind == 'git':
            owner = next(parent for parent in path.parents if parent in common or parent in roots)
            meta[path] = owner
            count, size = sizes.get(owner, (0, 0))
            sizes[owner] = count + 1, size + path.lstat().st_size
            continue
        owner = next(parent for parent in path.parents if parent in roots)
        name = str(path.relative_to(owner))
        try:
            size = path.lstat().st_size
        except FileNotFoundError:
            row = roots[owner]
            if (not row.get('common') and 'selected' not in row and scope.generated_copy(owner)
                    and scope.effective_policy(row, rules)['mode'] in scope.OFF):
                continue
            raise
        candidates[owner].append((name, size, scope.kind_of(name, group)))

    active, required = set(), set()
    for root, items in candidates.items():
        row = roots[root]
        rule = scope.effective_policy(row, rules)

        def keep(name, size, kind, why):
            if not why:
                p = root/name
                kept[p] = files[p]

        totals = scope.evaluate(items, rule, rules['exclude'], keep)
        row.update(category=scope.classification(row), totals=totals)
        if totals['version']:
            row['scope_version'] = totals['version']
        if row.get('common'):
            shared = Path(row['common'])
            row['gitSize'] = sizes.get(shared, (0, 0))[1]
        if rule['mode'] not in scope.OFF and (totals['count'] or (not items and row.get('common') and rule['mode']=='auto')):
            active.add(root)
            if row.get('common'):
                required.add(shared)

    # An active worktree can depend on the object store of a paused checkout.
    pending = list(required)
    while pending:
        shared = pending.pop()
        alt = shared/'objects/info/alternates'
        if alt.exists():
            for line in alt.read_text().splitlines():
                linked = (shared/'objects'/line).resolve().parent
                if linked in common and linked not in required:
                    required.add(linked)
                    pending.append(linked)
    for path, owner in meta.items():
        if owner in required or owner in active:
            kept[path] = files[path]

    capture = config.pop('_capture', None)
    if capture is not None:
        capture.update(projects=rows, items={str(p): items for p, items in candidates.items()})
    # Persist only the participating projects inside the encrypted snapshot.
    selected = [{k:v for k,v in row.items() if k not in ('totals','gitSize','category')}
                for row in rows if Path(row['dir']) in active]
    inventory.update(results=selected, common={str(p):inventory['common'][str(p)] for p in required})
    return inventory, kept
