"""CasADi nonlinear-optimization adapter (PHASE 3/6)."""

from __future__ import annotations

import math
from typing import Any, ClassVar

import numpy as np

from axiomize.limits import bounded_int
from axiomize.tools.base import ScientificTool

_MAX_ABS_INITIAL = 1e12


class CasadiTool(ScientificTool):
    name: ClassVar[str] = "casadi"
    capabilities: ClassVar[list[str]] = ["nonlinear_programming", "optimal_control"]

    @classmethod
    def _probe_version(cls) -> str:
        import importlib
        casadi = importlib.import_module("casadi")
        return str(casadi.__version__)

    def validate_input(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict) or "x0" not in payload:
            raise ValueError("casadi: payload needs 'x0'")
        if payload.get("problem") == "optimal_control":
            _optimal_control_params(payload)
            return
        if payload.get("problem") != "rosenbrock":
            raise ValueError("casadi: supported problems are 'rosenbrock' and 'optimal_control'")
        _validate_rosenbrock_x0(payload["x0"])

    def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.validate_input(payload)
        if payload.get("problem") == "optimal_control":
            start, horizon, target, steps, control_bound = _optimal_control_params(payload)
            return solve_optimal_control(
                start, horizon=horizon, target=target, steps=steps, control_bound=control_bound
            )
        return solve_rosenbrock(payload["x0"])


def _validate_rosenbrock_x0(x0: Any) -> list[float]:
    try:
        values = np.asarray(x0, dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("casadi: x0 must be a numeric length-2 array") from exc
    if values.ndim != 1 or values.size != 2:
        raise ValueError("casadi: Rosenbrock x0 must contain exactly two values")
    if not np.all(np.isfinite(values)) or np.any(np.abs(values) > _MAX_ABS_INITIAL):
        raise ValueError(f"casadi: x0 must be finite with |value| <= {_MAX_ABS_INITIAL:g}")
    return [float(values[0]), float(values[1])]


def solve_rosenbrock(x0: Any = (-1.2, 1.0)) -> dict[str, Any]:
    """Minimize the Rosenbrock function; optimum is (1, 1)."""
    import importlib
    start = _validate_rosenbrock_x0(x0)
    ca = importlib.import_module("casadi")

    x = ca.SX.sym("x", 2)
    f = (1 - x[0]) ** 2 + 100 * (x[1] - x[0] ** 2) ** 2
    solver = ca.nlpsol(
        "solver",
        "ipopt",
        {"x": x, "f": f},
        {
            "ipopt.print_level": 0,
            "ipopt.sb": "yes",
            "ipopt.max_iter": 10_000,
            "print_time": 0,
        },
    )
    result = solver(x0=start, lbx=[-1e12, -1e12], ubx=[1e12, 1e12])
    stats = solver.stats()
    values = [float(v) for v in result["x"].full().ravel()]
    objective = float(result["f"])
    if len(values) != 2 or not all(math.isfinite(v) for v in values) or not math.isfinite(objective):
        raise RuntimeError("casadi returned a non-finite or malformed result")
    return {
        "x": values,
        "objective": objective,
        "success": bool(stats.get("success", False)),
        "initial_x": start,
        "return_status": str(stats.get("return_status", "unknown")),
    }


def _validate_initial_state(x0: Any) -> list[float]:
    try:
        values = np.asarray(x0, dtype=float)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("casadi: optimal_control x0 must be a numeric [position, velocity] pair") from exc
    if values.ndim != 1 or values.size != 2:
        raise ValueError("casadi: optimal_control x0 must be a [position, velocity] pair")
    if not np.all(np.isfinite(values)) or np.any(np.abs(values) > _MAX_ABS_INITIAL):
        raise ValueError(f"casadi: optimal_control x0 must be finite with |value| <= {_MAX_ABS_INITIAL:g}")
    return [float(values[0]), float(values[1])]


def _finite_value(value: Any, name: str, *, positive: bool = False, maximum: float | None = None) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"casadi: {name} must be numeric") from exc
    if not math.isfinite(out) or (positive and out <= 0) or (maximum is not None and out > maximum):
        requirement = "finite and positive" if positive else "finite"
        if maximum is not None:
            requirement = f"{requirement} and at most {maximum:g}"
        raise ValueError(f"casadi: {name} must be {requirement}")
    return out


def _optimal_control_params(payload: dict[str, Any]) -> tuple[list[float], float, float, int, float]:
    start = _validate_initial_state(payload.get("x0"))
    horizon = _finite_value(payload.get("horizon", 1.0), "horizon", positive=True, maximum=1e6)
    target = _finite_value(payload.get("target", 1.0), "target")
    steps = bounded_int(payload.get("steps", 20), name="casadi.steps", minimum=2, maximum=200)
    control_bound = _finite_value(
        payload.get("control_bound", 10.0), "control_bound", positive=True, maximum=_MAX_ABS_INITIAL
    )
    return start, horizon, target, steps, control_bound


def solve_optimal_control(
    x0: Any = (0.0, 0.0),
    *,
    horizon: float = 1.0,
    target: float = 1.0,
    steps: int = 20,
    control_bound: float = 10.0,
) -> dict[str, Any]:
    """Minimum-control-energy double-integrator transcription.

    State [position, velocity], control u with |u| <= control_bound, exact
    discrete dynamics q[k+1] = q[k] + dt*v[k] + dt^2/2*u[k] and
    v[k+1] = v[k] + dt*u[k]; the terminal position is fixed at
    ``target`` and the running cost is sum(u_k^2) * dt.
    """
    import importlib

    start, horizon_v, target_v, steps_v, bound_v = _optimal_control_params(
        {"x0": x0, "horizon": horizon, "target": target, "steps": steps, "control_bound": control_bound}
    )
    ca = importlib.import_module("casadi")
    dt = horizon_v / steps_v
    q = ca.SX.sym("q", steps_v + 1)
    v = ca.SX.sym("v", steps_v + 1)
    u = ca.SX.sym("u", steps_v)
    constraints = []
    objective = 0
    for k in range(steps_v):
        constraints.append(q[k + 1] - (q[k] + dt * v[k] + 0.5 * dt * dt * u[k]))
        constraints.append(v[k + 1] - (v[k] + dt * u[k]))
        objective = objective + u[k] * u[k] * dt
    constraints.append(q[steps_v] - target_v)
    solver = ca.nlpsol(
        "solver",
        "ipopt",
        {"x": ca.vertcat(q, v, u), "f": objective, "g": ca.vertcat(*constraints)},
        {
            "ipopt.print_level": 0,
            "ipopt.sb": "yes",
            "ipopt.max_iter": 10_000,
            "print_time": 0,
        },
    )
    guess_q = [start[0] + (target_v - start[0]) * k / steps_v for k in range(steps_v + 1)]
    guess = guess_q + [start[1]] + [0.0] * steps_v + [0.0] * steps_v
    state_bound = _MAX_ABS_INITIAL
    lbx = [-state_bound] * (2 * (steps_v + 1)) + [-bound_v] * steps_v
    ubx = [state_bound] * (2 * (steps_v + 1)) + [bound_v] * steps_v
    result = solver(
        x0=guess, lbx=lbx, ubx=ubx,
        lbg=[0.0] * len(constraints), ubg=[0.0] * len(constraints),
    )
    stats = solver.stats()
    values = [float(v) for v in result["x"].full().ravel()]
    objective_value = float(result["f"])
    expected = 2 * (steps_v + 1) + steps_v
    if (
        len(values) != expected
        or not all(math.isfinite(v) for v in values)
        or not math.isfinite(objective_value)
    ):
        raise RuntimeError("casadi returned a non-finite or malformed result")
    return {
        "x": values[2 * (steps_v + 1):],
        "objective": objective_value,
        "success": bool(stats.get("success", False)),
        "initial_x": start,
        "return_status": str(stats.get("return_status", "unknown")),
        "final_position": values[steps_v],
        "final_velocity": values[2 * (steps_v + 1) - 1],
        "steps": steps_v,
        "horizon": horizon_v,
        "target": target_v,
    }
