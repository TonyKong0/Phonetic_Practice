import json
import os
import random
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from flask.testing import FlaskClient

from app import PARENT_SESSION_TTL, ROOT, create_app
from scripts.database_utils import release_database_lock


FIXTURES = Path(__file__).parent / "fixtures"
ADMIN_PASSWORD = "test-admin-password-which-is-long"


class CsrfClient(FlaskClient):
    """Test client that behaves like static/app.js for normal API writes."""

    def open(self, *args, **kwargs):
        inject_csrf = kwargs.pop("csrf", True)
        method = kwargs.get("method", "GET").upper()
        path = str(args[0] if args else kwargs.get("path", ""))
        if inject_csrf and method in {"POST", "PUT", "PATCH", "DELETE"} and path.startswith("/api/"):
            with self.session_transaction() as current_session:
                token = current_session.get("csrf_token") or "test-csrf-token"
                current_session["csrf_token"] = token
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("X-CSRF-Token", token)
            kwargs["headers"] = headers
        return super().open(*args, **kwargs)


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.TemporaryDirectory()
        self.database = Path(self.workdir.name) / "test.db"
        self.app = self.make_app()
        self.client = self.app.test_client()

    def tearDown(self):
        self.workdir.cleanup()

    def make_app(self, **overrides):
        config = {
            "TESTING": True,
            "DATABASE": str(self.database),
            "ADMIN_PASSWORD": ADMIN_PASSWORD,
            "SECRET_KEY": "test-secret-key-that-is-more-than-32-bytes",
        }
        config.update(overrides)
        app = create_app(config)
        app.test_client_class = CsrfClient
        return app

    def create_learner(self, nickname="Mia", pin="1234"):
        manager = self.app.test_client()
        self.assertEqual(manager.post("/api/manager/session", json={"password": ADMIN_PASSWORD}).status_code, 200)
        self.assertEqual(manager.post("/api/manager/accounts", json={"nickname": nickname, "pin": pin}).status_code, 201)
        return manager

    def login(self, client=None, nickname="Mia", pin="1234"):
        client = client or self.client
        response = client.post("/api/login", json={"nickname": nickname, "pin": pin})
        self.assertEqual(response.status_code, 200, response.get_json())
        return client

    def create_and_login(self, nickname="Mia", pin="1234"):
        self.create_learner(nickname, pin)
        return self.login(nickname=nickname, pin=pin)

    def round_answer(self, client, round_data, answer=None):
        question = round_data["question"]
        if answer is None:
            with sqlite3.connect(self.database) as connection:
                answer = connection.execute(
                    "SELECT answer FROM practice_round_questions WHERE id = ?", (question["id"],)
                ).fetchone()[0]
        return client.post(
            f"/api/practice/rounds/{round_data['id']}/answers",
            json={"questionId": question["id"], "answer": answer},
        )


class SecurityAndConfigurationTest(AppTestCase):
    def test_production_requires_environment_secret_admin_password_and_secure_cookie(self):
        base = {"PHONICS_ENV": "production", "PHONICS_DATABASE": str(Path(self.workdir.name) / "production.db")}
        with mock.patch.dict(os.environ, base, clear=True):
            with self.assertRaisesRegex(RuntimeError, "PHONICS_SECRET"):
                create_app({"TESTING": True})
        with mock.patch.dict(os.environ, {**base, "PHONICS_SECRET": "x" * 32}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "PHONICS_ADMIN_PASSWORD"):
                create_app({"TESTING": True})
        with mock.patch.dict(os.environ, {
            **base,
            "PHONICS_SECRET": "x" * 32,
            "PHONICS_ADMIN_PASSWORD": "y" * 16,
            "PHONICS_SESSION_COOKIE_SECURE": "false",
        }, clear=True):
            with self.assertRaisesRegex(RuntimeError, "SESSION_COOKIE_SECURE"):
                create_app({"TESTING": True})

    def test_database_path_is_configurable(self):
        configured = Path(self.workdir.name) / "configured.db"
        with mock.patch.dict(os.environ, {"PHONICS_DATABASE": str(configured)}, clear=False):
            app = create_app({"TESTING": True, "ADMIN_PASSWORD": ADMIN_PASSWORD})
        self.assertEqual(app.config["DATABASE"], str(configured))
        self.assertTrue(configured.is_file())

    def test_session_cookie_has_secure_http_only_and_same_site_settings(self):
        secure_app = self.make_app(
            DATABASE=str(Path(self.workdir.name) / "secure-cookie.db"),
            SESSION_COOKIE_SECURE=True,
        )
        response = secure_app.test_client().get("/")
        cookie = response.headers["Set-Cookie"]
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)

    def test_csrf_rejects_missing_token_and_accepts_frontend_token(self):
        blocked = self.client.post("/api/login", json={"nickname": "Mia", "pin": "1234"}, csrf=False)
        self.assertEqual((blocked.status_code, blocked.json), (403, {"error": "请求验证失败，请刷新页面后重试。"}))
        self.create_learner()
        self.login()
        started = self.client.post("/api/practice/rounds", json={"mode": "daily", "day": 1})
        self.assertEqual(started.status_code, 200)

    def test_login_rotates_csrf_token_and_clears_other_session_state(self):
        self.create_learner()
        with self.client.session_transaction() as current_session:
            current_session["csrf_token"] = "browser-token"
            current_session["unrelated"] = "discard-me"
        self.login()
        with self.client.session_transaction() as current_session:
            self.assertNotIn("csrf_token", current_session)
            self.assertNotIn("unrelated", current_session)
            self.assertNotIn("questions", current_session)

    def test_parent_password_session_expires_and_can_be_ended(self):
        admin = self.app.test_client()
        self.assertEqual(admin.post("/api/admin/session", json={"password": ADMIN_PASSWORD}).status_code, 200)
        with admin.session_transaction() as current_session:
            current_session["parent_verified_at"] = time.time() - PARENT_SESSION_TTL - 1
        self.assertEqual(admin.get("/api/admin/status").status_code, 403)
        self.assertEqual(admin.post("/api/admin/session", json={"password": ADMIN_PASSWORD}).status_code, 200)
        self.assertEqual(admin.delete("/api/admin/session").status_code, 204)
        self.assertEqual(admin.get("/api/admin/status").status_code, 403)

    def test_login_admin_feedback_and_general_api_limits_return_json_429(self):
        for _ in range(10):
            self.client.post("/api/login", json={"nickname": "missing", "pin": "0000"})
        self.assertEqual(self.client.post("/api/login", json={"nickname": "missing", "pin": "0000"}).status_code, 429)

        admin_app = self.make_app(DATABASE=str(Path(self.workdir.name) / "admin-limit.db"))
        admin = admin_app.test_client()
        for _ in range(5):
            admin.post("/api/admin/session", json={"password": "wrong"})
        self.assertEqual(admin.post("/api/admin/session", json={"password": "wrong"}).status_code, 429)

        feedback_app = self.make_app(DATABASE=str(Path(self.workdir.name) / "feedback-limit.db"))
        feedback_client = feedback_app.test_client()
        self.app = feedback_app
        self.client = feedback_client
        self.database = Path(feedback_app.config["DATABASE"])
        self.create_and_login()
        payload = {"category": "使用体验", "description": "用于验证反馈限流的测试内容足够长。"}
        for _ in range(5):
            self.assertEqual(feedback_client.post("/api/feedback", json=payload).status_code, 201)
        limited = feedback_client.post("/api/feedback", json=payload)
        self.assertEqual((limited.status_code, limited.json), (429, {"error": "操作过于频繁，请稍后再试。"}))

        general_app = self.make_app(DATABASE=str(Path(self.workdir.name) / "general-limit.db"))
        general_client = general_app.test_client()
        for _ in range(120):
            self.assertEqual(general_client.get("/api/me").status_code, 401)
        general_limited = general_client.get("/api/me")
        self.assertEqual((general_limited.status_code, general_limited.json), (429, {"error": "操作过于频繁，请稍后再试。"}))

    def test_deleted_legacy_routes_are_not_found(self):
        self.create_and_login()
        for route, method in [
            ("/api/days/1/questions/0", "get"),
            ("/api/free/round", "post"),
            ("/api/answers", "post"),
        ]:
            response = getattr(self.client, method)(route, json={} if method == "post" else None)
            self.assertEqual(response.status_code, 404)


class AccountAndFeedbackTest(AppTestCase):
    def test_manager_can_create_learners_but_cannot_use_admin_operations(self):
        denied = self.client.post("/api/manager/accounts", json={"nickname": "Mia", "pin": "1234"})
        self.assertEqual(denied.status_code, 403)
        manager = self.create_learner()
        learner = manager.get("/api/manager/learners").json["learners"][0]
        user_id = learner["id"]
        self.assertEqual(manager.get("/api/admin/overview").status_code, 400)
        self.assertEqual(manager.get(f"/api/admin/accounts/{user_id}").status_code, 403)
        self.assertEqual(manager.put(f"/api/admin/accounts/{user_id}/pin", json={"pin": "5678"}).status_code, 403)
        self.assertEqual(manager.patch(f"/api/admin/accounts/{user_id}", json={"nickname": "Mia 新"}).status_code, 403)
        self.assertEqual(manager.post(f"/api/admin/accounts/{user_id}/disable", json={"reason": "测试"}).status_code, 403)
        self.assertEqual(manager.post(f"/api/admin/accounts/{user_id}/restore").status_code, 403)
        self.assertEqual(manager.delete(f"/api/admin/accounts/{user_id}").status_code, 403)
        self.assertEqual(manager.delete(f"/api/manager/accounts/{user_id}").status_code, 404)

    def test_manager_can_submit_feedback_but_cannot_read_or_process_it(self):
        anonymous = self.client.post("/api/feedback", json={"category": "技术故障", "description": "这是未登录的反馈请求。"})
        self.assertEqual(anonymous.status_code, 401)
        manager = self.create_learner()
        self.login()
        created = self.client.post("/api/feedback", json={
            "category": "技术故障", "description": "自由练页面在网络较慢时没有加载提示。", "contact": "parent@example.test",
            "page": "/practice/free", "appVersion": "local",
        })
        self.assertEqual(created.status_code, 201)
        self.assertEqual(manager.get("/api/admin/feedback").status_code, 403)
        self.assertEqual(manager.patch(f"/api/admin/feedback/{created.json['id']}", json={"status": "resolved"}).status_code, 403)
        self.assertEqual(manager.get("/api/admin/feedback.csv").status_code, 403)

    def test_login_page_has_no_feedback_or_account_enumeration_markup(self):
        login = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("feedback-dialog", login)
        self.assertNotIn('list="accounts"', login)
        self.assertIn('name="learner-pin"', login)
        self.assertIn('type="tel"', login)
        self.assertIn('autocomplete="off"', login)
        self.assertNotIn('id="login-pin" name="learner-access-code" type="password"', login)
        self.assertIn('name="csrf-token"', login)

    def test_healthz_is_minimal_and_returns_503_when_database_cannot_open(self):
        self.assertEqual(self.client.get("/healthz").json, {"ok": True})
        self.app.config["DATABASE"] = self.workdir.name
        failed = self.client.get("/healthz")
        self.assertEqual((failed.status_code, failed.json), (503, {"ok": False}))


class PersistentPracticeTest(AppTestCase):
    def setUp(self):
        super().setUp()
        self.create_and_login()

    def post_round(self, mode, day=None, client=None):
        return (client or self.client).post("/api/practice/rounds", json={"mode": mode, "day": day})

    def test_daily_round_resumes_across_login_and_server_session_has_no_answer(self):
        started = self.post_round("daily", 1).json["round"]
        question = started["question"]
        self.assertNotIn("answer", question)
        self.assertNotIn("answerPhoneme", question)
        self.assertRegex(question["prompt"], r"^听三个单词，辨别 /[^/]+/ 音，选出发音不同的一项。$")
        self.assertTrue(all("focusPhoneme" not in choice for choice in question["choices"]))
        second = self.app.test_client()
        self.login(second)
        resumed = self.post_round("daily", 1, second).json
        self.assertTrue(resumed["resumed"])
        self.assertEqual(resumed["round"]["id"], started["id"])
        with second.session_transaction() as current_session:
            self.assertNotIn("questions", current_session)
            self.assertNotIn("answer", json.dumps(dict(current_session)))

    def test_stale_active_round_is_rebuilt_without_losing_attempt_history(self):
        started = self.post_round("free").json["round"]
        self.assertEqual(self.round_answer(self.client, started).json["xpAwarded"], 10)
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                "UPDATE practice_rounds SET content_version = 'old-content-version' WHERE id = ?",
                (started["id"],),
            )
            attempt_count = connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
            xp_count = connection.execute("SELECT COUNT(*) FROM xp_awards").fetchone()[0]
        release_database_lock(self.app.extensions["database_lock_handle"])
        refreshed_app = self.make_app(DATABASE=str(self.database))
        refreshed_client = refreshed_app.test_client()
        self.login(refreshed_client)
        with sqlite3.connect(self.database) as connection:
            self.assertIsNone(connection.execute(
                "SELECT 1 FROM practice_rounds WHERE id = ?", (started["id"],)
            ).fetchone())
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], attempt_count)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM xp_awards").fetchone()[0], xp_count)
        rebuilt = self.post_round("free", client=refreshed_client).json["round"]
        self.assertNotEqual(rebuilt["id"], started["id"])
        release_database_lock(refreshed_app.extensions["database_lock_handle"])

    def test_duplicate_submission_is_idempotent_and_xp_is_awarded_once(self):
        round_data = self.post_round("daily", 1).json["round"]
        first = self.round_answer(self.client, round_data)
        replay = self.round_answer(self.client, round_data)
        self.assertEqual((first.status_code, first.json["xpAwarded"]), (200, 10))
        self.assertEqual(replay.status_code, 409)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM xp_awards WHERE xp = 10").fetchone()[0], 1)

    def test_wrong_answer_enters_review_and_two_correct_reviews_master_it(self):
        daily = self.post_round("daily", 1).json["round"]
        with sqlite3.connect(self.database) as connection:
            correct = connection.execute("SELECT answer FROM practice_round_questions WHERE id = ?", (daily["question"]["id"],)).fetchone()[0]
        wrong = next(choice["id"] for choice in daily["question"]["choices"] if choice["id"] != correct)
        self.assertTrue(self.round_answer(self.client, daily, wrong).json["addedToReview"])
        first_review = self.post_round("review").json["round"]
        first = self.round_answer(self.client, first_review)
        self.assertEqual((first.json["xpAwarded"], first.json["reviewStatus"]["status"]), (5, "pending"))
        second_review = self.post_round("review").json["round"]
        second = self.round_answer(self.client, second_review)
        self.assertEqual((second.json["xpAwarded"], second.json["reviewStatus"]["status"]), (0, "mastered"))

    def test_free_round_is_persistent_unique_and_hides_answers(self):
        started = self.post_round("free").json["round"]
        self.assertEqual(started["total"], 10)
        self.assertNotIn("answer", started["question"])
        with sqlite3.connect(self.database) as connection:
            rows = connection.execute("SELECT word_id, question_type FROM practice_round_questions WHERE round_id = ?", (started["id"],)).fetchall()
        self.assertEqual(len({row[0] for row in rows}), 10)
        self.assertEqual([row[1] for row in rows].count("odd_one_out"), 4)
        self.assertEqual([row[1] for row in rows].count("phoneme_to_word"), 3)
        self.assertEqual([row[1] for row in rows].count("fill"), 3)

    def test_rounds_are_isolated_between_learners(self):
        mia_round = self.post_round("free").json["round"]
        self.create_learner("Noah", "5678")
        noah = self.app.test_client()
        self.login(noah, "Noah", "5678")
        self.assertEqual(noah.get(f"/api/practice/rounds/{mia_round['id']}").status_code, 404)
        self.assertNotEqual(self.post_round("free", client=noah).json["round"]["id"], mia_round["id"])

    def test_day_one_and_day_two_active_rounds_resume_independently(self):
        day_one = self.post_round("daily", 1).json["round"]
        with sqlite3.connect(self.database) as connection:
            account_id = connection.execute("SELECT id FROM accounts WHERE nickname = 'Mia'").fetchone()[0]
            day_two = json.loads((ROOT / "data" / "daily_sets.json").read_text(encoding="utf-8"))["days"][1]["questions"][0]
            connection.execute(
                "INSERT INTO attempts(account_id, word_id, target_phoneme, question_id, question_type, selected_answer, is_correct, training_mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (account_id, day_two.get("wordId", day_two["answer"]), "x", day_two["id"], day_two["type"], "x", 1, "daily"),
            )
        day_two_round = self.post_round("daily", 2).json["round"]
        self.assertNotEqual(day_one["id"], day_two_round["id"])
        self.assertEqual(self.post_round("daily", 1).json["round"]["id"], day_one["id"])
        self.assertEqual(self.post_round("daily", 2).json["round"]["id"], day_two_round["id"])
        self.assertEqual(self.client.get("/api/practice/overview").json["recommendedDaily"]["day"], 1)

    def test_completed_daily_round_can_replay_without_more_xp(self):
        current = self.post_round("daily", 1).json["round"]
        while current["status"] == "active":
            result = self.round_answer(self.client, current)
            current = result.json["round"]
        replay = self.post_round("daily", 1).json["round"]
        result = self.round_answer(self.client, replay)
        self.assertEqual(result.json["xpAwarded"], 0)

    def test_daily_progression_locks_future_days_and_legacy_route_is_404(self):
        plan = self.client.get("/api/days").json
        self.assertEqual(plan["days"][1]["status"], "locked")
        self.assertEqual(self.post_round("daily", 7).status_code, 423)
        self.assertEqual(self.client.get("/api/days/7/questions/0").status_code, 404)

    def test_scheduled_day_uses_the_learner_creation_day_in_shanghai(self):
        scheduled_app = self.make_app(
            DATABASE=str(Path(self.workdir.name) / "schedule.db"),
            CURRENT_DATE="2026-08-10",
        )
        scheduled = scheduled_app.test_client()
        manager = scheduled_app.test_client()
        self.assertEqual(manager.post("/api/manager/session", json={"password": ADMIN_PASSWORD}).status_code, 200)
        self.assertEqual(manager.post("/api/manager/accounts", json={"nickname": "Mia", "pin": "1234"}).status_code, 201)
        with sqlite3.connect(scheduled_app.config["DATABASE"]) as connection:
            # SQLite timestamps are UTC; this is 2026-08-05 23:59 in Shanghai.
            connection.execute("UPDATE accounts SET created_at = ? WHERE nickname = ?", ("2026-08-05 15:59:00", "Mia"))
        self.login(scheduled, "Mia", "1234")

        first = scheduled.get("/api/days").json
        second = scheduled.get("/api/days").json
        overview = scheduled.get("/api/practice/overview").json

        self.assertEqual((first["scheduledDay"], second["scheduledDay"]), (6, 6))
        self.assertEqual(overview["scheduledDay"], 6)
        self.assertEqual(first["recommendedDay"], 1)

    def test_authenticated_page_routes_and_daily_progress_are_available(self):
        for route in ["/home", "/practice/daily/1", "/practice/free", "/review", "/practice/review", "/library", "/rewards"]:
            self.assertEqual(self.client.get(route).status_code, 200)
        self.assertEqual(self.client.get("/api/days").json["days"][0]["nextQuestionIndex"], 0)

    def test_phoneme_cards_use_the_validated_example_word_and_audio(self):
        cards = self.client.get("/api/library/phonemes")
        self.assertEqual(cards.status_code, 200)
        self.assertEqual(len(cards.json), 44)
        target = next(item for item in cards.json if item["phoneme"] == "ɔɪ")
        self.assertEqual((target["example"], target["exampleIpa"]), ("boy", "/bɔɪ/"))
        self.assertEqual(target["audioLabel"], "示例词 boy 的发音")


class ManagementWorkspaceTest(AppTestCase):
    def test_manager_dashboard_returns_shanghai_time_and_feedback_context(self):
        manager = self.app.test_client()
        self.assertEqual(manager.post("/api/manager/session", json={"password": ADMIN_PASSWORD}).status_code, 200)
        created = manager.post("/api/manager/accounts", json={"nickname": "Mia", "pin": "1234"})
        self.assertEqual(created.status_code, 201)
        user_id = created.json["id"]
        fresh_overview = manager.get(f"/api/manager/overview?accountId={user_id}&window=7").json
        self.assertNotIn("inactive", {item["key"] for item in fresh_overview["attention"]})
        with sqlite3.connect(self.database) as connection:
            connection.execute(
                """INSERT INTO attempts(account_id, word_id, target_phoneme, question_type, selected_answer, is_correct, training_mode, created_at)
                   VALUES (?, 'hat', 'æ', 'fill', 'hat', 0, 'daily', '2026-08-09 11:42:00')""", (user_id,)
            )
            connection.execute(
                """INSERT INTO review_items(account_id, word_id, target_phoneme, question_type, error_count)
                   VALUES (?, 'hat', 'æ', 'fill', 2)""", (user_id,)
            )
        overview = manager.get(f"/api/manager/overview?accountId={user_id}&window=7")
        self.assertEqual(overview.status_code, 200)
        payload = overview.json
        self.assertEqual((payload["window"], len(payload["series"])), (7, 7))
        self.assertEqual(payload["recentAttempts"][0]["createdAtUtc"], "2026-08-09T11:42:00Z")
        self.assertTrue(payload["recentAttempts"][0]["createdAtLocal"].endswith("+08:00"))
        self.assertEqual(payload["recentAttempts"][0]["displayTimeZone"], "Asia/Shanghai")
        self.assertIn("repeat-errors", {item["key"] for item in payload["attention"]})
        feedback = manager.post("/api/feedback", json={
            "category": "使用体验", "description": "家长看板希望看到更清楚的学习趋势。", "accountId": user_id,
        })
        self.assertEqual(feedback.status_code, 201)
        self.assertEqual(manager.get("/api/admin/feedback?status=all").status_code, 403)

    def test_admin_role_isolated_and_writes_account_audit_log(self):
        admin_app = self.make_app(
            DATABASE=str(Path(self.workdir.name) / "admin-role.db"),
            PHONICS_ROLE="admin",
            MANAGER_PASSWORD="manager-password-that-is-long",
            ADMIN_PASSWORD=ADMIN_PASSWORD,
        )
        admin = admin_app.test_client()
        self.assertEqual(admin.get("/").status_code, 404)
        self.assertEqual(admin_app.config["SESSION_COOKIE_NAME"], "sound_step_admin")
        self.assertEqual(admin.get("/admin").status_code, 200)
        self.assertEqual(admin.post("/api/admin/session", json={"password": ADMIN_PASSWORD}).status_code, 200)
        created = admin.post("/api/admin/accounts", json={"nickname": "Noah", "pin": "5678"})
        self.assertEqual(created.status_code, 201)
        user_id = created.json["id"]
        with sqlite3.connect(admin_app.config["DATABASE"]) as connection:
            connection.execute(
                "INSERT INTO feedback(category, description, contact, account_id) VALUES (?, ?, ?, ?)",
                ("技术故障", "管理员需要处理的测试反馈。", "parent@example.test", user_id),
            )
        renamed = admin.patch(f"/api/admin/accounts/{user_id}", json={"nickname": "Noah 新"})
        self.assertEqual((renamed.status_code, renamed.json["nickname"]), (200, "Noah 新"))
        self.assertEqual(admin.post(f"/api/admin/accounts/{user_id}/disable", json={"reason": "测试停用"}).json["status"], "disabled")
        self.assertEqual(admin.post(f"/api/admin/accounts/{user_id}/restore").json["status"], "active")
        feedback = admin.get("/api/admin/feedback").json["items"]
        self.assertEqual((feedback[0]["accountId"], feedback[0]["contact"]), (user_id, "parent@example.test"))
        self.assertEqual(admin.patch(f"/api/admin/feedback/{feedback[0]['id']}", json={"status": "resolved"}).status_code, 200)
        self.assertIn("管理员需要处理的测试反馈", admin.get("/api/admin/feedback.csv").data.decode("utf-8-sig"))
        self.assertEqual(admin.delete(f"/api/admin/accounts/{user_id}").status_code, 204)
        health = admin.get("/api/admin/health").json
        self.assertEqual((health["role"], health["lastBackupAtUtc"]), ("admin", None))
        with sqlite3.connect(admin_app.config["DATABASE"]) as connection:
            actions = {row[0] for row in connection.execute("SELECT action FROM admin_audit_log")}
            feedback_count = connection.execute("SELECT COUNT(*) FROM feedback WHERE account_id = ?", (user_id,)).fetchone()[0]
        self.assertTrue({"create_account", "rename_account", "disable_account", "restore_account", "delete_account"}.issubset(actions))
        self.assertEqual(feedback_count, 0)


class MigrationTest(AppTestCase):
    def test_existing_xp_level_and_practice_data_survive_schema_initialization(self):
        legacy = Path(self.workdir.name) / "legacy.db"
        with sqlite3.connect(legacy) as connection:
            connection.executescript("""
                CREATE TABLE accounts (id INTEGER PRIMARY KEY, nickname TEXT UNIQUE NOT NULL, pin_hash TEXT NOT NULL, xp INTEGER NOT NULL DEFAULT 0, level INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE attempts (id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL, word_id TEXT NOT NULL, target_phoneme TEXT NOT NULL, question_id TEXT, question_type TEXT NOT NULL, selected_answer TEXT NOT NULL, is_correct INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE xp_awards (id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL, award_key TEXT NOT NULL UNIQUE, xp INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE feedback (id INTEGER PRIMARY KEY, category TEXT NOT NULL, description TEXT NOT NULL, contact TEXT NOT NULL DEFAULT '', page TEXT NOT NULL DEFAULT '', app_version TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, resolved_at TEXT);
                CREATE TABLE practice_rounds (id TEXT PRIMARY KEY, account_id INTEGER NOT NULL, mode TEXT NOT NULL, day_number INTEGER, status TEXT NOT NULL DEFAULT 'active', current_index INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT, completed_at TEXT);
                CREATE TABLE practice_round_questions (id TEXT PRIMARY KEY, round_id TEXT NOT NULL, position INTEGER NOT NULL, public_payload TEXT NOT NULL, answer TEXT NOT NULL, word_id TEXT NOT NULL, target_phoneme TEXT NOT NULL, question_type TEXT NOT NULL, award_key TEXT NOT NULL, question_id TEXT, fill INTEGER NOT NULL DEFAULT 0, choice_explanations TEXT, review_item_id INTEGER, answered_at TEXT, selected_answer TEXT, is_correct INTEGER, xp_awarded INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE review_items (id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL, word_id TEXT NOT NULL, target_phoneme TEXT NOT NULL, question_type TEXT NOT NULL, error_count INTEGER NOT NULL DEFAULT 1, consecutive_correct INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending', review_cycle INTEGER NOT NULL DEFAULT 1, last_error_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, mastered_at TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            """)
            connection.execute("INSERT INTO accounts(nickname, pin_hash, xp, level) VALUES (?, ?, ?, ?)", ("Mia", "salt$digest", 250, 1))
            connection.execute("INSERT INTO xp_awards(account_id, award_key, xp) VALUES (1, 'daily:legacy-question', 10)")
            connection.execute("INSERT INTO attempts(account_id, word_id, target_phoneme, question_id, question_type, selected_answer, is_correct) VALUES (1, 'hat', 'æ', 'legacy-question', 'fill', 'hat', 1)")
            connection.execute("INSERT INTO feedback(category, description) VALUES ('技术故障', '旧反馈记录')")
            connection.execute("INSERT INTO practice_rounds(id, account_id, mode, day_number, total) VALUES ('legacy-round', 1, 'daily', 1, 1)")
            connection.execute("INSERT INTO practice_round_questions(id, round_id, position, public_payload, answer, word_id, target_phoneme, question_type, award_key, question_id) VALUES ('legacy-question-row', 'legacy-round', 0, '{}', 'hat', 'hat', 'æ', 'fill', 'daily:legacy-question', 'legacy-question')")
            connection.execute("INSERT INTO review_items(account_id, word_id, target_phoneme, question_type) VALUES (1, 'hat', 'æ', 'fill')")
        app = self.make_app(DATABASE=str(legacy))
        with sqlite3.connect(legacy) as connection:
            xp, level = connection.execute("SELECT xp, level FROM accounts WHERE nickname = 'Mia'").fetchone()
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            preserved = {
                "xp_award": connection.execute("SELECT xp FROM xp_awards WHERE award_key = 'daily:legacy-question'").fetchone()[0],
                "attempt": connection.execute("SELECT selected_answer FROM attempts WHERE question_id = 'legacy-question'").fetchone()[0],
                "feedback": connection.execute("SELECT description FROM feedback").fetchone()[0],
                "round": connection.execute("SELECT id FROM practice_rounds").fetchone(),
                "round_question": connection.execute("SELECT answer FROM practice_round_questions").fetchone(),
                "review": connection.execute("SELECT status FROM review_items").fetchone()[0],
            }
        self.assertEqual((xp, level), (250, 3))
        self.assertTrue({"practice_rounds", "practice_round_questions", "review_items"}.issubset(tables))
        self.assertEqual(preserved, {"xp_award": 10, "attempt": "hat", "feedback": "旧反馈记录", "round": None, "round_question": None, "review": "pending"})
        self.assertEqual(app.config["DATABASE"], str(legacy))


if __name__ == "__main__":
    unittest.main()
