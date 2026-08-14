import atexit
import hashlib
import csv
import io
import json
import os
import random
import re
import secrets
import sqlite3
import time
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, Response, jsonify, redirect, render_template, request, send_from_directory, session
from flask_limiter import Limiter
from scripts.database_utils import acquire_database_lock, release_database_lock


ROOT = Path(__file__).parent
VOWELS = {"iː", "ɪ", "e", "æ", "ʌ", "ɒ", "uː", "ʊ", "ɑː", "ɔː", "ɜː", "ə", "eɪ", "aɪ", "ɔɪ", "aʊ", "əʊ", "ɪə", "eə", "ʊə"}
LEVELS = [
    (0, "起步学员"), (100, "听音学徒"), (250, "辨音能手"), (500, "音标探索家"),
    (900, "发音小专家"), (1400, "音素收藏家"), (2000, "声音领航员"), (3000, "音标小大师"),
]
STICKERS = [
    ("first-correct", "开门红", "答对第 1 道有效练习", "award", 1),
    ("warm-up", "十题热身", "答对 10 道有效练习", "award", 10),
    ("steady", "五十题坚持", "答对 50 道有效练习", "award", 50),
    ("century", "百题挑战", "答对 100 道有效练习", "award", 100),
    ("day-1", "第一站", "完成任意 1 天课程", "day", 1),
    ("day-3", "三天同行", "完成 3 天课程", "day", 3),
    ("day-5", "半程星光", "完成 5 天课程", "day", 5),
    ("day-10", "十日终点", "完成全部 10 天课程", "day", 10),
    ("sound-5", "音素萌芽", "掌握 5 个音素", "mastery", 5),
    ("sound-15", "辨音花园", "掌握 15 个音素", "mastery", 15),
    ("sound-30", "声音地图", "掌握 30 个音素", "mastery", 30),
    ("sound-44", "全音收藏", "掌握全部 44 个音素", "mastery", 44),
]
FEEDBACK_CATEGORIES = {"使用体验", "内容问题", "技术故障", "其他"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
PARENT_SESSION_TTL = 20 * 60
DISPLAY_TIMEZONE = ZoneInfo("Asia/Shanghai")
ROLE_LEARNER = "learner"
ROLE_ADMIN = "admin"
PRACTICE_CONTENT_FORMAT_VERSION = "2"


def parse_bool(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def create_app(test_config=None):
    app = Flask(__name__)
    environment = os.environ.get("PHONICS_ENV", "development").strip().lower()
    configured_secret = os.environ.get("PHONICS_SECRET")
    configured_manager_password = os.environ.get("PHONICS_MANAGER_PASSWORD")
    configured_admin_password = os.environ.get("PHONICS_ADMIN_PASSWORD")
    configured_cookie_secure = os.environ.get("PHONICS_SESSION_COOKIE_SECURE")
    configured_role = os.environ.get("PHONICS_ROLE", ROLE_LEARNER).strip().lower()
    legacy_pin = os.environ.get("PHONICS_ADMIN_PIN") or os.environ.get("ADMIN_PIN") or ""
    app.config.from_mapping(
        PHONICS_ENV=environment,
        PHONICS_ROLE=configured_role if configured_role in {ROLE_LEARNER, ROLE_ADMIN} else ROLE_LEARNER,
        SECRET_KEY=configured_secret or secrets.token_urlsafe(32),
        DATABASE=os.environ.get("PHONICS_DATABASE") or str(ROOT / "data" / "phonics.db"),
        WORDS_FILE=str(ROOT / "data" / "words.json"),
        DAILY_SETS_FILE=str(ROOT / "data" / "daily_sets.json"),
        PHONEME_EXAMPLES_FILE=str(ROOT / "data" / "phoneme_examples.json"),
        PHONEME_AUDIO_SOURCES_FILE=str(ROOT / "data" / "phoneme_audio_sources.json"),
        AUDIO_FOLDER=str(ROOT / "static" / "audio"),
        MANAGER_PASSWORD=configured_manager_password or legacy_pin,
        ADMIN_PASSWORD=configured_admin_password or legacy_pin,
        SESSION_COOKIE_NAME=("sound_step_admin" if configured_role == ROLE_ADMIN else "sound_step_manager"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=parse_bool(configured_cookie_secure, default=environment == "production"),
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=32 * 1024,
        PRACTICE_CONTENT_FORMAT_VERSION=PRACTICE_CONTENT_FORMAT_VERSION,
    )
    if test_config:
        app.config.update(test_config)
        if "MANAGER_PASSWORD" not in test_config and not configured_manager_password:
            app.config["MANAGER_PASSWORD"] = test_config.get("ADMIN_PASSWORD") or configured_admin_password or app.config["MANAGER_PASSWORD"]
    if app.config.get("PHONICS_ROLE") not in {ROLE_LEARNER, ROLE_ADMIN}:
        app.config["PHONICS_ROLE"] = ROLE_LEARNER
    app.config["SESSION_COOKIE_NAME"] = "sound_step_admin" if app.config["PHONICS_ROLE"] == ROLE_ADMIN else "sound_step_manager"

    production = str(app.config.get("PHONICS_ENV", "development")).lower() == "production"
    if production:
        secret_is_configured = bool(configured_secret) if not test_config or "SECRET_KEY" not in test_config else True
        if not secret_is_configured or not isinstance(app.config["SECRET_KEY"], str) or len(app.config["SECRET_KEY"].encode("utf-8")) < 32:
            raise RuntimeError("生产环境必须设置至少 32 字节的 PHONICS_SECRET。")
        admin_password_is_configured = bool(configured_admin_password) if not test_config or "ADMIN_PASSWORD" not in test_config else True
        if not admin_password_is_configured or not isinstance(app.config["ADMIN_PASSWORD"], str) or len(app.config["ADMIN_PASSWORD"]) < 16:
            raise RuntimeError("生产环境必须设置至少 16 个字符的 PHONICS_ADMIN_PASSWORD。")
        manager_password_is_configured = bool(configured_manager_password) if not test_config or "MANAGER_PASSWORD" not in test_config else True
        if not manager_password_is_configured and not test_config:
            raise RuntimeError("生产环境必须设置至少 16 个字符的 PHONICS_MANAGER_PASSWORD。")
        if not isinstance(app.config["MANAGER_PASSWORD"], str) or len(app.config["MANAGER_PASSWORD"]) < 16:
            raise RuntimeError("生产环境必须设置至少 16 个字符的 PHONICS_MANAGER_PASSWORD。")
        if not app.config["SESSION_COOKIE_SECURE"]:
            raise RuntimeError("生产环境必须启用 PHONICS_SESSION_COOKIE_SECURE。")

    content_cache = {}

    def practice_content_version():
        configured = app.config.get("PRACTICE_CONTENT_VERSION")
        if configured:
            return str(configured)
        digest = hashlib.sha256()
        digest.update(f"question-format:{app.config['PRACTICE_CONTENT_FORMAT_VERSION']}\n".encode("utf-8"))
        for config_key in ("WORDS_FILE", "DAILY_SETS_FILE"):
            path = Path(app.config[config_key])
            digest.update(f"{config_key}:{path.name}\n".encode("utf-8"))
            digest.update(path.read_bytes())
        return digest.hexdigest()

    current_practice_content_version = practice_content_version()
    app.config["PRACTICE_CONTENT_VERSION"] = current_practice_content_version

    def rate_limit_key():
        forwarded = request.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip()
        return forwarded or request.remote_addr or "unknown"

    limiter = Limiter(
        key_func=rate_limit_key,
        app=app,
        storage_uri=app.config.get("RATELIMIT_STORAGE_URI", "memory://"),
        default_limits=[],
    )

    @app.before_request
    @limiter.limit("120 per minute", exempt_when=lambda: not request.path.startswith("/api/"))
    def enforce_api_rate_limit():
        return None

    def csrf_token():
        token = session.get("csrf_token")
        if not token:
            token = secrets.token_urlsafe(32)
            session["csrf_token"] = token
        return token

    @app.context_processor
    def inject_csrf_token():
        return {"csrf_token": csrf_token()}

    @app.before_request
    def validate_csrf():
        if request.method in UNSAFE_METHODS and request.path.startswith("/api/"):
            expected = session.get("csrf_token")
            supplied = request.headers.get("X-CSRF-Token", "")
            if not expected or not supplied or not secrets.compare_digest(str(supplied), str(expected)):
                return jsonify(error="请求验证失败，请刷新页面后重试。"), 403
        return None

    @app.before_request
    def enforce_service_role():
        path = request.path
        if role() == ROLE_ADMIN:
            learner_prefixes = ("/api/login", "/api/logout", "/api/me", "/api/stats", "/api/answers", "/api/practice", "/api/review-items", "/api/library", "/api/rewards")
            learner_pages = ("/", "/home", "/parent", "/practice", "/review", "/library", "/rewards")
            if path in learner_pages or path.startswith(learner_prefixes) or path.startswith("/api/manager"):
                return error_response(404, "页面没有找到", "这个入口不属于当前服务。", "not_found")
        elif path == "/admin" or path.startswith("/api/admin/health"):
            return error_response(404, "页面没有找到", "这个入口不属于当前服务。", "not_found")
        return None

    def ensure_database_lock():
        handle = acquire_database_lock(
            app.config["DATABASE"],
            "数据库正在被另一个 Sound Step 进程使用。",
            shared=parse_bool(os.environ.get("PHONICS_SHARED_DATABASE_LOCK"), default=False),
        )
        app.extensions["database_lock_handle"] = handle
        atexit.register(release_database_lock, handle)

    def db():
        connection = sqlite3.connect(app.config["DATABASE"])
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def table_columns(connection, table):
        return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}

    def init_db():
        Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
        with db() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY, nickname TEXT UNIQUE NOT NULL,
                    pin_hash TEXT NOT NULL, xp INTEGER NOT NULL DEFAULT 0,
                    level INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'disabled')),
                    disabled_at TEXT, disabled_reason TEXT
                );
                CREATE TABLE IF NOT EXISTS attempts (
                    id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL,
                    word_id TEXT NOT NULL, target_phoneme TEXT NOT NULL,
                    question_id TEXT, question_type TEXT NOT NULL, selected_answer TEXT NOT NULL,
                    is_correct INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(account_id) REFERENCES accounts(id)
                );
                CREATE TABLE IF NOT EXISTS xp_awards (
                    id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL, award_key TEXT NOT NULL,
                    xp INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(account_id, award_key), FOREIGN KEY(account_id) REFERENCES accounts(id)
                );
                CREATE TABLE IF NOT EXISTS account_stickers (
                    account_id INTEGER NOT NULL, sticker_id TEXT NOT NULL,
                    unlocked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY(account_id, sticker_id), FOREIGN KEY(account_id) REFERENCES accounts(id)
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    id INTEGER PRIMARY KEY,
                    category TEXT NOT NULL,
                    description TEXT NOT NULL,
                    contact TEXT NOT NULL DEFAULT '',
                    page TEXT NOT NULL DEFAULT '',
                    app_version TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'learner',
                    account_id INTEGER,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    resolved_at TEXT
                );
                CREATE TABLE IF NOT EXISTS admin_audit_log (
                    id INTEGER PRIMARY KEY,
                    actor_role TEXT NOT NULL,
                    action TEXT NOT NULL,
                    account_id INTEGER,
                    feedback_id INTEGER,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS admin_audit_created_index ON admin_audit_log(created_at DESC);
                CREATE TABLE IF NOT EXISTS practice_rounds (
                    id TEXT PRIMARY KEY,
                    account_id INTEGER NOT NULL,
                    mode TEXT NOT NULL CHECK(mode IN ('daily', 'free', 'review')),
                    day_number INTEGER,
                    content_version TEXT,
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'complete')),
                    current_index INTEGER NOT NULL DEFAULT 0,
                    total INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT,
                    completed_at TEXT,
                    FOREIGN KEY(account_id) REFERENCES accounts(id)
                );
                CREATE INDEX IF NOT EXISTS practice_rounds_active_index
                    ON practice_rounds(account_id, mode, status, created_at DESC);
                CREATE TABLE IF NOT EXISTS practice_round_questions (
                    id TEXT PRIMARY KEY,
                    round_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    public_payload TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    word_id TEXT NOT NULL,
                    target_phoneme TEXT NOT NULL,
                    question_type TEXT NOT NULL,
                    award_key TEXT NOT NULL,
                    question_id TEXT,
                    fill INTEGER NOT NULL DEFAULT 0,
                    choice_explanations TEXT,
                    review_item_id INTEGER,
                    answered_at TEXT,
                    selected_answer TEXT,
                    is_correct INTEGER,
                    xp_awarded INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(round_id) REFERENCES practice_rounds(id),
                    UNIQUE(round_id, position)
                );
                CREATE TABLE IF NOT EXISTS review_items (
                    id INTEGER PRIMARY KEY,
                    account_id INTEGER NOT NULL,
                    word_id TEXT NOT NULL,
                    target_phoneme TEXT NOT NULL,
                    question_type TEXT NOT NULL,
                    error_count INTEGER NOT NULL DEFAULT 1,
                    consecutive_correct INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'mastered')),
                    review_cycle INTEGER NOT NULL DEFAULT 1,
                    last_error_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    mastered_at TEXT,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(account_id, word_id, target_phoneme, question_type),
                    FOREIGN KEY(account_id) REFERENCES accounts(id)
                );
                CREATE INDEX IF NOT EXISTS review_items_pending_index
                    ON review_items(account_id, status, last_error_at DESC, error_count DESC);
            """)
            columns = table_columns(connection, "attempts")
            account_columns = table_columns(connection, "accounts")
            if "status" not in account_columns:
                connection.execute("ALTER TABLE accounts ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
            if "disabled_at" not in account_columns:
                connection.execute("ALTER TABLE accounts ADD COLUMN disabled_at TEXT")
            if "disabled_reason" not in account_columns:
                connection.execute("ALTER TABLE accounts ADD COLUMN disabled_reason TEXT")
            feedback_columns = table_columns(connection, "feedback")
            if "source" not in feedback_columns:
                connection.execute("ALTER TABLE feedback ADD COLUMN source TEXT NOT NULL DEFAULT 'learner'")
            if "account_id" not in feedback_columns:
                connection.execute("ALTER TABLE feedback ADD COLUMN account_id INTEGER")
            connection.execute("CREATE INDEX IF NOT EXISTS feedback_account_index ON feedback(account_id, created_at DESC)")
            if "question_id" not in columns:
                connection.execute("ALTER TABLE attempts ADD COLUMN question_id TEXT")
            if "training_mode" not in columns:
                connection.execute("ALTER TABLE attempts ADD COLUMN training_mode TEXT NOT NULL DEFAULT 'legacy'")
            round_columns = table_columns(connection, "practice_rounds")
            if "updated_at" not in round_columns:
                connection.execute("ALTER TABLE practice_rounds ADD COLUMN updated_at TEXT")
            if "content_version" not in round_columns:
                connection.execute("ALTER TABLE practice_rounds ADD COLUMN content_version TEXT")
            connection.execute("UPDATE practice_rounds SET updated_at = COALESCE(updated_at, created_at)")
            round_question_columns = table_columns(connection, "practice_round_questions")
            if "xp_awarded" not in round_question_columns:
                connection.execute("ALTER TABLE practice_round_questions ADD COLUMN xp_awarded INTEGER NOT NULL DEFAULT 0")
            connection.execute("DROP INDEX IF EXISTS practice_rounds_active_index")
            connection.execute(
                """CREATE INDEX IF NOT EXISTS practice_rounds_active_index
                   ON practice_rounds(account_id, mode, day_number, status, updated_at DESC, created_at DESC)"""
            )
            stale_round_ids = [row[0] for row in connection.execute(
                """SELECT id FROM practice_rounds
                   WHERE status = 'active' AND (content_version IS NULL OR content_version != ?)""",
                (current_practice_content_version,),
            )]
            if stale_round_ids:
                placeholders = ",".join("?" for _ in stale_round_ids)
                connection.execute(
                    f"DELETE FROM practice_round_questions WHERE round_id IN ({placeholders})",
                    stale_round_ids,
                )
                connection.execute(
                    f"DELETE FROM practice_rounds WHERE id IN ({placeholders})",
                    stale_round_ids,
                )
            # Existing daily answers already contributed XP in prior releases. Record them
            # as zero-value awards so a replay cannot grant XP a second time.
            connection.execute("""
                INSERT OR IGNORE INTO xp_awards(account_id, award_key, xp)
                SELECT account_id, 'daily:' || question_id, 0 FROM attempts
                WHERE is_correct = 1 AND question_id IS NOT NULL
            """)
            for account in connection.execute("SELECT id, xp FROM accounts"):
                connection.execute("UPDATE accounts SET level = ? WHERE id = ?", (level_for(account["xp"])["level"], account["id"]))

    def words():
        if "words" not in content_cache:
            with open(app.config["WORDS_FILE"], encoding="utf-8") as file:
                content_cache["words"] = json.load(file)
        return content_cache["words"]

    def daily_sets():
        if "daily_sets" not in content_cache:
            with open(app.config["DAILY_SETS_FILE"], encoding="utf-8") as file:
                content_cache["daily_sets"] = json.load(file)
        return content_cache["daily_sets"]

    def phoneme_examples():
        if "phoneme_examples" not in content_cache:
            with open(app.config["PHONEME_EXAMPLES_FILE"], encoding="utf-8") as file:
                content_cache["phoneme_examples"] = json.load(file)
        return content_cache["phoneme_examples"]

    def phoneme_audio_sources():
        if "phoneme_audio_sources" not in content_cache:
            with open(app.config["PHONEME_AUDIO_SOURCES_FILE"], encoding="utf-8") as file:
                content_cache["phoneme_audio_sources"] = json.load(file)
        return content_cache["phoneme_audio_sources"]

    def level_for(xp):
        index = max(index for index, (threshold, _) in enumerate(LEVELS) if xp >= threshold)
        threshold, title = LEVELS[index]
        next_threshold = LEVELS[index + 1][0] if index + 1 < len(LEVELS) else None
        return {"level": index + 1, "title": title, "threshold": threshold, "nextThreshold": next_threshold,
                "remainingXp": max(0, next_threshold - xp) if next_threshold else 0}

    def pin_hash(pin, salt=None):
        salt = salt or secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 120000).hex()
        return f"{salt}${digest}"

    def pin_matches(pin, stored):
        salt, _ = stored.split("$", 1)
        return secrets.compare_digest(pin_hash(pin, salt), stored)

    def valid_pin(pin):
        return isinstance(pin, str) and len(pin) == 4 and pin.isdigit()

    def account_id():
        return session.get("account_id")

    def role():
        return app.config.get("PHONICS_ROLE", ROLE_LEARNER)

    def parse_db_timestamp(value):
        if not value:
            return None
        text = str(value).strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
            except ValueError:
                return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)

    def timestamp_payload(value):
        utc_value = parse_db_timestamp(value)
        if not utc_value:
            return {"createdAtUtc": None, "createdAtLocal": None, "displayTimeZone": "Asia/Shanghai"}
        local_value = utc_value.astimezone(DISPLAY_TIMEZONE)
        return {
            "createdAtUtc": utc_value.isoformat().replace("+00:00", "Z"),
            "createdAtLocal": local_value.isoformat(),
            "displayTimeZone": "Asia/Shanghai",
        }

    def current_course_date():
        configured_date = app.config.get("CURRENT_DATE")
        if configured_date:
            return date.fromisoformat(str(configured_date))
        return datetime.now(DISPLAY_TIMEZONE).date()

    def require_account():
        user_id = account_id()
        if not user_id:
            return None, (jsonify(error="请先进入学习者账户。"), 401)
        with db() as connection:
            exists = connection.execute("SELECT 1 FROM accounts WHERE id = ? AND status = 'active'", (user_id,)).fetchone()
        if not exists:
            session.clear()
            return None, (jsonify(error="请先进入学习者账户。"), 401)
        return user_id, None

    def parent_session_active():
        verified_at = session.get("parent_verified_at")
        try:
            return bool(verified_at) and time.time() - float(verified_at) <= PARENT_SESSION_TTL
        except (TypeError, ValueError):
            return False

    def admin_session_active():
        verified_at = session.get("admin_verified_at")
        try:
            return bool(verified_at) and time.time() - float(verified_at) <= PARENT_SESSION_TTL
        except (TypeError, ValueError):
            return False

    def require_parent():
        active = admin_session_active() if role() == ROLE_ADMIN else parent_session_active()
        if not active:
            session.pop("parent_verified_at", None)
            session.pop("admin_verified_at", None)
            return None, (jsonify(error="请先通过管理验证。"), 403)
        return True, None

    def require_manager():
        if role() != ROLE_LEARNER or not parent_session_active():
            session.pop("parent_verified_at", None)
            return None, (jsonify(error="请先通过家长或老师管理验证。"), 403)
        return True, None

    def require_admin():
        if role() != ROLE_ADMIN or not admin_session_active():
            session.pop("admin_verified_at", None)
            return None, (jsonify(error="请先通过开发者管理员验证。"), 403)
        return True, None

    def audit(action, account_id_value=None, feedback_id=None, detail=""):
        with db() as connection:
            connection.execute(
                "INSERT INTO admin_audit_log(actor_role, action, account_id, feedback_id, detail) VALUES (?, ?, ?, ?, ?)",
                (ROLE_ADMIN if role() == ROLE_ADMIN else "manager", action, account_id_value, feedback_id, detail[:500]),
            )

    def audio_url(asset):
        return f"/audio/{asset}" if asset else None

    def all_phonemes():
        return sorted({sound for item in words() for sound in item["phonemes"]})

    def free_word_ids():
        if "free_word_ids" in content_cache:
            return content_cache["free_word_ids"]
        used = set()
        for day in daily_sets()["days"]:
            for question in day["questions"]:
                if question.get("wordId"):
                    used.add(question["wordId"])
                for choice in question.get("choices", []):
                    if isinstance(choice, dict) and choice.get("wordId"):
                        used.add(choice["wordId"])
                    elif isinstance(choice, str):
                        used.add(choice)
        content_cache["free_word_ids"] = {word["id"] for word in words()} - used
        return content_cache["free_word_ids"]

    def phoneme_audio(sound):
        entry = phoneme_audio_sources()["phonemes"].get(sound, {})
        example = entry.get("exampleWord") or phoneme_example(sound)
        is_isolated = entry.get("type") == "isolated"
        return {
            "audioUrl": audio_url(entry.get("asset")),
            "audioType": entry.get("type", "exemplar"),
            "audioLabel": "独立音素发音" if is_isolated else f"示例词 {example} 的发音",
            "audioNote": "独立音素发音" if is_isolated else f"这是示例词 {example} 的完整单词发音，不是单独的 /{sound}/ 录音。",
            "exampleWord": example,
            "attribution": entry.get("attribution", ""),
        }

    def daily_question_bundle(day_number, question_index):
        plan = daily_sets()
        day = next((item for item in plan["days"] if item["day"] == day_number), None)
        if not day or not 0 <= question_index < len(day["questions"]):
            return None
        source = day["questions"][question_index]
        word_map = {word["id"]: word for word in words()}
        payload = {key: value for key, value in source.items() if key not in {"answer", "answerPhoneme"}}
        word_id = source.get("wordId", source["answer"])
        target = ""
        choice_explanations = None
        if source["type"] == "odd_one_out":
            payload["choices"] = [{"id": choice["wordId"], "label": word_map[choice["wordId"]]["word"],
                                   "audioUrl": audio_url(word_map[choice["wordId"]].get("audio"))} for choice in source["choices"]]
            prompt_phoneme = source["phoneme"]
            payload["prompt"] = odd_one_out_prompt(prompt_phoneme)
            target = source["answerPhoneme"]
            choice_explanations = [{"id": choice["wordId"], "label": word_map[choice["wordId"]]["word"],
                                    "phoneme": source["answerPhoneme"] if choice["wordId"] == source["answer"] else source["phoneme"]}
                                   for choice in source["choices"]]
        elif source["type"] == "phoneme_to_word":
            payload["choices"] = [{"id": item, "label": word_map[item]["word"], "audioUrl": audio_url(word_map[item].get("audio"))} for item in source["choices"]]
            target = source["phoneme"]
            audio = phoneme_audio(target)
            payload.update(phonemeAudioUrl=audio["audioUrl"], phonemeAudioType=audio["audioType"],
                           phonemeAudioLabel=audio["audioLabel"], phonemeAudioNote=audio["audioNote"])
        else:
            word = word_map[source["wordId"]]
            target = word["targets"][0]
            payload.update(word=word["word"], ipa=word["ipa"], audioUrl=audio_url(word.get("audio")))
        payload["trainingMode"] = "daily"
        return payload, {
            "answer": source["answer"], "wordId": word_id, "target": target,
            "questionType": source["type"], "trainingMode": "daily",
            "awardKey": f"daily:{source['id']}", "questionId": source["id"],
            "fill": source["type"] == "fill", "choiceExplanations": choice_explanations,
        }

    def phoneme_example(sound):
        return phoneme_examples().get(sound)

    def odd_one_out_prompt(phoneme):
        return f"听三个单词，辨别 /{phoneme}/ 音，选出发音不同的一项。"

    def free_question_bundle(question_type, used_ids):
        available_ids = free_word_ids()
        word_list = [item for item in words() if item["id"] in available_ids]
        pool = [item for item in word_list if item["id"] not in used_ids]
        if len(pool) < 3:
            return None
        payload = {"id": secrets.token_urlsafe(12), "type": question_type, "trainingMode": "free"}
        word = None
        target = None
        answer = None
        fill = question_type == "fill"
        choice_explanations = None
        if question_type == "odd_one_out":
            targets = list({sound for item in word_list for sound in (item.get("targets") or item["phonemes"])})
            random.shuffle(targets)
            for candidate_target in targets:
                same = [item for item in word_list if candidate_target in item["phonemes"]]
                odd = [item for item in pool if candidate_target not in item["phonemes"]]
                if len(same) >= 2 and odd:
                    target = candidate_target
                    word = random.choice(odd)
                    selected = random.sample(same, 2) + [word]
                    break
            if not word:
                return None
            random.shuffle(selected)
            choice_explanations = [{"id": item["id"], "label": item["word"],
                                    "phoneme": target if target in item["phonemes"] else random.choice(item["phonemes"])} for item in selected]
            payload.update(prompt=odd_one_out_prompt(target), choices=[{
                "id": item["id"], "label": item["word"], "audioUrl": audio_url(item.get("audio")),
            } for item in selected])
            answer = word["id"]
        elif question_type == "phoneme_to_word":
            candidates = pool[:]
            random.shuffle(candidates)
            for candidate in candidates:
                sounds = list(candidate.get("targets") or candidate["phonemes"])
                random.shuffle(sounds)
                candidate_target = next(
                    (sound for sound in sounds if sum(sound not in item["phonemes"] for item in word_list) >= 2),
                    None,
                )
                if candidate_target:
                    word, target = candidate, candidate_target
                    break
            if not word:
                return None
            wrong = [item for item in word_list if target not in item["phonemes"]]
            selected = random.sample(wrong, 2) + [word]
            random.shuffle(selected)
            audio = phoneme_audio(target)
            payload.update(prompt="听一听，选出含有这个音的单词", phoneme=target,
                           phonemeAudioUrl=audio["audioUrl"], phonemeAudioType=audio["audioType"],
                           phonemeAudioLabel=audio["audioLabel"], phonemeAudioNote=audio["audioNote"],
                           choices=[{"id": item["id"], "label": item["word"], "audioUrl": audio_url(item.get("audio"))} for item in selected])
            answer = word["id"]
        else:
            word = random.choice(pool)
            target = random.choice(word.get("targets") or word["phonemes"])
            direction = random.choice(["ipa_to_word", "word_to_ipa"])
            answer = word["word"] if direction == "ipa_to_word" else word["ipa"]
            payload.update(direction=direction, prompt=f"根据音标写单词：{word['ipa']}" if direction == "ipa_to_word" else f"根据单词写音标：{word['word']}",
                           word=word["word"], ipa=word["ipa"], audioUrl=audio_url(word.get("audio")))
        payload["wordId"] = word["id"]
        award_key = f"free:{word['id']}:{date.today().isoformat()}"
        return payload, {
            "answer": answer, "wordId": word["id"], "target": target, "questionType": question_type,
            "trainingMode": "free", "awardKey": award_key, "questionId": None, "fill": fill,
            "choiceExplanations": choice_explanations,
        }

    def validate_phoneme_examples():
        word_map = {item["word"].lower(): item for item in words()}
        examples = phoneme_examples()
        sources = phoneme_audio_sources()["phonemes"]
        errors = []
        for sound in all_phonemes():
            example = examples.get(sound)
            source = sources.get(sound, {})
            word = word_map.get((example or "").lower())
            if not example or not word:
                errors.append(f"/{sound}/ 缺少有效示例词")
            elif sound not in word["phonemes"]:
                errors.append(f"/{sound}/ 的示例词 {example} 不包含该音素")
            elif source.get("exampleWord") != example:
                errors.append(f"/{sound}/ 的示例词与音频来源不一致")
            elif not source.get("asset") or not (Path(app.config["AUDIO_FOLDER"]) / source["asset"]).is_file():
                errors.append(f"/{sound}/ 缺少示例音频")
        if errors:
            raise ValueError("音素示例数据无效：" + "；".join(errors))

    def public_question(row):
        payload = json.loads(row["public_payload"])
        payload["id"] = row["id"]
        return payload

    def round_summary(connection, row, include_question=True):
        summary = {
            "id": row["id"], "mode": row["mode"], "day": row["day_number"], "status": row["status"],
            "currentIndex": row["current_index"], "total": row["total"],
        }
        if include_question and row["status"] == "active":
            question = connection.execute(
                "SELECT * FROM practice_round_questions WHERE round_id = ? AND position = ?", (row["id"], row["current_index"])
            ).fetchone()
            if question:
                summary["question"] = public_question(question)
        if row["status"] == "complete":
            summary["completion"] = round_completion(connection, row)
        return summary

    def active_round(connection, user_id, mode, day_number=None):
        if mode == "daily":
            return connection.execute(
                """SELECT * FROM practice_rounds
                   WHERE account_id = ? AND mode = 'daily' AND day_number = ? AND status = 'active'
                   ORDER BY COALESCE(updated_at, created_at) DESC, created_at DESC LIMIT 1""",
                (user_id, day_number),
            ).fetchone()
        return connection.execute(
            """SELECT * FROM practice_rounds WHERE account_id = ? AND mode = ? AND status = 'active'
               ORDER BY COALESCE(updated_at, created_at) DESC, created_at DESC LIMIT 1""", (user_id, mode)
        ).fetchone()

    def daily_progress(connection, user_id):
        plan = daily_sets()
        account = connection.execute("SELECT created_at FROM accounts WHERE id = ?", (user_id,)).fetchone()
        created_at = parse_db_timestamp(account["created_at"]) if account else None
        anchor_date = created_at.astimezone(DISPLAY_TIMEZONE).date() if created_at else current_course_date()
        scheduled_day = min(len(plan["days"]), max(1, (current_course_date() - anchor_date).days + 1))
        completed_question_ids = {
            row[0] for row in connection.execute(
                "SELECT DISTINCT question_id FROM attempts WHERE account_id = ? AND question_id IS NOT NULL",
                (user_id,),
            )
        }
        round_rows = connection.execute(
            """SELECT * FROM practice_rounds WHERE account_id = ? AND mode = 'daily'
               ORDER BY day_number, COALESCE(updated_at, created_at) DESC, created_at DESC""",
            (user_id,),
        ).fetchall()
        started_days = {row["day_number"] for row in round_rows if row["day_number"] is not None}
        active_by_day = {}
        for row in round_rows:
            if row["status"] == "active" and row["day_number"] not in active_by_day:
                active_by_day[row["day_number"]] = row

        result = []
        previous_complete = True
        for day in plan["days"]:
            day_number = day["day"]
            question_ids = [question["id"] for question in day["questions"]]
            completed_count = sum(question_id in completed_question_ids for question_id in question_ids)
            completed = completed_count == len(question_ids)
            started = day_number in started_days or completed_count > 0
            unlocked = previous_complete or started
            unanswered = next(
                (index for index, question_id in enumerate(question_ids) if question_id not in completed_question_ids),
                None,
            )
            active = active_by_day.get(day_number)
            resume_index = active["current_index"] if active else unanswered
            if completed:
                status = "completed"
            elif started:
                status = "in_progress"
            elif unlocked:
                status = "available"
            else:
                status = "locked"
            blocking_day = next((item["day"] for item in result if not item["completed"]), None)
            result.append({
                "day": day_number,
                "questionCount": len(question_ids),
                "completedCount": completed_count,
                "nextQuestionIndex": unanswered,
                "resumeIndex": resume_index,
                "started": started,
                "completed": completed,
                "unlocked": unlocked,
                "status": status,
                "lockedReason": f"完成第 {blocking_day} 天后解锁" if not unlocked and blocking_day else None,
            })
            previous_complete = previous_complete and completed

        started_incomplete = [item for item in result if item["started"] and not item["completed"]]
        if started_incomplete:
            recommended = min(started_incomplete, key=lambda item: item["day"])
        else:
            recommended = next((item for item in result if item["unlocked"] and not item["completed"]), result[-1])
        return result, recommended["day"], active_by_day, scheduled_day

    def round_completion(connection, row):
        aggregate = connection.execute(
            """SELECT COUNT(*) AS answered, COALESCE(SUM(CASE WHEN is_correct = 1 THEN 1 ELSE 0 END), 0) AS correct,
                      COALESCE(SUM(xp_awarded), 0) AS xp
               FROM practice_round_questions WHERE round_id = ? AND answered_at IS NOT NULL""",
            (row["id"],),
        ).fetchone()
        account = connection.execute("SELECT xp FROM accounts WHERE id = ?", (row["account_id"],)).fetchone()
        pending = connection.execute(
            "SELECT COUNT(*) FROM review_items WHERE account_id = ? AND status = 'pending'", (row["account_id"],)
        ).fetchone()[0]
        total = row["total"]
        correct = aggregate["correct"]
        completion = {
            "correctCount": correct,
            "wrongCount": max(0, total - correct),
            "total": total,
            "accuracy": round(correct / total * 100) if total else 0,
            "xpEarned": aggregate["xp"],
            "totalXp": account["xp"] if account else 0,
            "pendingReviewCount": pending,
            "nextDay": None,
            "nextDayUnlocked": False,
        }
        if row["mode"] == "daily" and row["day_number"] < len(daily_sets()["days"]):
            days, _, _, _ = daily_progress(connection, row["account_id"])
            next_day = next((item for item in days if item["day"] == row["day_number"] + 1), None)
            if next_day:
                completion["nextDay"] = next_day["day"]
                completion["nextDayUnlocked"] = next_day["unlocked"]
        return completion

    def persist_round_question(connection, round_id, position, payload, private, review_item_id=None):
        question_id = secrets.token_urlsafe(16)
        public = dict(payload)
        public.pop("id", None)
        connection.execute(
            """INSERT INTO practice_round_questions
               (id, round_id, position, public_payload, answer, word_id, target_phoneme, question_type,
                award_key, question_id, fill, choice_explanations, review_item_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (question_id, round_id, position, json.dumps(public, ensure_ascii=False), private["answer"], private["wordId"],
             private["target"], private["questionType"], private["awardKey"], private["questionId"],
             int(private["fill"]), json.dumps(private["choiceExplanations"], ensure_ascii=False), review_item_id),
        )

    def review_question_bundle(item):
        word_map = {word["id"]: word for word in words()}
        word = word_map.get(item["word_id"])
        if not word:
            return None
        target = item["target_phoneme"]
        wrong = [candidate for candidate in words() if candidate["id"] != word["id"] and target not in candidate["phonemes"]]
        if len(wrong) < 2:
            return None
        choices = random.sample(wrong, 2) + [word]
        random.shuffle(choices)
        audio = phoneme_audio(target)
        payload = {
            "id": secrets.token_urlsafe(12), "type": "phoneme_to_word", "trainingMode": "review",
            "prompt": "听一听，选出含有这个音的单词", "phoneme": target,
            "phonemeAudioUrl": audio["audioUrl"], "phonemeAudioType": audio["audioType"],
            "phonemeAudioLabel": audio["audioLabel"], "phonemeAudioNote": audio["audioNote"],
            "choices": [{"id": choice["id"], "label": choice["word"], "audioUrl": audio_url(choice.get("audio"))} for choice in choices],
        }
        return payload, {
            "answer": word["id"], "wordId": word["id"], "target": target, "questionType": item["question_type"],
            "trainingMode": "review", "awardKey": f"review:{item['id']}:{item['review_cycle']}", "questionId": None,
            "fill": False, "choiceExplanations": None,
        }

    def create_round(connection, user_id, mode, day_number=None):
        round_id = secrets.token_urlsafe(16)
        bundles = []
        review_items = []
        review_item_ids = []
        if mode == "daily":
            plan = daily_sets()
            day = next((item for item in plan["days"] if item["day"] == day_number), None)
            if not day:
                return None
            bundles = [daily_question_bundle(day_number, index) for index in range(len(day["questions"]))]
        elif mode == "free":
            sequence = ["odd_one_out"] * 4 + ["phoneme_to_word"] * 3 + ["fill"] * 3
            random.shuffle(sequence)
            used = set()
            for question_type in sequence:
                bundle = free_question_bundle(question_type, used)
                if not bundle:
                    return None
                used.add(bundle[1]["wordId"])
                bundles.append(bundle)
        elif mode == "review":
            review_items = connection.execute(
                """SELECT * FROM review_items WHERE account_id = ? AND status = 'pending'
                   ORDER BY last_error_at DESC, error_count DESC, id DESC LIMIT 5""", (user_id,)
            ).fetchall()
            for item in review_items:
                bundle = review_question_bundle(item)
                if not bundle:
                    continue
                payload, private = bundle
                bundles.append((payload, private))
                review_item_ids.append(item["id"])
        if not bundles or any(bundle is None for bundle in bundles):
            return None
        connection.execute(
            """INSERT INTO practice_rounds(id, account_id, mode, day_number, content_version, total, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)""",
            (round_id, user_id, mode, day_number, current_practice_content_version, len(bundles)),
        )
        for position, bundle in enumerate(bundles):
            persist_round_question(connection, round_id, position, *bundle, review_item_id=review_item_ids[position] if mode == "review" else None)
        if mode == "daily":
            previous_attempts = {}
            for attempt in connection.execute(
                """SELECT question_id, selected_answer, is_correct FROM attempts
                   WHERE account_id = ? AND question_id IS NOT NULL ORDER BY id DESC""",
                (user_id,),
            ):
                previous_attempts.setdefault(attempt["question_id"], attempt)
            awards = dict(connection.execute(
                "SELECT award_key, xp FROM xp_awards WHERE account_id = ? AND award_key LIKE 'daily:%'", (user_id,)
            ).fetchall())
            round_questions = connection.execute(
                "SELECT id, question_id, award_key FROM practice_round_questions WHERE round_id = ?", (round_id,)
            ).fetchall()
            # A completed day may be replayed. Its prior answers remain part of the
            # progression history, but should not turn the new round into an
            # immediately-complete screen.
            is_replay = all(question["question_id"] in previous_attempts for question in round_questions)
            if not is_replay:
                for question in round_questions:
                    attempt = previous_attempts.get(question["question_id"])
                    if attempt:
                        connection.execute(
                            """UPDATE practice_round_questions
                               SET answered_at = CURRENT_TIMESTAMP, selected_answer = ?, is_correct = ?, xp_awarded = ?
                               WHERE id = ?""",
                            (attempt["selected_answer"], attempt["is_correct"], awards.get(question["award_key"], 0), question["id"]),
                        )
            next_question = connection.execute(
                "SELECT MIN(position) FROM practice_round_questions WHERE round_id = ? AND answered_at IS NULL", (round_id,)
            ).fetchone()[0]
            if next_question is None:
                connection.execute(
                    """UPDATE practice_rounds SET status = 'complete', current_index = total,
                       updated_at = CURRENT_TIMESTAMP, completed_at = CURRENT_TIMESTAMP WHERE id = ?""",
                    (round_id,),
                )
            else:
                connection.execute(
                    "UPDATE practice_rounds SET current_index = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (next_question, round_id),
                )
        return connection.execute("SELECT * FROM practice_rounds WHERE id = ?", (round_id,)).fetchone()

    def record_review_error(connection, user_id, question):
        existing = connection.execute(
            """SELECT * FROM review_items WHERE account_id = ? AND word_id = ? AND target_phoneme = ? AND question_type = ?""",
            (user_id, question["word_id"], question["target_phoneme"], question["question_type"]),
        ).fetchone()
        if existing:
            cycle = existing["review_cycle"] + (1 if existing["status"] == "mastered" else 0)
            connection.execute(
                """UPDATE review_items SET error_count = error_count + 1, consecutive_correct = 0, status = 'pending',
                   review_cycle = ?, last_error_at = CURRENT_TIMESTAMP, mastered_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
                (cycle, existing["id"]),
            )
        else:
            connection.execute(
                """INSERT INTO review_items(account_id, word_id, target_phoneme, question_type)
                   VALUES (?, ?, ?, ?)""", (user_id, question["word_id"], question["target_phoneme"], question["question_type"])
            )

    def record_review_success(connection, user_id, question):
        if not question["review_item_id"]:
            return 0, None
        item = connection.execute("SELECT * FROM review_items WHERE id = ? AND account_id = ?", (question["review_item_id"], user_id)).fetchone()
        if not item or item["status"] != "pending":
            return 0, item
        correct_count = item["consecutive_correct"] + 1
        awarded = 0
        if correct_count == 1:
            cursor = connection.execute("INSERT OR IGNORE INTO xp_awards(account_id, award_key, xp) VALUES (?, ?, 5)",
                                        (user_id, f"review:{item['id']}:{item['review_cycle']}"))
            if cursor.rowcount:
                awarded = 5
                connection.execute("UPDATE accounts SET xp = xp + ? WHERE id = ?", (awarded, user_id))
        status = "mastered" if correct_count >= 2 else "pending"
        connection.execute(
            """UPDATE review_items SET consecutive_correct = ?, status = ?, mastered_at = CASE WHEN ? = 'mastered' THEN CURRENT_TIMESTAMP ELSE NULL END,
               updated_at = CURRENT_TIMESTAMP WHERE id = ?""", (correct_count, status, status, item["id"])
        )
        return awarded, {**dict(item), "consecutive_correct": correct_count, "status": status}

    def mastery_for(user_id):
        with db() as connection:
            rows = connection.execute("SELECT target_phoneme, is_correct FROM attempts WHERE account_id = ? ORDER BY id DESC", (user_id,)).fetchall()
        recent = defaultdict(list)
        errors = defaultdict(int)
        correct = 0
        for row in rows:
            correct += row["is_correct"]
            if len(recent[row["target_phoneme"]]) < 5:
                recent[row["target_phoneme"]].append(row["is_correct"])
            if not row["is_correct"]:
                errors[row["target_phoneme"]] += 1
        detail = []
        for sound in all_phonemes():
            values = recent[sound]
            correct_count = sum(values)
            if not values:
                status = "未开始"
            elif len(values) < 5:
                status = "学习中"
            elif correct_count >= 4:
                status = "已掌握"
            elif correct_count == 3:
                status = "熟悉"
            else:
                status = "需巩固"
            detail.append({"phoneme": sound, "attempts": len(values), "correct": correct_count, "progress": round(correct_count / 5 * 100), "status": status})
        mastered = [item["phoneme"] for item in detail if item["status"] == "已掌握"]
        weak = [sound for sound, _ in sorted(errors.items(), key=lambda item: item[1], reverse=True)[:3]]
        return {"detail": detail, "mastered": mastered, "weak": weak, "totalAnswers": len(rows), "correct": correct}

    def completed_days(user_id):
        with db() as connection:
            completed = {row[0] for row in connection.execute("SELECT DISTINCT question_id FROM attempts WHERE account_id = ? AND question_id IS NOT NULL", (user_id,))}
        return sum(all(question["id"] in completed for question in day["questions"]) for day in daily_sets()["days"])

    def reconcile_stickers(user_id):
        mastery = mastery_for(user_id)
        with db() as connection:
            awards = connection.execute("SELECT COUNT(*) FROM xp_awards WHERE account_id = ? AND xp > 0", (user_id,)).fetchone()[0]
        metrics = {"award": awards, "day": completed_days(user_id), "mastery": len(mastery["mastered"])}
        newly = []
        with db() as connection:
            for sticker_id, title, description, metric, required in STICKERS:
                if metrics[metric] >= required:
                    cursor = connection.execute("INSERT OR IGNORE INTO account_stickers(account_id, sticker_id) VALUES (?, ?)", (user_id, sticker_id))
                    if cursor.rowcount:
                        newly.append({"id": sticker_id, "title": title, "description": description})
        return newly

    def stickers_for(user_id):
        reconcile_stickers(user_id)
        with db() as connection:
            unlocked = {row["sticker_id"]: row["unlocked_at"] for row in connection.execute("SELECT sticker_id, unlocked_at FROM account_stickers WHERE account_id = ?", (user_id,))}
        return [{"id": sticker_id, "title": title, "description": description, "unlockedAt": unlocked.get(sticker_id)}
                for sticker_id, title, description, _, _ in STICKERS]

    def stats_for(user_id):
        with db() as connection:
            account = connection.execute("SELECT nickname, xp, status FROM accounts WHERE id = ?", (user_id,)).fetchone()
            pending_review = connection.execute(
                "SELECT COUNT(*) FROM review_items WHERE account_id = ? AND status = 'pending'", (user_id,)
            ).fetchone()[0]
        mastery = mastery_for(user_id)
        progression = level_for(account["xp"])
        with db() as connection:
            connection.execute("UPDATE accounts SET level = ? WHERE id = ?", (progression["level"], user_id))
        return {"nickname": account["nickname"], "xp": account["xp"], "status": account["status"], **progression,
                "totalAnswers": mastery["totalAnswers"], "accuracy": round(mastery["correct"] / mastery["totalAnswers"] * 100) if mastery["totalAnswers"] else 0,
                "masteredPhonemes": mastery["mastered"], "weakPhonemes": mastery["weak"], "mastery": mastery["detail"],
                "completedDays": completed_days(user_id), "pendingReviewCount": pending_review}

    def admin_account_summary(account):
        user_id = account["id"]
        stats = stats_for(user_id)
        with db() as connection:
            last_attempt = connection.execute(
                "SELECT MAX(created_at) FROM attempts WHERE account_id = ?", (user_id,)
            ).fetchone()[0]
        return {
            "id": user_id, "nickname": account["nickname"], "status": account["status"] if "status" in account.keys() else "active",
            "createdAt": timestamp_payload(account["created_at"]),
            "lastPracticeAt": timestamp_payload(last_attempt), "xp": stats["xp"], "level": stats["level"], "title": stats["title"],
            "totalAnswers": stats["totalAnswers"], "accuracy": stats["accuracy"],
            "completedDays": stats["completedDays"], "courseDays": len(daily_sets()["days"]),
            "masteredCount": len(stats["masteredPhonemes"]), "weakPhonemes": stats["weakPhonemes"],
        }

    def feedback_payload(row):
        payload = {
            "id": row["id"], "category": row["category"], "description": row["description"],
            "contact": row["contact"], "page": row["page"], "appVersion": row["app_version"],
            "source": row["source"] if "source" in row.keys() else "learner",
            "accountId": row["account_id"] if "account_id" in row.keys() else None,
            "status": row["status"], "resolvedAt": timestamp_payload(row["resolved_at"]),
        }
        payload.update({"createdAt": timestamp_payload(row["created_at"])})
        return payload

    def manager_dashboard_for(user_id, window=7):
        window = 30 if int(window) == 30 else 7
        with db() as connection:
            account = connection.execute("SELECT * FROM accounts WHERE id = ?", (user_id,)).fetchone()
            attempts = connection.execute(
                """SELECT id, target_phoneme, question_type, is_correct, training_mode, created_at
                   FROM attempts WHERE account_id = ? ORDER BY id DESC""", (user_id,)
            ).fetchall()
            pending = connection.execute(
                """SELECT target_phoneme, error_count, consecutive_correct, status, last_error_at
                   FROM review_items WHERE account_id = ? AND status = 'pending'
                   ORDER BY error_count DESC, last_error_at DESC""", (user_id,)
            ).fetchall()
        if not account:
            return None
        now_local = datetime.now(timezone.utc).astimezone(DISPLAY_TIMEZONE)
        start_date = now_local.date()
        dates = [(start_date.fromordinal(start_date.toordinal() - offset)) for offset in range(window - 1, -1, -1)]
        series = {day.isoformat(): {"date": day.isoformat(), "answers": 0, "correct": 0, "accuracy": 0} for day in dates}
        window_attempts = []
        for attempt in attempts:
            local = parse_db_timestamp(attempt["created_at"])
            if not local:
                continue
            local = local.astimezone(DISPLAY_TIMEZONE)
            bucket = series.get(local.date().isoformat())
            if bucket:
                bucket["answers"] += 1
                bucket["correct"] += int(attempt["is_correct"])
                window_attempts.append(attempt)
        for bucket in series.values():
            bucket["accuracy"] = round(bucket["correct"] / bucket["answers"] * 100) if bucket["answers"] else 0
        mastery = mastery_for(user_id)
        last_attempt = attempts[0]["created_at"] if attempts else None
        last_dt = parse_db_timestamp(last_attempt)
        inactivity_reference = last_dt or parse_db_timestamp(account["created_at"])
        inactive = bool(inactivity_reference) and (datetime.now(timezone.utc) - inactivity_reference).total_seconds() >= 72 * 3600
        window_answers = len(window_attempts)
        window_correct = sum(int(item["is_correct"]) for item in window_attempts)
        attention = []
        if inactive:
            attention.append({"key": "inactive", "severity": "high", "title": "超过 3 天没有练习", "detail": "最近一次练习已经超过 72 小时。"})
        if any(item["error_count"] >= 2 for item in pending):
            attention.append({"key": "repeat-errors", "severity": "medium", "title": "有音素连续出错", "detail": "错题巩固中有重复错误的音素。"})
        if window_answers >= 5 and window_correct / window_answers < 0.6:
            attention.append({"key": "low-accuracy", "severity": "medium", "title": "近期正确率偏低", "detail": f"近 {window} 天正确率低于 60%。"})
        recent = []
        for item in attempts[:20]:
            timestamp = timestamp_payload(item["created_at"])
            recent.append({
                "id": item["id"], "phoneme": item["target_phoneme"], "questionType": item["question_type"],
                "trainingMode": item["training_mode"], "isCorrect": bool(item["is_correct"]), **timestamp,
            })
        return {
            "learner": {"id": account["id"], "nickname": account["nickname"], "status": account["status"], **timestamp_payload(account["created_at"])},
            "window": window,
            "summary": {
                "practiceDays": sum(1 for item in series.values() if item["answers"]),
                "answers": window_answers,
                "correct": window_correct,
                "accuracy": round(window_correct / window_answers * 100) if window_answers else 0,
                "pendingReview": len(pending),
                "masteredPhonemes": len(mastery["mastered"]),
            },
            "series": list(series.values()),
            "attention": attention,
            "mastery": mastery["detail"],
            "recentAttempts": recent,
        }

    def account_page(page, **context):
        if not account_id():
            return redirect("/")
        return render_template("index.html", page=page, **context)

    @app.get("/")
    def login_page():
        if account_id():
            return redirect("/home")
        return render_template("index.html", page="login")

    @app.get("/home")
    def home_page():
        return account_page("home")

    @app.get("/practice/daily/<int:day_number>")
    def daily_page(day_number):
        if not 1 <= day_number <= len(daily_sets()["days"]):
            return redirect("/home")
        user_id = account_id()
        if user_id:
            with db() as connection:
                days, _, _, _ = daily_progress(connection, user_id)
                day = next(item for item in days if item["day"] == day_number)
            if not day["unlocked"]:
                return redirect(f"/home?lockedDay={day_number}")
        return account_page("practice", mode="daily", day=day_number)

    @app.get("/practice/free")
    def free_page():
        return account_page("practice", mode="free", day=None)

    @app.get("/review")
    def review_page():
        return account_page("review")

    @app.get("/practice/review")
    def review_practice_page():
        return account_page("practice", mode="review", day=None)

    @app.get("/library")
    def library_page():
        return account_page("library")

    @app.get("/rewards")
    def rewards_page():
        return account_page("rewards")

    @app.get("/parent")
    def parent_page():
        if role() == ROLE_ADMIN:
            return error_response(404, "页面没有找到", "这个管理入口不属于当前服务。", "not_found")
        return render_template("index.html", page="parent")

    @app.get("/admin")
    def admin_page():
        if role() != ROLE_ADMIN:
            return error_response(404, "页面没有找到", "这个管理入口不属于当前服务。", "not_found")
        return render_template("index.html", page="admin")

    @app.post("/api/admin/session")
    @app.post("/api/manager/session")
    @limiter.limit("5 per minute")
    @limiter.limit("20 per hour")
    def parent_session():
        password = (request.get_json(silent=True) or {}).get("password")
        expected = app.config["ADMIN_PASSWORD"] if role() == ROLE_ADMIN else app.config["MANAGER_PASSWORD"]
        if not isinstance(password, str) or not secrets.compare_digest(password, expected):
            return jsonify(error="管理密码不正确。"), 403
        if role() == ROLE_ADMIN:
            session["admin_verified_at"] = time.time()
        else:
            session["parent_verified_at"] = time.time()
        return jsonify(verified=True)

    @app.delete("/api/admin/session")
    @app.delete("/api/manager/session")
    def clear_parent_session():
        session.pop("parent_verified_at", None)
        session.pop("admin_verified_at", None)
        return "", 204

    @app.get("/api/admin/status")
    @app.get("/api/manager/status")
    def parent_status():
        active = admin_session_active() if role() == ROLE_ADMIN else parent_session_active()
        if not active:
            session.pop("parent_verified_at", None)
            session.pop("admin_verified_at", None)
            return jsonify(error="管理验证已过期，请重新输入管理密码。"), 403
        return jsonify(verified=True)

    @app.post("/api/admin/accounts")
    @app.post("/api/manager/accounts")
    def create_account():
        _, error = require_parent()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        nickname, pin = (data.get("nickname") or "").strip(), data.get("pin")
        if not nickname or len(nickname) > 16 or not valid_pin(pin):
            return jsonify(error="请输入 1 至 16 个字符的昵称和四位数字 PIN。"), 400
        with db() as connection:
            if connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] >= 10:
                return jsonify(error="最多只能创建十个学习者账户。"), 400
            try:
                cursor = connection.execute("INSERT INTO accounts (nickname, pin_hash) VALUES (?, ?)", (nickname, pin_hash(pin)))
            except sqlite3.IntegrityError:
                return jsonify(error="该昵称已存在。"), 409
        audit("create_account", cursor.lastrowid, detail=f"创建学习者 {nickname}")
        return jsonify(id=cursor.lastrowid, nickname=nickname), 201

    @app.get("/api/admin/overview")
    @app.get("/api/manager/overview")
    def admin_overview():
        selected_id = request.args.get("accountId", type=int)
        if role() == ROLE_LEARNER:
            _, error = require_manager()
            if error:
                return error
            if not selected_id:
                return jsonify(error="家长或老师看板需要指定学习者。"), 400
            dashboard = manager_dashboard_for(selected_id, request.args.get("window", 7, type=int))
            if not dashboard:
                return jsonify(error="没有找到该学习者。"), 404
            return jsonify(**dashboard)
        _, error = require_admin()
        if error:
            return error
        with db() as connection:
            accounts = connection.execute(
                "SELECT id, nickname, created_at, status, disabled_at, disabled_reason FROM accounts ORDER BY created_at"
            ).fetchall()
            feedback_counts = dict(connection.execute(
                "SELECT status, COUNT(*) FROM feedback GROUP BY status"
            ).fetchall())
        now_utc = datetime.now(timezone.utc)
        today_key = now_utc.astimezone(DISPLAY_TIMEZONE).date().isoformat()
        with db() as connection:
            active_today = connection.execute(
                "SELECT COUNT(DISTINCT account_id) FROM attempts WHERE substr(datetime(created_at, '+8 hours'), 1, 10) = ?", (today_key,)
            ).fetchone()[0]
        response = dict(
            learners=[admin_account_summary(account) for account in accounts],
            feedback={"open": feedback_counts.get("open", 0), "resolved": feedback_counts.get("resolved", 0)},
        )
        response["health"] = {"service": "ok", "database": "ok", "integrity": "ok", "role": role(), "displayTimeZone": "Asia/Shanghai"}
        response["activeToday"] = active_today
        return jsonify(**response)

    @app.get("/api/manager/learners")
    def manager_learners():
        _, error = require_manager()
        if error:
            return error
        with db() as connection:
            accounts = connection.execute(
                "SELECT id, nickname, created_at, status, disabled_at, disabled_reason FROM accounts ORDER BY status, created_at"
            ).fetchall()
        return jsonify(learners=[admin_account_summary(account) for account in accounts])

    @app.get("/api/admin/accounts/<int:user_id>")
    def admin_account_detail(user_id):
        _, error = require_admin()
        if error:
            return error
        with db() as connection:
            account = connection.execute(
                "SELECT id, nickname, created_at FROM accounts WHERE id = ?", (user_id,)
            ).fetchone()
            recent = connection.execute(
                """SELECT target_phoneme, question_type, is_correct, training_mode, created_at
                   FROM attempts WHERE account_id = ? ORDER BY id DESC LIMIT 8""", (user_id,)
            ).fetchall()
        if not account:
            return jsonify(error="没有找到该学习者。"), 404
        return jsonify(
            learner=admin_account_summary(account),
            stats=stats_for(user_id),
            recentAttempts=[{**dict(row), **timestamp_payload(row["created_at"])} for row in recent],
        )

    @app.put("/api/admin/accounts/<int:user_id>/pin")
    def reset_account_pin(user_id):
        _, error = require_admin()
        if error:
            return error
        pin = (request.get_json(silent=True) or {}).get("pin")
        if not valid_pin(pin):
            return jsonify(error="请输入四位数字的新 PIN。"), 400
        with db() as connection:
            cursor = connection.execute("UPDATE accounts SET pin_hash = ? WHERE id = ?", (pin_hash(pin), user_id))
        if not cursor.rowcount:
            return jsonify(error="没有找到该学习者。"), 404
        audit("reset_pin", user_id, detail="学习者 PIN 已重置")
        return jsonify(updated=True)

    @app.patch("/api/admin/accounts/<int:user_id>")
    def update_account(user_id):
        _, error = require_admin()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        nickname = (data.get("nickname") or "").strip()
        if not nickname or len(nickname) > 16:
            return jsonify(error="昵称需要为 1 至 16 个字符。"), 400
        with db() as connection:
            try:
                cursor = connection.execute("UPDATE accounts SET nickname = ? WHERE id = ?", (nickname, user_id))
            except sqlite3.IntegrityError:
                return jsonify(error="该昵称已存在。"), 409
        if not cursor.rowcount:
            return jsonify(error="没有找到该学习者。"), 404
        audit("rename_account", user_id, detail=f"昵称更新为 {nickname}")
        return jsonify(updated=True, nickname=nickname)

    @app.post("/api/admin/accounts/<int:user_id>/disable")
    def disable_account(user_id):
        _, error = require_admin()
        if error:
            return error
        reason = ((request.get_json(silent=True) or {}).get("reason") or "管理员停用").strip()[:160]
        with db() as connection:
            cursor = connection.execute(
                "UPDATE accounts SET status = 'disabled', disabled_at = CURRENT_TIMESTAMP, disabled_reason = ? WHERE id = ?",
                (reason, user_id),
            )
        if not cursor.rowcount:
            return jsonify(error="没有找到该学习者。"), 404
        audit("disable_account", user_id, detail=reason)
        return jsonify(updated=True, status="disabled")

    @app.post("/api/admin/accounts/<int:user_id>/restore")
    def restore_account(user_id):
        _, error = require_admin()
        if error:
            return error
        with db() as connection:
            cursor = connection.execute(
                "UPDATE accounts SET status = 'active', disabled_at = NULL, disabled_reason = NULL WHERE id = ?",
                (user_id,),
            )
        if not cursor.rowcount:
            return jsonify(error="没有找到该学习者。"), 404
        audit("restore_account", user_id, detail="学习者账户已恢复")
        return jsonify(updated=True, status="active")

    @app.delete("/api/admin/accounts/<int:user_id>")
    def delete_account(user_id):
        _, error = require_admin()
        if error:
            return error
        with db() as connection:
            exists = connection.execute("SELECT 1 FROM accounts WHERE id = ?", (user_id,)).fetchone()
            if not exists:
                return jsonify(error="没有找到该学习者。"), 404
            connection.execute("DELETE FROM attempts WHERE account_id = ?", (user_id,))
            connection.execute("DELETE FROM xp_awards WHERE account_id = ?", (user_id,))
            connection.execute("DELETE FROM account_stickers WHERE account_id = ?", (user_id,))
            round_ids = [row[0] for row in connection.execute("SELECT id FROM practice_rounds WHERE account_id = ?", (user_id,))]
            if round_ids:
                placeholders = ",".join("?" for _ in round_ids)
                connection.execute(f"DELETE FROM practice_round_questions WHERE round_id IN ({placeholders})", round_ids)
            connection.execute("DELETE FROM practice_rounds WHERE account_id = ?", (user_id,))
            connection.execute("DELETE FROM review_items WHERE account_id = ?", (user_id,))
            connection.execute("DELETE FROM feedback WHERE account_id = ?", (user_id,))
            connection.execute("DELETE FROM accounts WHERE id = ?", (user_id,))
            connection.execute("INSERT INTO admin_audit_log(actor_role, action, account_id, detail) VALUES (?, ?, ?, ?)",
                               (role(), "delete_account", user_id, "学习者账户及其记录已删除"))
        if session.get("account_id") == user_id:
            session.pop("account_id", None)
        return "", 204

    @app.post("/api/feedback")
    @limiter.limit("5 per hour")
    def create_feedback():
        data = request.get_json(silent=True) or {}
        manager_active = role() == ROLE_LEARNER and parent_session_active()
        learner_id = account_id()
        if manager_active:
            source = "manager"
            requested_account = data.get("accountId")
            learner_id = int(requested_account) if str(requested_account or "").isdigit() else None
            if learner_id:
                with db() as connection:
                    if not connection.execute("SELECT 1 FROM accounts WHERE id = ?", (learner_id,)).fetchone():
                        learner_id = None
        elif learner_id:
            source = "learner"
        else:
            return jsonify(error="请先进入学习者账户或家长/老师管理中心。"), 401
        category = (data.get("category") or "").strip()
        description = (data.get("description") or "").strip()
        contact = (data.get("contact") or "").strip()
        page = (data.get("page") or "").strip()[:80]
        app_version = (data.get("appVersion") or "").strip()[:40]
        if category not in FEEDBACK_CATEGORIES:
            return jsonify(error="请选择反馈类别。"), 400
        if not 10 <= len(description) <= 2000:
            return jsonify(error="请填写 10 至 2000 个字符的反馈描述。"), 400
        if len(contact) > 160:
            return jsonify(error="联系方式不能超过 160 个字符。"), 400
        with db() as connection:
            cursor = connection.execute(
                "INSERT INTO feedback(category, description, contact, page, app_version, source, account_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (category, description, contact, page, app_version, source, learner_id),
            )
        return jsonify(id=cursor.lastrowid), 201

    @app.get("/api/admin/feedback")
    def admin_feedback():
        _, error = require_admin()
        if error:
            return error
        status = request.args.get("status", "open")
        if status not in {"open", "resolved", "all"}:
            return jsonify(error="无效的反馈筛选条件。"), 400
        page = max(1, request.args.get("page", 1, type=int))
        page_size = min(50, max(1, request.args.get("pageSize", 20, type=int)))
        where_clauses, arguments = [], []
        if status != "all":
            where_clauses.append("status = ?")
            arguments.append(status)
        source = request.args.get("source", "all")
        if source in {"learner", "manager", "admin"}:
            where_clauses.append("source = ?")
            arguments.append(source)
        account_filter = request.args.get("accountId", type=int)
        if account_filter:
            where_clauses.append("account_id = ?")
            arguments.append(account_filter)
        where = " WHERE " + " AND ".join(where_clauses) if where_clauses else ""
        with db() as connection:
            total = connection.execute("SELECT COUNT(*) FROM feedback" + where, tuple(arguments)).fetchone()[0]
            rows = connection.execute(
                "SELECT * FROM feedback" + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
                (*arguments, page_size, (page - 1) * page_size),
            ).fetchall()
        pages = max(1, (total + page_size - 1) // page_size)
        return jsonify(
            items=[feedback_payload(row) for row in rows], total=total, page=page,
            pageSize=page_size, pages=pages, hasMore=page < pages, source=source,
        )

    @app.patch("/api/admin/feedback/<int:feedback_id>")
    def update_feedback(feedback_id):
        _, error = require_admin()
        if error:
            return error
        status = (request.get_json(silent=True) or {}).get("status")
        if status not in {"open", "resolved"}:
            return jsonify(error="反馈状态只能是未处理或已处理。"), 400
        with db() as connection:
            cursor = connection.execute(
                "UPDATE feedback SET status = ?, resolved_at = CASE WHEN ? = 'resolved' THEN CURRENT_TIMESTAMP ELSE NULL END WHERE id = ?",
                (status, status, feedback_id),
            )
        if not cursor.rowcount:
            return jsonify(error="没有找到该反馈。"), 404
        audit("update_feedback", feedback_id=feedback_id, detail=f"状态更新为 {status}")
        return jsonify(updated=True)

    @app.get("/api/admin/feedback.csv")
    def export_feedback():
        _, error = require_admin()
        if error:
            return error
        with db() as connection:
            rows = connection.execute("SELECT * FROM feedback ORDER BY id DESC").fetchall()
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ID", "类别", "来源", "学习者ID", "描述", "联系方式", "提交页面", "应用版本", "状态", "提交时间UTC", "提交时间上海", "处理时间UTC", "处理时间上海"])
        for row in rows:
            item = feedback_payload(row)
            writer.writerow([item["id"], item["category"], item["source"], item["accountId"] or "", item["description"], item["contact"], item["page"], item["appVersion"], item["status"], item["createdAt"]["createdAtUtc"], item["createdAt"]["createdAtLocal"], item["resolvedAt"]["createdAtUtc"], item["resolvedAt"]["createdAtLocal"]])
        return Response("\ufeff" + output.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=sound-step-feedback.csv"})

    @app.get("/api/admin/health")
    def admin_health():
        _, error = require_admin()
        if error:
            return error
        integrity = "ok"
        latest_backup = None
        try:
            with db() as connection:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        except sqlite3.Error:
            integrity = "error"
        try:
            backup_directory = Path(os.environ.get("PHONICS_BACKUP_DIRECTORY", Path(app.config["DATABASE"]).parent / "backups"))
            backups = [path for path in backup_directory.glob("*.sqlite3") if path.is_file()]
            if backups:
                latest_backup = datetime.fromtimestamp(max(path.stat().st_mtime for path in backups), timezone.utc)
        except OSError:
            latest_backup = None
        backup_time = timestamp_payload(latest_backup)
        return jsonify(service="ok", database="ok" if integrity == "ok" else "error", integrity=integrity,
                       role=role(), displayTimeZone="Asia/Shanghai", appVersion=os.environ.get("PHONICS_APP_VERSION", "local-build"),
                       lastBackupAtUtc=backup_time["createdAtUtc"], lastBackupAtLocal=backup_time["createdAtLocal"])

    @app.post("/api/login")
    @limiter.limit("10 per minute")
    @limiter.limit("50 per hour")
    def login():
        data = request.get_json(silent=True) or {}
        with db() as connection:
            account = connection.execute("SELECT * FROM accounts WHERE nickname = ? AND status = 'active'", ((data.get("nickname") or "").strip(),)).fetchone()
        if not account or not valid_pin(data.get("pin")) or not pin_matches(data["pin"], account["pin_hash"]):
            return jsonify(error="昵称或 PIN 不正确。"), 401
        session.clear()
        # The post-login page will mint a fresh token at render time.
        session["account_id"] = account["id"]
        return jsonify(stats_for(account["id"]))

    @app.post("/api/logout")
    def logout():
        session.clear()
        return "", 204

    @app.get("/healthz")
    def healthz():
        try:
            with db() as connection:
                connection.execute("SELECT 1").fetchone()
        except sqlite3.Error:
            return jsonify(ok=False), 503
        return jsonify(ok=True)

    @app.get("/api/me")
    @app.get("/api/stats")
    def stats():
        user_id, error = require_account()
        if error:
            return error
        return jsonify(stats_for(user_id))

    @app.get("/api/practice/overview")
    def practice_overview():
        user_id, error = require_account()
        if error:
            return error
        with db() as connection:
            days, recommended_day, active_daily, scheduled_day = daily_progress(connection, user_id)
            rounds = {"daily": [], "free": None, "review": None}
            for row in active_daily.values():
                rounds["daily"].append(round_summary(connection, row, include_question=False))
            rounds["daily"].sort(key=lambda item: item["day"])
            for mode in ("free", "review"):
                row = active_round(connection, user_id, mode)
                if row:
                    rounds[mode] = round_summary(connection, row, include_question=False)
            pending = connection.execute(
                "SELECT COUNT(*) FROM review_items WHERE account_id = ? AND status = 'pending'", (user_id,)
            ).fetchone()[0]
            recommended = next(item for item in days if item["day"] == recommended_day)
        return jsonify(
            activeRounds=rounds,
            recommendedDaily={"day": recommended["day"], "currentIndex": recommended["resumeIndex"],
                              "total": recommended["questionCount"], "status": recommended["status"]},
            scheduledDay=scheduled_day,
            pendingReviewCount=pending,
        )

    @app.get("/api/days")
    def day_plan():
        user_id, error = require_account()
        if error:
            return error
        with db() as connection:
            result, recommended_day, _, scheduled_day = daily_progress(connection, user_id)
        return jsonify(meta=daily_sets()["meta"], days=result, recommendedDay=recommended_day, scheduledDay=scheduled_day)

    @app.post("/api/practice/rounds")
    def start_or_resume_round():
        user_id, error = require_account()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        mode = data.get("mode")
        day_number = data.get("day") if mode == "daily" else None
        if mode not in {"daily", "free", "review"}:
            return jsonify(error="无效的练习模式。"), 400
        if mode == "daily" and (not isinstance(day_number, int) or not 1 <= day_number <= len(daily_sets()["days"])):
            return jsonify(error="没有找到这一天的每日训练。"), 404
        with db() as connection:
            if mode == "daily":
                days, recommended_day, _, _ = daily_progress(connection, user_id)
                requested_day = next(item for item in days if item["day"] == day_number)
                if not requested_day["unlocked"]:
                    return jsonify(
                        error=requested_day["lockedReason"] or "请先完成前面的课程。",
                        code="day_locked", day=day_number, recommendedDay=recommended_day,
                    ), 423
            row = active_round(connection, user_id, mode, day_number)
            resumed = bool(row)
            if row:
                connection.execute("UPDATE practice_rounds SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (row["id"],))
                row = connection.execute("SELECT * FROM practice_rounds WHERE id = ?", (row["id"],)).fetchone()
            if not row:
                row = create_round(connection, user_id, mode, day_number)
            if not row:
                if mode == "review":
                    return jsonify(error="目前没有待巩固的错题。"), 409
                return jsonify(error="暂时无法准备这一轮练习，请稍后重试。"), 409
            return jsonify(round=round_summary(connection, row), resumed=resumed)

    @app.get("/api/practice/rounds/<round_id>")
    def get_round(round_id):
        user_id, error = require_account()
        if error:
            return error
        with db() as connection:
            row = connection.execute("SELECT * FROM practice_rounds WHERE id = ? AND account_id = ?", (round_id, user_id)).fetchone()
            if not row:
                return jsonify(error="没有找到这轮练习。"), 404
            return jsonify(round=round_summary(connection, row))

    @app.post("/api/practice/rounds/<round_id>/answers")
    def submit_round_answer(round_id):
        user_id, error = require_account()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        submitted = str(data.get("answer", ""))
        with db() as connection:
            round_row = connection.execute("SELECT * FROM practice_rounds WHERE id = ? AND account_id = ?", (round_id, user_id)).fetchone()
            if not round_row:
                return jsonify(error="没有找到这轮练习。"), 404
            question = connection.execute(
                "SELECT * FROM practice_round_questions WHERE id = ? AND round_id = ?", (data.get("questionId"), round_id)
            ).fetchone()
            if not question:
                return jsonify(error="题目已失效，请重新加载后再试。"), 400
            if question["answered_at"]:
                return jsonify(error="这道题已经提交过了，正在恢复下一题。", round=round_summary(connection, round_row)), 409
            canonical = lambda value: re.sub(r"[\s/\[\]]", "", str(value).lower().replace(":", "ː"))
            correct = canonical(submitted) == canonical(question["answer"]) if question["fill"] else submitted == question["answer"]
            connection.execute(
                """INSERT INTO attempts(account_id, word_id, target_phoneme, question_id, question_type, selected_answer, is_correct, training_mode)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, question["word_id"], question["target_phoneme"], question["question_id"] if round_row["mode"] == "daily" else None,
                 question["question_type"], submitted, correct, round_row["mode"]),
            )
            xp_awarded, review_status, added_to_review = 0, None, False
            if correct:
                if round_row["mode"] == "review":
                    xp_awarded, review_status = record_review_success(connection, user_id, question)
                else:
                    cursor = connection.execute("INSERT OR IGNORE INTO xp_awards(account_id, award_key, xp) VALUES (?, ?, 10)",
                                                (user_id, question["award_key"]))
                    if cursor.rowcount:
                        xp_awarded = 10
                        connection.execute("UPDATE accounts SET xp = xp + ? WHERE id = ?", (xp_awarded, user_id))
            else:
                record_review_error(connection, user_id, question)
                added_to_review = True
            connection.execute(
                """UPDATE practice_round_questions
                   SET answered_at = CURRENT_TIMESTAMP, selected_answer = ?, is_correct = ?, xp_awarded = ? WHERE id = ?""",
                (submitted, correct, xp_awarded, question["id"]),
            )
            next_index = connection.execute(
                "SELECT MIN(position) FROM practice_round_questions WHERE round_id = ? AND answered_at IS NULL", (round_id,)
            ).fetchone()[0]
            if next_index is None:
                connection.execute(
                    """UPDATE practice_rounds SET status = 'complete', current_index = total,
                       updated_at = CURRENT_TIMESTAMP, completed_at = CURRENT_TIMESTAMP WHERE id = ?""",
                    (round_id,),
                )
            else:
                connection.execute(
                    "UPDATE practice_rounds SET current_index = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (next_index, round_id),
                )
            updated_round = connection.execute("SELECT * FROM practice_rounds WHERE id = ?", (round_id,)).fetchone()
            updated_summary = round_summary(connection, updated_round)
        new_stickers = reconcile_stickers(user_id) if correct else []
        return jsonify(
            correct=correct, correctAnswer=question["answer"], targetPhoneme=question["target_phoneme"],
            trainingMode=round_row["mode"], choiceExplanations=json.loads(question["choice_explanations"] or "null"),
            xpAwarded=xp_awarded, newStickers=new_stickers, addedToReview=added_to_review,
            reviewStatus=review_status, round=updated_summary, stats=stats_for(user_id),
        )

    @app.get("/api/review-items")
    def review_items():
        user_id, error = require_account()
        if error:
            return error
        with db() as connection:
            rows = connection.execute(
                """SELECT * FROM review_items WHERE account_id = ?
                   ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, last_error_at DESC, error_count DESC""", (user_id,)
            ).fetchall()
        word_map = {item["id"]: item for item in words()}
        return jsonify(items=[{
            "id": row["id"], "wordId": row["word_id"], "word": word_map.get(row["word_id"], {}).get("word", row["word_id"]),
            "ipa": word_map.get(row["word_id"], {}).get("ipa", ""), "phoneme": row["target_phoneme"], "questionType": row["question_type"],
            "errorCount": row["error_count"], "consecutiveCorrect": row["consecutive_correct"], "status": row["status"],
            "lastErrorAt": row["last_error_at"], "masteredAt": row["mastered_at"],
        } for row in rows])

    @app.get("/api/library/phonemes")
    def library_phonemes():
        user_id, error = require_account()
        if error:
            return error
        validate_phoneme_examples()
        mastery = {item["phoneme"]: item for item in mastery_for(user_id)["detail"]}
        word_map = {item["word"].lower(): item for item in words()}
        result = []
        for sound in all_phonemes():
            example = word_map[phoneme_example(sound).lower()]
            audio = phoneme_audio(sound)
            result.append({"phoneme": sound, "kind": "元音" if sound in VOWELS else "辅音", "example": example["word"],
                           "exampleIpa": example["ipa"], "audioUrl": audio["audioUrl"], "audioType": audio["audioType"],
                           "audioLabel": audio["audioLabel"], "audioNote": audio["audioNote"],
                           "isExemplar": audio["audioType"] != "isolated", "attribution": audio["attribution"],
                           **mastery[sound]})
        return jsonify(result)

    @app.get("/api/library/audio-attributions")
    def audio_attributions():
        sources = phoneme_audio_sources()
        return jsonify(licenses=sources["licenses"], items=[
            {"phoneme": sound, **entry} for sound, entry in sources["phonemes"].items()
        ])

    @app.get("/api/library/words")
    def library_words():
        _, error = require_account()
        if error:
            return error
        query = (request.args.get("q") or "").strip().lower()
        phoneme = request.args.get("phoneme") or ""
        grade = request.args.get("grade") or ""
        page = max(1, request.args.get("page", 1, type=int))
        page_size = min(50, max(1, request.args.get("pageSize", 30, type=int)))
        filtered = words()
        if query:
            filtered = [item for item in filtered if query in item["word"].lower() or query in item["ipa"].lower() or query in item.get("meaning", "")]
        if phoneme:
            filtered = [item for item in filtered if phoneme in item["phonemes"]]
        if grade.isdigit():
            filtered = [item for item in filtered if any(entry["grade"] == int(grade) for entry in item.get("curriculum", []))]
        start = (page - 1) * page_size
        items = [{"id": item["id"], "word": item["word"], "ipa": item["ipa"], "meaning": item.get("meaning", ""),
                  "grades": sorted({entry["grade"] for entry in item.get("curriculum", [])}), "phonemes": item["phonemes"],
                  "audioUrl": audio_url(item.get("audio"))} for item in filtered[start:start + page_size]]
        return jsonify(items=items, total=len(filtered), page=page, pageSize=page_size, pages=max(1, (len(filtered) + page_size - 1) // page_size))

    @app.get("/api/rewards")
    def rewards():
        user_id, error = require_account()
        if error:
            return error
        return jsonify(stats=stats_for(user_id), stickers=stickers_for(user_id))

    @app.get("/audio/<path:asset>")
    def audio(asset):
        if Path(asset).suffix not in {".mp3", ".ogg", ".m4a"}:
            return jsonify(error="不支持的音频格式。"), 404
        return send_from_directory(app.config["AUDIO_FOLDER"], asset)

    @app.after_request
    def protect_api_responses(response):
        if request.path.startswith("/api/") or request.path == "/healthz":
            response.headers["Cache-Control"] = "no-store"
        return response

    def error_response(status, title, message, code):
        if request.path.startswith("/api/"):
            return jsonify(error=message, code=code), status
        return render_template("error.html", status=status, title=title, message=message), status

    @app.errorhandler(404)
    def not_found(_error):
        return error_response(404, "页面没有找到", "这个地址不存在，或者页面已经移动。", "not_found")

    @app.errorhandler(500)
    def internal_error(_error):
        return error_response(500, "服务器暂时出了问题", "你的学习记录没有丢失，请稍后重试。", "server_error")

    @app.errorhandler(503)
    def unavailable(_error):
        return error_response(503, "服务暂时不可用", "服务器正在恢复，请稍后重新连接。", "service_unavailable")

    @app.errorhandler(429)
    def rate_limited(_error):
        return jsonify(error="操作过于频繁，请稍后再试。"), 429

    ensure_database_lock()
    init_db()
    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=18501 if app.config["PHONICS_ROLE"] == ROLE_ADMIN else 8501, debug=False)
