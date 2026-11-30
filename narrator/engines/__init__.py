"""Engine registry: name -> lazy factory.

An engine module is imported only when that engine is actually selected, so
``--help``, ``profile``, ``speak --dry-run`` and ``assemble`` never touch the
heavy dependencies of the real model.
"""

import importlib
from dataclasses import dataclass
from typing import Callable

from .. import NarratorError
from .base import Audio, Engine, EngineUnavailable, SynthesisError

__all__ = ["Audio", "Engine", "EngineUnavailable", "SynthesisError", "UnknownEngine",
           "DEFAULT_ENGINE", "register", "unregister", "available", "default_max_chars", "create"]

DEFAULT_ENGINE = "chatterbox"


class UnknownEngine(NarratorError):
    """The requested engine name is not in the registry."""


@dataclass(frozen=True)
class _Entry:
    factory: Callable[[], Engine]
    max_chars: int      # known without loading the engine (needed by --dry-run)


def _lazy(module: str) -> Callable[[], Engine]:
    def factory() -> Engine:
        return importlib.import_module(module, __name__).create()
    return factory


_REGISTRY = {
    "chatterbox": _Entry(_lazy(".chatterbox"), 300),
    "stub": _Entry(_lazy(".stub"), 300),
}


def register(name: str, factory: Callable[[], Engine], max_chars: int = 300) -> None:
    """Add or replace an engine (used by tests and future backends)."""
    _REGISTRY[name] = _Entry(factory, max_chars)


def unregister(name: str) -> None:
    _REGISTRY.pop(name, None)


def available() -> list:
    return sorted(_REGISTRY)


def _entry(name: str) -> _Entry:
    try:
        return _REGISTRY[name]
    except KeyError:
        raise UnknownEngine(f"unknown engine '{name}'; available engines: "
                            f"{', '.join(available())}") from None


def default_max_chars(name: str) -> int:
    """Per-call text limit of an engine, without loading it."""
    return _entry(name).max_chars


def create(name: str) -> Engine:
    """Instantiate an engine. Raises UnknownEngine or EngineUnavailable."""
    return _entry(name).factory()
