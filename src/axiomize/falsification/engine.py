"""Executable falsification criteria (PHASE 5).

A falsifier is not prose: it names an observable, a threshold and a
direction, and evaluates to PASS/FAIL against real observations.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from axiomize.validation.status import ValidationStatus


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
        if not math.isfinite(self.threshold):
            raise ValueError("threshold must be finite")

    def evaluate(self, value: float) -> dict[str, Any]:
        if not math.isfinite(value):
            raise ValueError("observed value must be finite")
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
