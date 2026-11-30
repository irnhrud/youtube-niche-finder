"""WAV helpers on the standard library (no ``audioop``: removed in Python 3.13).

Internal representation: ``array('h')`` of 16-bit signed samples in native byte
order. Files are always written as 16-bit little-endian PCM.
"""

import math
import shutil
import subprocess
import sys
import tempfile
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

from . import NarratorError

FULL_SCALE = 32768
MAX_SAMPLE = 32767
MIN_SAMPLE = -32768
SUPPORTED_WIDTHS = (2, 3, 4)  # bytes per sample: 16/24/32-bit integer PCM


class AudioError(NarratorError):
    """The audio file cannot be read or has an unsupported format."""


class FfmpegMissing(AudioError):
    """A compressed sample was given but ffmpeg is not installed."""


@dataclass
class WavData:
    samples: array          # interleaved 16-bit samples, native byte order
    sample_rate: int
    channels: int
    source_width: int       # bytes per sample in the source file

    @property
    def frames(self) -> int:
        return len(self.samples) // self.channels

    @property
    def duration_sec(self) -> float:
        return self.frames / self.sample_rate


@dataclass(frozen=True)
class WavInfo:
    frames: int
    sample_rate: int
    channels: int
    sample_width: int

    @property
    def duration_sec(self) -> float:
        return self.frames / self.sample_rate


def _wave_error_message(path, exc) -> str:
    text = str(exc)
    if "unknown format: 3" in text:
        return (f"{path}: floating-point WAV is not supported; "
                "re-save the file as 16-bit PCM WAV")
    return f"{path}: not a readable WAV file ({text or type(exc).__name__})"


def _to_16bit(raw: bytes, width: int) -> array:
    """Convert little-endian integer PCM of the given width to 16-bit samples."""
    if width == 2:
        data = raw
    else:
        # Keep the two most significant bytes of every sample.
        count = len(raw) // width
        buf = bytearray(count * 2)
        buf[0::2] = raw[width - 2::width]
        buf[1::2] = raw[width - 1::width]
        data = bytes(buf)
    samples = array("h")
    samples.frombytes(data)
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def read_wav(path) -> WavData:
    """Read an integer PCM WAV (16/24/32-bit) as 16-bit samples."""
    path = Path(path)
    try:
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            width = wf.getsampwidth()
            rate = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
    except (wave.Error, EOFError) as exc:
        raise AudioError(_wave_error_message(path, exc)) from None
    except OSError as exc:
        raise AudioError(f"{path}: cannot read file ({exc.strerror or exc})") from None
    if width not in SUPPORTED_WIDTHS:
        raise AudioError(f"{path}: {width * 8}-bit WAV is not supported; "
                         "re-save the file as 16-bit PCM WAV")
    if channels < 1 or rate < 1:
        raise AudioError(f"{path}: not a readable WAV file (bad header)")
    raw = raw[:len(raw) - len(raw) % (width * channels)]
    return WavData(_to_16bit(raw, width), rate, channels, width)


def wav_info(path) -> WavInfo:
    """Read only the WAV header."""
    path = Path(path)
    try:
        with wave.open(str(path), "rb") as wf:
            return WavInfo(wf.getnframes(), wf.getframerate(),
                           wf.getnchannels(), wf.getsampwidth())
    except (wave.Error, EOFError) as exc:
        raise AudioError(_wave_error_message(path, exc)) from None
    except OSError as exc:
        raise AudioError(f"{path}: cannot read file ({exc.strerror or exc})") from None


def read_frames(path) -> bytes:
    """Raw frame bytes of a WAV file, as stored (no conversion)."""
    try:
        with wave.open(str(path), "rb") as wf:
            return wf.readframes(wf.getnframes())
    except (wave.Error, EOFError) as exc:
        raise AudioError(_wave_error_message(path, exc)) from None
    except OSError as exc:
        raise AudioError(f"{path}: cannot read file ({exc.strerror or exc})") from None


def to_mono(samples: array, channels: int) -> array:
    """Average interleaved channels into one."""
    if channels == 1:
        return array("h", samples)
    frames = len(samples) // channels
    lanes = [samples[c:frames * channels:channels] for c in range(channels)]
    return array("h", (sum(frame) // channels for frame in zip(*lanes)))


def peak_dbfs(samples: array) -> float:
    """Peak level relative to full scale; ``-inf`` for digital silence."""
    if not samples:
        return float("-inf")
    peak = max(max(samples), -min(samples))
    if peak <= 0:
        return float("-inf")
    return 20.0 * math.log10(peak / FULL_SCALE)


def clipped_fraction(samples: array) -> float:
    """Share of samples sitting at the maximum amplitude."""
    if not samples:
        return 0.0
    return (samples.count(MAX_SAMPLE) + samples.count(MIN_SAMPLE)) / len(samples)


def samples_to_pcm(samples: array) -> bytes:
    """16-bit little-endian bytes for an ``array('h')``."""
    if sys.byteorder == "big":
        samples = array("h", samples)
        samples.byteswap()
    return samples.tobytes()


def silence_frames(seconds: float, sample_rate: int) -> int:
    return max(0, int(round(seconds * sample_rate)))


def silence(seconds: float, sample_rate: int) -> bytes:
    """Mono 16-bit silence of the given length."""
    return b"\x00\x00" * silence_frames(seconds, sample_rate)


def write_wav(path, pcm: bytes, sample_rate: int, channels: int = 1) -> None:
    """Write 16-bit little-endian PCM as a WAV file."""
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)


def concat(parts) -> bytes:
    """Join PCM byte strings of the same format."""
    return b"".join(parts)


def decode_with_ffmpeg(path) -> WavData:
    """Decode a compressed sample (m4a/mp3) through the system ffmpeg.

    The intermediate WAV lives in the system temp folder, never in the project.
    """
    path = Path(path)
    exe = shutil.which("ffmpeg")
    if not exe:
        raise FfmpegMissing(
            f"{path.name}: m4a/mp3 samples need ffmpeg, which is not installed. "
            "Install it (macOS: brew install ffmpeg; Debian/Ubuntu: sudo apt install ffmpeg) "
            "or export the recording as WAV and pass the .wav file instead.")
    with tempfile.TemporaryDirectory(prefix="narrator-") as tmp:
        out = Path(tmp) / "decoded.wav"
        cmd = [exe, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
               "-i", str(path), "-vn", "-c:a", "pcm_s16le", str(out)]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except OSError as exc:
            raise AudioError(f"{path}: could not run ffmpeg ({exc})") from None
        if proc.returncode != 0 or not out.exists():
            detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
            reason = detail[-1] if detail else f"ffmpeg exit code {proc.returncode}"
            raise AudioError(f"{path}: ffmpeg could not decode the file ({reason})")
        return read_wav(out)
