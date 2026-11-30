"""Voice narration toolkit: voice profiles, script chunking, synthesis, assembly.

Everything outside ``narrator.engines.chatterbox`` uses the standard library only.
"""

import os
from pathlib import Path


class NarratorError(Exception):
    """A user-facing error: printed as one line to stderr, exit code 1."""


def data_home() -> Path:
    """Root folder for profiles and narration output.

    ``NARRATOR_HOME`` overrides the default ``data/`` next to ``narrate.py``.
    """
    override = os.environ.get("NARRATOR_HOME")
    if override:
        return Path(override)
    return Path(__file__).resolve().parent.parent / "data"


def voices_dir() -> Path:
    return data_home() / "voices"


def narration_dir() -> Path:
    return data_home() / "narration"
