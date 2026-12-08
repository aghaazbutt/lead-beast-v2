"""Detector registry — enabled by name in pack YAML.

Lightweight in-memory registry; packs reference signals by name and the dispatcher
looks up the detector(s) that produce them.
"""

from __future__ import annotations

from leadbeast.detectors.base import Detector

DETECTORS: dict[str, type[Detector]] = {}


def detector[T: type[Detector]](cls: T) -> T:
    """Class decorator — registers the detector by its `name` attribute."""
    if not getattr(cls, "name", None):
        raise ValueError(f"Detector {cls.__name__} missing `name` attribute")
    DETECTORS[cls.name] = cls
    return cls


def get_detector(name: str) -> type[Detector]:
    if name not in DETECTORS:
        raise KeyError(f"No detector registered as {name!r}; known: {sorted(DETECTORS)}")
    return DETECTORS[name]


def list_detectors() -> list[str]:
    return sorted(DETECTORS.keys())


def detectors_for_signal(signal: str) -> list[type[Detector]]:
    """Every registered detector that produces this signal."""
    return [d for d in DETECTORS.values() if signal in d.produces]
