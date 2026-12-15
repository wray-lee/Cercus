import hashlib
import math
import random
import re
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import numpy as np


def schema_condition_met(current: Any, expected: Any) -> bool:
    """Evaluate a ``visible_when`` condition's ``equals`` clause.

    ``expected`` may be a single value or a tuple/list of accepted values.
    Comparison is by string form so a schema may declare ``1`` against a
    widget holding ``1.0``.
    """
    if isinstance(expected, (tuple, list, set)):
        return any(str(current) == str(e) for e in expected)
    return str(current) == str(expected)


class BaseParadigm(ABC):
    """Abstract base class defining experiment protocol, trials, and stimulus rendering."""
    @staticmethod
    def _apply_random_seed(config: dict) -> None:
        raw = str(config.get("Random Seed", "Auto")).strip()
        if raw.lower() in ("auto", ""):
            seed = np.random.randint(0, 2**31 - 1)
        else:
            try:
                seed = int(raw)
            except ValueError:
                seed = np.random.randint(0, 2**31 - 1)
        random.seed(seed)
        np.random.seed(seed)
        config["Random Seed"] = seed

    @staticmethod
    def _collision_time_s(lv_s: float, init_deg: float) -> float:
        """Looming lead time from init_deg to collision: t = l/v · cot(θ0/2)."""
        t = math.tan(math.radians(init_deg / 2))
        return lv_s / t if t != 0 else 0.0

    def session_metadata(self) -> Dict[str, Any]:
        """Extra fields for the ``session_config`` event, valid after ``generate_trials``."""
        return {}

    @classmethod
    def _schema_default(cls, key: str) -> Any:
        return cls.get_parameter_schema()[key]["default"]

    @classmethod
    def get_telemetry_schema(cls) -> list:
        """Return field definitions for hardware telemetry parsing.
        Each entry: (raw_index, default_value, header_key)
        """
        return [
            (0, 0, "ard_time"),
            (1, 0, "dx"),
            (2, 0, "dy"),
            (3, 0, "dz"),
            (4, 0, "stim_state"),
        ]

    @classmethod
    def get_mock_generator(cls) -> Callable[[int], str]:
        """Return a function that generates mock serial data for this paradigm."""

        def generator(t_ard: int) -> str:
            return f"{t_ard},0,0,0,0"

        return generator

    @classmethod
    def get_sync_channels(cls) -> List[str]:
        """RESERVED — currently has no consumer.

        The dashboard Sync Block topology UI that once rendered these was
        removed in 35bf034; ``cfg["Sync Topology"]`` is still populated with
        ``[]`` and read by nothing. Live photodiode sync goes through
        ``_build_sync_markers`` instead. Overriding this has no effect.
        """
        return ["Sync Trigger"]

    # ------------------------------------------------------------------
    # Framework-level kinematic trigger (movement-gated trial start)
    # ------------------------------------------------------------------

    _KINEMATIC_GATE = {"param": "Execution Mode", "equals": "Kinematic"}

    @classmethod
    def get_kinematic_trigger_schema(cls) -> Dict[str, Dict[str, Any]]:
        """Framework-level movement-gated trial start channels.

        Returns ordinary schema entries (same contract as
        ``get_parameter_schema``) plus three optional trigger-specific keys:

        ``role``
            Binds the channel to a ``KinematicEngine.evaluate_trigger``
            argument: ``dist`` | ``angle`` | ``speed`` | ``speed_duration``.
            The worker reads this instead of hardcoding key names, so a
            paradigm may rename or substitute channels freely.
        ``enable_key``
            Name of the companion boolean flag. This is the ONLY definition of
            that name — both the UI checkbox and the worker's lookup derive
            from it, so the two cannot drift apart.
        ``enable_default``
            Initial state of that flag (default ``True``).

        Return ``{}`` to opt out entirely. Override to rename the gate, change
        defaults or bounds, or declare different channels.
        """
        g = cls._KINEMATIC_GATE
        return {
            "Trigger Dist (mm)": {
                "type": "float", "default": 5.0, "min": 0.0, "max": 1000.0,
                "label": "Trigger Dist (mm)", "role": "dist",
                "enable_key": "Trigger Dist Enabled", "enable_default": False,
                "visible_when": g,
            },
            "Trigger Angle (°)": {
                "type": "float", "default": 10.0, "min": 0.0, "max": 360.0,
                "label": "Trigger Angle (°)", "role": "angle",
                "enable_key": "Trigger Angle Enabled", "enable_default": False,
                "visible_when": g,
            },
            "Trigger Speed (units/s)": {
                "type": "float", "default": 0.0, "min": 0.0, "max": 10000.0,
                "label": "Trigger Speed (units/s)", "role": "speed",
                "enable_key": "Trigger Speed Enabled", "enable_default": True,
                "visible_when": g,
            },
            "Trigger Duration (ms)": {
                "type": "float", "default": 2000.0, "min": 0.0, "max": 60000.0,
                "label": "Trigger Duration (ms)", "role": "speed_duration",
                "enable_key": "Trigger Speed Enabled",  # shares the speed gate
                "visible_when": g,
            },
        }

    @classmethod
    def get_session_schema(cls) -> Dict[str, Dict[str, Any]]:
        """Session range of a launch: first session and how many to run from it.

        The paradigm owns its session count, so a paradigm with a fixed-size
        plan overrides this (default and max) instead of the dashboard knowing it.
        """
        return {
            "Session Number": {"type": "int", "default": 1, "min": 1, "label": "Session Start"},
            "Total Sessions": {"type": "int", "default": 2, "min": 1, "label": "Total Sessions"},
        }

    @classmethod
    def get_full_schema(cls) -> Dict[str, Dict[str, Any]]:
        """Single entry point for UI form generation and config coercion.

        Session range first, then paradigm-declared params, trigger channels
        appended last, so Execution Mode (the gate) renders above the rows it
        controls. A paradigm that declares a key of the same name WINS — one
        widget, its default.
        """
        merged: Dict[str, Dict[str, Any]] = {**cls.get_session_schema(), **cls.get_parameter_schema()}
        for k, v in cls.get_kinematic_trigger_schema().items():
            if k not in merged:
                merged[k] = v
        return merged

    @classmethod
    def kinematic_trigger_active(cls, config: dict) -> bool:
        """Whether the kinematic wait applies. One gate definition, read by
        both the UI (for visibility) and the worker (for control flow)."""
        for meta in cls.get_kinematic_trigger_schema().values():
            cond = meta.get("visible_when")
            if cond and schema_condition_met(config.get(cond["param"]), cond["equals"]):
                return True
        return False

    @classmethod
    @abstractmethod
    def get_available_patterns(cls) -> List[str]:
        pass

    @classmethod
    @abstractmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        """Return the paradigm's parameter declarations.

        Maps parameter name -> metadata dict. ``type`` is REQUIRED and must be
        one of: ``info`` (static label, not collected into config), ``choice``
        (requires ``choices``), ``bool``, ``int``, ``float``, ``string``,
        ``filepath``. An unrecognised tag renders as a plain text input and
        logs a warning.

        Recognised metadata keys: ``type``, ``default``, ``label``, ``choices``,
        ``min``, ``max`` (enforced on the widget and clamped in build_config),
        and ``visible_when`` — ``{'param': <other key>, 'equals': <value or
        tuple>}`` — which renders the entry only while that param matches.
        Hidden entries are not collected into the config.

        Keys are flattened onto the top level of the experiment config, so they
        must not collide with framework-reserved names (``Subject ID``,
        ``Total Sessions``, ``Screen Width (px)``, ``Debug Mode``, ...);
        ``build_config`` raises on collision.
        """
        pass

    @abstractmethod
    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        pass

    @abstractmethod
    def prepare_trial(self, trial_context: dict) -> str:
        pass

    def _build_sync_markers(self, is_active: bool, mode: str) -> List[dict]:
        """Generate photodiode sync marker Rect commands.

        mode: "dual" for 4 markers (dual-screen), "single" for 2 markers (single-screen)
        """
        margin = 10
        w, h = 60, 60
        half_w = self._win_w / 2.0
        half_h = self._win_h / 2.0
        odd = self._frame_counter % 2 == 1

        on = [1, 1, 1]
        off = [-1, -1, -1]

        if mode == "dual":
            outer_color = on if (is_active and odd) else off
            inner_color = on if is_active else off
            positions = [
                (-half_w + margin + w / 2, -half_h + margin + h / 2),
                (-half_w + margin + w * 1.5 + margin, -half_h + margin + h / 2),
                (half_w - margin - w * 1.5 - margin, -half_h + margin + h / 2),
                (half_w - margin - w / 2, -half_h + margin + h / 2),
            ]
            colors = [outer_color, inner_color, inner_color, outer_color]
        elif mode == "single":
            flash_color = on if (is_active and odd) else off
            active_color = on if is_active else off
            positions = [
                (half_w - margin - w * 1.5 - margin, -half_h + margin + h / 2),
                (half_w - margin - w / 2, -half_h + margin + h / 2),
            ]
            colors = [active_color, flash_color]
        else:
            return []

        cmds = []
        for i, (pos, color) in enumerate(zip(positions, colors)):
            cmds.append({
                "id": f"_sync_{i}",
                "type": "rect",
                "width": w,
                "height": h,
                "pos": pos,
                "fillColor": color,
                "lineColor": color,
                "lineWidth": 0,
            })
        return cmds

    def classify_response(self, engine: Any, trial_context: dict, trial_duration: float) -> dict:
        """Post-trial behavioral classification from accumulated kinematics.

        Default three-way: escape / startle / no_response.
        Override per paradigm for tuned thresholds.
        """
        disp = engine.cum_disp
        angle = abs(engine.cum_dz)
        speed = engine.effective_speed

        cfg = getattr(self, 'config', {})
        escape_mm = float(cfg.get('escape_threshold_mm', 15.0))
        escape_deg = float(cfg.get('escape_threshold_deg', 30.0))
        startle_mm = float(cfg.get('startle_threshold_mm', 5.0))
        startle_deg = float(cfg.get('startle_threshold_deg', 10.0))

        if disp > escape_mm or angle > escape_deg:
            response = "escape"
        elif disp > startle_mm or angle > startle_deg:
            response = "startle"
        else:
            response = "no_response"

        return {
            "response": response,
            "cum_disp": round(disp, 2),
            "cum_dz": round(angle, 2),
            "peak_speed": round(speed, 2),
        }

    @abstractmethod
    def process_frame(
        self, elapsed_time: float, trial_context: dict, hw_telemetry: dict
    ) -> Tuple[bool, List[dict], dict]:
        pass

    @abstractmethod
    def get_idle_frame(self, hw_telemetry: dict) -> Tuple[List[dict], dict]:
        pass


# ---------------------------------------------------------------------------
# Looming Paradigm (Multi-modal: Visual + Wind)
# ---------------------------------------------------------------------------

# 补充实验条件表（变 l/v + 冻结 loom + 异侧风），所有条件在同一 session 内交错。
# freeze_ttc_ms: 盘扩到该名义碰撞前时刻后停住（-308 ms @ l/v 120 = 42.6°）；
# contra: 风从屏幕对侧来。
_LV_SOAS_MS = (-600, -450, -373, -300, -225, -119)
LV_SUPPLEMENT_CONDITIONS = {
    **{f"A{i}": {"type": "looming_wind", "lv_ratio_ms": 120, "target_ttc_ms": s}
       for i, s in enumerate(_LV_SOAS_MS, 1)},
    **{f"B{i}": {"type": "looming_wind", "lv_ratio_ms": 240, "target_ttc_ms": s}
       for i, s in enumerate(_LV_SOAS_MS, 1)},
    "W120": {"type": "baseline_wind", "lv_ratio_ms": 120, "target_ttc_ms": None},
    "W240": {"type": "baseline_wind", "lv_ratio_ms": 240, "target_ttc_ms": None},
    "V120": {"type": "baseline_visual", "lv_ratio_ms": 120, "target_ttc_ms": None},
    "V240": {"type": "baseline_visual", "lv_ratio_ms": 240, "target_ttc_ms": None},
    "F1": {"type": "looming_wind", "lv_ratio_ms": 120, "target_ttc_ms": -228, "freeze_ttc_ms": -308},
    "F2": {"type": "looming_wind", "lv_ratio_ms": 120, "target_ttc_ms": -118, "freeze_ttc_ms": -308},
    "FV": {"type": "baseline_visual", "lv_ratio_ms": 120, "target_ttc_ms": None, "freeze_ttc_ms": -308},
    "C1": {"type": "looming_wind", "lv_ratio_ms": 120, "target_ttc_ms": -308, "contra": True},
    "C2": {"type": "looming_wind", "lv_ratio_ms": 120, "target_ttc_ms": -261, "contra": True},
}
_LV_CORE = (*(f"A{i}" for i in range(1, 7)), *(f"B{i}" for i in range(1, 7)),
            "W120", "W240", "V120", "V240")
_LV_EXTRA = ("F1", "F2", "FV", "C1", "C2")


# l/v 网格（每只动物 4 个 session，20/12/12/24）：
# S1 开头 2 个无经验纯视觉 Pre-V120（phase = pre_v_naive，任何风之前；勘误节 8），其后与原 S1 相同。
# S1-S3（另 42 试次）：16 格联合 looming_wind × 左右各 1 + 纯风每臂左右各 1 + 纯视觉（120 臂 2 次，60/180 臂各 1 次）。
# S4（24 试次，全在 l/v 120）：冻结 loom F1/F2 / 异侧风 C1 / 配对同侧 looming 3 格，每条件 4 次（左右各 2，EQ4）。
LV_GRID_PATTERN = "LV Grid (4 sessions, per animal)"
LV_GRID_SOAS_MS = {
    60: (-308, -261, -225, -180, -144, -119),
    120: (-373, -308, -261, -225, -119),
    180: (-600, -520, -480, -430, -287),
}
LV_GRID_SESSION_SIZES = (20, 12, 12, 24)
LV_GRID_PRE_V = 2  # S1 开头的 Pre-V120 个数
LV_GRID_CONDITIONS = {
    **{f"L{lv}_{-soa}": {"type": "looming_wind", "lv_ratio_ms": lv, "target_ttc_ms": soa}
       for lv, soas in LV_GRID_SOAS_MS.items() for soa in soas},
    **{f"W{lv}": {"type": "baseline_wind", "lv_ratio_ms": lv, "target_ttc_ms": None}
       for lv in LV_GRID_SOAS_MS},
    **{f"V{lv}": {"type": "baseline_visual", "lv_ratio_ms": lv, "target_ttc_ms": None}
       for lv in LV_GRID_SOAS_MS},
}
# S4 条件（冻结 / 异侧风取自补充实验表），每条件 4 次；与 S1-S3 的条件表分开，以免改变 S1-S3 的计划。
LV_GRID_S4_CONDITIONS = ("F1", "F2", "C1", "L120_308", "L120_225", "L120_119")
LV_GRID_ALL_CONDITIONS = {**LV_GRID_CONDITIONS,
                          **{c: LV_SUPPLEMENT_CONDITIONS[c] for c in ("F1", "F2", "C1")}}


class LoomingParadigm(BaseParadigm):
    """Multi-looming stimulus paradigm with expanding visual discs and wind triggers."""

    # Label angle = 2·atan(l/v ÷ |TTC|); retitle every pattern if this changes.
    LV_RATIO_MS = 120

    EXPERIMENT_PATTERNS = {
        "Baseline Visual": {
            "type": "baseline_visual",
            "target_ttc_ms": None,
            "lv_ratio_ms": LV_RATIO_MS,
        },
        "Baseline Wind": {
            "type": "baseline_wind",
            "target_ttc_ms": None,
            "lv_ratio_ms": None,
        },
        "Looming + Wind (TTC -541ms / 25°)": {
            "type": "looming_wind",
            "target_ttc_ms": -541,
            "lv_ratio_ms": LV_RATIO_MS,
        },
        "Looming + Wind (TTC -373ms / 35.7°)": {
            "type": "looming_wind",
            "target_ttc_ms": -373,
            "lv_ratio_ms": LV_RATIO_MS,
        },
        "Looming + Wind (TTC -308ms / 42.6°)": {
            "type": "looming_wind",
            "target_ttc_ms": -308,
            "lv_ratio_ms": LV_RATIO_MS,
        },
        "Looming + Wind (TTC -261ms / 49.4°)": {
            "type": "looming_wind",
            "target_ttc_ms": -261,
            "lv_ratio_ms": LV_RATIO_MS,
        },
        "Looming + Wind (TTC -225ms / 56.1°)": {
            "type": "looming_wind",
            "target_ttc_ms": -225,
            "lv_ratio_ms": LV_RATIO_MS,
        },
        "Looming + Wind (TTC -119ms / 90.5°)": {
            "type": "looming_wind",
            "target_ttc_ms": -119,
            "lv_ratio_ms": LV_RATIO_MS,
        },
        "Looming + Wind (TTC 0ms / 180°)": {
            "type": "looming_wind",
            "target_ttc_ms": 0,
            "lv_ratio_ms": LV_RATIO_MS,
        },
        "Looming + Wind (TTC +200ms)": {
            "type": "looming_wind",
            "target_ttc_ms": 200,
            "lv_ratio_ms": LV_RATIO_MS,
        },
        # 混合范式：sessions = 一个 block 拆成几个 session。2 = 每个条件每个 session
        # 出现一次、左右各在一个 session；1 = 同一 session 内左右各一次。
        "LV Supplement: Core (16 cond x L/R, 2 sessions)": {
            "type": "lv_mixed", "conditions": _LV_CORE, "sessions": 2,
        },
        "LV Supplement: Full (21 cond x L/R, 2 sessions)": {
            "type": "lv_mixed", "conditions": _LV_CORE + _LV_EXTRA, "sessions": 2,
        },
        "LV Supplement: Freeze + Contra Cohort (12 trials)": {
            "type": "lv_mixed", "conditions": _LV_EXTRA + ("W120",), "sessions": 1,
        },
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        self.config = config or {}
        self._mixed_calls = 0
        self.viewing_distance_cm = float(self.config.get("Viewing Distance (cm)", 30.0))
        self.screen_width_cm = float(self.config.get("Screen Width (cm)", 53.0))

        screen_w_px = int(self.config.get("Screen Width (px)", 3840))
        screen_h_px = int(self.config.get("Screen Height (px)", 1080))
        bezel_width_px = int(self.config.get("Bezel Width (px)", 0))

        self.init_deg = 2.0
        self.max_deg = 179.0
        self._baseline_delay = 1.0
        self._baseline_post = 1.5

        self.scale = 0.3 if debug_mode else 1.0
        self._win_w = screen_w_px // 3 if debug_mode else screen_w_px
        self._win_h = screen_h_px // 2 if debug_mode else screen_h_px
        self._frame_counter = 0

        if debug_mode:
            self.per_screen_w_px = screen_w_px // 6
            self.c_l = -screen_w_px // 12
            self.c_r = screen_w_px // 12
            self.mask_w = screen_w_px // 6
            self.mask_h = screen_h_px // 3
        else:
            self.per_screen_w_px = screen_w_px // 2
            half_bezel = bezel_width_px // 2
            self.c_l = -(screen_w_px // 4 + half_bezel)
            self.c_r = screen_w_px // 4 + half_bezel
            self.mask_w = screen_w_px // 2
            self.mask_h = screen_h_px

        self.init_px = self._deg_to_pix(self.init_deg)

    @classmethod
    def get_available_patterns(cls) -> List[str]:
        return list(cls.EXPERIMENT_PATTERNS.keys())

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        return {
            "Execution Mode": {
                "type": "choice",
                "default": "Kinematic",
                "choices": ["Kinematic", "Auto", "Manual"],
                "label": "Execution Mode",
            },
            "Number of Repetitions": {
                "type": "int",
                "default": 9,
                "min": 1,
                "max": 9999,
                "label": "Number of Repetitions",
            },
            "Random Seed": {
                "type": "string",
                "default": "42",
                "label": "Random Seed",
            },
            "Bezel Width (px)": {
                "type": "int",
                "default": 0,
                "min": 0,
                "max": 200,
                "label": "Bezel Width (px)",
            },
            "note": {
                "type": "info",
                "label": "This paradigm has fixed experiment patterns. Select a pattern above.",
            },
        }

    @classmethod
    def get_sync_channels(cls) -> List[str]:
        return ["Trial Active", "Phase Flip"]

    def _build_stimulus_commands(self, side: str, theta: float, stim_active: bool = False) -> List[dict]:
        r_px_l = self._deg_to_pix(theta if side in ("left", "both") else self.init_deg)
        r_px_r = self._deg_to_pix(theta if side in ("right", "both") else self.init_deg)

        # ── 色彩空间 (PsychoPy RGB: -1=纯黑, 0=中灰, +1=纯白) ──
        _gray = [0, 0, 0]       # 中性灰背景
        _black = [-1, -1, -1]   # 纯黑刺激物

        bg_l = {
            "id": "_bg_l",
            "type": "rect",
            "width": self.mask_w,
            "height": self.mask_h,
            "pos": (self.c_l, 0),
            "fillColor": _gray,
            "lineColor": _gray,
            "lineWidth": 0,
        }
        bg_r = {
            "id": "_bg_r",
            "type": "rect",
            "width": self.mask_w,
            "height": self.mask_h,
            "pos": (self.c_r, 0),
            "fillColor": _gray,
            "lineColor": _gray,
            "lineWidth": 0,
        }
        # ── 圆形刺激 (纯黑 Looming Disk) ──
        # edges=256: 高精度多边形拟合，减少大半径锯齿
        # lineWidth=0 + lineColor=fillColor: 消除描边伪影
        stim_l = {
            "id": "stim_l",
            "type": "circle",
            "radius": r_px_l,
            "pos": (self.c_l, 0),
            "fillColor": _black,
            "lineColor": _black,
            "lineWidth": 0,
            "edges": 256,
        }
        stim_r = {
            "id": "stim_r",
            "type": "circle",
            "radius": r_px_r,
            "pos": (self.c_r, 0),
            "fillColor": _black,
            "lineColor": _black,
            "lineWidth": 0,
            "edges": 256,
        }
        bezel = {
            "id": "_bezel",
            "type": "rect",
            "width": 0,
            "height": self.mask_h * 1.5,
            "pos": (0, 0),
            "fillColor": _gray,
            "lineColor": _gray,
            "lineWidth": 0,
        }

        sync = self._build_sync_markers(stim_active, "dual")
        if side == "left":
            return [bg_l, stim_l, bg_r, stim_r, bezel, *sync]
        elif side == "right":
            return [bg_r, stim_r, bg_l, stim_l, bezel, *sync]
        else:
            return [bg_l, bg_r, stim_l, stim_r, bezel, *sync]

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        p = self.EXPERIMENT_PATTERNS[pattern_key]

        # 固定随机种子：若配置包含 Random Seed，则打乱顺序可复现
        if "Random Seed" in self.config:
            self._apply_random_seed(self.config)

        if p["type"] == "lv_mixed":
            return self._generate_mixed_trials(p)

        reps = max(1, int(self.config.get("Number of Repetitions", 9)))
        directions = ["left"] * reps + ["right"] * reps

        # 约束随机化：重排直到任意一侧连续出现不超过 2 次（禁止 LLL/RRR 聚集）
        attempts = 0
        while attempts < 1000:
            random.shuffle(directions)
            attempts += 1
            if self._max_consecutive(directions) <= 2:
                break

        trials = []
        for direction in directions:
            d = {
                "type": p["type"],
                "target_ttc_ms": p["target_ttc_ms"],
                "lv_ratio_ms": p["lv_ratio_ms"],
            }
            if p["type"] == "baseline_visual":
                d["wind_dir"], d["screen_side"] = "none", direction
            else:
                d["wind_dir"], d["screen_side"] = direction, direction
            trials.append(d)
        return trials

    def _generate_mixed_trials(self, p: dict) -> List[Dict[str, Any]]:
        """One session of an interleaved block (Number of Repetitions is ignored).

        The block plan is a pure function of (Subject ID, block index), not the
        seed: the worker re-rolls "Auto" seeds every launch, and session k of a
        block may be run in a later launch with Session Number = k and must
        still get the complementary sides.
        """
        n = p["sessions"]
        s = int(self.config.get("Session Number", 1)) - 1 + self._mixed_calls
        self._mixed_calls += 1
        rng = random.Random(f"{self.config.get('Subject ID', '')}/{p['conditions']}/{s // n}")

        conds = p["conditions"]
        if n == 1:
            items = [(c, side) for c in conds for side in ("left", "right")]
        else:
            # 第一个 session 左右各半（奇数个条件时差 1），第二个 session 取反
            first = (["left", "right"] * len(conds))[:len(conds)]
            rng.shuffle(first)
            flip = {"left": "right", "right": "left"}
            items = [(c, side if s % n == 0 else flip[side]) for c, side in zip(conds, first)]
        keys = [lambda x: x[1]]
        if len({LV_SUPPLEMENT_CONDITIONS[c]["lv_ratio_ms"] for c, _ in items}) > 1:
            keys.append(lambda x: LV_SUPPLEMENT_CONDITIONS[x[0]]["lv_ratio_ms"])
        order = self._constrained_order(items, keys, rng)

        trials = []
        for cond, side in order:
            c = LV_SUPPLEMENT_CONDITIONS[cond]
            d = {
                "type": c["type"],
                "target_ttc_ms": c["target_ttc_ms"],
                "lv_ratio_ms": c["lv_ratio_ms"],
                "condition": cond,
                "screen_side": side,
            }
            if c["type"] == "baseline_visual":
                d["wind_dir"] = "none"
            elif c.get("contra"):
                d["wind_dir"] = "right" if side == "left" else "left"
            else:
                d["wind_dir"] = side
            if "freeze_ttc_ms" in c:
                d["freeze_ttc_ms"] = c["freeze_ttc_ms"]
            trials.append(d)
        return trials

    @staticmethod
    def _constrained_order(items: list, keys: list, rng: random.Random,
                           max_run: Union[int, List[int]] = 2) -> list:
        """Random order where no key repeats more than max_run times in a row.

        max_run is one value for all keys, or one per key. Greedy random build
        with restart; rejection-shuffling is ~1e-4 accept for the 21-condition block.
        """
        runs = [max_run] * len(keys) if isinstance(max_run, int) else list(max_run)
        for _ in range(1000):
            pool, seq = list(items), []
            while pool:
                ok = [x for x in pool if not any(
                    len(seq) >= r and all(k(y) == k(x) for y in seq[-r:])
                    for k, r in zip(keys, runs))]
                if not ok:
                    break
                x = rng.choice(ok)
                pool.remove(x)
                seq.append(x)
            else:
                return seq
        raise RuntimeError("No trial order satisfies the run-length constraints")

    @staticmethod
    def _max_consecutive(directions: List[str]) -> int:
        """Return the length of the longest run of identical directions."""
        best = 0
        run = 0
        prev = None
        for d in directions:
            run = run + 1 if d == prev else 1
            best = max(best, run)
            prev = d
        return best

    def _trial_lv_s(self, trial_context: dict) -> float:
        """l/v in seconds; a labelled condition without l/v is an error, not 120."""
        lv = trial_context.get("lv_ratio_ms")
        if lv is None:
            if "condition" in trial_context:
                raise ValueError(f"trial {trial_context['condition']!r} has no lv_ratio_ms")
            lv = self.LV_RATIO_MS
        return lv / 1000.0

    def prepare_trial(self, trial_context: dict) -> str:
        # 强制静默期：刺激结束后继续录制，确保数据窗口完整
        self._post_delay = random.uniform(1.5, 2.5)
        self._trial_lv_s(trial_context)  # 带 condition 标签却缺 l/v 的试次在此报错
        if trial_context["type"] == "looming_wind":
            wind_dir = trial_context.get("wind_dir", "none")
            if wind_dir == "none":
                return ""
            lv_s = self._trial_lv_s(trial_context)
            t_col_s = self._collision_time_s(lv_s, self.init_deg)
            delay_ms = max(
                0, int(round(t_col_s * 1000)) + trial_context["target_ttc_ms"]
            )
            dir_char = "R" if wind_dir == "right" else "L"
            return f"<{dir_char},{delay_ms}>"
        elif trial_context["type"] == "baseline_wind":
            # 使用 looming 同一 l/v 计算等效静默期（试次带 l/v 时按试次）
            lv_s = self._trial_lv_s(trial_context)
            t_col_s = self._collision_time_s(lv_s, self.init_deg)

            # baseline_delay 严格对齐 looming 的前导时间 (约 6.88秒)
            self._baseline_delay = t_col_s
            self._baseline_post = random.uniform(1.0, 2.0)

            wind_dir = trial_context.get("wind_dir", "none")
            if wind_dir != "none":
                dir_char = "R" if wind_dir == "right" else "L"
                delay_ms = int(round(self._baseline_delay * 1000))
                return f"<{dir_char},{delay_ms}>"
        return ""

    def _deg_to_pix(self, deg: float) -> float:
        deg = min(deg, 179.99)
        r_cm = math.tan(math.radians(deg / 2.0)) * self.viewing_distance_cm
        px = r_cm * (self.per_screen_w_px / self.screen_width_cm) * self.scale
        return min(px, self.per_screen_w_px * 2.0)

    def get_idle_frame(self, hw_telemetry: dict) -> Tuple[List[dict], dict]:
        cmds = self._build_stimulus_commands("both", self.init_deg)
        tel = {
            "phase": "Idle",
            "hw_cmd": None,
            "ui_color": "cyan",
            "ui_metrics": {
                "theta": self.init_deg,
                "side": "—",
                **hw_telemetry,
            },
            "ui_twin": {
                "side": "—",
                "radius_ratio": self._deg_to_pix(self.init_deg) / self.per_screen_w_px,
            },
        }
        return cmds, tel

    def build_prewarm_commands(self) -> List[dict]:
        """Force-allocate GPU buffers at max radius before any trial starts.

        圆形以灰色填充（与背景同色），确保不可见；
        但 GPU 纹理/VBO 已按最大半径完成分配。
        后续试次首帧只需轻量属性更新（radius + fillColor）。
        """
        _gray = [0, 0, 0]
        max_r = self._deg_to_pix(self.max_deg)
        return [
            {"id": "_bg_l", "type": "rect", "width": self.mask_w, "height": self.mask_h,
             "pos": (self.c_l, 0), "fillColor": _gray, "lineColor": _gray, "lineWidth": 0},
            {"id": "_bg_r", "type": "rect", "width": self.mask_w, "height": self.mask_h,
             "pos": (self.c_r, 0), "fillColor": _gray, "lineColor": _gray, "lineWidth": 0},
            {"id": "stim_l", "type": "circle", "radius": max_r, "pos": (self.c_l, 0),
             "fillColor": _gray, "lineColor": _gray, "lineWidth": 0, "edges": 256},
            {"id": "stim_r", "type": "circle", "radius": max_r, "pos": (self.c_r, 0),
             "fillColor": _gray, "lineColor": _gray, "lineWidth": 0, "edges": 256},
            {"id": "_bezel", "type": "rect", "width": 0, "height": self.mask_h * 1.5,
             "pos": (0, 0), "fillColor": _gray, "lineColor": _gray, "lineWidth": 0},
        ]

    def process_frame(
        self, elapsed_time: float, trial_context: dict, hw_telemetry: dict
    ) -> Tuple[bool, List[dict], dict]:
        self._frame_counter += 1
        t_type = trial_context["type"]
        side = trial_context["screen_side"]

        is_done = False
        theta = self.init_deg
        hw_cmd = None
        phase = "Trial"
        stim_active = 0
        wind_active = 0

        if t_type in ["looming_wind", "baseline_visual"]:
            lv_s = self._trial_lv_s(trial_context)
            t_col = self._collision_time_s(lv_s, self.init_deg)
            freeze_ms = trial_context.get("freeze_ttc_ms")

            # 严格依据时间轴进行状态切片
            # 刺激结束后进入静默录制窗口（PostStimulus），确保数据采集完整
            if elapsed_time >= t_col + 1.0 + self._post_delay:
                is_done = True
                phase = "PostStimulus_End"
            elif elapsed_time >= t_col + 1.0:
                theta = self.init_deg
                phase = "PostStimulus"
                stim_active = 0
            elif freeze_ms is not None and elapsed_time >= t_col + freeze_ms / 1000.0:
                # 冻结 loom：停在名义 freeze_ttc_ms 时刻的视角，保持到名义碰撞后 1 s；
                # 名义碰撞时刻仍切到 Collision_TTC0，下游 QC/分析的锚点不变
                theta = math.degrees(2 * math.atan(lv_s / (-freeze_ms / 1000.0)))
                phase = "Frozen" if elapsed_time < t_col else "Collision_TTC0"
                stim_active = 1
            elif elapsed_time >= t_col:
                theta = self.max_deg
                # 越过 TTC=0 瞬间，发射特征 Phase 触发 Worker 记录
                phase = "Collision_TTC0"
                stim_active = 1
            else:
                delta = max(t_col - elapsed_time, 0.001)
                theta = math.degrees(2 * math.atan(lv_s / delta))
                theta = min(theta, self.max_deg)
                phase = "Looming"
                stim_active = 1

        elif t_type == "baseline_wind":
            if elapsed_time >= (self._baseline_delay + self._baseline_post + self._post_delay):
                is_done = True
            elif elapsed_time >= (self._baseline_delay + self._baseline_post):
                phase = "PostStimulus"
                theta = self.init_deg
                stim_active = 0
            else:
                phase = "Baseline"
                theta = self.init_deg
                stim_active = 1

        cmds = self._build_stimulus_commands(side, theta, bool(stim_active))

        ui_color = (
            "lime"
            if phase in ("Looming", "Frozen")
            else ("yellow" if phase == "Collision_TTC0"
            else ("gray" if phase in ("PostStimulus", "PostStimulus_End")
            else ("orange" if phase == "Baseline" else "cyan")))
        )
        radius_ratio = self._deg_to_pix(theta) / self.per_screen_w_px
        tel = {
            "phase": phase,
            "hw_cmd": hw_cmd,
            "ui_color": ui_color,
            "ui_metrics": {
                "theta": round(theta, 1),
                "side": side,
                **hw_telemetry,
            },
            "ui_twin": {
                "side": side,
                "radius_ratio": radius_ratio,
            },
        }
        return is_done, cmds, tel


class LoomingGridParadigm(LoomingParadigm):
    """Per-animal l/v grid (4 sessions, 20/12/12/24): same stimulus as Looming, own panel.

    The plan is a pure function of Subject ID, so Number of Repetitions and
    Random Seed do not exist here and Manual mode (unbounded sessions) is refused.
    """

    EXPERIMENT_PATTERNS = {
        LV_GRID_PATTERN: {"type": "lv_grid", "sessions": len(LV_GRID_SESSION_SIZES)},
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        super().__init__(debug_mode, config)
        self._grid_plans: Dict[str, tuple] = {}
        self._session_meta: Dict[str, Any] = {}

    @classmethod
    def get_session_schema(cls) -> Dict[str, Dict[str, Any]]:
        n = len(LV_GRID_SESSION_SIZES)
        schema = super().get_session_schema()
        schema["Session Number"]["max"] = n
        schema["Total Sessions"].update(default=n, max=n)
        return schema

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        schema = super().get_parameter_schema()
        schema["Execution Mode"]["choices"] = ["Kinematic", "Auto"]
        del schema["Number of Repetitions"], schema["Random Seed"]
        schema["note"]["label"] = (
            "4 sessions per animal (20/12/12/24). Use one Subject ID ending in the animal number "
            "(e.g. cricket_007) for all of them. To resume, set Session Start = k: Total Sessions "
            "is capped so the run ends at session 4.")
        return schema

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        self._apply_random_seed(self.config)  # only records the seed; the plan does not use it
        return self._generate_grid_trials(self.EXPERIMENT_PATTERNS[pattern_key])

    def session_metadata(self) -> Dict[str, Any]:
        return dict(self._session_meta)

    def _generate_grid_trials(self, p: dict) -> List[Dict[str, Any]]:
        """One session of the 68-trial l/v grid; the plan is fixed per animal.

        The 3-session plan is a pure function of Subject ID (see ``_lv_grid_plan``),
        so a later launch with Session Number = k returns the same session k.
        """
        n = p["sessions"]
        start = int(self.config.get("Session Number", 1)) - 1
        total = self.config.get("Total Sessions")
        if total is not None and (int(total) == -1 or start + int(total) > n):
            raise ValueError(
                f"{LV_GRID_PATTERN} has {n} sessions: Session Number={start + 1} with "
                f"Total Sessions={total} would run outside sessions 1-{n} "
                "(Manual mode, Total Sessions=-1, is not supported)")
        s = start + self._mixed_calls
        self._mixed_calls += 1
        if not 0 <= s < n:
            raise ValueError(f"{LV_GRID_PATTERN} has no session {s + 1} (valid: 1-{n})")

        subject = str(self.config.get("Subject ID", ""))
        if subject not in self._grid_plans:
            self._grid_plans[subject] = self._lv_grid_plan(subject)
        plan_seed, animal_idx, sessions = self._grid_plans[subject]
        self._session_meta = {"pattern": LV_GRID_PATTERN, "plan_seed": plan_seed,
                              "animal_index": animal_idx, "grid_session": s + 1}

        trials = []
        for cond, side in sessions[s]:
            c = LV_GRID_ALL_CONDITIONS[cond]
            d = {
                "type": c["type"],
                "target_ttc_ms": c["target_ttc_ms"],
                "lv_ratio_ms": c["lv_ratio_ms"],
                "condition": cond,
                "screen_side": side,
                "wind_dir": "none" if c["type"] == "baseline_visual" else side,
            }
            if s == 0 and len(trials) < LV_GRID_PRE_V:
                d["phase"] = "pre_v_naive"  # Pre-V: excluded from every primary test by this field
            if s == 3:  # S4: explicit freeze / contra columns on every trial
                d["freeze_ttc_ms"] = c.get("freeze_ttc_ms")
                d["contra"] = bool(c.get("contra"))
                if d["contra"]:
                    d["wind_dir"] = "right" if side == "left" else "left"
            trials.append(d)
        return trials

    @classmethod
    def _lv_grid_plan(cls, subject_id: str) -> tuple:
        """(plan_seed, animal_index, [session items]) for one animal.

        Constraints, all enforced or the plan raises (never silently truncated):
        session sizes 20/12/12, S1 opening with 2 naive V120 (``_lv_grid_pre_v``);
        otherwise the 42-trial grid: the two trials of a looming cell (and of V120)
        sit in different sessions, one per side; S1 = 6 pure-wind + 12 looming,
        S2/S3 = 10 looming + 2 visual; no side or l/v arm more than twice in a
        row; every session exactly side-balanced. V60 and V180 sit on opposite
        sides, and V60's side alternates with the animal number (trailing 1-4
        digits of Subject ID), so any 2 consecutive animals are balanced.
        """
        m = re.search(r"(?<!\d)(\d{1,4})$", subject_id)
        if not m:
            raise ValueError(
                f"{LV_GRID_PATTERN} needs a stable Subject ID ending in the animal number "
                f"of 1-4 digits (e.g. cricket_007) and the same ID for all 3 sessions; "
                f"got {subject_id!r} (timestamp IDs from the New button do not qualify)")
        idx = int(m.group(1))
        plan_seed = int(hashlib.sha256(f"lv-grid-42/{subject_id}".encode()).hexdigest()[:8], 16)
        rng = random.Random(plan_seed)
        flip = {"left": "right", "right": "left"}
        v60 = "left" if idx % 2 == 0 else "right"
        v180 = flip[v60]
        looming = [c for c, v in LV_GRID_CONDITIONS.items() if v["type"] == "looming_wind"]
        wind = [(f"W{lv}", side) for lv in LV_GRID_SOAS_MS for side in ("left", "right")]

        def lv_of(x: tuple) -> int:
            return LV_GRID_CONDITIONS[x[0]]["lv_ratio_ms"]

        def side_of(x: tuple) -> str:
            return x[1]

        def imbalance(items: list) -> int:
            return abs(sum(1 if side == "left" else -1 for _, side in items))

        for _ in range(5000):
            cells = looming[:]
            rng.shuffle(cells)
            sess: List[list] = [list(wind), [], []]
            for cell, (a, b) in zip(cells, [(0, 1)] * 6 + [(0, 2)] * 6 + [(1, 2)] * 4):
                first = rng.choice(["left", "right"])
                sess[a].append((cell, first))
                sess[b].append((cell, flip[first]))
            side_120 = rng.choice(["left", "right"])
            small, big = ("V60", "V180") if rng.random() < 0.5 else ("V180", "V60")
            vis_side = {"V60": v60, "V180": v180}
            sess[1] += [("V120", side_120), (small, vis_side[small])]
            sess[2] += [("V120", flip[side_120]), (big, vis_side[big])]
            if any(imbalance(it) for it in sess):
                continue
            try:
                ordered = [cls._constrained_order(it, [side_of, lv_of], rng) for it in sess]
            except RuntimeError:
                continue
            # S4 and Pre-V draw from their own streams, so S2-S4 are identical to efd0271
            ordered[0] = cls._lv_grid_pre_v(ordered[0], idx, plan_seed)
            assert [len(o) for o in ordered] == list(LV_GRID_SESSION_SIZES[:3])
            return plan_seed, idx, ordered + [cls._lv_grid_s4(plan_seed)]
        raise RuntimeError(f"No {LV_GRID_PATTERN} plan satisfies the constraints for {subject_id!r}")

    @classmethod
    def _lv_grid_pre_v(cls, s1: list, idx: int, plan_seed: int) -> list:
        """Prepend the 2 naive V120 trials (one per side; even animal numbers start left).

        The other 18 S1 trials keep their order unless the junction breaks the
        side / l/v run limit (2); then only those 18 are reshuffled, from their own stream.
        """
        first = "left" if idx % 2 == 0 else "right"
        pre = [("V120", first), ("V120", "right" if first == "left" else "left")]
        keys = [lambda x: x[1], lambda x: LV_GRID_CONDITIONS[x[0]]["lv_ratio_ms"]]

        def ok(seq: list) -> bool:
            return all(len({k(y) for y in seq[i:i + 3]}) > 1
                       for k in keys for i in range(len(seq) - 2))

        rng = random.Random(f"{plan_seed}/pre_v")
        for _ in range(1000):
            if ok(pre + s1):
                return pre + s1
            s1 = cls._constrained_order(s1, keys, rng)
        raise RuntimeError("No S1 order fits after the Pre-V trials")

    @classmethod
    def _lv_grid_s4(cls, plan_seed: int) -> list:
        """S4 (EQ4): each condition 4 times, 2 left and 2 right (12 / 12); no side more
        than twice in a row, no condition back-to-back."""
        rng = random.Random(f"{plan_seed}/s4")
        items = [(c, side) for c in LV_GRID_S4_CONDITIONS for side in ("left", "right") * 2]
        return cls._constrained_order(items, [lambda x: x[1], lambda x: x[0]], rng, [2, 1])


# 开窗前沿小探针（12-16 揭盲后）：全 l/v 120，6 条件被试内交错。每 session 12 试次 =
# 6 条件 × 左右各 1（自身左右对称的完整块）；默认 2 session（24 试次/只），必要时加跑第 3 场。
# 不含 bv 与 Pre-V。角度标签 = 2·atan(120 / |TTC|)。
PROBE_PATTERN = "Opening-Edge Probe (l/v 120, 12 trials per session)"
PROBE_FAR_PATTERN = "Opening-Edge Far Probe (l/v 120, 12 trials per session)"
PROBE_LV_MS = 120
PROBE_TTC_MS = (-800, -583, -450, -373, -308)
# 探针专用纯风：给风延迟对齐 L120_800（6875 - 800），不用 Looming/LoomingGrid 的 W120 = 6875 ms。
PROBE_W_DELAY_MS = 6075
PROBE_CONDITIONS = {
    "W120_PROBE": {"type": "baseline_wind", "lv_ratio_ms": PROBE_LV_MS, "target_ttc_ms": None},
    **{f"L120_{-t}": {"type": "looming_wind", "lv_ratio_ms": PROBE_LV_MS, "target_ttc_ms": t}
       for t in PROBE_TTC_MS},
}
PROBE_FAR_CONDITIONS = {
    "W120_PROBE": {"type": "baseline_wind", "lv_ratio_ms": PROBE_LV_MS, "target_ttc_ms": None,
                   "wind_delay_ms": PROBE_W_DELAY_MS, "contra": False},
    "W120_FAR": {"type": "baseline_wind", "lv_ratio_ms": PROBE_LV_MS, "target_ttc_ms": None,
                 "wind_delay_ms": 3675, "contra": False},
    **{f"L120_{-t}": {"type": "looming_wind", "lv_ratio_ms": PROBE_LV_MS, "target_ttc_ms": t, "contra": False}
       for t in (-800, -2000, -3200)},
    "C120_800": {"type": "looming_wind", "lv_ratio_ms": PROBE_LV_MS, "target_ttc_ms": -800, "contra": True},
}


class OpeningEdgeProbeParadigm(LoomingParadigm):
    """Opening-edge probe at l/v 120: W120_PROBE (wind at 6075 ms) + 5 looming+wind SOAs, 12 trials per session
    (each condition once per side); 2 sessions by default, a 3rd if needed.

    Same stimulus as Looming. Session k's order is a pure function of (Subject ID, k),
    so any Session Number can be launched on its own; Manual mode is refused.
    """

    EXPERIMENT_PATTERNS = {
        PROBE_PATTERN: {"type": "opening_edge_probe"},
        PROBE_FAR_PATTERN: {"type": "opening_edge_far_probe"},
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        super().__init__(debug_mode, config)
        self._session_meta: Dict[str, Any] = {}

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        schema = super().get_parameter_schema()
        schema["Execution Mode"]["choices"] = ["Kinematic", "Auto"]
        del schema["Number of Repetitions"], schema["Random Seed"]
        schema["note"]["label"] = (
            "Opening-edge probe: 12 trials per session, 2 sessions per animal (3rd if needed). "
            "Use one Subject ID ending in the animal number (e.g. cricket_007) for all of them.")
        return schema

    @staticmethod
    def angle_deg(ttc_ms: int) -> float:
        return round(math.degrees(2 * math.atan(PROBE_LV_MS / abs(ttc_ms))), 1)

    def session_metadata(self) -> Dict[str, Any]:
        return dict(self._session_meta)

    def prepare_trial(self, trial_context: dict) -> str:
        cmd = super().prepare_trial(trial_context)
        if trial_context["type"] == "baseline_wind":  # pure wind per-condition delay (default 6075 ms)
            delay_ms = int(trial_context.get("wind_delay_ms", PROBE_W_DELAY_MS))
            self._baseline_delay = delay_ms / 1000.0
            cmd = cmd and f"{cmd[:3]}{delay_ms}>"
        return cmd

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        self._apply_random_seed(self.config)  # only records the seed; the plan does not use it
        spec = self.EXPERIMENT_PATTERNS[pattern_key]  # unknown pattern -> KeyError
        if self.config.get("Execution Mode") == "Manual":
            raise ValueError(f"{pattern_key} does not support Manual mode (use Kinematic or Auto)")
        start = int(self.config.get("Session Number", 1)) - 1
        total = self.config.get("Total Sessions")
        if start < 0 or (total is not None and int(total) < 1):
            raise ValueError(f"{pattern_key} needs Session Number >= 1 and a finite Total Sessions "
                             f"(got {start + 1}, {total}; Manual / -1 is not supported)")
        s = start + self._mixed_calls
        self._mixed_calls += 1

        subject = str(self.config.get("Subject ID", ""))
        m = re.search(r"(?<!\d)(\d{1,4})$", subject)
        if not m:
            raise ValueError(f"{pattern_key} needs a stable Subject ID ending in the animal number "
                             f"of 1-4 digits (e.g. cricket_007); got {subject!r}")
        is_far = spec["type"] == "opening_edge_far_probe"
        conds = PROBE_FAR_CONDITIONS if is_far else PROBE_CONDITIONS
        seed_ns = "opening-edge-far-probe" if is_far else "opening-edge-probe"
        plan_seed = int(hashlib.sha256(f"{seed_ns}/{subject}".encode()).hexdigest()[:8], 16)
        lead_ms = int(round(self._collision_time_s(PROBE_LV_MS / 1000, self.init_deg) * 1000))
        self._session_meta = {
            "pattern": pattern_key, "plan_seed": plan_seed, "animal_index": int(m.group(1)),
            "probe_session": s + 1, "trials_per_condition_side": 1,
            "conditions": {c: {**v, "angle_deg": v["target_ttc_ms"] and self.angle_deg(v["target_ttc_ms"]),
                               "wind_delay_ms": v.get("wind_delay_ms", PROBE_W_DELAY_MS)
                               if v["target_ttc_ms"] is None else lead_ms + v["target_ttc_ms"]}
                           for c, v in conds.items()},
        }

        rng = random.Random(f"{plan_seed}/s{s + 1}")
        items = [(c, side) for c in conds for side in ("left", "right")]
        order = self._constrained_order(items, [lambda x: x[1], lambda x: x[0]], rng, [2, 1])
        flip = {"left": "right", "right": "left"}
        return [{**conds[c], "condition": c, "screen_side": side,
                 "wind_dir": flip[side] if conds[c].get("contra") else side}
                for c, side in order]


# ---------------------------------------------------------------------------
# Classic Looming Paradigm (Visual only, configurable)
# ---------------------------------------------------------------------------


class ClassicLoomingParadigm(BaseParadigm):
    """Classic single-axis looming stimulus paradigm with configurable visual parameters."""

    EXPERIMENT_PATTERNS = {
        "Classic Looming (Random L/R)": "Random L/R",
        "Classic Looming (Always Left)": "Always Left",
        "Classic Looming (Always Right)": "Always Right",
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        self.config = config or {}
        self.viewing_distance_cm = float(self.config.get("Viewing Distance (cm)", 30.0))
        self.screen_width_cm = float(self.config.get("Screen Width (cm)", 53.0))
        self.lv_ratio_ms = float(
            self.config.get("l/v Ratio (ms)", self._schema_default("l/v Ratio (ms)"))
        )
        self.init_deg = float(
            self.config.get(
                "Initial Degree (°)", self._schema_default("Initial Degree (°)")
            )
        )
        self.max_deg = float(
            self.config.get(
                "Final Degree (°)", self._schema_default("Final Degree (°)")
            )
        )

        screen_w_px = int(self.config.get("Screen Width (px)", 3840))
        screen_h_px = int(self.config.get("Screen Height (px)", 1080))
        bezel_width_px = int(self.config.get("Bezel Width (px)", 0))

        self.scale = 0.3 if debug_mode else 1.0
        self._win_w = screen_w_px // 3 if debug_mode else screen_w_px
        self._win_h = screen_h_px // 2 if debug_mode else screen_h_px
        self._frame_counter = 0

        if debug_mode:
            self.per_screen_w_px = screen_w_px // 6
            self.c_l = -screen_w_px // 12
            self.c_r = screen_w_px // 12
            self.mask_w = screen_w_px // 6
            self.mask_h = screen_h_px // 3
        else:
            self.per_screen_w_px = screen_w_px // 2
            half_bezel = bezel_width_px // 2
            self.c_l = -(screen_w_px // 4 + half_bezel)
            self.c_r = screen_w_px // 4 + half_bezel
            self.mask_w = screen_w_px // 2
            self.mask_h = screen_h_px

        self.init_px = self._deg_to_pix(self.init_deg)

    @classmethod
    def get_available_patterns(cls) -> List[str]:
        return list(cls.EXPERIMENT_PATTERNS.keys())

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        return {
            "l/v Ratio (ms)": {
                "type": "float",
                "default": 80.0,
                "min": 1.0,
                "max": 10000.0,
                "label": "l/v Ratio (ms)",
            },
            "Initial Degree (°)": {
                "type": "float",
                "default": 2.0,
                "min": 0.1,
                "max": 179.0,
                "label": "Initial Degree (°)",
            },
            "Final Degree (°)": {
                "type": "float",
                "default": 179.0,
                "min": 1.0,
                "max": 179.0,
                "label": "Final Degree (°)",
            },
            "Number of Trials": {
                "type": "int",
                "default": 18,
                "min": 1,
                "max": 9999,
                "label": "Number of Trials",
            },
            "Execution Mode": {
                "type": "choice",
                "default": "Auto",
                "choices": ["Auto", "Manual", "Kinematic"],
                "label": "Execution Mode",
            },
            "Bezel Width (px)": {
                "type": "int",
                "default": 0,
                "min": 0,
                "max": 200,
                "label": "Bezel Width (px)",
            },
        }

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        mode = self.EXPERIMENT_PATTERNS.get(pattern_key, pattern_key)
        num_trials = int(
            self.config.get(
                "Number of Trials", self._schema_default("Number of Trials")
            )
        )
        trials = []

        if mode == "Always Left":
            directions = ["left"] * num_trials
        elif mode == "Always Right":
            directions = ["right"] * num_trials
        else:
            half = num_trials // 2
            extra_left = num_trials - half
            directions = ["left"] * extra_left + ["right"] * half
            random.shuffle(directions)

        for direction in directions:
            trials.append(
                {
                    "type": "classic_looming",
                    "direction": direction,
                    "lv_ratio_ms": self.lv_ratio_ms,
                    "initial_angle_deg": self.init_deg,
                    "final_angle_deg": self.max_deg,
                }
            )
        return trials

    def prepare_trial(self, trial_context: dict) -> str:
        self._post_delay = random.uniform(1.5, 2.5)
        return ""

    def _deg_to_pix(self, deg: float) -> float:
        deg = min(deg, 179.99)
        r_cm = math.tan(math.radians(deg / 2.0)) * self.viewing_distance_cm
        px = r_cm * (self.per_screen_w_px / self.screen_width_cm) * self.scale
        return min(px, self.per_screen_w_px * 2.0)

    @classmethod
    def get_sync_channels(cls) -> List[str]:
        return ["Trial Active", "Phase Flip"]

    def _build_stimulus_commands(self, side: str, theta: float, stim_active: bool = False) -> List[dict]:
        r_px_l = self._deg_to_pix(theta if side in ("left", "both") else self.init_deg)
        r_px_r = self._deg_to_pix(theta if side in ("right", "both") else self.init_deg)

        # ── 色彩空间 (PsychoPy RGB: -1=纯黑, 0=中灰, +1=纯白) ──
        _gray = [0, 0, 0]       # 中性灰背景
        _black = [-1, -1, -1]   # 纯黑刺激物

        bg_l = {
            "id": "_bg_l",
            "type": "rect",
            "width": self.mask_w,
            "height": self.mask_h,
            "pos": (self.c_l, 0),
            "fillColor": _gray,
            "lineColor": _gray,
            "lineWidth": 0,
        }
        bg_r = {
            "id": "_bg_r",
            "type": "rect",
            "width": self.mask_w,
            "height": self.mask_h,
            "pos": (self.c_r, 0),
            "fillColor": _gray,
            "lineColor": _gray,
            "lineWidth": 0,
        }
        # ── 圆形刺激 (纯黑 Looming Disk) ──
        # edges=256: 高精度多边形拟合，减少大半径锯齿
        # lineWidth=0 + lineColor=fillColor: 消除描边伪影
        stim_l = {
            "id": "stim_l",
            "type": "circle",
            "radius": r_px_l,
            "pos": (self.c_l, 0),
            "fillColor": _black,
            "lineColor": _black,
            "lineWidth": 0,
            "edges": 256,
        }
        stim_r = {
            "id": "stim_r",
            "type": "circle",
            "radius": r_px_r,
            "pos": (self.c_r, 0),
            "fillColor": _black,
            "lineColor": _black,
            "lineWidth": 0,
            "edges": 256,
        }
        bezel = {
            "id": "_bezel",
            "type": "rect",
            "width": 0,
            "height": self.mask_h * 1.5,
            "pos": (0, 0),
            "fillColor": _gray,
            "lineColor": _gray,
            "lineWidth": 0,
        }

        sync = self._build_sync_markers(stim_active, "dual")
        if side == "left":
            return [bg_l, stim_l, bg_r, stim_r, bezel, *sync]
        elif side == "right":
            return [bg_r, stim_r, bg_l, stim_l, bezel, *sync]
        else:
            return [bg_l, bg_r, stim_l, stim_r, bezel, *sync]

    def get_idle_frame(self, hw_telemetry: dict) -> Tuple[List[dict], dict]:
        cmds = self._build_stimulus_commands("both", self.init_deg)
        tel = {
            "phase": "Idle",
            "hw_cmd": None,
            "ui_color": "cyan",
            "ui_metrics": {
                "theta": self.init_deg,
                "side": "—",
                **hw_telemetry,
            },
            "ui_twin": {
                "side": "—",
                "radius_ratio": self._deg_to_pix(self.init_deg) / self.per_screen_w_px,
            },
        }
        return cmds, tel

    def build_prewarm_commands(self) -> List[dict]:
        """Force-allocate GPU buffers at max radius before any trial starts.

        圆形以灰色填充（与背景同色），确保不可见；
        但 GPU 纹理/VBO 已按最大半径完成分配。
        后续试次首帧只需轻量属性更新（radius + fillColor）。
        """
        _gray = [0, 0, 0]
        max_r = self._deg_to_pix(self.max_deg)
        return [
            {"id": "_bg_l", "type": "rect", "width": self.mask_w, "height": self.mask_h,
             "pos": (self.c_l, 0), "fillColor": _gray, "lineColor": _gray, "lineWidth": 0},
            {"id": "_bg_r", "type": "rect", "width": self.mask_w, "height": self.mask_h,
             "pos": (self.c_r, 0), "fillColor": _gray, "lineColor": _gray, "lineWidth": 0},
            {"id": "stim_l", "type": "circle", "radius": max_r, "pos": (self.c_l, 0),
             "fillColor": _gray, "lineColor": _gray, "lineWidth": 0, "edges": 256},
            {"id": "stim_r", "type": "circle", "radius": max_r, "pos": (self.c_r, 0),
             "fillColor": _gray, "lineColor": _gray, "lineWidth": 0, "edges": 256},
            {"id": "_bezel", "type": "rect", "width": 0, "height": self.mask_h * 1.5,
             "pos": (0, 0), "fillColor": _gray, "lineColor": _gray, "lineWidth": 0},
        ]

    def process_frame(
        self, elapsed_time: float, trial_context: dict, hw_telemetry: dict
    ) -> Tuple[bool, List[dict], dict]:
        self._frame_counter += 1
        lv_s = trial_context["lv_ratio_ms"] / 1000.0
        init_deg = trial_context["initial_angle_deg"]
        final_deg = trial_context["final_angle_deg"]
        side = trial_context["direction"]

        t_col = self._collision_time_s(lv_s, init_deg)

        is_done = False
        theta = init_deg
        stim_active = 0
        phase = "Trial"

        # 严格依据时间轴进行相变切片
        # 刺激结束后进入静默录制窗口（PostStimulus），确保数据采集完整
        if elapsed_time >= t_col + 1.0 + self._post_delay:
            is_done = True
            theta = init_deg
            phase = "PostStimulus_End"
        elif elapsed_time >= t_col + 1.0:
            theta = init_deg
            phase = "PostStimulus"
            stim_active = 0
        elif elapsed_time >= t_col:
            theta = final_deg
            phase = "Collision_TTC0"
        else:
            delta = max(t_col - elapsed_time, 0.001)
            theta = math.degrees(2 * math.atan(lv_s / delta))
            theta = min(theta, final_deg)
            phase = "Looming"
            stim_active = 1

        cmds = self._build_stimulus_commands(side, theta, bool(stim_active))
        ui_color = (
            "lime" if phase == "Looming"
            else ("gray" if phase in ("PostStimulus", "PostStimulus_End") else "cyan")
        )

        tel = {
            "phase": phase,
            "hw_cmd": None,
            "ui_color": ui_color,
            "ui_metrics": {
                "theta": round(theta, 1),
                "side": side,
                **hw_telemetry,
            },
            "ui_twin": {
                "side": side,
                "radius_ratio": self._deg_to_pix(theta) / self.per_screen_w_px,
            },
        }
        return is_done, cmds, tel


# ---------------------------------------------------------------------------
# Optic Flow Paradigm (Vectorized dot-motion)
# ---------------------------------------------------------------------------


class OpticFlowParadigm(BaseParadigm):
    """Full-field optic flow starfield stimulus paradigm."""

    EXPERIMENT_PATTERNS = {
        "Optic Flow": "optic_flow",
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        self.config = config or {}
        self.speed = float(
            self.config.get("Speed (deg/s)", self._schema_default("Speed (deg/s)"))
        )
        self.density = int(self.config.get("Density", self._schema_default("Density")))
        self.coherence = float(
            self.config.get("Coherence", self._schema_default("Coherence"))
        )
        self.direction = self.config.get("Direction", self._schema_default("Direction"))
        self.trial_duration = float(
            self.config.get(
                "Trial Duration (s)", self._schema_default("Trial Duration (s)")
            )
        )
        self.viewing_distance_cm = float(self.config.get("Viewing Distance (cm)", 30.0))
        self.screen_width_cm = float(self.config.get("Screen Width (cm)", 53.0))

        self.scale = 0.3 if debug_mode else 1.0

        screen_w_px = int(self.config.get("Screen Width (px)", 3840))
        screen_h_px = int(self.config.get("Screen Height (px)", 1080))
        self.screen_w = float(screen_w_px // 3 if debug_mode else screen_w_px)
        self.screen_h = float(screen_h_px // 2 if debug_mode else screen_h_px)
        self._win_w = self.screen_w
        self._win_h = self.screen_h
        self._frame_counter = 0

        half_w = self.screen_w / 2.0
        half_h = self.screen_h / 2.0
        self._x = np.random.uniform(-half_w, half_w, self.density).astype(np.float64)
        self._y = np.random.uniform(-half_h, half_h, self.density).astype(np.float64)

        coh_count = int(self.density * self.coherence)
        base_angle = 180.0 if self.direction == "Left" else 0.0
        angles = np.empty(self.density, dtype=np.float64)
        angles[:coh_count] = base_angle
        angles[coh_count:] = np.random.uniform(0.0, 360.0, self.density - coh_count)
        self._dx = np.cos(np.radians(angles))
        self._dy = np.sin(np.radians(angles))

    def _deg_to_pix(self, deg: float) -> float:
        deg = min(deg, 179.99)
        r_cm = math.tan(math.radians(deg / 2.0)) * self.viewing_distance_cm
        return r_cm * (self.screen_w / self.screen_width_cm) * self.scale

    @classmethod
    def get_available_patterns(cls) -> List[str]:
        return list(cls.EXPERIMENT_PATTERNS.keys())

    @classmethod
    def get_sync_channels(cls) -> List[str]:
        return ["Trial Active", "Phase Flip"]

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        return {
            "Speed (deg/s)": {
                "type": "float",
                "default": 30.0,
                "min": 0.1,
                "max": 1000.0,
                "label": "Speed (deg/s)",
            },
            "Density": {
                "type": "int",
                "default": 200,
                "min": 1,
                "max": 50000,
                "label": "Density",
            },
            "Coherence": {
                "type": "float",
                "default": 1.0,
                "min": 0.0,
                "max": 1.0,
                "label": "Coherence (0–1)",
            },
            "Direction": {
                "type": "choice",
                "default": "Left",
                "choices": ["Left", "Right"],
                "label": "Direction",
            },
            "Trial Duration (s)": {
                "type": "float",
                "default": 5.0,
                "min": 0.1,
                "max": 600.0,
                "label": "Trial Duration (s)",
            },
            "Number of Trials": {
                "type": "int",
                "default": 10,
                "min": 1,
                "max": 9999,
                "label": "Number of Trials",
            },
            "Execution Mode": {
                "type": "choice",
                "default": "Auto",
                "choices": ["Auto", "Manual", "Kinematic"],
                "label": "Execution Mode",
            },
            "Random Seed": {
                "type": "string",
                "default": "Auto",
                "label": "Random Seed",
            },
        }

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        n = int(
            self.config.get(
                "Number of Trials", self._schema_default("Number of Trials")
            )
        )
        return [
            {
                "type": "optic_flow",
                "trial_idx": i,
                "speed": self.speed,
                "density": self.density,
                "coherence": self.coherence,
                "direction": self.direction,
                "trial_duration": self.trial_duration,
            }
            for i in range(n)
        ]

    def prepare_trial(self, trial_context: dict) -> str:
        self._post_delay = random.uniform(1.5, 2.5)
        density = trial_context["density"]
        coherence = trial_context["coherence"]
        direction = trial_context["direction"]

        half_w = self.screen_w / 2.0
        half_h = self.screen_h / 2.0
        self._x = np.random.uniform(-half_w, half_w, density).astype(np.float64)
        self._y = np.random.uniform(-half_h, half_h, density).astype(np.float64)

        coh_count = int(density * coherence)
        base_angle = 180.0 if direction == "Left" else 0.0
        angles = np.empty(density, dtype=np.float64)
        angles[:coh_count] = base_angle
        angles[coh_count:] = np.random.uniform(0.0, 360.0, density - coh_count)
        self._dx = np.cos(np.radians(angles))
        self._dy = np.sin(np.radians(angles))

        self._last_time = 0.0
        self._coh_count = int(density * coherence)

        # Pre-allocate per-frame rendering arrays (avoids GC jitter)
        self._xys = np.empty((density, 2), dtype=np.float64)
        self._sizes = np.full((density, 2), 15.0, dtype=np.float64)
        self._colors = np.full((density, 3), 1.0, dtype=np.float64)
        self._opacities = np.ones(density, dtype=np.float64)

        # Pre-allocate per-frame scratch arrays (avoids GC jitter)
        self._rng = np.random.default_rng()
        self._rand_buf = np.empty(density, dtype=np.float64)
        self._annihilated = np.empty(density, dtype=bool)
        self._noise_mask = np.empty(density, dtype=bool)
        self._noise_mask[:coh_count] = False
        self._noise_mask[coh_count:] = True
        self._mask_right = np.empty(density, dtype=bool)
        self._mask_left = np.empty(density, dtype=bool)
        self._mask_top = np.empty(density, dtype=bool)
        self._mask_bottom = np.empty(density, dtype=bool)
        self._wrapped = np.empty(density, dtype=bool)

        return ""

    def get_idle_frame(self, hw_telemetry: dict) -> Tuple[List[dict], dict]:
        bg = {
            "id": "_bg",
            "type": "rect",
            "width": self.screen_w,
            "height": self.screen_h,
            "pos": (0, 0),
            "fillColor": [0, 0, 0],
            "lineColor": [0, 0, 0],
        }
        sync = self._build_sync_markers(False, "dual")
        tel = {
            "phase": "Idle",
            "hw_cmd": None,
            "ui_color": "cyan",
            "ui_metrics": {
                "speed": 0.0,
                "density": self.density,
                "n_dots": self.density,
                **hw_telemetry,
            },
            "ui_twin": None,
        }
        return [bg, *sync], tel

    def process_frame(
        self, elapsed_time: float, trial_context: dict, hw_telemetry: dict
    ) -> Tuple[bool, List[dict], dict]:
        self._frame_counter += 1
        speed = trial_context["speed"]
        density = trial_context["density"]

        is_done = elapsed_time >= trial_context["trial_duration"] + self._post_delay

        dt = elapsed_time - self._last_time
        if dt <= 0:
            dt = 1.0 / 60.0
        self._last_time = elapsed_time

        step = self._deg_to_pix(speed) * dt
        self._x += self._dx * step
        self._y += self._dy * step

        half_w = self.screen_w / 2.0
        half_h = self.screen_h / 2.0
        coh_count = getattr(self, "_coh_count", density)

        # Frame-level annihilation: 3% chance per frame for noise particles
        self._rng.random(density, out=self._rand_buf)
        np.less(self._rand_buf, 0.03, out=self._annihilated)
        annihilated = self._annihilated
        annihilated &= self._noise_mask  # only noise particles can be annihilated
        if np.any(annihilated):
            n = annihilated.sum()
            self._x[annihilated] = np.random.uniform(-half_w, half_w, n)
            self._y[annihilated] = np.random.uniform(-half_h, half_h, n)
            new_angles = np.random.uniform(0.0, 360.0, n)
            self._dx[annihilated] = np.cos(np.radians(new_angles))
            self._dy[annihilated] = np.sin(np.radians(new_angles))

        # Wrap-around boundary check (in-place, pre-allocated masks)
        np.greater(self._x, half_w, out=self._mask_right)
        np.less(self._x, -half_w, out=self._mask_left)
        np.greater(self._y, half_h, out=self._mask_top)
        np.less(self._y, -half_h, out=self._mask_bottom)
        np.bitwise_or(self._mask_right, self._mask_left, out=self._wrapped)
        np.bitwise_or(self._wrapped, self._mask_top, out=self._wrapped)
        np.bitwise_or(self._wrapped, self._mask_bottom, out=self._wrapped)

        self._x[self._mask_right] -= self.screen_w
        self._x[self._mask_left] += self.screen_w
        self._y[self._mask_top] -= self.screen_h
        self._y[self._mask_bottom] += self.screen_h

        # Re-randomize direction for wrapped noise particles to break visual streaks
        np.bitwise_and(self._wrapped, self._noise_mask, out=self._annihilated)
        if np.any(self._annihilated):
            n = self._annihilated.sum()
            new_angles = np.random.uniform(0.0, 360.0, n)
            self._dx[self._annihilated] = np.cos(np.radians(new_angles))
            self._dy[self._annihilated] = np.sin(np.radians(new_angles))

        bg = {
            "id": "_bg",
            "type": "rect",
            "width": self.screen_w,
            "height": self.screen_h,
            "pos": (0, 0),
            "fillColor": [0, 0, 0],
            "lineColor": [0, 0, 0],
        }
        self._xys[:, 0] = self._x
        self._xys[:, 1] = self._y
        sync = self._build_sync_markers(True, "dual")
        cmds = [
            bg,
            {
                "type": "element_array",
                "n_elements": density,
                "xys": self._xys,
                "sizes": self._sizes,
                "colors": self._colors,
                "opacities": self._opacities,
            },
            *sync,
        ]

        tel = {
            "phase": "OpticFlow",
            "hw_cmd": None,
            "ui_color": "lime",
            "ui_metrics": {
                "speed": speed,
                "density": density,
                "n_dots": density,
                **hw_telemetry,
            },
            "ui_twin": None,
        }
        return is_done, cmds, tel


# ---------------------------------------------------------------------------
# Movement Trace Paradigm (Lissajous trajectory)
# ---------------------------------------------------------------------------


class MovementTraceParadigm(BaseParadigm):
    """Lissajous curve dot-motion and kinematic tracking stimulus paradigm."""

    EXPERIMENT_PATTERNS = {
        "Movement Trace": "movement_trace",
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        self.config = config or {}
        self.freq_x = float(self.config.get("Freq X", self._schema_default("Freq X")))
        self.freq_y = float(self.config.get("Freq Y", self._schema_default("Freq Y")))
        self.amp_x = float(
            self.config.get("Amplitude X", self._schema_default("Amplitude X"))
        )
        self.amp_y = float(
            self.config.get("Amplitude Y", self._schema_default("Amplitude Y"))
        )
        self.speed = float(self.config.get("Speed", self._schema_default("Speed")))
        self.n_trail = int(
            self.config.get("Trail Points", self._schema_default("Trail Points"))
        )
        self.trial_duration = float(
            self.config.get(
                "Trial Duration (s)", self._schema_default("Trial Duration (s)")
            )
        )

        self.scale = 0.3 if debug_mode else 1.0

        screen_w_px = int(self.config.get("Screen Width (px)", 3840))
        screen_h_px = int(self.config.get("Screen Height (px)", 1080))
        self.screen_w = float(screen_w_px // 3 if debug_mode else screen_w_px)
        self.screen_h = float(screen_h_px // 2 if debug_mode else screen_h_px)
        self._win_w = self.screen_w
        self._win_h = self.screen_h
        self._frame_counter = 0

        self._t_accum = 0.0
        self._trail_x = np.zeros(self.n_trail, dtype=np.float64)
        self._trail_y = np.zeros(self.n_trail, dtype=np.float64)
        self._trail_colors = np.zeros((self.n_trail, 3), dtype=np.float64)

    @classmethod
    def get_available_patterns(cls) -> List[str]:
        return list(cls.EXPERIMENT_PATTERNS.keys())

    @classmethod
    def get_sync_channels(cls) -> List[str]:
        return ["Quad Right", "Quad Upper", "Node Trigger", "Reserved"]

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        return {
            "Freq X": {
                "type": "float",
                "default": 3.0,
                "min": 0.1,
                "max": 100.0,
                "label": "Frequency X",
            },
            "Freq Y": {
                "type": "float",
                "default": 2.0,
                "min": 0.1,
                "max": 100.0,
                "label": "Frequency Y",
            },
            "Amplitude X": {
                "type": "float",
                "default": 400.0,
                "min": 1.0,
                "max": 2000.0,
                "label": "Amplitude X (px)",
            },
            "Amplitude Y": {
                "type": "float",
                "default": 300.0,
                "min": 1.0,
                "max": 2000.0,
                "label": "Amplitude Y (px)",
            },
            "Speed": {
                "type": "float",
                "default": 1.0,
                "min": 0.01,
                "max": 100.0,
                "label": "Speed multiplier",
            },
            "Trail Points": {
                "type": "int",
                "default": 64,
                "min": 1,
                "max": 10000,
                "label": "Trail Points",
            },
            "Trial Duration (s)": {
                "type": "float",
                "default": 10.0,
                "min": 0.1,
                "max": 600.0,
                "label": "Trial Duration (s)",
            },
            "Number of Trials": {
                "type": "int",
                "default": 5,
                "min": 1,
                "max": 9999,
                "label": "Number of Trials",
            },
            "Execution Mode": {
                "type": "choice",
                "default": "Auto",
                "choices": ["Auto", "Manual", "Kinematic"],
                "label": "Execution Mode",
            },
        }

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        n = int(
            self.config.get(
                "Number of Trials", self._schema_default("Number of Trials")
            )
        )
        return [{"type": "movement_trace", "trial_idx": i} for i in range(n)]

    def prepare_trial(self, trial_context: dict) -> str:
        self._post_delay = random.uniform(1.5, 2.5)
        self._t_accum = 0.0
        self._last_sin = 0.0
        self._trail_x = np.zeros(self.n_trail, dtype=np.float64)
        self._trail_y = np.zeros(self.n_trail, dtype=np.float64)
        self._trail_colors = np.zeros((self.n_trail, 3), dtype=np.float64)

        # Pre-allocate per-frame rendering arrays (avoids GC jitter)
        self._xys = np.empty((self.n_trail, 2), dtype=np.float64)
        trail_range = np.linspace(12.0, 2.0, self.n_trail, dtype=np.float64)
        self._sizes = np.empty((self.n_trail, 2), dtype=np.float64)
        self._sizes[:, 0] = trail_range
        self._sizes[:, 1] = trail_range
        self._opacities = np.ones(self.n_trail, dtype=np.float64)
        self._trail_linspace = np.linspace(1.0, 0.0, self.n_trail, dtype=np.float64)

        return ""

    def get_idle_frame(self, hw_telemetry: dict) -> Tuple[List[dict], dict]:
        bg = {
            "id": "_bg",
            "type": "rect",
            "width": self.screen_w,
            "height": self.screen_h,
            "pos": (0, 0),
            "fillColor": [0, 0, 0],
            "lineColor": [0, 0, 0],
        }
        sync = self._build_sync_markers(False, "dual")
        tel = {
            "phase": "Idle",
            "hw_cmd": None,
            "ui_color": "cyan",
            "ui_metrics": {
                "n_trail": self.n_trail,
                "pos_x": 0.0,
                "pos_y": 0.0,
                **hw_telemetry,
            },
            "ui_twin": None,
        }
        return [bg, *sync], tel

    def process_frame(
        self, elapsed_time: float, trial_context: dict, hw_telemetry: dict
    ) -> Tuple[bool, List[dict], dict]:
        self._frame_counter += 1
        self._t_accum = elapsed_time * self.speed
        t = self._t_accum

        x = self.amp_x * self.scale * math.sin(self.freq_x * t)
        y = self.amp_y * self.scale * math.sin(self.freq_y * t)

        # In-place shift (avoids np.roll allocating new arrays)
        self._trail_x[1:] = self._trail_x[:-1]
        self._trail_y[1:] = self._trail_y[:-1]
        self._trail_colors[1:] = self._trail_colors[:-1]
        self._trail_x[0] = x
        self._trail_y[0] = y
        self._trail_colors[0] = [1.0, 1.0, 1.0]

        self._trail_colors[:, 0] = 2.0 * self._trail_linspace - 1.0
        self._trail_colors[:, 1] = 2.0 * self._trail_linspace - 1.0
        self._trail_colors[:, 2] = 2.0 * self._trail_linspace - 1.0

        bg = {
            "id": "_bg",
            "type": "rect",
            "width": self.screen_w,
            "height": self.screen_h,
            "pos": (0, 0),
            "fillColor": [0, 0, 0],
            "lineColor": [0, 0, 0],
        }
        self._xys[:, 0] = self._trail_x
        self._xys[:, 1] = self._trail_y
        sync = self._build_sync_markers(True, "dual")
        cmds = [
            bg,
            {
                "type": "element_array",
                "n_elements": self.n_trail,
                "xys": self._xys[::-1],
                "sizes": self._sizes[::-1],
                "colors": self._trail_colors[::-1],
                "opacities": self._opacities[::-1],
            },
            *sync,
        ]

        is_done = elapsed_time >= self.trial_duration + self._post_delay

        tel = {
            "phase": "MovementTrace",
            "hw_cmd": None,
            "ui_color": "lime",
            "ui_metrics": {
                "n_trail": self.n_trail,
                "pos_x": round(x, 1),
                "pos_y": round(y, 1),
                **hw_telemetry,
            },
            "ui_twin": None,
        }
        return is_done, cmds, tel


# ---------------------------------------------------------------------------
# Blank Paradigm (No stimulus, hardware tracking only)
# ---------------------------------------------------------------------------


class BlankParadigm(BaseParadigm):
    """Blank control paradigm without visual stimuli for baseline kinematic recording."""

    EXPERIMENT_PATTERNS = {
        "Blank Tracking (No Stimulus)": "blank_tracking",
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        self.config = config or {}
        self.trial_duration = float(
            self.config.get(
                "Trial Duration (s)", self._schema_default("Trial Duration (s)")
            )
        )

        screen_w_px = int(self.config.get("Screen Width (px)", 3840))
        screen_h_px = int(self.config.get("Screen Height (px)", 1080))

        if debug_mode:
            self.screen_w = float(screen_w_px // 3)
            self.screen_h = float(screen_h_px // 2)
        else:
            self.screen_w = float(screen_w_px)
            self.screen_h = float(screen_h_px)

        self._win_w = self.screen_w
        self._win_h = self.screen_h
        self._frame_counter = 0

    @classmethod
    def get_available_patterns(cls) -> List[str]:
        return list(cls.EXPERIMENT_PATTERNS.keys())

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        return {
            "Trial Duration (s)": {
                "type": "float",
                "default": 10.0,
                "min": 0.1,
                "max": 600.0,
                "label": "Trial Duration (s)",
            },
            "Number of Trials": {
                "type": "int",
                "default": 5,
                "min": 1,
                "max": 9999,
                "label": "Number of Trials",
            },
            "Execution Mode": {
                "type": "choice",
                "default": "Auto",
                "choices": ["Auto", "Manual", "Kinematic"],
                "label": "Execution Mode",
            },
        }

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        n = int(
            self.config.get(
                "Number of Trials", self._schema_default("Number of Trials")
            )
        )
        return [
            {
                "type": "blank_tracking",
                "trial_idx": i,
                "trial_duration": self.trial_duration,
            }
            for i in range(n)
        ]

    def prepare_trial(self, trial_context: dict) -> str:
        self._post_delay = random.uniform(1.5, 2.5)
        return ""

    def _build_blank_bg(self) -> dict:
        return {
            "id": "_bg",
            "type": "rect",
            "width": self.screen_w,
            "height": self.screen_h,
            "pos": (0, 0),
            "fillColor": [0, 0, 0],
            "lineColor": [0, 0, 0],
        }

    def get_idle_frame(self, hw_telemetry: dict) -> Tuple[List[dict], dict]:
        sync = self._build_sync_markers(False, "dual")
        tel = {
            "phase": "Idle",
            "hw_cmd": None,
            "ui_color": "cyan",
            "ui_metrics": {
                **hw_telemetry,
            },
            "ui_twin": None,
        }
        return [self._build_blank_bg(), *sync], tel

    def process_frame(
        self, elapsed_time: float, trial_context: dict, hw_telemetry: dict
    ) -> Tuple[bool, List[dict], dict]:
        self._frame_counter += 1
        is_done = elapsed_time >= trial_context["trial_duration"] + self._post_delay

        sync = self._build_sync_markers(True, "dual")
        tel = {
            "phase": "Blank",
            "hw_cmd": None,
            "ui_color": "lime",
            "ui_metrics": {
                **hw_telemetry,
            },
            "ui_twin": None,
        }
        return is_done, [self._build_blank_bg(), *sync], tel


# ---------------------------------------------------------------------------
# Grating Paradigm (Sinusoidal grating, pure-plugin via IoC protocol)
# ---------------------------------------------------------------------------


class GratingParadigm(BaseParadigm):
    """Static or drifting sinusoidal grating visual stimulus paradigm."""

    EXPERIMENT_PATTERNS = {
        "Static Grating": "static_grating",
        "Drifting Grating": "drifting_grating",
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        self.config = config or {}
        self.sf = float(
            self.config.get(
                "Spatial Freq (cpd)", self._schema_default("Spatial Freq (cpd)")
            )
        )
        self.tf = float(
            self.config.get(
                "Temporal Freq (Hz)", self._schema_default("Temporal Freq (Hz)")
            )
        )
        self.ori = float(
            self.config.get(
                "Orientation (°)", self._schema_default("Orientation (°)")
            )
        )
        self.contrast = float(
            self.config.get("Contrast", self._schema_default("Contrast"))
        )
        self.trial_duration = float(
            self.config.get(
                "Trial Duration (s)", self._schema_default("Trial Duration (s)")
            )
        )
        self.viewing_distance_cm = float(
            self.config.get("Viewing Distance (cm)", 30.0)
        )
        self.screen_width_cm = float(
            self.config.get("Screen Width (cm)", 53.0)
        )

        self.scale = 0.3 if debug_mode else 1.0

        screen_w_px = int(self.config.get("Screen Width (px)", 3840))
        screen_h_px = int(self.config.get("Screen Height (px)", 1080))
        self._win_w = screen_w_px // 3 if debug_mode else screen_w_px
        self._win_h = screen_h_px // 2 if debug_mode else screen_h_px
        self._frame_counter = 0

        if debug_mode:
            self.per_screen_w_px = screen_w_px // 6
            self.c_l = -screen_w_px // 12
            self.c_r = screen_w_px // 12
            self.mask_w = screen_w_px // 6
            self.mask_h = screen_h_px // 3
        else:
            self.per_screen_w_px = screen_w_px // 2
            self.c_l = -(screen_w_px // 4)
            self.c_r = screen_w_px // 4
            self.mask_w = screen_w_px // 2
            self.mask_h = screen_h_px

    @classmethod
    def get_available_patterns(cls) -> List[str]:
        return list(cls.EXPERIMENT_PATTERNS.keys())

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        return {
            "Single Screen Mode": {
                "type": "bool",
                "default": True,
                "label": "Single Screen Mode",
            },
            "Spatial Freq (cpd)": {
                "type": "float",
                "default": 0.05,
                "min": 0.001,
                "max": 10.0,
                "label": "Spatial Frequency (cpd)",
            },
            "Temporal Freq (Hz)": {
                "type": "float",
                "default": 2.0,
                "min": 0.0,
                "max": 100.0,
                "label": "Temporal Frequency (Hz)",
            },
            "Orientation (°)": {
                "type": "float",
                "default": 0.0,
                "min": 0.0,
                "max": 360.0,
                "label": "Orientation (°)",
            },
            "Contrast": {
                "type": "float",
                "default": 1.0,
                "min": 0.0,
                "max": 1.0,
                "label": "Contrast (0-1)",
            },
            "Trial Duration (s)": {
                "type": "float",
                "default": 5.0,
                "min": 0.1,
                "max": 600.0,
                "label": "Trial Duration (s)",
            },
            "Number of Trials": {
                "type": "int",
                "default": 10,
                "min": 1,
                "max": 9999,
                "label": "Number of Trials",
            },
            "Execution Mode": {
                "type": "choice",
                "default": "Auto",
                "choices": ["Auto", "Manual", "Kinematic"],
                "label": "Execution Mode",
            },
        }

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        n = int(
            self.config.get(
                "Number of Trials", self._schema_default("Number of Trials")
            )
        )
        return [
            {
                "type": "grating",
                "trial_idx": i,
                "Single Screen Mode": bool(self.config.get("Single Screen Mode", True)),
                "sf": self.sf,
                "tf": self.tf,
                "ori": self.ori,
                "contrast": self.contrast,
                "trial_duration": self.trial_duration,
            }
            for i in range(n)
        ]

    def prepare_trial(self, trial_context: dict) -> str:
        self._post_delay = random.uniform(1.5, 2.5)
        return ""

    def _deg_to_pix(self, deg: float) -> float:
        deg = min(deg, 179.99)
        r_cm = math.tan(math.radians(deg / 2.0)) * self.viewing_distance_cm
        return r_cm * (self.per_screen_w_px / self.screen_width_cm) * self.scale

    def _cpd_to_cpp(self, cpd: float) -> float:
        """Convert cycles per visual degree to PsychoPy cycles per pixel."""
        degree_width_cm = 2.0 * self.viewing_distance_cm * math.tan(math.radians(0.5))
        pixels_per_degree = degree_width_cm * (
            self.per_screen_w_px / self.screen_width_cm
        ) * self.scale
        return float(cpd / max(pixels_per_degree, 1e-6))

    def _build_grating_commands(
        self, phase: float, trial_context: dict
    ) -> List[dict]:
        sf = trial_context.get("sf", self.sf)
        ori = trial_context.get("ori", self.ori)
        contrast = trial_context.get("contrast", self.contrast)
        is_single = trial_context.get("Single Screen Mode", True)

        if is_single:
            full_w = self.mask_w * 2
            h = self.mask_h
            return [
                {
                    "id": "_bg",
                    "class_name": "Rect",
                    "init_kwargs": {},
                    "updates": {
                        "size": [full_w, h],
                        "pos": [0, 0],
                        "fillColor": [0, 0, 0],
                        "lineColor": [0, 0, 0],
                    },
                },
                {
                    "id": "stim_full",
                    "class_name": "GratingStim",
                    "init_kwargs": {"tex": "sin", "mask": None},
                    "updates": {
                        "sf": self._cpd_to_cpp(sf),
                        "ori": ori,
                        "phase": phase,
                        "size": [full_w, h],
                        "pos": [0, 0],
                        "contrast": contrast,
                    },
                }
            ]
        else:
            w = self.mask_w
            h = self.mask_h
            return [
                {
                    "id": "_bg_l",
                    "class_name": "Rect",
                    "init_kwargs": {},
                    "updates": {
                        "size": [w, h],
                        "pos": [self.c_l, 0],
                        "fillColor": [0, 0, 0],
                        "lineColor": [0, 0, 0],
                    },
                },
                {
                    "id": "_bg_r",
                    "class_name": "Rect",
                    "init_kwargs": {},
                    "updates": {
                        "size": [w, h],
                        "pos": [self.c_r, 0],
                        "fillColor": [0, 0, 0],
                        "lineColor": [0, 0, 0],
                    },
                },
                {
                    "id": "stim_l",
                    "class_name": "GratingStim",
                    "init_kwargs": {"tex": "sin", "mask": None},
                    "updates": {
                        "sf": self._cpd_to_cpp(sf),
                        "ori": ori,
                        "phase": phase,
                        "size": [w, h],
                        "pos": [self.c_l, 0],
                        "contrast": contrast,
                    },
                },
                {
                    "id": "stim_r",
                    "class_name": "GratingStim",
                    "init_kwargs": {"tex": "sin", "mask": None},
                    "updates": {
                        "sf": self._cpd_to_cpp(sf),
                        "ori": ori,
                        "phase": phase,
                        "size": [w, h],
                        "pos": [self.c_r, 0],
                        "contrast": contrast,
                    },
                },
                {
                    "id": "_bezel",
                    "class_name": "Rect",
                    "init_kwargs": {},
                    "updates": {
                        "size": [100, int(self.mask_h * 1.5)],
                        "pos": [0, 0],
                        "fillColor": [-1, -1, -1],
                        "lineColor": [-1, -1, -1],
                    },
                },
            ]

    def _build_ui_twin(self, ori: float, side: str = "both") -> List[dict]:
        """Build Canvas draw commands representing grating orientation."""
        items: List[dict] = []
        centre_y = 75
        line_half = 50

        rad = math.radians(ori)
        dx = line_half * math.cos(rad)
        dy = -line_half * math.sin(rad)

        # Bezel divider
        items.append(
            {
                "cmd": "create_line",
                "args": [200, 0, 200, 150],
                "kwargs": {"fill": "#333333", "dash": (4, 2)},
            }
        )

        centres: List[int] = []
        if side in ("left", "both", "—"):
            centres.append(100)
        if side in ("right", "both", "—"):
            centres.append(300)

        for cx in centres:
            # Orientation line
            items.append(
                {
                    "cmd": "create_line",
                    "args": [
                        cx - dx,
                        centre_y - dy,
                        cx + dx,
                        centre_y + dy,
                    ],
                    "kwargs": {"fill": "white", "width": 2},
                }
            )
            # Spatial frequency indicator circle
            sf_safe = max(self.sf, 0.001)
            r = max(3, min(60, int(4.0 / sf_safe)))
            items.append(
                {
                    "cmd": "create_oval",
                    "args": [cx - r, centre_y - r, cx + r, centre_y + r],
                    "kwargs": {"outline": "cyan", "width": 1},
                }
            )

        return items

    def get_idle_frame(
        self, hw_telemetry: dict
    ) -> Tuple[List[dict], dict]:
        is_single = bool(self.config.get("Single Screen Mode", True))
        trial_ctx = {
            "Single Screen Mode": is_single,
            "sf": self.sf,
            "tf": self.tf,
            "ori": self.ori,
            "contrast": self.contrast,
            "trial_duration": self.trial_duration,
        }
        cmds = self._build_grating_commands(0.0, trial_ctx)
        mode = "single" if is_single else "dual"
        sync = self._build_sync_markers(False, mode)
        cmds.extend(sync)
        tel = {
            "phase": "Idle",
            "hw_cmd": None,
            "ui_color": "cyan",
            "ui_metrics": {
                "sf": self.sf,
                "tf": self.tf,
                "ori": self.ori,
                "contrast": self.contrast,
                **hw_telemetry,
            },
            "ui_twin": self._build_ui_twin(self.ori, "both"),
        }
        return cmds, tel

    def process_frame(
        self,
        elapsed_time: float,
        trial_context: dict,
        hw_telemetry: dict,
    ) -> Tuple[bool, List[dict], dict]:
        self._frame_counter += 1
        is_done = elapsed_time >= trial_context["trial_duration"] + self._post_delay

        tf = trial_context.get("tf", self.tf)
        dynamic_phase = (elapsed_time * tf) % 1.0

        cmds = self._build_grating_commands(dynamic_phase, trial_context)
        is_single = trial_context.get("Single Screen Mode", True)
        mode = "single" if is_single else "dual"
        sync = self._build_sync_markers(True, mode)
        cmds.extend(sync)

        tel = {
            "phase": "Grating",
            "hw_cmd": None,
            "ui_color": "lime",
            "ui_metrics": {
                "sf": trial_context.get("sf", self.sf),
                "tf": tf,
                "ori": trial_context.get("ori", self.ori),
                "contrast": trial_context.get("contrast", self.contrast),
                "phase_val": round(dynamic_phase, 3),
                **hw_telemetry,
            },
            "ui_twin": self._build_ui_twin(
                trial_context.get("ori", self.ori), "both"
            ),
        }
        return is_done, cmds, tel


# ---------------------------------------------------------------------------
# Single Looming Paradigm (Visual only, single-screen centered)
# ---------------------------------------------------------------------------


class SingleLoomingParadigm(BaseParadigm):
    """Single screen centered looming disc stimulus paradigm."""

    LV_RATIO_MS = 100

    EXPERIMENT_PATTERNS = {
        "Baseline Visual": {
            "type": "baseline_visual",
            "target_ttc_ms": None,
            "lv_ratio_ms": 100,
        },
        "Baseline Wind": {
            "type": "baseline_wind",
            "target_ttc_ms": None,
            "lv_ratio_ms": None,
        },
        "Looming + Wind (TTC -373ms / 30°)": {
            "type": "looming_wind",
            "target_ttc_ms": -373,
            "lv_ratio_ms": 100,
        },
        "Looming + Wind (TTC -308ms / 36°)": {
            "type": "looming_wind",
            "target_ttc_ms": -308,
            "lv_ratio_ms": 100,
        },
        "Looming + Wind (TTC -261ms / 42°)": {
            "type": "looming_wind",
            "target_ttc_ms": -261,
            "lv_ratio_ms": 100,
        },
        "Looming + Wind (TTC -225ms / 48°)": {
            "type": "looming_wind",
            "target_ttc_ms": -225,
            "lv_ratio_ms": 100,
        },
        "Looming + Wind (TTC -119ms / 80°)": {
            "type": "looming_wind",
            "target_ttc_ms": -119,
            "lv_ratio_ms": 100,
        },
        "Looming + Wind (TTC 0ms / 180°)": {
            "type": "looming_wind",
            "target_ttc_ms": 0,
            "lv_ratio_ms": 100,
        },
        "Looming + Wind (TTC +200ms)": {
            "type": "looming_wind",
            "target_ttc_ms": 200,
            "lv_ratio_ms": 100,
        },
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        self.config = config or {}
        self.viewing_distance_cm = float(self.config.get("Viewing Distance (cm)", 30.0))
        self.screen_width_cm = float(self.config.get("Screen Width (cm)", 53.0))

        screen_w_px = int(self.config.get("Screen Width (px)", 1920))
        screen_h_px = int(self.config.get("Screen Height (px)", 1080))

        self.init_deg = 2.0
        self.max_deg = 179.0
        self._baseline_delay = 1.0
        self._baseline_post = 1.5

        self.scale = 0.3 if debug_mode else 1.0
        self._win_w = screen_w_px // 3 if debug_mode else screen_w_px
        self._win_h = screen_h_px // 2 if debug_mode else screen_h_px
        self._frame_counter = 0

        if debug_mode:
            self.per_screen_w_px = screen_w_px // 3
            self.mask_w = screen_w_px // 3
            self.mask_h = screen_h_px // 2
        else:
            self.per_screen_w_px = screen_w_px
            self.mask_w = screen_w_px
            self.mask_h = screen_h_px

        self.init_px = self._deg_to_pix(self.init_deg)

    @classmethod
    def get_available_patterns(cls) -> List[str]:
        return list(cls.EXPERIMENT_PATTERNS.keys())

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        return {
            "Execution Mode": {
                "type": "choice",
                "default": "Auto",
                "choices": ["Auto", "Manual", "Kinematic"],
                "label": "Execution Mode",
            },
            "Screen Width (px)": {
                "type": "int",
                "default": 1920,
                "min": 100,
                "max": 7680,
                "label": "Screen Width (px)",
            },
            "Screen Height (px)": {
                "type": "int",
                "default": 1080,
                "min": 100,
                "max": 4320,
                "label": "Screen Height (px)",
            },
            "note": {
                "type": "info",
                "label": "This paradigm has fixed experiment patterns. Select a pattern above.",
            },
        }

    @classmethod
    def get_sync_channels(cls) -> List[str]:
        return ["Trial Active", "Phase Flip"]

    def _build_stimulus_commands(self, theta: float, stim_active: bool = False) -> List[dict]:
        r_px = self._deg_to_pix(theta)

        _gray = [0, 0, 0]
        _black = [-1, -1, -1]

        bg = {
            "id": "_bg",
            "type": "rect",
            "width": self.mask_w,
            "height": self.mask_h,
            "pos": (0, 0),
            "fillColor": _gray,
            "lineColor": _gray,
            "lineWidth": 0,
        }
        stim = {
            "id": "stim",
            "type": "circle",
            "radius": r_px,
            "pos": (0, 0),
            "fillColor": _black,
            "lineColor": _black,
            "lineWidth": 0,
            "edges": 256,
        }
        sync = self._build_sync_markers(stim_active, "single")
        return [bg, stim, *sync]

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        p = self.EXPERIMENT_PATTERNS[pattern_key]
        trials = []
        for _ in range(18):
            d = {
                "type": p["type"],
                "target_ttc_ms": p["target_ttc_ms"],
                "lv_ratio_ms": p["lv_ratio_ms"],
            }
            if p["type"] == "baseline_visual":
                d["wind_dir"], d["screen_side"] = "none", "center"
            else:
                d["wind_dir"], d["screen_side"] = "center", "center"
            trials.append(d)
        return trials

    def prepare_trial(self, trial_context: dict) -> str:
        # 强制静默期：刺激结束后继续录制，确保数据窗口完整
        self._post_delay = random.uniform(1.5, 2.5)
        if trial_context["type"] == "looming_wind":
            wind_dir = trial_context.get("wind_dir", "none")
            if wind_dir == "none":
                return ""
            lv_s = trial_context.get("lv_ratio_ms", self.LV_RATIO_MS) / 1000.0
            t_col_s = self._collision_time_s(lv_s, self.init_deg)
            delay_ms = max(
                0, int(round(t_col_s * 1000)) + trial_context["target_ttc_ms"]
            )
            dir_char = "R" if wind_dir == "right" else "L"
            return f"<{dir_char},{delay_ms}>"
        elif trial_context["type"] == "baseline_wind":
            # 使用 looming 同一 l/v 计算等效静默期
            lv_s = self.LV_RATIO_MS / 1000.0
            t_col_s = self._collision_time_s(lv_s, self.init_deg)

            # baseline_delay 严格对齐 looming 的前导时间 (约 5.72秒)
            self._baseline_delay = t_col_s
            self._baseline_post = random.uniform(1.0, 2.0)

            wind_dir = trial_context.get("wind_dir", "none")
            if wind_dir != "none":
                dir_char = "R" if wind_dir == "right" else "L"
                delay_ms = int(round(self._baseline_delay * 1000))
                return f"<{dir_char},{delay_ms}>"
        return ""

    def _deg_to_pix(self, deg: float) -> float:
        deg = min(deg, 179.99)
        r_cm = math.tan(math.radians(deg / 2.0)) * self.viewing_distance_cm
        px = r_cm * (self.per_screen_w_px / self.screen_width_cm) * self.scale
        return min(px, self.per_screen_w_px * 2.0)

    def get_idle_frame(self, hw_telemetry: dict) -> Tuple[List[dict], dict]:
        cmds = self._build_stimulus_commands(self.init_deg)
        tel = {
            "phase": "Idle",
            "hw_cmd": None,
            "ui_color": "cyan",
            "ui_metrics": {
                "theta": self.init_deg,
                "side": "center",
                **hw_telemetry,
            },
            "ui_twin": {
                "side": "center",
                "radius_ratio": self._deg_to_pix(self.init_deg) / self.per_screen_w_px,
            },
        }
        return cmds, tel

    def build_prewarm_commands(self) -> List[dict]:
        _gray = [0, 0, 0]
        max_r = self._deg_to_pix(self.max_deg)
        return [
            {"id": "_bg", "type": "rect", "width": self.mask_w, "height": self.mask_h,
             "pos": (0, 0), "fillColor": _gray, "lineColor": _gray, "lineWidth": 0},
            {"id": "stim", "type": "circle", "radius": max_r, "pos": (0, 0),
             "fillColor": _gray, "lineColor": _gray, "lineWidth": 0, "edges": 256},
        ]

    def process_frame(
        self, elapsed_time: float, trial_context: dict, hw_telemetry: dict
    ) -> Tuple[bool, List[dict], dict]:
        self._frame_counter += 1
        t_type = trial_context["type"]

        is_done = False
        theta = self.init_deg
        hw_cmd = None
        phase = "Trial"
        stim_active = 0
        wind_active = 0

        if t_type in ["looming_wind", "baseline_visual"]:
            lv_s = trial_context.get("lv_ratio_ms", self.LV_RATIO_MS) / 1000.0
            t_col = self._collision_time_s(lv_s, self.init_deg)

            # 严格依据时间轴进行状态切片
            # 刺激结束后进入静默录制窗口（PostStimulus），确保数据采集完整
            if elapsed_time >= t_col + 1.0 + self._post_delay:
                is_done = True
                phase = "PostStimulus_End"
            elif elapsed_time >= t_col + 1.0:
                theta = self.init_deg
                phase = "PostStimulus"
                stim_active = 0
            elif elapsed_time >= t_col:
                theta = self.max_deg
                phase = "Collision_TTC0"
                stim_active = 1
            else:
                delta = max(t_col - elapsed_time, 0.001)
                theta = math.degrees(2 * math.atan(lv_s / delta))
                theta = min(theta, self.max_deg)
                phase = "Looming"
                stim_active = 1

        elif t_type == "baseline_wind":
            if elapsed_time >= (self._baseline_delay + self._baseline_post + self._post_delay):
                is_done = True
            elif elapsed_time >= (self._baseline_delay + self._baseline_post):
                phase = "PostStimulus"
                theta = self.init_deg
                stim_active = 0
            else:
                phase = "Baseline"
                theta = self.init_deg
                stim_active = 1

        cmds = self._build_stimulus_commands(theta, bool(stim_active))

        ui_color = (
            "lime"
            if phase == "Looming"
            else ("yellow" if phase == "Collision_TTC0"
            else ("gray" if phase in ("PostStimulus", "PostStimulus_End")
            else ("orange" if phase == "Baseline" else "cyan")))
        )
        radius_ratio = self._deg_to_pix(theta) / self.per_screen_w_px
        tel = {
            "phase": phase,
            "hw_cmd": hw_cmd,
            "ui_color": ui_color,
            "ui_metrics": {
                "theta": round(theta, 1),
                "side": "center",
                **hw_telemetry,
            },
            "ui_twin": {
                "side": "center",
                "radius_ratio": radius_ratio,
            },
        }
        return is_done, cmds, tel


# ---------------------------------------------------------------------------
# Wind Paradigm (Pure wind stimulus, no visual)
# ---------------------------------------------------------------------------


class WindParadigm(BaseParadigm):
    """Pure tactile wind stimulus paradigm without visual stimulus rendering."""

    EXPERIMENT_PATTERNS = {
        "Wind Only": "wind_only",
    }

    def __init__(self, debug_mode: bool = False, config: Optional[dict] = None) -> None:
        self.config = config or {}
        self.min_delay = float(
            self.config.get("Min Delay (s)", self._schema_default("Min Delay (s)"))
        )
        self.max_delay = float(
            self.config.get("Max Delay (s)", self._schema_default("Max Delay (s)"))
        )
        self.wind_duration = 2.0  # fixed recording period after wind onset

        screen_w_px = int(self.config.get("Screen Width (px)", 3840))
        screen_h_px = int(self.config.get("Screen Height (px)", 1080))

        self.screen_w = float(screen_w_px // 3 if debug_mode else screen_w_px)
        self.screen_h = float(screen_h_px // 2 if debug_mode else screen_h_px)
        self._win_w = self.screen_w
        self._win_h = self.screen_h
        self._frame_counter = 0

    @classmethod
    def get_available_patterns(cls) -> List[str]:
        return list(cls.EXPERIMENT_PATTERNS.keys())

    @classmethod
    def get_parameter_schema(cls) -> Dict[str, Dict[str, Any]]:
        return {
            "Min Delay (s)": {
                "type": "float",
                "default": 0.0,
                "min": 0.0,
                "max": 60.0,
                "label": "Min Delay (s)",
            },
            "Max Delay (s)": {
                "type": "float",
                "default": 0.0,
                "min": 0.0,
                "max": 60.0,
                "label": "Max Delay (s)",
            },
            "Execution Mode": {
                "type": "choice",
                "default": "Auto",
                "choices": ["Auto", "Manual", "Kinematic"],
                "label": "Execution Mode",
            },
        }

    @classmethod
    def get_sync_channels(cls) -> List[str]:
        return ["Trial Active", "Wind Onset"]

    def generate_trials(self, pattern_key: str) -> List[Dict[str, Any]]:
        sides = ["L"] * 9 + ["R"] * 9
        random.shuffle(sides)
        trials = []
        for i, side in enumerate(sides):
            delay_sec = random.uniform(self.min_delay, self.max_delay)
            trials.append({
                "type": "wind_only",
                "trial_idx": i,
                "side": side,
                "delay_sec": delay_sec,
            })
        return trials

    def prepare_trial(self, trial_context: dict) -> str:
        self._wind_triggered = False
        self._post_delay = random.uniform(1.5, 2.5)
        return ""

    def _build_blank_bg(self) -> dict:
        return {
            "id": "_bg",
            "type": "rect",
            "width": self.screen_w,
            "height": self.screen_h,
            "pos": (0, 0),
            "fillColor": [0, 0, 0],
            "lineColor": [0, 0, 0],
        }

    def get_idle_frame(self, hw_telemetry: dict) -> Tuple[List[dict], dict]:
        sync = self._build_sync_markers(False, "dual")
        tel = {
            "phase": "Idle",
            "hw_cmd": None,
            "ui_color": "cyan",
            "ui_metrics": {
                **hw_telemetry,
            },
            "ui_twin": {
                "side": "—",
                "radius_ratio": 0.0,
            },
        }
        return [self._build_blank_bg(), *sync], tel

    def process_frame(
        self, elapsed_time: float, trial_context: dict, hw_telemetry: dict
    ) -> Tuple[bool, List[dict], dict]:
        self._frame_counter += 1
        delay_sec = trial_context["delay_sec"]
        side = trial_context["side"]

        hw_cmd = None
        phase = "Waiting"

        if not self._wind_triggered and elapsed_time >= delay_sec:
            self._wind_triggered = True
            self._wind_onset_time = elapsed_time
            hw_cmd = f"<{side},0>"
            phase = "Wind"
        elif self._wind_triggered:
            wind_elapsed = elapsed_time - self._wind_onset_time
            if wind_elapsed >= self.wind_duration + self._post_delay:
                phase = "PostWind_End"
            elif wind_elapsed >= self.wind_duration:
                phase = "PostWind"
            else:
                phase = "Wind"

        is_done = (
            self._wind_triggered
            and (elapsed_time - self._wind_onset_time) >= self.wind_duration + self._post_delay
        )

        sync = self._build_sync_markers(True, "dual")
        ui_color = (
            "lime" if phase == "Wind"
            else ("gray" if phase in ("PostWind", "PostWind_End") else "cyan")
        )
        twin_side = "left" if side == "L" else "right"
        tel = {
            "phase": phase,
            "hw_cmd": hw_cmd,
            "ui_color": ui_color,
            "ui_metrics": {
                "side": side,
                "delay_sec": round(delay_sec, 3),
                "wind_triggered": self._wind_triggered,
                **hw_telemetry,
            },
            "ui_twin": {
                "side": twin_side,
                "radius_ratio": 1.0 if phase == "Wind" else 0.0,
            },
        }
        return is_done, [self._build_blank_bg(), *sync], tel


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

PARADIGM_REGISTRY: Dict[str, type] = {
    "Looming": LoomingParadigm,
    "LoomingGrid": LoomingGridParadigm,
    "OpeningEdgeProbe": OpeningEdgeProbeParadigm,
    "ClassicLooming": ClassicLoomingParadigm,
    "OpticFlow": OpticFlowParadigm,
    "MovementTrace": MovementTraceParadigm,
    "Blank": BlankParadigm,
    "Grating": GratingParadigm,
    "SingleLooming": SingleLoomingParadigm,
    "Wind": WindParadigm,
}


def get_available_patterns() -> dict:
    mapping = {}
    for cls_name, cls_obj in PARADIGM_REGISTRY.items():
        for pat in cls_obj.get_available_patterns():
            mapping[pat] = cls_name
    return mapping
