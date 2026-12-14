"""Per-animal QC gate for a raw recording folder.

Usage: python qc_session.py --mode {orig,ex,ex2} <folder with one animal's sessions>

  orig  original experiment: 2 sessions x 18 trials, one of bv / bw / a single-SOA looming_wind
  ex    supplement l/v grid: 4 sessions, 20/12/12/24 (S1 opens with Pre-V120 L + R)
  ex2   opening-edge probe (near or far): 2 sessions (a 3rd allowed) x 12 trials, 6 conditions x L/R once

Checks per session: event completeness, trial composition, wind delivery and
timing (looming and pure-wind trials), Arduino telemetry, all three kinematics
channels, and duration. A folder whose sessions do not fit --mode fails with
"mode mismatch". Sessions still to come (e.g. only S1 of ex so far) are reported
as "animal incomplete", not as a FAIL.
Exit 0 = every animal PASS (complete or incomplete), 1 = FAIL, 2 = usage error.
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import sys
from collections import Counter

import numpy as np
import pandas as pd

from src.models.paradigm import (
    LV_GRID_ALL_CONDITIONS,
    LV_GRID_CONDITIONS,
    LV_GRID_PATTERN,
    LV_GRID_PRE_V,
    LV_GRID_S4_CONDITIONS,
    LV_GRID_SESSION_SIZES,
    LoomingParadigm,
    PROBE_CONDITIONS,
    PROBE_FAR_CONDITIONS,
    PROBE_FAR_PATTERN,
    PROBE_PATTERN,
    PROBE_W_DELAY_MS,
)

EXPECTED_TRIALS = 18
MODES = ("orig", "ex", "ex2")
PROBE_SPECS = {PROBE_PATTERN: PROBE_CONDITIONS, PROBE_FAR_PATTERN: PROBE_FAR_CONDITIONS}
PROBE_BW_DELAYS = {
    c: int(v.get("wind_delay_ms", PROBE_W_DELAY_MS))
    for table in PROBE_SPECS.values()
    for c, v in table.items()
    if v["type"] == "baseline_wind"
}
PROBE_MAX_SESSIONS = 3  # 2 by default, a 3rd allowed
SESSIONS_NEEDED = {"orig": 2, "ex": len(LV_GRID_SESSION_SIZES), "ex2": 2}
ONSET_TOL_MS = 60.0
PULSE_MIN_MS, PULSE_MAX_MS = 100.0, 400.0

if os.name == "nt":
    os.system("")  # enable ANSI VT processing on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
_COLOR = sys.stdout.isatty()
GREEN, RED, YELLOW, BOLD, DIM = "32", "31", "33", "1", "2"
SEP = "─" * 72


def paint(text: str, code: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def _details(s: pd.Series) -> pd.Series:
    return s.fillna("{}")


def _mixed_pattern(conds: set) -> tuple[str, int] | None:
    """Smallest lv_mixed pattern covering the logged conditions → (name, trials)."""
    # ponytail: a session truncated before any condition unique to the larger
    # pattern appears is matched to the smaller one; the trial count still fails.
    hits = sorted(
        (len(p["conditions"]), k, len(p["conditions"]) * (2 if p["sessions"] == 1 else 1))
        for k, p in LoomingParadigm.EXPERIMENT_PATTERNS.items()
        if p["type"] == "lv_mixed" and conds <= set(p["conditions"]))
    return (hits[0][1], hits[0][2]) if hits else None


def _lead_ms(lv_ms: int) -> int:
    """Looming lead from 2 deg to collision; a pure-wind trial at this l/v blows here."""
    return int(round(LoomingParadigm._collision_time_s(lv_ms / 1000.0, 2.0) * 1000))


def _probe_spec(ev: pd.DataFrame, seen: set) -> tuple[str, dict]:
    """Resolve which OpeningEdgeProbe pattern (near vs far) a session belongs to."""
    cfg_pat = (
        ev.loc[ev.event_name == "session_config", "details"]
        .fillna("")
        .str.extract(r'"pattern": "([^"]+)"')[0]
        .dropna()
    )
    if len(cfg_pat) and cfg_pat.iloc[0] in PROBE_SPECS:
        pat = cfg_pat.iloc[0]
        return pat, PROBE_SPECS[pat]
    if seen & (set(PROBE_FAR_CONDITIONS) - set(PROBE_CONDITIONS)):
        return PROBE_FAR_PATTERN, PROBE_FAR_CONDITIONS
    return PROBE_PATTERN, PROBE_CONDITIONS


def _mode_mismatch(mode: str, seen: set) -> str | None:
    if mode == "orig" and seen:
        return f"mode mismatch: --mode orig expects unlabelled trials, found conditions {sorted(seen)}"
    pool = {"ex": set(LV_GRID_ALL_CONDITIONS),
            "ex2": set(PROBE_CONDITIONS) | set(PROBE_FAR_CONDITIONS)}.get(mode)
    if pool is not None and not seen:
        return f"mode mismatch: --mode {mode} expects condition labels, found unlabelled (orig) trials"
    if pool is not None and not seen <= pool:
        return f"mode mismatch: conditions {sorted(seen - pool)} are not part of --mode {mode}"
    return None


def check_session(ev_path: str, kin_path: str,
                  mode: str | None = None) -> tuple[list[str], list[str], dict]:
    """mode None = legacy auto-detect (grid / lv_mixed / unlabelled); else one of MODES."""
    fails: list[str] = []
    warns: list[str] = []
    info: dict = {}

    ev = pd.read_csv(ev_path, encoding="utf-8-sig")
    ev.columns = [c.strip() for c in ev.columns]
    kin = pd.read_csv(kin_path, encoding="utf-8-sig")
    kin.columns = [c.strip() for c in kin.columns]

    starts = ev[ev.event_name == "trial_start"]
    stops = ev[ev.event_name == "trial_stop"]
    verdicts = ev[ev.event_name == "trial_verdict"]
    n = len(starts)
    info["trials"] = n
    conds = starts.details.fillna("").str.extract(r'"condition": "([A-Za-z0-9_]+)"')[0]
    expected_n = EXPECTED_TRIALS
    seen = set(conds.dropna())
    if mode is not None:
        bad = _mode_mismatch(mode, seen)
        if bad:
            return [bad], warns, {**info, "mismatch": True}
    sides = starts.details.fillna("").str.extract(r'"screen_side": "(left|right)"')[0]
    sess_no = int(starts.session_num.iloc[0]) if "session_num" in starts and n else 0
    # Auto-detect only: grid cells are named L{lv}_{soa} and the supplement cohort (F/C/W120)
    # shares S4's other names. --mode ex needs no such guess, so an S4 cut short before
    # its first L120 trial is still read as S4.
    if mode == "ex" or (mode is None and seen and seen <= set(LV_GRID_ALL_CONDITIONS)
                        and any(c.startswith("L") for c in seen)):
        # l/v grid: the session's size depends on its number (20/12/12/24)
        info["pattern"] = LV_GRID_PATTERN
        info["session_no"] = sess_no
        phases = starts.details.fillna("").str.extract(r'"phase": "([a-z_]+)"')[0]
        pre = phases.eq("pre_v_naive").to_numpy()
        info["pre_v"] = [(c, sd) for c, sd, p in zip(conds, sides, pre) if p]
        info["cells"] = sorted((c, sd) for c, sd, p in zip(conds, sides, pre) if not p)
        if 1 <= sess_no <= len(LV_GRID_SESSION_SIZES):
            expected_n = LV_GRID_SESSION_SIZES[sess_no - 1]
            kinds = Counter(LV_GRID_ALL_CONDITIONS[c]["type"] for c in conds)
            want = {1: {"baseline_visual": 2, "baseline_wind": 6, "looming_wind": 12},
                    4: {"looming_wind": 24}}.get(
                sess_no, {"baseline_visual": 2, "looming_wind": 10})
            if n == expected_n and kinds != want:
                fails.append(f"grid session {sess_no} composition {dict(kinds)} (expected {want})")
            # Pre-V: trials 1-2 of session 1 only, V120 one per side (erratum 8)
            pre_ok = (list(pre) == [True] * LV_GRID_PRE_V + [False] * (n - LV_GRID_PRE_V)
                      and sorted(info["pre_v"]) == [("V120", "left"), ("V120", "right")]
                      ) if sess_no == 1 else not pre.any()
            if n == expected_n and not pre_ok:
                fails.append(f"grid session {sess_no} Pre-V trials {info['pre_v']} (expected "
                             + ("V120 left + right as trials 1-2)" if sess_no == 1 else "none)"))
            dup = sorted(c for c, k in Counter(info["cells"]).items()
                         if k > (2 if sess_no == 4 else 1))
            if dup:
                fails.append(f"grid (condition, side) repeated within session {sess_no}: {dup}")
        else:
            fails.append(f"grid session number {sess_no} not in 1-{len(LV_GRID_SESSION_SIZES)}")
            expected_n = n
    elif mode == "ex2":
        pat, cond_map = _probe_spec(ev, seen)
        info["pattern"], info["session_no"], expected_n = pat, sess_no, 12
        info["cells"] = sorted(zip(conds, sides))
        if not 1 <= sess_no <= PROBE_MAX_SESSIONS:
            fails.append(f"probe session number {sess_no} not in 1-{PROBE_MAX_SESSIONS}")
        want = {(c, sd): 1 for c in cond_map for sd in ("left", "right")}
        if n == expected_n and Counter(info["cells"]) != want:
            fails.append(f"probe session {sess_no} cells {dict(Counter(info['cells']))} "
                         "(expected each of the 6 conditions once per side)")
        if LoomingParadigm._max_consecutive(list(sides)) > 2:
            fails.append("probe order: the same side more than 2 trials in a row")
        if LoomingParadigm._max_consecutive(list(conds)) > 1:
            fails.append("probe order: a condition back-to-back")
    elif mode == "orig":
        kinds = starts.details.fillna("").str.extract(r'"type": "([a-z_]+)"')[0]
        socs = starts.details.fillna("").str.extract(r'"target_ttc_ms": ([-0-9]+)')[0]
        if kinds.nunique() != 1:
            fails.append(f"orig session mixes trial types {kinds.value_counts().to_dict()}")
        if socs.nunique() > 1:
            fails.append(f"orig session mixes SOAs {sorted(socs.dropna().unique())}")
    elif conds.notna().any():
        mixed = _mixed_pattern(set(conds.dropna()))
        if mixed is None:
            fails.append(f"unknown condition set {sorted(set(conds.dropna()))}")
        else:
            info["pattern"], expected_n = mixed
    info["expected_trials"] = expected_n
    if n != expected_n:
        fails.append(f"trial_start={n} (expected {expected_n})")
    if len(stops) != n:
        fails.append(f"trial_stop={len(stops)} vs {n} trials")
    if len(verdicts) == 0:
        warns.append("no trial_verdict events (pre-verdict acquisition format)")
    elif len(verdicts) != n:
        fails.append(f"trial_verdict={len(verdicts)} vs {n} trials")
    types = starts.details.fillna("").str.extract(r'"type": "([a-z_]+)"')[0]
    ttc = starts.details.fillna("").str.extract(r'"target_ttc_ms": ([-0-9]+)')[0]
    info["types"] = types.value_counts().to_dict()
    info["ttc"] = ttc.value_counts().to_dict()
    if types.nunique() != 1 and "pattern" not in info:
        warns.append(f"mixed trial types: {info['types']}")

    # phase completeness per trial
    trans = ev[ev.event_name == "phase_transition"]
    for tid in starts.global_trial_id:
        d = trans[trans.global_trial_id == tid].details.fillna("")
        tos = set(d.str.extract(r'"to_phase": "([A-Za-z_0-9]+)"')[0].dropna())
        expected = {"Looming", "Collision_TTC0", "PostStimulus", "PostStimulus_End"}
        if types[starts.global_trial_id == tid].iloc[0] == "looming_wind":
            missing = expected - tos
            if missing:
                warns.append(f"trial {tid} missing phases {sorted(missing)}")

    # verdicts
    resp = verdicts.details.fillna("").str.extract(r'"response": "([a-z_]+)"')[0]
    info["responses"] = resp.value_counts().to_dict()
    if (len(resp) and types.eq("looming_wind").any()
            and resp.isin(["escape", "startle"]).sum() == 0):
        warns.append("no escape/startle responses in a looming_wind session")

    # collision + wind per trial
    lvs = starts.details.fillna("").str.extract(r'"lv_ratio_ms": (\d+)')[0]
    queued = {}  # global_trial_id -> delay_ms of the logged <DIR,DELAY_MS> (newer recordings only)
    for _, r in ev[ev.event_name == "wind_cmd_queued"].iterrows():
        m = re.search(r'"delay_ms": (\d+)', str(r.details))
        if m:
            queued[int(r.global_trial_id)] = int(m[1])
    coll = {}
    for _, r in trans.iterrows():
        if '"to_phase": "Collision_TTC0"' in str(r.details):
            coll[int(r.global_trial_id)] = float(r.timestamp)
    stim = kin.stim_state.to_numpy()
    vals = sorted(int(v) for v in np.unique(stim))
    wind_session = types.isin(["looming_wind", "baseline_wind"]).any()
    if wind_session and vals != [0, 1]:
        warns.append(f"stim_state glitch values {vals} (expected [0, 1])")
    if not wind_session and vals != [0]:
        warns.append(f"visual-only session has stim_state values {vals}")
    onsets, errs, durs, durs_detail, missing = [], [], [], [], 0
    bw_onsets, bw_errs, bw_noms, bw_missing = [], [], set(), 0
    gid = kin.global_trial_id.to_numpy()
    sys_t = kin.sys_time.to_numpy(float)
    for (_, r), typ, cond, lv in zip(starts.iterrows(), types, conds, lvs):
        tid = int(r.global_trial_id)
        if typ == "baseline_wind":
            # pure wind: the valve fires a fixed delay after trial_start (there is no Collision_TTC0)
            idx = np.flatnonzero((gid == tid) & (stim != 0))
            if not len(idx):
                bw_missing += 1
                continue
            bw_onsets.append((sys_t[idx[0]] - float(r.timestamp)) * 1000.0)
            durs_detail.append((tid, (sys_t[idx[-1]] - sys_t[idx[0]]) * 1000.0))
            nom = (PROBE_BW_DELAYS[cond] if cond in PROBE_BW_DELAYS
                   else _lead_ms(int(lv)) if isinstance(lv, str) else queued.get(tid))
            if nom is not None:  # orig bw logs no l/v, and older files have no wind_cmd_queued
                bw_noms.add(nom)
                bw_errs.append(bw_onsets[-1] - nom)
            continue
        if typ != "looming_wind":
            continue
        if tid not in coll:
            warns.append(f"trial {tid} has no Collision_TTC0 event")
            continue
        mask = (gid == tid) & (stim != 0)
        if not mask.any():
            missing += 1
            continue
        idx = np.flatnonzero(mask)
        onsets.append((sys_t[idx[0]] - coll[tid]) * 1000.0)
        # 每个试次对自己的 SOA；混合 session 里 SOA 各不相同
        errs.append(onsets[-1] - float(ttc[starts.global_trial_id == tid].iloc[0]))
        d = (sys_t[idx[-1]] - sys_t[idx[0]]) * 1000.0
        durs.append(d)
        durs_detail.append((tid, d))
    info["wind_pulses"] = len(onsets) + len(bw_onsets)
    if missing:
        fails.append(f"{missing} looming trials without a wind pulse")
    if bw_missing:
        fails.append(f"{bw_missing} pure-wind trials without a wind pulse")
    if bw_errs and abs(float(np.median(bw_errs))) > ONSET_TOL_MS:
        fails.append(f"pure-wind onset median error {float(np.median(bw_errs)):+.0f} ms "
                     f"vs nominal delay {sorted(bw_noms)} ms after trial_start")
    if bw_onsets and not onsets:  # pure-wind session: show its onset instead of n/a
        info["onset_med_ms"] = float(np.median(bw_onsets))
        info["nominal_ms"] = next(iter(bw_noms)) if len(bw_noms) == 1 else None
    if onsets:
        nominal = float(ttc.dropna().iloc[0]) if ttc.nunique() == 1 else None
        med = float(np.median(onsets))
        med_err = float(np.median(errs))
        info["onset_med_ms"] = med
        info["nominal_ms"] = nominal
        if abs(med_err) > ONSET_TOL_MS:
            fails.append(f"wind onset median {med:.0f} ms vs nominal {nominal:.0f}"
                         if nominal is not None else
                         f"wind onset median error {med_err:+.0f} ms vs per-trial SOA")
    odd = [(t, d) for t, d in durs_detail
           if d < PULSE_MIN_MS or d > PULSE_MAX_MS]
    if odd:
        detail = ", ".join(f"trial {t}: {d:.0f} ms" for t, d in odd[:3])
        warns.append(f"odd wind pulse duration ({detail})")

    # stray wind outside [trial_start, trial_stop]
    windows = []
    for _, r in starts.iterrows():
        s = ev[(ev.global_trial_id == r.global_trial_id) & (ev.event_name == "trial_stop")]
        if len(s):
            windows.append((float(r.timestamp), float(s.timestamp.iloc[0])))
    if windows:
        inside = np.zeros(len(kin), dtype=bool)
        for a, b in windows:
            inside |= (sys_t >= a) & (sys_t <= b)
        stray = int(((stim != 0) & ~inside).sum())
        info["stray_wind_rows"] = stray
        if stray > 5:
            fails.append(f"{stray} stim_state rows outside trial windows")

    # telemetry continuity: sys_time is the recorded clock.  ard_time jumps
    # with continuous sys_time are Arduino clock re-syncs, not data loss.
    ard = kin.ard_time.to_numpy(float)
    info["rows"] = len(kin)
    info["ard_zero"] = int((ard == 0).sum())
    if (ard == 0).mean() > 1e-3:
        fails.append(f"ard_time zero rows {int((ard == 0).sum())} ({100*(ard==0).mean():.2f}%)")
    ds = np.diff(sys_t)
    if not bool((ds >= 0).all()):
        fails.append("sys_time not monotonic")
    info["host_read_stalls"] = 0
    for i in np.flatnonzero(ds > 0.1):
        # sys_time is stamped per serial read, so a host-side read stall shows
        # as a sys gap while ard_time stays continuous (backlog stamped at
        # once).  Only a matching ard_time gap means samples were lost.
        d_ard = ard[i + 1] - ard[i]
        if ard[i] > 0 and 0 <= d_ard <= 20:
            info["host_read_stalls"] += 1
            continue
        t0 = float(sys_t[i])
        msg = f"telemetry gap {ds[i]:.1f} s at {t0:.1f} s"
        warns.append(msg + (" (inside trial)" if any(a <= t0 <= b for a, b in windows) else " (ITI)"))
    nz = ard[ard > 0]
    if len(nz) > 2:
        med_dt = float(np.median(np.diff(nz)))
        info["ard_med_dt_ms"] = med_dt
        if not 3.0 <= med_dt <= 8.0:
            fails.append(f"ard_time median dt {med_dt:.1f} ms")

    # kinematics channels.  The dead-x signature is EXACT: raw dx == 0, so
    # the recorded dx is bit-for-bit the calibration cross-talk of dy/dz.
    # Test the exactness of the linear relation, not R2 (outlier spikes can
    # fake a high R2 in a healthy session).
    dx, dy, dz = (kin[c].to_numpy(float) for c in ("dx", "dy", "dz"))
    x = np.column_stack([dy, dz, np.ones(len(dy))])
    coef, *_ = np.linalg.lstsq(x, dx, rcond=None)
    res = dx - x @ coef
    scale = max(float(np.abs(dx).max()), 1.0)
    exact = float(np.abs(res).max()) <= 1e-9 * scale
    info.update(dx_std=float(dx.std()), crosstalk_exact=bool(exact),
                dy_std=float(dy.std()), dz_std=float(dz.std()))
    x_dead = exact and (dy.std() > 0.003 or dz.std() > 0.003)
    info["x_dead"] = bool(x_dead)
    if x_dead:
        fails.append("x channel dead (raw dx == 0; recorded dx is only "
                     "calibration cross-talk)")
    if dy.std() <= 0.003:
        fails.append(f"y channel dead (dy_std={dy.std():.5f})")
    if dz.std() <= 0.003:
        fails.append(f"rotation channel dead (dz_std={dz.std():.5f})")

    # duration
    span = float(ev[ev.event_name == "trial_stop"].timestamp.max() - ev.timestamp.min())
    info["duration_min"] = span / 60.0
    min_min = 15.0 * min(1.0, expected_n / EXPECTED_TRIALS)  # shorter sessions are shorter
    if span / 60.0 < min_min:
        fails.append(f"session duration {span/60:.1f} min (too short, aborted?)")
    elif span / 60.0 > 45.0:
        warns.append(f"long session {span/60:.1f} min (pause?)")

    return fails, warns, info


TTC_LABEL = {
    -373: "30° (-373 ms)", -308: "36° (-308 ms)",
    -261: "42° (-261 ms)", -225: "48° (-225 ms)",
    -119: "80° (-119 ms)", 0: "180° (0 ms)", 200: "+200 ms",
}


def _parse_name(name: str) -> tuple[str, str, str, str]:
    m = re.match(r"(.*?)cricket(?:_001)?_(\d{8})_(\d{6})_session_(\d)", name)
    if not m:
        g = re.match(r"(.+?)_session_(\d+)_events", name)  # stable Subject ID, e.g. cricket_007
        return (g[1], "-", "-", g[2]) if g else ("?", "?", "?", "?")
    d = m.group(2)
    return (m.group(1) or "?", f"{d[:4]}-{d[4:6]}-{d[6:]}",
            m.group(3), m.group(4))


def _paradigm(info: dict) -> str:
    if info.get("pattern"):
        return info["pattern"]
    types = info.get("types") or {}
    if "baseline_visual" in types:
        return "visual only (bv)"
    if "baseline_wind" in types:
        return "wind only (bw)"
    for k in (info.get("ttc") or {}):
        try:
            n = int(k)
        except (TypeError, ValueError):
            continue
        return TTC_LABEL.get(n, f"ttc {n} ms")
    return "?"


def _responses(info: dict) -> str:
    r = info.get("responses") or {}
    return ", ".join(f"{k} {v}" for k, v in sorted(r.items())) if r else "no verdicts"


def _session_line(sess: str, fails: list[str], info: dict) -> str:
    ok = not fails
    dead = bool(info.get("x_dead"))
    onset, nom = info.get("onset_med_ms"), info.get("nominal_ms")
    if onset is not None and nom is not None:
        onset_s = f"onset {onset:+.0f} ms (nom {nom:+.0f})"
    elif onset is not None:
        onset_s = f"onset {onset:+.0f} ms"
    else:
        onset_s = "onset n/a"
    n = int(info.get("trials", 0))
    n_exp = int(info.get("expected_trials", EXPECTED_TRIALS))
    wind = int(info.get("wind_pulses", 0))
    dur = float(info.get("duration_min", 0.0))
    status = "✅" if ok else "❌"
    dx = "dx DEAD" if dead else "dx OK"
    line = (f"  {status}  session {sess}   {n:2d}/{n_exp} trials   "
            f"{wind:2d}/{n} wind   {onset_s:24s} {dur:5.1f} min   "
            f"{dx:8s} {_responses(info)}")
    line = line.replace(status, paint(status, GREEN if ok else RED), 1)
    if dead:
        line = line.replace(dx, paint(dx, RED), 1)
    return line


def _check_grid_animal(infos: list[dict]) -> bool:
    """Animal-level checks of the 68-trial grid; prints problems, returns True on FAIL."""
    problems = []
    got = sorted(i.get("session_no", 0) for i in infos)
    want = list(range(1, len(LV_GRID_SESSION_SIZES) + 1))
    if got != want:
        problems.append(f"grid sessions found {got}, an animal needs {want}")
    elif sum(i["trials"] for i in infos) == sum(LV_GRID_SESSION_SIZES):
        s4 = Counter(c for i in infos if i["session_no"] == 4 for c in i["cells"])
        if s4 != {(c, side): 2 for c in LV_GRID_S4_CONDITIONS for side in ("left", "right")}:
            problems.append(f"grid session 4 cells {dict(s4)} (expected each of {LV_GRID_S4_CONDITIONS} "
                            f"twice per side)")
        infos = [i for i in infos if i["session_no"] != 4]
        cells = Counter(c for i in infos for c in i["cells"] if c[0].startswith("L"))
        v120 = Counter(c for i in infos for c in i["cells"] if c[0] == "V120")
        expect = {(c, side): 1 for c, v in LV_GRID_CONDITIONS.items()
                  if v["type"] == "looming_wind" for side in ("left", "right")}
        if cells != expect:
            problems.append("grid looming cells are not each once per side across the 3 sessions")
        if v120 != {("V120", "left"): 1, ("V120", "right"): 1}:
            problems.append("V120 is not once per side across the 3 sessions")
    for msg in problems:
        print("      " + paint(f"❌   {msg}", RED))
    return bool(problems)


def _animal_level(mode: str, infos: list[dict]) -> tuple[bool, str | None]:
    """Prints animal-level problems; returns (FAIL, note on sessions still to come or None)."""
    need = SESSIONS_NEEDED[mode]
    if mode == "orig":
        nos = list(range(1, len(infos) + 1))
    else:
        nos = sorted(i.get("session_no", 0) for i in infos)
    top = len(LV_GRID_SESSION_SIZES) if mode == "ex" else PROBE_MAX_SESSIONS if mode == "ex2" else need
    if len(set(nos)) == len(nos) and set(nos) <= set(range(1, top + 1)) and len(nos) < need:
        return False, (f"animal incomplete: {len(nos)}/{need} sessions so far {nos}; "
                       "animal-level checks run once all are in")
    if mode == "ex":
        return _check_grid_animal(infos), None
    problems = []
    if len(nos) > top:
        problems.append(f"{len(nos)} sessions found, an animal has at most {top}")
    if mode == "ex2":
        if len(set(nos)) != len(nos):
            problems.append(f"probe session numbers repeated: {nos}")
        pats = sorted({i["pattern"] for i in infos if i.get("pattern")})
        if len(pats) > 1:
            problems.append(f"probe sessions mix patterns: {pats}")
    for msg in problems:
        print("      " + paint(f"❌   {msg}", RED))
    return bool(problems), None


def main(folder: str, mode: str) -> int:
    evs = sorted(glob.glob(os.path.join(folder, "*_events.csv")))
    if not evs:
        print(f"no events files in {folder}")
        return 2

    groups: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
    for ev_path in evs:
        name = os.path.basename(ev_path)
        animal, date, time, sess = _parse_name(name)
        groups.setdefault((animal, date, time), []).append((sess, ev_path))

    n_pass = n_pending = 0
    for (animal, date, _time), items in sorted(groups.items()):
        results = []
        for sess, ev_path in sorted(items):
            kin_path = ev_path.replace("_events.csv", "_kinematics.csv")
            if not os.path.exists(kin_path):
                results.append((sess, ["missing kinematics file"], [], {}))
            elif os.path.getsize(ev_path) == 0:
                results.append((sess, ["events file is empty (session not "
                                       "closed normally)"], [], {}))
            else:
                results.append((sess, *check_session(ev_path, kin_path, mode)))
        paradigm = _paradigm(results[0][3]) if results else "?"
        print()
        print(paint(f"🦗  {animal}   ·   {paradigm}   ·   {date}", BOLD))
        print(paint(SEP, DIM))
        if any(r[3].get("mismatch") for r in results):
            animal_fail, pending = True, None  # the session lines below say why
        else:
            animal_fail, pending = _animal_level(mode, [r[3] for r in results])
        if pending:
            print("      " + paint(f"⏳   {pending}", YELLOW))
            n_pending += 1
        for sess, fails, warns, info in results:
            if fails:
                animal_fail = True
            print(_session_line(sess, fails, info) if not info.get("mismatch") else
                  f"  {paint('❌', RED)}  session {sess}   {info['trials']} trials, not checked further")
            for f in fails:
                print("      " + paint(f"❌   {f}", RED))
            for w in warns:
                print("      " + paint(f"⚠️   {w}", YELLOW))
        print(paint(SEP, DIM))
        if animal_fail:
            print("  " + paint("🏁  RESULT  FAIL", "1;31"))
        else:
            n_pass += 1
            print("  " + paint("🏁  RESULT  PASS" + ("  (sessions so far; animal incomplete)"
                                                    if pending else ""), "1;32"))
    print()
    total = len(groups)
    print(paint(f"📊  SUMMARY   [{mode}]  {n_pass}/{total} animals PASS"
                + (f" ({n_pending} incomplete)" if n_pending else ""),
                "1;32" if n_pass == total else "1;31"))
    return 0 if n_pass == total else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", required=True, choices=MODES)
    ap.add_argument("folder")
    a = ap.parse_args()  # usage errors exit 2
    raise SystemExit(main(a.folder, a.mode))
