"""Spec ``script-narration``: pluggable engine and the built-in ``stub`` engine."""

import importlib.util
import sys
import unittest
from unittest import mock

from helpers import (NarratorTestCase, block_files, forbid_network, numbered_paragraphs,
                     script_text, snapshot, wav_params)

from narrator import engines


def _model_dependencies_installed():
    try:
        return all(importlib.util.find_spec(name) is not None for name in ("torch", "chatterbox"))
    except (ImportError, ValueError):
        return False


class EngineTestCase(NarratorTestCase):
    def setUp(self):
        super().setUp()
        self.add_profile("myvoice")
        self.paragraphs = numbered_paragraphs(3)
        self.script = self.write_script(script_text(self.paragraphs))
        self.out = self.tmp / "out"


class StubEngineTests(EngineTestCase):
    """Requirement: Вбудований рушій-заглушка."""

    def test_stub_engine_without_model_dependencies(self):
        """Scenario: Рушій-заглушка без залежностей моделі"""
        def no_run(*args, **kwargs):
            raise AssertionError("the stub engine must not run external programs")

        with forbid_network(), mock.patch("subprocess.run", no_run):
            result = self.speak(self.script, engine="stub", out=self.out)

        self.assert_ok(result)
        self.assertEqual(block_files(self.out), ["block-001.wav", "block-002.wav", "block-003.wav"])
        for name in block_files(self.out):
            channels, width, rate, frames = wav_params(self.out / name)
            self.assertEqual((channels, width), (1, 2))
            self.assertGreater(rate, 0)
            self.assertGreater(frames, 0)
        data = self.manifest(self.out)
        self.assertEqual(data["engine"]["name"], "stub")
        self.assertEqual([b["status"] for b in data["blocks"]], ["ok"] * 3)
        for heavy in ("torch", "chatterbox"):
            self.assertFalse(heavy in sys.modules, f"{heavy} must not be imported")

    def test_stub_is_deterministic(self):
        """Scenario: Заглушка детермінована"""
        first, second = self.tmp / "first", self.tmp / "second"

        self.assert_ok(self.speak(self.script, engine="stub", out=first))
        self.assert_ok(self.speak(self.script, engine="stub", out=second))

        for name in ("block-001.wav", "block-002.wav", "block-003.wav"):
            self.assertEqual((first / name).read_bytes(), (second / name).read_bytes())

        # The same block synthesized again in place (--redo) is byte-identical too.
        before = (first / "block-002.wav").read_bytes()
        self.assert_ok(self.speak(self.script, "--redo", "2", engine="stub", out=first))
        self.assertEqual((first / "block-002.wav").read_bytes(), before)

        engine = engines.create("stub")
        sample = self.profile_sample("myvoice")
        one = engine.synthesize("Europa is an icy moon.", sample)
        two = engines.create("stub").synthesize("Europa is an icy moon.", sample)
        self.assertEqual((one.pcm, one.sample_rate), (two.pcm, two.sample_rate))

    def test_stub_duration_depends_on_text_length(self):
        """Requirement text: the test signal's duration depends on the text length."""
        engine = engines.create("stub")
        sample = self.profile_sample("myvoice")

        short = engine.synthesize("A short sentence here.", sample)
        long = engine.synthesize("A short sentence here, followed by quite a lot more words.", sample)

        self.assertGreater(len(long.pcm), len(short.pcm))
        self.assertEqual(len(short.pcm) % 2, 0)
        self.assertTrue(any(short.pcm), "the signal must not be silence")


class PluggableEngineTests(EngineTestCase):
    """Requirement: Змінний рушій синтезу."""

    @unittest.skipIf(_model_dependencies_installed(),
                     "the default engine's dependencies are installed on this machine")
    def test_default_engine_without_dependencies(self):
        """Scenario: Немає залежностей рушія за замовчуванням"""
        with forbid_network():
            result = self.run_cli("speak", self.script, "--voice", "myvoice")   # default engine

        self.assert_fails(result)
        self.assertRegex(result.err, r"torch|chatterbox")
        self.assertIn("not installed", result.err)
        self.assertIn("requirements-voice.txt", result.err)
        self.assertRegex(result.err, r"pip install -r requirements-voice\.txt")
        self.assertFalse((self.home / "narration").exists(), "nothing may be written")

    @unittest.skipIf(_model_dependencies_installed(),
                     "the default engine's dependencies are installed on this machine")
    def test_default_engine_without_dependencies_keeps_existing_narration(self):
        """Scenario: Немає залежностей рушія за замовчуванням (наявні аудіо й маніфест не змінюються)"""
        self.assert_ok(self.speak(self.script, engine="stub", out=self.out))
        before = snapshot(self.out)

        result = self.run_cli("speak", self.script, "--voice", "myvoice", "--out", self.out)

        self.assert_fails(result)
        self.assertIn("requirements-voice.txt", result.err)
        self.assertEqual(snapshot(self.out), before)

    def test_default_engine_is_the_voice_cloning_model(self):
        """Requirement text: the default engine is the local voice-cloning model, not the stub."""
        self.assertNotEqual(engines.DEFAULT_ENGINE, "stub")
        self.assertIn(engines.DEFAULT_ENGINE, engines.available())
        help_text = " ".join(self.assert_ok(self.run_cli("speak", "--help")).out.split())
        self.assertIn(f"default: {engines.DEFAULT_ENGINE}", help_text)

    def test_unknown_engine(self):
        """Scenario: Невідомий рушій"""
        result = self.speak(self.script, engine="nosuch", out=self.out)

        self.assert_fails(result)
        self.assertIn("nosuch", result.err)
        for name in engines.available():
            self.assertIn(name, result.err)
        self.assertIn("stub", result.err)
        self.assertFalse(self.out.exists())

    def test_unknown_engine_also_fails_in_dry_run(self):
        """Scenario: Невідомий рушій (сухий прогін)"""
        result = self.speak(self.script, "--dry-run", engine="nosuch", out=self.out)
        self.assert_fails(result)
        self.assertIn("stub", result.err)

    def test_changing_engine_regenerates_blocks(self):
        """Scenario: Зміна рушія перегенеровує блоки"""
        self.assert_ok(self.speak(self.script, engine="stub", out=self.out))
        before = snapshot(self.out)
        other = self.register_engine("other")

        # Same command line, only --engine differs.
        self.assert_ok(self.speak(self.script, engine="other", out=self.out))

        self.assertEqual(other.calls, self.paragraphs)
        data = self.manifest(self.out)
        self.assertEqual(data["engine"]["name"], "other")
        self.assertEqual([b["status"] for b in data["blocks"]], ["ok"] * 3)
        after = snapshot(self.out)
        self.assertEqual(block_files(self.out), ["block-001.wav", "block-002.wav", "block-003.wav"])
        for name in block_files(self.out):
            self.assertNotEqual(after[name][0], before[name][0])


if __name__ == "__main__":
    unittest.main()
