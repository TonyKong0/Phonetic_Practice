import json
import random
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORDS_FILE = ROOT / "data/words.json"
OUTPUT = ROOT / "data/daily_sets.json"
SOUND_ORDER = [
    "iː", "ɪ", "e", "æ", "ɑː", "ɒ", "ɔː", "ʊ", "uː", "ʌ", "ɜː", "ə",
    "eɪ", "aɪ", "ɔɪ", "əʊ", "aʊ", "ɪə", "eə", "ʊə",
    "p", "b", "t", "d", "k", "ɡ", "f", "v", "θ", "ð", "s", "z", "ʃ", "ʒ",
    "tʃ", "dʒ", "m", "n", "ŋ", "h", "l", "r", "j", "w",
]


def main():
    words = json.loads(WORDS_FILE.read_text(encoding="utf-8"))
    by_id = {word["id"]: word for word in words}
    by_sound = {sound: [word for word in words if sound in word["phonemes"]] for sound in SOUND_ORDER}
    missing = [sound for sound, entries in by_sound.items() if not entries]
    if missing:
        raise ValueError(f"Missing words for phonemes: {missing}")
    rng = random.Random(20260731)
    usage = defaultdict(int)
    odd_sounds = [sound for sound in SOUND_ORDER if len(by_sound[sound]) >= 2]

    def pick(candidates, count=1, excluded=()):
        candidates = [word for word in candidates if word["id"] not in excluded]
        selected = []
        for _ in range(count):
            minimum = min(usage[word["id"]] for word in candidates)
            pool = [word for word in candidates if usage[word["id"]] == minimum]
            word = rng.choice(pool)
            selected.append(word)
            candidates.remove(word)
            usage[word["id"]] += 1
        return selected

    days = []
    odd_index = 0
    sound_index = 0
    fill_pool = words[:]
    for day_number in range(1, 11):
        questions = []
        for item in range(8):
            shared = odd_sounds[odd_index % len(odd_sounds)]
            odd_index += 1
            same = pick(by_sound[shared], 2)
            other_sound = next(sound for sound in SOUND_ORDER if sound != shared and any(shared not in word["phonemes"] for word in by_sound[sound]))
            odd = pick([word for word in by_sound[other_sound] if shared not in word["phonemes"]], 1, {word["id"] for word in same})[0]
            choices = [{"wordId": word["id"]} for word in same]
            choices.append({"wordId": odd["id"]})
            rng.shuffle(choices)
            questions.append({
                "id": f"D{day_number:02d}-A{item + 1:02d}", "type": "odd_one_out",
                "prompt": f"听三个单词，辨别 /{shared}/ 音，选出发音不同的一项。",
                "phoneme": shared, "answerPhoneme": other_sound,
                "choices": choices, "answer": odd["id"],
            })
        for item in range(8):
            sound = SOUND_ORDER[sound_index % len(SOUND_ORDER)]
            sound_index += 1
            correct = pick(by_sound[sound], 1)[0]
            distractors = pick([word for word in words if sound not in word["phonemes"]], 2, {correct["id"]})
            choice_ids = [correct["id"], *(word["id"] for word in distractors)]
            rng.shuffle(choice_ids)
            questions.append({
                "id": f"D{day_number:02d}-B{item + 1:02d}", "type": "phoneme_to_word",
                "prompt": f"哪个单词包含音素 /{sound}/？", "phoneme": sound,
                "choices": choice_ids, "answer": correct["id"],
            })
        for item in range(8):
            word = pick(fill_pool, 1)[0]
            direction = "ipa_to_word" if (day_number + item) % 2 else "word_to_ipa"
            questions.append({
                "id": f"D{day_number:02d}-C{item + 1:02d}", "type": "fill",
                "direction": direction,
                "prompt": f"根据音标写单词：{word['ipa']}" if direction == "ipa_to_word" else f"写出 {word['word']} 的音标。",
                "wordId": word["id"], "answer": word["word"] if direction == "ipa_to_word" else word["ipa"],
            })
        days.append({"day": day_number, "questions": questions})

    all_questions = [question for day in days for question in day["questions"]]
    covered_sounds = set()
    exposed_words = set()
    for question in all_questions:
        if question["type"] == "odd_one_out":
            covered_sounds.update({question["phoneme"], question["answerPhoneme"]})
            exposed_words.update(choice["wordId"] for choice in question["choices"])
        elif question["type"] == "phoneme_to_word":
            covered_sounds.add(question["phoneme"])
            exposed_words.update(question["choices"])
        else:
            exposed_words.add(question["wordId"])
    payload = {
        "meta": {
            "days": 10, "questionsPerDay": 24, "questionsPerType": 8,
            "coveredPhonemes": sorted(covered_sounds), "exposedWordCount": len(exposed_words),
            "sourceWordCount": len(by_id), "seed": 20260731,
        },
        "days": days,
    }
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote 240 questions; exposed {len(exposed_words)}/{len(words)} words; covered {len(covered_sounds)}/44 phonemes")


if __name__ == "__main__":
    main()
