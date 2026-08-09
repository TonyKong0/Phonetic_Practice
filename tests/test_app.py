import json
import random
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
            "PHONEME_EXAMPLES_FILE": str(FIXTURES / "phoneme_examples.json"),
            "PHONEME_AUDIO_SOURCES_FILE": str(FIXTURES / "phoneme_audio_sources.json"),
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

    def test_admin_feedback_is_paginated(self):
        self.create_and_login()
        for index in range(25):
            self.client.post("/api/feedback", json={
                "category": "使用体验", "description": f"这是第 {index + 1} 条用于验证分页加载的反馈内容。",
            })
        self.client.post("/api/admin/session", json={"pin": "9999"})
        first = self.client.get("/api/admin/feedback?page=1&pageSize=20").json
        second = self.client.get("/api/admin/feedback?page=2&pageSize=20").json
        self.assertEqual((len(first["items"]), first["total"], first["pages"], first["hasMore"]), (20, 25, 2, True))
        self.assertEqual((len(second["items"]), second["page"], second["hasMore"]), (5, 2, False))

    def test_login_and_parent_pages_include_feedback_and_management_entry_points(self):
        login = self.client.get("/")
        self.assertIn("feedback-dialog", login.get_data(as_text=True))
        self.assertNotIn('list="accounts"', login.get_data(as_text=True))
        self.assertNotIn('autocomplete="current-password"', login.get_data(as_text=True))
        self.assertIn('autocomplete="one-time-code"', login.get_data(as_text=True))
        self.assertIn("remember-nickname", login.get_data(as_text=True))
        parent = self.client.get("/parent")
        self.assertIn("家长/老师管理中心", parent.get_data(as_text=True))

    def test_accounts_cannot_be_enumerated_and_api_data_is_not_cached(self):
        self.create_and_login()
        self.assertEqual(self.app.test_client().get("/api/accounts").status_code, 404)
        me = self.client.get("/api/me")
        self.assertEqual(me.headers["Cache-Control"], "no-store")

    def test_health_check_and_html_error_page(self):
        health = self.client.get("/healthz")
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json, {"ok": True})
        missing = self.client.get("/missing-page")
        self.assertEqual(missing.status_code, 404)
        self.assertIn("页面没有找到", missing.get_data(as_text=True))
        self.assertEqual(self.client.get("/api/missing").json["code"], "not_found")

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
        self.assertNotIn("answerPhoneme", question)
        self.assertEqual(question["phoneme"], "æ")
        self.assertEqual(question["prompt"], "听三个单词，辨别 /æ/ 音，选出发音不同的一项。")
        self.assertNotIn("ipa", question["choices"][0])
        self.assertTrue(all("focusPhoneme" not in choice for choice in question["choices"]))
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
        self.assertEqual(len(attributions.json["items"]), 6)
        self.assertEqual(attributions.json["licenses"]["acceptedForIsolatedAudio"], [])

    def test_library_rejects_mismatched_example_and_audio_configuration(self):
        bad_examples = Path(self.workdir.name) / "bad-phoneme-examples.json"
        examples = json.loads((FIXTURES / "phoneme_examples.json").read_text(encoding="utf-8"))
        examples["æ"] = "bag"
        bad_examples.write_text(json.dumps(examples), encoding="utf-8")
        broken_app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(self.workdir.name) / "broken.db"),
            "WORDS_FILE": str(FIXTURES / "words.json"),
            "DAILY_SETS_FILE": str(FIXTURES / "daily_sets.json"),
            "PHONEME_EXAMPLES_FILE": str(bad_examples),
            "PHONEME_AUDIO_SOURCES_FILE": str(FIXTURES / "phoneme_audio_sources.json"),
            "AUDIO_FOLDER": str(FIXTURES / "audio"),
            "ADMIN_PIN": "9999",
        })
        client = broken_app.test_client()
        client.post("/api/admin/session", json={"pin": "9999"})
        client.post("/api/admin/accounts", json={"nickname": "Mia", "pin": "1234"})
        client.post("/api/login", json={"nickname": "Mia", "pin": "1234"})
        with self.assertRaisesRegex(ValueError, "示例词与音频来源不一致"):
            client.get("/api/library/phonemes")

    def test_page_routes_are_real_and_daily_progress_exposes_next_question(self):
        self.create_and_login()
        for route in ["/home", "/practice/daily/1", "/practice/free", "/review", "/practice/review", "/library", "/rewards"]:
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
        odd_questions = [question for question in questions if question["type"] == "odd_one_out"]
        self.assertTrue(all("/" in question["prompt"] and "音" in question["prompt"] for question in odd_questions))
        self.assertTrue(all("focusPhoneme" not in choice for question in odd_questions for choice in question["choices"]))


class PersistentPracticeApiTest(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(self.workdir.name) / "test.db"),
            "DAILY_SETS_FILE": str(FIXTURES / "daily_sets.json"),
            "ADMIN_PIN": "9999",
        })
        self.client = self.app.test_client()
        self.client.post("/api/admin/session", json={"pin": "9999"})
        self.client.post("/api/admin/accounts", json={"nickname": "Mia", "pin": "1234"})
        self.client.post("/api/login", json={"nickname": "Mia", "pin": "1234"})

    def tearDown(self):
        self.workdir.cleanup()

    def post_round(self, mode, day=None, client=None):
        return (client or self.client).post("/api/practice/rounds", json={"mode": mode, "day": day})

    def test_real_phoneme_cards_use_the_same_validated_example_for_word_ipa_and_audio(self):
        response = self.client.get("/api/library/phonemes")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json), 44)
        target = next(item for item in response.json if item["phoneme"] == "ɔɪ")
        self.assertEqual((target["example"], target["exampleIpa"]), ("boy", "/bɔɪ/"))
        self.assertEqual(target["audioLabel"], "示例词 boy 的发音")
        self.assertIn("示例词 boy 的完整单词发音", target["audioNote"])

    def test_daily_round_resumes_after_login_and_wrong_answer_enters_review(self):
        started = self.post_round("daily", 1)
        self.assertEqual(started.status_code, 200)
        first = started.json["round"]
        self.assertNotIn("answer", first["question"])
        self.assertNotIn("answerPhoneme", first["question"])
        self.assertEqual(first["question"]["prompt"], "听三个单词，辨别 /æ/ 音，选出发音不同的一项。")
        self.assertTrue(all("focusPhoneme" not in choice for choice in first["question"]["choices"]))
        second_client = self.app.test_client()
        self.assertEqual(second_client.post("/api/login", json={"nickname": "Mia", "pin": "1234"}).status_code, 200)
        resumed = self.post_round("daily", 1, second_client)
        self.assertTrue(resumed.json["resumed"])
        self.assertEqual(resumed.json["round"]["id"], first["id"])
        wrong = next(choice["id"] for choice in first["question"]["choices"] if choice["id"] != "hat")
        answer = second_client.post(f"/api/practice/rounds/{first['id']}/answers", json={"questionId": first["question"]["id"], "answer": wrong})
        self.assertFalse(answer.json["correct"])
        self.assertTrue(answer.json["addedToReview"])
        self.assertEqual(answer.json["round"]["currentIndex"], 1)
        self.assertEqual(second_client.get("/api/practice/overview").json["pendingReviewCount"], 1)

    def test_review_awards_once_then_archives_after_two_correct_answers(self):
        daily = self.post_round("daily", 1).json["round"]
        self.client.post(f"/api/practice/rounds/{daily['id']}/answers", json={"questionId": daily["question"]["id"], "answer": "cat"})
        first_round = self.post_round("review").json["round"]
        first_answer = next(choice["id"] for choice in first_round["question"]["choices"] if choice["label"] == "hat")
        first = self.client.post(f"/api/practice/rounds/{first_round['id']}/answers", json={"questionId": first_round["question"]["id"], "answer": first_answer})
        self.assertTrue(first.json["correct"])
        self.assertEqual(first.json["xpAwarded"], 5)
        self.assertEqual(first.json["reviewStatus"]["status"], "pending")
        second_round = self.post_round("review").json["round"]
        second_answer = next(choice["id"] for choice in second_round["question"]["choices"] if choice["label"] == "hat")
        second = self.client.post(f"/api/practice/rounds/{second_round['id']}/answers", json={"questionId": second_round["question"]["id"], "answer": second_answer})
        self.assertTrue(second.json["correct"])
        self.assertEqual(second.json["xpAwarded"], 0)
        self.assertEqual(second.json["reviewStatus"]["status"], "mastered")
        self.assertEqual(self.client.get("/api/practice/overview").json["pendingReviewCount"], 0)
        self.assertEqual(self.client.get("/api/review-items").json["items"][0]["status"], "mastered")

    def test_free_round_is_resumed_without_exposing_answers(self):
        started = self.post_round("free")
        self.assertEqual(started.status_code, 200)
        round_data = started.json["round"]
        self.assertEqual(round_data["total"], 10)
        self.assertNotIn("answer", round_data["question"])
        second_client = self.app.test_client()
        second_client.post("/api/login", json={"nickname": "Mia", "pin": "1234"})
        resumed = self.post_round("free", client=second_client)
        self.assertTrue(resumed.json["resumed"])
        self.assertEqual(resumed.json["round"]["id"], round_data["id"])
        self.assertEqual(resumed.json["round"]["question"]["id"], round_data["question"]["id"])

    def test_duplicate_round_submission_does_not_write_another_attempt_or_award(self):
        round_data = self.post_round("daily", 1).json["round"]
        payload = {"questionId": round_data["question"]["id"], "answer": "hat"}
        first = self.client.post(f"/api/practice/rounds/{round_data['id']}/answers", json=payload)
        replay = self.client.post(f"/api/practice/rounds/{round_data['id']}/answers", json=payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json["xpAwarded"], 10)
        self.assertEqual(replay.status_code, 409)
        with sqlite3.connect(self.app.config["DATABASE"]) as connection:
            attempts = connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
            awards = connection.execute("SELECT COUNT(*) FROM xp_awards WHERE xp = 10").fetchone()[0]
        self.assertEqual(attempts, 1)
        self.assertEqual(awards, 1)

    def test_completed_round_exposes_a_settlement_summary(self):
        round_data = self.post_round("daily", 1).json["round"]
        answers = ["hat", "cat", "cat"]
        result = None
        for answer in answers:
            question = round_data["question"]
            result = self.client.post(
                f"/api/practice/rounds/{round_data['id']}/answers",
                json={"questionId": question["id"], "answer": answer},
            )
            round_data = result.json["round"]
            if round_data["status"] == "active":
                round_data = self.client.get(f"/api/practice/rounds/{round_data['id']}").json["round"]
        completion = result.json["round"]["completion"]
        self.assertEqual((completion["correctCount"], completion["total"], completion["accuracy"]), (3, 3, 100))
        self.assertEqual(completion["xpEarned"], 30)
        self.assertEqual(completion["totalXp"], 30)

    def test_practice_rounds_are_isolated_between_learners(self):
        mia_round = self.post_round("free").json["round"]
        admin_client = self.app.test_client()
        self.assertEqual(admin_client.post("/api/admin/session", json={"pin": "9999"}).status_code, 200)
        self.assertEqual(admin_client.post("/api/admin/accounts", json={"nickname": "Noah", "pin": "5678"}).status_code, 201)
        noah_client = self.app.test_client()
        self.assertEqual(noah_client.post("/api/login", json={"nickname": "Noah", "pin": "5678"}).status_code, 200)
        self.assertEqual(noah_client.get("/api/practice/rounds/" + mia_round["id"]).status_code, 404)
        self.assertEqual(noah_client.get("/api/practice/overview").json["activeRounds"]["daily"], [])
        noah_round = self.post_round("free", client=noah_client).json["round"]
        self.assertNotEqual(noah_round["id"], mia_round["id"])
        self.assertTrue(self.post_round("free", client=noah_client).json["resumed"])

    def test_free_round_main_words_are_unique_across_500_seeded_rounds(self):
        with sqlite3.connect(self.app.config["DATABASE"]) as connection:
            for seed in range(500):
                random.seed(seed)
                response = self.post_round("free")
                self.assertEqual(response.status_code, 200, seed)
                round_id = response.json["round"]["id"]
                rows = connection.execute(
                    "SELECT word_id, question_type FROM practice_round_questions WHERE round_id = ? ORDER BY position",
                    (round_id,),
                ).fetchall()
                self.assertEqual(len({row[0] for row in rows}), 10, seed)
                self.assertEqual([row[1] for row in rows].count("odd_one_out"), 4, seed)
                self.assertEqual([row[1] for row in rows].count("phoneme_to_word"), 3, seed)
                self.assertEqual([row[1] for row in rows].count("fill"), 3, seed)
                connection.execute("UPDATE practice_rounds SET status = 'complete' WHERE id = ?", (round_id,))
                connection.commit()


class DailyProgressionApiTest(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(self.workdir.name) / "test.db"),
            "ADMIN_PIN": "9999",
        })
        self.client = self.app.test_client()
        self.client.post("/api/admin/session", json={"pin": "9999"})
        self.client.post("/api/admin/accounts", json={"nickname": "Mia", "pin": "1234"})
        self.client.post("/api/login", json={"nickname": "Mia", "pin": "1234"})

    def tearDown(self):
        self.workdir.cleanup()

    def test_new_learner_only_has_day_one_unlocked(self):
        plan = self.client.get("/api/days").json
        self.assertEqual(plan["recommendedDay"], 1)
        self.assertEqual(plan["days"][0]["status"], "available")
        self.assertTrue(plan["days"][0]["unlocked"])
        self.assertEqual(plan["days"][1]["status"], "locked")
        self.assertFalse(plan["days"][1]["unlocked"])
        locked = self.client.post("/api/practice/rounds", json={"mode": "daily", "day": 7})
        self.assertEqual(locked.status_code, 423)
        self.assertEqual(locked.json["code"], "day_locked")
        route = self.client.get("/practice/daily/7")
        self.assertEqual(route.status_code, 302)
        self.assertIn("lockedDay=7", route.headers["Location"])
        legacy_question = self.client.get("/api/days/7/questions/0")
        self.assertEqual(legacy_question.status_code, 423)
        self.assertEqual(legacy_question.json["code"], "day_locked")

    def test_completed_day_can_be_replayed_without_new_xp(self):
        completed = self.client.post("/api/practice/rounds", json={"mode": "daily", "day": 1}).json["round"]
        answers = [question["answer"] for question in json.loads(
            (ROOT / "data" / "daily_sets.json").read_text(encoding="utf-8")
        )["days"][0]["questions"]]
        for answer in answers:
            result = self.client.post(
                f"/api/practice/rounds/{completed['id']}/answers",
                json={"questionId": completed["question"]["id"], "answer": answer},
            )
            completed = result.json["round"]
            if completed["status"] == "active":
                completed = self.client.get(f"/api/practice/rounds/{completed['id']}").json["round"]
        replay = self.client.post("/api/practice/rounds", json={"mode": "daily", "day": 1}).json["round"]
        self.assertEqual(replay["status"], "active")
        self.assertEqual(replay["currentIndex"], 0)
        replay_answer = self.client.post(
            f"/api/practice/rounds/{replay['id']}/answers",
            json={"questionId": replay["question"]["id"], "answer": answers[0]},
        )
        self.assertEqual(replay_answer.json["xpAwarded"], 0)

    def test_daily_round_resume_is_scoped_to_requested_day(self):
        day_one = self.client.post("/api/practice/rounds", json={"mode": "daily", "day": 1}).json["round"]
        with sqlite3.connect(self.app.config["DATABASE"]) as connection:
            account_id = connection.execute("SELECT id FROM accounts WHERE nickname = 'Mia'").fetchone()[0]
            day_two = json.loads((ROOT / "data" / "daily_sets.json").read_text(encoding="utf-8"))["days"][1]
            first = day_two["questions"][0]
            connection.execute(
                """INSERT INTO attempts(account_id, word_id, target_phoneme, question_id, question_type,
                       selected_answer, is_correct, training_mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (account_id, first.get("wordId", first["answer"]), "x", first["id"], first["type"], "x", 1, "daily"),
            )
        day_two_round = self.client.post("/api/practice/rounds", json={"mode": "daily", "day": 2})
        self.assertEqual(day_two_round.status_code, 200)
        self.assertEqual(day_two_round.json["round"]["day"], 2)
        self.assertNotEqual(day_two_round.json["round"]["id"], day_one["id"])
        resumed_one = self.client.post("/api/practice/rounds", json={"mode": "daily", "day": 1}).json
        self.assertTrue(resumed_one["resumed"])
        self.assertEqual(resumed_one["round"]["id"], day_one["id"])
        overview = self.client.get("/api/practice/overview").json
        self.assertEqual([item["day"] for item in overview["activeRounds"]["daily"]], [1, 2])
        self.assertEqual(overview["recommendedDaily"]["day"], 2)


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
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            self.assertEqual(xp, 250)
            self.assertEqual(level, 3)
            self.assertTrue({"practice_rounds", "practice_round_questions", "review_items"}.issubset(tables))


if __name__ == "__main__":
    unittest.main()
