"""Spec ``script-narration``: per-block audio, manifest, reuse, --redo, trial runs,
failures and input validation. All through ``narrate.py speak`` with the ``stub``
engine or a fake engine registered in the engine registry."""

import json
import os
import unittest
from unittest import mock

from helpers import (NarratorTestCase, block_files, numbered_paragraphs, script_text,
                     sha256_file, snapshot, tree, wav_duration, wav_params)

from narrator import engines


class SpeakTestCase(NarratorTestCase):
    def setUp(self):
        super().setUp()
        self.add_profile("myvoice")
        self.engine = self.register_engine("fake")
        self.out = self.tmp / "out"

    def script_of(self, count, filename="story.md"):
        self.paragraphs = numbered_paragraphs(count)
        return self.write_script(script_text(self.paragraphs), filename)

    def rewrite(self, script, paragraphs):
        self.paragraphs = list(paragraphs)
        script.write_text(script_text(self.paragraphs), encoding="utf-8")

    def run_speak(self, script, *extra, **kwargs):
        kwargs.setdefault("out", self.out)
        return self.speak(script, *extra, **kwargs)

    def audio_snapshot(self):
        return {name: value for name, value in snapshot(self.out).items()
                if name.startswith("block-")}


class DryRunTests(SpeakTestCase):
    """Requirement: Попередній перегляд нарізання без синтезу."""

    def test_dry_run(self):
        """Scenario: Сухий прогін"""
        script = self.write_script("# The Moon\n\nThe Moon is our closest neighbour in space.\n\n"
                                   "## Europa\n\nEuropa hides an ocean.\n")
        before = tree(self.tmp)

        # Default engine: its dependencies (torch, the model) are not installed here.
        with mock.patch.object(engines, "create",
                               side_effect=AssertionError("the engine must not be loaded")) as create:
            result = self.run_cli("speak", script, "--voice", "myvoice", "--dry-run")

        self.assert_ok(result)
        create.assert_not_called()
        lines = result.out.splitlines()
        first = next(line for line in lines if "The Moon is our closest" in line)
        second = next(line for line in lines if "Europa hides an ocean." in line)
        self.assertRegex(first, r"^\s*1\b")
        self.assertIn("The Moon", first.split("The Moon is our closest")[0])   # section
        self.assertIn(str(len("The Moon is our closest neighbour in space.")), first)
        self.assertRegex(second, r"^\s*2\b")
        self.assertIn("Europa", second.split("Europa hides")[0])
        self.assertIn(str(len("Europa hides an ocean.")), second)
        self.assertRegex(result.out, r"synthesize")
        self.assertEqual(tree(self.tmp), before, "a dry run must not create anything")
        self.assertFalse((self.home / "narration").exists())

    def test_dry_run_with_out_creates_nothing(self):
        """Scenario: Сухий прогін (із --out: ані аудіо, ані маніфесту)"""
        script = self.script_of(3)

        self.assert_ok(self.run_speak(script, "--dry-run"))

        self.assertFalse(self.out.exists())
        self.assertEqual(self.engine.calls, [])

    def test_dry_run_does_not_touch_existing_narration(self):
        """Scenario: Сухий прогін (наявну папку не змінює і показує, що буде озвучено)"""
        script = self.script_of(4)
        self.assert_ok(self.run_speak(script))
        self.engine.calls.clear()
        changed = list(self.paragraphs)
        changed[1] = "A rewritten second paragraph."
        self.rewrite(script, changed)
        before = snapshot(self.out)

        result = self.assert_ok(self.run_speak(script, "--dry-run"))

        self.assertEqual(snapshot(self.out), before)
        self.assertEqual(self.engine.calls, [])
        rows = [line for line in result.out.splitlines() if "chars" in line and "[" in line]
        self.assertEqual(len(rows), 4)
        self.assertIn("synthesize", rows[1])
        for row in (rows[0], rows[2], rows[3]):
            self.assertNotIn("synthesize", row)


class AudioAndManifestTests(SpeakTestCase):
    """Requirement: Аудіо та маніфест на кожен блок."""

    def test_full_run(self):
        """Scenario: Повний прогін"""
        script = self.script_of(3, "europa.md")

        # Default output folder is derived from the script file name.
        result = self.assert_ok(self.run_cli("speak", script, "--voice", "myvoice",
                                             "--engine", "stub"))

        out = self.home / "narration" / "europa"
        self.assertEqual(sorted(p.name for p in out.iterdir()),
                         ["block-001.wav", "block-002.wav", "block-003.wav", "manifest.json"])
        blocks = self.manifest(out)["blocks"]
        self.assertEqual(len(blocks), 3)
        total = 0.0
        for number, (block, text) in enumerate(zip(blocks, self.paragraphs), start=1):
            self.assertEqual(block["index"], number)
            self.assertEqual(block["status"], "ok")
            self.assertEqual(block["text"], text)
            self.assertEqual(block["section"], "Intro")
            self.assertRegex(block["hash"], r"^[0-9a-f]{64}$")
            self.assertIn(block["break_after"], ("sentence", "paragraph", "section", "end"))
            self.assertEqual(block["file"], f"block-{number:03d}.wav")
            channels, width, rate, frames = wav_params(out / block["file"])
            self.assertEqual((channels, width), (1, 2))
            self.assertGreater(frames, 0)
            self.assertAlmostEqual(block["duration_sec"], frames / rate, places=5)
            total += frames / rate
        self.assertEqual(len({b["hash"] for b in blocks}), 3)
        summary = result.out
        self.assertRegex(summary, r"\b3 blocks\b")
        self.assertIn(f"{total:.1f} s", summary)
        self.assertIn(str(out), summary)

    def test_manifest_names_voice_and_engine(self):
        """Scenario: Маніфест називає голос і рушій"""
        script = self.script_of(2)

        self.assert_ok(self.run_speak(script, engine="stub"))

        data = self.manifest(self.out)
        self.assertEqual(data["voice"]["name"], "myvoice")
        self.assertEqual(data["voice"]["sample_sha256"], sha256_file(self.profile_sample("myvoice")))
        self.assertEqual(data["voice"]["sample_sha256"],
                         self.profile_meta("myvoice")["sample"]["sha256"])
        self.assertEqual(data["engine"]["name"], "stub")
        self.assertEqual(data["script"]["path"], str(script))

    def test_custom_output_folder(self):
        """Scenario: Власна вихідна папка"""
        script = self.script_of(2)
        out = self.tmp / "does" / "not" / "exist" / "yet"
        self.assertFalse(out.parent.exists())

        self.assert_ok(self.run_speak(script, engine="stub", out=out))

        self.assertEqual(sorted(p.name for p in out.iterdir()),
                         ["block-001.wav", "block-002.wav", "manifest.json"])
        self.assertFalse((self.home / "narration").exists(), "nothing goes to the default folder")


class ReuseTests(SpeakTestCase):
    """Requirement: Перегенерація лише змінених блоків."""

    def narrated(self, count):
        script = self.script_of(count)
        self.assert_ok(self.run_speak(script))
        self.assertEqual(self.engine.calls, self.paragraphs)
        self.engine.calls.clear()
        return script

    def test_rerun_without_changes(self):
        """Scenario: Повторний запуск без змін"""
        script = self.narrated(4)
        before = self.audio_snapshot()

        result = self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.audio_snapshot(), before)      # same bytes, same mtime
        self.assertIn("up to date", result.out)
        self.assertEqual(self.statuses(self.out), ["ok"] * 4)

    def test_one_paragraph_changed(self):
        """Scenario: Змінено один абзац"""
        script = self.narrated(10)
        before = self.audio_snapshot()
        changed = list(self.paragraphs)
        changed[5] = "This sixth paragraph was rewritten completely."
        self.rewrite(script, changed)

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, ["This sixth paragraph was rewritten completely."])
        after = self.audio_snapshot()
        self.assertEqual(sorted(after), sorted(before))
        for name in before:
            if name == "block-006.wav":
                self.assertNotEqual(after[name][0], before[name][0])
            else:
                self.assertEqual(after[name], before[name], f"{name} must stay untouched")
        self.assertEqual(self.statuses(self.out), ["ok"] * 10)
        self.assertEqual(self.manifest(self.out)["blocks"][5]["text"], changed[5])

    def test_new_paragraph_inserted(self):
        """Scenario: Вставлено новий абзац"""
        script = self.narrated(5)
        before = self.audio_snapshot()
        old = list(self.paragraphs)
        self.rewrite(script, old[:2] + ["A brand new paragraph in the middle."] + old[2:])

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, ["A brand new paragraph in the middle."])
        after = self.audio_snapshot()
        self.assertEqual(sorted(after), [f"block-{i:03d}.wav" for i in range(1, 7)])
        self.assertEqual(after["block-001.wav"], before["block-001.wav"])
        self.assertEqual(after["block-002.wav"], before["block-002.wav"])
        for old_number in (3, 4, 5):
            self.assertEqual(after[f"block-{old_number + 1:03d}.wav"][0],
                             before[f"block-{old_number:03d}.wav"][0],
                             f"old block {old_number} must be reused as {old_number + 1}")
        blocks = self.manifest(self.out)["blocks"]
        self.assertEqual([b["text"] for b in blocks], self.paragraphs)
        self.assertEqual([b["file"] for b in blocks], [f"block-{i:03d}.wav" for i in range(1, 7)])
        self.assertEqual([b["status"] for b in blocks], ["ok"] * 6)
        for block in blocks:
            self.assertAlmostEqual(block["duration_sec"], wav_duration(self.out / block["file"]),
                                   places=5)

    def test_paragraph_removed(self):
        """Scenario: Абзац видалено"""
        script = self.narrated(4)
        before = self.audio_snapshot()
        self.rewrite(script, self.paragraphs[:-1])

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, [])
        self.assertEqual(block_files(self.out), ["block-001.wav", "block-002.wav", "block-003.wav"])
        blocks = self.manifest(self.out)["blocks"]
        self.assertEqual([b["index"] for b in blocks], [1, 2, 3])
        self.assertNotIn("block-004.wav", json.dumps(blocks))
        for name in block_files(self.out):
            self.assertEqual(self.audio_snapshot()[name], before[name])

    def test_first_paragraph_removed_shifts_numbers_down(self):
        """Requirement text: audio of a block that only changed its number is reused."""
        script = self.narrated(4)
        before = self.audio_snapshot()
        self.rewrite(script, self.paragraphs[1:])

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, [])
        after = self.audio_snapshot()
        self.assertEqual(sorted(after), ["block-001.wav", "block-002.wav", "block-003.wav"])
        for number in (1, 2, 3):
            self.assertEqual(after[f"block-{number:03d}.wav"][0],
                             before[f"block-{number + 1:03d}.wav"][0])

    def test_audio_file_disappeared(self):
        """Scenario: Аудіофайл зник"""
        script = self.narrated(4)
        before = self.audio_snapshot()
        os.remove(self.out / "block-002.wav")          # inside the system temp folder

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, [self.paragraphs[1]])
        after = self.audio_snapshot()
        self.assertEqual(sorted(after), sorted(before))
        self.assertEqual(after["block-002.wav"][0], before["block-002.wav"][0])
        for name in ("block-001.wav", "block-003.wav", "block-004.wav"):
            self.assertEqual(after[name], before[name])
        self.assertEqual(self.statuses(self.out), ["ok"] * 4)

    def test_other_voice_profile(self):
        """Scenario: Інший профіль голосу"""
        script = self.narrated(3)
        self.add_profile("guest", seconds=14.0, amplitude=0.3)
        old_hashes = [b["hash"] for b in self.manifest(self.out)["blocks"]]

        self.assert_ok(self.run_speak(script, voice="guest"))

        self.assertEqual(self.engine.calls, self.paragraphs)
        data = self.manifest(self.out)
        self.assertEqual(data["voice"]["name"], "guest")
        self.assertEqual(data["voice"]["sample_sha256"], sha256_file(self.profile_sample("guest")))
        self.assertEqual([b["status"] for b in data["blocks"]], ["ok"] * 3)
        for old, new in zip(old_hashes, (b["hash"] for b in data["blocks"])):
            self.assertNotEqual(old, new)
        self.assertEqual(block_files(self.out), ["block-001.wav", "block-002.wav", "block-003.wav"])

    def test_replaced_sample_of_the_same_profile_regenerates(self):
        """Requirement text: the block hash depends on the voice sample."""
        script = self.narrated(2)
        other = self.sample("new-take.wav", seconds=13.0, amplitude=0.4)
        self.assert_ok(self.run_cli("profile", "add", "myvoice", "--sample", other,
                                    "--consent", "own", "--replace"))

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, self.paragraphs)

    def test_engine_parameters_change_regenerates(self):
        """Requirement text: the block hash depends on the engine with its parameters."""
        script = self.narrated(2)
        self.engine.version = "2"

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, self.paragraphs)

    def test_foreign_files_in_output_folder_are_kept(self):
        """Requirement text: only audio of blocks that left the script is removed."""
        script = self.narrated(3)
        (self.out / "notes.txt").write_text("my notes", encoding="utf-8")
        (self.out / "music.wav").write_bytes(b"not a block")
        self.rewrite(script, self.paragraphs[:2])

        self.assert_ok(self.run_speak(script))

        self.assertEqual((self.out / "notes.txt").read_text(encoding="utf-8"), "my notes")
        self.assertEqual((self.out / "music.wav").read_bytes(), b"not a block")
        self.assertEqual(block_files(self.out), ["block-001.wav", "block-002.wav"])

    def test_identical_paragraphs_each_get_their_own_audio(self):
        """Requirement text: every block has its own file, also when texts repeat."""
        script = self.write_script(script_text(["Same line.", "Different line.", "Same line."]))

        self.assert_ok(self.run_speak(script))
        self.assertEqual(block_files(self.out), ["block-001.wav", "block-002.wav", "block-003.wav"])
        self.engine.calls.clear()
        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.statuses(self.out), ["ok"] * 3)


class RedoTests(SpeakTestCase):
    """Requirement: Примусова перегенерація вибраних блоків."""

    def narrated(self, count):
        script = self.script_of(count)
        self.assert_ok(self.run_speak(script))
        self.engine.calls.clear()
        return script

    def test_redo_one_block(self):
        """Scenario: Перегенерація одного блока"""
        script = self.narrated(8)
        before = self.audio_snapshot()
        old_duration = self.manifest(self.out)["blocks"][6]["duration_sec"]
        self.engine.extra_frames = 800           # the new take is 0.1 s longer

        self.assert_ok(self.run_speak(script, "--redo", "7"))

        self.assertEqual(self.engine.calls, [self.paragraphs[6]])
        after = self.audio_snapshot()
        self.assertEqual(sorted(after), sorted(before))
        self.assertNotEqual(after["block-007.wav"][0], before["block-007.wav"][0])
        block = self.manifest(self.out)["blocks"][6]
        self.assertEqual(block["status"], "ok")
        self.assertAlmostEqual(block["duration_sec"], old_duration + 0.1, places=5)
        self.assertAlmostEqual(block["duration_sec"], wav_duration(self.out / "block-007.wav"),
                               places=5)
        for name in before:
            if name != "block-007.wav":
                self.assertEqual(after[name], before[name], f"{name} must stay untouched")

    def test_redo_list_and_range(self):
        """Scenario: Список і діапазон"""
        script = self.narrated(8)
        before = self.audio_snapshot()
        self.engine.extra_frames = 80            # makes a new take distinguishable

        self.assert_ok(self.run_speak(script, "--redo", "2,5-6"))

        self.assertEqual(self.engine.calls,
                         [self.paragraphs[1], self.paragraphs[4], self.paragraphs[5]])
        after = self.audio_snapshot()
        for number in (1, 3, 4, 7, 8):
            name = f"block-{number:03d}.wav"
            self.assertEqual(after[name], before[name])
        for number in (2, 5, 6):
            name = f"block-{number:03d}.wav"
            self.assertNotEqual(after[name][0], before[name][0], f"{name} must be a new take")
        self.assertEqual(self.statuses(self.out), ["ok"] * 8)

    def test_redo_out_of_range(self):
        """Scenario: Номер поза межами"""
        script = self.narrated(8)
        before = snapshot(self.out)

        result = self.assert_fails(self.run_speak(script, "--redo", "99"))

        self.assertIn("99", result.err)
        self.assertRegex(result.err, r"\b1\s*[-–]\s*8\b")
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(snapshot(self.out), before)

    def test_redo_out_of_range_on_fresh_folder_writes_nothing(self):
        """Scenario: Номер поза межами (без попереднього прогону нічого не створюється)"""
        script = self.script_of(8)

        for spec in ("99", "0", "7-9", "abc", "3-2"):
            with self.subTest(redo=spec):
                self.assert_fails(self.run_speak(script, "--redo", spec))
                self.assertEqual(self.engine.calls, [])
                self.assertFalse(self.out.exists())


class TrialRunTests(SpeakTestCase):
    """Requirement: Пробний режим."""

    def test_first_n_blocks(self):
        """Scenario: Перші N блоків"""
        script = self.script_of(10)

        self.assert_ok(self.run_speak(script, "--first", "2"))

        self.assertEqual(self.engine.calls, self.paragraphs[:2])
        self.assertEqual(block_files(self.out), ["block-001.wav", "block-002.wav"])
        blocks = self.manifest(self.out)["blocks"]
        self.assertEqual(len(blocks), 10)
        self.assertEqual([b["status"] for b in blocks], ["ok"] * 2 + ["pending"] * 8)
        self.assertEqual([b["text"] for b in blocks], self.paragraphs)

    def test_only_one_block(self):
        """Scenario: Один вибраний блок"""
        script = self.script_of(10)

        self.assert_ok(self.run_speak(script, "--only", "5"))

        self.assertEqual(self.engine.calls, [self.paragraphs[4]])
        self.assertEqual(block_files(self.out), ["block-005.wav"])
        self.assertEqual(self.statuses(self.out),
                         ["pending"] * 4 + ["ok"] + ["pending"] * 5)

    def test_only_list_and_range(self):
        """Requirement text: --only takes a list of numbers and ranges."""
        script = self.script_of(10)

        self.assert_ok(self.run_speak(script, "--only", "2,5-6"))

        self.assertEqual(self.engine.calls, [self.paragraphs[i] for i in (1, 4, 5)])
        self.assertEqual(block_files(self.out), ["block-002.wav", "block-005.wav", "block-006.wav"])

    def test_full_run_after_trial(self):
        """Scenario: Повний прогін після пробного"""
        script = self.script_of(10)
        self.assert_ok(self.run_speak(script, "--first", "2"))
        before = self.audio_snapshot()
        self.engine.calls.clear()

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, self.paragraphs[2:])
        after = self.audio_snapshot()
        self.assertEqual(sorted(after), [f"block-{i:03d}.wav" for i in range(1, 11)])
        self.assertEqual(after["block-001.wav"], before["block-001.wav"])
        self.assertEqual(after["block-002.wav"], before["block-002.wav"])
        self.assertEqual(self.statuses(self.out), ["ok"] * 10)

    def test_trial_after_trial_keeps_earlier_blocks(self):
        """Requirement text: blocks narrated in a trial run are reused later."""
        script = self.script_of(6)
        self.assert_ok(self.run_speak(script, "--first", "2"))
        self.engine.calls.clear()

        self.assert_ok(self.run_speak(script, "--only", "5"))

        self.assertEqual(self.engine.calls, [self.paragraphs[4]])
        self.assertEqual(self.statuses(self.out),
                         ["ok", "ok", "pending", "pending", "ok", "pending"])
        self.assertEqual(block_files(self.out), ["block-001.wav", "block-002.wav", "block-005.wav"])

    def test_first_zero_is_rejected(self):
        """Scenario: Недопустиме значення"""
        script = self.script_of(10)

        for value in ("0", "-1", "two"):
            with self.subTest(first=value):
                result = self.assert_fails(self.run_speak(script, f"--first={value}"))
                self.assertIn("positive integer", result.err)
                self.assertEqual(self.engine.calls, [])
                self.assertFalse(self.out.exists())


class FailureTests(SpeakTestCase):
    """Requirement: Стійкість до збоїв під час синтезу."""

    def failed_run(self):
        script = self.script_of(5)
        self.engine.fail_texts = {self.paragraphs[2]}
        result = self.run_speak(script)
        return script, result

    def test_failure_on_one_block(self):
        """Scenario: Збій на одному блоці"""
        script, result = self.failed_run()

        self.assert_fails(result)
        self.assertEqual(self.engine.calls, self.paragraphs, "the run continues after a failure")
        self.assertEqual(block_files(self.out),
                         ["block-001.wav", "block-002.wav", "block-004.wav", "block-005.wav"])
        blocks = self.manifest(self.out)["blocks"]
        self.assertEqual([b["status"] for b in blocks], ["ok", "ok", "failed", "ok", "ok"])
        self.assertIn("fake engine exploded", blocks[2]["error"])
        self.assertFalse(blocks[2]["file"])
        for block in blocks:
            if block["status"] == "ok":
                self.assertTrue((self.out / block["file"]).is_file())
        self.assertEqual([p for p in tree(self.out) if p.endswith(".part")], [])
        summary = [line for line in (result.out + result.err).splitlines() if "ailed blocks" in line]
        self.assertEqual(len(summary), 1, result)
        self.assertRegex(summary[0], r"\b3\b")

    def test_retry_after_failure(self):
        """Scenario: Повтор після збою"""
        script, _ = self.failed_run()
        before = self.audio_snapshot()
        self.engine.fail_texts = set()
        self.engine.calls.clear()

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, [self.paragraphs[2]])
        self.assertEqual(self.statuses(self.out), ["ok"] * 5)
        self.assertIsNone(self.manifest(self.out)["blocks"][2].get("error"))
        after = self.audio_snapshot()
        for name in before:
            self.assertEqual(after[name], before[name])
        self.assertIn("block-003.wav", after)

    def test_interrupted_by_user(self):
        """Scenario: Переривання користувачем"""
        script = self.script_of(5)
        self.engine.interrupt_at_call = 3

        result = self.run_speak(script)

        self.assertNotEqual(result.code, 0)
        self.assertNotIn("Traceback", result.err)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()),
                         ["block-001.wav", "block-002.wav", "manifest.json"])
        blocks = self.manifest(self.out)["blocks"]
        self.assertEqual([b["status"] for b in blocks][:2], ["ok", "ok"])
        self.assertNotIn("ok", [b["status"] for b in blocks][2:])
        for block in blocks[:2]:
            self.assertAlmostEqual(block["duration_sec"], wav_duration(self.out / block["file"]),
                                   places=5)

        # The next run continues with the third block.
        before = self.audio_snapshot()
        self.engine.interrupt_at_call = None
        self.engine.calls.clear()
        self.assert_ok(self.run_speak(script))
        self.assertEqual(self.engine.calls, self.paragraphs[2:])
        self.assertEqual(self.statuses(self.out), ["ok"] * 5)
        for name in before:
            self.assertEqual(self.audio_snapshot()[name], before[name])

    def test_empty_audio_from_engine_counts_as_failure(self):
        """Requirement text: an unfinished audio file must not stay under the block name."""
        script = self.script_of(2)
        from narrator.engines import Audio
        original = self.engine.synthesize

        def empty_first(text, sample):
            if text == self.paragraphs[0]:
                self.engine.calls.append(text)
                return Audio(pcm=b"", sample_rate=8000)
            return original(text, sample)

        self.engine.synthesize = empty_first
        result = self.assert_fails(self.run_speak(script))

        self.assertEqual(self.statuses(self.out), ["failed", "ok"])
        self.assertEqual(block_files(self.out), ["block-002.wav"])
        self.assertRegex(result.out + result.err, r"\b1\b")


class InputErrorTests(SpeakTestCase):
    """Requirement: Зрозумілі помилки вхідних даних."""

    def assert_clean_refusal(self, result, one_line=True):
        """Exit code != 0, one message on stderr, no traceback, engine not loaded, nothing written."""
        self.assert_fails(result)
        if one_line:
            lines = [line for line in result.err.splitlines() if line.strip()]
            self.assertEqual(len(lines), 1, result.err)
        self.assertEqual(self.engine.calls, [])
        self.assertFalse(self.out.exists(), "nothing may be written")
        self.assertFalse((self.home / "narration").exists(), "nothing may be written")

    def guarded(self, *argv):
        """Run the CLI while asserting that no engine gets created."""
        with mock.patch.object(engines, "create",
                               side_effect=AssertionError("the engine must not be loaded")) as create:
            result = self.run_cli(*argv)
        create.assert_not_called()
        return result

    def test_unknown_profile(self):
        """Scenario: Немає такого профілю (є інші профілі — вони перелічені)"""
        script = self.script_of(2)

        result = self.guarded("speak", script, "--voice", "nosuch", "--engine", "fake",
                              "--out", self.out)

        self.assert_clean_refusal(result)
        self.assertIn("nosuch", result.err)
        self.assertIn("myvoice", result.err)

    def test_unknown_profile_when_there_are_none(self):
        """Scenario: Немає такого профілю (профілів немає — підказка, як створити перший)"""
        self.assert_ok(self.run_cli("profile", "remove", "myvoice"))
        script = self.script_of(2)

        result = self.guarded("speak", script, "--voice", "nosuch", "--engine", "fake",
                              "--out", self.out)

        self.assert_clean_refusal(result)
        self.assertIn("nosuch", result.err)
        self.assertIn("profile add", result.err)

    def test_voice_not_given(self):
        """Scenario: Профіль не вказано"""
        script = self.script_of(2)

        result = self.guarded("speak", script, "--engine", "fake", "--out", self.out)

        self.assert_clean_refusal(result, one_line=False)
        self.assertIn("--voice", result.err)
        self.assertIn("required", result.err)

    def test_profile_without_consent_record(self):
        """Scenario: Профіль без запису про згоду"""
        script = self.script_of(2)
        meta_path = self.voices / "myvoice" / "profile.json"
        for label, mutate in (("no consent key", lambda d: d.pop("consent")),
                              ("consent is null", lambda d: d.update(consent=None)),
                              ("consent is empty", lambda d: d.update(consent={}))):
            with self.subTest(case=label):
                data = self.profile_meta("myvoice")
                mutate(data)
                meta_path.write_text(json.dumps(data), encoding="utf-8")

                result = self.guarded("speak", script, "--voice", "myvoice", "--engine", "fake",
                                      "--out", self.out)

                self.assert_clean_refusal(result)
                self.assertIn("consent", result.err)
                self.assertIn("myvoice", result.err)
                self.assertIn("profile add", result.err)
                self.assertIn("--consent", result.err)

    def test_missing_script_file(self):
        """Scenario: Файл сценарію відсутній"""
        missing = self.work / "no-such-script.md"

        result = self.guarded("speak", missing, "--voice", "myvoice", "--engine", "fake",
                              "--out", self.out)

        self.assert_clean_refusal(result)
        self.assertIn(str(missing), result.err)

    def test_empty_script(self):
        """Scenario: Порожній сценарій"""
        cases = (("empty file", ""),
                 ("whitespace", "\n\n   \n"),
                 ("headings, markup and directions",
                  "---\ntitle: x\n---\n\n# Title\n\n## Another\n\n[ON SCREEN: logo]\n\n***\n\n"
                  "<!-- note -->\n\n**[PAUSE]**\n\n```\ncode\n```\n"))
        for label, text in cases:
            with self.subTest(case=label):
                script = self.write_script(text, "empty.md")

                result = self.guarded("speak", script, "--voice", "myvoice", "--engine", "fake",
                                      "--out", self.out)

                self.assert_clean_refusal(result)
                self.assertIn("no text to narrate", result.err)

    def test_empty_script_does_not_create_default_folder(self):
        """Scenario: Порожній сценарій (типова вихідна папка не створюється)"""
        script = self.write_script("# Only a heading\n\n[PAUSE]\n", "empty.md")

        result = self.run_cli("speak", script, "--voice", "myvoice", "--engine", "stub")

        self.assert_fails(result)
        self.assertFalse((self.home / "narration").exists())

    def test_script_not_utf8(self):
        """Scenario: Сценарій не в UTF-8"""
        script = self.work / "latin1.txt"
        script.write_bytes("Café on Europa, naïve idea.".encode("latin-1"))

        result = self.guarded("speak", script, "--voice", "myvoice", "--engine", "fake",
                              "--out", self.out)

        self.assert_clean_refusal(result)
        self.assertIn("UTF-8", result.err)

    def test_utf8_script_with_bom_and_non_ascii_text_is_accepted(self):
        """Requirement text: UTF-8 scripts are read as such (BOM, non-ASCII letters)."""
        script = self.work / "bom.txt"
        script.write_bytes(b"\xef\xbb\xbf" + "Café on Europa — a naïve idea.".encode("utf-8"))

        self.assert_ok(self.run_speak(script))

        self.assertEqual(self.engine.calls, ["Café on Europa — a naïve idea."])


if __name__ == "__main__":
    unittest.main()
