"""Spec ``script-narration``: chunking and removal of unspoken content.

Most tests use the public ``narrator.script.parse_script``; the scenarios that
name CLI flags or hashes go through ``narrate.py speak`` and the manifest.
"""

import unittest

from helpers import NarratorTestCase

from narrator.script import parse_script

LIMIT = 300


def texts(blocks):
    return [b.text for b in blocks]


class ChunkingTests(NarratorTestCase):
    """Requirement: Нарізання сценарію на блоки."""

    def test_paragraphs_and_sections(self):
        """Scenario: Абзаци й розділи"""
        script = ("# First part\n\nAlpha paragraph one.\n\nAlpha paragraph two.\n\n"
                  "## Second part\n\nBeta paragraph.\n")

        blocks = parse_script(script, LIMIT)

        self.assertEqual([b.index for b in blocks], [1, 2, 3])
        self.assertEqual(texts(blocks), ["Alpha paragraph one.", "Alpha paragraph two.",
                                         "Beta paragraph."])
        self.assertEqual([b.section for b in blocks], ["First part", "First part", "Second part"])
        self.assertEqual(blocks[0].break_after, "paragraph")
        self.assertEqual(blocks[1].break_after, "section")

    def test_paragraphs_and_sections_in_manifest(self):
        """Scenario: Абзаци й розділи (через CLI і маніфест)"""
        self.add_profile()
        script = self.write_script("# First part\n\nAlpha paragraph one.\n\nAlpha paragraph two.\n\n"
                                   "## Second part\n\nBeta paragraph.\n")
        out = self.tmp / "out"

        self.assert_ok(self.speak(script, engine="stub", out=out))

        blocks = self.manifest(out)["blocks"]
        self.assertEqual([b["index"] for b in blocks], [1, 2, 3])
        self.assertEqual([b["section"] for b in blocks], ["First part", "First part", "Second part"])
        self.assertEqual([b["break_after"] for b in blocks][:2], ["paragraph", "section"])

    def test_multiline_paragraph_is_one_block(self):
        """Requirement text: a paragraph is the text between blank lines."""
        blocks = parse_script("Line one of the paragraph\ncontinues on line two.\n\n\n\nNext one.\n",
                              LIMIT)
        self.assertEqual(texts(blocks), ["Line one of the paragraph continues on line two.",
                                         "Next one."])

    def test_plain_txt_script_without_headings(self):
        """Requirement text: .txt scripts are split into numbered blocks too."""
        self.add_profile()
        script = self.write_script("First paragraph.\n\nSecond paragraph.\n", "plain.txt")
        out = self.tmp / "out"

        self.assert_ok(self.speak(script, engine="stub", out=out))

        blocks = self.manifest(out)["blocks"]
        self.assertEqual([(b["index"], b["text"]) for b in blocks],
                         [(1, "First paragraph."), (2, "Second paragraph.")])

    def test_long_paragraph_splits_at_sentences(self):
        """Scenario: Довгий абзац ділиться за реченнями"""
        sentences = ["Europa is the smallest of the four Galilean moons.",
                     "Its surface is a shell of water ice!",
                     "Is there an ocean beneath that shell?",
                     "Most scientists think that there is one.",
                     "Future missions will try to confirm it."]
        paragraph = " ".join(sentences)
        limit = 100
        self.assertGreater(len(paragraph), limit)

        blocks = parse_script(f"# Europa\n\n{paragraph}\n\nA short closing paragraph.\n", limit)

        chunk_blocks = blocks[:-1]
        self.assertGreater(len(chunk_blocks), 1)
        self.assertEqual(blocks[-1].text, "A short closing paragraph.")
        remaining = list(sentences)
        for block in chunk_blocks:
            self.assertLessEqual(len(block.text), limit)
            taken = []
            while remaining and len(" ".join(taken)) < len(block.text):
                taken.append(remaining.pop(0))
            self.assertEqual(" ".join(taken), block.text, "a block must consist of whole sentences")
        self.assertEqual(remaining, [])
        self.assertEqual([b.break_after for b in chunk_blocks[:-1]],
                         ["sentence"] * (len(chunk_blocks) - 1))
        self.assertEqual(chunk_blocks[-1].break_after, "paragraph")
        self.assertEqual(" ".join(texts(chunk_blocks)), paragraph)
        self.assertEqual([b.index for b in blocks], list(range(1, len(blocks) + 1)))
        self.assertEqual({b.section for b in blocks}, {"Europa"})

    def test_sentence_longer_than_limit_splits_at_punctuation(self):
        """Scenario: Речення, довше за ліміт (є розділові знаки)"""
        sentence = ("Jupiter has many moons, including Io with its volcanoes, Europa with its ice, "
                    "Ganymede which is the largest of them all, and distant Callisto; "
                    "each one is a world of its own.")
        limit = 60
        self.assertGreater(len(sentence), limit)

        blocks = parse_script(sentence, limit)

        self.assertGreater(len(blocks), 1)
        for block in blocks:
            self.assertLessEqual(len(block.text), limit)
        for block in blocks[:-1]:
            self.assertIn(block.text[-1], ",;:", f"split is not at punctuation: {block.text!r}")
            self.assertEqual(block.break_after, "sentence")
        self.assertEqual(" ".join(texts(blocks)), sentence)
        self.assertEqual(" ".join(texts(blocks)).split(), sentence.split())

    def test_sentence_longer_than_limit_without_punctuation_splits_at_spaces(self):
        """Scenario: Речення, довше за ліміт (немає розділових знаків)"""
        words = ["supercalifragilistic", "moon", "orbits", "the", "enormous", "planet"] * 6
        sentence = " ".join(words) + "."
        limit = 50

        blocks = parse_script(sentence, limit)

        self.assertGreater(len(blocks), 1)
        for block in blocks:
            self.assertLessEqual(len(block.text), limit)
        produced = " ".join(texts(blocks)).split()
        self.assertEqual(produced, sentence.split(), "no word may be broken, lost or repeated")

    def test_abbreviations_do_not_end_a_sentence(self):
        """Scenario: Скорочення не розривають речення"""
        target = "Dr. Smith measured 3.5 million km."
        paragraph = ("The probe flew past the moon twice. " + target +
                     " Nobody expected that number. The team checked it again.")
        for limit in (36, 40, 60, 75):
            with self.subTest(limit=limit):
                blocks = parse_script(paragraph, limit)

                self.assertGreater(len(blocks), 1)
                self.assertEqual(" ".join(texts(blocks)), paragraph)
                self.assertTrue(any(target in b.text for b in blocks),
                                f"the sentence was torn apart: {texts(blocks)}")
                for block in blocks:
                    self.assertLessEqual(len(block.text), limit)
                    self.assertFalse(block.text.endswith("Dr."), texts(blocks))
                    self.assertFalse(block.text.endswith(" 3."), texts(blocks))
                    self.assertFalse(block.text.startswith("Smith"), texts(blocks))
                    self.assertFalse(block.text.startswith("5 million"), texts(blocks))

    def test_same_chunking_on_repeat(self):
        """Scenario: Однакове нарізання при повторі"""
        self.add_profile()
        long_paragraph = " ".join(f"Sentence number {i} is about crater {i}." for i in range(1, 9))
        script = self.write_script(f"# One\n\n{long_paragraph}\n\nShort one.\n\n# Two\n\nLast one.\n")

        runs = []
        for name in ("first", "second"):
            out = self.tmp / name
            self.assert_ok(self.speak(script, "--max-chars", "90", engine="stub", out=out))
            runs.append([(b["index"], b["section"], b["text"], b["hash"], b["break_after"])
                         for b in self.manifest(out)["blocks"]])

        self.assertGreater(len(runs[0]), 4)
        self.assertEqual(runs[0], runs[1])
        self.assertEqual(len({h for _, _, _, h, _ in runs[0]}), len(runs[0]))
        text = script.read_text(encoding="utf-8")
        self.assertEqual(parse_script(text, 90), parse_script(text, 90))


class UnspokenContentTests(NarratorTestCase):
    """Requirement: Вилучення невимовного вмісту."""

    def test_markdown_markup_is_removed(self):
        """Scenario: Розмітка markdown прибирається"""
        blocks = parse_script("**Europa** is an *icy* moon, see [NASA](https://nasa.gov).\n", LIMIT)
        self.assertEqual(texts(blocks), ["Europa is an icy moon, see NASA."])

    def test_list_quote_image_and_emphasis_markers_are_removed(self):
        """Requirement text: list, quote, emphasis markers and images are not spoken."""
        script = ("- First __bold__ item\n- Second _soft_ item\n\n1. Numbered item\n\n"
                  "> A quoted line.\n\n"
                  "Look ![a diagram](img/diagram.png) at `this` picture.\n")
        blocks = parse_script(script, LIMIT)
        self.assertEqual(texts(blocks), ["First bold item", "Second soft item", "Numbered item",
                                         "A quoted line.", "Look at this picture."])

    def test_stage_directions_are_removed(self):
        """Scenario: Режисерські позначки прибираються"""
        blocks = parse_script(
            "[ON SCREEN: map of Jupiter] Jupiter has 95 known moons. [PAUSE]\n", LIMIT)
        self.assertEqual(texts(blocks), ["Jupiter has 95 known moons."])

    def test_paragraph_with_only_a_direction_is_skipped(self):
        """Scenario: Абзац лише з позначкою пропускається"""
        script = ("First spoken paragraph.\n\n[B-ROLL: rocket launch]\n\n"
                  "Second spoken paragraph.\n\n***\n\n[PAUSE] ... [CUT]\n\nThird spoken paragraph.\n")

        blocks = parse_script(script, LIMIT)

        self.assertEqual(texts(blocks), ["First spoken paragraph.", "Second spoken paragraph.",
                                         "Third spoken paragraph."])
        self.assertEqual([b.index for b in blocks], [1, 2, 3])

    def test_paragraph_with_only_a_direction_leaves_no_gap_in_files(self):
        """Scenario: Абзац лише з позначкою пропускається (нумерація файлів без пропусків)"""
        self.add_profile()
        script = self.write_script("One.\n\n[B-ROLL: rocket launch]\n\nTwo.\n")
        out = self.tmp / "out"

        self.assert_ok(self.speak(script, engine="stub", out=out))

        blocks = self.manifest(out)["blocks"]
        self.assertEqual([(b["index"], b["text"], b["file"]) for b in blocks],
                         [(1, "One.", "block-001.wav"), (2, "Two.", "block-002.wav")])

    def test_code_comments_and_front_matter_are_not_spoken(self):
        """Scenario: Код, коментарі й front matter не озвучуються"""
        script = ("---\ntitle: Secret front matter title\ntags: [frontmattertag]\n---\n\n"
                  "# Part\n\nSpoken before the code.\n\n"
                  "```python\nprint('fencedcodeline')\n\nsecond_fenced_line = 1\n```\n\n"
                  "<!-- hiddencomment one -->\n\n"
                  "Spoken <!-- inlinecomment --> between.\n\n"
                  "<!--\nmultiline hiddencomment\n\nwith a blank line\n-->\n\n"
                  "~~~\ntildefenced code\n~~~\n\n"
                  "Spoken after the code.\n")

        blocks = parse_script(script, LIMIT)

        self.assertEqual(texts(blocks), ["Spoken before the code.", "Spoken between.",
                                         "Spoken after the code."])
        everything = " ".join(texts(blocks)) + " ".join(str(b.section) for b in blocks)
        for leaked in ("Secret", "frontmattertag", "fencedcodeline", "second_fenced_line",
                       "hiddencomment", "inlinecomment", "tildefenced", "---", "```"):
            self.assertNotIn(leaked, everything)

    def test_headings_are_not_spoken_by_default(self):
        """Scenario: Заголовки не озвучуються за замовчуванням"""
        self.add_profile()
        script = self.write_script("## The Moon\n\nThe Moon is our closest neighbour.\n")
        out = self.tmp / "out"

        self.assert_ok(self.speak(script, engine="stub", out=out))

        blocks = self.manifest(out)["blocks"]
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["text"], "The Moon is our closest neighbour.")
        self.assertEqual(blocks[0]["section"], "The Moon")

    def test_headings_are_spoken_with_flag(self):
        """Scenario: Озвучення заголовків за прапорцем"""
        self.add_profile()
        script = self.write_script("## The Moon\n\nThe Moon is our closest neighbour.\n")
        out = self.tmp / "out"

        self.assert_ok(self.speak(script, "--speak-headings", engine="stub", out=out))

        blocks = self.manifest(out)["blocks"]
        self.assertEqual([b["text"] for b in blocks],
                         ["The Moon", "The Moon is our closest neighbour."])
        self.assertEqual([b["index"] for b in blocks], [1, 2])
        self.assertEqual(sorted(p.name for p in out.glob("block-*.wav")),
                         ["block-001.wav", "block-002.wav"])


if __name__ == "__main__":
    unittest.main()
