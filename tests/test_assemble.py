"""Spec ``script-narration``, requirement «Складання блоків в один файл»."""

import os
import sys
import unittest
from unittest import mock

from helpers import (NarratorTestCase, block_files, numbered_paragraphs, script_text, snapshot,
                     tone_frames, wav_params, wav_samples, write_wav)

from narrator import engines

THREE_BLOCKS = "# First\n\nAlpha one.\n\nAlpha paragraph two.\n\n# Second\n\nBeta paragraph three.\n"


class AssembleTestCase(NarratorTestCase):
    def setUp(self):
        super().setUp()
        self.add_profile("myvoice")
        self.engine = self.register_engine("fake")
        self.out = self.tmp / "out"

    def narrate(self, text, *extra, name="story.md"):
        script = self.write_script(text, name)
        result = self.speak(script, *extra, out=self.out)
        return script, result

    def frames(self, number):
        return wav_params(self.out / f"block-{number:03d}.wav")[3]

    def rate(self):
        return wav_params(self.out / "block-001.wav")[2]

    def assembled_files(self):
        return sorted(p.name for p in self.out.iterdir()
                      if p.name not in block_files(self.out) and p.name != "manifest.json")


class AssembleTests(AssembleTestCase):

    def test_assemble_full_script(self):
        """Scenario: Складання повного сценарію"""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        blocks = self.manifest(self.out)["blocks"]
        self.assertEqual([b["status"] for b in blocks], ["ok"] * 3)
        self.assertEqual([b["break_after"] for b in blocks][:2], ["paragraph", "section"])
        before = snapshot(self.out)
        rate = self.rate()

        result = self.assert_ok(self.run_cli("assemble", self.out))

        self.assertEqual(self.assembled_files(), ["story.wav"])
        final = self.out / "story.wav"
        channels, width, final_rate, frames = wav_params(final)
        self.assertEqual((channels, width, final_rate), (1, 2, rate))
        expected = (self.frames(1) + self.frames(2) + self.frames(3)
                    + round(0.6 * rate) + round(1.2 * rate))
        self.assertEqual(frames, expected)                     # exact to the sample
        self.assertAlmostEqual(frames / rate,
                               sum(b["duration_sec"] for b in blocks) + 0.6 + 1.2, places=4)
        self.assertIn(str(final), result.out)
        self.assertIn(f"{frames / rate:.1f} s", result.out)
        # Blocks and manifest are left as they were.
        for name, value in before.items():
            self.assertEqual(snapshot(self.out)[name], value)

    def test_assembled_audio_is_blocks_in_order_with_silence_between(self):
        """Scenario: Складання повного сценарію (вміст: блоки за порядком, між ними тиша)"""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        rate = self.rate()

        self.assert_ok(self.run_cli("assemble", self.out))

        final = wav_samples(self.out / "story.wav")
        pos = 0
        for number, gap in ((1, round(0.6 * rate)), (2, round(1.2 * rate)), (3, 0)):
            block = wav_samples(self.out / f"block-{number:03d}.wav")
            self.assertEqual(final[pos:pos + len(block)], block, f"block {number} is out of place")
            pos += len(block)
            self.assertEqual(final[pos:pos + gap].count(0), gap, f"pause after block {number}")
            pos += gap
        self.assertEqual(pos, len(final))

    def test_sentence_break_pause(self):
        """Requirement text: 0.15 s of silence after a sentence break by default."""
        sentences = " ".join(f"Sentence number {i} is here." for i in range(1, 5))
        self.assert_ok(self.narrate(sentences + "\n", "--max-chars", "60")[1])
        blocks = self.manifest(self.out)["blocks"]
        self.assertEqual(len(blocks), 2)
        self.assertEqual(blocks[0]["break_after"], "sentence")
        rate = self.rate()

        self.assert_ok(self.run_cli("assemble", self.out))

        self.assertEqual(wav_params(self.out / "story.wav")[3],
                         self.frames(1) + self.frames(2) + round(0.15 * rate))

    def test_custom_pauses(self):
        """Scenario: Власні паузи"""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        rate = self.rate()

        self.assert_ok(self.run_cli("assemble", self.out, "--pause-paragraph", "1.0"))

        final = wav_samples(self.out / "story.wav")
        first = self.frames(1)
        self.assertEqual(len(final), first + rate + self.frames(2) + round(1.2 * rate) + self.frames(3))
        self.assertEqual(final[first:first + rate].count(0), rate, "1.0 s of silence after block 1")
        self.assertNotEqual(final[first + rate], 0, "block 2 starts right after the pause")
        self.assertEqual(final[first + rate:first + rate + self.frames(2)],
                         wav_samples(self.out / "block-002.wav"))

    def test_every_pause_can_be_changed(self):
        """Requirement text: each pause length can be changed by a parameter."""
        sentences = " ".join(f"Sentence number {i} is here." for i in range(1, 5))
        text = f"# A\n\n{sentences}\n\nNext paragraph.\n\n# B\n\nLast paragraph.\n"
        self.assert_ok(self.narrate(text, "--max-chars", "60")[1])
        kinds = [b["break_after"] for b in self.manifest(self.out)["blocks"]]
        self.assertEqual(kinds[:3], ["sentence", "paragraph", "section"])
        rate = self.rate()
        total_blocks = sum(self.frames(i) for i in range(1, 5))

        self.assert_ok(self.run_cli("assemble", self.out, "--pause-sentence", "0.5",
                                    "--pause-paragraph", "0", "--pause-section", "2"))

        self.assertEqual(wav_params(self.out / "story.wav")[3],
                         total_blocks + round(0.5 * rate) + 0 + 2 * rate)

    def test_assemble_without_ffmpeg_and_model_dependencies(self):
        """Scenario: Складання без ffmpeg і без залежностей моделі"""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])

        def no_run(*args, **kwargs):
            raise AssertionError("assemble must not run external programs")

        with mock.patch("shutil.which", return_value=None), \
                mock.patch("subprocess.run", no_run), mock.patch("subprocess.Popen", no_run), \
                mock.patch.object(engines, "create",
                                  side_effect=AssertionError("assemble must not load an engine")):
            result = self.run_cli("assemble", self.out)

        self.assert_ok(result)
        self.assertTrue((self.out / "story.wav").is_file())
        for heavy in ("torch", "chatterbox"):
            self.assertFalse(heavy in sys.modules, f"{heavy} must not be imported")

    def test_assemble_accepts_the_script_path(self):
        """Requirement text: a separate command joins the blocks in the same folder."""
        script = self.write_script(THREE_BLOCKS, "europa.md")
        self.assert_ok(self.run_cli("speak", script, "--voice", "myvoice", "--engine", "fake"))

        self.assert_ok(self.run_cli("assemble", script))

        self.assertTrue((self.home / "narration" / "europa" / "europa.wav").is_file())

    def test_unfinished_blocks_failed(self):
        """Scenario: Є неготові блоки (блок 3 має статус failed)"""
        self.engine.fail_texts = {"Beta paragraph three."}
        self.narrate(THREE_BLOCKS)
        self.assertEqual(self.statuses(self.out), ["ok", "ok", "failed"])

        result = self.assert_fails(self.run_cli("assemble", self.out))

        self.assertRegex(result.err, r"\b3\b")
        self.assertIn("speak", result.err)
        self.assertEqual(self.assembled_files(), [])

    def test_unfinished_blocks_pending(self):
        """Scenario: Є неготові блоки (блок 3 має статус pending)"""
        self.assert_ok(self.narrate(THREE_BLOCKS, "--first", "2")[1])
        self.assertEqual(self.statuses(self.out), ["ok", "ok", "pending"])

        result = self.assert_fails(self.run_cli("assemble", self.out))

        self.assertRegex(result.err, r"\b3\b")
        self.assertNotRegex(result.err.split("speak")[0], r"\b[12]\b")
        self.assertIn("speak", result.err)
        self.assertEqual(self.assembled_files(), [])

    def test_partial_assembly(self):
        """Scenario: Часткове складання для прослуховування"""
        text = script_text(numbered_paragraphs(10))
        self.assert_ok(self.narrate(text, "--first", "2")[1])
        rate = self.rate()

        result = self.assert_ok(self.run_cli("assemble", self.out, "--partial"))

        final = wav_samples(self.out / "story.wav")
        self.assertEqual(len(final), self.frames(1) + round(0.6 * rate) + self.frames(2))
        self.assertEqual(final[:self.frames(1)], wav_samples(self.out / "block-001.wav"))
        self.assertEqual(final[-self.frames(2):], wav_samples(self.out / "block-002.wav"))
        self.assertRegex(result.out + result.err, r"\b2 of 10\b")
        self.assertIn("warning", result.out + result.err)

    def test_partial_with_everything_ready_has_no_warning(self):
        """Requirement text: --partial only matters when blocks are missing."""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        result = self.assert_ok(self.run_cli("assemble", self.out, "--partial"))
        self.assertNotIn("warning", result.out + result.err)

    def test_audio_missing_for_ok_block(self):
        """Scenario: Аудіо не відповідає маніфесту (файл блока зі статусом ok відсутній)"""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        os.remove(self.out / "block-002.wav")          # inside the system temp folder

        result = self.assert_fails(self.run_cli("assemble", self.out))

        self.assertRegex(result.err, r"block 2\b")
        self.assertNotRegex(result.err, r"block [13]\b")
        self.assertRegex(result.err, r"[Rr]egenerate")
        self.assertEqual(self.assembled_files(), [])

    def test_blocks_with_different_sample_rates(self):
        """Scenario: Аудіо не відповідає маніфесту (різна частота дискретизації)"""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        rate = self.rate()
        write_wav(self.out / "block-003.wav", tone_frames(0.5, rate=rate * 2), rate=rate * 2)

        result = self.assert_fails(self.run_cli("assemble", self.out))

        self.assertRegex(result.err, r"block 3\b")
        self.assertNotRegex(result.err, r"block [12]\b")
        self.assertRegex(result.err, r"[Rr]egenerate")
        self.assertEqual(self.assembled_files(), [])

    def test_mismatch_is_reported_even_with_partial(self):
        """Scenario: Аудіо не відповідає маніфесту (--partial не приховує проблему)"""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        os.remove(self.out / "block-001.wav")

        result = self.assert_fails(self.run_cli("assemble", self.out, "--partial"))

        self.assertRegex(result.err, r"block 1\b")
        self.assertEqual(self.assembled_files(), [])

    def test_output_cannot_replace_manifest_or_block(self):
        """Scenario: Вихідний файл не може замінити маніфест чи блок"""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        before = snapshot(self.out)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        targets = (self.out / "manifest.json", self.out / "block-001.wav",
                   self.out / "block-777.wav", elsewhere / "manifest.json",
                   elsewhere / "block-001.wav")
        for target in targets:
            with self.subTest(output=target.name, folder=target.parent.name):
                result = self.assert_fails(self.run_cli("assemble", self.out, "--output", target))

                self.assertIn("reserved", result.err)
                self.assertIn(target.name, result.err)
                self.assertEqual(snapshot(self.out), before)
                self.assertEqual(list(elsewhere.iterdir()), [])
                self.assertEqual(len(self.manifest(self.out)["blocks"]), 3)   # still readable
        # The narration is intact: a normal assembly still works afterwards.
        self.assert_ok(self.run_cli("assemble", self.out))

    def test_output_must_be_wav(self):
        """Scenario: Вихідний файл не WAV"""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        before = snapshot(self.out)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        for name in ("final.mp3", "final", "final.wav.txt", "final.m4a", "wav"):
            with self.subTest(output=name):
                for folder in (self.out, elsewhere):
                    result = self.assert_fails(self.run_cli("assemble", self.out,
                                                            "--output", folder / name))
                    self.assertIn(".wav", result.err)
                    self.assertEqual(snapshot(self.out), before)
                    self.assertEqual(list(elsewhere.iterdir()), [])

    def test_output_with_wav_extension_is_accepted(self):
        """Requirement text: the result is one WAV file; --output names it."""
        self.assert_ok(self.narrate(THREE_BLOCKS)[1])
        for name in ("final.wav", "FINAL.WAV"):
            with self.subTest(output=name):
                target = self.tmp / "elsewhere" / name
                self.assert_ok(self.run_cli("assemble", self.out, "--output", target))
                self.assertGreater(wav_params(target)[3], 0)

    def test_folder_without_manifest(self):
        """Scenario: Папка без маніфесту"""
        empty = self.tmp / "empty"
        empty.mkdir()

        result = self.assert_fails(self.run_cli("assemble", empty))

        self.assertIn("manifest.json", result.err)
        self.assertIn("first", result.err)
        self.assertIn("narrate.py speak", result.err)
        self.assertEqual(list(empty.iterdir()), [])

    def test_missing_target(self):
        """Scenario: Папка без маніфесту (цілі не існує взагалі)"""
        result = self.assert_fails(self.run_cli("assemble", self.tmp / "nowhere"))
        self.assertIn("narrate.py speak", result.err)
        self.assertFalse((self.tmp / "nowhere").exists())


if __name__ == "__main__":
    unittest.main()
