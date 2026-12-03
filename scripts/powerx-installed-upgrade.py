#!/usr/bin/env python3
"""Offline migration and rollback for one installed PowerX Compose project on its Docker host."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlsplit

import yaml

WRITERS = ("gateway", "web-admin", "backend")
STORES = ("postgres", "redis")
PAIR = ("backend", "web-admin")
REVISION = "org.opencontainers.image.revision"
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"[0-9a-f]{64}")
DOCKER = ("docker", "--host", "unix:///var/run/docker.sock")
MOUNTS = {
    "postgres": ("postgres", "/var/lib/postgresql/data"),
    "redis": ("redis", "/data"),
    "config": ("backend", "/etc/powerx"),
    "runtime": ("backend", "/data"),
    "system-snapshots": ("backend", "/app/storage/system-snapshots"),
}
OVERLAY = ("archives", "restore-copies", "recovery-bootstrap")


class Blocked(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise Blocked(message)


def run(command, *, input_file=None, output_file=None, timeout=900):
    result = subprocess.run(
        command,
        stdin=input_file or subprocess.DEVNULL,
        stdout=output_file or subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
    )
    require(result.returncode == 0, "Command failed: " + " ".join(command[:3]))
    return result.stdout


def docker(*args, **kwargs):
    return run([*DOCKER, *args], **kwargs)


def inspect(kind, *identifiers):
    value = json.loads(docker(kind, "inspect", *identifiers, timeout=25))
    require(len(value) == len(identifiers), "Docker inspect returned an unexpected result")
    return value


def sha256(path):
    checksum = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def atomic_write(path, value):
    temp = path.with_name("." + path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)
    sync_dir(path.parent)


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def canonical(path, directory=False):
    raw = Path(path)
    require(
        raw.is_absolute() and raw.resolve() == raw and (raw.is_dir() if directory else raw.is_file()),
        "Expected a canonical local directory or file: " + str(raw),
    )
    return raw


def local_database(config):
    db = config["database"]
    dsn = db.get("dsn") or ""
    if dsn:
        require(dsn.startswith(("postgres://", "postgresql://")), "Unsupported PostgreSQL DSN")
        parsed = urlsplit(dsn)
        require(
            parsed.hostname == "postgres"
            and parsed.port in (None, 5432)
            and parsed.path == "/powerx"
            and parse_qs(parsed.query, keep_blank_values=True) in ({}, {"sslmode": ["disable"]}),
            "DSN must use the private postgres/powerx binding",
        )
    else:
        require(
            db.get("host") == "postgres"
            and db.get("database") == "powerx"
            and int(db.get("port", 5432)) == 5432,
            "PostgreSQL must use the private postgres/powerx binding",
        )
    require(not db.get("replicas"), "External PostgreSQL replicas need a separate recovery procedure")
    require(
        config["install"]["status"] == "installed" and config["storage"]["default_driver"] == "local",
        "This procedure covers installed instances with local file storage",
    )
    vector = config.get("knowledge_space", {}).get("vector_store", {})
    require(
        vector.get("driver", "pgvector") in ("pgvector", "disabled")
        and not vector.get("pgvector", {}).get("dsn"),
        "External vector storage needs a separate recovery procedure",
    )


def discover(instance):
    ids = docker("ps", "-aq", "--filter", "label=com.docker.compose.project=" + instance).decode().split()
    require(len(ids) == len(WRITERS + STORES), "Expected exactly the five installed PowerX services")
    containers = inspect("container", *ids)
    roles = {c["Config"]["Labels"]["com.docker.compose.service"]: c for c in containers}
    require(set(roles) == set(WRITERS + STORES), "Unexpected Compose services")
    require(
        all(c["Config"]["Labels"].get("com.docker.compose.project") == instance for c in containers),
        "Container project changed during check",
    )
    networks = set(roles["postgres"]["NetworkSettings"]["Networks"]) & set(
        roles["redis"]["NetworkSettings"]["Networks"]
    )
    require(len(networks) == 1, "Could not identify a unique data network")
    network = networks.pop()
    link = inspect("network", network)[0]
    require(
        link["Internal"] is True
        and link["Driver"] == "bridge"
        and network in roles["backend"]["NetworkSettings"]["Networks"],
        "Storage must be on the project's internal bridge",
    )
    paths = {}
    for key, (service, dest) in MOUNTS.items():
        mount = next((m for m in roles[service]["Mounts"] if m["Destination"] == dest), None)
        require(mount and mount["Type"] == "bind", "Expected a bind mount at " + dest)
        paths[key] = canonical(mount["Source"], directory=True)
    require(
        len(set(paths.values())) == len(paths)
        and not any(a in b.parents for a in paths.values() for b in paths.values()),
        "Backup mount paths overlap",
    )
    for service in STORES:
        require(
            not roles[service]["HostConfig"].get("PortBindings")
            and set(roles[service]["NetworkSettings"]["Networks"]) == {network},
            "Storage service has an external listener",
        )
    require(
        not any(
            k.startswith(("CORE_X_DB_", "DATABASE_URL=", "POWERX_DB_"))
            for k in roles["backend"]["Config"].get("Env", [])
        ),
        "Unreviewed database environment overrides",
    )
    config = yaml.safe_load(canonical(paths["config"] / "config.yaml").read_text())
    local_database(config)
    return roles, network, paths


def image_pair(ids):
    require(
        all(re.fullmatch("sha256:[0-9a-f]{64}", value) for value in ids.values()), "Use full local image IDs"
    )
    images = inspect("image", *(ids[role] for role in PAIR))
    revisions = set()
    for role, image in zip(PAIR, images):
        require(
            image["Id"] == ids[role] and image["Os"] == "linux" and image["Architecture"] == "amd64",
            "Image identity or platform mismatch",
        )
        revisions.add((image["Config"].get("Labels") or {}).get(REVISION, ""))
    require(len(revisions) == 1 and SHA.fullmatch(next(iter(revisions))), "Images must share a full source SHA")
    return {"images": ids, "sha": revisions.pop()}


def bindings(roles):
    return {
        role: {
            "id": c["Id"],
            "image": c["Image"],
            **({"started": c["State"]["StartedAt"]} if role in WRITERS else {}),
        }
        for role, c in roles.items()
    }


def offline(roles, network, *, stores_stopped=False):
    require(
        all(not roles[role]["State"]["Running"] and not roles[role]["State"]["Restarting"] for role in WRITERS),
        "Gateway, web-admin and backend must be stopped",
    )
    active = set(inspect("network", network)[0].get("Containers") or {})
    allowed = set() if stores_stopped else {roles[role]["Id"] for role in STORES}
    require(active <= allowed, "Unexpected application connection on the isolated data network")


def stores_up(roles):
    for role in STORES:
        if not roles[role]["State"]["Running"]:
            docker("start", roles[role]["Id"], timeout=45)
    for _ in range(45):
        states = [c["State"] for c in inspect("container", *(roles[role]["Id"] for role in STORES))]
        if all(s["Running"] and s.get("Health", {}).get("Status", "healthy") == "healthy" for s in states):
            return
        time.sleep(1)
    raise Blocked("PostgreSQL or Redis did not become healthy")


def core(action, args, roles, network, paths, source, target, expected=None):
    name = args.instance + "-xdocker-" + action
    cmd = [
        *DOCKER,
        "run",
        "--rm",
        "--pull=never",
        "--name",
        name,
        "--network",
        network,
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=64m",
        "-e",
        "POWERX_UPGRADE_MODE=1",
        "--entrypoint",
        "/app/database",
    ]
    for role, dest in (("config", "/etc/powerx"), ("runtime", "/data")):
        cmd += ["--mount", f"type=bind,src={paths[role]},dst={dest},readonly"]
    cmd += [
        target["images"]["backend"],
        "migrate",
        "--action=" + action,
        "--format=json",
        "--config=/etc/powerx/config.yaml",
        "--data-dir=/data",
        "--source-sha=" + source["sha"],
        "--target-release=sha-" + target["sha"],
    ]
    if expected:
        cmd += ["--confirm-offline", "--expected-plan=" + expected]
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=900 if expected else 90)
    require(len(result.stdout) <= 262144, "Core returned an oversized migration response")
    receipt = json.loads(result.stdout)
    # Keep the structured result and operational codes. Raw stderr can contain private configuration.
    require(
        isinstance(receipt, dict)
        and receipt.get("operation") == action
        and receipt.get("schema_version") == "powerx.migration-result/v1",
        "Unknown Core migration response",
    )
    return result.returncode, receipt


def valid_result(result, action, source, target):
    code, value = result
    statuses = {"plan": ("ready", "up_to_date"), "apply": ("succeeded",)}
    require(
        code == 0
        and value["status"] in statuses[action]
        and value["source_sha"] == source["sha"]
        and value["target_release"] == "sha-" + target["sha"]
        and value["database"] == "powerx"
        and value["schema"] == "public"
        and value.get("rollback") == "restore_required"
        and DIGEST.fullmatch(value["plan_hash"])
        and DIGEST.fullmatch(value["migration_version"])
        and all(value.get(k) is False for k in ("requires_restore", "partial"))
        and all(value.get(k) == [] for k in ("blockers", "failed", "configuration_changes", "incomplete_runs")),
        "Core blocked or failed the migration. Read the saved receipt.",
    )
    if action == "apply":
        require(
            value["current_release"] == value["target_release"]
            and value["current_migration_version"] == value["migration_version"]
            and value["pending"] == []
            and bool(value["run_uuid"]),
            "Core did not confirm full application",
        )


def archive(stage, name, path):
    with (stage / (name + ".tar")).open("wb") as out:
        run(["tar", "--numeric-owner", "--acls", "--xattrs", "-C", str(path), "-cf", "-", "."], output_file=out)
        os.fsync(out.fileno())


def capture_overlay(container, stage):
    # Copy via the stopped source container. These data may live outside /data on older images.
    for directory in OVERLAY:
        archive_path = stage / ("overlay-" + directory + ".tar")
        with archive_path.open("wb") as out:
            completed = subprocess.run(
                [*DOCKER, "cp", "-a", f"{container}:/app/storage/{directory}", "-"],
                stdout=out,
                stderr=subprocess.PIPE,
                timeout=120,
            )
            os.fsync(out.fileno())
        if completed.returncode:
            require(b"Could not find the file" in completed.stderr, "Unable to back up backend storage")
            archive_path.unlink()


def stop_stores(roles, network):
    for role in STORES:
        if roles[role]["State"]["Running"]:
            docker("stop", "--time", "60", roles[role]["Id"], timeout=75)
    stopped = inspect_roles(roles)
    offline(stopped, network, stores_stopped=True)
    require(
        all(not stopped[r]["State"]["Running"] and stopped[r]["State"]["ExitCode"] == 0 for r in STORES),
        "PostgreSQL and Redis must exit cleanly",
    )
    return stopped


def make_backup(state, roles, paths, source, network):
    stopped = stop_stores(roles, network)
    baseline = {role: c["State"]["StartedAt"] for role, c in stopped.items()}
    stage = Path(tempfile.mkdtemp(prefix=".backup-", dir=state))
    for key, path in paths.items():
        archive(stage, key, path)
    capture_overlay(roles["backend"]["Id"], stage)
    labels = roles["backend"]["Config"]["Labels"]
    workdir = canonical(labels["com.docker.compose.project.working_dir"], directory=True)
    definition = canonical(labels["com.docker.compose.project.config_files"])
    deployment = {
        "compose": definition,
        ".env": canonical(workdir / ".env"),
        "instance.json": canonical(workdir / "instance.json"),
        "gateway.conf": canonical(workdir / "gateway.conf"),
    }
    ca = next((m for m in roles["backend"]["Mounts"] if m["Destination"] == "/etc/powerx-market-ca.pem"), None)
    if ca:
        require(ca["Type"] == "bind" and not ca["RW"], "Marketplace CA is not read-only")
        deployment["marketplace-ca.pem"] = canonical(ca["Source"])
    (stage / "deployment").mkdir(mode=0o700)
    for name, file in deployment.items():
        shutil.copy2(file, stage / "deployment" / name)
        with (stage / "deployment" / name).open("rb") as stream:
            os.fsync(stream.fileno())
    sync_dir(stage / "deployment")
    with (stage / "source-images.tar").open("wb") as out:
        docker("image", "save", *source["images"].values(), output_file=out)
        os.fsync(out.fileno())
    files = {str(p.relative_to(stage)): sha256(p) for p in sorted(stage.rglob("*")) if p.is_file()}
    atomic_write(
        stage / "backup.json",
        {"sha256": files, "source": source, "paths": {k: str(p) for k, p in paths.items()}},
    )
    require(not (state / "backup").exists(), "Backup already published")
    after = inspect_roles(roles)
    offline(after, network, stores_stopped=True)
    require(
        all(
            not c["State"]["Running"] and c["State"]["StartedAt"] == baseline[role] for role, c in after.items()
        ),
        "A service restarted during backup",
    )
    stage.rename(state / "backup")
    sync_dir(state)


def verify_backup(state, progress, source, paths):
    base = state / "backup"
    manifest = base / "backup.json"
    require(sha256(manifest) == progress["backup_sha256"], "Backup manifest changed")
    receipt = json.loads(manifest.read_text())
    require(
        receipt["source"] == source and receipt["paths"] == {k: str(p) for k, p in paths.items()},
        "Backup belongs to a different source or mount set",
    )
    expected = set(receipt["sha256"])
    require({key + ".tar" for key in paths} | {"source-images.tar"} <= expected, "Incomplete backup")
    for name, digest in receipt["sha256"].items():
        relative = Path(name)
        require(not relative.is_absolute() and ".." not in relative.parts, "Invalid path in backup manifest")
        require(sha256(canonical(base / relative)) == digest, "Backup checksum mismatch: " + name)
    return base


def restore_backup(base, paths, roles, state):
    staged = {}
    for key, path in paths.items():
        temp = Path(tempfile.mkdtemp(prefix=".xdocker-restore-", dir=path.parent))
        run(
            ["tar", "--numeric-owner", "--acls", "--xattrs", "-xf", str(base / (key + ".tar")), "-C", str(temp)]
        )
        staged[key] = temp
    displaced = {key: path.parent / (path.name + ".pre-restore-" + state.name) for key, path in paths.items()}
    require(not any(p.exists() for p in displaced.values()), "A previous restore needs review")
    moved = []
    try:
        for key, path in paths.items():
            path.rename(displaced[key])
            try:
                staged[key].rename(path)
            except OSError:
                displaced[key].rename(path)
                raise
            moved.append(key)
            sync_dir(path.parent)
        for directory in OVERLAY:
            data = base / ("overlay-" + directory + ".tar")
            if data.is_file():
                with data.open("rb") as stream:
                    docker("cp", "-a", "-", roles["backend"]["Id"] + ":/app/storage", input_file=stream)
    except (OSError, Blocked, subprocess.TimeoutExpired):
        for key in reversed(moved):
            paths[key].rename(staged[key])
            displaced[key].rename(paths[key])
        raise
    return {key: str(path) for key, path in displaced.items()}


def inspect_roles(roles):
    return dict(zip(roles, inspect("container", *(c["Id"] for c in roles.values()))))


def perform(args, state):
    roles, network, paths = discover(args.instance)
    if args.action == "inventory":
        return {
            "source": image_pair({role: roles[role]["Image"] for role in PAIR}),
            "paths": {key: str(path) for key, path in paths.items()},
        }
    ledger = state / "state.json"
    progress = json.loads(ledger.read_text()) if ledger.exists() else {}
    source = image_pair({role: roles[role]["Image"] for role in PAIR})
    if args.action == "status":
        code, result = core("status", args, roles, network, paths, source, source)
        atomic_write(state / "status.json", {"exit_code": code, "result": result})
        require(code == 0, "Core status failed. Read status.json.")
        return result
    require(args.confirm == args.instance, "Repeat the exact instance name with --confirm")
    same = {"instance": args.instance, "bindings": bindings(roles), "source": source}
    if args.action == "freeze":
        require(not progress or progress == {**same, "phase": "freezing"}, "Use a fresh state directory")
        atomic_write(ledger, {**same, "phase": "freezing"})
        for role in WRITERS:
            if roles[role]["State"]["Running"]:
                docker("stop", "--time", "45", roles[role]["Id"], timeout=60)
        offline(inspect_roles(roles), network)
        atomic_write(ledger, {**same, "phase": "frozen"})
        return {"phase": "frozen", "source": source}
    require(
        all(progress.get(key) == value for key, value in same.items()),
        "Source images, containers or writer start times changed",
    )
    offline(roles, network)
    phase = progress["phase"]
    if args.action == "backup":
        require(phase == "frozen", "Freeze the writers before making a backup")
        make_backup(state, roles, paths, source, network)
        progress.update(phase="backed-up", backup_sha256=sha256(state / "backup" / "backup.json"))
    elif args.action == "restore":
        require(
            phase in ("planned", "apply-started", "applied", "recovery-required"), "No migration to restore"
        )
        backup = verify_backup(state, progress, source, paths)
        stop_stores(roles, network)
        atomic_write(ledger, {**progress, "phase": "recovery-required"})
        progress.update(phase="restored", displaced=restore_backup(backup, paths, roles, state))
        atomic_write(ledger, progress)
        stores_up(inspect_roles(roles))
    else:
        require(
            phase in (("backed-up", "planned") if args.action == "plan" else ("planned",)),
            "The previous maintenance step has not completed",
        )
        verify_backup(state, progress, source, paths)
        target = image_pair({"backend": args.backend, "web-admin": args.web})
        require(target["sha"] == args.target_sha, "Target SHA does not match the image pair")
        require(target != source, "Select a different Core image pair")
        stores_up(roles)
        offline(inspect_roles(roles), network)
        expected = None
        if args.action == "apply":
            expected = args.expected_plan
            require(
                target == progress["target"] and expected == progress["plan_hash"],
                "Final plan or target changed",
            )
            plan = core("plan", args, roles, network, paths, source, target)
            valid_result(plan, "plan", source, target)
            require(plan[1]["plan_hash"] == expected, "Core plan changed. Keep maintenance active and review.")
            progress["phase"] = "apply-started"
            atomic_write(ledger, progress)
        try:
            result = core(args.action, args, roles, network, paths, source, target, expected)
            atomic_write(state / (args.action + ".json"), {"exit_code": result[0], "result": result[1]})
            valid_result(result, args.action, source, target)
            if expected:
                require(result[1]["plan_hash"] == expected, "Applied plan does not match the final plan")
        except (OSError, KeyError, TypeError, ValueError, Blocked, subprocess.TimeoutExpired):
            if expected:
                progress["phase"] = "recovery-required"
                atomic_write(ledger, progress)
            raise
        progress.update(
            phase="applied" if expected else "planned", target=target, plan_hash=result[1]["plan_hash"]
        )
    atomic_write(ledger, progress)
    return progress


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument(
        "action", choices=("inventory", "status", "freeze", "backup", "plan", "apply", "restore")
    )
    parser.add_argument("--confirm")
    parser.add_argument("--backend")
    parser.add_argument("--web")
    parser.add_argument("--target-sha")
    parser.add_argument("--expected-plan")
    args = parser.parse_args()
    try:
        os.umask(0o077)
        require(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", args.instance), "Invalid project name")
        require(
            args.state.is_absolute()
            and args.state.resolve() == args.state
            and re.fullmatch(r"[A-Za-z0-9_.-]+", args.state.name),
            "Use a canonical private state directory",
        )
        require(os.geteuid() == 0, "Run on the Docker host as root to preserve file ownership")
        args.state.mkdir(mode=0o700, exist_ok=True)
        require(
            not args.state.stat().st_mode & 0o077 and args.state.stat().st_uid == os.geteuid(),
            "State directory must be private and owned by the operator",
        )

        lock_path = Path("/run/lock") / ("xdocker-powerx-" + args.instance + ".lock")
        with os.fdopen(os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = perform(args, args.state)
        print(json.dumps(result, ensure_ascii=False))
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        Blocked,
        subprocess.TimeoutExpired,
        yaml.YAMLError,
    ) as error:
        message = str(error) if isinstance(error, Blocked) else "Upgrade evidence or local operation failed"
        print(json.dumps({"error": message, "state_dir": str(args.state)}, ensure_ascii=False), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
