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

    def test_admin_overview_and_account_detail_require_parent_session(self):
        self.create_and_login()
        question = self.client.get("/api/days/1/questions/0").json
        self.assertEqual(self.client.post("/api/answers", json={"questionId": question["id"], "answer": "hat"}).status_code, 200)
        self.assertEqual(self.client.get("/api/admin/overview").status_code, 403)
        self.client.post("/api/admin/session", json={"pin": "9999"})
        overview = self.client.get("/api/admin/overview")
        self.assertEqual(overview.status_code, 200)
        learner = overview.json["learners"][0]
        self.assertEqual(learner["nickname"], "Mia")
        self.assertEqual(learner["totalAnswers"], 1)
        self.assertEqual(learner["accuracy"], 100)
        self.assertEqual(learner["completedDays"], 0)
        self.assertIsNotNone(learner["lastPracticeAt"])
        detail = self.client.get(f"/api/admin/accounts/{learner['id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json["stats"]["nickname"], "Mia")
        self.assertEqual(len(detail.json["recentAttempts"]), 1)

    def test_parent_can_reset_pin_and_delete_account_records(self):
        self.client.post("/api/admin/session", json={"pin": "9999"})
        account = self.client.post("/api/admin/accounts", json={"nickname": "Mia", "pin": "1234"}).json
        reset = self.client.put(f"/api/admin/accounts/{account['id']}/pin", json={"pin": "5678"})
        self.assertEqual(reset.status_code, 200)
        self.assertEqual(self.client.post("/api/login", json={"nickname": "Mia", "pin": "1234"}).status_code, 401)
        self.assertEqual(self.client.post("/api/login", json={"nickname": "Mia", "pin": "5678"}).status_code, 200)
        self.client.post("/api/admin/session", json={"pin": "9999"})
        self.assertEqual(self.client.delete(f"/api/admin/accounts/{account['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/admin/accounts/{account['id']}").status_code, 404)
        self.assertEqual(self.client.post("/api/login", json={"nickname": "Mia", "pin": "5678"}).status_code, 401)

    def test_feedback_is_anonymous_and_managed_by_parent_session(self):
        invalid = self.client.post("/api/feedback", json={"category": "技术故障", "description": "太短"})
        self.assertEqual(invalid.status_code, 400)
        created = self.client.post("/api/feedback", json={
            "category": "技术故障", "description": "自由练页面在网络较慢时没有加载提示。", "contact": "parent@example.test",
            "page": "/practice/free", "appVersion": "local",
        })
        self.assertEqual(created.status_code, 201)
        self.assertEqual(self.client.get("/api/admin/feedback").status_code, 403)
        self.client.post("/api/admin/session", json={"pin": "9999"})
        feedback = self.client.get("/api/admin/feedback").json["items"]
        self.assertEqual(feedback[0]["category"], "技术故障")
        self.assertEqual(feedback[0]["status"], "open")
        self.assertEqual(self.client.patch(f"/api/admin/feedback/{created.json['id']}", json={"status": "resolved"}).status_code, 200)
        resolved = self.client.get("/api/admin/feedback?status=resolved").json["items"]
        self.assertEqual(len(resolved), 1)
        export = self.client.get("/api/admin/feedback.csv")
        self.assertEqual(export.status_code, 200)
        self.assertIn("自由练页面", export.data.decode("utf-8-sig"))

    def test_login_and_parent_pages_include_feedback_and_management_entry_points(self):
        login = self.client.get("/")
        self.assertIn("feedback-dialog", login.get_data(as_text=True))
        parent = self.client.get("/parent")
        self.assertIn("家长/老师管理中心", parent.get_data(as_text=True))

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
        self.assertNotIn("ipa", question["choices"][0])
        self.assertNotIn("focusPhoneme", question["choices"][0])
        result = self.client.post("/api/answers", json={"questionId": question["id"], "answer": "hat"})
        self.assertTrue(result.json["correct"])
        self.assertEqual(result.json["xpAwarded"], 10)
        self.assertEqual(result.json["choiceExplanations"], [
            {"id": "cat", "label": "cat", "phoneme": "æ"},
            {"id": "bag", "label": "bag", "phoneme": "æ"},
            {"id": "hat", "label": "hat", "phoneme": "h"},
        ])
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
        target = next(item for item in phonemes.json if item["phoneme"] == "æ")
        self.assertEqual(target["audioType"], "exemplar")
        self.assertEqual(target["audioLabel"], "示例词 cat 的发音")
        self.assertIn("不是单独的 /æ/ 录音", target["audioNote"])
        attributions = self.client.get("/api/library/audio-attributions")
        self.assertEqual(attributions.status_code, 200)
        self.assertEqual(len(attributions.json["items"]), 44)
        self.assertEqual(attributions.json["licenses"]["acceptedForIsolatedAudio"], ["CC0", "CC BY 4.0", "CC BY-SA 4.0"])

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
