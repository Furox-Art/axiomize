"""Config integers must be exact: int(10.9) silently changing a request is a defect."""

from __future__ import annotations

import pytest

from axiomize.application.surrogate_services import model_surrogate_service
from axiomize.general_engine import simulate_model
from axiomize.model_ir import ModelIR


def _model(payload: dict) -> ModelIR:
    return ModelIR.from_dict({"schema_version": "1.0", "domain": "general", **payload})


def _pde_model(grid_points: object) -> ModelIR:
    return _model({
        "name": "reaction-diffusion",
        "family": "pde",
        "variables": [{"name": "u", "initial": 1.0}],
        "parameters": [{"name": "k", "value": 0.5}],
        "equations": [{"target": "u", "expression": "-k*u", "kind": "derivative"}],
        "metadata": {
            "pde": {
                "grid_points": grid_points,
                "space_span": [0.0, 1.0],
                "diffusion": {"u": 0.1},
                "boundary_conditions": {
                    "u": {
                        "left": {"type": "neumann", "value": 0.0},
                        "right": {"type": "neumann", "value": 0.0},
                    }
                },
            }
        },
    })


def test_pde_grid_points_rejects_fractional_value() -> None:
    with pytest.raises(ValueError, match=r"pde\.grid_points must be an exact finite integer"):
        simulate_model(_pde_model(10.9), t_span=(0.0, 1.0), points=25)


def test_pde_grid_points_rejects_boolean() -> None:
    with pytest.raises(ValueError, match=r"pde\.grid_points must be an integer, not a boolean"):
        simulate_model(_pde_model(True), t_span=(0.0, 1.0), points=25)


def test_agent_count_rejects_fractional_value() -> None:
    model = _model({
        "name": "agent-decay",
        "family": "agent_based",
        "variables": [{"name": "x", "initial": 1.0, "bounds": [0.0, None]}],
        "parameters": [{"name": "k", "value": 0.5}],
        "equations": [{"target": "x", "expression": "-k*x", "kind": "derivative"}],
        "metadata": {"agents": {"count": 4.9, "noise_std": 0.0}},
    })
    with pytest.raises(ValueError, match="agent count must be an exact finite integer"):
        simulate_model(model, t_span=(0.0, 1.0), points=41, seed=7)


def test_bayesian_draws_rejects_fractional_value() -> None:
    model = _model({
        "name": "bayesian-line",
        "family": "bayesian",
        "variables": [{"name": "y", "role": "output", "initial": 0.0}],
        "parameters": [
            {"name": "a", "value": 0.5, "fit": True, "prior": {"dist": "normal", "mu": 0.0, "sigma": 3.0}},
        ],
        "equations": [{"target": "y", "expression": "a*x", "kind": "observation"}],
        "metadata": {
            "bayesian": {
                "data": {"x": [0.0, 1.0, 2.0, 3.0]},
                "observations": [0.0, 2.0, 4.0, 6.0],
                "mean_expression": "a*x",
                "sigma": 0.15,
                "draws": 500.9,
                "burn": 150,
                "proposal_scale": {"a": 0.08},
            }
        },
    })
    with pytest.raises(ValueError, match=r"bayesian\.draws"):
        simulate_model(model, seed=42, approve_heavy=True)


def test_multiphysics_max_iterations_rejects_fractional_value() -> None:
    source = _model({
        "name": "source",
        "family": "ode",
        "variables": [{"name": "x", "initial": 2.0}],
        "parameters": [],
        "equations": [{"target": "x", "expression": "0", "kind": "derivative"}],
    }).to_dict()
    target = _model({
        "name": "target",
        "family": "ode",
        "variables": [{"name": "y", "initial": 1.0}],
        "parameters": [{"name": "k", "value": 1.0}],
        "equations": [{"target": "y", "expression": "-k*y", "kind": "derivative"}],
    }).to_dict()
    coupled = _model({
        "name": "coupled-system",
        "family": "multiphysics",
        "variables": [{"name": "q", "initial": 0.0}],
        "parameters": [],
        "equations": [{"target": "q", "expression": "0", "kind": "coupling"}],
        "metadata": {
            "multiphysics": {
                "components": {"source": source, "target": target},
                "couplings": [
                    {
                        "from_component": "source",
                        "from_state": "x",
                        "to_component": "target",
                        "to_parameter": "k",
                        "reduction": "final",
                        "scale": 0.5,
                    }
                ],
                "tolerance": 1e-10,
                "max_iterations": 2.9,
            }
        },
    })
    with pytest.raises(ValueError, match=r"multiphysics\.max_iterations"):
        simulate_model(coupled, t_span=(0.0, 1.0), points=20, approve_heavy=True)


def test_surrogate_service_rejects_fractional_degree() -> None:
    with pytest.raises(ValueError, match="degree must be an exact finite integer"):
        model_surrogate_service({"mode": "fit", "degree": 1.9})


def test_surrogate_service_rejects_missing_seed() -> None:
    with pytest.raises(ValueError, match="seed must be an integer"):
        model_surrogate_service({"mode": "fit", "seed": None})
