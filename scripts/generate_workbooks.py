"""Create A4-printable Sound Step practice, answer, and review books."""

import json
from collections import Counter, OrderedDict
from pathlib import Path

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
DAILY_SETS_FILE = ROOT / "data" / "daily_sets.json"
WORDS_FILE = ROOT / "data" / "words.json"
OUTPUT_DIR = ROOT / "output" / "pdf"
STUDENT_WORKBOOK = OUTPUT_DIR / "ipa-practice-student-workbook.pdf"
ANSWER_BOOK = OUTPUT_DIR / "ipa-practice-answer-book.pdf"
REVIEW_BOOK = OUTPUT_DIR / "ipa-practice-review-book.pdf"
KAITI_PATH = Path("/System/Library/AssetsV2/com_apple_MobileAsset_Font8/88d6cc32a907955efa1d014207889413890573be.asset/AssetData/Kaiti.ttc")
UNICODE_FONT_PATHS = (
    Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
    Path("/System/Library/Fonts/STHeiti Medium.ttc"),
)
FONT_NAME = "IPAWorkbookUnicode"
CHINESE_FONT_NAME = "IPAWorkbookKaiti"
PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 42
INK = colors.HexColor("#173042")
ACCENT = colors.HexColor("#007C78")
RULE = colors.HexColor("#B8C8CD")
PAPER = colors.HexColor("#FFFDF8")
MUTED = colors.HexColor("#60747D")
AUTHOR = "Tony Richard Huang (黄嘉俊)"
DAILY_WORDS_PER_DAY = 56
DAILY_WORD_UNION = 536
INDEX_ROWS_PER_COLUMN = 38
CHOICE_FONT_SIZE = 10
CHOICE_BOX_SIZE = 9
ANSWER_LABEL_SIZE = 11


def load_content(daily_sets_file=DAILY_SETS_FILE, words_file=WORDS_FILE):
    plan = json.loads(Path(daily_sets_file).read_text(encoding="utf-8"))
    words = json.loads(Path(words_file).read_text(encoding="utf-8"))
    validate_plan(plan, words)
    return plan, {word["id"]: word for word in words}


def validate_plan(plan, words):
    word_ids = {word["id"] for word in words}
    meta, days = plan.get("meta", {}), plan.get("days", [])
    if meta.get("days") != 10 or len(days) != 10:
        raise ValueError("The workbook requires exactly 10 fixed daily sets.")
    if meta.get("questionsPerDay") != 24 or meta.get("questionsPerType") != 8:
        raise ValueError("The workbook requires 24 questions with 8 of each type per day.")
    for expected_day, day in enumerate(days, 1):
        questions = day.get("questions", [])
        if day.get("day") != expected_day or len(questions) != 24:
            raise ValueError(f"Day {expected_day} does not have 24 ordered questions.")
        if Counter(q.get("type") for q in questions) != {"odd_one_out": 8, "phoneme_to_word": 8, "fill": 8}:
            raise ValueError(f"Day {expected_day} must contain eight questions of each type.")
        for question in questions:
            references = question_word_ids(question)
            if question["type"] == "odd_one_out":
                if len(references) != 3 or question.get("answer") not in references:
                    raise ValueError(f"Invalid odd-one-out question: {question.get('id')}")
            elif question["type"] == "phoneme_to_word":
                if len(references) != 3 or question.get("answer") not in references:
                    raise ValueError(f"Invalid phoneme-to-word question: {question.get('id')}")
            elif not question.get("answer") or question.get("direction") not in {"ipa_to_word", "word_to_ipa"}:
                raise ValueError(f"Invalid fill question: {question.get('id')}")
            unknown = set(references) - word_ids
            if unknown:
                raise ValueError(f"Unknown word IDs in {question.get('id')}: {sorted(unknown)}")


def question_word_ids(question):
    if question["type"] == "odd_one_out":
        return [choice["wordId"] for choice in question["choices"]]
    if question["type"] == "phoneme_to_word":
        return list(question["choices"])
    return [question["wordId"]]


def daily_word_ids(day):
    """Return every presented word once, in the order learners encounter it."""
    return list(OrderedDict.fromkeys(word_id for question in day["questions"] for word_id in question_word_ids(question)))


def daily_phonemes(day):
    phonemes = []
    for question in day["questions"][:16]:
        if question["type"] == "odd_one_out":
            phonemes.extend(choice["focusPhoneme"] for choice in question["choices"])
        else:
            phonemes.append(question["phoneme"])
    return list(OrderedDict.fromkeys(phonemes))


def course_label(word):
    """Compress all curriculum placements into a stable, printable label."""
    semester_order = {"上": 0, "下": 1}
    grouped = {}
    for item in word["curriculum"]:
        key = (item["grade"], item["semester"])
        grouped.setdefault(key, set())
        if item["unit"] != "legacy":
            grouped[key].add(item["unit"])
    labels = []
    for (grade, semester), units in sorted(grouped.items(), key=lambda item: (item[0][0], semester_order.get(item[0][1], 9))):
        base = f"{grade}{semester}"
        if units:
            formatted_units = "、".join("复习" if unit == "Review" else f"U{unit}" for unit in sorted(units, key=str))
            base = f"{base} {formatted_units}"
        labels.append(base)
    return " / ".join(labels)


def alphabetical_index(words):
    """Group the complete word source by printable A-Z headings."""
    groups = OrderedDict()
    for word in sorted(words, key=lambda item: (item["word"].casefold(), item["id"])):
        letter = word["word"][0].upper()
        groups.setdefault(letter if letter.isalpha() else "#", []).append(word)
    return groups


def continuous_index_pages(words):
    """Pack A-Z headings and entries into continuous two-column index pages."""
    tokens = []
    for letter, group in alphabetical_index(words).items():
        tokens.append(("heading", letter))
        tokens.extend(("word", word) for word in group)

    page_capacity = INDEX_ROWS_PER_COLUMN * 2
    return [tokens[offset:offset + page_capacity] for offset in range(0, len(tokens), page_capacity)]


def register_font():
    if FONT_NAME in pdfmetrics.getRegisteredFontNames() and CHINESE_FONT_NAME in pdfmetrics.getRegisteredFontNames():
        return FONT_NAME
    unicode_path = next((candidate for candidate in UNICODE_FONT_PATHS if candidate.exists()), None)
    if not KAITI_PATH.exists() or not unicode_path:
        raise RuntimeError("Kaiti Chinese and Unicode IPA fonts are required to build the workbooks.")
    pdfmetrics.registerFont(TTFont(CHINESE_FONT_NAME, str(KAITI_PATH)))
    pdfmetrics.registerFont(TTFont(FONT_NAME, str(unicode_path)))
    return FONT_NAME


def is_chinese(character):
    return chr(0x3400) <= character <= chr(0x9FFF)


def text_runs(text):
    runs = []
    for character in text:
        font = CHINESE_FONT_NAME if is_chinese(character) else FONT_NAME
        if runs and runs[-1][0] == font:
            runs[-1] = (font, runs[-1][1] + character)
        else:
            runs.append((font, character))
    return runs


def text_width(text, size):
    return sum(pdfmetrics.stringWidth(run, font, size) for font, run in text_runs(text))


def draw_text(pdf, x, y, text, size, alignment="left"):
    width = text_width(text, size)
    if alignment == "center":
        x -= width / 2
    elif alignment == "right":
        x -= width
    for font, run in text_runs(text):
        pdf.setFont(font, size)
        pdf.drawString(x, y, run)
        x += pdfmetrics.stringWidth(run, font, size)


def fit_text(pdf, text, max_width, size=10, minimum_size=7.5):
    candidate = size
    while candidate > minimum_size and text_width(text, candidate) > max_width:
        candidate -= 0.5
    return candidate


def ellipsize(text, max_width, size):
    if text_width(text, size) <= max_width:
        return text
    suffix = "..."
    result = ""
    for character in text:
        if text_width(result + character + suffix, size) > max_width:
            break
        result += character
    return result + suffix


def fill_page(pdf):
    pdf.setFillColor(PAPER)
    pdf.rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT, fill=1, stroke=0)


def draw_footer(pdf, text):
    pdf.setFillColor(MUTED)
    draw_text(pdf, PAGE_WIDTH / 2, 23, text, 8, "center")


def draw_header(pdf, day_number, title, page_label):
    fill_page(pdf)
    pdf.setFillColor(ACCENT)
    pdf.rect(0, PAGE_HEIGHT - 12, PAGE_WIDTH, 12, fill=1, stroke=0)
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 48, title, 18)
    pdf.setFillColor(ACCENT)
    draw_text(pdf, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 45, f"第 {day_number:02d} 天  |  {page_label}", 10, "right")
    pdf.setStrokeColor(RULE)
    pdf.line(MARGIN, PAGE_HEIGHT - 60, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 60)


def draw_review_header(pdf, title, page_label):
    fill_page(pdf)
    pdf.setFillColor(ACCENT)
    pdf.rect(0, PAGE_HEIGHT - 12, PAGE_WIDTH, 12, fill=1, stroke=0)
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 48, title, 18)
    pdf.setFillColor(ACCENT)
    draw_text(pdf, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 45, page_label, 10, "right")
    pdf.setStrokeColor(RULE)
    pdf.line(MARGIN, PAGE_HEIGHT - 60, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 60)


def section_title(pdf, y, label, subtitle):
    pdf.setFillColor(ACCENT)
    draw_text(pdf, MARGIN, y, label, 12)
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN + 38, y, subtitle, 10)
    return y - 23


def wrap_text(pdf, text, max_width, size=11):
    lines, current = [], ""
    prohibited_line_starts = "，。；：！？、】【》）”’"
    for character in text:
        candidate = current + character
        if current and text_width(candidate, size) > max_width:
            if character in prohibited_line_starts:
                current = candidate
            else:
                lines.append(current)
                current = character
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines or [""]


def draw_cover(pdf, title, subtitle):
    fill_page(pdf)
    pdf.setFillColor(ACCENT)
    pdf.rect(0, PAGE_HEIGHT - 18, PAGE_WIDTH, 18, fill=1, stroke=0)
    pdf.setFillColor(INK)
    draw_text(pdf, PAGE_WIDTH / 2, PAGE_HEIGHT - 105, "SOUND STEP", 17, "center")
    draw_text(pdf, PAGE_WIDTH / 2, PAGE_HEIGHT / 2 + 35, title, 27, "center")
    pdf.setFillColor(ACCENT)
    draw_text(pdf, PAGE_WIDTH / 2, PAGE_HEIGHT / 2 - 8, subtitle, 14, "center")
    pdf.setFillColor(INK)
    draw_text(pdf, PAGE_WIDTH / 2, 115, AUTHOR, 12, "center")
    pdf.setFillColor(MUTED)
    draw_text(pdf, PAGE_WIDTH / 2, 82, "English phonics · British IPA", 9, "center")


def draw_preface(pdf, answer=False):
    fill_page(pdf)
    pdf.setFillColor(ACCENT)
    pdf.rect(0, PAGE_HEIGHT - 12, PAGE_WIDTH, 12, fill=1, stroke=0)
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 66, "前言与使用说明", 22)
    pdf.setStrokeColor(RULE)
    pdf.line(MARGIN, PAGE_HEIGHT - 80, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 80)
    if answer:
        paragraphs = [
            "这本答案册与《Sound Step · IPA 每日练习册》配套使用，按天排列 10 天固定题集的参考答案。建议学习者先独立完成当天练习，再使用本册逐题核对；发现错误时，请回到题册重新读音并订正。答案中的音标采用英式 IPA 记法。选择题同时给出正确选项字母与内容，填空题保留题集给定的完整答案。",
        ]
    else:
        paragraphs = [
            "欢迎使用《Sound Step · IPA 每日练习册》。本册将常见英语音素拆分为 10 天、每天 24 题，适合打印后进行循序练习。",
            "每天先填写姓名、班级和日期，再依次完成“一、辨音题”“二、音标选词题”和“三、填空题”。选择题请在正确选项前的方框内打勾；填空题请在答题线上清楚书写单词或完整音标。",
            "建议先独立完成，不要边做边看答案。完成当天练习后，再使用配套答案册核对，并把错误题目重新读一遍。家长或老师可以根据每天一组的节奏进行提醒和复习。",
            "本册内容来自固定的 10 天题集，题目顺序和答案保持稳定，便于重复打印和长期练习。",
        ]
    y = PAGE_HEIGHT - 125
    for paragraph in paragraphs:
        for line in wrap_text(pdf, paragraph, PAGE_WIDTH - 2 * MARGIN, 12):
            pdf.setFillColor(INK)
            draw_text(pdf, MARGIN, y, line, 12)
            y -= 22
        y -= 13
    pdf.setFillColor(ACCENT)
    draw_text(pdf, MARGIN, y, f"作者：{AUTHOR}", 12)


def draw_back_cover(pdf, title):
    fill_page(pdf)
    pdf.setFillColor(ACCENT)
    pdf.rect(0, 0, PAGE_WIDTH, 16, fill=1, stroke=0)
    pdf.setFillColor(INK)
    draw_text(pdf, PAGE_WIDTH / 2, PAGE_HEIGHT / 2 + 22, "SOUND STEP", 18, "center")
    draw_text(pdf, PAGE_WIDTH / 2, PAGE_HEIGHT / 2 - 10, title, 12, "center")
    draw_text(pdf, PAGE_WIDTH / 2, 102, AUTHOR, 10, "center")
    pdf.setFillColor(MUTED)
    draw_text(pdf, PAGE_WIDTH / 2, 75, "供个人学习与课堂练习使用", 8, "center")


def draw_progress_page(pdf):
    fill_page(pdf)
    pdf.setFillColor(ACCENT)
    pdf.rect(0, PAGE_HEIGHT - 12, PAGE_WIDTH, 12, fill=1, stroke=0)
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 65, "十天练习完成记录", 21)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 95, "完成每天练习后，在相应日期旁打勾或写下需要复习的音素。", 11)
    y = PAGE_HEIGHT - 145
    for day in range(1, 11):
        pdf.setFillColor(INK)
        draw_text(pdf, MARGIN, y, f"第 {day:02d} 天", 12)
        pdf.setStrokeColor(RULE)
        pdf.rect(MARGIN + 62, y - 5, 16, 16, fill=0, stroke=1)
        pdf.line(MARGIN + 100, y - 1, PAGE_WIDTH - MARGIN, y - 1)
        y -= 48
    draw_footer(pdf, "Sound Step · 练习记录")


def choice_cells(question, word_map):
    if question["type"] == "odd_one_out":
        values = [f"{word_map[choice['wordId']]['word']} /{choice['focusPhoneme']}/" for choice in question["choices"]]
    else:
        values = [word_map[word_id]["word"] for word_id in question["choices"]]
    return [f"{marker}. {value}" for marker, value in zip("ABC", values)]


def draw_choice_row(pdf, y, question, word_map):
    available = PAGE_WIDTH - 2 * MARGIN
    column_width = available / 3
    for index, cell in enumerate(choice_cells(question, word_map)):
        x = MARGIN + index * column_width
        text_x = x + CHOICE_BOX_SIZE + 5
        text_width_available = column_width - CHOICE_BOX_SIZE - 13
        size = fit_text(pdf, cell, text_width_available, size=CHOICE_FONT_SIZE, minimum_size=7.5)
        pdf.setStrokeColor(INK)
        pdf.setLineWidth(0.8)
        pdf.rect(x, y - 2, CHOICE_BOX_SIZE, CHOICE_BOX_SIZE, fill=0, stroke=1)
        pdf.setFillColor(INK)
        draw_text(pdf, text_x, y, ellipsize(cell, text_width_available, size), size)


def draw_student_day_page_one(pdf, day, word_map):
    draw_header(pdf, day["day"], "Sound Step · IPA 每日练习", "第 1 页 / 2")
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 78, "姓名：____________________    班级：____________    日期：____________", 10)
    y = PAGE_HEIGHT - 112
    for label, subtitle, questions in (("一、", "辨音题：选出目标音素不同的一项", day["questions"][:8]), ("二、", "音标选词题：选出包含指定音素的单词", day["questions"][8:16])):
        y = section_title(pdf, y, label, subtitle)
        for index, question in enumerate(questions):
            number = (1 if label.startswith("一") else 9) + index
            prompt = f"{number:02d}. {question['prompt']}"
            pdf.setFillColor(INK)
            draw_text(pdf, MARGIN, y, prompt, fit_text(pdf, prompt, PAGE_WIDTH - 2 * MARGIN, size=10))
            y -= 16
            draw_choice_row(pdf, y, question, word_map)
            y -= 19
        y -= 5
    draw_footer(pdf, f"第 {day['day']} 天 · 请独立完成后再核对答案")


def draw_student_day_page_two(pdf, day, word_map):
    draw_header(pdf, day["day"], "Sound Step · IPA 每日练习", "第 2 页 / 2")
    y = PAGE_HEIGHT - 88
    y = section_title(pdf, y, "三、", "填空题：按题目要求写出答案")
    for index, question in enumerate(day["questions"][16:]):
        number = 17 + index
        prompt = f"{number:02d}. {question['prompt']}"
        lines = wrap_text(pdf, prompt, PAGE_WIDTH - 2 * MARGIN, 11)
        pdf.setFillColor(INK)
        for line in lines:
            draw_text(pdf, MARGIN, y, line, 11)
            y -= 17
        pdf.setFillColor(MUTED)
        draw_text(pdf, MARGIN, y - 21, "答：", ANSWER_LABEL_SIZE)
        pdf.setStrokeColor(ACCENT)
        pdf.line(MARGIN + text_width("答：", ANSWER_LABEL_SIZE) + 9, y - 36, PAGE_WIDTH - MARGIN, y - 36)
        y -= 56
    draw_footer(pdf, f"第 {day['day']} 天 · 三、填空题")


def answer_text(question, word_map):
    if question["type"] == "odd_one_out":
        choice = next(choice for choice in question["choices"] if choice["wordId"] == question["answer"])
        return f"{word_map[question['answer']]['word']} /{choice['focusPhoneme']}/"
    if question["type"] == "phoneme_to_word":
        return word_map[question["answer"]]["word"]
    return question["answer"]


def answer_choice_marker(question):
    if question["type"] == "fill":
        return ""
    return "ABC"[question_word_ids(question).index(question["answer"])]


def draw_answer_day_page(pdf, day, word_map):
    draw_header(pdf, day["day"], "Sound Step · IPA 每日练习答案", "答案")
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 78, "请在学生完成当天练习后使用本页核对。", 10)
    y = PAGE_HEIGHT - 112
    number = 1
    for label, subtitle, questions in (("一、", "辨音题", day["questions"][:8]), ("二、", "音标选词题", day["questions"][8:16]), ("三、", "填空题", day["questions"][16:])):
        y = section_title(pdf, y, label, subtitle)
        for question in questions:
            marker = answer_choice_marker(question)
            answer = answer_text(question, word_map)
            text = f"{number:02d}. {marker} · {answer}" if marker else f"{number:02d}. {answer}"
            pdf.setFillColor(INK)
            draw_text(pdf, MARGIN, y, text, fit_text(pdf, text, PAGE_WIDTH - 2 * MARGIN, size=11))
            pdf.setStrokeColor(RULE)
            pdf.line(MARGIN, y - 8, PAGE_WIDTH - MARGIN, y - 8)
            y -= 25
            number += 1
        y -= 4
    draw_footer(pdf, f"第 {day['day']} 天 · 固定 10 天题集")


def draw_answer_progress_page(pdf):
    draw_review_header(pdf, "Sound Step · IPA 每日练习答案", "学习记录")
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 92, "十天学习记录", 19)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 119, "核对答案后，记录完成日期、正确题数和需要再次练习的音素。", 10)
    y = PAGE_HEIGHT - 161
    columns = (MARGIN, MARGIN + 68, MARGIN + 128, MARGIN + 220, MARGIN + 320)
    headers = ("天数", "完成", "日期", "正确 / 24", "需复习音素")
    pdf.setFillColor(ACCENT)
    for x, label in zip(columns, headers):
        draw_text(pdf, x, y, label, 9)
    pdf.setStrokeColor(RULE)
    pdf.line(MARGIN, y - 8, PAGE_WIDTH - MARGIN, y - 8)
    y -= 40
    for day in range(1, 11):
        pdf.setFillColor(INK)
        draw_text(pdf, columns[0], y, f"第 {day:02d} 天", 11)
        pdf.setStrokeColor(INK)
        pdf.rect(columns[1], y - 2, 10, 10, fill=0, stroke=1)
        pdf.setStrokeColor(RULE)
        pdf.line(columns[2], y - 1, columns[2] + 58, y - 1)
        draw_text(pdf, columns[3], y, "____ / 24", 10)
        pdf.line(columns[4], y - 1, PAGE_WIDTH - MARGIN, y - 1)
        y -= 47
    draw_footer(pdf, "Sound Step · 答案册学习记录")


def draw_review_contents(pdf, plan, index_start_page):
    draw_review_header(pdf, "Sound Step · IPA 复习册", "目录")
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 92, "复习路径", 18)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 119, "按天复习当天出现的单词与音素，再使用字母总索引进行回查。", 10)
    y = PAGE_HEIGHT - 164
    for day in plan["days"]:
        draw_text(pdf, MARGIN, y, f"第 {day['day']:02d} 天 · 单词与音素复习", 11)
        draw_text(pdf, PAGE_WIDTH - MARGIN, y, str(day["day"] + 2), 10, "right")
        pdf.setStrokeColor(RULE)
        pdf.line(MARGIN, y - 8, PAGE_WIDTH - MARGIN, y - 8)
        y -= 31
    y -= 8
    draw_text(pdf, MARGIN, y, "字母总索引 · A-Z", 11)
    draw_text(pdf, PAGE_WIDTH - MARGIN, y, str(index_start_page), 10, "right")
    pdf.setStrokeColor(RULE)
    pdf.line(MARGIN, y - 8, PAGE_WIDTH - MARGIN, y - 8)
    draw_footer(pdf, "Sound Step · 复习册目录")


def draw_table_header(pdf, x, y, width):
    columns = (0.24, 0.25, 0.28, 0.23)
    labels = ("单词", "英式 IPA", "中文释义", "课程定位")
    cursor = x
    pdf.setFillColor(ACCENT)
    for fraction, label in zip(columns, labels):
        draw_text(pdf, cursor, y, label, 7.5)
        cursor += width * fraction
    pdf.setStrokeColor(RULE)
    pdf.line(x, y - 5, x + width, y - 5)
    return columns


def draw_word_entry(pdf, x, y, width, word, columns):
    values = (word["word"], word["ipa"], word["meaning"], course_label(word))
    cursor = x
    pdf.setFillColor(INK)
    for value, fraction in zip(values, columns):
        cell_width = width * fraction - 4
        size = fit_text(pdf, value, cell_width, size=8, minimum_size=7.5)
        draw_text(pdf, cursor, y, ellipsize(value, cell_width, size), size)
        cursor += width * fraction
    pdf.setStrokeColor(colors.HexColor("#D7E0E2"))
    pdf.line(x, y - 5, x + width, y - 5)


def draw_review_day_page(pdf, day, word_map):
    draw_header(pdf, day["day"], "Sound Step · IPA 复习册", "单词与音素")
    phonemes = "  ".join(f"/{phoneme}/" for phoneme in daily_phonemes(day))
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 84, "当日考查音素", 12)
    pdf.setFillColor(ACCENT)
    phoneme_lines = wrap_text(pdf, phonemes, PAGE_WIDTH - 2 * MARGIN - 104, 12)
    for line_number, line in enumerate(phoneme_lines):
        draw_text(pdf, MARGIN + 104, PAGE_HEIGHT - 84 - line_number * 18, line, 12)
    y = PAGE_HEIGHT - 142 - max(0, len(phoneme_lines) - 1) * 18
    gap = 16
    table_width = (PAGE_WIDTH - 2 * MARGIN - gap) / 2
    columns = draw_table_header(pdf, MARGIN, y, table_width)
    draw_table_header(pdf, MARGIN + table_width + gap, y, table_width)
    word_ids = daily_word_ids(day)
    midpoint = len(word_ids) // 2
    for column_index, ids in enumerate((word_ids[:midpoint], word_ids[midpoint:])):
        x = MARGIN + column_index * (table_width + gap)
        row_y = y - 23
        for word_id in ids:
            draw_word_entry(pdf, x, row_y, table_width, word_map[word_id], columns)
            row_y -= 20
    draw_footer(pdf, f"第 {day['day']} 天 · {len(word_ids)} 个当天出现的单词")


def draw_index_page(pdf, tokens, page_number):
    entries = [item for kind, item in tokens if kind == "word"]
    letters = [item for kind, item in tokens if kind == "heading"]
    first_letter = letters[0] if letters else entries[0]["word"][0].upper()
    last_letter = letters[-1] if letters else entries[-1]["word"][0].upper()
    draw_review_header(pdf, "Sound Step · IPA 复习册", f"{first_letter} - {last_letter} · 字母索引")
    pdf.setFillColor(INK)
    draw_text(pdf, MARGIN, PAGE_HEIGHT - 84, "字母总索引", 15)
    pdf.setFillColor(MUTED)
    draw_text(pdf, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - 82, f"{len(entries)} 个词", 9, "right")
    y = PAGE_HEIGHT - 110
    gap = 16
    table_width = (PAGE_WIDTH - 2 * MARGIN - gap) / 2
    columns = draw_table_header(pdf, MARGIN, y, table_width)
    draw_table_header(pdf, MARGIN + table_width + gap, y, table_width)
    for column_index, page_tokens in enumerate((tokens[:INDEX_ROWS_PER_COLUMN], tokens[INDEX_ROWS_PER_COLUMN:])):
        x = MARGIN + column_index * (table_width + gap)
        row_y = y - 22
        for kind, item in page_tokens:
            if kind == "heading":
                pdf.setFillColor(ACCENT)
                draw_text(pdf, x, row_y, item, 10)
                pdf.setStrokeColor(RULE)
                pdf.line(x + 16, row_y - 2, x + table_width, row_y - 2)
            else:
                draw_word_entry(pdf, x, row_y, table_width, item, columns)
            row_y -= 16
    draw_footer(pdf, f"{first_letter} - {last_letter} · {entries[0]['word']} - {entries[-1]['word']} · 第 {page_number} 页")


def write_workbook(path, plan, word_map, answer=False):
    pdf = canvas.Canvas(str(path), pagesize=A4, pageCompression=1)
    title = "Sound Step · IPA 每日练习答案册" if answer else "Sound Step · IPA 每日练习册"
    pdf.setTitle(title)
    pdf.setAuthor(AUTHOR)
    pdf.setSubject("Fixed 10-day IPA practice plan")
    draw_cover(pdf, title, "10 天 · 每天 24 题 · A4 打印版")
    pdf.showPage()
    draw_preface(pdf, answer)
    pdf.showPage()
    if answer:
        for day in plan["days"]:
            draw_answer_day_page(pdf, day, word_map)
            pdf.showPage()
        draw_answer_progress_page(pdf)
        pdf.showPage()
    else:
        for day in plan["days"]:
            draw_student_day_page_one(pdf, day, word_map)
            pdf.showPage()
            draw_student_day_page_two(pdf, day, word_map)
            pdf.showPage()
        draw_progress_page(pdf)
        pdf.showPage()
    draw_back_cover(pdf, "IPA 每日练习答案册" if answer else "IPA 每日练习册")
    pdf.showPage()
    pdf.save()


def write_review_book(path, plan, word_map):
    index_pages = continuous_index_pages(list(word_map.values()))
    index_start_page = 13
    pdf = canvas.Canvas(str(path), pagesize=A4, pageCompression=1)
    pdf.setTitle("Sound Step · IPA 复习册")
    pdf.setAuthor(AUTHOR)
    pdf.setSubject("Daily IPA review and complete alphabetical word index")
    draw_cover(pdf, "Sound Step · IPA 复习册", "10 天复习 · 全量字母索引 · A4 打印版")
    pdf.showPage()
    draw_review_contents(pdf, plan, index_start_page)
    pdf.showPage()
    for day in plan["days"]:
        draw_review_day_page(pdf, day, word_map)
        pdf.showPage()
    page_number = index_start_page
    for index_page in index_pages:
        draw_index_page(pdf, index_page, page_number)
        pdf.showPage()
        page_number += 1
    draw_back_cover(pdf, "IPA 复习册")
    pdf.showPage()
    pdf.save()


def verify_pdfs(student_path, answer_path, review_path):
    expected = {student_path: 24, answer_path: 14}
    all_paths = {**expected, review_path: None}
    for path, pages in all_paths.items():
        reader = PdfReader(str(path))
        if pages is not None and len(reader.pages) != pages:
            raise ValueError(f"{path.name} should contain {pages} pages.")
        if pages is None and len(reader.pages) < 14:
            raise ValueError(f"{path.name} should include review pages and an alphabetical index.")
        if reader.metadata.title is None or reader.metadata.author != AUTHOR:
            raise ValueError(f"{path.name} is missing PDF metadata.")
        page_size = tuple(float(value) for value in reader.pages[0].mediabox.upper_right)
        if abs(page_size[0] - PAGE_WIDTH) > 0.1 or abs(page_size[1] - PAGE_HEIGHT) > 0.1:
            raise ValueError(f"{path.name} is not A4.")


def build_workbooks(output_dir=OUTPUT_DIR, daily_sets_file=DAILY_SETS_FILE, words_file=WORDS_FILE):
    register_font()
    plan, word_map = load_content(daily_sets_file, words_file)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    student_path = output_dir / STUDENT_WORKBOOK.name
    answer_path = output_dir / ANSWER_BOOK.name
    review_path = output_dir / REVIEW_BOOK.name
    write_workbook(student_path, plan, word_map, answer=False)
    write_workbook(answer_path, plan, word_map, answer=True)
    write_review_book(review_path, plan, word_map)
    verify_pdfs(student_path, answer_path, review_path)
    return student_path, answer_path, review_path


if __name__ == "__main__":
    for workbook in build_workbooks():
        print(f"Wrote {workbook}")
