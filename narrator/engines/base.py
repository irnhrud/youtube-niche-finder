"""Engine interface shared by every synthesis backend."""

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .. import NarratorError


@dataclass(frozen=True)
class Audio:
    pcm: bytes          # 16-bit signed little-endian, mono
    sample_rate: int


class Engine(Protocol):
    name: str           # "chatterbox", "stub"
    max_chars: int      # upper bound for one synthesize() call

    def fingerprint(self) -> str:
        """Name + version + params; part of the block hash."""
        ...

    def synthesize(self, text: str, voice_sample: Path) -> Audio:
        ...

    # Optional: ``warm_up(self) -> None``. When an engine defines it, the pipeline
    # calls it once before the output folder is changed in any way (and only if
    # something has to be synthesized). It should do the expensive start-up work
    # (load the model) and raise EngineUnavailable when the engine cannot start.


class EngineUnavailable(NarratorError):
    """Missing dependencies; the message carries the install hint."""


class SynthesisError(Exception):
    """One block failed; the run continues."""
