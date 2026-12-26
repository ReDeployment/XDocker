"""Bounded, metadata-only checks for development areas omitted by the cleanup inventory.

No paths from this module are fed to the resource ledger, file tracker or removal logic.
"""
from collections import Counter
from datetime import datetime
import os
from pathlib import Path
import re
import stat

from host_metrics import read_json
from temporary_scan import directory, extra_mount, fingerprint
from temporary_scope import AVOID, safe_name, safe_directory, summary_group

MAX_PROBES = 20000
MAX_EXTRA = 3000


def archive_name(name):
    if not re.fullmatch(r'[0-9]{8}-[0-9]{6}-.+', name):
        return False
    try:
        datetime.strptime(name[:15], '%Y%m%d-%H%M%S')
        return True
    except ValueError:
        return False


def source_hints(state, source, main, copies, owners):
    """Compare existing non-private path sets, never contents, branches, remotes or credentials."""
    if not source.get('catalog') or not copies or not main:
        return {}
    saved = read_json(state.parent/'source-protection/catalog.json', 96*1024*1024)
    if saved.get('id') != source['catalog']:
        raise ValueError('源码索引正在更新')

    def names(path):
        return {name for name, _, kind in saved['items'].get(str(path), [])
                if kind in ('code','sql') and '/' in name}

    # Only suggest a *single* strongly matching source tree. Include unregistered and
    # ambiguous repositories as competing evidence, not just the easy matches.
    references = {p:names(p) for p in main}
    result = {}
    for path in copies:
        sample = names(path)
        if len(sample) < 20:
            continue
        scores = sorted(((len(files & sample), p) for p, files in references.items()), reverse=True)
        count, repo = scores[0]
        if count*5 < len(sample)*4 or (len(scores)>1 and scores[1][0]*5 >= count*4):
            continue
        owner = owners(repo)
        if owner:
            result[path] = dict(project=owner, via='catalog', matches=count, compared=len(sample))
    return result


def safe_component(name):
    return (safe_name(name) and safe_directory(name) and name.lower() not in AVOID
            and not summary_group(name) and len(os.fsencode(name)) <= 255)


def project_component(name):
    # A registered repository may itself sit under a docs or examples folder.
    # Never generalize that exception to discovery of unknown siblings.
    return safe_component(name) or (safe_name(name) and summary_group(name) == 'source')


class Metadata:
    """Inspect only predefined positions. Do not traverse other disks or symlinks."""
    def __init__(self, scanner, scopes, checks, warnings):
        from workstation_paths import layout
        self.data, self.mounts = scanner.data, scanner.mounts
        env = layout(scanner.data)
        self.migrations = env.migrations
        self.scopes, self.checks = scopes, checks
        self.warnings = warnings
        self.probes = 0
        self.counts = Counter()
        self.known = {Path(r['path']) for r in scanner.rows}
        self.by_path = scanner.projects
        self.projects = {Path(k) for k, v in scanner.projects.items() if v.get('category')=='project'
                         and Path(k).is_relative_to(env.workspace) and '..' not in Path(k).parts
                         and Path(k) not in (env.workspace,env.workspace/'X')
                         and all(project_component(name) for name in env.relative(Path(k)).parts)}
        self.workspace = env.workspace
        self.runtime = env.runtime
        self.build = env.build
        self.extras = {}

    def allowed(self, path):
        self.probes += 1
        if self.probes > MAX_PROBES or len(self.extras) >= MAX_EXTRA:
            self.warnings.add('补充目录核对已达上限，部分目录待核实')
            return False
        if extra_mount(self.data, path, self.mounts):
            self.warnings.add('补充核对已跳过额外挂载')
            return False
        return True

    def children(self, path):
        if not self.allowed(path):
            return
        try:
            with directory(path) as fd, os.scandir(fd) as entries:
                for f in entries:
                    self.probes += 1
                    if self.probes > MAX_PROBES:
                        self.warnings.add('补充目录核对已达上限，部分目录待核实')
                        return
                    if f.is_dir(follow_symlinks=False) and safe_component(f.name):
                        yield path/f.name
        except FileNotFoundError:
            return
        except (ValueError, OSError):
            self.warnings.add('部分补充目录无法核对，已保留原状')

    def observe(self, path, scope, rule, *, go_cache=False):
        if (path in self.known or path in self.extras or not self.allowed(path)
                or any(a in self.known for a in path.parents)):
            return
        try:
            with directory(path) as fd:
                if go_cache:
                    # Never walk the 256 shards or read their contents.
                    marker = os.stat('trim.txt', dir_fd=fd, follow_symlinks=False)
                    shard = os.stat('00', dir_fd=fd, follow_symlinks=False)
                    if not stat.S_ISREG(marker.st_mode) or not stat.S_ISDIR(shard.st_mode):
                        return
                identity = fingerprint(os.fstat(fd))
        except FileNotFoundError:
            return
        except (ValueError, OSError):
            self.warnings.add('部分补充目录无法核对，已保留原状')
            return
        self.extras[path] = (scope, rule, identity)

    def sources(self):
        # Only known project roots and a fixed set of direct output positions.
        self.observe(self.workspace/'.migrations', 'workspace', 'legacy')
        for project in sorted(self.projects):
            self.observe(project, 'workspace', 'source')
            if 'outputs' in self.checks:
                for part in ('reports', 'build/test-results', 'backend/reports', 'web-admin/reports'):
                    self.observe(project/part, 'workspace', 'output')
            if 'caches' in self.checks:
                for part in ('.cache/go-build', '.gocache', 'backend/.cache/go-build', 'backend/.gocache'):
                    self.observe(project/part, 'workspace', 'cache', go_cache=True)
        if 'caches' in self.checks:
            for path in self.children(self.workspace/'.cache'):
                if path.name.endswith('go-build'):
                    self.observe(path, 'workspace', 'cache', go_cache=True)
        if 'unknown' not in self.checks:
            return
        # Unrecognized siblings are only names to verify. Never inspect arbitrary project internals.
        ancestors = {a for p in self.projects | self.known for a in p.parents}
        parents = {self.workspace, self.workspace/'X', *(p.parent for p in self.projects)}
        for parent in sorted(parents):
            if (parent in self.projects or not parent.is_relative_to(self.workspace)
                    or any(summary_group(n) for n in parent.relative_to(self.workspace).parts)):
                continue
            for p in self.children(parent):
                if (p in ancestors or p in self.projects or p.name in ('X','worktrees')
                        or p.name.endswith('Workspace') or p.name.startswith('.xdocker-')):
                    continue
                self.observe(p, 'workspace', 'unknown')

    def archives(self):
        # Count compliant archives without retaining a list of their names.
        for project in self.children(self.migrations):
            for path in self.children(project):
                if archive_name(path.name):
                    if self.allowed(path):
                        self.counts['archivesOK'] += 1
                else:
                    self.observe(path, 'migrations', 'archive')

    def collect(self):
        if 'workspace' in self.scopes:
            self.sources()
        if 'migrations' in self.scopes:
            self.archives()
        return self.extras


def candidate_owners(state, source, metadata, rows, index, projects):
    """Return display suggestions only. A containing project's own confirmed identity wins."""
    def owner(path):
        keys = index['directories'].get(str(path), [])
        return keys[0] if len(keys) == 1 and keys[0] in projects else None

    main = metadata.projects
    common = {str(p/'.git'):p for p in main}
    copies, hints = [], {}
    for row in rows:
        path = Path(row['path'])
        # The source report has already validated worktree pointers. Never run git in a candidate.
        info = metadata.by_path.get(str(path), {})
        repo = common.get(info.get('common'))
        if repo and info.get('gitdir') != info.get('common') and owner(repo):
            hints[path] = dict(project=owner(repo), via='git')
        elif info.get('category') == 'copy' and info.get('common') == str(path/'.git'):
            copies.append(path)
    try:
        hints.update(source_hints(state, source, main, copies, owner))
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        metadata.warnings.add('部分源码副本未能与源码清单比对')
    inherited = {}
    for path, evidence in hints.items():
        for parent in path.parents:
            if parent in metadata.known:
                inherited.setdefault(parent, {})[evidence['project']] = evidence
    for parent, matches in inherited.items():
        if len(matches)==1 and parent not in hints:
            hints[parent] = dict(next(iter(matches.values())), child=True)
    return hints
