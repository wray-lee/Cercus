"""Opening-edge probe (l/v 120, 6 conditions, 12 trials per session, 2-3 sessions per animal) and the
regression guard that the l/v grid tables and plans are unchanged by it.

Run: python -m pytest tests/test_opening_edge_probe.py
"""
import hashlib
import json
import math
import re
from collections import Counter
from typing import List

import pytest

import src.models.paradigm as P
from src.models.paradigm import PROBE_FAR_PATTERN, PROBE_PATTERN, OpeningEdgeProbeParadigm
from tests.test_wind_delay_guard import _run

ANIMALS = [f"cricket_{i:03d}" for i in range(1, 13)]
ANGLES = {"L120_800": 17.1, "L120_583": 23.3, "L120_450": 29.9, "L120_373": 35.7, "L120_308": 42.6}
DELAYS = {"W120_PROBE": 6075, "L120_800": 6075, "L120_583": 6292, "L120_450": 6425,
          "L120_373": 6502, "L120_308": 6567}


def _animal(subject: str, n: int = 3, **cfg: object) -> List[List[dict]]:
    para = OpeningEdgeProbeParadigm(config={"Subject ID": subject, "Session Number": 1,
                                            "Total Sessions": n, **cfg})
    return [para.generate_trials(PROBE_PATTERN) for _ in range(n)]


def _max_run(xs: list) -> int:
    return OpeningEdgeProbeParadigm._max_consecutive(xs)


def test_composition_order_and_fields() -> None:
    for subject in ANIMALS:
        for s in _animal(subject):
            assert len(s) == 12
            assert Counter((t["condition"], t["screen_side"]) for t in s) == {
                (c, side): 1 for c in DELAYS for side in ("left", "right")}
            assert _max_run([t["screen_side"] for t in s]) <= 2
            assert _max_run([t["condition"] for t in s]) == 1
            assert all(t["lv_ratio_ms"] == 120 and t["wind_dir"] == t["screen_side"] for t in s)
            assert all("phase" not in t for t in s)  # no Pre-V
            assert not [t for t in s if t["type"] == "baseline_visual"]  # no bv


def test_delays_angles_and_preflight() -> None:
    para = OpeningEdgeProbeParadigm(config={"Subject ID": "cricket_001"})
    seen = {}
    for t in _animal("cricket_001")[0]:
        cmd = para.prepare_trial(t)
        m = re.fullmatch(r"<([LR]),(\d+)>", cmd)
        assert m[1] == t["wind_dir"][0].upper()
        seen.setdefault(t["condition"], set()).add(int(m[2]))
    assert seen == {c: {d} for c, d in DELAYS.items()}
    for c, deg in ANGLES.items():
        ttc = P.PROBE_CONDITIONS[c]["target_ttc_ms"]
        assert OpeningEdgeProbeParadigm.angle_deg(ttc) == deg == round(
            math.degrees(2 * math.atan(120 / abs(ttc))), 1)
    # longest delay is 6567 ms (L120_308): a firmware limit of 6567 passes, 6566 is refused
    for limit, ok in ((6567, True), (6566, False)):
        _, items = _run(PROBE_PATTERN, limit=limit, **{"Paradigm Class": "OpeningEdgeProbe",
                                                       "Subject ID": "cricket_002", "Total Sessions": 1})
        assert (not [i for i in items if i.get("action") == "worker_error"]) == ok


def test_sessions_launch_independently_and_plan_is_per_animal() -> None:
    first = _animal("cricket_007", **{"Random Seed": 1})
    assert first == _animal("cricket_007", **{"Random Seed": "Auto"})
    for k in (2, 3):
        later = OpeningEdgeProbeParadigm(config={"Subject ID": "cricket_007", "Session Number": k,
                                                 "Total Sessions": 1})
        assert later.generate_trials(PROBE_PATTERN) == first[k - 1]
    assert len({str(s) for s in first}) == 3 and _animal("cricket_008") != first


@pytest.mark.parametrize("cfg", [
    {"Subject ID": "cricket"},
    {"Subject ID": "cricket_20261216_100000"},
    {"Subject ID": "cricket_001", "Total Sessions": -1},
    {"Subject ID": "cricket_001", "Total Sessions": 0},
    {"Subject ID": "cricket_001", "Session Number": 0},
    {"Subject ID": "cricket_001", "Execution Mode": "Manual"},
])
def test_invalid_launches_raise(cfg: dict) -> None:
    with pytest.raises(ValueError):
        OpeningEdgeProbeParadigm(config=cfg).generate_trials(PROBE_PATTERN)


def test_session_config_has_condition_metadata() -> None:
    logger, items = _run(PROBE_PATTERN, **{"Paradigm Class": "OpeningEdgeProbe",
                                           "Subject ID": "cricket_003", "Total Sessions": 2})
    assert not [i for i in items if i.get("action") == "worker_error"], items
    cfgs = [c.kwargs for c in logger.log_event.call_args_list if c.args[0] == "session_config"]
    assert [c["probe_session"] for c in cfgs] == [1, 2]
    conds = cfgs[0]["conditions"]
    assert {c: v["wind_delay_ms"] for c, v in conds.items()} == DELAYS
    assert {c: v["angle_deg"] for c, v in conds.items() if v["angle_deg"]} == ANGLES
    assert conds["W120_PROBE"]["type"] == "baseline_wind" and conds["W120_PROBE"]["angle_deg"] is None
    starts = [c.kwargs for c in logger.log_event.call_args_list if c.args[0] == "trial_start"]
    assert len(starts) == 24


def test_probe_pure_wind_is_6075_and_grid_w120_stays_6875() -> None:
    w = {**P.PROBE_CONDITIONS["W120_PROBE"], "condition": "W120_PROBE", "screen_side": "left", "wind_dir": "left"}
    para = OpeningEdgeProbeParadigm(config={})
    assert para.prepare_trial(w) == "<L,6075>" and para._baseline_delay == 6.075
    # the 2-degree dot holds until wind + post, then the trial ends
    assert para.process_frame(6.0, w, {})[2]["phase"] == "Baseline"
    assert para.process_frame(6.075 + para._baseline_post + para._post_delay + 0.01, w, {})[0]
    grid_w = {"type": "baseline_wind", "lv_ratio_ms": 120, "target_ttc_ms": None,
              "condition": "W120", "screen_side": "left", "wind_dir": "left"}
    assert P.LoomingGridParadigm(config={}).prepare_trial(grid_w) == "<L,6875>"
    assert P.LoomingParadigm(config={}).prepare_trial(grid_w) == "<L,6875>"


def test_panel_schema_and_registry() -> None:
    schema = OpeningEdgeProbeParadigm.get_full_schema()
    assert P.PARADIGM_REGISTRY["OpeningEdgeProbe"] is OpeningEdgeProbeParadigm
    assert schema["Execution Mode"]["choices"] == ["Kinematic", "Auto"]
    assert "Random Seed" not in schema and "Number of Repetitions" not in schema
    assert OpeningEdgeProbeParadigm.get_available_patterns() == [PROBE_PATTERN, PROBE_FAR_PATTERN]


FAR_ANGLES = {"L120_800": 17.1, "L120_2000": 6.9, "L120_3200": 4.3, "C120_800": 17.1}
FAR_DELAYS = {
    "W120_PROBE": 6075, "W120_FAR": 3675,
    "L120_800": 6075, "L120_2000": 4875, "L120_3200": 3675, "C120_800": 6075,
}


def test_far_probe_conditions_delays_contra_and_metadata() -> None:
    flip = {"left": "right", "right": "left"}
    for subject in ANIMALS[:4]:
        para = OpeningEdgeProbeParadigm(config={"Subject ID": subject, "Session Number": 1, "Total Sessions": 2})
        sessions = [para.generate_trials(PROBE_FAR_PATTERN) for _ in range(2)]
        assert sessions[0] != sessions[1]
        for k, s in enumerate(sessions, 1):
            assert len(s) == 12
            assert Counter((t["condition"], t["screen_side"]) for t in s) == {
                (c, side): 1 for c in FAR_DELAYS for side in ("left", "right")}
            assert _max_run([t["screen_side"] for t in s]) <= 2
            assert _max_run([t["condition"] for t in s]) == 1
            for t in s:
                is_contra = t["condition"] == "C120_800"
                assert t["contra"] is is_contra
                assert t["wind_dir"] == (flip[t["screen_side"]] if is_contra else t["screen_side"])
                cmd = para.prepare_trial(t)
                m = re.fullmatch(r"<([LR]),(\d+)>", cmd)
                assert m[1] == t["wind_dir"][0].upper()
                assert int(m[2]) == FAR_DELAYS[t["condition"]]
                if t["type"] == "baseline_wind":
                    assert para._baseline_delay == FAR_DELAYS[t["condition"]] / 1000.0
                    assert not para.process_frame(para._baseline_delay - 0.05, t, {})[0]
                    assert para.process_frame(para._baseline_delay + para._baseline_post + para._post_delay + 0.01, t, {})[0]
        # independent launch of session 2 produces the exact same plan
        s2_direct = OpeningEdgeProbeParadigm(
            config={"Subject ID": subject, "Session Number": 2, "Total Sessions": 1}
        ).generate_trials(PROBE_FAR_PATTERN)
        assert s2_direct == sessions[1]
        assert s2_direct != _animal(subject, 2)[1]

    logger, items = _run(PROBE_FAR_PATTERN, **{"Paradigm Class": "OpeningEdgeProbe",
                                               "Subject ID": "cricket_021", "Total Sessions": 2})
    assert not [i for i in items if i.get("action") == "worker_error"], items
    cfgs = [c.kwargs for c in logger.log_event.call_args_list if c.args[0] == "session_config"]
    assert [c["pattern"] for c in cfgs] == [PROBE_FAR_PATTERN, PROBE_FAR_PATTERN]
    assert [c["probe_session"] for c in cfgs] == [1, 2]
    conds = cfgs[0]["conditions"]
    assert set(conds) == set(FAR_DELAYS)
    assert {c: v["wind_delay_ms"] for c, v in conds.items()} == FAR_DELAYS
    assert {c: v["angle_deg"] for c, v in conds.items() if v["angle_deg"]} == FAR_ANGLES
    assert {c: v["contra"] for c, v in conds.items()} == {c: (c == "C120_800") for c in FAR_DELAYS}
    with pytest.raises(ValueError):
        OpeningEdgeProbeParadigm(config={"Subject ID": "cricket_021", "Execution Mode": "Manual"}).generate_trials(PROBE_FAR_PATTERN)


def _digest(x: object) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


def test_lv_grid_tables_and_plans_unchanged_since_83ac7f6() -> None:
    """Digests recorded on 83ac7f6 before the probe was added."""
    tables = {k: getattr(P, k) for k in dir(P) if k.startswith(("LV_GRID_", "LV_SUPPLEMENT_", "_LV_"))}
    assert _digest(tables) == "f4883556bbc4bb25"
    assert _digest([P.LoomingParadigm.EXPERIMENT_PATTERNS,
                    P.LoomingGridParadigm.EXPERIMENT_PATTERNS]) == "aaa0b474faad1222"
    plans = {}
    for s in ("cricket_001", "cricket_002", "cricket_007", "cricket_012", "cricket_100"):
        para = P.LoomingGridParadigm(config={"Subject ID": s, "Session Number": 1, "Total Sessions": 4})
        plans[s] = [para.generate_trials(P.LV_GRID_PATTERN) for _ in range(4)]
    assert _digest(plans) == "93c750d55798c0a2"
