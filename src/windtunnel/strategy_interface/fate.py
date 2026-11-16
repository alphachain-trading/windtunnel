"""Fates of a strategy's record (ADR 0003, ADR 0005, Feedback)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Passed:
    """The Risk manager passed the intent (scale factor 1)."""


@dataclass(frozen=True, slots=True)
class Scaled:
    """The Risk manager scaled the target by `factor` in (0, 1) with a reason (#59)."""

    factor: float
    reason: str


@dataclass(frozen=True, slots=True)
class Vetoed:
    """The Risk manager vetoed the intent with a reason (#59)."""

    reason: str


@dataclass(frozen=True, slots=True)
class RejectedUnsizable:
    """Portfolio construction could not size the intent, e.g. no price for a leg (#59)."""

    reason: str


type Fate = Passed | Scaled | Vetoed | RejectedUnsizable
