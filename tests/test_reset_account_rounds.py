import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts" / "reset_account_rounds.py"


class ResetAccountRoundsTest(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.database = Path(self.workdir.name) / "rounds.db"
        with sqlite3.connect(self.database) as connection:
            connection.executescript("""
                CREATE TABLE accounts (id INTEGER PRIMARY KEY, nickname TEXT UNIQUE NOT NULL);
                CREATE TABLE practice_rounds (
                    id TEXT PRIMARY KEY, account_id INTEGER NOT NULL, mode TEXT NOT NULL,
                    day_number INTEGER, status TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE practice_round_questions (id TEXT PRIMARY KEY, round_id TEXT NOT NULL);
                CREATE TABLE attempts (id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL);
                CREATE TABLE xp_awards (id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL);
                CREATE TABLE account_stickers (account_id INTEGER NOT NULL, sticker_id TEXT NOT NULL);
                CREATE TABLE review_items (id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL);
            """)
            connection.execute("INSERT INTO accounts(id, nickname) VALUES (1, '星中池')")
            connection.execute("INSERT INTO accounts(id, nickname) VALUES (2, '其他学员')")
            connection.executemany(
                "INSERT INTO practice_rounds(id, account_id, mode, day_number, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    ("free-target", 1, "free", None, "active", "2026-08-01"),
                    ("free-complete-target", 1, "free", None, "complete", "2026-08-02"),
                    ("day5-target", 1, "daily", 5, "active", "2026-08-03"),
                    ("day4-keep", 1, "daily", 4, "complete", "2026-08-04"),
                    ("other-free", 2, "free", None, "active", "2026-08-05"),
                ],
            )
            connection.executemany(
                "INSERT INTO practice_round_questions(id, round_id) VALUES (?, ?)",
                [("q-free", "free-target"), ("q-complete", "free-complete-target"), ("q-day5", "day5-target"), ("q-day4", "day4-keep"), ("q-other", "other-free")],
            )
            connection.execute("INSERT INTO attempts(id, account_id) VALUES (1, 1)")
            connection.execute("INSERT INTO xp_awards(id, account_id) VALUES (1, 1)")

    def tearDown(self):
        self.workdir.cleanup()

    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--database", str(self.database), "--nickname", "星中池", *args],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_preview_does_not_delete_and_confirm_only_resets_target_rounds(self):
        preview = self.run_script()
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("free_rounds=2", preview.stdout)
        self.assertIn("active_day5_rounds=1", preview.stdout)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM practice_rounds").fetchone()[0], 5)

        result = self.run_script("--confirm")
        self.assertEqual(result.returncode, 0, result.stderr)
        with sqlite3.connect(self.database) as connection:
            rounds = {row[0] for row in connection.execute("SELECT id FROM practice_rounds")}
            questions = {row[0] for row in connection.execute("SELECT id FROM practice_round_questions")}
            self.assertEqual(rounds, {"day4-keep", "other-free"})
            self.assertEqual(questions, {"q-day4", "q-other"})
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM xp_awards").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
