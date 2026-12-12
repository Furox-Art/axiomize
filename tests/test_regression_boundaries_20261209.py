"""Regression tests for boundary hardening (2026-12-09).

Confirmed escapes covered: TypeError/IndexError from malformed typed
fields escaping REST/MCP invalid-params handling, deep-JSON
RecursionError, CLI main() tracebacks, non-finite serialization
crashes, sibling-tool exit-code/plot errors, and partial bundle/run
writes on error paths.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from axiomize import cli as axiomize_cli
from axiomize.application import services
from axiomize.application.advanced_services import model_numerical_verification_service
from axiomize.application.general_services import model_simulate_service
from axiomize.application.surrogate_services import model_surrogate_service
from axiomize.limits import MAX_RUN_JSON_BYTES
from axiomize.runs.bundle import import_run
from axiomize.runs.state import RunState, _read_json_bounded
from axiomize.server import mcp_server

ROOT = Path(__file__).resolve().parents[1]
BIG = MAX_RUN_JSON_BYTES + 1024
DEEP = b"[" * 60000 + b"]" * 60000

DECAY = {
    "schema_version": "1.0", "domain": "physics", "name": "bounded-decay",
    "family": "ode", "independent_variable": "t", "independent_unit": "day",
    "variables": [{"name": "x", "unit": "dimensionless", "initial": 1.0, "bounds": [0.0, None]}],
    "parameters": [{"name": "k", "unit": "1/day", "value": 0.5, "bounds": [0.0, 2.0]}],
    "equations": [{"target": "x", "expression": "-k*x", "kind": "derivative"}],
    "constraints": [], "assumptions": ["first-order ODE"],
}


def _patch_stat_size(monkeypatch, name: str) -> None:
    real_stat = Path.stat

    def fake_stat(self, *, follow_symlinks=True):
        result = real_stat(self, follow_symlinks=follow_symlinks)
        if follow_symlinks and self.name == name:
            return SimpleNamespace(st_size=0)
        return result

    monkeypatch.setattr(Path, "stat", fake_stat)


# ---------------------------------------------------------------- typed fields

def test_surrogate_evaluate_rejects_non_numeric_inputs() -> None:
    with pytest.raises(ValueError, match="must be a finite number"):
        model_surrogate_service(
            {"mode": "evaluate", "surrogate": {}, "inputs": {"x": []}}
        )
    with pytest.raises(ValueError, match="must be a finite number"):
        model_surrogate_service(
            {"mode": "evaluate", "surrogate": {}, "inputs": {"x": True}}
        )


def test_surrogate_evaluate_rejects_nonfinite_inputs() -> None:
    with pytest.raises(ValueError, match="must be a finite number"):
        model_surrogate_service(
            {"mode": "evaluate", "surrogate": {}, "inputs": {"x": float("inf")}}
        )


def test_surrogate_fit_rejects_bool_holdout() -> None:
    with pytest.raises(ValueError, match="holdout_fraction"):
        model_surrogate_service({
            "mode": "fit",
            "training_data": {"inputs": {"x": [1.0, 2.0]}, "outputs": {"y": [1.0, 2.0]}},
            "holdout_fraction": True,
        })


def test_seed_fields_use_bounded_int() -> None:
    with pytest.raises(ValueError, match="seed"):
        model_simulate_service({"model": DECAY, "seed": [], "points": 12})
    with pytest.raises(ValueError, match="seed"):
        model_simulate_service({"model": DECAY, "seed": None, "points": 12})
    with pytest.raises(ValueError, match="seed"):
        model_numerical_verification_service({"model": DECAY, "seed": float("inf")})


def test_falsify_service_validates_shapes() -> None:
    with pytest.raises(ValueError, match="falsifiers"):
        services.falsify_service({"falsifiers": [123], "observations": {}})
    with pytest.raises(ValueError, match="falsifiers"):
        services.falsify_service(
            {"falsifiers": [{"name": "a", "threshold": 1.0}], "observations": {}}
        )
    with pytest.raises(ValueError, match="observations"):
        services.falsify_service(
            {"falsifiers": [], "observations": [1, 2]}
        )


def test_mcp_fit_model_non_numeric_or_nonfinite_is_invalid_params() -> None:
    for bad_n in ("x", float("inf")):
        response = mcp_server.handle_message({
            "jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {"name": "axiomize.fit_model",
                       "arguments": {"model": "sir", "N": bad_n, "t": [1, 2], "y": [3, 4]}},
        })
        assert response["error"]["code"] == -32602


def test_compare_manifest_caps_and_deep_json(tmp_path, monkeypatch) -> None:
    from axiomize.runs import compare as runs_compare

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "manifest.json").write_bytes(DEEP)
    with pytest.raises(ValueError, match="nesting too deep"):
        runs_compare._load_manifest(run_dir)
    monkeypatch.setattr(runs_compare, "MAX_RUN_JSON_BYTES", 64)
    (run_dir / "manifest.json").write_bytes(b"x" * 500)
    with pytest.raises(ValueError, match="exceeds hard size limit"):
        runs_compare._load_manifest(run_dir)


def test_scores_from_run_rejects_nonfinite_scores() -> None:
    from axiomize.visualization.mcp_charts import _scores_from_run

    run = RunState(sensitivity_results={"beta": float("inf")})
    with pytest.raises(ValueError, match="must be finite"):
        _scores_from_run(run)


def test_scs_adapter_probe_tolerates_broken_find_spec(monkeypatch) -> None:
    import importlib.util

    from axiomize.integrations import scs_adapter

    def boom(_name):
        raise ValueError("parent package broken")

    monkeypatch.setattr(importlib.util, "find_spec", boom)
    assert scs_adapter._spec_available("cds") is False


def test_mcp_fit_model_empty_series_is_invalid_params() -> None:
    response = mcp_server.handle_message({
        "jsonrpc": "2.0", "id": 7, "method": "tools/call",
        "params": {"name": "axiomize.fit_model",
                   "arguments": {"model": "sir", "N": 1000, "t": [], "y": []}},
    })
    assert response["error"]["code"] == -32602


# ---------------------------------------------------------------- deep JSON

def test_deep_json_bounded_read_is_value_error(tmp_path, monkeypatch) -> None:
    path = tmp_path / "run.json"
    path.write_bytes(DEEP)
    _patch_stat_size(monkeypatch, "run.json")
    with pytest.raises(ValueError, match="invalid run-state JSON|must contain a JSON object"):
        _read_json_bounded(path)

    big = tmp_path / "big.json"
    big.write_bytes(b"x" * BIG)
    _patch_stat_size(monkeypatch, "big.json")
    with pytest.raises(ValueError, match="exceeds hard size limit"):
        _read_json_bounded(big)


def test_deep_json_cli_load_object_is_value_error(tmp_path) -> None:
    path = tmp_path / "input.json"
    path.write_bytes(DEEP)
    with pytest.raises(ValueError, match="nesting too deep|must contain a JSON object"):
        axiomize_cli._load_object(str(path))


def test_mcp_stdio_survives_deep_frame(monkeypatch) -> None:
    ping = b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
    monkeypatch.setattr(
        mcp_server.sys, "stdin",
        SimpleNamespace(buffer=io.BytesIO(DEEP + b"\n" + ping)),
    )
    out = io.StringIO()
    monkeypatch.setattr(mcp_server.sys, "stdout", out)
    mcp_server.serve_stdio(run_root=".")
    lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
    assert lines[0]["error"]["code"] == -32700
    assert lines[1]["result"] == {}


# ---------------------------------------------------------------- CLI entry

def test_cli_main_missing_input_file_is_clean_error(tmp_path, capsys) -> None:
    rc = axiomize_cli.main(
        ["intake", "some idea", "--context-json", str(tmp_path / "missing.json")]
    )
    assert rc == 2
    assert "Traceback" not in capsys.readouterr().err


def test_dump_creates_parent_dirs_and_converts_nonfinite(tmp_path) -> None:
    target = tmp_path / "a" / "b" / "out.json"
    assert axiomize_cli._dump({"x": float("inf")}, str(target)) == 0
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload == {"x": "Infinity"}


# ---------------------------------------------------------------- run-state writes

def test_run_save_converts_nonfinite_and_keeps_valid_json(tmp_path) -> None:
    run_dir = tmp_path / "run1"
    RunState(results={"x": float("nan")}).save(run_dir)
    text = (run_dir / "run.json").read_text(encoding="utf-8")
    payload = json.loads(text)  # bare NaN token would load as float nan
    assert payload["results"]["x"] == "NaN"


def test_run_save_refuses_when_manifest_is_directory(tmp_path) -> None:
    run_dir = tmp_path / "run1"
    RunState(results={"x": 1}).save(run_dir)
    before = (run_dir / "run.json").read_bytes()
    (run_dir / "manifest.json").unlink()
    (run_dir / "manifest.json").mkdir()
    with pytest.raises(ValueError, match="manifest"):
        RunState(results={"x": 2}).save(run_dir)
    assert (run_dir / "run.json").read_bytes() == before


def test_bundle_import_cannot_escape_through_preexisting_symlink(tmp_path) -> None:
    dest = tmp_path / "dest"
    outside = tmp_path / "outside"
    dest.mkdir()
    outside.mkdir()
    try:
        (dest / "sub").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation unavailable on this platform")
    bundle = tmp_path / "bundle.zip"
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr("sub/pwned.txt", "pwned")
        archive.writestr("run.json", "{}")
    with pytest.raises(ValueError, match="outside"):
        import_run(bundle, dest)
    assert not (outside / "pwned.txt").exists()


def test_bundle_import_leaves_dest_untouched_on_corrupt_member(tmp_path) -> None:
    bundle = tmp_path / "bundle.zip"
    with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_STORED) as archive:
        archive.writestr("first.txt", "a" * 4096)
        archive.writestr("second.txt", "b" * 4096)
        archive.writestr("run.json", "{}")
    data = bytearray(bundle.read_bytes())
    # Corrupt the stored payload of the second entry (flip bytes well
    # inside its data region so its CRC no longer matches).
    marker = data.find(b"b" * 64)
    assert marker != -1
    for i in range(marker, marker + 64):
        data[i] ^= 0xFF
    bundle.write_bytes(bytes(data))
    dest = tmp_path / "dest"
    with pytest.raises(zipfile.BadZipFile):
        import_run(bundle, dest)
    assert not (dest / "first.txt").exists()
    assert not (dest / "second.txt").exists()


# ---------------------------------------------------------------- sibling tools

def _run_tool(script: Path, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True, text=True, timeout=180, check=False, env=env,
    )


def test_report_to_latex_pdf_unavailable_is_nonzero(tmp_path) -> None:
    src = tmp_path / "report.md"
    src.write_text("# Report\n\nBody.\n", encoding="utf-8")
    result = _run_tool(
        ROOT / "skills" / "axiomize" / "tools" / "report_to_latex.py",
        "--input", str(src), "--output", str(tmp_path / "out.tex"), "--pdf",
        env_extra={"PATH": ""},
    )
    assert result.returncode != 0
    assert "Traceback" not in result.stderr


def test_report_to_latex_missing_input_is_clean_error(tmp_path) -> None:
    result = _run_tool(
        ROOT / "skills" / "axiomize" / "tools" / "report_to_latex.py",
        "--input", str(tmp_path / "missing.md"), "--output", str(tmp_path / "out.tex"),
    )
    assert result.returncode != 0
    assert "Traceback" not in result.stderr


def test_validate_plot_missing_directory_is_clean_error(tmp_path) -> None:
    result = _run_tool(
        ROOT / "skills" / "axiomize" / "tools" / "validate.py",
        "--model", "sir", "--runs", "2",
        "--plot", str(tmp_path / "missing" / "out.png"),
    )
    assert result.returncode != 0
    assert "Traceback" not in result.stderr


def test_fit_json_mode_survives_plot_failure(tmp_path) -> None:
    data = tmp_path / "data.csv"
    rows = "\n".join(
        f"{i},{1.0 / (1.0 + 2.718281828 ** (-(i - 5)))}" for i in range(21)
    )
    data.write_text(f"t,y\n{rows}\n", encoding="utf-8")
    result = _run_tool(
        ROOT / "skills" / "axiomize" / "tools" / "fit.py",
        "--model", "logistic", "--data", str(data), "--json",
        "--plot", str(tmp_path / "missing" / "out.png"),
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["model"] == "logistic"
