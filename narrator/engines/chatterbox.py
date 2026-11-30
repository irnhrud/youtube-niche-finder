"""Chatterbox (Resemble AI, MIT) voice-cloning engine.

NOT VERIFIED BY RUNNING: this module was written from the public documentation
of the ``chatterbox-tts`` package in an environment without the model, torch or
access to huggingface.co. Everything marked ASSUMPTION below must be confirmed
on the user's Mac (tasks 8.1-8.5 of the add-voice-narration change):

  * ASSUMPTION: pip package ``chatterbox-tts`` provides ``chatterbox.tts.ChatterboxTTS``
    with ``from_pretrained(device=...)``, ``generate(text, audio_prompt_path=...)``
    and the output sample rate in ``model.sr`` (expected 24000).
  * ASSUMPTION: ``generate`` returns a float torch tensor in [-1, 1], shaped
    ``(1, n)`` or ``(n,)``.
  * ASSUMPTION: the model runs on Apple ``mps``; if loading on the preferred
    device fails we fall back to ``cpu``.
  * ASSUMPTION: 300 characters per call is a safe upper bound.
  * ASSUMPTION: the reference sample (mono WAV at its original rate) is
    resampled by the model itself.

This is the only module that imports torch or the model package, and it does so
lazily: importing this file needs nothing beyond the standard library.
The model may embed an inaudible watermark in its output; this tool neither
removes nor disables it.
"""

import importlib.metadata
import importlib.util
import sys
from pathlib import Path

from .base import Audio, EngineUnavailable, SynthesisError

PIP_PACKAGE = "chatterbox-tts"      # ASSUMPTION, see module docstring
MODEL_MODULE = "chatterbox"
MAX_CHARS = 300                     # ASSUMPTION, to be tuned in task 8.3

INSTALL_HINT = (
    "Install them into a separate virtual environment and run narrate.py with it:\n"
    "  python3 -m venv .venv-voice\n"
    "  .venv-voice/bin/pip install -r requirements-voice.txt\n"
    "  .venv-voice/bin/python narrate.py speak ...\n"
    "To check the pipeline without the model, add: --engine stub"
)


def _unavailable(missing: str, detail: str = "") -> EngineUnavailable:
    message = f"the 'chatterbox' engine needs {missing}, which is not installed"
    if detail:
        message += f" ({detail})"
    return EngineUnavailable(f"{message}.\n{INSTALL_HINT}")


def _missing_modules() -> list:
    missing = []
    for module in ("torch", MODEL_MODULE):
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            missing.append(module)
    return missing


class ChatterboxEngine:
    name = "chatterbox"
    max_chars = MAX_CHARS

    def __init__(self):
        self._model = None
        self._torch = None
        self.device = None

    def fingerprint(self) -> str:
        try:
            version = importlib.metadata.version(PIP_PACKAGE)
        except importlib.metadata.PackageNotFoundError:
            version = "unknown"
        return f"chatterbox/{version}/default"

    # -- lazy loading -----------------------------------------------------

    def _pick_devices(self, torch) -> list:
        """Preferred device first, ``cpu`` as the fallback."""
        devices = []
        try:
            if torch.cuda.is_available():
                devices.append("cuda")
        except Exception:
            pass
        try:
            if torch.backends.mps.is_available():
                devices.append("mps")
        except Exception:
            pass
        devices.append("cpu")
        return devices

    def _load(self):
        if self._model is not None:
            return self._model
        try:
            import torch
        except ImportError as exc:
            raise _unavailable("PyTorch (torch)", str(exc)) from None
        try:
            from chatterbox.tts import ChatterboxTTS
        except ImportError as exc:
            raise _unavailable(f"the {PIP_PACKAGE} package", str(exc)) from None

        last_error = None
        for device in self._pick_devices(torch):
            try:
                # First call downloads the weights from Hugging Face (network needed once).
                model = ChatterboxTTS.from_pretrained(device=device)
            except Exception as exc:  # model/device failures are not typed
                last_error = exc
                print(f"  chatterbox: could not load the model on '{device}' ({exc}); "
                      "trying the next device", file=sys.stderr)
                continue
            self._torch = torch
            self._model = model
            self.device = device
            print(f"  chatterbox: model loaded on '{device}'", file=sys.stderr)
            return model
        raise EngineUnavailable(
            f"the 'chatterbox' model could not be loaded ({type(last_error).__name__}: {last_error}). "
            "If this is the first run, it needs network access once to download the weights; "
            "otherwise check the versions installed from requirements-voice.txt.")

    def warm_up(self) -> None:
        """Load the model now, so a broken install is reported before any file changes."""
        self._load()

    # -- synthesis --------------------------------------------------------

    def synthesize(self, text: str, voice_sample: Path) -> Audio:
        model = self._load()
        torch = self._torch
        try:
            wav = model.generate(text, audio_prompt_path=str(voice_sample))
            sample_rate = int(model.sr)
            wav = wav.detach().to("cpu").float()
            if wav.dim() > 1:
                wav = wav.mean(dim=0) if wav.shape[0] > 1 else wav.reshape(-1)
            pcm = (wav.clamp(-1.0, 1.0) * 32767.0).round().to(torch.int16).numpy().astype("<i2").tobytes()
        except Exception as exc:  # any model failure fails this block only
            raise SynthesisError(f"{type(exc).__name__}: {exc}") from exc
        if not pcm:
            raise SynthesisError("the model returned no audio")
        return Audio(pcm=pcm, sample_rate=sample_rate)


def create() -> ChatterboxEngine:
    """Cheap factory: checks that the dependencies exist without importing them."""
    missing = _missing_modules()
    if missing:
        names = {"torch": "PyTorch (torch)", MODEL_MODULE: f"the {PIP_PACKAGE} package"}
        raise _unavailable(" and ".join(names[m] for m in missing))
    return ChatterboxEngine()
