"""qc_session --mode orig / ex / ex2 on synthetic recordings: mode mismatch, per-session protocol,
pure-wind pulse checks, and single-session hardware PASS vs animal incomplete.

Run: python -m pytest tests/test_qc_session.py
"""
import json
import random
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import qc_session
from src.models.paradigm import (
    LV_GRID_PATTERN,
    LoomingGridParadigm,
    LoomingParadigm,
    OpeningEdgeProbeParadigm,
    PROBE_FAR_PATTERN,
    PROBE_PATTERN,
)


def _probe_session(sess: int, pattern: str = PROBE_PATTERN, subject: str = "cricket_021") -> list:
    para = OpeningEdgeProbeParadigm(config={"Subject ID": subject, "Session Number": sess, "Total Sessions": 1})
    return para.generate_trials(pattern)


def _grid(n: int = 4) -> list:
    para = LoomingGridParadigm(config={"Subject ID": "cricket_007", "Session Number": 1, "Total Sessions": n})
    return [para.generate_trials(LV_GRID_PATTERN) for _ in range(n)]


def _orig(pattern: str) -> list:
    return LoomingParadigm(config={"Random Seed": "1"}).generate_trials(pattern)


def _write(folder: Path, sess: int, trials: list, subject: str = "cricket_007",
           bw_delay_ms: int | None = None, no_pulse: tuple = (), queued: bool = True) -> tuple:
    """Clean recording: wind lands on its nominal delay; bw_delay_ms overrides pure-wind delivery."""
    rng = np.random.default_rng(sess)
    ev, kin, t = [], [], 0.0
    for k, tr in enumerate(trials):
        gid = sess * 100 + k
        lead = qc_session._lead_ms(tr.get("lv_ratio_ms") or 120)
        ev.append(("trial_start", t, gid, json.dumps(tr)))
        delay = None
        if tr["type"] == "looming_wind":
            delay = lead + tr["target_ttc_ms"]
        elif tr["type"] == "baseline_wind":
            delay = qc_session.PROBE_BW_DELAYS.get(tr.get("condition"), lead)
        if delay is not None and queued:
            ev.append(("wind_cmd_queued", t, gid, json.dumps({"delay_ms": delay})))
        if tr["type"] == "baseline_wind" and bw_delay_ms is not None:
            delay = bw_delay_ms
        if tr["type"] != "baseline_wind":
            for name, dt in (("Looming", 0.0), ("Collision_TTC0", lead / 1000),
                             ("PostStimulus", lead / 1000 + 1), ("PostStimulus_End", lead / 1000 + 2.5)):
                ev.append(("phase_transition", t + dt, gid, json.dumps({"to_phase": name})))
        win = lead / 1000 + 3.0
        ev.append(("trial_stop", t + win, gid, ""))
        ev.append(("trial_verdict", t + win, gid, json.dumps({"response": "escape"})))
        ts = t + np.arange(0, win, 0.005)
        on = t + (delay or 0) / 1000
        wind = (delay is not None) & (ts >= on) & (ts < on + 0.2) & (k not in no_pulse)
        d = rng.normal(0, 0.01, (len(ts), 3))
        kin += list(zip(ts, ts * 1000 + 1, [gid] * len(ts), wind.astype(int), d[:, 0], d[:, 1], d[:, 2]))
        t += 60.0
    ev_p = folder / f"{subject}_session_{sess}_events.csv"
    e = pd.DataFrame(ev, columns=["event_name", "timestamp", "global_trial_id", "details"])
    e["session_num"] = sess
    e.to_csv(ev_p, index=False)
    pd.DataFrame(kin, columns=["sys_time", "ard_time", "global_trial_id", "stim_state", "dx", "dy", "dz"]
                 ).to_csv(str(ev_p).replace("_events", "_kinematics"), index=False)
    return str(ev_p), str(ev_p).replace("_events", "_kinematics")


def _fails(folder: Path, sess: int, trials: list, mode: str, **kw) -> list:
    return qc_session.check_session(*_write(folder, sess, trials, **kw), mode)[0]


# ── ex2 ──────────────────────────────────────────────────────────────────────

def test_ex2_clean_two_sessions_pass(tmp_path: Path, capsys) -> None:
    _write(tmp_path, 1, _probe_session(1))
    _write(tmp_path, 2, _probe_session(2))
    assert qc_session.main(str(tmp_path), "ex2") == 0
    out = capsys.readouterr().out
    assert "RESULT  PASS" in out and "incomplete" not in out and "12/12 wind" in out


def test_ex2_single_session_is_hardware_pass_and_animal_incomplete(tmp_path: Path, capsys) -> None:
    _write(tmp_path, 1, _probe_session(1))
    assert qc_session.main(str(tmp_path), "ex2") == 0
    out = capsys.readouterr().out
    assert "animal incomplete: 1/2" in out and "(1 incomplete)" in out and "FAIL" not in out


def test_ex2_third_session_allowed_repeat_fails(tmp_path: Path) -> None:
    infos = [qc_session.check_session(*_write(tmp_path, s, _probe_session(s)), "ex2")[2] for s in (1, 2, 3)]
    assert qc_session._animal_level("ex2", infos) == (False, None)
    assert qc_session._animal_level("ex2", [infos[0], infos[0]])[0]
    assert _fails(tmp_path, 4, _probe_session(4), "ex2") == ["probe session number 4 not in 1-3"]


def test_ex2_w120_probe_pulse_is_checked(tmp_path: Path) -> None:
    s = _probe_session(1)
    assert not _fails(tmp_path, 1, s, "ex2")
    late = _fails(tmp_path, 1, s, "ex2", bw_delay_ms=6875)  # blew on the l/v 120 lead, not 6075
    assert any(f.startswith("pure-wind onset median error +800 ms") for f in late), late
    w = [k for k, t in enumerate(s) if t["condition"] == "W120_PROBE"]
    assert "1 pure-wind trials without a wind pulse" in _fails(tmp_path, 1, s, "ex2", no_pulse=w[:1])


def test_ex2_composition_and_order(tmp_path: Path) -> None:
    s = _probe_session(1)
    dup = [dict(t, screen_side="left", wind_dir="left") if t["condition"] == "L120_800" else t for t in s]
    assert any(f.startswith("probe session 1 cells") for f in _fails(tmp_path, 1, dup, "ex2"))
    by_cond = sorted(s, key=lambda t: (t["condition"], t["screen_side"]))  # condition back-to-back
    assert "probe order: a condition back-to-back" in _fails(tmp_path, 1, by_cond, "ex2")
    assert any(f.startswith("trial_start=11") for f in _fails(tmp_path, 1, s[:11], "ex2"))


def test_ex2_far_probe_sessions_delays_and_pattern_mix(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s1 = _probe_session(1, PROBE_FAR_PATTERN)
    s2 = _probe_session(2, PROBE_FAR_PATTERN)
    _write(tmp_path, 1, s1)
    _write(tmp_path, 2, s2)
    assert qc_session.main(str(tmp_path), "ex2") == 0
    out = capsys.readouterr().out
    assert PROBE_FAR_PATTERN in out and "RESULT  PASS" in out and "12/12 wind" in out

    # W120_FAR must fire at 3675 ms (not 6075 ms or 6875 ms)
    late_far = _fails(tmp_path, 1, s1, "ex2", bw_delay_ms=6075)
    assert any(f.startswith("pure-wind onset median error +1200 ms") for f in late_far), late_far

    # mixing near-probe and far-probe sessions for one animal fails at animal level
    mix_dir = tmp_path / "mix"
    mix_dir.mkdir()
    _write(mix_dir, 1, _probe_session(1, PROBE_PATTERN))
    _write(mix_dir, 2, s2)
    assert qc_session.main(str(mix_dir), "ex2") == 1
    assert "probe sessions mix patterns" in capsys.readouterr().out


# ── mode mismatch ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("trials,mode", [
    (_probe_session(1), "ex"), (_probe_session(1), "orig"),
    (_grid(1)[0], "ex2"), (_grid(1)[0], "orig"),
    (_orig("Baseline Wind"), "ex"), (_orig("Baseline Wind"), "ex2"),
])
def test_mode_mismatch(tmp_path: Path, capsys, trials: list, mode: str) -> None:
    _write(tmp_path, 1, trials)
    assert qc_session.main(str(tmp_path), mode) == 1
    out = capsys.readouterr().out
    assert "mode mismatch" in out and "RESULT  FAIL" in out


# ── ex ───────────────────────────────────────────────────────────────────────

def test_ex_full_animal_pass(tmp_path: Path, capsys) -> None:
    for s, trials in enumerate(_grid(), 1):
        _write(tmp_path, s, trials)
    assert qc_session.main(str(tmp_path), "ex") == 0
    out = capsys.readouterr().out
    assert "incomplete" not in out and "RESULT  PASS" in out


def test_ex_only_s1_is_incomplete_not_fail(tmp_path: Path, capsys) -> None:
    _write(tmp_path, 1, _grid(1)[0])
    assert qc_session.main(str(tmp_path), "ex") == 0
    out = capsys.readouterr().out
    assert "animal incomplete: 1/4 sessions so far [1]" in out and "FAIL" not in out


def test_ex_repeated_session_still_fails(tmp_path: Path) -> None:
    g = _grid()
    infos = [qc_session.check_session(*_write(tmp_path, s, g[s - 1]), "ex")[2] for s in (1, 2, 4)]
    assert qc_session._animal_level("ex", infos)[1] is not None  # 3 distinct sessions: pending
    assert qc_session._animal_level("ex", infos + [infos[2]])[0]  # S4 twice instead of S3


def test_ex_truncated_s4_without_any_l_trial_is_read_as_s4(tmp_path: Path) -> None:
    s4 = _grid()[3]
    head = [t for t in s4 if t["condition"] in ("F1", "F2", "C1")][:3]
    fails, _, info = qc_session.check_session(*_write(tmp_path, 4, head), "ex")
    assert info["pattern"] == LV_GRID_PATTERN and info["expected_trials"] == 24
    assert fails[0] == "trial_start=3 (expected 24)", fails


def test_ex_s1_pure_wind_pulses(tmp_path: Path) -> None:
    s1 = _grid(1)[0]
    assert not _fails(tmp_path, 1, s1, "ex")
    w = [k for k, t in enumerate(s1) if t["type"] == "baseline_wind"]
    assert len(w) == 6
    assert "2 pure-wind trials without a wind pulse" in _fails(tmp_path, 1, s1, "ex", no_pulse=w[:2])
    shifted = _fails(tmp_path, 1, s1, "ex", bw_delay_ms=6075)  # every pure wind 6075 ms; W60/W180 too
    assert any(f.startswith("pure-wind onset") for f in shifted), shifted


# ── orig ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("pattern", ["Baseline Visual", "Baseline Wind", "Looming + Wind (TTC -308ms / 42.6°)"])
def test_orig_two_sessions_pass(tmp_path: Path, capsys, pattern: str) -> None:
    _write(tmp_path, 1, _orig(pattern))
    _write(tmp_path, 2, _orig(pattern))
    assert qc_session.main(str(tmp_path), "orig") == 0, capsys.readouterr().out


def test_orig_bw_pulse_and_timing(tmp_path: Path) -> None:
    bw = _orig("Baseline Wind")
    assert "3 pure-wind trials without a wind pulse" in _fails(tmp_path, 1, bw, "orig", no_pulse=(0, 5, 9))
    late = _fails(tmp_path, 1, bw, "orig", bw_delay_ms=7000)  # nominal = the logged wind_cmd_queued delay
    assert any(f.startswith("pure-wind onset median error +125 ms") for f in late), late
    # older files without wind_cmd_queued: presence still checked, timing has no nominal
    assert not _fails(tmp_path, 1, bw, "orig", bw_delay_ms=5720, queued=False)
    assert _fails(tmp_path, 1, bw, "orig", no_pulse=(0,), queued=False)


def test_orig_protocol(tmp_path: Path) -> None:
    lw = _orig("Looming + Wind (TTC -308ms / 42.6°)")
    mixed = lw[:9] + [dict(t, target_ttc_ms=-373) for t in lw[9:]]
    assert any(f.startswith("orig session mixes SOAs") for f in _fails(tmp_path, 1, mixed, "orig"))
    assert any(f.startswith("trial_start=12") for f in _fails(tmp_path, 1, lw[:12], "orig"))
    infos = [{}] * 3
    assert qc_session._animal_level("orig", infos)[0]
    assert qc_session._animal_level("orig", infos[:1])[1].startswith("animal incomplete: 1/2")


def test_cli_requires_mode() -> None:
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "qc_session.py", "."], capture_output=True,
                       cwd=Path(__file__).resolve().parents[1])
    assert r.returncode == 2 and b"--mode" in r.stderr
