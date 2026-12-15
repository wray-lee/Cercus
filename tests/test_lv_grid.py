"""l/v grid (4 sessions per animal, 20/12/12/24, S1 opens with 2 naive V120; S4 all l/v 120, 6 conditions x 4): plan, delays, metadata, QC.

Seam: LoomingParadigm public API (generate_trials / prepare_trial / session_metadata),
GenericWorker session_config event, qc_session.check_session.
Run: python -m pytest tests/test_lv_grid.py
"""
import re
from collections import Counter
from pathlib import Path
from typing import Dict, List

import pandas as pd
import pytest

import qc_session
from src.models.paradigm import LV_GRID_PATTERN, LV_GRID_SOAS_MS, LoomingGridParadigm
from tests.test_lv_supplement import _write_session
from tests.test_wind_delay_guard import _run

ANIMALS = [f"cricket_{i:03d}" for i in range(1, 13)]
LEAD_MS = {60: 3437, 120: 6875, 180: 10312}
# Delays from the NSMoR spec (round(lv / tan 1 deg) + SOA).
SPEC_DELAYS = {
    60: [3129, 3176, 3212, 3257, 3293, 3318],
    120: [6502, 6567, 6614, 6650, 6756],
    180: [9712, 9792, 9832, 9882, 10025],
}


def _animal(subject: str, n: int = 3, **cfg: object) -> List[List[dict]]:
    para = LoomingGridParadigm(config={"Subject ID": subject, "Session Number": 1,
                                   "Total Sessions": n, **cfg})
    return [para.generate_trials(LV_GRID_PATTERN) for _ in range(n)]


def _main(s1: List[dict]) -> List[dict]:
    """S1 without its 2 Pre-V trials."""
    assert [t.get("phase") for t in s1[:2]] == ["pre_v_naive"] * 2
    return s1[2:]


def _max_run(xs: List[object]) -> int:
    return LoomingGridParadigm._max_consecutive(list(xs))


def _delay(cmd: str) -> int:
    return int(re.fullmatch(r"<[LR],(\d+)>", cmd).group(1))


def test_pre_v_opens_session_1_before_any_wind() -> None:
    for subject in ANIMALS:
        s1 = _animal(subject, 1)[0]
        pre = s1[:2]
        assert [(t["condition"], t["type"], t["lv_ratio_ms"], t["wind_dir"], t["target_ttc_ms"]) for t in pre]             == [("V120", "baseline_visual", 120, "none", None)] * 2
        first = "left" if int(subject[-3:]) % 2 == 0 else "right"  # even animals start left
        assert [t["screen_side"] for t in pre] == [first, {"left": "right", "right": "left"}[first]]
        assert all("phase" not in t for t in s1[2:])
    later = [t for s in _animal("cricket_001", 4)[1:] for t in s]
    assert all("phase" not in t for t in later)


def test_one_animal_has_42_trials_with_the_specified_composition() -> None:
    for subject in ANIMALS:
        s1, s2, s3 = _animal(subject)
        assert [len(s1), len(s2), len(s3)] == [20, 12, 12]
        s1 = _main(s1)
        assert Counter(t["type"] for t in s1) == {"baseline_wind": 6, "looming_wind": 12}
        for s in (s2, s3):
            assert Counter(t["type"] for t in s) == {"baseline_visual": 2, "looming_wind": 10}

        allt = s1 + s2 + s3
        cells = Counter((t["condition"], t["screen_side"]) for t in allt if t["type"] == "looming_wind")
        assert len(cells) == 32 and set(cells.values()) == {1}  # 16 cells x (left, right)
        where: Dict[str, set] = {}
        for k, s in enumerate((s1, s2, s3)):
            for t in s:
                if t["type"] == "looming_wind":
                    where.setdefault(t["condition"], []).append(k)
        assert all(len(v) == 2 and v[0] != v[1] for v in where.values()), where

        wind = Counter((t["condition"], t["screen_side"]) for t in s1 if t["type"] == "baseline_wind")
        assert wind == {(f"W{lv}", side): 1 for lv in (60, 120, 180) for side in ("left", "right")}
        vis = Counter(t["condition"] for t in s2 + s3 if t["type"] == "baseline_visual")
        assert vis == {"V120": 2, "V60": 1, "V180": 1}
        v120 = [(k, t["screen_side"]) for k, s in ((1, s2), (2, s3)) for t in s if t["condition"] == "V120"]
        assert {side for _, side in v120} == {"left", "right"} and v120[0][0] != v120[1][0]


def test_order_and_side_balance_constraints() -> None:
    for subject in ANIMALS:
        for k, s in enumerate(_animal(subject)):
            assert _max_run([t["screen_side"] for t in s]) <= 2, (subject, k)
            assert _max_run([t["lv_ratio_ms"] for t in s]) <= 2, (subject, k)
            lr = Counter(t["screen_side"] for t in s)
            assert lr["left"] == lr["right"], (subject, k, lr)


def test_visual_60_180_sides_rotate_across_animals() -> None:
    sides = Counter()
    for subject in ANIMALS:
        for s in _animal(subject):
            for t in s:
                if t["condition"] in ("V60", "V180"):
                    sides[(t["condition"], t["screen_side"])] += 1
    assert sides == {(c, side): 6 for c in ("V60", "V180") for side in ("left", "right")}


def test_delays_match_spec() -> None:
    para = LoomingGridParadigm(config={"Subject ID": "cricket_001", "Total Sessions": 3})
    seen = {lv: [] for lv in SPEC_DELAYS}
    for s in _animal("cricket_001"):
        for t in s:
            cmd = para.prepare_trial(t)
            lv = t["lv_ratio_ms"]
            if t["type"] == "looming_wind":
                assert t["target_ttc_ms"] in LV_GRID_SOAS_MS[lv]
                seen[lv].append(_delay(cmd))
                assert cmd.startswith("<L," if t["wind_dir"] == "left" else "<R,")
            elif t["type"] == "baseline_wind":
                assert _delay(cmd) == LEAD_MS[lv]
            else:
                assert cmd == "" and t["wind_dir"] == "none"
    assert {lv: sorted(set(v)) for lv, v in seen.items()} == SPEC_DELAYS
    assert all(len(v) == 2 * len(SPEC_DELAYS[lv]) for lv, v in seen.items())


def test_plan_is_fixed_per_animal_and_independent_of_launch_seed() -> None:
    first = _animal("cricket_007", **{"Random Seed": 1})
    again = _animal("cricket_007", **{"Random Seed": "Auto"})
    assert first == again
    later = LoomingGridParadigm(config={"Subject ID": "cricket_007", "Session Number": 3,
                                    "Total Sessions": 1})
    assert later.generate_trials(LV_GRID_PATTERN) == first[2]
    assert _animal("cricket_008") != first


def test_session_metadata_has_plan_seed_and_session() -> None:
    para = LoomingGridParadigm(config={"Subject ID": "cricket_005", "Session Number": 2,
                                   "Total Sessions": 2})
    para.generate_trials(LV_GRID_PATTERN)
    meta = para.session_metadata()
    assert meta["grid_session"] == 2 and meta["animal_index"] == 5
    assert isinstance(meta["plan_seed"], int) and meta["pattern"] == LV_GRID_PATTERN


@pytest.mark.parametrize("cfg", [
    {"Subject ID": "cricket"},                                  # no animal number
    {"Subject ID": "cricket_20261110_100000"},                  # timestamp, not an animal number
    {"Subject ID": "cricket_001", "Total Sessions": 5},         # beyond session 4
    {"Subject ID": "cricket_001", "Total Sessions": -1},        # manual / unbounded
    {"Subject ID": "cricket_001", "Session Number": 3, "Total Sessions": 3},
])
def test_unsatisfiable_session_ranges_raise(cfg: dict) -> None:
    with pytest.raises(ValueError):
        LoomingGridParadigm(config=cfg).generate_trials(LV_GRID_PATTERN)


def test_resume_range_runs_exactly_the_remaining_sessions() -> None:
    # resuming at session k with Total = 5 - k runs exactly sessions k..4; Total = 4 from k=3 is refused
    full = _animal("cricket_007", 4)
    para = LoomingGridParadigm(config={"Subject ID": "cricket_007", "Session Number": 3, "Total Sessions": 2})
    assert [para.generate_trials(LV_GRID_PATTERN) for _ in range(2)] == full[2:]
    with pytest.raises(ValueError, match="outside sessions 1-4"):
        LoomingGridParadigm(config={"Subject ID": "cricket_007", "Session Number": 3,
                                    "Total Sessions": 4}).generate_trials(LV_GRID_PATTERN)


def test_missing_lv_is_an_error_not_120() -> None:
    para = LoomingGridParadigm(config={"Subject ID": "cricket_001", "Total Sessions": 3})
    for t in _animal("cricket_001")[0]:
        bad = {k: v for k, v in t.items() if k != "lv_ratio_ms"}
        with pytest.raises(ValueError, match="lv_ratio_ms"):
            para.prepare_trial(bad)
        if t["type"] != "baseline_wind":  # pure wind is timed by prepare_trial
            with pytest.raises(ValueError, match="lv_ratio_ms"):
                para.process_frame(0.1, bad, {})


def test_trial_start_fields_and_session_config_event() -> None:
    logger, items = _run(LV_GRID_PATTERN, **{"Paradigm Class": "LoomingGrid", "Subject ID": "cricket_003", "Total Sessions": 3})
    assert not [i for i in items if i.get("action") == "worker_error"], items
    events = {}
    for c in logger.log_event.call_args_list:
        events.setdefault(c.args[0], []).append(c.kwargs)
    cfgs = events["session_config"]
    assert len(cfgs) == 3
    assert [c["grid_session"] for c in cfgs] == [1, 2, 3]
    assert all(c["firmware"] == "hardware@3920573" and isinstance(c["plan_seed"], int) for c in cfgs)
    assert len(events["trial_start"]) == 44
    assert [t.get("phase") for t in events["trial_start"][:3]] == ["pre_v_naive"] * 2 + [None]
    assert sum("phase" in t for t in events["trial_start"]) == 2
    need = {"lv_ratio_ms", "target_ttc_ms", "condition", "screen_side", "wind_dir"}
    assert all(need <= set(t) for t in events["trial_start"])
    queued = events["wind_cmd_queued"]
    assert len(queued) == 38  # 32 looming + 6 pure wind; the 6 visual trials send nothing
    assert {e["dir"] for e in queued} == {"L", "R"}


def test_kinematic_gate_is_logged() -> None:
    logger, items = _run(LV_GRID_PATTERN, **{"Paradigm Class": "LoomingGrid", "Subject ID": "cricket_003",
                                             "Total Sessions": 1, "Execution Mode": "Kinematic",
                                             "Trigger Duration (ms)": 0.0})
    assert not [i for i in items if i.get("action") == "worker_error"], items
    names = [c.args[0] for c in logger.log_event.call_args_list]
    cfg = next(c.kwargs for c in logger.log_event.call_args_list if c.args[0] == "session_config")
    assert cfg["execution_mode"] == "Kinematic" and cfg["trigger"]["speed"] == 0.0
    assert cfg["quiet_speed_threshold"] == 15.0 and cfg["noise_gate_s"] == 0.030
    assert names.count("kinematic_wait") == names.count("trial_start") == 20
    assert all(names[i - 1] == "trial_start" for i, n in enumerate(names) if n == "kinematic_wait")


def test_qc_expected_size_follows_grid_session_number(tmp_path: Path) -> None:
    s1, s2, _ = _animal("cricket_001")
    for sess, trials, ok in ((1, s1, True), (2, s2, True), (2, s1, False), (4, s2, False), (4, _animal("cricket_001", 4)[3], True)):
        ev_p, kin_p = _write_session(tmp_path, trials)
        ev = pd.read_csv(ev_p)
        ev["session_num"] = sess
        ev.to_csv(ev_p, index=False)
        fails, _, info = qc_session.check_session(ev_p, kin_p)
        bad = [f for f in fails if f.startswith(("trial_start", "grid session", "wind onset", "unknown"))]
        assert info["pattern"] == LV_GRID_PATTERN
        assert (not bad) == ok, (sess, len(trials), fails)


def test_qc_animal_level_needs_all_four_sessions_and_each_cell_once(tmp_path: Path) -> None:
    s1, s2, s3, s4 = _animal("cricket_007", 4)

    def info(sess: int, trials: List[dict], clean: bool = True) -> dict:
        ev_p, kin_p = _write_session(tmp_path, trials)
        ev = pd.read_csv(ev_p)
        ev["session_num"] = sess
        ev.to_csv(ev_p, index=False)
        fails, _, i = qc_session.check_session(ev_p, kin_p)
        assert not clean or not [f for f in fails if f.startswith(("trial_start", "grid", "wind onset", "unknown"))], fails
        return i

    i1, i2, i3, i4 = info(1, s1), info(2, s2), info(3, s3), info(4, s4)
    assert not qc_session._check_grid_animal([i1, i2, i3, i4])
    assert qc_session._check_grid_animal([i1, i2, i3])          # session 4 missing
    assert qc_session._check_grid_animal([i1, i2, i4, i4])      # session 3 replaced by a repeat of 4

    def pre_v_fails(sess: int, trials: List[dict]) -> List[str]:
        ev_p, kin_p = _write_session(tmp_path, trials)
        ev = pd.read_csv(ev_p)
        ev["session_num"] = sess
        ev.to_csv(ev_p, index=False)
        return [f for f in qc_session.check_session(ev_p, kin_p)[0] if "Pre-V" in f]

    assert not pre_v_fails(1, s1)
    assert pre_v_fails(1, [s1[0], s1[2], s1[1], *s1[3:]])            # Pre-V after a wind/looming trial
    assert pre_v_fails(1, [s1[0], dict(s1[1], screen_side=s1[0]["screen_side"]), *s1[2:]])  # both one side
    assert pre_v_fails(2, [dict(s2[0], phase="pre_v_naive"), *s2[1:]])  # Pre-V outside session 1
    bad4 = [dict(t, screen_side="left") if t["condition"] == "C1" else t for t in s4]
    assert qc_session._check_grid_animal([i1, i2, i3, info(4, bad4, clean=False)])  # C1 twice on the left


def test_qc_does_not_mistake_the_supplement_cohort_for_a_grid_session(tmp_path: Path) -> None:
    from src.models.paradigm import LoomingParadigm
    s = LoomingParadigm(config={"Random Seed": "3"}).generate_trials(
        "LV Supplement: Freeze + Contra Cohort (12 trials)")
    _, _, i = qc_session.check_session(*_write_session(tmp_path, s))
    assert i["pattern"] != LV_GRID_PATTERN and i["expected_trials"] == 12


def test_qc_parse_name_keeps_stable_subject_id() -> None:
    a = qc_session._parse_name("cricket_007_session_1_events.csv")
    b = qc_session._parse_name("cricket_008_session_1_events.csv")
    assert a[0] == "cricket_007" and a[0] != b[0] and a[3] == "1"


def test_session_config_records_first_global_trial_id_for_resumed_cache(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from src.core.logger import GroundTruthLogger
    from src.workers.stimulus_worker import GenericWorker

    (tmp_path / ".trial_cache.txt").write_text("42")  # a previous animal already used 1..42
    logger = GroundTruthLogger(str(tmp_path))
    logger.open_session("cricket_002", 1, ["t"])
    me = SimpleNamespace(config={}, paradigm=LoomingGridParadigm(config={}))
    GenericWorker._log_session_config(me, logger, SimpleNamespace(getTime=lambda: 0.0))
    logger.advance_trial()
    logger.log_event("trial_start", 1.0)
    logger.shutdown(timeout=5)
    ev = pd.read_csv(next(tmp_path.glob("*events.csv")))
    cfg = ev[ev.event_name == "session_config"].iloc[0]
    start = ev[ev.event_name == "trial_start"].iloc[0]
    assert f'"first_global_trial_id": {start.global_trial_id}' in cfg.details and start.global_trial_id == 43


# sha256[:16] of json(sort_keys) of S1-S3 from commit f822298 (the 3-session plan). Pre-V (erratum 8)
# keeps S2-S3 and S4; S1's other 18 keep their order unless the Pre-V junction breaks the run limit.
S1_S3_DIGEST = {
    "cricket_001": "67f436493f14946c", "cricket_002": "dbedc44c35f9169d",
    "cricket_003": "f1dc4982d0c20085", "cricket_004": "7e8fdad139e96e33",
    "cricket_005": "b84b3c7d7821d488", "cricket_006": "0ca05dbc41e38fed",
    "cricket_007": "ede14123abf440bb", "cricket_012": "fc6627e6f645d15e",
    "cricket_100": "a00ddd1e6b1ce90f",
}
S4_CONDS = ("F1", "F2", "C1", "L120_308", "L120_225", "L120_119")


# S2-S3 digests (same json) and the animals whose S1 the Pre-V junction reshuffles, from efd0271.
S2_S3_DIGEST = {
    "cricket_001": "c620269d6e9f5be2", "cricket_002": "41f72ae1ef1b3bff",
    "cricket_003": "72b606c793a2e2b6", "cricket_004": "7efc3272bd6931bc",
    "cricket_005": "92f4f73589a5fa54", "cricket_006": "601ac1a5a9f5645b",
    "cricket_007": "49a9fb546ecac332", "cricket_012": "7f4ffbc852c86478",
    "cricket_100": "1d362b62e138580a",
}
S1_RESHUFFLED = {"cricket_001", "cricket_004", "cricket_006", "cricket_012"}


def test_s1_to_s3_are_unchanged_since_the_three_session_plan() -> None:
    import hashlib
    import json

    def digest(x: object) -> str:
        return hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()[:16]

    for subject in S1_S3_DIGEST:
        s1, s2, s3 = _animal(subject)
        assert digest([s2, s3]) == S2_S3_DIGEST[subject], subject
        assert (digest([s1[2:], s2, s3]) == S1_S3_DIGEST[subject]) == (subject not in S1_RESHUFFLED), subject
    # a reshuffle keeps the same 18 trials: covered by the composition test on S1[2:]


def test_session_4_composition_order_and_wind() -> None:
    for subject in ANIMALS:
        s4 = _animal(subject, 4)[3]
        cells = Counter((t["condition"], t["screen_side"]) for t in s4)
        assert len(s4) == 24 and cells == {(c, side): 2 for c in S4_CONDS for side in ("left", "right")}
        assert all(t["type"] == "looming_wind" for t in s4)
        assert _max_run([t["screen_side"] for t in s4]) <= 2
        assert _max_run([t["condition"] for t in s4]) == 1  # no condition back-to-back
        assert all(t["lv_ratio_ms"] == 120 for t in s4)
        for t in s4:
            assert {"freeze_ttc_ms", "contra"} <= set(t)
            flip = {"left": "right", "right": "left"}[t["screen_side"]]
            assert t["wind_dir"] == ("none" if t["type"] == "baseline_visual" else flip if t["contra"] else t["screen_side"])
            assert t["contra"] == (t["condition"] == "C1")
            assert t["freeze_ttc_ms"] == (-308 if t["condition"] in ("F1", "F2") else None)
    assert _animal("cricket_001", 4)[3] != _animal("cricket_002", 4)[3]


def test_session_4_delays_follow_the_spec() -> None:
    para = LoomingGridParadigm(config={"Subject ID": "cricket_001", "Total Sessions": 4})
    s4 = _animal("cricket_001", 4)[3]
    seen = {}
    for t in s4:
        cmd = para.prepare_trial(t)
        if t["type"] != "baseline_visual":
            seen.setdefault(t["condition"], set()).add(_delay(cmd))
    assert seen == {"F1": {6647}, "F2": {6757}, "C1": {6567}, "L120_308": {6567},
                    "L120_225": {6650}, "L120_119": {6756}}


def test_grid_paradigm_panel_schema_and_registry() -> None:
    from src.models.paradigm import PARADIGM_REGISTRY
    schema = LoomingGridParadigm.get_full_schema()
    assert PARADIGM_REGISTRY["LoomingGrid"] is LoomingGridParadigm
    assert "Random Seed" not in schema and "Number of Repetitions" not in schema
    assert schema["Execution Mode"]["choices"] == ["Kinematic", "Auto"]
    assert LoomingGridParadigm.get_available_patterns() == [LV_GRID_PATTERN]
