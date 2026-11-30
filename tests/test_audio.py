"""Unit tests for ``narrator.audio`` on synthetic signals (tasks 1.2)."""

import unittest
import wave
from array import array

from helpers import NarratorTestCase, make_sample, tone_frames, wav_params

from narrator import audio


class AudioTests(NarratorTestCase):

    def test_read_write_round_trip_16_bit(self):
        samples = tone_frames(0.5, amplitude=0.4)
        path = self.work / "tone.wav"

        audio.write_wav(path, audio.samples_to_pcm(samples), 8000)
        data = audio.read_wav(path)

        self.assertEqual((data.sample_rate, data.channels, data.source_width), (8000, 1, 2))
        self.assertEqual(data.samples, samples)
        self.assertEqual(data.frames, 4000)
        self.assertAlmostEqual(data.duration_sec, 0.5)
        self.assertEqual(wav_params(path), (1, 2, 8000, 4000))

    def _write_wide(self, path, values, width):
        raw = b"".join(int(v).to_bytes(width, "little", signed=True) for v in values)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(width)
            wf.setframerate(8000)
            wf.writeframes(raw)

    def test_reads_24_and_32_bit_pcm_as_16_bit(self):
        expected = [0, 1000, -1000, 32767, -32768, 12345]
        for width in (3, 4):
            with self.subTest(bits=width * 8):
                path = self.work / f"wide{width}.wav"
                self._write_wide(path, [v << (8 * (width - 2)) for v in expected], width)

                data = audio.read_wav(path)

                self.assertEqual(list(data.samples), expected)
                self.assertEqual(data.source_width, width)

    def test_unreadable_files_raise_audio_error(self):
        path = self.work / "broken.wav"
        path.write_bytes(b"not a wav file at all")
        with self.assertRaises(audio.AudioError):
            audio.read_wav(path)
        with self.assertRaises(audio.AudioError):
            audio.read_wav(self.work / "missing.wav")
        eight_bit = self.work / "eight.wav"
        with wave.open(str(eight_bit), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(1)
            wf.setframerate(8000)
            wf.writeframes(b"\x80" * 100)
        with self.assertRaises(audio.AudioError):
            audio.read_wav(eight_bit)

    def test_to_mono_averages_channels(self):
        stereo = array("h", [100, 300, -200, -400, 32767, 32767, 0, -1])
        self.assertEqual(list(audio.to_mono(stereo, 2)), [200, -300, 32767, -1])
        mono = array("h", [1, 2, 3])
        result = audio.to_mono(mono, 1)
        self.assertEqual(result, mono)
        self.assertIsNot(result, mono)

    def test_stereo_file_round_trip(self):
        path = make_sample(self.work / "stereo.wav", seconds=1.0, channels=2)
        data = audio.read_wav(path)
        self.assertEqual((data.channels, data.frames), (2, 8000))
        self.assertEqual(len(audio.to_mono(data.samples, 2)), 8000)

    def test_peak_dbfs_of_known_sine(self):
        for amplitude, expected in ((1.0, 0.0), (0.5, -6.02), (0.1, -20.0), (0.01, -40.0)):
            with self.subTest(amplitude=amplitude):
                self.assertAlmostEqual(audio.peak_dbfs(tone_frames(0.1, amplitude)), expected,
                                       delta=0.1)
        self.assertEqual(audio.peak_dbfs(array("h", [0, 0, 0])), float("-inf"))
        self.assertEqual(audio.peak_dbfs(array("h")), float("-inf"))
        self.assertAlmostEqual(audio.peak_dbfs(array("h", [0, -32768])), 0.0)

    def test_clipped_fraction(self):
        self.assertEqual(audio.clipped_fraction(array("h", [0] * 100)), 0.0)
        samples = array("h", [100] * 96 + [32767, 32767, -32768, 32766])
        self.assertAlmostEqual(audio.clipped_fraction(samples), 0.03)
        self.assertEqual(audio.clipped_fraction(array("h")), 0.0)
        self.assertAlmostEqual(audio.clipped_fraction(tone_frames(1.0, 0.5, clipped_per_period=1)),
                               1 / 40)

    def test_silence(self):
        self.assertEqual(audio.silence(0.5, 8000), b"\x00" * 8000)
        self.assertEqual(audio.silence(0, 8000), b"")
        self.assertEqual(audio.silence_frames(0.15, 24000), 3600)
        self.assertEqual(audio.silence_frames(-1, 24000), 0)

    def test_concat_and_written_length(self):
        a = audio.samples_to_pcm(tone_frames(0.25))
        gap = audio.silence(0.5, 8000)
        b = audio.samples_to_pcm(tone_frames(0.125, 0.2))
        path = self.work / "joined.wav"

        audio.write_wav(path, audio.concat([a, gap, b]), 8000)

        self.assertEqual(wav_params(path), (1, 2, 8000, 2000 + 4000 + 1000))
        self.assertEqual(audio.read_frames(path), a + gap + b)
        info = audio.wav_info(path)
        self.assertEqual((info.frames, info.sample_rate, info.channels, info.sample_width),
                         (7000, 8000, 1, 2))

    def test_module_does_not_use_audioop(self):
        """audioop is removed in Python 3.13; the helpers must not import it."""
        import inspect
        source = inspect.getsource(audio)
        self.assertNotIn("import audioop", source)
        self.assertNotIn("audioop.", source)


if __name__ == "__main__":
    unittest.main()
