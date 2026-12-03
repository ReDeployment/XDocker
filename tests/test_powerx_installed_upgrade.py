import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "powerx-installed-upgrade.py"
spec = importlib.util.spec_from_file_location("powerx_installed_upgrade", SCRIPT)
upgrade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upgrade)


class InstalledUpgradeTests(unittest.TestCase):
    def test_home_dsn_validated_without_rewriting_credentials(self):
        config = {
            "database": {"dsn": "postgres://powerx:private@postgres:5432/powerx?sslmode=disable"},
            "install": {"status": "installed"},
            "storage": {"default_driver": "local"},
        }
        upgrade.local_database(config)
        config["database"]["dsn"] += "&options=-csearch_path%3Dother"
        with self.assertRaises(upgrade.Blocked):
            upgrade.local_database(config)

    def test_freeze_requires_absence_of_other_network_members(self):
        roles = {
            role: {"State": {"Running": role in upgrade.STORES, "Restarting": False}, "Id": role}
            for role in (*upgrade.WRITERS, *upgrade.STORES)
        }
        with patch.object(upgrade, "inspect", return_value=[{"Containers": {"postgres": {}, "redis": {}}}]):
            upgrade.offline(roles, "network")
            roles["backend"]["State"]["Running"] = True
            with self.assertRaises(upgrade.Blocked):
                upgrade.offline(roles, "network")
        roles["backend"]["State"]["Running"] = False
        with patch.object(upgrade, "inspect", return_value=[{"Containers": {"unrelated": {}}}]):
            with self.assertRaises(upgrade.Blocked):
                upgrade.offline(roles, "network")

    def test_backup_checksum_rejects_changed_payload(self):
        with tempfile.TemporaryDirectory() as raw:
            state = Path(raw).resolve()
            backup = state / "backup"
            backup.mkdir()
            paths = {"config": state}
            files = {}
            (backup / "deployment").mkdir()
            for name in ("config.tar", "source-images.tar", "deployment/.env"):
                (backup / name).write_bytes(b"original")
                files[name] = upgrade.sha256(backup / name)
            manifest = backup / "backup.json"
            source = {"images": {}, "sha": "a" * 40}
            upgrade.atomic_write(manifest, {"sha256": files, "source": source, "paths": {"config": str(state)}})
            progress = {"backup_sha256": upgrade.sha256(manifest)}
            self.assertEqual(upgrade.verify_backup(state, progress, source, paths), backup)
            (backup / "deployment/.env").write_bytes(b"changed")
            with self.assertRaises(upgrade.Blocked):
                upgrade.verify_backup(state, progress, source, paths)
