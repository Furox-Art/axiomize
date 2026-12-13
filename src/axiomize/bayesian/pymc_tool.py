"""PyMC preferred-backend probe (PHASE 4).

If PyMC is installed the router may select it; otherwise availability() reports
False and the built-in Metropolis-Hastings sampler is the honest fallback.
Direct tool calls enforce hard draw/data ceilings independently of approval.
"""

from __future__ import annotations

import math
from typing import Any, ClassVar

from axiomize.limits import MAX_ARRAY_ITEMS, MAX_BAYES_DRAWS, bounded_int
from axiomize.tools.base import ScientificTool

_MAX_LIKELIHOOD_WORK = 50_000_000


def _finite(value: Any, *, name: str, positive: bool = False) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"pymc: {name} must be numeric") from exc
    if not math.isfinite(out) or (positive and out <= 0):
        requirement = "finite and positive" if positive else "finite"
        raise ValueError(f"pymc: {name} must be {requirement}")
    return out


class PyMCTool(ScientificTool):
    name: ClassVar[str] = "pymc"
    capabilities: ClassVar[list[str]] = ["bayesian_inference", "mcmc", "credible_intervals"]

    @classmethod
    def _probe_version(cls) -> str:
        import importlib
        pymc = importlib.import_module("pymc")
        return str(getattr(pymc, "__version__", "unknown"))

    def validate_input(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict) or "model" not in payload:
            raise ValueError("pymc: payload needs a 'model' description")
        model = payload.get("model")
        if model in {"normal-mean", "normal-variance"} and "y" not in payload:
            raise ValueError(f"pymc: {model} needs observed data under 'y'")
        if model == "binomial-proportion":
            if "y" not in payload:
                raise ValueError("pymc: binomial-proportion needs successes under 'y'")
            if "n" not in payload:
                raise ValueError("pymc: binomial-proportion needs trials under 'n'")

    def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.validate_input(payload)
        meta = self.availability()
        if not meta.available:
            reason = meta.reason or "No module named 'pymc'"
            raise RuntimeError(
                f"TOOL_UNAVAILABLE: pymc is not installed ({reason}); use axiomize.bayesian.mh instead"
            )
        model = payload.get("model")
        if model == "normal-mean":
            result = self._run_normal_mean(payload)
        elif model == "normal-variance":
            result = self._run_normal_variance(payload)
        elif model == "binomial-proportion":
            result = self._run_binomial_proportion(payload)
        else:
            raise NotImplementedError(
                f"pymc model {model!r} is not implemented yet; "
                "available: 'normal-mean', 'normal-variance', 'binomial-proportion'"
            )
        self.validate_output(result)
        return result

    @staticmethod
    def _observed_y(payload: dict[str, Any]) -> Any:
        import numpy as np

        try:
            y = np.asarray(payload["y"], dtype=float)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("pymc: 'y' must be a numeric 1D observation array") from exc
        if y.ndim != 1:
            raise ValueError("pymc: 'y' must be one-dimensional; multidimensional data are not silently flattened")
        if y.size == 0 or y.size > MAX_ARRAY_ITEMS:
            raise ValueError(f"pymc: 'y' must contain 1..{MAX_ARRAY_ITEMS} observations")
        if not np.all(np.isfinite(y)):
            raise ValueError("pymc: 'y' must contain only finite values")
        return y

    @staticmethod
    def _sampling_params(payload: dict[str, Any], work_units: int) -> tuple[int, int, int]:
        draws = bounded_int(payload.get("draws", 500), name="pymc.draws", minimum=1, maximum=MAX_BAYES_DRAWS)
        tune = bounded_int(payload.get("tune", 500), name="pymc.tune", minimum=1, maximum=MAX_BAYES_DRAWS)
        if (draws + tune) * work_units > _MAX_LIKELIHOOD_WORK:
            raise ValueError(f"pymc: request exceeds hard likelihood work limit {_MAX_LIKELIHOOD_WORK}")
        seed = bounded_int(payload.get("seed", 0), name="pymc.seed", minimum=0, maximum=2**32 - 1)
        return draws, tune, seed

    @staticmethod
    def _posterior_samples(trace: Any, var: str, draws: int) -> Any:
        import numpy as np

        samples = np.asarray(trace.posterior[var].to_numpy(), dtype=float).ravel()
        expected = 2 * draws
        if samples.size != expected or not np.all(np.isfinite(samples)):
            raise RuntimeError(
                f"pymc returned malformed/non-finite posterior samples: expected {expected}, got {samples.size}"
            )
        return samples

    @staticmethod
    def _diagnostics(trace: Any, var: str) -> tuple[Any, Any, str]:
        try:
            import arviz as az  # type: ignore[import-untyped]
            r_hat = float(az.rhat(trace.posterior[var]).to_numpy().max())
            ess_bulk = float(az.ess(trace.posterior[var]).to_numpy().min())
        except Exception as exc:  # diagnostic add-on must not invalidate a valid posterior
            return "", "", f"diagnostics unavailable: {type(exc).__name__}: {exc}"
        return r_hat, ess_bulk, ""

    @staticmethod
    def _summarize(samples: Any, *, model: str, backend: str, draws: int, tune: int,
                   seed: int, r_hat: Any, ess_bulk: Any, diag_note: str,
                   extra: dict[str, Any]) -> dict[str, Any]:
        import numpy as np

        status = "PASS"
        if isinstance(r_hat, float) and (not math.isfinite(r_hat) or r_hat > 1.05):
            status = "WARNING"
        result: dict[str, Any] = {
            "status": status,
            "model": model,
            "backend": backend,
            "draws": draws,
            "tune": tune,
            "chains": 2,
            "seed": seed,
            "posterior_mean": float(np.mean(samples)),
            "posterior_sd": float(np.std(samples)),
            "ci95": [float(np.quantile(samples, 0.025)), float(np.quantile(samples, 0.975))],
            "r_hat": r_hat,
            "ess_bulk": ess_bulk,
            "diagnostics_note": diag_note,
        }
        result.update(extra)
        return result

    @classmethod
    def _run_normal_mean(cls, payload: dict[str, Any]) -> dict[str, Any]:
        import pymc as pm

        y = cls._observed_y(payload)
        sigma = _finite(payload.get("sigma", 1.0), name="sigma", positive=True)
        prior_mu = _finite(payload.get("prior_mu", 0.0), name="prior_mu")
        prior_sigma = _finite(payload.get("prior_sigma", 10.0), name="prior_sigma", positive=True)
        draws, tune, seed = cls._sampling_params(payload, int(y.size))

        with pm.Model():
            mu = pm.Normal("mu", mu=prior_mu, sigma=prior_sigma)
            pm.Normal("obs", mu=mu, sigma=sigma, observed=y)
            trace = pm.sample(
                draws=draws,
                tune=tune,
                chains=2,
                cores=1,
                progressbar=False,
                random_seed=seed,
            )

        mu_samples = cls._posterior_samples(trace, "mu", draws)
        r_hat, ess_bulk, diag_note = cls._diagnostics(trace, "mu")
        return cls._summarize(
            mu_samples, model="normal-mean", backend=f"pymc-{getattr(pm, '__version__', 'unknown')}",
            draws=draws, tune=tune, seed=seed, r_hat=r_hat, ess_bulk=ess_bulk,
            diag_note=diag_note, extra={"n_obs": int(y.size)},
        )

    @classmethod
    def _run_normal_variance(cls, payload: dict[str, Any]) -> dict[str, Any]:
        import numpy as np
        import pymc as pm

        y = cls._observed_y(payload)
        prior_mu = _finite(payload.get("prior_mu", 0.0), name="prior_mu")
        prior_sigma = _finite(payload.get("prior_sigma", 10.0), name="prior_sigma", positive=True)
        sigma_prior = _finite(payload.get("sigma_prior", 1.0), name="sigma_prior", positive=True)
        draws, tune, seed = cls._sampling_params(payload, int(y.size))

        with pm.Model():
            mu = pm.Normal("mu", mu=prior_mu, sigma=prior_sigma)
            sigma = pm.HalfNormal("sigma", sigma=sigma_prior)
            pm.Normal("obs", mu=mu, sigma=sigma, observed=y)
            trace = pm.sample(
                draws=draws,
                tune=tune,
                chains=2,
                cores=1,
                progressbar=False,
                random_seed=seed,
            )

        mu_samples = cls._posterior_samples(trace, "mu", draws)
        sigma_samples = cls._posterior_samples(trace, "sigma", draws)
        r_hat, ess_bulk, diag_note = cls._diagnostics(trace, "mu")
        return cls._summarize(
            mu_samples, model="normal-variance",
            backend=f"pymc-{getattr(pm, '__version__', 'unknown')}",
            draws=draws, tune=tune, seed=seed, r_hat=r_hat, ess_bulk=ess_bulk,
            diag_note=diag_note,
            extra={
                "n_obs": int(y.size),
                "sigma_posterior_mean": float(np.mean(sigma_samples)),
                "sigma_ci95": [
                    float(np.quantile(sigma_samples, 0.025)),
                    float(np.quantile(sigma_samples, 0.975)),
                ],
            },
        )

    @classmethod
    def _run_binomial_proportion(cls, payload: dict[str, Any]) -> dict[str, Any]:
        import numpy as np
        import pymc as pm

        successes = bounded_int(payload.get("y"), name="pymc.y", minimum=0, maximum=MAX_ARRAY_ITEMS)
        trials = bounded_int(payload.get("n"), name="pymc.n", minimum=1, maximum=MAX_ARRAY_ITEMS)
        if successes > trials:
            raise ValueError("pymc: 'y' successes must not exceed 'n' trials")
        prior_alpha = _finite(payload.get("prior_alpha", 1.0), name="prior_alpha", positive=True)
        prior_beta = _finite(payload.get("prior_beta", 1.0), name="prior_beta", positive=True)
        draws, tune, seed = cls._sampling_params(payload, 1)

        with pm.Model():
            p = pm.Beta("p", alpha=prior_alpha, beta=prior_beta)
            pm.Binomial("obs", n=trials, p=p, observed=successes)
            trace = pm.sample(
                draws=draws,
                tune=tune,
                chains=2,
                cores=1,
                progressbar=False,
                random_seed=seed,
            )

        p_samples = cls._posterior_samples(trace, "p", draws)
        if np.any(p_samples < 0.0) or np.any(p_samples > 1.0):
            raise RuntimeError(
                f"pymc returned malformed/non-finite posterior samples: expected {2 * draws}, got {p_samples.size}"
            )
        r_hat, ess_bulk, diag_note = cls._diagnostics(trace, "p")
        return cls._summarize(
            p_samples, model="binomial-proportion",
            backend=f"pymc-{getattr(pm, '__version__', 'unknown')}",
            draws=draws, tune=tune, seed=seed, r_hat=r_hat, ess_bulk=ess_bulk,
            diag_note=diag_note,
            extra={"n_obs": 1, "successes": successes, "trials": trials},
        )
