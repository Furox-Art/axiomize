"""Every falsification outcome is evidence-scoped; missing tests never pass."""
from __future__ import annotations

import pytest

from axiomize.falsification.engine import Falsifier, evaluate_falsifiers
from axiomize.validation.status import ValidationStatus as S


@pytest.mark.parametrize("direction,observed,expected_trigger,expected_status", [
    ("above", 11.0, True, S.FAIL),
    ("above", 9.0, False, S.PASS),
    ("above", 10.0, False, S.PASS),
    ("below", 9.0, True, S.FAIL),
    ("below", 11.0, False, S.PASS),
    ("below", 10.0, False, S.PASS),
])
def test_actual_observation_is_compared_to_declared_boundary(direction, observed, expected_trigger, expected_status):
    falsifier = Falsifier(name="empirical-rate", observable="rate", threshold=10.0, direction=direction)
    outcome = falsifier.evaluate(observed)
    assert outcome["triggered"] is expected_trigger
    assert outcome["status"] is expected_status
    assert outcome["observed"] == observed


@pytest.mark.parametrize("direction", ["above", "below"])
@pytest.mark.parametrize("threshold", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_threshold_is_rejected_at_construction(direction, threshold):
    with pytest.raises(ValueError, match="threshold.*finite"):
        Falsifier("invalid boundary", "rate", threshold, direction)


@pytest.mark.parametrize("direction", ["abvoe", "ABOVE", "below ", ""])
def test_invalid_direction_is_rejected_at_construction(direction):
    with pytest.raises(ValueError, match="direction"):
        Falsifier("invalid direction", "rate", 10.0, direction)


@pytest.mark.parametrize("direction", ["above", "below"])
@pytest.mark.parametrize("observed", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_observation_is_rejected_before_comparison(direction, observed):
    falsifier = Falsifier("invalid observation", "rate", 10.0, direction)
    with pytest.raises(ValueError, match="finite"):
        falsifier.evaluate(observed)
    with pytest.raises(ValueError, match="finite"):
        evaluate_falsifiers([falsifier], {"rate": observed})


@pytest.mark.parametrize("direction", ["above", "below"])
@pytest.mark.parametrize("observed", ["abc", "11", None, [1, 2], {"a": 1}, object()])
def test_non_numeric_observation_is_rejected_as_value_error(direction, observed):
    """A malformed observation is bad input, not an internal fault.

    ``math.isfinite`` raises ``TypeError`` for anything that is not a real
    number. The documented contract for a falsifier is that invalid input raises
    ``ValueError`` (which the REST server maps to 400 and the MCP dispatcher to
    ``-32602``); a bare ``TypeError`` escapes both handlers and surfaces as a
    500 / ``-32000`` internal error instead.
    """
    falsifier = Falsifier("non numeric observation", "rate", 10.0, direction)
    with pytest.raises(ValueError, match="numeric"):
        falsifier.evaluate(observed)
    with pytest.raises(ValueError, match="numeric"):
        evaluate_falsifiers([falsifier], {"rate": observed})


@pytest.mark.parametrize("threshold", ["abc", "10", None, [1, 2], {"a": 1}])
def test_non_numeric_threshold_is_rejected_as_value_error(threshold):
    with pytest.raises(ValueError, match="numeric"):
        Falsifier("non numeric boundary", "rate", threshold, "above")


@pytest.mark.parametrize("direction", ["above", "below"])
def test_zero_threshold_and_observation_remain_valid(direction):
    falsifier = Falsifier("zero boundary", "rate", 0.0, direction)
    outcome = falsifier.evaluate(0.0)
    assert outcome["triggered"] is False
    assert outcome["status"] is S.PASS
    assert outcome["observed"] == 0.0
    assert outcome["threshold"] == 0.0


def test_no_falsifiers_does_not_fabricate_a_verified_model():
    result = evaluate_falsifiers([], {})
    assert result["model_status"] is S.UNVERIFIED
    assert result["results"] == []


def test_only_unmeasured_falsifiers_are_explicitly_unverified():
    actual = evaluate_falsifiers(
        [Falsifier("needed", "missing-signal", 2.0)],
        {},
    )
    assert actual["model_status"] is S.UNVERIFIED
    assert actual["untested"] == ["missing-signal"]
    assert actual["results"] == []


def test_partial_observation_cannot_silently_pass_unverified_criteria():
    actual = evaluate_falsifiers([
        Falsifier("checked", "a", 5.0, "above"),
        Falsifier("pending", "b", 5.0, "below"),
    ], {"a": 4.0})
    assert actual["model_status"] is S.UNVERIFIED
    assert len(actual["results"]) == 1
    assert actual["results"][0]["status"] is S.PASS
    assert actual["untested"] == ["b"]


def test_direct_failure_takes_priority_over_missing_criteria():
    actual = evaluate_falsifiers([
        Falsifier("rejected", "a", 5.0, "above"),
        Falsifier("pending", "b", 5.0, "below"),
    ], {"a": 6.0})
    assert actual["model_status"] is S.FAIL
    assert actual["results"][0]["status"] is S.FAIL
    assert actual["untested"] == ["b"]


def test_full_measured_nonviolation_is_a_proper_pass():
    actual = evaluate_falsifiers([
        Falsifier("one", "a", 5.0, "above"),
        Falsifier("two", "b", 5.0, "below"),
    ], {"a": 4.0, "b": 6.0})
    assert actual["model_status"] is S.PASS
    assert all(entry["status"] is S.PASS for entry in actual["results"])
    assert actual["untested"] == []
