import csv
import json
import re
from collections import defaultdict
from pathlib import Path

import pdfplumber


ROOT = Path(__file__).resolve().parents[1]
LEGACY = ROOT / "data/sources/广州版英语3-6年级单词汇总-带音标.pdf"
NEW_34 = ROOT / "data/sources/新版3-4年级词汇表汇总.pdf"
NEW_TERMS = ROOT / "data/new_curriculum_terms.tsv"
OUTPUT = ROOT / "data/words.json"
PAGE_SCOPE = {
    **{page: (3, "上") for page in range(1, 4)},
    **{page: (3, "下") for page in range(4, 7)},
    **{page: (4, "上") for page in range(7, 10)},
    **{page: (4, "下") for page in range(10, 13)},
    **{page: (5, "上") for page in range(13, 17)},
    **{page: (5, "下") for page in range(17, 20)},
    **{page: (6, "上") for page in range(20, 24)},
}
MULTI = ["tʃ", "dʒ", "iː", "uː", "ɑː", "ɔː", "ɜː", "eɪ", "aɪ", "ɔɪ", "aʊ", "əʊ", "ɪə", "eə", "ʊə"]
SINGLE = set("ɪeæʌɒʊəpbtdkɡfvθðszʃʒhmnŋlrjw")
EXCLUDED = {"after school", "all day", "come in", "have lessons", "have meals", "how are you", "look for", "more than", "over there", "take a shower"}
MEANING_FIXES = {
    "bamboo": "竹子", "big": "大的", "here": "这里", "if": "如果", "later": "稍后；后来",
    "open": "打开", "place": "地方", "purple": "紫色", "round": "圆的", "secret": "秘密",
    "sour": "酸的", "special": "特别的", "them": "他们；她们；它们（宾格）", "thing": "东西",
    "thirteen": "十三", "up": "向上", "visit": "参观；拜访",
}


def normalise_ipa(value):
    value = value.strip("[]/ ").replace(":", "ː").replace("g", "ɡ")
    value = value.replace("əu", "əʊ").replace("ei", "eɪ").replace("ai", "aɪ").replace("au", "aʊ")
    value = value.replace("号", "").replace("'", "ˈ").replace("(r)", "").replace("(ə)", "ə")
    value = value.split(";", 1)[0].split("  ", 1)[0].strip(" ,")
    return f"/{value}/"


def phonemes(ipa):
    text = ipa.strip("/").replace("g", "ɡ")
    found = []
    i = 0
    while i < len(text):
        match = next((sound for sound in MULTI if text.startswith(sound, i)), None)
        if match:
            found.append(match)
            i += len(match)
        elif text[i] in SINGLE:
            found.append(text[i])
            i += 1
        else:
            i += 1
    return list(dict.fromkeys(found))


def clean_word(value):
    value = re.sub(r"(?<=[A-Za-z])[公众语英版州广](?=[A-Za-z])", "", value)
    return value.strip(" .,:;!?()[]").replace("’", "'")


def extract_legacy():
    entries = []
    with pdfplumber.open(LEGACY) as pdf:
        for page_number, scope in PAGE_SCOPE.items():
            words = pdf.pages[page_number - 1].extract_words(x_tolerance=1, y_tolerance=2)
            lines = []
            for column in (0, 1):
                column_words = [token for token in words if (token["x0"] < 300) == (column == 0)]
                for token in sorted(column_words, key=lambda item: (item["top"], item["x0"])):
                    line = next((row for row in reversed(lines) if row[0] == column and abs(row[1] - token["top"]) <= 3.2), None)
                    if line:
                        line[2].append(token)
                        line[1] = sum(item["top"] for item in line[2]) / len(line[2])
                    else:
                        lines.append([column, token["top"], [token]])
            for _, _, tokens in lines:
                text = " ".join(item["text"] for item in sorted(tokens, key=lambda item: item["x0"]))
                match = re.search(r"\[([^\]]+)\]", text)
                if not match:
                    continue
                before = re.sub(r"(?<=[A-Za-z])[公众语英版州广](?=[A-Za-z])", "", text[:match.start()].strip())
                chinese = re.search(r"[\u4e00-\u9fff]", before)
                if chinese:
                    word = clean_word(before[:chinese.start()])
                    meaning = before[chinese.start():].strip()
                else:
                    word = clean_word(before)
                    after = text[match.end():].strip()
                    meaning_match = re.search(r"[\u4e00-\u9fff].*", after)
                    meaning = meaning_match.group(0) if meaning_match else ""
                if not re.fullmatch(r"[A-Za-z][A-Za-z' -]{0,28}", word) or word.lower().startswith(("unit ", "module ")):
                    continue
                if len(word.split()) > 3 or "=" in word or word.endswith("?"):
                    continue
                grade, semester = scope
                entries.append({
                    "word": word, "ipa": normalise_ipa(match.group(1)), "meaning": meaning,
                    "grade": grade, "semester": semester, "unit": "legacy",
                    "source": "广州版英语3-6年级单词汇总-带音标.pdf", "page": page_number,
                })
    return entries


def new_terms():
    rows = []
    grade_names = {5: "五", 6: "六"}
    with NEW_TERMS.open(encoding="utf-8") as stream:
        for row in csv.DictReader(stream, delimiter="\t"):
            grade = int(row["grade"])
            rows.append({
                "word": row["word"], "ipa": row["ipa"], "meaning": row["meaning"],
                "grade": grade, "semester": row["semester"], "unit": row["unit"],
                "source": f"2026{grade_names[grade]}上新教材词汇表.pdf", "page": int(row["source_page"]),
            })
    return rows


def main():
    merged = {}
    new_34_pages = []
    with pdfplumber.open(NEW_34) as pdf:
        new_34_pages = [(page.extract_text() or "").lower() for page in pdf.pages]
    for row in extract_legacy() + new_terms():
        if row["word"] == "T-shirt T":
            row.update(word="T-shirt", meaning="T恤", ipa="/ˈtiː ʃɜːt/")
        key = row["word"].lower()
        if key in EXCLUDED:
            continue
        row["meaning"] = row["meaning"] or MEANING_FIXES.get(key, "")
        entry = merged.setdefault(key, {
            "id": re.sub(r"[^a-z0-9]+", "-", key).strip("-"), "word": row["word"],
            "ipa": row["ipa"], "meaning": row["meaning"], "phonemes": phonemes(row["ipa"]),
            "targets": phonemes(row["ipa"]), "curriculum": [], "sourceRefs": [],
            "audio": f"words/{re.sub(r'[^a-z0-9]+', '-', key).strip('-')}.m4a",
        })
        curriculum = {"grade": row["grade"], "semester": row["semester"], "unit": row["unit"]}
        source = {"file": row["source"], "page": row["page"]}
        if curriculum not in entry["curriculum"]:
            entry["curriculum"].append(curriculum)
        if source not in entry["sourceRefs"]:
            entry["sourceRefs"].append(source)
        if row["source"].startswith("2026"):
            entry.update(ipa=row["ipa"], meaning=row["meaning"], phonemes=phonemes(row["ipa"]), targets=phonemes(row["ipa"]))
        for page_number, page_text in enumerate(new_34_pages, 1):
            if re.search(rf"(?<![a-z]){re.escape(key)}(?![a-z])", page_text):
                ref = {"file": "新版3-4年级词汇表汇总.pdf", "page": page_number}
                if ref not in entry["sourceRefs"]:
                    entry["sourceRefs"].append(ref)
    result = sorted((entry for entry in merged.values() if entry["phonemes"]), key=lambda entry: entry["word"].lower())
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(result)} unique words to {OUTPUT}")
    print(f"Covered phonemes: {len({sound for entry in result for sound in entry['phonemes']})}")


if __name__ == "__main__":
    main()
