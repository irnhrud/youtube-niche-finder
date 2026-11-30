"""Spec ``script-narration``, requirement «Самостійність і локальність інструмента»,
plus end-to-end runs of the real ``narrate.py`` entry point in a subprocess."""

import os
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from helpers import (NarratorTestCase, PROJECT_ROOT, block_files, forbid_network, make_sample,
                     wav_params)

SCRIPT = ("# Europa\n\nEuropa is an icy moon of Jupiter.\n\nIts ocean may hold twice the water "
          "of Earth.\n\n# Io\n\n[ON SCREEN: volcano] Io is the most volcanic world we know.\n")

KEY_LIKE = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")


def clean_env(home, **extra):
    """Environment without API keys or anything secret-looking."""
    env = {name: value for name, value in os.environ.items()
           if not any(mark in name.upper() for mark in KEY_LIKE)}
    env.update({"NARRATOR_HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1"})
    env.update(extra)
    return env


def run_narrate(args, cwd, env, entry=None):
    entry = entry or PROJECT_ROOT / "narrate.py"
    return subprocess.run([sys.executable, "-B", str(entry), *map(str, args)], cwd=str(cwd),
                          env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=120)


class SelfContainedTests(NarratorTestCase):
    """Requirement: Самостійність і локальність інструмента."""

    def test_help_without_model_dependencies(self):
        """Scenario: Довідка без залежностей моделі"""
        proc = run_narrate(["--help"], self.work, clean_env(self.home))

        self.assertEqual(proc.returncode, 0, proc.stderr)
        for command in ("profile", "speak", "assemble"):
            self.assertIn(command, proc.stdout)
        self.assertNotIn("Traceback", proc.stderr)

        # Importing the CLI pulls in neither the model packages nor the real engine module.
        probe = ("import sys; sys.path.insert(0, sys.argv[1]); import narrator.cli; "
                 "bad = [m for m in ('torch', 'chatterbox', 'narrator.engines.chatterbox') "
                 "if m in sys.modules]; print(bad); sys.exit(1 if bad else 0)")
        proc = subprocess.run([sys.executable, "-B", "-c", probe, str(PROJECT_ROOT)],
                              cwd=str(self.work), env=clean_env(self.home),
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_subcommand_help_without_model_dependencies(self):
        """Scenario: Довідка без залежностей моделі (довідка підкоманд)"""
        for args in (["profile", "--help"], ["profile", "add", "--help"], ["speak", "--help"],
                     ["assemble", "--help"]):
            with self.subTest(args=args):
                result = self.assert_ok(self.run_cli(*args))
                self.assertIn("usage:", result.out)

    def test_works_without_env_file_and_keys(self):
        """Scenario: Робота без .env і ключів"""
        # A copy of the tool alone, in a folder that has no .env, run with a key-free environment.
        install = self.tmp / "install"
        install.mkdir()
        shutil.copy2(PROJECT_ROOT / "narrate.py", install / "narrate.py")
        shutil.copytree(PROJECT_ROOT / "narrator", install / "narrator",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.assertFalse((install / ".env").exists())
        env = clean_env(self.home)
        for name in env:
            self.assertFalse(any(mark in name.upper() for mark in KEY_LIKE))
        sample = make_sample(self.work / "voice.wav", seconds=12.0)
        script = self.write_script(SCRIPT, "europa.md")
        entry = install / "narrate.py"

        steps = [["profile", "add", "myvoice", "--sample", sample, "--consent", "own"],
                 ["speak", script, "--voice", "myvoice", "--engine", "stub"],
                 ["assemble", script]]
        for args in steps:
            proc = run_narrate(args, install, env, entry=entry)
            self.assertEqual(proc.returncode, 0, f"{args[0]}: {proc.stderr}")
            self.assertNotIn("Traceback", proc.stderr)

        out = self.home / "narration" / "europa"
        self.assertEqual(block_files(out), ["block-001.wav", "block-002.wav", "block-003.wav"])
        self.assertGreater(wav_params(out / "europa.wav")[3], 0)
        # The tool did not create an .env or anything else inside its own folder.
        self.assertEqual(sorted(p.name for p in install.iterdir()), ["narrate.py", "narrator"])

    def test_source_never_reads_env_file_or_calls_remote_services(self):
        """Requirement text: no .env, no API keys, no YouTube API, no cloud speech services."""
        sources = [PROJECT_ROOT / "narrate.py", *sorted((PROJECT_ROOT / "narrator").rglob("*.py"))]
        self.assertGreater(len(sources), 5)
        banned = (r"\.env(?![a-z])", "API_KEY", "googleapis", "youtube", "urllib", r"http\.client",
                  "requests", "import socket", "openai", "elevenlabs", "boto3")
        for path in sources:
            text = path.read_text(encoding="utf-8")
            for pattern in banned:
                self.assertIsNone(re.search(pattern, text, re.I),
                                  f"{path.name} mentions {pattern!r}")

    def test_full_pipeline_without_network(self):
        """Scenario: Повний конвеєр без мережі"""
        sample = make_sample(self.work / "voice.wav", seconds=12.0)
        script = self.write_script(SCRIPT, "europa.md")

        def no_run(*args, **kwargs):
            raise AssertionError("no external program may be started")

        with forbid_network(), mock.patch("subprocess.run", no_run), \
                mock.patch("subprocess.Popen", no_run):
            created = self.run_cli("profile", "add", "myvoice", "--sample", sample,
                                   "--consent", "own")
            spoken = self.run_cli("speak", script, "--voice", "myvoice", "--engine", "stub")
            joined = self.run_cli("assemble", script)

        self.assert_ok(created)
        self.assert_ok(spoken)
        self.assert_ok(joined)
        out = self.home / "narration" / "europa"
        self.assertEqual(self.statuses(out), ["ok"] * 3)
        self.assertGreater(wav_params(out / "europa.wav")[3], 0)

    def test_full_pipeline_without_network_in_a_subprocess(self):
        """Scenario: Повний конвеєр без мережі (справжній процес, сокети заборонено)"""
        # sitecustomize in a temp folder makes every socket creation fail in the child process.
        guard = self.tmp / "guard"
        guard.mkdir()
        (guard / "sitecustomize.py").write_text(
            "import socket\n"
            "def _refuse(*a, **k):\n"
            "    raise RuntimeError('network access attempted')\n"
            "socket.socket = _refuse\nsocket.create_connection = _refuse\n"
            "socket.getaddrinfo = _refuse\n", encoding="utf-8")
        env = clean_env(self.home, PYTHONPATH=str(guard))
        probe = subprocess.run([sys.executable, "-B", "-c",
                                "import socket\ntry:\n    socket.socket()\nexcept RuntimeError:\n"
                                "    print('blocked')"],
                               env=env, capture_output=True, text=True, timeout=120)
        if "blocked" not in probe.stdout:
            self.skipTest("cannot install the socket guard in a child interpreter")
        sample = make_sample(self.work / "voice.wav", seconds=12.0)
        script = self.write_script(SCRIPT, "europa.md")

        for args in (["profile", "add", "myvoice", "--sample", sample, "--consent", "own"],
                     ["profile", "list"],
                     ["speak", script, "--voice", "myvoice", "--engine", "stub", "--dry-run"],
                     ["speak", script, "--voice", "myvoice", "--engine", "stub"],
                     ["assemble", script]):
            proc = run_narrate(args, self.work, env)
            self.assertEqual(proc.returncode, 0, f"{args}: {proc.stderr}")

        self.assertTrue((self.home / "narration" / "europa" / "europa.wav").is_file())


class EntryPointTests(NarratorTestCase):
    """Exit codes and stderr of the real process (design: CLI conventions)."""

    def test_errors_go_to_stderr_with_nonzero_exit_code(self):
        """Requirement «Зрозумілі помилки вхідних даних»: one message on stderr, no traceback."""
        script = self.write_script(SCRIPT)

        proc = run_narrate(["speak", script, "--voice", "nosuch", "--engine", "stub"],
                           self.work, clean_env(self.home))

        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(len(proc.stderr.strip().splitlines()), 1, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertFalse((self.home / "narration").exists())

    def test_non_interactive_profile_add_without_consent(self):
        """Scenario «Без підтвердження в неінтерактивному запуску» (справжній процес, stdin не термінал)"""
        sample = make_sample(self.work / "voice.wav", seconds=12.0)

        proc = run_narrate(["profile", "add", "myvoice", "--sample", sample],
                           self.work, clean_env(self.home))

        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("--consent", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertFalse((self.home / "voices").exists())

    def test_default_data_folder_is_next_to_the_tool(self):
        """Design: without NARRATOR_HOME data lives in data/ next to narrate.py (not written here)."""
        import narrator
        with mock.patch.dict(os.environ):
            os.environ.pop("NARRATOR_HOME", None)
            self.assertEqual(narrator.data_home(), PROJECT_ROOT / "data")

    def test_niche_finder_does_not_depend_on_narrator(self):
        """Project convention: the existing CLI must not import the new package."""
        text = (PROJECT_ROOT / "niche_finder.py").read_text(encoding="utf-8")
        self.assertNotIn("narrator", text)
        self.assertNotIn("narrate", text)


if __name__ == "__main__":
    unittest.main()
