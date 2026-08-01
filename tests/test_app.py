import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import ROOT, create_app


FIXTURES = Path(__file__).parent / "fixtures"


class TutorApiTest(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(self.workdir.name) / "test.db"),
            "WORDS_FILE": str(FIXTURES / "words.json"),
            "DAILY_SETS_FILE": str(FIXTURES / "daily_sets.json"),
            "AUDIO_FOLDER": str(FIXTURES / "audio"),
            "ADMIN_PIN": "9999",
        })
        self.client = self.app.test_client()

    def tearDown(self):
        self.workdir.cleanup()

    def create_and_login(self):
        denied = self.client.post("/api/admin/accounts", json={"nickname": "Mia", "pin": "1234"})
        self.assertEqual(denied.status_code, 403)
        verified = self.client.post("/api/admin/session", json={"pin": "9999"})
        self.assertEqual(verified.status_code, 200)
        created = self.client.post("/api/admin/accounts", json={"nickname": "Mia", "pin": "1234"})
        self.assertEqual(created.status_code, 201)
        login = self.client.post("/api/login", json={"nickname": "Mia", "pin": "1234"})
        self.assertEqual(login.status_code, 200)

    def test_parent_session_is_required_to_create_accounts(self):
        self.create_and_login()
        self.assertTrue(self.client.get("/api/admin/status").json["verified"] is False)

    def test_learner_can_enter_own_account_with_valid_pin(self):
        self.create_and_login()
        response = self.client.get("/api/me")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["nickname"], "Mia")
        self.assertEqual(response.json["title"], "起步学员")
        self.assertNotIn("pin", response.json)

    def test_daily_question_hides_answer_and_awards_xp_only_once(self):
        self.create_and_login()
        question = self.client.get("/api/days/1/questions/0").json
        self.assertNotIn("answer", question)
        result = self.client.post("/api/answers", json={"questionId": question["id"], "answer": "hat"})
        self.assertTrue(result.json["correct"])
        self.assertEqual(result.json["xpAwarded"], 10)
        replay = self.client.get("/api/days/1/questions/0").json
        result = self.client.post("/api/answers", json={"questionId": replay["id"], "answer": "hat"})
        self.assertTrue(result.json["correct"])
        self.assertEqual(result.json["xpAwarded"], 0)

    def test_five_correct_answers_mark_target_phoneme_as_mastered(self):
        self.create_and_login()
        for _ in range(5):
            question = self.client.get("/api/days/1/questions/1").json
            result = self.client.post("/api/answers", json={"questionId": question["id"], "answer": "cat"})
            self.assertEqual(result.status_code, 200)
        stats = self.client.get("/api/stats").json
        self.assertIn("æ", stats["masteredPhonemes"])
        self.assertEqual(stats["totalAnswers"], 5)

    def test_word_audio_is_served_from_local_assets(self):
        response = self.client.get("/audio/words/cat.mp3")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"test-audio\n")

    def test_library_filters_and_paginates(self):
        self.create_and_login()
        response = self.client.get("/api/library/words?q=cat&page=1&pageSize=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["total"], 1)
        self.assertEqual(response.json["items"][0]["word"], "cat")
        phonemes = self.client.get("/api/library/phonemes")
        self.assertEqual(phonemes.status_code, 200)
        self.assertEqual(phonemes.json[0]["kind"], "辅音")

    def test_page_routes_are_real_and_daily_progress_exposes_next_question(self):
        self.create_and_login()
        for route in ["/home", "/practice/daily/1", "/practice/free", "/library", "/rewards"]:
            self.assertEqual(self.client.get(route).status_code, 200)
        self.assertEqual(self.client.get("/api/days").json["days"][0]["nextQuestionIndex"], 0)


class FreeTrainingApiTest(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(self.workdir.name) / "test.db"),
            "WORDS_FILE": str(ROOT / "data" / "words.json"),
            "DAILY_SETS_FILE": str(FIXTURES / "daily_sets.json"),
            "AUDIO_FOLDER": str(FIXTURES / "audio"),
            "ADMIN_PIN": "9999",
        })
        self.client = self.app.test_client()
        self.client.post("/api/admin/session", json={"pin": "9999"})
        self.client.post("/api/admin/accounts", json={"nickname": "Mia", "pin": "1234"})
        self.client.post("/api/login", json={"nickname": "Mia", "pin": "1234"})

    def tearDown(self):
        self.workdir.cleanup()

    def test_free_round_uses_unique_words_and_balanced_types(self):
        response = self.client.post("/api/free/round")
        self.assertEqual(response.status_code, 200)
        questions = response.json["questions"]
        self.assertEqual(len(questions), 10)
        self.assertEqual(len({question["wordId"] for question in questions}), 10)
        self.assertEqual(sum(question["type"] == "odd_one_out" for question in questions), 4)
        self.assertEqual(sum(question["type"] == "phoneme_to_word" for question in questions), 3)
        self.assertEqual(sum(question["type"] == "fill" for question in questions), 3)


class MigrationTest(unittest.TestCase):
    def test_existing_xp_is_preserved_and_level_is_recalculated(self):
        with tempfile.TemporaryDirectory() as workdir:
            database = Path(workdir) / "legacy.db"
            with sqlite3.connect(database) as connection:
                connection.executescript("""
                    CREATE TABLE accounts (id INTEGER PRIMARY KEY, nickname TEXT UNIQUE NOT NULL, pin_hash TEXT NOT NULL, xp INTEGER NOT NULL DEFAULT 0, level INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                    CREATE TABLE attempts (id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL, word_id TEXT NOT NULL, target_phoneme TEXT NOT NULL, question_id TEXT, question_type TEXT NOT NULL, selected_answer TEXT NOT NULL, is_correct INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                """)
                connection.execute("INSERT INTO accounts(nickname, pin_hash, xp, level) VALUES (?, ?, ?, ?)", ("Mia", "salt$digest", 250, 1))
            create_app({"TESTING": True, "DATABASE": str(database), "ADMIN_PIN": "9999"})
            with sqlite3.connect(database) as connection:
                xp, level = connection.execute("SELECT xp, level FROM accounts WHERE nickname = 'Mia'").fetchone()
            self.assertEqual(xp, 250)
            self.assertEqual(level, 3)


if __name__ == "__main__":
    unittest.main()
