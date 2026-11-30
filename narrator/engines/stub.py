"""Deterministic test-tone engine: no model, no network, no third-party packages.

Lets the whole pipeline be checked before the real model is installed.
"""

import math
from array import array
from pathlib import Path

from ..audio import samples_to_pcm
from .base import Audio

SAMPLE_RATE = 24000
TONE_HZ = 220
SECONDS_PER_CHAR = 0.06
MIN_SECONDS = 0.3
AMPLITUDE = 0.3
MAX_CHARS = 300


class StubEngine:
    name = "stub"
    max_chars = MAX_CHARS

    def fingerprint(self) -> str:
        return f"stub/1/sine{TONE_HZ}hz/{SAMPLE_RATE}hz"

    def synthesize(self, text: str, voice_sample: Path) -> Audio:
        seconds = max(MIN_SECONDS, SECONDS_PER_CHAR * len(text))
        frames = int(round(seconds * SAMPLE_RATE))
        step = 2.0 * math.pi * TONE_HZ / SAMPLE_RATE
        scale = AMPLITUDE * 32767
        samples = array("h", (int(round(scale * math.sin(step * i))) for i in range(frames)))
        return Audio(pcm=samples_to_pcm(samples), sample_rate=SAMPLE_RATE)


def create() -> StubEngine:
    return StubEngine()
