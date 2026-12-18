"""Tests for AppState.apply() — telemetry event consumer.

Seam: AppState.apply(poll_result) → updates reactive state fields
"""
import pytest

from src.ui.state import AppState


def test_apply_telemetry_updates_phase() -> None:
    s = AppState()
    s.apply({"telemetry": {"action": "telemetry", "phase": "ITI", "ui_color": "cyan",
             "session_num": 1, "trial_idx": 2, "total_trials": 10,
             "ui_metrics": {"pos_x": 1.0, "pos_y": 2.0, "k_angle": 45.0}},
             "verdicts": [], "terminal": None, "worker_died": False})
    assert s.phase == "ITI"
    assert s.ui_color == "cyan"
    assert s.session_num == 1
    assert s.trial_idx == 2


def test_apply_verdict_appends() -> None:
    s = AppState()
    s.apply({"telemetry": None, "terminal": None, "worker_died": False,
             "verdicts": [{"action": "trial_verdict", "trial_idx": 1,
                           "response": "escape", "cum_disp": 20.0,
                           "cum_dz": 5.0, "peak_speed": 40.0, "side": "L"}]})
    assert len(s.verdict_history) == 1
    assert s.verdict_history[0]["response"] == "escape"


def test_apply_verdict_counts() -> None:
    s = AppState()
    s.apply({"telemetry": None, "terminal": None, "worker_died": False,
             "verdicts": [
                 {"response": "escape"},
                 {"response": "startle"},
                 {"response": "no_response"},
                 {"response": "escape"},
             ]})
    assert s.verdict_counts == {"escape": 2, "startle": 1, "no_response": 1}


def test_apply_terminal_done() -> None:
    s = AppState()
    s.apply({"telemetry": None, "verdicts": [], "worker_died": False,
             "terminal": {"action": "worker_done"}})
    assert s.worker_status == "worker_done"
    assert s.worker_error == ""


def test_apply_terminal_error() -> None:
    s = AppState()
    s.apply({"telemetry": None, "verdicts": [], "worker_died": False,
             "terminal": {"action": "worker_error", "error": "Serial timeout"}})
    assert s.worker_status == "worker_error"
    assert s.worker_error == "Serial timeout"


def test_apply_worker_died() -> None:
    s = AppState()
    s.apply({"telemetry": None, "verdicts": [], "terminal": None,
             "worker_died": True})
    assert s.worker_died is True


def test_apply_session_change_retains_prior_sessions_in_run() -> None:
    s = AppState()
    s.apply({"telemetry": {"action": "telemetry", "phase": "ITI",
             "session_num": 1, "ui_metrics": {}},
             "verdicts": [{"trial_idx": 1, "response": "escape", "condition": "V120"}],
             "terminal": None, "worker_died": False})
    v_after_s1 = s.verdict_version
    # Session changes: S1 verdicts stay archived, S2 bucket registers immediately
    s.apply({"telemetry": {"action": "telemetry", "phase": "ITI",
             "session_num": 2, "ui_metrics": {}},
             "verdicts": [], "terminal": None, "worker_died": False})
    assert s.active_session == 2
    assert s.verdict_sessions == [1, 2]
    assert s.verdict_version > v_after_s1
    assert len(s.get_verdicts(1)) == 1
    assert s.get_verdicts(1)[0]["condition"] == "V120"
    assert s.get_verdicts(2) == []
    assert s.get_verdict_counts(1) == {"escape": 1, "startle": 0, "no_response": 0}
    assert s.get_verdict_counts(2) == {"escape": 0, "startle": 0, "no_response": 0}

    s.apply({"telemetry": None, "terminal": None, "worker_died": False,
             "verdicts": [{"session_num": 2, "trial_idx": 1, "response": "startle"}]})
    assert len(s.get_verdicts(2)) == 1
    assert s.get_verdicts(2)[0]["condition"] == "—"
    assert len(s.get_verdicts("all")) == 2
    assert s.get_verdict_counts("all") == {"escape": 1, "startle": 1, "no_response": 0}
    # Backward-compatible Run-wide views
    assert len(s.verdict_history) == 2
    assert s.verdict_counts == {"escape": 1, "startle": 1, "no_response": 0}


def test_pre_session_telemetry_does_not_create_session_zero() -> None:
    s = AppState()
    for raw_sess in (0, -1, "—", None, "bad", True):
        s.apply({"telemetry": {"action": "telemetry", "phase": "Adaptation",
                 "session_num": raw_sess, "ui_metrics": {}},
                 "verdicts": [], "terminal": None, "worker_died": False})
    assert s.active_session is None
    assert s.verdict_sessions == []


def test_verdict_without_session_num_uses_active_session_or_1() -> None:
    s = AppState()
    s.apply({"telemetry": None, "terminal": None, "worker_died": False,
             "verdicts": [{"trial_idx": 1, "response": "no_response"}]})
    assert s.verdict_sessions == [1]
    assert s.get_verdicts(1)[0]["session_num"] == 1
    assert s.get_verdicts(1)[0]["condition"] == "—"


def test_reset_advances_run_id_and_monotonic_verdict_version() -> None:
    s = AppState()
    r0, v0 = s.run_id, s.verdict_version
    s.apply({"telemetry": {"action": "telemetry", "phase": "ITI",
             "session_num": 3, "ui_metrics": {}},
             "verdicts": [{"session_num": 3, "trial_idx": 1, "response": "escape"}],
             "terminal": None, "worker_died": False})
    v1 = s.verdict_version
    s.reset()
    assert s.run_id == r0 + 1
    assert s.verdict_version > v1 > v0
    assert s.active_session is None
    assert s.verdict_sessions == []
    assert s.get_verdicts("all") == []
    assert s.get_verdict_counts("all") == {"escape": 0, "startle": 0, "no_response": 0}


def test_apply_trajectory_updates() -> None:
    s = AppState()
    s.apply({"telemetry": {"action": "telemetry", "phase": "Kinematic",
             "ui_metrics": {"pos_x": 5.0, "pos_y": 10.0, "k_angle": 30.0,
                            "k_turn_speed": 2.5, "k_disp": 7.0}},
             "verdicts": [], "terminal": None, "worker_died": False})
    assert len(s.trail_points) == 1
    assert s.trail_points[0] == (5.0, 10.0)
    assert s.trail_angle == 30.0
    assert s.kinematic["k_angle"] == 30.0


def test_apply_trajectory_monotonic_bbox() -> None:
    s = AppState()
    for x, y in [(0, 0), (10, 10), (5, 5)]:
        s.apply({"telemetry": {"action": "telemetry", "phase": "Kinematic",
                 "ui_metrics": {"pos_x": float(x), "pos_y": float(y)}},
                 "verdicts": [], "terminal": None, "worker_died": False})
    assert s.trail_bbox == (0.0, 10.0, 0.0, 10.0)  # never shrinks


def test_reset_clears_all() -> None:
    s = AppState()
    s.apply({"telemetry": {"action": "telemetry", "phase": "ITI",
             "session_num": 1, "ui_metrics": {"pos_x": 1.0, "pos_y": 2.0}},
             "verdicts": [{"response": "escape"}],
             "terminal": None, "worker_died": False})
    s.reset()
    assert s.phase == "IDLE"
    assert len(s.trail_points) == 0
    assert len(s.verdict_history) == 0
    assert s.worker_status == "idle"


def test_apply_telemetry_handles_none_ui_metrics() -> None:
    s = AppState()
    s.apply({"telemetry": {"action": "telemetry", "phase": "ITI", "ui_metrics": None},
             "verdicts": [], "terminal": None, "worker_died": False})
    assert s.hardware_metrics == {}
    assert s.trail_angle == 0.0
