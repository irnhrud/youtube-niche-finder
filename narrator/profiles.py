"""Voice profiles: a checked copy of the user's sample plus consent metadata."""

import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import NarratorError, voices_dir
from . import audio

# Sample quality thresholds (design section 5); tune after the manual check on the Mac.
MIN_SAMPLE_SEC = 10.0
MIN_PEAK_DBFS = -30.0
MAX_CLIPPED_FRACTION = 0.005
LONG_SAMPLE_SEC = 60.0
RECOMMENDED_SAMPLE = "15-30 s"

SCHEMA_VERSION = 1
NAME_RE = re.compile(r"[a-z0-9_-]{1,40}")
SUPPORTED_EXTENSIONS = (".wav", ".m4a", ".mp3")
COMPRESSED_EXTENSIONS = (".m4a", ".mp3")
CONSENT_TYPES = ("own", "permission")
CONSENT_STATEMENT = ("I confirm this is my own voice, or I have the explicit consent "
                     "of its owner to clone it.")
PROFILE_FILE = "profile.json"
SAMPLE_FILE = "sample.wav"


class ProfileError(NarratorError):
    pass


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def profile_dir(name: str) -> Path:
    return voices_dir() / name


def validate_name(name: str) -> None:
    if not NAME_RE.fullmatch(name or ""):
        raise ProfileError(
            f"invalid profile name '{name}': use 1-40 characters from lowercase "
            "latin letters, digits, '-' and '_' (for example: myvoice)")


def list_profiles() -> list:
    """All readable profiles, sorted by name."""
    root = voices_dir()
    if not root.is_dir():
        return []
    found = []
    for entry in sorted(root.iterdir()):
        meta = entry / PROFILE_FILE
        if not meta.is_file():
            continue
        try:
            found.append(json.loads(meta.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            found.append({"name": entry.name, "broken": True})
    return found


def _names_hint() -> str:
    names = [p.get("name", "?") for p in list_profiles()]
    if names:
        return f"existing profiles: {', '.join(names)}"
    return ("there are no profiles yet; create one from your own recording: "
            "narrate.py profile add NAME --sample FILE --consent own")


def load_profile(name: str) -> dict:
    """Profile metadata; raises ProfileError when the profile does not exist."""
    meta = profile_dir(name) / PROFILE_FILE if NAME_RE.fullmatch(name or "") else None
    if meta is None or not meta.is_file():
        raise ProfileError(f"there is no voice profile '{name}'; {_names_hint()}")
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProfileError(f"profile '{name}' is unreadable ({exc}); recreate it with "
                           f"profile add {name} --sample FILE --replace") from None
    if not isinstance(data, dict):
        raise ProfileError(f"profile '{name}' is unreadable; recreate it with "
                           f"profile add {name} --sample FILE --replace")
    return data


def require_usable(name: str) -> tuple:
    """Profile ready for synthesis: (metadata, sample path). Refuses without consent."""
    data = load_profile(name)
    consent = data.get("consent")
    if not isinstance(consent, dict) or consent.get("type") not in CONSENT_TYPES:
        raise ProfileError(
            f"profile '{name}' has no consent record, so it cannot be used for narration; "
            f"recreate it with confirmation: profile add {name} --sample FILE --consent own --replace")
    sample_meta = data.get("sample") if isinstance(data.get("sample"), dict) else {}
    sample = profile_dir(name) / sample_meta.get("file", SAMPLE_FILE)
    if not sample.is_file() or not sample_meta.get("sha256"):
        raise ProfileError(f"profile '{name}' has lost its voice sample; recreate it with "
                           f"profile add {name} --sample FILE --replace")
    try:
        actual = hashlib.sha256(sample.read_bytes()).hexdigest()
    except OSError as exc:
        raise ProfileError(f"profile '{name}': cannot read the voice sample ({exc})") from None
    if actual != sample_meta["sha256"]:
        raise ProfileError(
            f"the voice sample of profile '{name}' was changed after consent was confirmed "
            "(its SHA-256 no longer matches profile.json); recreate the profile with "
            f"confirmation: profile add {name} --sample FILE --consent own --replace")
    return data, sample


def load_sample(sample: str) -> audio.WavData:
    """Read and decode a user-supplied sample file (never modified)."""
    text = str(sample)
    if re.match(r"(?i)https?://", text.strip()):
        raise ProfileError(
            "the sample must be a local audio file with your own voice (or a voice you have "
            "explicit consent to use), not a URL; nothing was downloaded")
    path = Path(text)
    if not path.is_file():
        raise ProfileError(f"sample file not found: {path}")
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ProfileError(f"{path.name}: unsupported sample format '{ext or 'no extension'}'; "
                           "supported formats: wav, m4a, mp3")
    try:
        if ext in COMPRESSED_EXTENSIONS:
            return audio.decode_with_ffmpeg(path)
        return audio.read_wav(path)
    except audio.FfmpegMissing:
        raise
    except audio.AudioError as exc:
        raise ProfileError(f"{exc}. The file is damaged or not in a supported format; "
                           "supported formats: wav, m4a, mp3") from None


def check_sample(wav: audio.WavData) -> list:
    """Reject unusable samples; returns warnings for usable ones."""
    duration = wav.duration_sec
    if duration < MIN_SAMPLE_SEC:
        raise ProfileError(f"the sample is too short: {duration:.1f} s, at least "
                           f"{MIN_SAMPLE_SEC:.0f} s is needed ({RECOMMENDED_SAMPLE} recommended)")
    peak = audio.peak_dbfs(wav.samples)
    if peak < MIN_PEAK_DBFS:
        level = "silence" if peak == float("-inf") else f"peak {peak:.1f} dBFS"
        raise ProfileError(f"the recording is too quiet ({level}, minimum {MIN_PEAK_DBFS:.0f} dBFS); "
                           "record again closer to the microphone")
    clipped = audio.clipped_fraction(wav.samples)
    if clipped > MAX_CLIPPED_FRACTION:
        raise ProfileError(f"the recording is overloaded (clipped): {clipped * 100:.1f}% of samples "
                           f"are at the maximum level (limit {MAX_CLIPPED_FRACTION * 100:.1f}%); "
                           "lower the recording level and record again")
    warnings = []
    if duration > LONG_SAMPLE_SEC:
        warnings.append(f"the sample is {duration:.0f} s long; the model may use only part of it. "
                        f"Recommended length is {RECOMMENDED_SAMPLE}.")
    return warnings


def resolve_consent(consent, voice_owner) -> tuple:
    """Validate the consent flags; without a flag fail unless stdin is a terminal.

    Returns (consent or None, voice_owner or None); None means "ask interactively".
    """
    owner = (voice_owner or "").strip() or None
    if consent is None:
        if not sys.stdin.isatty():
            raise ProfileError(
                "consent confirmation is required to create a voice profile: pass --consent own "
                "(your own voice) or --consent permission --voice-owner NAME (the owner explicitly agreed)")
        return None, owner
    if consent not in CONSENT_TYPES:
        raise ProfileError("--consent must be 'own' or 'permission'")
    if consent == "permission" and not owner:
        raise ProfileError("--consent permission requires --voice-owner NAME "
                           "(the person whose voice this is and who gave explicit consent)")
    return consent, owner


def ask_consent(voice_owner) -> tuple:
    """Interactive confirmation. Anything but 'own' / 'permission' is a refusal."""
    print("Voice profiles are only for your own voice or a voice whose owner explicitly agreed.")
    print(f'Statement: "{CONSENT_STATEMENT}"')
    try:
        answer = input("Type 'own' (my own voice), 'permission' (the owner agreed), "
                       "or press Enter to cancel: ").strip().lower()
    except EOFError:
        answer = ""
    if answer not in CONSENT_TYPES:
        raise ProfileError("consent was not confirmed; no profile was created")
    if answer == "own":
        return "own", None
    owner = voice_owner
    if not owner:
        try:
            owner = input("Name of the voice owner who gave consent: ").strip() or None
        except EOFError:
            owner = None
    if not owner:
        raise ProfileError("the voice owner's name is required for 'permission'; no profile was created")
    return "permission", owner


def add_profile(name, sample, consent=None, voice_owner=None, replace=False) -> tuple:
    """Create (or replace) a profile. Returns (metadata, warnings)."""
    validate_name(name)
    consent, owner = resolve_consent(consent, voice_owner)
    target = profile_dir(name)
    if target.exists() and not replace:
        raise ProfileError(f"profile '{name}' already exists; pass --replace to overwrite it "
                           "or choose another name")
    wav = load_sample(sample)
    warnings = check_sample(wav)
    if consent is None:
        consent, owner = ask_consent(owner)
    if consent == "own":
        owner = None

    mono = audio.to_mono(wav.samples, wav.channels)
    pcm = audio.samples_to_pcm(mono)
    now = utc_now()
    target.mkdir(parents=True, exist_ok=True)
    sample_tmp = target / (SAMPLE_FILE + ".part")
    meta_tmp = target / (PROFILE_FILE + ".tmp")
    try:
        audio.write_wav(sample_tmp, pcm, wav.sample_rate)
        digest = hashlib.sha256(sample_tmp.read_bytes()).hexdigest()
        data = {
            "schema_version": SCHEMA_VERSION,
            "name": name,
            "created_at": now,
            "sample": {
                "file": SAMPLE_FILE,
                "sha256": digest,
                "duration_sec": round(len(mono) / wav.sample_rate, 3),
                "sample_rate": wav.sample_rate,
                "channels": 1,
                "peak_dbfs": round(audio.peak_dbfs(wav.samples), 1),
                "source_name": Path(str(sample)).name,
            },
            "consent": {
                "type": consent,
                "voice_owner": owner,
                "confirmed_at": now,
                "statement": CONSENT_STATEMENT,
            },
        }
        meta_tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(sample_tmp, target / SAMPLE_FILE)
        os.replace(meta_tmp, target / PROFILE_FILE)
    except OSError as exc:
        for leftover in (sample_tmp, meta_tmp):
            try:
                leftover.unlink()
            except OSError:
                pass
        raise ProfileError(f"could not save profile '{name}': {exc}") from None
    return data, warnings


def remove_profile(name: str) -> None:
    """Delete the profile folder together with the stored voice sample."""
    target = profile_dir(name) if NAME_RE.fullmatch(name or "") else None
    if target is None or not target.is_dir():
        raise ProfileError(f"there is no voice profile '{name}'; {_names_hint()}")
    try:
        shutil.rmtree(target)
    except OSError as exc:
        raise ProfileError(f"could not remove profile '{name}': {exc}") from None
