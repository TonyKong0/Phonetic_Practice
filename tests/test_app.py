import tempfile
import unittest
from pathlib import Path

from app import create_app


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
        created = self.client.post("/api/admin/accounts", json={
            "nickname": "Mia", "pin": "1234", "adminPin": "9999",
        })
        self.assertEqual(created.status_code, 201)
        login = self.client.post("/api/login", json={"nickname": "Mia", "pin": "1234"})
        self.assertEqual(login.status_code, 200)

    def test_learner_can_enter_own_account_with_valid_pin(self):
        self.create_and_login()
        response = self.client.get("/api/me")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["nickname"], "Mia")
        self.assertNotIn("pin", response.json)

    def test_question_hides_correct_answer_until_submission(self):
        self.create_and_login()
        response = self.client.get("/api/question?mode=all&type=word_to_sound")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["type"], "word_to_sound")
        self.assertIn("choices", response.json)
        self.assertNotIn("answer", response.json)
        self.assertNotIn("correct", response.json)

    def test_five_correct_answers_mark_target_phoneme_as_mastered(self):
        self.create_and_login()
        for _ in range(5):
            question = self.client.get("/api/question?mode=all&type=word_to_sound").json
            result = self.client.post("/api/answers", json={
                "questionId": question["id"], "answer": "æ",
            })
            self.assertEqual(result.status_code, 200)
            self.assertTrue(result.json["correct"])
        stats = self.client.get("/api/stats").json
        self.assertIn("æ", stats["masteredPhonemes"])
        self.assertEqual(stats["totalAnswers"], 5)

    def test_word_audio_is_served_from_local_assets(self):
        response = self.client.get("/audio/words/cat.mp3")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"test-audio\n")

    def test_learner_can_open_fixed_daily_question_without_seeing_answer(self):
        self.create_and_login()
        plan = self.client.get("/api/days")
        self.assertEqual(plan.status_code, 200)
        self.assertEqual(plan.json["days"][0]["questionCount"], 3)
        question = self.client.get("/api/days/1/questions/0")
        self.assertEqual(question.status_code, 200)
        self.assertEqual(question.json["type"], "odd_one_out")
        self.assertEqual(len(question.json["choices"]), 3)
        self.assertNotIn("answer", question.json)


if __name__ == "__main__":
    unittest.main()
