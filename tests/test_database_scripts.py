import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app import create_app


ROOT = Path(__file__).parents[1]
SCRIPTS = ROOT / "scripts"
ADMIN_PASSWORD = "test-admin-password-which-is-long"


class DatabaseScriptsTest(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.database = Path(self.workdir.name) / "runtime.db"
        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE records (value TEXT NOT NULL)")
            connection.execute("INSERT INTO records(value) VALUES ('before-backup')")

    def tearDown(self):
        self.workdir.cleanup()

    def run_script(self, name, *arguments, check=True):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / name), *map(str, arguments)],
            cwd=str(ROOT), text=True, capture_output=True, check=check,
        )

    def backup(self):
        output_dir = Path(self.workdir.name) / "backups"
        result = self.run_script("backup_database.py", "--database", self.database, "--output-dir", output_dir)
        backup = next(output_dir.glob("*.sqlite3"))
        self.assertIn("integrity=ok", result.stdout)
        self.assertTrue(Path(f"{backup}.sha256").is_file())
        return backup

    def test_backup_is_checked_summed_and_retains_only_recent_files(self):
        backup = self.backup()
        with sqlite3.connect(backup) as connection:
            self.assertEqual(connection.execute("SELECT value FROM records").fetchone()[0], "before-backup")
        old = backup.with_name("phonics-20000101T000000Z.sqlite3")
        old.write_bytes(backup.read_bytes())
        Path(f"{old}.sha256").write_text(Path(f"{backup}.sha256").read_text(encoding="ascii"), encoding="ascii")
        eight_days_ago = old.stat().st_mtime - 8 * 24 * 60 * 60
        os.utime(old, (eight_days_ago, eight_days_ago))
        self.run_script("backup_database.py", "--database", self.database, "--output-dir", backup.parent, "--retention-days", "7")
        self.assertFalse(old.exists())
        self.assertFalse(Path(f"{old}.sha256").exists())

    def test_restore_validates_checksum_preserves_current_database_and_replaces_atomically(self):
        backup = self.backup()
        with sqlite3.connect(self.database) as connection:
            connection.execute("UPDATE records SET value = 'changed-after-backup'")
        result = self.run_script("restore_database.py", "--backup", backup, "--database", self.database, "--no-compose")
        self.assertIn("integrity=ok", result.stdout)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT value FROM records").fetchone()[0], "before-backup")
        preserved = list(Path(self.workdir.name).glob("runtime.db.before-restore-*"))
        self.assertEqual(len(preserved), 1)
        with sqlite3.connect(preserved[0]) as connection:
            self.assertEqual(connection.execute("SELECT value FROM records").fetchone()[0], "changed-after-backup")

    def test_restore_and_import_reject_missing_or_invalid_checksums(self):
        backup = self.backup()
        Path(f"{backup}.sha256").unlink()
        missing = self.run_script("restore_database.py", "--backup", backup, "--database", self.database, "--no-compose", check=False)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("缺少 SHA-256", missing.stderr)
        invalid = self.run_script(
            "import_runtime_database.py", "--source", backup, "--database", Path(self.workdir.name) / "imported.db",
            "--expected-sha256", "0" * 64, check=False,
        )
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("SHA-256 校验失败", invalid.stderr)

    def test_import_requires_explicit_paths_and_copies_verified_database(self):
        backup = self.backup()
        target = Path(self.workdir.name) / "imported.db"
        result = self.run_script("import_runtime_database.py", "--source", backup, "--database", target)
        self.assertIn(f"database={target}", result.stdout)
        with sqlite3.connect(target) as connection:
            self.assertEqual(connection.execute("SELECT value FROM records").fetchone()[0], "before-backup")

    def test_restore_refuses_to_replace_a_database_held_by_the_application_lock(self):
        backup = self.backup()
        app = create_app({
            "TESTING": True,
            "DATABASE": str(self.database),
            "ADMIN_PASSWORD": ADMIN_PASSWORD,
            "SECRET_KEY": "test-secret-key-that-is-more-than-32-bytes",
        })
        self.assertEqual(app.config["DATABASE"], str(self.database))
        result = self.run_script("restore_database.py", "--backup", backup, "--database", self.database, "--no-compose", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("数据库正在运行，拒绝覆盖", result.stderr)


if __name__ == "__main__":
    unittest.main()
