import hashlib
import csv
import io
import json
import os
import random
import re
import secrets
import sqlite3
from collections import defaultdict
from datetime import date
from pathlib import Path

from flask import Flask, Response, jsonify, redirect, render_template, request, send_from_directory, session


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


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("PHONICS_SECRET", "change-this-before-sharing"),
        DATABASE=str(ROOT / "data" / "phonics.db"),
        WORDS_FILE=str(ROOT / "data" / "words.json"),
        DAILY_SETS_FILE=str(ROOT / "data" / "daily_sets.json"),
        PHONEME_EXAMPLES_FILE=str(ROOT / "data" / "phoneme_examples.json"),
        PHONEME_AUDIO_SOURCES_FILE=str(ROOT / "data" / "phoneme_audio_sources.json"),
        AUDIO_FOLDER=str(ROOT / "static" / "audio"),
        ADMIN_PIN=os.environ.get("PHONICS_ADMIN_PIN", "2468"),
    )
    if test_config:
        app.config.update(test_config)

    def db():
        connection = sqlite3.connect(app.config["DATABASE"])
        connection.row_factory = sqlite3.Row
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
                    level INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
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
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    resolved_at TEXT
                );
            """)
            columns = table_columns(connection, "attempts")
            if "question_id" not in columns:
                connection.execute("ALTER TABLE attempts ADD COLUMN question_id TEXT")
            if "training_mode" not in columns:
                connection.execute("ALTER TABLE attempts ADD COLUMN training_mode TEXT NOT NULL DEFAULT 'legacy'")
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
        with open(app.config["WORDS_FILE"], encoding="utf-8") as file:
            return json.load(file)

    def daily_sets():
        with open(app.config["DAILY_SETS_FILE"], encoding="utf-8") as file:
            return json.load(file)

    def phoneme_examples():
        with open(app.config["PHONEME_EXAMPLES_FILE"], encoding="utf-8") as file:
            return json.load(file)

    def phoneme_audio_sources():
        with open(app.config["PHONEME_AUDIO_SOURCES_FILE"], encoding="utf-8") as file:
            return json.load(file)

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

    def require_account():
        if not account_id():
            return None, (jsonify(error="请先进入学习者账户。"), 401)
        return account_id(), None

    def require_parent():
        if not session.get("parent_verified"):
            return None, (jsonify(error="请先通过家长或老师验证。"), 403)
        return True, None

    def audio_url(asset):
        return f"/audio/{asset}" if asset else None

    def all_phonemes():
        return sorted({sound for item in words() for sound in item["phonemes"]})

    def free_word_ids():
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
        return {word["id"] for word in words()} - used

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

    def remember_question(payload, answer, word_id, target, question_type, training_mode, award_key, fill=False, choice_explanations=None):
        session.setdefault("questions", {})
        questions = session["questions"]
        questions[payload["id"]] = {
            "answer": answer, "word_id": word_id, "target": target, "type": question_type,
            "training_mode": training_mode, "award_key": award_key, "fill": fill,
            "choice_explanations": choice_explanations,
        }
        session["questions"] = questions
        session.modified = True
        return payload

    def make_daily_question(day_number, question_index):
        plan = daily_sets()
        day = next((item for item in plan["days"] if item["day"] == day_number), None)
        if not day or not 0 <= question_index < len(day["questions"]):
            return None
        source = day["questions"][question_index]
        word_map = {word["id"]: word for word in words()}
        payload = {key: value for key, value in source.items() if key != "answer"}
        word_id = source.get("wordId", source["answer"])
        target = ""
        choice_explanations = None
        if source["type"] == "odd_one_out":
            payload["choices"] = [{"id": choice["wordId"], "label": word_map[choice["wordId"]]["word"],
                                   "audioUrl": audio_url(word_map[choice["wordId"]].get("audio"))} for choice in source["choices"]]
            target = next(choice["focusPhoneme"] for choice in source["choices"] if choice["wordId"] == source["answer"])
            choice_explanations = [{"id": choice["wordId"], "label": word_map[choice["wordId"]]["word"],
                                    "phoneme": choice["focusPhoneme"]} for choice in source["choices"]]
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
        return remember_question(payload, source["answer"], word_id, target, source["type"], "daily", f"daily:{source['id']}", source["type"] == "fill", choice_explanations)

    def phoneme_example(sound):
        return phoneme_examples().get(sound) or next((word["word"] for word in words() if sound in word["phonemes"]), None)

    def build_free_question(question_type, used_ids):
        word_list = [item for item in words() if item["id"] in free_word_ids()]
        pool = [item for item in word_list if item["id"] not in used_ids] or word_list
        if len(pool) < 3:
            return None
        word = random.choice(pool)
        target = random.choice(word.get("targets") or word["phonemes"])
        payload = {"id": secrets.token_urlsafe(12), "type": question_type, "trainingMode": "free"}
        answer = word["id"]
        fill = question_type == "fill"
        choice_explanations = None
        if question_type == "odd_one_out":
            same = [item for item in word_list if item["id"] != word["id"] and target in item["phonemes"]]
            odd = [item for item in word_list if item["id"] != word["id"] and target not in item["phonemes"]]
            if len(same) < 2 or not odd:
                return build_free_question("phoneme_to_word", used_ids)
            selected = random.sample(same, 2) + [random.choice(odd)]
            random.shuffle(selected)
            odd_item = next(item for item in selected if target not in item["phonemes"])
            choice_explanations = [{"id": item["id"], "label": item["word"],
                                    "phoneme": target if target in item["phonemes"] else random.choice(item["phonemes"])} for item in selected]
            payload.update(prompt="找出发音不一样的单词", choices=[{
                "id": item["id"], "label": item["word"], "audioUrl": audio_url(item.get("audio")),
            } for item in selected])
            word, answer, target = odd_item, odd_item["id"], target
        elif question_type == "phoneme_to_word":
            correct = word
            wrong = [item for item in word_list if target not in item["phonemes"]]
            if len(wrong) < 2:
                return None
            selected = random.sample(wrong, 2) + [correct]
            random.shuffle(selected)
            audio = phoneme_audio(target)
            payload.update(prompt="听一听，选出含有这个音的单词", phoneme=target,
                           phonemeAudioUrl=audio["audioUrl"], phonemeAudioType=audio["audioType"],
                           phonemeAudioLabel=audio["audioLabel"], phonemeAudioNote=audio["audioNote"],
                           choices=[{"id": item["id"], "label": item["word"], "audioUrl": audio_url(item.get("audio"))} for item in selected])
        else:
            direction = random.choice(["ipa_to_word", "word_to_ipa"])
            answer = word["word"] if direction == "ipa_to_word" else word["ipa"]
            payload.update(direction=direction, prompt=f"根据音标写单词：{word['ipa']}" if direction == "ipa_to_word" else f"根据单词写音标：{word['word']}",
                           word=word["word"], ipa=word["ipa"], audioUrl=audio_url(word.get("audio")))
        payload["wordId"] = word["id"]
        award_key = f"free:{word['id']}:{date.today().isoformat()}"
        return remember_question(payload, answer, word["id"], target, question_type, "free", award_key, fill, choice_explanations)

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
            account = connection.execute("SELECT nickname, xp FROM accounts WHERE id = ?", (user_id,)).fetchone()
        mastery = mastery_for(user_id)
        progression = level_for(account["xp"])
        with db() as connection:
            connection.execute("UPDATE accounts SET level = ? WHERE id = ?", (progression["level"], user_id))
        return {"nickname": account["nickname"], "xp": account["xp"], **progression,
                "totalAnswers": mastery["totalAnswers"], "accuracy": round(mastery["correct"] / mastery["totalAnswers"] * 100) if mastery["totalAnswers"] else 0,
                "masteredPhonemes": mastery["mastered"], "weakPhonemes": mastery["weak"], "mastery": mastery["detail"],
                "completedDays": completed_days(user_id)}

    def admin_account_summary(account):
        user_id = account["id"]
        stats = stats_for(user_id)
        with db() as connection:
            last_attempt = connection.execute(
                "SELECT MAX(created_at) FROM attempts WHERE account_id = ?", (user_id,)
            ).fetchone()[0]
        return {
            "id": user_id, "nickname": account["nickname"], "createdAt": account["created_at"],
            "lastPracticeAt": last_attempt, "xp": stats["xp"], "level": stats["level"], "title": stats["title"],
            "totalAnswers": stats["totalAnswers"], "accuracy": stats["accuracy"],
            "completedDays": stats["completedDays"], "courseDays": len(daily_sets()["days"]),
            "masteredCount": len(stats["masteredPhonemes"]), "weakPhonemes": stats["weakPhonemes"],
        }

    def feedback_payload(row):
        return {
            "id": row["id"], "category": row["category"], "description": row["description"],
            "contact": row["contact"], "page": row["page"], "appVersion": row["app_version"],
            "status": row["status"], "createdAt": row["created_at"], "resolvedAt": row["resolved_at"],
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
        return account_page("practice", mode="daily", day=day_number)

    @app.get("/practice/free")
    def free_page():
        return account_page("practice", mode="free", day=None)

    @app.get("/library")
    def library_page():
        return account_page("library")

    @app.get("/rewards")
    def rewards_page():
        return account_page("rewards")

    @app.get("/parent")
    def parent_page():
        return render_template("index.html", page="parent")

    @app.post("/api/admin/session")
    def parent_session():
        pin = (request.get_json(silent=True) or {}).get("pin")
        if pin != app.config["ADMIN_PIN"]:
            return jsonify(error="管理 PIN 不正确。"), 403
        session["parent_verified"] = True
        return jsonify(verified=True)

    @app.delete("/api/admin/session")
    def clear_parent_session():
        session.pop("parent_verified", None)
        return "", 204

    @app.get("/api/admin/status")
    def parent_status():
        return jsonify(verified=bool(session.get("parent_verified")))

    @app.post("/api/admin/accounts")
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
        return jsonify(id=cursor.lastrowid, nickname=nickname), 201

    @app.get("/api/admin/overview")
    def admin_overview():
        _, error = require_parent()
        if error:
            return error
        with db() as connection:
            accounts = connection.execute(
                "SELECT id, nickname, created_at FROM accounts ORDER BY created_at"
            ).fetchall()
            feedback_counts = dict(connection.execute(
                "SELECT status, COUNT(*) FROM feedback GROUP BY status"
            ).fetchall())
        return jsonify(
            learners=[admin_account_summary(account) for account in accounts],
            feedback={"open": feedback_counts.get("open", 0), "resolved": feedback_counts.get("resolved", 0)},
        )

    @app.get("/api/admin/accounts/<int:user_id>")
    def admin_account_detail(user_id):
        _, error = require_parent()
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
            recentAttempts=[dict(row) for row in recent],
        )

    @app.put("/api/admin/accounts/<int:user_id>/pin")
    def reset_account_pin(user_id):
        _, error = require_parent()
        if error:
            return error
        pin = (request.get_json(silent=True) or {}).get("pin")
        if not valid_pin(pin):
            return jsonify(error="请输入四位数字的新 PIN。"), 400
        with db() as connection:
            cursor = connection.execute("UPDATE accounts SET pin_hash = ? WHERE id = ?", (pin_hash(pin), user_id))
        if not cursor.rowcount:
            return jsonify(error="没有找到该学习者。"), 404
        return jsonify(updated=True)

    @app.delete("/api/admin/accounts/<int:user_id>")
    def delete_account(user_id):
        _, error = require_parent()
        if error:
            return error
        with db() as connection:
            exists = connection.execute("SELECT 1 FROM accounts WHERE id = ?", (user_id,)).fetchone()
            if not exists:
                return jsonify(error="没有找到该学习者。"), 404
            connection.execute("DELETE FROM attempts WHERE account_id = ?", (user_id,))
            connection.execute("DELETE FROM xp_awards WHERE account_id = ?", (user_id,))
            connection.execute("DELETE FROM account_stickers WHERE account_id = ?", (user_id,))
            connection.execute("DELETE FROM accounts WHERE id = ?", (user_id,))
        if session.get("account_id") == user_id:
            session.pop("account_id", None)
        return "", 204

    @app.post("/api/feedback")
    def create_feedback():
        data = request.get_json(silent=True) or {}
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
                "INSERT INTO feedback(category, description, contact, page, app_version) VALUES (?, ?, ?, ?, ?)",
                (category, description, contact, page, app_version),
            )
        return jsonify(id=cursor.lastrowid), 201

    @app.get("/api/admin/feedback")
    def admin_feedback():
        _, error = require_parent()
        if error:
            return error
        status = request.args.get("status", "open")
        if status not in {"open", "resolved", "all"}:
            return jsonify(error="无效的反馈筛选条件。"), 400
        query, arguments = "SELECT * FROM feedback", ()
        if status != "all":
            query += " WHERE status = ?"
            arguments = (status,)
        with db() as connection:
            rows = connection.execute(query + " ORDER BY id DESC", arguments).fetchall()
        return jsonify(items=[feedback_payload(row) for row in rows])

    @app.patch("/api/admin/feedback/<int:feedback_id>")
    def update_feedback(feedback_id):
        _, error = require_parent()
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
        return jsonify(updated=True)

    @app.get("/api/admin/feedback.csv")
    def export_feedback():
        _, error = require_parent()
        if error:
            return error
        with db() as connection:
            rows = connection.execute("SELECT * FROM feedback ORDER BY id DESC").fetchall()
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ID", "类别", "描述", "联系方式", "提交页面", "应用版本", "状态", "提交时间", "处理时间"])
        for row in rows:
            item = feedback_payload(row)
            writer.writerow([item["id"], item["category"], item["description"], item["contact"], item["page"], item["appVersion"], item["status"], item["createdAt"], item["resolvedAt"] or ""])
        return Response("\ufeff" + output.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=sound-step-feedback.csv"})

    @app.post("/api/login")
    def login():
        data = request.get_json(silent=True) or {}
        with db() as connection:
            account = connection.execute("SELECT * FROM accounts WHERE nickname = ?", ((data.get("nickname") or "").strip(),)).fetchone()
        if not account or not valid_pin(data.get("pin")) or not pin_matches(data["pin"], account["pin_hash"]):
            return jsonify(error="昵称或 PIN 不正确。"), 401
        session.clear()
        session["account_id"] = account["id"]
        return jsonify(stats_for(account["id"]))

    @app.get("/api/accounts")
    def accounts():
        with db() as connection:
            rows = connection.execute("SELECT nickname FROM accounts ORDER BY created_at").fetchall()
        return jsonify([row["nickname"] for row in rows])

    @app.post("/api/logout")
    def logout():
        session.clear()
        return "", 204

    @app.get("/api/me")
    @app.get("/api/stats")
    def stats():
        user_id, error = require_account()
        if error:
            return error
        return jsonify(stats_for(user_id))

    @app.get("/api/days")
    def day_plan():
        user_id, error = require_account()
        if error:
            return error
        with db() as connection:
            completed = {row[0] for row in connection.execute("SELECT DISTINCT question_id FROM attempts WHERE account_id = ? AND question_id IS NOT NULL", (user_id,))}
        plan = daily_sets()
        result = []
        for day in plan["days"]:
            unanswered = next((index for index, question in enumerate(day["questions"]) if question["id"] not in completed), None)
            result.append({"day": day["day"], "questionCount": len(day["questions"]),
                           "completedCount": sum(question["id"] in completed for question in day["questions"]),
                           "nextQuestionIndex": unanswered})
        return jsonify(meta=plan["meta"], days=result)

    @app.get("/api/days/<int:day_number>/questions/<int:question_index>")
    def daily_question(day_number, question_index):
        _, error = require_account()
        if error:
            return error
        payload = make_daily_question(day_number, question_index)
        return jsonify(payload) if payload else (jsonify(error="没有找到这道每日练习。"), 404)

    @app.post("/api/free/round")
    def free_round():
        _, error = require_account()
        if error:
            return error
        sequence = ["odd_one_out"] * 4 + ["phoneme_to_word"] * 3 + ["fill"] * 3
        random.shuffle(sequence)
        used, questions = set(), []
        for question_type in sequence:
            question = build_free_question(question_type, used)
            if not question:
                return jsonify(error="补充词库暂时无法组成完整训练，请稍后再试。"), 409
            used.add(question["wordId"])
            questions.append(question)
        return jsonify(total=len(questions), questions=questions)

    @app.get("/api/library/phonemes")
    def library_phonemes():
        user_id, error = require_account()
        if error:
            return error
        mastery = {item["phoneme"]: item for item in mastery_for(user_id)["detail"]}
        result = []
        for sound in all_phonemes():
            example = next(word for word in words() if sound in word["phonemes"])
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

    @app.post("/api/answers")
    def answer():
        user_id, error = require_account()
        if error:
            return error
        data = request.get_json(silent=True) or {}
        question = session.get("questions", {}).pop(data.get("questionId"), None)
        session.modified = True
        if not question:
            return jsonify(error="题目已失效，请重新开始。"), 400
        submitted = str(data.get("answer", ""))
        canonical = lambda value: re.sub(r"[\s/\[\]]", "", str(value).lower().replace(":", "ː"))
        correct = canonical(submitted) == canonical(question["answer"]) if question["fill"] else submitted == question["answer"]
        xp_awarded = 0
        with db() as connection:
            connection.execute("""INSERT INTO attempts(account_id, word_id, target_phoneme, question_id, question_type, selected_answer, is_correct, training_mode)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                               (user_id, question["word_id"], question["target"], question["award_key"].removeprefix("daily:") if question["training_mode"] == "daily" else None,
                                question["type"], submitted, correct, question["training_mode"]))
            if correct:
                cursor = connection.execute("INSERT OR IGNORE INTO xp_awards(account_id, award_key, xp) VALUES (?, ?, 10)", (user_id, question["award_key"]))
                if cursor.rowcount:
                    xp_awarded = 10
                    connection.execute("UPDATE accounts SET xp = xp + ? WHERE id = ?", (xp_awarded, user_id))
        new_stickers = reconcile_stickers(user_id) if correct else []
        return jsonify(correct=correct, correctAnswer=question["answer"], targetPhoneme=question["target"], trainingMode=question["training_mode"],
                       choiceExplanations=question["choice_explanations"],
                       xpAwarded=xp_awarded, newStickers=new_stickers, stats=stats_for(user_id))

    @app.get("/audio/<path:asset>")
    def audio(asset):
        if Path(asset).suffix not in {".mp3", ".ogg", ".m4a"}:
            return jsonify(error="不支持的音频格式。"), 404
        return send_from_directory(app.config["AUDIO_FOLDER"], asset)

    init_db()
    return app


app = create_app()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8501, debug=True)
