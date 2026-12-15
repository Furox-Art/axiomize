"""Dispatch-expansion tests: SymPy/SciPy actions, CasADi control, CVXPY LP/LSQ."""

from __future__ import annotations

import math
import sys
import types

import pytest

from axiomize.tools.numerical.scipy_tool import SciPyTool
from axiomize.tools.optimization import casadi_tool
from axiomize.tools.symbolic.sympy_tool import SymPyTool


def test_sympy_jacobian_action():
    result = SymPyTool().execute(
        {"action": "jacobian", "expressions": ["x*y", "x+y"], "variables": ["x", "y"]}
    )
    assert result["result"] == [["y", "x"], ["1", "1"]]


def test_sympy_analytic_final_size_action():
    result = SymPyTool().execute({"action": "analytic_final_size", "r0": 2.0})
    value = result["result"]
    assert 0.79 < value < 0.80
    assert value == pytest.approx(1 - math.exp(-2.0 * value), abs=1e-10)


def test_sympy_singularities_action():
    tool = SymPyTool()
    assert tool.execute({"action": "singularities", "expression": "1/(x-2)", "variable": "x"}) == {
        "result": ["2"]
    }
    assert tool.execute({"action": "singularities", "expression": "x+1", "variable": "x"}) == {
        "result": []
    }


def test_sympy_validate_new_action_payloads():
    tool = SymPyTool()
    with pytest.raises(ValueError, match="jacobian needs"):
        tool.validate_input({"action": "jacobian", "expressions": ["x"]})
    with pytest.raises(ValueError, match="analytic_final_size needs"):
        tool.validate_input({"action": "analytic_final_size"})
    with pytest.raises(ValueError, match="r0 must be"):
        tool.validate_input({"action": "analytic_final_size", "r0": "abc"})
    with pytest.raises(ValueError, match="r0 must be"):
        tool.validate_input({"action": "analytic_final_size", "r0": -1.0})


def test_scipy_final_size_action():
    result = SciPyTool().execute({"action": "final_size", "beta": 0.3, "gamma": 0.1})
    assert result["final_size"] == pytest.approx(0.9405, abs=1e-3)


def test_scipy_root_find_action():
    result = SciPyTool().execute({"action": "root_find", "beta": 0.3, "gamma": 0.1})
    assert result["root"] == pytest.approx(0.9405, abs=1e-3)
    assert result["final_size"] == pytest.approx(result["root"])
    assert result["equation"] == "sir_final_size"
    assert result["method"] == "brentq"
    with pytest.raises(ValueError, match="root_find needs"):
        SciPyTool().execute({"action": "root_find", "beta": 0.3})


def test_scipy_solver_agreement_action():
    result = SciPyTool().execute(
        {
            "action": "solver_agreement",
            "beta": 0.3,
            "gamma": 0.1,
            "I0": 10,
            "N": 1000,
            "methods": ["RK45", "DOP853"],
        }
    )
    assert result["agreement"] is True
    assert result["diff"] < 1e-3
    assert result["methods"] == ["RK45", "DOP853"]


def test_scipy_new_action_validation():
    tool = SciPyTool()
    with pytest.raises(ValueError, match="final_size needs"):
        tool.execute({"action": "final_size", "beta": 0.3})
    with pytest.raises(ValueError, match="solver_agreement needs"):
        tool.execute({"action": "solver_agreement", "beta": 0.3, "gamma": 0.1})
    with pytest.raises(ValueError, match="exactly two allowed"):
        tool.execute(
            {
                "action": "solver_agreement",
                "beta": 0.3,
                "gamma": 0.1,
                "N": 1000,
                "methods": ["RK45"],
            }
        )
    with pytest.raises(ValueError, match="tolerance must be"):
        tool.execute(
            {
                "action": "solver_agreement",
                "beta": 0.3,
                "gamma": 0.1,
                "N": 1000,
                "tolerance": "wide",
            }
        )
    with pytest.raises(ValueError, match="tolerance must be"):
        tool.execute(
            {
                "action": "solver_agreement",
                "beta": 0.3,
                "gamma": 0.1,
                "N": 1000,
                "tolerance": 0,
            }
        )
    with pytest.raises(ValueError, match="unknown action"):
        tool.execute({"action": "bogus"})


def test_casadi_optimal_control_reaches_target():
    pytest.importorskip("casadi")
    result = casadi_tool.solve_optimal_control((0.0, 0.0), target=1.0, steps=20)
    assert result["success"] is True
    assert result["final_position"] == pytest.approx(1.0, abs=1e-6)
    assert len(result["x"]) == 20


def test_casadi_optimal_control_via_tool():
    pytest.importorskip("casadi")
    result = casadi_tool.CasadiTool().execute(
        {"problem": "optimal_control", "x0": [0.0, 0.0], "target": 0.5, "steps": 10}
    )
    assert result["final_position"] == pytest.approx(0.5, abs=1e-6)


def test_casadi_optimal_control_validation():
    tool = casadi_tool.CasadiTool()
    with pytest.raises(ValueError, match="finite and positive"):
        tool.validate_input(
            {"problem": "optimal_control", "x0": [0.0, 0.0], "horizon": 0}
        )
    with pytest.raises(ValueError, match="must be finite"):
        tool.validate_input(
            {"problem": "optimal_control", "x0": [0.0, 0.0], "target": float("inf")}
        )
    with pytest.raises(ValueError, match="not a boolean"):
        tool.validate_input(
            {"problem": "optimal_control", "x0": [0.0, 0.0], "steps": True}
        )
    with pytest.raises(ValueError, match="control_bound"):
        tool.validate_input(
            {"problem": "optimal_control", "x0": [0.0, 0.0], "control_bound": -1}
        )
    with pytest.raises(ValueError, match="horizon must be numeric"):
        tool.validate_input(
            {"problem": "optimal_control", "x0": [0.0, 0.0], "horizon": "wide"}
        )
    with pytest.raises(ValueError, match="optimal_control x0"):
        tool.validate_input({"problem": "optimal_control", "x0": [0.0]})
    with pytest.raises(ValueError, match="optimal_control x0"):
        tool.validate_input({"problem": "optimal_control", "x0": ["a", "b"]})
    with pytest.raises(ValueError, match="optimal_control x0"):
        tool.validate_input({"problem": "optimal_control", "x0": [1e13, 0.0]})


class _FakeCasadiExpression:
    def __getitem__(self, index):
        return self

    def __pow__(self, exponent):
        return self

    def __mul__(self, other):
        return self

    def __rmul__(self, other):
        return self

    def __add__(self, other):
        return self

    def __radd__(self, other):
        return self

    def __sub__(self, other):
        return self

    def __rsub__(self, other):
        return self


class _FakeCasadiMatrix:
    def __init__(self, values):
        self._values = values

    def full(self):
        return self

    def ravel(self):
        return self._values


class _FakeCasadiSolver:
    def __call__(self, **kwargs):
        return {"x": _FakeCasadiMatrix([0.5]), "f": 0.0}

    def stats(self):
        return {"success": True, "return_status": "Solve_Succeeded"}


def test_casadi_optimal_control_malformed_result(monkeypatch):
    fake = types.ModuleType("casadi")
    fake.SX = types.SimpleNamespace(sym=lambda name, size: _FakeCasadiExpression())
    fake.vertcat = lambda *args: _FakeCasadiExpression()
    fake.nlpsol = lambda *args, **kwargs: _FakeCasadiSolver()
    monkeypatch.setitem(sys.modules, "casadi", fake)
    with pytest.raises(RuntimeError, match="non-finite or malformed"):
        casadi_tool.solve_optimal_control((0.0, 0.0), steps=4)


def test_cvxpy_linear_program_and_lsq_actions():
    pytest.importorskip("cvxpy")
    from axiomize.tools.optimization.cvxpy_tool import CvxpyTool

    tool = CvxpyTool()
    lp = tool.execute(
        {
            "action": "linear_program",
            "c": [1.0, 1.0],
            "G": [[-1.0, 0.0], [0.0, -1.0]],
            "h": [-1.0, -1.0],
        }
    )
    assert lp["x"] == pytest.approx([1.0, 1.0], abs=1e-6)
    lsq = tool.execute(
        {"action": "constrained_lsq", "A": [[1.0], [1.0]], "b": [1.0, 1.0]}
    )
    assert lsq["x"] == pytest.approx([1.0], abs=1e-6)
    assert lsq["lsq_objective"] == pytest.approx(0.0, abs=1e-12)


def test_cvxpy_new_action_validation():
    from axiomize.tools.optimization.cvxpy_tool import CvxpyTool, _validated_lp, _validated_lsq

    tool = CvxpyTool()
    with pytest.raises(ValueError, match="linear_program needs"):
        tool.validate_input({"action": "linear_program"})
    with pytest.raises(ValueError, match="constrained_lsq needs"):
        tool.validate_input({"action": "constrained_lsq", "A": [[1.0]]})
    with pytest.raises(ValueError, match="unknown action"):
        tool.validate_input({"action": "bogus", "P": [[1.0]], "q": [1.0]})
    with pytest.raises(ValueError, match="c must be a 1D array"):
        _validated_lp([])
    with pytest.raises(ValueError, match="c must contain only finite"):
        _validated_lp([float("nan")])
    with pytest.raises(ValueError, match="c must be a numeric 1D array"):
        _validated_lp("wide")
    with pytest.raises(ValueError, match="A and b must be numeric"):
        _validated_lsq([["x"]], [1.0])
    with pytest.raises(ValueError, match="A must be a 2D matrix"):
        _validated_lsq([1.0, 2.0], [1.0, 2.0])
    with pytest.raises(ValueError, match="one value per row"):
        _validated_lsq([[1.0], [1.0]], [1.0])
    with pytest.raises(ValueError, match="only finite values"):
        _validated_lsq([[float("inf")]], [1.0])
