"""manifest.json: schema, block hash, atomic save."""

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from . import NarratorError

SCHEMA_VERSION = 1
MANIFEST_FILE = "manifest.json"
BLOCK_FILE_RE = re.compile(r"block-\d{3,}\.wav")

STATUS_OK = "ok"
STATUS_PENDING = "pending"
STATUS_FAILED = "failed"


class ManifestError(NarratorError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def block_filename(index: int) -> str:
    return f"block-{index:03d}.wav"


def block_hash(text: str, sample_sha256: str, engine_fingerprint: str) -> str:
    """Changes when the text, the voice sample or the engine (with params) change.

    The block number and section are deliberately not part of the hash, so a
    shifted block keeps its audio.
    """
    payload = f"{text}\n{sample_sha256}\n{engine_fingerprint}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def load(out_dir) -> object:
    """Manifest dict, or None when the folder has no manifest yet."""
    path = Path(out_dir) / MANIFEST_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ManifestError(f"{path}: manifest is unreadable ({exc}); move it away or use "
                            "another --out folder to start over") from None
    if not isinstance(data, dict) or not isinstance(data.get("blocks"), list):
        raise ManifestError(f"{path}: manifest is unreadable (unexpected structure); move it "
                            "away or use another --out folder to start over")
    return data


def save(out_dir, data: dict) -> None:
    """Write to a temporary file, then replace: readers never see a half-written manifest."""
    out_dir = Path(out_dir)
    data["updated_at"] = utc_now()
    tmp = out_dir / (MANIFEST_FILE + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, out_dir / MANIFEST_FILE)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise ManifestError(f"cannot write {out_dir / MANIFEST_FILE}: {exc.strerror or exc}; "
                            "the run was stopped (check free disk space and permissions)") from None
