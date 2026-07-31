import hashlib
import json
import os
import random
import re
import secrets
import sqlite3
from collections import defaultdict
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory, session


ROOT = Path(__file__).parent
VOWELS = {"iː", "ɪ", "e", "æ", "ʌ", "ɒ", "uː", "ʊ", "ɑː", "ɜː", "ə", "eɪ", "aɪ", "ɔɪ", "aʊ", "əʊ", "ɪə", "eə", "ʊə"}
CONFUSABLES = [("iː", "ɪ"), ("e", "æ"), ("ʌ", "ɑː"), ("uː", "ʊ"), ("s", "θ"), ("v", "w")]


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("PHONICS_SECRET", "change-this-before-sharing"),
        DATABASE=str(ROOT / "data" / "phonics.db"),
        WORDS_FILE=str(ROOT / "data" / "words.json"),
        DAILY_SETS_FILE=str(ROOT / "data" / "daily_sets.json"),
        AUDIO_FOLDER=str(ROOT / "static" / "audio"),
        ADMIN_PIN=os.environ.get("PHONICS_ADMIN_PIN", "2468"),
    )
    if test_config:
        app.config.update(test_config)

    def db():
        connection = sqlite3.connect(app.config["DATABASE"])
        connection.row_factory = sqlite3.Row
        return connection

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
                    question_id TEXT,
                    question_type TEXT NOT NULL, selected_answer TEXT NOT NULL,
                    is_correct INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY(account_id) REFERENCES accounts(id)
                );
            """)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(attempts)")}
            if "question_id" not in columns:
                connection.execute("ALTER TABLE attempts ADD COLUMN question_id TEXT")

    def words():
        with open(app.config["WORDS_FILE"], encoding="utf-8") as file:
            return json.load(file)

    def daily_sets():
        with open(app.config["DAILY_SETS_FILE"], encoding="utf-8") as file:
            return json.load(file)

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

    def audio_url(asset):
        return f"/audio/{asset}" if asset else None

    def choices_for(answer, pool):
        alternatives = [item for item in pool if item != answer]
        chosen = random.sample(alternatives, min(2, len(alternatives)))
        result = chosen + [answer]
        random.shuffle(result)
        return result

    def target_for(word, mode):
        targets = word.get("targets", word["phonemes"])
        if mode == "vowel":
            targets = [sound for sound in targets if sound in VOWELS]
        elif mode == "consonant":
            targets = [sound for sound in targets if sound not in VOWELS]
        return random.choice(targets or word["phonemes"])

    def make_question(mode, question_type, user_id):
        pool = words()
        if mode == "mistakes":
            with db() as connection:
                missed = connection.execute(
                    "SELECT DISTINCT word_id FROM attempts WHERE account_id = ? AND is_correct = 0", (user_id,)
                ).fetchall()
            missed_ids = {row["word_id"] for row in missed}
            pool = [word for word in pool if word["id"] in missed_ids]
            if not pool:
                return None
        if mode in {"vowel", "consonant"}:
            pool = [word for word in pool if any((sound in VOWELS) == (mode == "vowel") for sound in word.get("targets", word["phonemes"]))]
        word = random.choice(pool)
        target = target_for(word, mode)
        all_sounds = sorted({sound for item in words() for sound in item["phonemes"]} | VOWELS)
        payload = {
            "id": secrets.token_urlsafe(12), "type": question_type,
            "word": word["word"], "wordId": word["id"], "audioUrl": audio_url(word.get("audio")),
        }
        answer = target
        if question_type == "sound_to_word":
            candidates = [item for item in words() if target in item["phonemes"]]
            distractors = [item for item in words() if target not in item["phonemes"]]
            correct_word = random.choice(candidates)
            selected = random.sample(distractors, min(2, len(distractors))) + [correct_word]
            random.shuffle(selected)
            payload.update({
                "targetPhoneme": target,
                "phonemeAudioUrl": audio_url(f"phonemes/{target}.mp3"),
                "choices": [{"id": item["id"], "label": item["word"], "audioUrl": audio_url(item.get("audio"))} for item in selected],
            })
            answer, word = correct_word["id"], correct_word
        else:
            if question_type == "confusable":
                pair = next((pair for pair in CONFUSABLES if target in pair), None)
                sound_pool = list(pair) if pair else all_sounds
            else:
                sound_pool = all_sounds
            payload.update({"choices": choices_for(target, sound_pool)})
            if question_type == "confusable":
                payload["prompt"] = "这个单词中的目标音素是什么？"
        session.setdefault("questions", {})
        questions = session["questions"]
        questions[payload["id"]] = {"answer": answer, "word_id": word["id"], "target": target, "type": question_type}
        session["questions"] = questions
        session.modified = True
        return payload

    def make_daily_question(day_number, question_index):
        plan = daily_sets()
        day = next((item for item in plan["days"] if item["day"] == day_number), None)
        if not day or question_index < 0 or question_index >= len(day["questions"]):
            return None
        source = day["questions"][question_index]
        word_map = {word["id"]: word for word in words()}
        payload = {key: value for key, value in source.items() if key != "answer"}
        target = ""
        word_id = source.get("wordId", source["answer"])
        if source["type"] == "odd_one_out":
            payload["choices"] = [{
                "id": choice["wordId"], "label": word_map[choice["wordId"]]["word"],
                "ipa": word_map[choice["wordId"]]["ipa"], "focusPhoneme": choice["focusPhoneme"],
                "audioUrl": audio_url(word_map[choice["wordId"]].get("audio")),
            } for choice in source["choices"]]
            target = next(choice["focusPhoneme"] for choice in source["choices"] if choice["wordId"] == source["answer"])
        elif source["type"] == "phoneme_to_word":
            payload["choices"] = [{
                "id": item, "label": word_map[item]["word"], "audioUrl": audio_url(word_map[item].get("audio")),
            } for item in source["choices"]]
            payload["phonemeAudioUrl"] = audio_url(f"phonemes/{source['phoneme']}.m4a")
            target = source["phoneme"]
        else:
            word = word_map[source["wordId"]]
            payload.update(word=word["word"], ipa=word["ipa"], audioUrl=audio_url(word.get("audio")))
            target = word["targets"][0]
        session.setdefault("questions", {})
        questions = session["questions"]
        questions[source["id"]] = {
            "answer": source["answer"], "word_id": word_id, "target": target,
            "type": source["type"], "question_id": source["id"], "fill": source["type"] == "fill",
        }
        session["questions"] = questions
        session.modified = True
        return payload

    def stats_for(user_id):
        with db() as connection:
            account = connection.execute("SELECT nickname, xp, level FROM accounts WHERE id = ?", (user_id,)).fetchone()
            attempts = connection.execute(
                "SELECT target_phoneme, is_correct FROM attempts WHERE account_id = ? ORDER BY id DESC", (user_id,)
            ).fetchall()
        recent = defaultdict(list)
        errors = defaultdict(int)
        correct = 0
        for attempt in attempts:
            correct += attempt["is_correct"]
            if len(recent[attempt["target_phoneme"]]) < 5:
                recent[attempt["target_phoneme"]].append(attempt["is_correct"])
            if not attempt["is_correct"]:
                errors[attempt["target_phoneme"]] += 1
        mastered = [sound for sound, values in recent.items() if len(values) == 5 and sum(values) >= 4]
        weak = [sound for sound, _ in sorted(errors.items(), key=lambda item: item[1], reverse=True)[:3]]
        return {
            "nickname": account["nickname"], "xp": account["xp"], "level": account["level"],
            "totalAnswers": len(attempts), "accuracy": round(correct / len(attempts) * 100) if attempts else 0,
            "masteredPhonemes": mastered, "weakPhonemes": weak,
        }

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.post("/api/admin/accounts")
    def create_account():
        data = request.get_json(silent=True) or {}
        nickname, pin = (data.get("nickname") or "").strip(), data.get("pin")
        if data.get("adminPin") != app.config["ADMIN_PIN"]:
            return jsonify(error="管理 PIN 不正确。"), 403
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

    @app.post("/api/login")
    def login():
        data = request.get_json(silent=True) or {}
        with db() as connection:
            account = connection.execute("SELECT * FROM accounts WHERE nickname = ?", ((data.get("nickname") or "").strip(),)).fetchone()
        if not account or not valid_pin(data.get("pin")) or not pin_matches(data["pin"], account["pin_hash"]):
            return jsonify(error="昵称或 PIN 不正确。"), 401
        session.clear()
        session["account_id"] = account["id"]
        return jsonify(nickname=account["nickname"], xp=account["xp"], level=account["level"])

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
    def me():
        user_id, error = require_account()
        if error:
            return error
        return jsonify(stats_for(user_id))

    @app.get("/api/question")
    def question():
        user_id, error = require_account()
        if error:
            return error
        mode = request.args.get("mode", "all")
        question_type = request.args.get("type", "word_to_sound")
        if mode not in {"all", "vowel", "consonant", "confusable", "mistakes"} or question_type not in {"word_to_sound", "sound_to_word", "confusable"}:
            return jsonify(error="无效的训练模式或题型。"), 400
        payload = make_question(mode, question_type, user_id)
        if not payload:
            return "", 204
        return jsonify(payload)

    @app.get("/api/days")
    def day_plan():
        user_id, error = require_account()
        if error:
            return error
        plan = daily_sets()
        with db() as connection:
            completed = {row[0] for row in connection.execute(
                "SELECT DISTINCT question_id FROM attempts WHERE account_id = ? AND question_id IS NOT NULL", (user_id,)
            )}
        return jsonify(meta=plan["meta"], days=[{
            "day": day["day"], "questionCount": len(day["questions"]),
            "completedCount": sum(question["id"] in completed for question in day["questions"]),
        } for day in plan["days"]])

    @app.get("/api/days/<int:day_number>/questions/<int:question_index>")
    def daily_question(day_number, question_index):
        user_id, error = require_account()
        if error:
            return error
        payload = make_daily_question(day_number, question_index)
        if not payload:
            return jsonify(error="没有找到这道每日练习。"), 404
        return jsonify(payload)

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
        correct = canonical(submitted) == canonical(question["answer"]) if question.get("fill") else submitted == question["answer"]
        with db() as connection:
            connection.execute(
                "INSERT INTO attempts (account_id, word_id, target_phoneme, question_id, question_type, selected_answer, is_correct) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, question["word_id"], question["target"], question.get("question_id"), question["type"], submitted, correct),
            )
            if correct:
                connection.execute("UPDATE accounts SET xp = xp + 10, level = MIN(4, 1 + (xp + 10) / 100) WHERE id = ?", (user_id,))
        return jsonify(correct=correct, correctAnswer=question["answer"], targetPhoneme=question["target"], stats=stats_for(user_id))

    @app.get("/api/stats")
    def stats():
        user_id, error = require_account()
        if error:
            return error
        return jsonify(stats_for(user_id))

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
