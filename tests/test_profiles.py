"""Spec ``voice-profile``: every scenario of every requirement, through the CLI."""

import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from helpers import (NarratorTestCase, RATE, forbid_network, make_sample, sha256_file,
                     snapshot, tone_frames, tree, wav_duration, wav_params, wav_samples,
                     write_wav, PROJECT_ROOT)


class CreateProfileTests(NarratorTestCase):
    """Requirement: Створення іменованого профілю зі зразка."""

    def test_profile_from_wav_sample(self):
        """Scenario: Профіль із WAV-зразка"""
        src = self.sample(seconds=20.0)

        result = self.assert_ok(self.run_cli("profile", "add", "myvoice", "--sample", src,
                                             "--consent", "own"))

        stored = self.profile_sample("myvoice")
        channels, width, rate, frames = wav_params(stored)
        self.assertEqual((channels, width, rate), (1, 2, RATE))
        self.assertEqual(frames, 20 * RATE)
        meta = self.profile_meta("myvoice")
        self.assertEqual(meta["name"], "myvoice")
        self.assertRegex(meta["created_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
        self.assertAlmostEqual(meta["sample"]["duration_sec"], 20.0, places=3)
        self.assertEqual(meta["sample"]["sample_rate"], RATE)
        self.assertEqual(meta["sample"]["sha256"], sha256_file(stored))
        self.assertIn("myvoice", result.out)
        self.assertIn("20.0", result.out)

    def test_stereo_sample_is_mixed_down_to_mono(self):
        """Scenario: Стереозразок зводиться до моно"""
        src = self.sample(seconds=12.0, channels=2)
        self.assertEqual(wav_params(src)[0], 2)

        self.assert_ok(self.run_cli("profile", "add", "myvoice", "--sample", src,
                                    "--consent", "own"))

        channels, _, rate, frames = wav_params(self.profile_sample("myvoice"))
        self.assertEqual(channels, 1)
        self.assertEqual(frames / rate, wav_duration(src))
        # Mixdown is the average of the channels (amplitude 0.5 and 0.25 -> 0.375).
        peak = max(wav_samples(self.profile_sample("myvoice")))
        self.assertAlmostEqual(peak / 32767, 0.375, delta=0.01)

    def test_source_sample_file_is_left_untouched(self):
        """Scenario: Вихідний файл зразка не змінюється"""
        src = self.sample(seconds=12.0)
        before = (src.read_bytes(), src.stat().st_mtime_ns)

        self.assert_ok(self.run_cli("profile", "add", "myvoice", "--sample", src,
                                    "--consent", "own"))

        self.assertTrue(src.is_file())
        self.assertEqual((src.read_bytes(), src.stat().st_mtime_ns), before)
        # The profile does not depend on the source file any more.
        os.remove(src)
        self.assertIn("myvoice", self.assert_ok(self.run_cli("profile", "list")).out)
        script = self.write_script("One paragraph to narrate.\n")
        self.assert_ok(self.run_cli("speak", script, "--voice", "myvoice", "--engine", "stub"))

    def test_invalid_profile_name_is_rejected(self):
        """Scenario: Недопустиме ім'я профілю"""
        src = self.sample(seconds=12.0)

        result = self.assert_fails(self.run_cli("profile", "add", "My Voice!", "--sample", src,
                                                "--consent", "own"))

        self.assertIn("lowercase", result.err)
        self.assertIn("digits", result.err)
        self.assertIn("'-'", result.err)
        self.assertIn("'_'", result.err)
        self.assert_no_profile()

    def test_invalid_profile_names_boundaries(self):
        """Requirement text: 1-40 characters from a-z, 0-9, '-' and '_'."""
        src = self.sample(seconds=12.0)
        for bad in ("a" * 41, "Voice", "my voice", "голос", "a/b", "a.b"):
            with self.subTest(name=bad):
                self.assert_fails(self.run_cli("profile", "add", bad, "--sample", src,
                                               "--consent", "own"))
        self.assert_no_profile()
        for good in ("a", "a" * 40, "my-voice_2"):
            with self.subTest(name=good):
                self.assert_ok(self.run_cli("profile", "add", good, "--sample", src,
                                            "--consent", "own"))

    def test_existing_name_without_replace_is_rejected(self):
        """Scenario: Ім'я вже зайняте"""
        self.add_profile("myvoice", seconds=12.0)
        before = snapshot(self.voices)
        other = self.sample("other.wav", seconds=15.0, amplitude=0.3)

        result = self.assert_fails(self.run_cli("profile", "add", "myvoice", "--sample", other,
                                                "--consent", "own"))

        self.assertIn("already exists", result.err)
        self.assertIn("--replace", result.err)
        self.assertEqual(snapshot(self.voices), before)

    def test_replace_overwrites_sample_and_metadata(self):
        """Scenario: Заміна наявного профілю"""
        self.add_profile("myvoice", seconds=12.0)
        old_meta = self.profile_meta("myvoice")
        other = self.sample("other.wav", seconds=15.0, amplitude=0.3)

        self.assert_ok(self.run_cli("profile", "add", "myvoice", "--sample", other,
                                    "--consent", "own", "--replace"))

        meta = self.profile_meta("myvoice")
        self.assertAlmostEqual(meta["sample"]["duration_sec"], 15.0, places=3)
        self.assertNotEqual(meta["sample"]["sha256"], old_meta["sample"]["sha256"])
        self.assertEqual(meta["sample"]["sha256"], sha256_file(self.profile_sample("myvoice")))
        self.assertEqual(wav_duration(self.profile_sample("myvoice")), 15.0)
        self.assertEqual(sorted(p.name for p in self.voices.iterdir()), ["myvoice"])

    def test_replace_with_bad_sample_keeps_old_profile(self):
        """Requirement text: a rejected sample MUST NOT create or change a profile."""
        self.add_profile("myvoice", seconds=12.0)
        before = snapshot(self.voices)
        short = self.sample("short.wav", seconds=4.0)

        self.assert_fails(self.run_cli("profile", "add", "myvoice", "--sample", short,
                                       "--consent", "own", "--replace"))

        self.assertEqual(snapshot(self.voices), before)


class SampleQualityTests(NarratorTestCase):
    """Requirement: Перевірка якості зразка."""

    def add(self, src, name="myvoice"):
        return self.run_cli("profile", "add", name, "--sample", src, "--consent", "own")

    def test_too_short_sample(self):
        """Scenario: Надто короткий зразок"""
        result = self.assert_fails(self.add(self.sample(seconds=4.0)))

        self.assertIn("too short", result.err)
        self.assertIn("4.0", result.err)       # actual duration
        self.assertRegex(result.err, r"\b10\b")  # minimum duration
        self.assert_no_profile()

    def test_duration_boundary_ten_seconds(self):
        """Requirement text: shorter than 10 s is rejected, exactly 10 s is accepted."""
        self.assert_fails(self.add(self.sample("a.wav", seconds=9.9), "below"))
        self.assert_no_profile()
        self.assert_ok(self.add(self.sample("b.wav", seconds=10.0), "exact"))

    def test_too_quiet_sample(self):
        """Scenario: Надто тихий зразок"""
        quiet = self.sample(seconds=12.0, amplitude=0.01)      # peak = -40 dBFS

        result = self.assert_fails(self.add(quiet))

        self.assertIn("too quiet", result.err)
        self.assertIn("closer to the microphone", result.err)
        self.assert_no_profile()

    def test_quiet_boundary_minus_30_dbfs(self):
        """Requirement text: peak below -30 dBFS is rejected, above it is accepted."""
        # 10 ** (-30 / 20) = 0.0316
        self.assert_fails(self.add(self.sample("a.wav", seconds=12.0, amplitude=0.028), "below"))
        self.assert_no_profile()
        self.assert_ok(self.add(self.sample("b.wav", seconds=12.0, amplitude=0.036), "above"))

    def test_silent_sample_is_rejected_as_too_quiet(self):
        """Requirement text: digital silence is below -30 dBFS."""
        src = write_wav(self.work / "silence.wav", tone_frames(12.0, amplitude=0.0))
        result = self.assert_fails(self.add(src))
        self.assertIn("too quiet", result.err)
        self.assert_no_profile()

    def test_clipped_sample(self):
        """Scenario: Зразок із кліпінгом"""
        clipped = self.sample(seconds=12.0, clipped_per_period=1)   # 2.5 % at full scale

        result = self.assert_fails(self.add(clipped))

        self.assertRegex(result.err, r"overloaded|clipped")
        self.assertIn("lower the recording level", result.err)
        self.assert_no_profile()

    def test_clipping_boundary_half_percent(self):
        """Requirement text: more than 0.5 % of samples at full scale is rejected."""
        frames = 12 * RATE

        def with_clipped(count, filename):
            data = tone_frames(12.0, amplitude=0.5)
            for i in range(count):
                data[i * 7] = 32767 if i % 2 else -32768
            return write_wav(self.work / filename, data)

        self.assert_ok(self.add(with_clipped(int(frames * 0.004), "ok.wav"), "under"))
        self.assert_fails(self.add(with_clipped(int(frames * 0.006), "bad.wav"), "over"))
        self.assert_no_profile("over")

    def test_missing_sample_file(self):
        """Scenario: Файл зразка відсутній"""
        missing = self.work / "no-such-recording.wav"

        result = self.assert_fails(self.add(missing))

        self.assertIn(str(missing), result.err)
        self.assert_no_profile()

    def test_unsupported_extension(self):
        """Scenario: Непідтримуваний або пошкоджений файл (розширення .txt)"""
        src = self.work / "voice.txt"
        src.write_text("this is not audio", encoding="utf-8")

        result = self.assert_fails(self.add(src))

        self.assertIn("unsupported", result.err)
        for fmt in ("wav", "m4a", "mp3"):
            self.assertIn(fmt, result.err)
        self.assert_no_profile()

    def test_damaged_wav_file(self):
        """Scenario: Непідтримуваний або пошкоджений файл (.wav, що не розбирається)"""
        for label, payload in (("garbage", b"this is definitely not a RIFF file" * 10),
                               ("empty", b""),
                               ("truncated header", b"RIFF\x24\x00\x00\x00WAVEfmt ")):
            with self.subTest(case=label):
                src = self.work / "broken.wav"
                src.write_bytes(payload)

                result = self.assert_fails(self.add(src))

                self.assertRegex(result.err, r"damaged|not in a supported format")
                for fmt in ("wav", "m4a", "mp3"):
                    self.assertIn(fmt, result.err)
                self.assert_no_profile()

    def test_long_sample_warns_but_creates_profile(self):
        """Scenario: Попередження про довгий зразок"""
        result = self.assert_ok(self.add(self.sample(seconds=65.0)))

        self.assertTrue(self.profile_sample("myvoice").is_file())
        text = result.out + result.err
        self.assertIn("warning", text)
        self.assertIn("only part", text)
        self.assertRegex(text, r"15\s*[-–]\s*30")

    def test_normal_sample_has_no_warning(self):
        """Requirement text: the long-sample warning appears only above 60 s."""
        result = self.assert_ok(self.add(self.sample(seconds=20.0)))
        self.assertNotIn("warning", result.out + result.err)


def _fake_ffmpeg(seconds=12.0, amplitude=0.5, returncode=0):
    """A stand-in for ``subprocess.run(ffmpeg ...)`` that writes a WAV to the output path."""
    calls = []

    def run(cmd, *args, **kwargs):
        calls.append(list(cmd))
        if returncode == 0:
            make_sample(cmd[-1], seconds=seconds, amplitude=amplitude)
        return subprocess.CompletedProcess(cmd, returncode, stdout=b"", stderr=b"bad data")

    run.calls = calls
    return run


class CompressedSampleTests(NarratorTestCase):
    """Requirement: Зразки у стиснених форматах потребують ffmpeg."""

    def compressed(self, filename):
        path = self.work / filename
        path.write_bytes(b"\x00\x00\x00\x20ftypM4A fake compressed payload")
        return path

    def add(self, src, name="myvoice"):
        return self.run_cli("profile", "add", name, "--sample", src, "--consent", "own")

    def test_m4a_sample_with_fake_ffmpeg(self):
        """Scenario: M4A-зразок за наявності ffmpeg (ffmpeg підмінено фейком)"""
        src = self.compressed("memo.m4a")
        before = src.read_bytes()
        fake = _fake_ffmpeg(seconds=12.0)

        with mock.patch("shutil.which", return_value="/fake/bin/ffmpeg"), \
                mock.patch("subprocess.run", fake):
            result = self.add(src)

        self.assert_ok(result)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn(str(src), fake.calls[0])
        channels, width, _, _ = wav_params(self.profile_sample("myvoice"))
        self.assertEqual((channels, width), (1, 2))
        self.assertAlmostEqual(self.profile_meta("myvoice")["sample"]["duration_sec"], 12.0, places=3)
        self.assertEqual(src.read_bytes(), before)
        # The decoded intermediate file is not left in the project or next to the sample.
        self.assertFalse(str(Path(fake.calls[0][-1]).resolve()).startswith(str(PROJECT_ROOT)))
        self.assertFalse(Path(fake.calls[0][-1]).exists())
        self.assertEqual(sorted(p.name for p in self.work.iterdir()), ["memo.m4a"])

    def test_m4a_sample_goes_through_the_same_quality_checks(self):
        """Scenario: M4A-зразок за наявності ffmpeg (ті самі перевірки якості)"""
        cases = (("short", _fake_ffmpeg(seconds=4.0), "too short"),
                 ("quiet", _fake_ffmpeg(seconds=12.0, amplitude=0.01), "too quiet"))
        for label, fake, expected in cases:
            with self.subTest(case=label):
                with mock.patch("shutil.which", return_value="/fake/bin/ffmpeg"), \
                        mock.patch("subprocess.run", fake):
                    result = self.add(self.compressed("memo.m4a"))
                self.assert_fails(result)
                self.assertIn(expected, result.err)
                self.assert_no_profile()

    def test_compressed_sample_that_ffmpeg_cannot_decode(self):
        """Scenario: Непідтримуваний або пошкоджений файл (стиснений файл, який ffmpeg не декодує)"""
        with mock.patch("shutil.which", return_value="/fake/bin/ffmpeg"), \
                mock.patch("subprocess.run", _fake_ffmpeg(returncode=1)):
            result = self.add(self.compressed("memo.mp3"))
        self.assert_fails(result)
        self.assertRegex(result.err, r"damaged|not in a supported format")
        self.assert_no_profile()

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
    def test_m4a_sample_with_real_ffmpeg(self):
        """Scenario: M4A-зразок за наявності ffmpeg (справжній ffmpeg)"""
        wav = self.sample("source.wav", seconds=12.0, rate=44100)
        src = self.work / "memo.m4a"
        proc = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(wav),
                               "-c:a", "aac", str(src)], capture_output=True)
        if proc.returncode != 0 or not src.is_file():
            self.skipTest("this ffmpeg build cannot encode AAC/m4a")

        self.assert_ok(self.add(src))

        channels, width, rate, frames = wav_params(self.profile_sample("myvoice"))
        self.assertEqual((channels, width), (1, 2))
        self.assertAlmostEqual(frames / rate, 12.0, delta=0.2)
        meta = self.profile_meta("myvoice")
        self.assertEqual(meta["sample"]["sha256"], sha256_file(self.profile_sample("myvoice")))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
    def test_short_m4a_with_real_ffmpeg_is_rejected(self):
        """Scenario: M4A-зразок за наявності ffmpeg (справжній ffmpeg, перевірка тривалості)"""
        wav = self.sample("source.wav", seconds=4.0, rate=44100)
        src = self.work / "memo.m4a"
        proc = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(wav),
                               "-c:a", "aac", str(src)], capture_output=True)
        if proc.returncode != 0 or not src.is_file():
            self.skipTest("this ffmpeg build cannot encode AAC/m4a")

        result = self.assert_fails(self.add(src))

        self.assertIn("too short", result.err)
        self.assert_no_profile()

    def test_mp3_sample_without_ffmpeg(self):
        """Scenario: MP3-зразок без ffmpeg"""
        src = self.compressed("memo.mp3")

        def no_run(*args, **kwargs):
            raise AssertionError("nothing may be executed when ffmpeg is missing")

        with mock.patch("shutil.which", return_value=None), mock.patch("subprocess.run", no_run):
            result = self.add(src)

        self.assert_fails(result)
        self.assertIn("ffmpeg", result.err)
        self.assertRegex(result.err, r"mp3")
        self.assertRegex(result.err, r"m4a")
        self.assertRegex(result.err, r"(brew|apt(-get)?) install ffmpeg")
        self.assertRegex(result.err, r"WAV|\.wav")
        self.assert_no_profile()

    def test_wav_sample_without_ffmpeg(self):
        """Scenario: WAV-зразок без ffmpeg"""
        src = self.sample(seconds=12.0)

        def no_run(*args, **kwargs):
            raise AssertionError("WAV samples must not need any external program")

        with mock.patch("shutil.which", return_value=None), mock.patch("subprocess.run", no_run), \
                mock.patch("subprocess.Popen", no_run):
            result = self.add(src)

        self.assert_ok(result)
        self.assertTrue(self.profile_sample("myvoice").is_file())


class ConsentTests(NarratorTestCase):
    """Requirement: Підтвердження згоди на використання голосу."""

    def test_own_voice_confirmed_by_flag(self):
        """Scenario: Власний голос, підтверджений прапорцем"""
        src = self.sample(seconds=12.0)

        self.assert_ok(self.run_cli("profile", "add", "myvoice", "--sample", src,
                                    "--consent", "own"))

        consent = self.profile_meta("myvoice")["consent"]
        self.assertEqual(consent["type"], "own")
        self.assertRegex(consent["confirmed_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
        self.assertIn("own voice", consent["statement"])
        self.assertIn("consent", consent["statement"])
        self.assertEqual(self.prompts, [], "no interactive prompt with --consent")

    def test_other_persons_voice_with_permission(self):
        """Scenario: Голос іншої людини за згодою"""
        src = self.sample(seconds=12.0)

        self.assert_ok(self.run_cli("profile", "add", "guest", "--sample", src,
                                    "--consent", "permission", "--voice-owner", "Jane Doe"))

        consent = self.profile_meta("guest")["consent"]
        self.assertEqual(consent["type"], "permission")
        self.assertEqual(consent["voice_owner"], "Jane Doe")
        self.assertTrue(consent["confirmed_at"])
        self.assertTrue(consent["statement"])

    def test_permission_without_owner_name(self):
        """Scenario: Згода іншої людини без імені власника"""
        src = self.sample(seconds=12.0)
        for extra in ((), ("--voice-owner", ""), ("--voice-owner", "   ")):
            with self.subTest(extra=extra):
                result = self.assert_fails(self.run_cli(
                    "profile", "add", "guest", "--sample", src, "--consent", "permission", *extra))
                self.assertIn("--voice-owner", result.err)
                self.assert_no_profile()

    def test_no_consent_in_non_interactive_run(self):
        """Scenario: Без підтвердження в неінтерактивному запуску"""
        src = self.sample(seconds=12.0)

        result = self.assert_fails(self.run_cli("profile", "add", "myvoice", "--sample", src,
                                                tty=False))

        self.assertIn("consent", result.err)
        self.assertIn("--consent own", result.err)
        self.assertEqual(self.prompts, [])
        self.assert_no_profile()

    def test_interactive_prompt_accepted(self):
        """Scenario: Інтерактивний запит прийнято"""
        src = self.sample(seconds=12.0)

        result = self.run_cli("profile", "add", "myvoice", "--sample", src,
                              tty=True, answers=["own"])

        self.assert_ok(result)
        self.assertEqual(len(self.prompts), 1)
        consent = self.profile_meta("myvoice")["consent"]
        self.assertEqual(consent["type"], "own")
        self.assertTrue(consent["confirmed_at"])
        self.assertTrue(consent["statement"])
        # The statement the user agreed to was shown before the answer.
        self.assertIn(consent["statement"], result.out)

    def test_interactive_prompt_declined(self):
        """Scenario: Інтерактивний запит відхилено"""
        src = self.sample(seconds=12.0)
        for label, answers in (("empty line", [""]), ("no", ["no"]), ("n", ["n"]),
                               ("end of input", []), ("yes is not a consent type", ["yes"])):
            with self.subTest(answer=label):
                result = self.run_cli("profile", "add", "myvoice", "--sample", src,
                                      tty=True, answers=answers)
                self.assert_fails(result)
                self.assertEqual(len(self.prompts), 1)
                self.assertEqual(tree(self.home), [], "the sample must not be copied anywhere")

    def test_interactive_permission_asks_for_owner(self):
        """Requirement text: 'permission' given at the prompt still needs the owner's name."""
        src = self.sample(seconds=12.0)

        self.assert_fails(self.run_cli("profile", "add", "guest", "--sample", src,
                                       tty=True, answers=["permission", ""]))
        self.assertEqual(tree(self.home), [])

        self.assert_ok(self.run_cli("profile", "add", "guest", "--sample", src,
                                    tty=True, answers=["permission", "Jane Doe"]))
        consent = self.profile_meta("guest")["consent"]
        self.assertEqual((consent["type"], consent["voice_owner"]), ("permission", "Jane Doe"))


class OwnVoicesOnlyTests(NarratorTestCase):
    """Requirement: Лише власні голоси та голоси за згодою."""

    def test_fresh_install_has_no_voices(self):
        """Scenario: Свіже встановлення не має голосів"""
        result = self.assert_ok(self.run_cli("profile", "list"))

        self.assertIn("No voice profiles", result.out)
        self.assertIn("profile add", result.out)
        self.assertIn("--sample", result.out)
        # The code base ships no ready-made voices or profiles.
        shipped = [p for p in (PROJECT_ROOT / "narrator").rglob("*")
                   if p.suffix.lower() in (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".pt",
                                           ".safetensors", ".npy")
                   or p.name == "profile.json"]
        self.assertEqual(shipped, [])

    def test_url_instead_of_sample_file(self):
        """Scenario: URL замість файлу зразка"""
        for url in ("http://example.com/voice.wav", "https://example.com/celebrity.mp3",
                    "HTTPS://EXAMPLE.COM/V.WAV"):
            with self.subTest(url=url):
                def no_run(*args, **kwargs):
                    raise AssertionError("nothing may be executed for a URL sample")

                with forbid_network(), mock.patch("subprocess.run", no_run), \
                        mock.patch("urllib.request.urlopen", no_run):
                    result = self.run_cli("profile", "add", "myvoice", "--sample", url,
                                          "--consent", "own")

                self.assert_fails(result)
                self.assertIn("local", result.err)
                self.assertRegex(result.err, r"own voice")
                self.assertIn("consent", result.err)
                self.assertEqual(tree(self.home), [])

    def test_help_states_the_purpose(self):
        """Scenario: Довідка називає призначення"""
        result = self.assert_ok(self.run_cli("profile", "add", "--help"))

        text = " ".join(result.out.split())
        self.assertIn("only for your own voice", text)
        self.assertIn("explicit consent", text)
        self.assertIn("owner", text)

    def test_sample_option_has_no_remote_source(self):
        """Requirement text: a sample is only a local file, never a URL or a person's name."""
        result = self.assert_fails(self.run_cli("profile", "add", "myvoice", "--sample",
                                                "Morgan Freeman", "--consent", "own"))
        self.assertIn("not found", result.err)
        self.assert_no_profile()


class ListAndRemoveTests(NarratorTestCase):
    """Requirement: Перелік і видалення профілів."""

    def setUp(self):
        super().setUp()
        self.add_profile("myvoice", seconds=12.0)
        guest = self.sample("guest-src.wav", seconds=15.0)
        self.assert_ok(self.run_cli("profile", "add", "guest", "--sample", guest,
                                    "--consent", "permission", "--voice-owner", "Jane Doe"))

    def test_list_profiles(self):
        """Scenario: Перелік профілів"""
        result = self.assert_ok(self.run_cli("profile", "list"))

        lines = {line.split()[0]: line for line in result.out.splitlines() if line.strip()}
        self.assertIn("myvoice", lines)
        self.assertIn("guest", lines)
        self.assertIn("12.0", lines["myvoice"])
        self.assertIn("own", lines["myvoice"])
        self.assertIn(self.profile_meta("myvoice")["created_at"][:10], lines["myvoice"])
        self.assertIn("15.0", lines["guest"])
        self.assertIn("permission", lines["guest"])
        self.assertIn(self.profile_meta("guest")["created_at"][:10], lines["guest"])

    def test_remove_profile(self):
        """Scenario: Видалення профілю"""
        self.assertTrue(self.profile_sample("guest").is_file())

        self.assert_ok(self.run_cli("profile", "remove", "guest"))

        self.assertFalse((self.voices / "guest").exists())
        self.assertEqual([p for p in tree(self.home) if "guest" in p], [])
        listing = self.assert_ok(self.run_cli("profile", "list")).out
        self.assertNotIn("guest", listing)
        self.assertIn("myvoice", listing)
        self.assertTrue(self.profile_sample("myvoice").is_file())

    def test_remove_missing_profile(self):
        """Scenario: Видалення неіснуючого профілю"""
        before = snapshot(self.voices)

        result = self.assert_fails(self.run_cli("profile", "remove", "nosuch"))

        self.assertIn("no voice profile 'nosuch'", result.err)
        self.assertIn("myvoice", result.err)
        self.assertIn("guest", result.err)
        self.assertEqual(snapshot(self.voices), before)


if __name__ == "__main__":
    unittest.main()
