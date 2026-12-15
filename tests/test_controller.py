"""Tests for ExperimentController.build_config().

Seam: build_config(form_values) → dict
Pure function — takes a flat dict of form field values (strings/bools),
returns the experiment config dict consumed by stimulus_worker.
"""
import os
import pytest

from src.ui.controller import ExperimentController


def _base_form() -> dict:
    """Minimal valid form values matching LoomingParadigm defaults."""
    return {
        "paradigm": "SingleLooming",
        "pattern": "Left-Right",
        "subject_id": "cricket_test_001",
        "iti_range": "60-90",
        "isi_range": "300-300",
        "serial_port": "mock",
        "screen_id": "1",
        "debug": True,
        "viewing_distance_cm": "30.0",
        "screen_width_cm": "53.0",
        "resolution": "3840, 1080",
    }


def test_build_config_returns_all_fixed_keys() -> None:
    cfg = ExperimentController.build_config(_base_form())
    expected_keys = {
        "Subject ID", "Session Number", "Total Sessions",
        "ITI Range (sec)", "ISI Range (sec)", "Experiment Pattern",
        "Paradigm Class", "Serial Port", "Stimulus Screen ID",
        "Debug Mode", "Viewing Distance (cm)", "Screen Width (cm)",
        "Screen Width (px)", "Screen Height (px)", "Sync Topology",
        "_output_dir",
    }
    assert expected_keys.issubset(cfg.keys())


def test_build_config_subject_id() -> None:
    form = _base_form()
    form["subject_id"] = "  my_cricket  "
    cfg = ExperimentController.build_config(form)
    assert cfg["Subject ID"] == "my_cricket"


def test_build_config_resolution_parsing() -> None:
    form = _base_form()
    form["resolution"] = "1920, 1080"
    cfg = ExperimentController.build_config(form)
    assert cfg["Screen Width (px)"] == 1920
    assert cfg["Screen Height (px)"] == 1080


def test_build_config_resolution_single_value() -> None:
    form = _base_form()
    form["resolution"] = "2560"
    cfg = ExperimentController.build_config(form)
    assert cfg["Screen Width (px)"] == 2560
    assert cfg["Screen Height (px)"] == 1080  # default


def test_build_config_manual_mode_sets_total_minus_one() -> None:
    form = _base_form()
    form["paradigm_params"] = {"Execution Mode": "Manual"}
    cfg = ExperimentController.build_config(form)
    assert cfg["Total Sessions"] == -1


def test_build_config_auto_mode_uses_session_total() -> None:
    form = _base_form()
    form["paradigm_params"] = {"Execution Mode": "Auto", "Total Sessions": 10}
    cfg = ExperimentController.build_config(form)
    assert cfg["Total Sessions"] == 10


def test_build_config_session_range_defaults_without_params() -> None:
    cfg = ExperimentController.build_config(_base_form())
    assert (cfg["Session Number"], cfg["Total Sessions"]) == (1, 2)


def test_session_range_is_declared_by_the_paradigm_schema() -> None:
    from src.models.paradigm import LoomingGridParadigm, OpeningEdgeProbeParadigm, PARADIGM_REGISTRY
    for cls in PARADIGM_REGISTRY.values():  # every paradigm exposes it, paradigm-declared keys win
        assert {"Session Number", "Total Sessions"} <= set(cls.get_full_schema())
    grid = LoomingGridParadigm.get_full_schema()
    assert (grid["Total Sessions"]["default"], grid["Total Sessions"]["max"], grid["Session Number"]["max"]) == (4, 4, 4)
    assert OpeningEdgeProbeParadigm.get_full_schema()["Total Sessions"]["default"] == 2
    grid_cfg = lambda params: ExperimentController.build_config(
        {**_base_form(), "paradigm": "LoomingGrid", "paradigm_params": params})
    # absent keys take the paradigm's declared defaults, not the base 1/2
    assert (lambda c: (c["Session Number"], c["Total Sessions"]))(grid_cfg({})) == (1, 4)
    # resume at 3 with the default Total 4 (or any larger Total) runs sessions 3..4
    for params in ({"Session Number": 3.0, "Total Sessions": 9}, {"Session Number": 3, "Total Sessions": 4}):
        c = grid_cfg(params)
        assert (c["Session Number"], c["Total Sessions"]) == (3, 2)
    c = grid_cfg({"Session Number": 4})
    assert (c["Session Number"], c["Total Sessions"]) == (4, 1)


def test_build_config_session_range_coerced_for_unknown_paradigm_and_bools() -> None:
    cfg = ExperimentController.build_config(
        {**_base_form(), "paradigm": "Nope", "paradigm_params": {"Session Number": None, "Total Sessions": "7"}})
    assert (cfg["Session Number"], cfg["Total Sessions"]) == (1, 7)
    cfg = ExperimentController.build_config({**_base_form(), "paradigm_params": {"Total Sessions": True}})
    assert cfg["Total Sessions"] == 2  # a bool is not a number: schema default


def test_build_config_merges_paradigm_params() -> None:
    form = _base_form()
    form["paradigm_params"] = {"Speed (deg/s)": 42.0, "Size (deg)": 10.0}
    cfg = ExperimentController.build_config(form)
    assert cfg["Speed (deg/s)"] == 42.0
    assert cfg["Size (deg)"] == 10.0


def test_build_config_output_dir_exists() -> None:
    cfg = ExperimentController.build_config(_base_form())
    assert os.path.isdir(cfg["_output_dir"])


def test_build_config_safe_int_fallback() -> None:
    form = _base_form()
    form["paradigm_params"] = {"Session Number": "not_a_number"}
    cfg = ExperimentController.build_config(form)
    assert cfg["Session Number"] == 1  # default fallback


def test_build_config_safe_float_fallback() -> None:
    form = _base_form()
    form["viewing_distance_cm"] = "bad"
    cfg = ExperimentController.build_config(form)
    assert cfg["Viewing Distance (cm)"] == 30.0  # default fallback


def test_safe_int_with_int_and_float() -> None:
    from src.ui.controller import _safe_int
    assert _safe_int(10, 1) == 10
    assert _safe_int(10.5, 1) == 10
    assert _safe_int("10", 1) == 10
    assert _safe_int("invalid", 1) == 1


def test_safe_int_nan_inf_fallback() -> None:
    """_safe_int must not crash on float('nan') or float('inf')."""
    from src.ui.controller import _safe_int
    assert _safe_int(float('nan'), 99) == 99
    assert _safe_int(float('inf'), 99) == 99
    assert _safe_int(float('-inf'), 99) == 99


def test_safe_int_bool_returns_default() -> None:
    """_safe_int should not coerce True/False to 1/0."""
    from src.ui.controller import _safe_int
    assert _safe_int(True, 42) == 42
    assert _safe_int(False, 42) == 42


def test_safe_float_with_various_inputs() -> None:
    """_safe_float must handle bool, nan, inf, valid string, invalid string."""
    from src.ui.controller import _safe_float
    assert _safe_float("3.14", 10.0) == 3.14
    assert _safe_float("invalid", 10.0) == 10.0
    assert _safe_float(True, 10.0) == 10.0
    assert _safe_float(False, 10.0) == 10.0
    assert _safe_float(float('nan'), 10.0) == 10.0
    assert _safe_float(float('inf'), 10.0) == 10.0
    assert _safe_float(float('-inf'), 10.0) == 10.0


def test_coerce_params_nan_and_inf() -> None:
    from src.ui.controller import _coerce_params
    schema = {
        "int_param": {"type": "int", "default": 10, "min": 0, "max": 100},
        "float_param": {"type": "float", "default": 5.5, "min": 0.0, "max": 50.0},
    }
    params = {
        "int_param": float("nan"),
        "float_param": float("inf"),
    }
    res = _coerce_params(params, schema)
    assert res["int_param"] == 10
    assert res["float_param"] == 5.5


def test_global_poll_terminal_status_protection(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.ui.app import _global_poll, controller, state

    # Reset controller & state
    controller.terminal_status = "worker_done"
    controller.terminal_error = ""
    state.worker_died = True
    state.worker_status = "worker_done"

    # Mock poll_telemetry returning no new terminal event, but worker_died = True
    monkeypatch.setattr(controller, "poll_telemetry", lambda: {
        "telemetry": None, "verdicts": [], "terminal": None, "worker_died": True
    })
    monkeypatch.setattr(controller, "cleanup_worker", lambda: None)

    _global_poll()

    # Existing worker_done should be preserved, not overwritten with worker_error
    assert controller.terminal_status == "worker_done"
    assert state.worker_status == "worker_done"


def test_global_poll_terminal_before_worker_died(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.ui.app import _global_poll, controller, state

    controller.terminal_status = None
    controller.terminal_error = ""
    state.worker_died = False
    state.worker_status = "idle"

    # Step 1: terminal event received while worker process is still alive
    monkeypatch.setattr(controller, "poll_telemetry", lambda: {
        "telemetry": None, "verdicts": [],
        "terminal": {"action": "worker_done", "error": ""},
        "worker_died": False,
    })
    _global_poll()

    assert controller.terminal_status == "worker_done"
    assert state.worker_status == "worker_done"

    # Step 2: Next poll tick — terminal event is None, worker_died becomes True
    monkeypatch.setattr(controller, "poll_telemetry", lambda: {
        "telemetry": None, "verdicts": [], "terminal": None, "worker_died": True
    })
    monkeypatch.setattr(controller, "cleanup_worker", lambda: None)
    _global_poll()

    assert controller.terminal_status == "worker_done"
    assert state.worker_status == "worker_done"



