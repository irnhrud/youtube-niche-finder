"""Spec ``script-narration``, scenarios added after the review: protection of an output
folder that belongs to another script, a failed ``--redo``, an engine that cannot start,
a voice sample that no longer matches its checksum, and interrupted renames (review B1).

"Unchanged" always means byte for byte (and same mtime): ``snapshot()`` of the folder."""

import os
import re
import unittest
import wave
from unittest import mock

from helpers import (FakeEngine, NarratorTestCase, block_files, numbered_paragraphs, script_text,
                     snapshot, tree, wav_duration)

from narrator import engines
from narrator.engines import EngineUnavailable

BLOCK_NAME = re.compile(r"block-\d{3,}\.wav")


class SafetyTestCase(NarratorTestCase):
    def setUp(self):
        super().setUp()
        self.add_profile("myvoice")
        self.engine = self.register_engine("fake")
        self.out = self.tmp / "out"

    def narrate(self, count=4, filename="story.md"):
        self.paragraphs = numbered_paragraphs(count)
        script = self.write_script(script_text(self.paragraphs), filename)
        self.assert_ok(self.speak(script, out=self.out))
        self.engine.calls.clear()
        self.engine.warm_ups = 0
        return script

    def expected_frames(self, text):
        """Raw PCM the fake engine produces for this text (its signal depends on the text)."""
        return FakeEngine().synthesize(text, None).pcm

    def assert_audio_matches_text(self, out_dir):
        blocks = self.manifest(out_dir)["blocks"]
        for block in blocks:
            self.assertEqual(block["status"], "ok", block)
            path = out_dir / block["file"]
            with wave.open(str(path), "rb") as wf:
                frames = wf.readframes(wf.getnframes())
            self.assertEqual(frames, self.expected_frames(block["text"]),
                             f"{block['file']} does not hold the audio of its own text")
            self.assertAlmostEqual(block["duration_sec"], wav_duration(path), places=5)
        self.assertEqual(block_files(out_dir), [b["file"] for b in blocks])


class ForeignFolderTests(SafetyTestCase):
    """Requirement: Захист вихідної папки іншого сценарію."""

    def two_scripts(self):
        (self.work / "a").mkdir()
        (self.work / "b").mkdir()
        first = self.work / "a" / "ep.md"
        first.write_text(script_text(numbered_paragraphs(3)), encoding="utf-8")
        second = self.work / "b" / "ep.md"
        second.write_text(script_text(["A completely different episode.", "With two blocks."]),
                          encoding="utf-8")
        self.assert_ok(self.run_cli("speak", first, "--voice", "myvoice", "--engine", "fake"))
        self.engine.calls.clear()
        self.engine.warm_ups = 0
        return first, second, self.home / "narration" / "ep"

    def test_folder_belongs_to_another_script(self):
        """Scenario: Папка належить іншому сценарію"""
        first, second, folder = self.two_scripts()
        before = snapshot(folder)
        self.assertEqual(len(before), 4)        # three blocks and the manifest

        result = self.run_cli("speak", second, "--voice", "myvoice", "--engine", "fake")

        self.assert_fails(result)
        self.assertIn(str(first), result.err)
        self.assertIn(str(second), result.err)
        self.assertIn("--out", result.err)
        self.assertEqual(snapshot(folder), before)
        self.assertEqual(tree(folder), sorted(before))
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.manifest(folder)["script"]["path"], str(first))

    def test_folder_of_another_script_given_with_out(self):
        """Scenario: Папка належить іншому сценарію (ту саму папку задано через --out)"""
        script = self.narrate(3)
        before = snapshot(self.out)
        other = self.write_script(script_text(["Another story entirely."]), "other.md")

        for extra in ((), ("--redo", "1"), ("--first", "1"), ("--only", "1")):
            with self.subTest(extra=extra):
                result = self.assert_fails(self.speak(other, *extra, out=self.out))
                self.assertIn(str(script), result.err)
                self.assertIn(str(other), result.err)
                self.assertEqual(snapshot(self.out), before)
                self.assertEqual(self.engine.calls, [])

    def test_same_script_by_another_spelling_of_its_path_is_not_foreign(self):
        """Requirement text: only a manifest of ANOTHER script file blocks the run."""
        script = self.narrate(2)
        alias = script.parent / "." / script.name

        self.assert_ok(self.speak(alias, out=self.out))

        self.assertEqual(self.engine.calls, [])

    def test_block_files_without_manifest(self):
        """Scenario: Блоки без маніфесту"""
        script = self.write_script(script_text(numbered_paragraphs(2)))
        self.out.mkdir()
        (self.out / "block-001.wav").write_bytes(b"someone else's audio")
        (self.out / "block-999.wav").write_bytes(b"more of it")
        (self.out / "notes.txt").write_text("keep me", encoding="utf-8")
        before = snapshot(self.out)

        for extra in ((), ("--adopt",)):
            with self.subTest(extra=extra):
                result = self.assert_fails(self.speak(script, *extra, out=self.out))

                self.assertIn("unknown origin", result.err)
                self.assertRegex(result.err, r"empty or another folder")
                self.assertEqual(snapshot(self.out), before)
                self.assertEqual(self.engine.calls, [])

    def test_empty_or_unrelated_folder_is_fine(self):
        """Requirement text: only block files without a manifest block the run."""
        script = self.write_script(script_text(numbered_paragraphs(2)))
        self.out.mkdir()
        (self.out / "notes.txt").write_text("keep me", encoding="utf-8")
        (self.out / "music.wav").write_bytes(b"not a block")

        self.assert_ok(self.speak(script, out=self.out))

        self.assertEqual(block_files(self.out), ["block-001.wav", "block-002.wav"])
        self.assertEqual((self.out / "music.wav").read_bytes(), b"not a block")

    def test_adopt_after_renaming_the_script(self):
        """Scenario: Свідоме продовження після перейменування сценарію"""
        script = self.narrate(3)
        before = snapshot(self.out)
        renamed = script.with_name("renamed-story.md")
        os.rename(script, renamed)

        # Without --adopt the run is refused and nothing changes.
        refused = self.assert_fails(self.speak(renamed, out=self.out))
        self.assertIn("--adopt", refused.err)
        self.assertEqual(snapshot(self.out), before)

        self.assert_ok(self.speak(renamed, "--adopt", out=self.out))

        self.assertEqual(self.engine.calls, [], "no block may be synthesized again")
        data = self.manifest(self.out)
        self.assertEqual(data["script"]["path"], str(renamed))
        self.assertEqual([b["status"] for b in data["blocks"]], ["ok"] * 3)
        after = snapshot(self.out)
        for name in block_files(self.out):
            self.assertEqual(after[name], before[name], f"{name} must stay untouched")
        # From now on the folder belongs to the renamed script.
        self.assert_ok(self.speak(renamed, out=self.out))
        self.assertEqual(self.engine.calls, [])

    def test_dry_run_warns_about_foreign_folder(self):
        """Scenario: Сухий прогін попереджає про чужу папку"""
        first, second, folder = self.two_scripts()
        before = snapshot(folder)
        everything = tree(self.tmp)

        with mock.patch.object(engines, "create",
                               side_effect=AssertionError("a dry run must not load the engine")):
            result = self.run_cli("speak", second, "--voice", "myvoice", "--engine", "fake",
                                  "--dry-run")

        self.assert_ok(result)
        rows = [line for line in result.out.splitlines() if "chars" in line and "[" in line]
        self.assertEqual(len(rows), 2)
        self.assertIn("A completely different episode.", rows[0])
        text = result.out + result.err
        self.assertIn("warning", text)
        self.assertRegex(text, r"real run would be refused")
        self.assertIn(str(first), text)
        self.assertEqual(snapshot(folder), before)
        self.assertEqual(tree(self.tmp), everything)

    def test_dry_run_warns_about_blocks_without_manifest(self):
        """Scenario: Сухий прогін попереджає про чужу папку (блоки без маніфесту)"""
        script = self.write_script(script_text(numbered_paragraphs(2)))
        self.out.mkdir()
        (self.out / "block-001.wav").write_bytes(b"someone else's audio")
        before = snapshot(self.out)

        result = self.assert_ok(self.speak(script, "--dry-run", out=self.out))

        self.assertRegex(result.out + result.err, r"real run would be refused")
        self.assertEqual(snapshot(self.out), before)


class RedoKeepsPreviousTakeTests(SafetyTestCase):
    """Requirement: Примусова перегенерація вибраних блоків."""

    def test_failed_redo_keeps_previous_take(self):
        """Scenario: Невдала перегенерація зберігає попередній дубль"""
        script = self.narrate(4)
        before = snapshot(self.out)
        old_entry = self.manifest(self.out)["blocks"][1]
        self.engine.fail_texts = {self.paragraphs[1]}

        result = self.speak(script, "--redo", "2", out=self.out)

        self.assert_fails(result)
        self.assertEqual(self.engine.calls, [self.paragraphs[1]])
        after = snapshot(self.out)
        self.assertEqual(after["block-002.wav"], before["block-002.wav"])
        for name in block_files(self.out):
            self.assertEqual(after[name], before[name])
        self.assertEqual(sorted(after), sorted(before), "no leftovers such as .part files")
        entry = self.manifest(self.out)["blocks"][1]
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["duration_sec"], old_entry["duration_sec"])
        self.assertEqual(entry["file"], "block-002.wav")
        self.assertEqual(self.statuses(self.out), ["ok"] * 4)
        text = result.out + result.err
        self.assertRegex(text, r"[Rr]edo failed")
        self.assertRegex(text, r"block(s:)? 2\b")
        self.assertRegex(text, r"previous takes? (is|were) kept")

        # Once the engine works again the same --redo replaces the take.
        self.engine.fail_texts = set()
        self.engine.extra_frames = 160
        self.engine.calls.clear()
        self.assert_ok(self.speak(script, "--redo", "2", out=self.out))
        self.assertEqual(self.engine.calls, [self.paragraphs[1]])
        self.assertNotEqual(snapshot(self.out)["block-002.wav"][0], before["block-002.wav"][0])

    def test_interrupted_redo_keeps_previous_take(self):
        """Scenario: Невдала перегенерація зберігає попередній дубль (переривання замість помилки)"""
        script = self.narrate(3)
        before = snapshot(self.out)
        self.engine.interrupt_at_call = 1

        result = self.speak(script, "--redo", "2", out=self.out)

        self.assertNotEqual(result.code, 0)
        after = snapshot(self.out)
        for name in block_files(self.out):
            self.assertEqual(after[name], before[name])
        self.assertEqual(self.statuses(self.out), ["ok"] * 3)


class EngineCannotStartTests(SafetyTestCase):
    """Requirement: Змінний рушій синтезу (сценарії після рев'ю)."""

    def test_unavailable_engine_does_not_clean_the_folder(self):
        """Scenario: Недоступний рушій не чистить вихідну папку"""
        script = self.narrate(3)
        before = snapshot(self.out)

        def missing():
            raise EngineUnavailable("the 'nodeps' engine needs somepackage, which is not installed")

        engines.register("nodeps", missing)
        self.addCleanup(engines.unregister, "nodeps")

        for extra in ((), ("--redo", "1"), ("--only", "2")):
            with self.subTest(extra=extra):
                result = self.assert_fails(self.speak(script, *extra, engine="nodeps", out=self.out))
                self.assertIn("not installed", result.err)
                self.assertEqual(snapshot(self.out), before)
                self.assertEqual(sorted(tree(self.out)), sorted(before))

    def test_default_engine_without_dependencies_does_not_clean_the_folder(self):
        """Scenario: Недоступний рушій не чистить вихідну папку (рушій за замовчуванням)"""
        import importlib.util
        try:
            installed = all(importlib.util.find_spec(m) is not None for m in ("torch", "chatterbox"))
        except (ImportError, ValueError):
            installed = False
        if installed:
            self.skipTest("the default engine's dependencies are installed on this machine")
        script = self.narrate(3)
        before = snapshot(self.out)

        result = self.assert_fails(self.run_cli("speak", script, "--voice", "myvoice",
                                                "--out", self.out))

        self.assertIn("requirements-voice.txt", result.err)
        self.assertEqual(snapshot(self.out), before)

    def test_engine_did_not_start(self):
        """Scenario: Рушій не стартував"""
        script = self.narrate(3)
        self.add_profile("guest", seconds=13.0, amplitude=0.3)
        other = self.register_engine("other")
        other.unavailable = "the model could not be loaded (RuntimeError: weights are missing)"
        before = snapshot(self.out)

        def stale_by_version():
            self.engine.version = "2"
            self.engine.unavailable = "the model could not be loaded (RuntimeError: weights are missing)"
            return self.speak(script, out=self.out), self.engine

        def stale_by_engine():
            return self.speak(script, engine="other", out=self.out), other

        def stale_by_profile():
            self.engine.version = "1"
            return self.speak(script, voice="guest", out=self.out), self.engine

        for label, run in (("engine version changed", stale_by_version),
                           ("engine changed", stale_by_engine),
                           ("profile changed", stale_by_profile)):
            with self.subTest(case=label):
                result, used = run()

                self.assert_fails(result)
                lines = [line for line in result.err.splitlines() if line.strip()]
                self.assertEqual(len(lines), 1, result.err)
                self.assertIn("could not be loaded", lines[0])
                self.assertEqual(result.out.strip(), "")
                self.assertGreaterEqual(used.warm_ups, 1)
                self.assertEqual(used.calls, [])
                self.assertEqual(snapshot(self.out), before)
                self.assertEqual(sorted(tree(self.out)), sorted(before),
                                 "nothing may be removed, renamed or added")

    def test_engine_that_starts_proceeds_normally(self):
        """Requirement text: warm-up happens before changes, then the stale blocks are redone."""
        script = self.narrate(3)
        self.engine.version = "2"

        self.assert_ok(self.speak(script, out=self.out))

        self.assertEqual(self.engine.warm_ups, 1)
        self.assertEqual(self.engine.calls, self.paragraphs)

    def test_up_to_date_narration_does_not_need_the_model(self):
        """Design: warm-up is skipped when nothing has to be synthesized."""
        script = self.narrate(3)
        self.engine.unavailable = "the model could not be loaded"

        result = self.assert_ok(self.speak(script, out=self.out))

        self.assertIn("up to date", result.out)


class SampleChecksumTests(SafetyTestCase):
    """Requirement: Зрозумілі помилки вхідних даних (сценарій після рев'ю)."""

    def tamper(self):
        replacement = self.sample("impostor.wav", seconds=12.0, amplitude=0.25)
        self.profile_sample("myvoice").write_bytes(replacement.read_bytes())

    def guarded(self, *argv):
        with mock.patch.object(engines, "create",
                               side_effect=AssertionError("the engine must not be loaded")) as create:
            result = self.run_cli(*argv)
        create.assert_not_called()
        return result

    def test_sample_does_not_match_checksum(self):
        """Scenario: Зразок профілю не відповідає контрольній сумі"""
        script = self.narrate(3)
        before = snapshot(self.out)
        self.tamper()

        for extra in ((), ("--dry-run",), ("--redo", "1")):
            with self.subTest(extra=extra):
                result = self.guarded("speak", script, "--voice", "myvoice", "--engine", "fake",
                                      "--out", self.out, *extra)

                self.assert_fails(result)
                lines = [line for line in result.err.splitlines() if line.strip()]
                self.assertEqual(len(lines), 1, result.err)
                self.assertIn("myvoice", result.err)
                self.assertIn("changed after consent", result.err)
                self.assertIn("--replace", result.err)
                self.assertEqual(self.engine.calls, [])
                self.assertEqual(self.engine.warm_ups, 0)
                self.assertEqual(snapshot(self.out), before)

    def test_sample_mismatch_creates_no_output_folder(self):
        """Scenario: Зразок профілю не відповідає контрольній сумі (нова папка не створюється)"""
        script = self.write_script(script_text(numbered_paragraphs(2)))
        self.tamper()

        result = self.guarded("speak", script, "--voice", "myvoice", "--engine", "fake",
                              "--out", self.out)

        self.assert_fails(result)
        self.assertFalse(self.out.exists())
        self.assertFalse((self.home / "narration").exists())

    def test_recreating_the_profile_makes_it_usable_again(self):
        """Scenario: Зразок профілю не відповідає контрольній сумі (порада з повідомлення працює)"""
        script = self.narrate(2)
        self.tamper()
        self.assert_fails(self.speak(script, out=self.out))
        fresh = self.sample("fresh.wav", seconds=12.0, amplitude=0.4)

        self.assert_ok(self.run_cli("profile", "add", "myvoice", "--sample", fresh,
                                    "--consent", "own", "--replace"))
        self.assert_ok(self.speak(script, out=self.out))

        self.assertEqual(self.engine.calls, self.paragraphs)    # new voice sample, new audio


class InterruptedRenameTests(SafetyTestCase):
    """Review B1 (tasks 9.1): requirement «Стійкість до збоїв під час синтезу»."""

    def breaking_replace(self, fail_at, error):
        """os.replace that raises on the N-th final rename of a reused block (not a new take)."""
        real = os.replace
        state = {"final": 0, "raised": False}

        def replace(src, dst, *args, **kwargs):
            src_name, dst_name = os.path.basename(str(src)), os.path.basename(str(dst))
            if BLOCK_NAME.fullmatch(dst_name) and not src_name.endswith(".part"):
                state["final"] += 1
                if state["final"] == fail_at and not state["raised"]:
                    state["raised"] = True
                    raise error
            return real(src, dst, *args, **kwargs)

        replace.state = state
        return replace

    def run_case(self, fail_at, error, edit):
        script = self.narrate(5)
        original = list(self.paragraphs)
        self.paragraphs = edit(original)
        script.write_text(script_text(self.paragraphs), encoding="utf-8")
        fake = self.breaking_replace(fail_at, error)

        with mock.patch("os.replace", fake):
            broken = self.speak(script, out=self.out)

        self.assertTrue(fake.state["raised"], "the test did not reach the final renames")
        self.assertNotEqual(broken.code, 0, broken)
        self.assertNotIn("Traceback", broken.err)

        # The same command again brings the folder to a consistent state.
        self.assert_ok(self.speak(script, out=self.out))
        self.assertEqual([b["text"] for b in self.manifest(self.out)["blocks"]], self.paragraphs)
        self.assert_audio_matches_text(self.out)
        self.assertEqual([p for p in tree(self.out) if p.endswith((".part", ".moving", ".tmp"))], [])
        # And one more run has nothing left to do.
        self.engine.calls.clear()
        self.assert_ok(self.speak(script, out=self.out))
        self.assertEqual(self.engine.calls, [])
        self.assert_audio_matches_text(self.out)
        return script

    def test_interrupt_during_final_renames_after_insert(self):
        """Scenario: Переривання користувачем (додатковий тест B1: переривання посеред перейменувань після вставки абзацу)"""
        insert = lambda old: old[:1] + ["A new paragraph right after the first."] + old[1:]
        for fail_at in (1, 2, 3, 4):
            with self.subTest(interrupted_rename=fail_at):
                self.setUp()
                self.run_case(fail_at, KeyboardInterrupt(), insert)
                self.doCleanups()

    def test_io_error_during_final_renames_after_insert(self):
        """Scenario: Переривання користувачем (додатковий тест B1: помилка вводу-виводу посеред перейменувань)"""
        insert = lambda old: old[:1] + ["A new paragraph right after the first."] + old[1:]
        for fail_at in (1, 3):
            with self.subTest(failed_rename=fail_at):
                self.setUp()
                self.run_case(fail_at, OSError(5, "Input/output error"), insert)
                self.doCleanups()

    def test_interrupt_during_final_renames_after_removal(self):
        """Scenario: Переривання користувачем (додатковий тест B1: номери зсуваються вниз)"""
        remove_first = lambda old: old[1:]
        for fail_at in (1, 2, 3):
            with self.subTest(interrupted_rename=fail_at):
                self.setUp()
                self.run_case(fail_at, KeyboardInterrupt(), remove_first)
                self.doCleanups()

    def test_assembly_after_interrupted_renames_has_every_block_in_place(self):
        """Scenario: Переривання користувачем (додатковий тест B1: складений файл без чужого аудіо)"""
        insert = lambda old: old[:1] + ["A new paragraph right after the first."] + old[1:]
        self.run_case(2, KeyboardInterrupt(), insert)

        self.assert_ok(self.run_cli("assemble", self.out))

        with wave.open(str(self.out / "story.wav"), "rb") as wf:
            final = wf.readframes(wf.getnframes())
        pos = 0
        for text in self.paragraphs:
            expected = self.expected_frames(text)
            pos = final.find(expected, pos)
            self.assertNotEqual(pos, -1, f"audio of {text!r} is missing or out of order")
            pos += len(expected)

    def test_swapped_audio_is_not_trusted(self):
        """Tasks 9.1: a file whose real duration differs from duration_sec is not reused."""
        script = self.narrate(3)
        self.paragraphs[2] = self.paragraphs[2] + " And a longer tail."
        script.write_text(script_text(self.paragraphs), encoding="utf-8")
        self.assert_ok(self.speak(script, out=self.out))
        self.engine.calls.clear()
        (self.out / "block-001.wav").write_bytes((self.out / "block-003.wav").read_bytes())

        self.assert_ok(self.speak(script, out=self.out))

        self.assertEqual(self.engine.calls, [self.paragraphs[0]])
        self.assert_audio_matches_text(self.out)


if __name__ == "__main__":
    unittest.main()
