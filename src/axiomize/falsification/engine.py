"""Executable falsification criteria (PHASE 5).

A falsifier is not prose: it names an observable, a threshold and a
direction, and evaluates to PASS/FAIL against real observations.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from axiomize.validation.status import ValidationStatus


def _require_finite_real(value: Any, *, name: str) -> None:
    """Reject a non-real or non-finite value with ``ValueError``, never ``TypeError``.

    ``math.isfinite`` raises ``TypeError`` for anything that is not a real
    number, which is what a malformed client payload looks like. Both callers of
    this module are request handlers: the REST server maps ``ValueError`` to a
    400 and the MCP dispatcher maps it to ``-32602`` (invalid params), while a
    bare ``TypeError`` escapes both and is reported as an internal fault
    (500 / ``-32000``). Bad input must therefore never surface as ``TypeError``.
    """
    try:
        finite = math.isfinite(value)
    except TypeError as exc:
        raise ValueError(f"{name} must be numeric") from exc
    if not finite:
        raise ValueError(f"{name} must be finite")


@dataclass
class Falsifier:
    name: str
    observable: str
    threshold: float
    direction: str = "above"
    model_id: str = ""

    def __post_init__(self) -> None:
        if self.direction not in ("above", "below"):
            raise ValueError("direction must be above or below")
        _require_finite_real(self.threshold, name="threshold")

    def evaluate(self, value: float) -> dict[str, Any]:
        _require_finite_real(value, name="observed value")
        triggered = value > self.threshold if self.direction == "above" else value < self.threshold
        return {
            "falsifier": self.name,
            "observable": self.observable,
            "observed": value,
            "threshold": self.threshold,
            "triggered": triggered,
            "status": ValidationStatus.FAIL if triggered else ValidationStatus.PASS,
        }


def evaluate_falsifiers(falsifiers: list[Falsifier],
                        observations: dict[str, float]) -> dict[str, Any]:
    results = [f.evaluate(observations[f.observable])
               for f in falsifiers if f.observable in observations]
    failed = [r for r in results if r["status"] == ValidationStatus.FAIL]
    missing = [f.observable for f in falsifiers if f.observable not in observations]
    return {"results": results,
            "model_status": (
                ValidationStatus.FAIL if failed else
                ValidationStatus.UNVERIFIED if missing or not results else
                ValidationStatus.PASS
            ),
            "untested": missing}
