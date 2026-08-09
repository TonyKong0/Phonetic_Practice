import copy
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from generate_workbooks import (  # noqa: E402
    AUTHOR,
    DAILY_WORDS_PER_DAY,
    DAILY_WORD_UNION,
    ANSWER_LABEL_SIZE,
    CHOICE_BOX_SIZE,
    CHOICE_FONT_SIZE,
    answer_choice_marker,
    answer_text,
    alphabetical_index,
    build_workbooks,
    choice_cells,
    course_label,
    continuous_index_pages,
    daily_phonemes,
    daily_word_ids,
    load_content,
    validate_plan,
    wrap_text,
)


class WorkbookPlanTest(unittest.TestCase):
    def setUp(self):
        self.plan, self.word_map = load_content()

    def test_fixed_plan_has_ten_days_and_expected_question_mix(self):
        self.assertEqual(len(self.plan["days"]), 10)
        for day in self.plan["days"]:
            self.assertEqual(len(day["questions"]), 24)
            self.assertEqual(Counter(question["type"] for question in day["questions"]), {
                "odd_one_out": 8,
                "phoneme_to_word": 8,
                "fill": 8,
            })

    def test_daily_review_uses_every_presented_word_once(self):
        daily_sets = [daily_word_ids(day) for day in self.plan["days"]]
        self.assertTrue(all(len(word_ids) == DAILY_WORDS_PER_DAY for word_ids in daily_sets))
        self.assertEqual(len(set().union(*map(set, daily_sets))), DAILY_WORD_UNION)
        self.assertTrue(all(daily_phonemes(day) for day in self.plan["days"]))

    def test_course_labels_and_alphabetical_index_are_printable_and_complete(self):
        index = alphabetical_index(list(self.word_map.values()))
        indexed_words = [word for group in index.values() for word in group]
        self.assertEqual(len(indexed_words), len(self.word_map))
        self.assertEqual(indexed_words, sorted(indexed_words, key=lambda item: (item["word"].casefold(), item["id"])))
        self.assertTrue(all(course_label(word) for word in indexed_words))

    def test_continuous_index_uses_mixed_letter_pages_without_losing_words(self):
        pages = continuous_index_pages(list(self.word_map.values()))
        words = [item for page in pages for kind, item in page if kind == "word"]
        self.assertEqual(words, sorted(self.word_map.values(), key=lambda item: (item["word"].casefold(), item["id"])))
        self.assertTrue(any(len({item for kind, item in page if kind == "heading"}) > 1 for page in pages))

    def test_answer_field_and_choice_markers_use_readable_sizes(self):
        self.assertEqual(CHOICE_FONT_SIZE, 10)
        self.assertGreaterEqual(CHOICE_BOX_SIZE, 9)
        self.assertEqual(ANSWER_LABEL_SIZE, 11)

    def test_wrapped_chinese_text_does_not_start_a_line_with_punctuation(self):
        from reportlab.pdfgen.canvas import Canvas

        with tempfile.NamedTemporaryFile(suffix=".pdf") as output:
            pdf = Canvas(output.name)
            lines = wrap_text(pdf, "第一句很长很长很长。第二句继续说明。", 60, 12)
        self.assertTrue(all(not line.startswith("，。；：！？、】【》）”’") for line in lines))

    def test_answer_text_and_choice_marker_reflect_committed_answer_fields(self):
        odd, phoneme, fill = self.plan["days"][0]["questions"][0], self.plan["days"][0]["questions"][8], self.plan["days"][0]["questions"][16]
        self.assertIn(self.word_map[odd["answer"]]["word"], answer_text(odd, self.word_map))
        self.assertEqual(answer_text(phoneme, self.word_map), self.word_map[phoneme["answer"]]["word"])
        self.assertEqual(answer_text(fill, self.word_map), fill["answer"])
        self.assertIn(answer_choice_marker(odd), "ABC")
        self.assertIn(answer_choice_marker(phoneme), "ABC")
        self.assertEqual(answer_choice_marker(fill), "")

    def test_odd_one_out_printed_choices_keep_phonemes_in_the_prompt_only(self):
        odd = self.plan["days"][0]["questions"][0]
        self.assertEqual((odd["phoneme"], odd["answerPhoneme"]), ("iː", "ɪ"))
        self.assertTrue(all(set(choice) == {"wordId"} for choice in odd["choices"]))
        cells = choice_cells(odd, self.word_map)
        self.assertTrue(all("/" not in cell for cell in cells))
        self.assertIn("/", odd["prompt"])

    def test_invalid_question_reference_is_rejected(self):
        invalid = {
            "meta": {"days": 10, "questionsPerDay": 24, "questionsPerType": 8},
            "days": copy.deepcopy(self.plan["days"]),
        }
        invalid["days"][0]["questions"][0]["choices"][0]["wordId"] = "missing-word"
        with self.assertRaisesRegex(ValueError, "Unknown word IDs"):
            validate_plan(invalid, self.word_map.values())

    def test_build_writes_three_printable_workbooks(self):
        with tempfile.TemporaryDirectory() as directory:
            student, answers, review = build_workbooks(output_dir=Path(directory))
            readers = [PdfReader(str(path)) for path in (student, answers, review)]
            self.assertEqual(len(readers[0].pages), 24)
            self.assertEqual(len(readers[1].pages), 14)
            self.assertGreaterEqual(len(readers[2].pages), 14)
            self.assertTrue(all(reader.metadata.author == AUTHOR for reader in readers))


if __name__ == "__main__":
    unittest.main()
