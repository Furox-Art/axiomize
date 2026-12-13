"""Additional PyMC models: normal-variance and binomial-proportion (faked PyMC)."""

from __future__ import annotations

import sys
import types

import numpy as np
import pytest

from axiomize.bayesian.pymc_tool import PyMCTool


class _Array:
    def __init__(self, values):
        self._values = np.asarray(values, dtype=float)

    def to_numpy(self):
        return self._values


class _Trace:
    def __init__(self, posteriors):
        self.posterior = {name: _Array(values) for name, values in posteriors.items()}


def _fake_pymc(posteriors, *, version="9.9-fake"):
    module = types.ModuleType("pymc")
    module.__version__ = version
    module.calls = []

    class Model:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def record(kind):
        def fn(name, **kwargs):
            module.calls.append((kind, name, kwargs))
            return name

        return fn

    def sample(**kwargs):
        module.calls.append(("sample", kwargs))
        return _Trace(posteriors)

    module.Model = Model
    module.Normal = record("Normal")
    module.HalfNormal = record("HalfNormal")
    module.Beta = record("Beta")
    module.Binomial = record("Binomial")
    module.sample = sample
    return module


def _fake_arviz(rhat=1.01, ess=250.0):
    module = types.ModuleType("arviz")
    module.rhat = lambda _: _Array([rhat])
    module.ess = lambda _: _Array([ess])
    return module


def _install(monkeypatch, posteriors):
    fake = _fake_pymc(posteriors)
    monkeypatch.setitem(sys.modules, "pymc", fake)
    monkeypatch.setitem(sys.modules, "arviz", _fake_arviz())
    return fake


def _draws_samples(draws, low, high):
    return np.linspace(low, high, 2 * draws).reshape(2, draws)


def test_normal_variance_pass_reports_sigma_posterior(monkeypatch):
    draws = 8
    fake = _install(
        monkeypatch,
        {
            "mu": _draws_samples(draws, -1.0, 1.0),
            "sigma": _draws_samples(draws, 0.5, 1.5),
        },
    )
    result = PyMCTool().execute(
        {
            "model": "normal-variance",
            "y": [1.0, 2.0, 3.0],
            "sigma_prior": 2.0,
            "draws": draws,
            "tune": 2,
            "seed": 11,
        }
    )
    assert result["status"] == "PASS"
    assert result["model"] == "normal-variance"
    assert result["n_obs"] == 3
    assert result["sigma_posterior_mean"] == pytest.approx(1.0)
    assert result["sigma_ci95"][0] < result["sigma_ci95"][1]
    half_normal = [c for c in fake.calls if c[0] == "HalfNormal"][0]
    assert half_normal[1] == "sigma"
    assert half_normal[2]["sigma"] == 2.0


def test_normal_variance_malformed_sigma_posterior(monkeypatch):
    _install(
        monkeypatch,
        {"mu": _draws_samples(4, -1.0, 1.0), "sigma": np.zeros(3)},
    )
    with pytest.raises(RuntimeError, match="malformed/non-finite posterior"):
        PyMCTool().execute(
            {"model": "normal-variance", "y": [1.0, 2.0, 3.0], "draws": 4, "tune": 2, "seed": 1}
        )


def test_normal_variance_input_validation(monkeypatch):
    _install(monkeypatch, {"mu": np.zeros((2, 4)), "sigma": np.ones((2, 4))})
    tool = PyMCTool()
    with pytest.raises(ValueError, match="needs observed data"):
        tool.execute({"model": "normal-variance"})
    with pytest.raises(ValueError, match="sigma_prior must be finite and positive"):
        tool.execute({"model": "normal-variance", "y": [1.0], "sigma_prior": 0})
    with pytest.raises(ValueError, match="one-dimensional"):
        tool.execute({"model": "normal-variance", "y": [[1, 2], [3, 4]]})


def test_binomial_proportion_pass_reports_trials_and_calls(monkeypatch):
    draws = 8
    fake = _install(monkeypatch, {"p": _draws_samples(draws, 0.1, 0.9)})
    result = PyMCTool().execute(
        {
            "model": "binomial-proportion",
            "y": 7,
            "n": 10,
            "draws": draws,
            "tune": 2,
            "seed": 5,
        }
    )
    assert result["status"] == "PASS"
    assert result["model"] == "binomial-proportion"
    assert result["successes"] == 7
    assert result["trials"] == 10
    assert result["posterior_mean"] == pytest.approx(0.5)
    beta = [c for c in fake.calls if c[0] == "Beta"][0]
    assert beta[2]["alpha"] == 1.0 and beta[2]["beta"] == 1.0
    binomial = [c for c in fake.calls if c[0] == "Binomial"][0]
    assert binomial[2]["n"] == 10 and binomial[2]["observed"] == 7


def test_binomial_proportion_input_validation(monkeypatch):
    _install(monkeypatch, {"p": np.full((2, 4), 0.5)})
    tool = PyMCTool()
    with pytest.raises(ValueError, match="needs successes"):
        tool.execute({"model": "binomial-proportion", "n": 10})
    with pytest.raises(ValueError, match="needs trials"):
        tool.execute({"model": "binomial-proportion", "y": 3})
    with pytest.raises(ValueError, match="must not exceed"):
        tool.execute({"model": "binomial-proportion", "y": 11, "n": 10})
    with pytest.raises(ValueError, match="not a boolean"):
        tool.execute({"model": "binomial-proportion", "y": True, "n": 10})
    with pytest.raises(ValueError, match="pymc.n"):
        tool.execute({"model": "binomial-proportion", "y": 3, "n": 0})
    with pytest.raises(ValueError, match="prior_alpha must be finite and positive"):
        tool.execute(
            {"model": "binomial-proportion", "y": 3, "n": 10, "prior_alpha": -1}
        )


def test_binomial_proportion_out_of_range_posterior_is_malformed(monkeypatch):
    bad = _draws_samples(4, 0.1, 0.9)
    bad[0, 0] = 1.5
    _install(monkeypatch, {"p": bad})
    with pytest.raises(RuntimeError, match="malformed/non-finite posterior"):
        PyMCTool().execute(
            {"model": "binomial-proportion", "y": 3, "n": 10, "draws": 4, "tune": 2, "seed": 1}
        )


def test_unknown_model_lists_available_models(monkeypatch):
    _install(monkeypatch, {"mu": np.zeros((2, 4))})
    with pytest.raises(NotImplementedError, match="binomial-proportion"):
        PyMCTool().execute({"model": "hierarchical"})
