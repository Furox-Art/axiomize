"""GAP-3 confidence ledger testleri."""

import math

import pytest

from axiomize.uncertainty.quantify import UncertaintyReport
from axiomize.validation.ledger import EVIDENCE_KINDS, build_ledger
from axiomize.validation.status import ValidationStatus


def test_all_pass_high_score():
    ledger = build_ledger(
        symbolic=ValidationStatus.PASS,
        numerical=ValidationStatus.PASS,
        cross_validation=ValidationStatus.PASS,
        falsification=ValidationStatus.PASS,
        uncertainty={"status": ValidationStatus.PASS},
    )
    assert ledger.overall_status is ValidationStatus.PASS
    assert ledger.confidence >= 0.9
    assert all(e.status is ValidationStatus.PASS for e in ledger.entries.values())


def test_single_fail_low_score():
    ledger = build_ledger(
        symbolic=ValidationStatus.PASS,
        numerical=ValidationStatus.PASS,
        cross_validation=ValidationStatus.PASS,
        falsification=ValidationStatus.FAIL,
        uncertainty=ValidationStatus.PASS,
    )
    assert ledger.overall_status is ValidationStatus.FAIL
    assert ledger.confidence < 0.85
    assert ledger.entries["falsification"].status is ValidationStatus.FAIL


def test_missing_inputs_are_unverified():
    ledger = build_ledger(symbolic=ValidationStatus.PASS)
    assert ledger.entries["numerical"].status is ValidationStatus.UNVERIFIED
    assert ledger.entries["cross_validation"].status is ValidationStatus.UNVERIFIED
    assert ledger.entries["falsification"].status is ValidationStatus.UNVERIFIED
    assert ledger.entries["uncertainty"].status is ValidationStatus.UNVERIFIED
    assert ledger.overall_status is ValidationStatus.UNVERIFIED
    # Skor yalnizca verilen girdiden uretilir, eksikler paydaya katilmaz.
    assert ledger.confidence == 1.0


def test_raw_uncertainty_report_is_not_fabricated():
    ledger = build_ledger(
        symbolic=ValidationStatus.PASS,
        numerical=ValidationStatus.PASS,
        cross_validation=ValidationStatus.PASS,
        falsification=ValidationStatus.PASS,
        uncertainty=UncertaintyReport(parameter={"a": 1}),
    )
    assert ledger.entries["uncertainty"].status is ValidationStatus.UNVERIFIED
    assert ledger.overall_status is ValidationStatus.UNVERIFIED


@pytest.mark.parametrize("weight", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("kind", ["symbolic", "XVAL"])
@pytest.mark.parametrize("status", [ValidationStatus.PASS, ValidationStatus.UNVERIFIED])
def test_nonfinite_weights_are_rejected_even_for_unscored_evidence(weight, kind, status):
    with pytest.raises(ValueError):
        build_ledger(**dict.fromkeys(EVIDENCE_KINDS, status), weights={kind: weight})


@pytest.mark.parametrize("weights", [
    dict.fromkeys(EVIDENCE_KINDS, 1e308),
    {"symbolic": 1e308, "numerical": 1e308},
])
@pytest.mark.parametrize("status", [ValidationStatus.PASS, ValidationStatus.UNVERIFIED])
def test_overflowing_resolved_weight_sum_is_rejected(weights, status):
    with pytest.raises(ValueError):
        build_ledger(**dict.fromkeys(EVIDENCE_KINDS, status), weights=weights)


@pytest.mark.parametrize("weights,total,confidence", [
    (None, 1.0, 1.0),
    ({}, 1.0, 1.0),
    ({"symbolic": 0.0}, 0.75, 1.0),
    ({"XVAL": 2.0}, 2.8, 1.0),
    (dict.fromkeys(EVIDENCE_KINDS, 0.0), 0.0, 0.0),
    (dict.fromkeys(EVIDENCE_KINDS, 2.0), 10.0, 1.0),
    (dict.fromkeys(EVIDENCE_KINDS, 1e307), 5e307, 1.0),
])
def test_finite_zero_and_normal_weights_preserve_ledger_results(weights, total, confidence):
    ledger = build_ledger(**dict.fromkeys(EVIDENCE_KINDS, ValidationStatus.PASS), weights=weights)
    assert ledger.overall_status is ValidationStatus.PASS
    assert ledger.confidence == pytest.approx(confidence)
    assert ledger.scored_weight == pytest.approx(total)
    assert ledger.total_weight == pytest.approx(total)
    serialized = ledger.to_dict()
    assert all(math.isfinite(serialized[key]) for key in ("confidence", "scored_weight", "total_weight"))
    if weights == {"XVAL": 2.0}:
        assert ledger.entries["cross_validation"].weight == 2.0


@pytest.mark.parametrize("status,expected", [
    (ValidationStatus.FAIL, ValidationStatus.FAIL),
    (ValidationStatus.CONFLICT, ValidationStatus.CONFLICT),
    (ValidationStatus.WARNING, ValidationStatus.WARNING),
    (ValidationStatus.INCONCLUSIVE, ValidationStatus.WARNING),
    (ValidationStatus.UNVERIFIED, ValidationStatus.UNVERIFIED),
    (ValidationStatus.TOOL_UNAVAILABLE, ValidationStatus.UNVERIFIED),
])
def test_zero_weight_does_not_override_evidence_status_precedence(status, expected):
    evidence = dict.fromkeys(EVIDENCE_KINDS, ValidationStatus.PASS)
    evidence["symbolic"] = status
    ledger = build_ledger(**evidence, weights={"symbolic": 0.0})
    assert ledger.overall_status is expected
    assert ledger.confidence == pytest.approx(1.0)
    assert ledger.entries["symbolic"].status is status
