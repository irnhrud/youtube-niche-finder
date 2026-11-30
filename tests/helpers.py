"""Shared fixtures for the narrator tests (standard library only).

Every test works inside a ``tempfile.TemporaryDirectory`` in the system temp
folder; ``NARRATOR_HOME`` points there, so nothing is written into the project.
No test loads a model or opens a network connection.
"""

import contextlib
import hashlib
import io
import json
import math
import os
import sys
import tempfile
import unittest
import wave
from array import array
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

sys.dont_write_bytecode = True

from narrator import cli, engines  # noqa: E402
from narrator.engines import Audio, EngineUnavailable, SynthesisError  # noqa: E402

RATE = 8000          # sample rate of generated voice samples (small = fast tests)
TONE_PERIOD = 40     # frames per period: 200 Hz at 8 kHz; the peak sample is exact


class CliResult:
    def __init__(self, code, out, err):
        self.code = code
        self.out = out
        self.err = err

    def __repr__(self):
        return f"CliResult(code={self.code!r}, out={self.out!r}, err={self.err!r})"


class _FakeStdin:
    def __init__(self, tty):
        self._tty = tty

    def isatty(self):
        return self._tty

    def readline(self):
        return ""

    def read(self, *args):
        return ""


def tone_frames(seconds, amplitude=0.5, rate=RATE, clipped_per_period=0):
    """Mono 16-bit samples of a sine tone; peak sample == round(amplitude * 32767).

    ``clipped_per_period`` samples of every 40-sample period are forced to full scale.
    """
    period = [int(round(amplitude * 32767 * math.sin(2 * math.pi * i / TONE_PERIOD)))
              for i in range(TONE_PERIOD)]
    for i in range(clipped_per_period):
        period[i] = 32767
    frames = int(round(seconds * rate))
    reps, rest = divmod(frames, TONE_PERIOD)
    return array("h", period * reps + period[:rest])


def write_wav(path, samples, rate=RATE, channels=1):
    """Write an array('h') of interleaved samples as 16-bit PCM WAV."""
    data = array("h", samples)
    if sys.byteorder == "big":
        data.byteswap()
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(data.tobytes())
    return Path(path)


def make_sample(path, seconds=20.0, amplitude=0.5, rate=RATE, channels=1, clipped_per_period=0):
    """A synthetic 'voice sample' WAV. Stereo: the same tone at two different levels."""
    mono = tone_frames(seconds, amplitude, rate, clipped_per_period)
    if channels == 1:
        return write_wav(path, mono, rate, 1)
    quieter = tone_frames(seconds, amplitude / 2, rate)
    inter = array("h", [0]) * (len(mono) * channels)
    inter[0::channels] = mono
    for c in range(1, channels):
        inter[c::channels] = quieter
    return write_wav(path, inter, rate, channels)


def wav_params(path):
    """(channels, sample_width, rate, frames) of a WAV file."""
    with wave.open(str(path), "rb") as wf:
        return wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()


def wav_samples(path):
    with wave.open(str(path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    data = array("h")
    data.frombytes(raw)
    if sys.byteorder == "big":
        data.byteswap()
    return data


def wav_duration(path):
    _, _, rate, frames = wav_params(path)
    return frames / rate


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def tree(root):
    """Sorted relative paths of everything under root (empty when it does not exist)."""
    root = Path(root)
    if not root.exists():
        return []
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def snapshot(root):
    """relative path -> (bytes, mtime_ns) for every file under root."""
    root = Path(root)
    return {str(p.relative_to(root)): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in sorted(root.rglob("*")) if p.is_file()}


def block_files(out_dir):
    return sorted(p.name for p in Path(out_dir).glob("block-*.wav"))


def script_text(paragraphs, heading="Intro"):
    """A markdown script: one heading followed by the given paragraphs."""
    return f"# {heading}\n\n" + "\n\n".join(paragraphs) + "\n"


def numbered_paragraphs(count, prefix="Paragraph"):
    return [f"{prefix} number {i} talks about moon {i}." for i in range(1, count + 1)]


class FakeEngine:
    """Registry engine for tests: records every synthesized text, can fail or be interrupted.

    ``fail_texts``: block texts that raise SynthesisError. ``interrupt_at_call``: 1-based
    call number that raises KeyboardInterrupt. ``extra_frames`` lengthens every later take.
    ``unavailable``: message that makes ``warm_up`` raise EngineUnavailable (the model
    cannot be loaded). The signal depends on the text, so audio can be matched to its block.
    """

    name = "fake"
    max_chars = 300
    sample_rate = 8000

    def __init__(self, name="fake"):
        self.name = name
        self.calls = []            # texts, in call order
        self.fail_texts = set()
        self.interrupt_at_call = None
        self.extra_frames = 0
        self.version = "1"
        self.unavailable = None
        self.warm_ups = 0

    def fingerprint(self):
        return f"{self.name}/{self.version}"

    def warm_up(self):
        self.warm_ups += 1
        if self.unavailable:
            raise EngineUnavailable(self.unavailable)

    def synthesize(self, text, voice_sample):
        self.calls.append(text)
        if self.interrupt_at_call is not None and len(self.calls) == self.interrupt_at_call:
            raise KeyboardInterrupt
        if text in self.fail_texts:
            raise SynthesisError(f"fake engine exploded on: {text[:20]}")
        frames = 400 + 20 * len(text) + self.extra_frames
        level = 1000 + (sum(text.encode("utf-8")) % 5000)
        samples = array("h", [level, -level] * (frames // 2) + [0] * (frames % 2))
        if sys.byteorder == "big":
            samples.byteswap()
        return Audio(pcm=samples.tobytes(), sample_rate=self.sample_rate)


class NarratorTestCase(unittest.TestCase):
    """Base class: isolated NARRATOR_HOME, in-process CLI runner, fixtures."""

    maxDiff = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="narrator-tests-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.assertNotIn(str(PROJECT_ROOT) + os.sep, str(self.tmp) + os.sep)
        self.home = self.tmp / "home"
        self.work = self.tmp / "work"
        self.work.mkdir()
        env = mock.patch.dict(os.environ, {"NARRATOR_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    # -- CLI ----------------------------------------------------------------

    def run_cli(self, *argv, tty=False, answers=None):
        """Run ``narrate.py`` in-process. Returns CliResult(code, stdout, stderr).

        ``tty``: whether stdin pretends to be a terminal. ``answers``: replies to
        interactive prompts (EOF when exhausted). Prompts in a non-tty run fail the test.
        """
        out, err = io.StringIO(), io.StringIO()
        replies = list(answers or [])
        asked = []

        def fake_input(prompt=""):
            asked.append(prompt)
            if not tty:
                raise AssertionError("input() was called although stdin is not a terminal")
            if not replies:
                raise EOFError
            return replies.pop(0)

        with mock.patch.object(sys, "stdin", _FakeStdin(tty)), \
                mock.patch("builtins.input", fake_input), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main([str(a) for a in argv])
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
        self.prompts = asked
        return CliResult(code, out.getvalue(), err.getvalue())

    def assert_ok(self, result):
        self.assertEqual(result.code, 0, result)
        self.assertNotIn("Traceback", result.err)
        return result

    def assert_fails(self, result):
        self.assertNotEqual(result.code, 0, result)
        self.assertIsNotNone(result.code)
        self.assertNotIn("Traceback", result.err)
        self.assertTrue(result.err.strip(), "an error must be explained on stderr")
        return result

    # -- profiles -----------------------------------------------------------

    @property
    def voices(self):
        return self.home / "voices"

    def profile_meta(self, name):
        return json.loads((self.voices / name / "profile.json").read_text(encoding="utf-8"))

    def profile_sample(self, name):
        return self.voices / name / "sample.wav"

    def sample(self, filename="sample.wav", **kwargs):
        return make_sample(self.work / filename, **kwargs)

    def add_profile(self, name="myvoice", seconds=12.0, amplitude=0.5):
        src = self.sample(f"{name}-src.wav", seconds=seconds, amplitude=amplitude)
        self.assert_ok(self.run_cli("profile", "add", name, "--sample", src, "--consent", "own"))
        return src

    def assert_no_profile(self, name=None):
        if name is None:
            self.assertEqual(tree(self.voices), [], "no profile data may be written")
        else:
            self.assertFalse((self.voices / name).exists(), f"profile {name} must not exist")

    # -- scripts and narration ------------------------------------------------

    def write_script(self, text, filename="story.md"):
        path = self.work / filename
        path.write_text(text, encoding="utf-8")
        return path

    def manifest(self, out_dir):
        return json.loads((Path(out_dir) / "manifest.json").read_text(encoding="utf-8"))

    def statuses(self, out_dir):
        return [b["status"] for b in self.manifest(out_dir)["blocks"]]

    def register_engine(self, name="fake"):
        engine = FakeEngine(name)
        engines.register(name, lambda: engine, max_chars=engine.max_chars)
        self.addCleanup(engines.unregister, name)
        return engine

    def speak(self, script, *extra, voice="myvoice", engine="fake", out=None):
        args = ["speak", script, "--voice", voice, "--engine", engine]
        if out is not None:
            args += ["--out", out]
        return self.run_cli(*args, *extra)


def forbid_network():
    """Patch socket creation so that any network use raises immediately."""
    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted")
    return mock.patch.multiple("socket", socket=refuse, create_connection=refuse,
                               getaddrinfo=refuse)
