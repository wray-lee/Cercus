import multiprocessing as mp
import queue
import random
import re
import signal
import threading
import time
from typing import Any, Dict, List, Tuple

import numpy

from src.core.hardware import KinematicsParser, MockSerialDaemon, SerialDaemon
from src.core.kinematics import KinematicEngine
from src.core.logger import GroundTruthLogger
from src.core.render import CoreRenderer
from src.models.paradigm import PARADIGM_REGISTRY


adaption_duration: float = 3.0  # seconds
initial_baseline_dur: float = 2.0
ABORT_KEY = "0"

# MUST equal the firmware's MAX_DELAY_MS (hardware/src/main.cpp). The firmware
# silently drops a `<DIR,DELAY_MS>` whose DELAY_MS exceeds it: the valve never
# fires and nothing is reported back, so the session is refused up front instead.
FIRMWARE_MAX_DELAY_MS: int = 60000
# Firmware build the valve timing was verified against (hardware repo commit);
# recorded in every session_config event. Update together with a re-flash.
FIRMWARE_VERSION: str = "hardware@3920573"
_WIND_CMD = re.compile(r"<([A-Za-z]+),(\d+)>")

_shutdown_event = threading.Event()


def create_ipc_queues() -> Tuple[mp.Queue, mp.Queue]:
    return mp.Queue(maxsize=32), mp.Queue(maxsize=256)


def _term_handler(signum: int, frame: Any) -> None:
    _shutdown_event.set()


def worker_entry(config: Dict[str, Any], cmd_q: mp.Queue, telemetry_q: mp.Queue) -> None:
    import sys
    _shutdown_event.clear()
    signal.signal(signal.SIGTERM, _term_handler)
    signal.signal(signal.SIGINT, _term_handler)

    try:
        GenericWorker(config, cmd_q, telemetry_q).run()
    finally:
        sys.exit(0)


class ExperimentAbort(Exception):
    """Exception raised when an experiment is aborted via UI or abort key."""
    pass


class HardwareDisconnectError(Exception):
    """Exception raised when hardware serial daemon stops unexpectedly."""
    pass


class GenericWorker:
    """Worker process executing experimental trials, stimulus rendering, and telemetry."""

    def __init__(self, config: Dict[str, Any], cmd_q: mp.Queue, telemetry_q: mp.Queue) -> None:
        from src.models.paradigm import BaseParadigm
        BaseParadigm._apply_random_seed(config)
        self.config = config
        self.cmd_queue = cmd_q
        self.telemetry_queue = telemetry_q

        p_name = config.get("Paradigm Class", "Looming")
        p_cls = PARADIGM_REGISTRY.get(p_name, PARADIGM_REGISTRY["Looming"])
        self.paradigm = p_cls(debug_mode=config.get("Debug Mode", False), config=config)

        schema = self.paradigm.get_telemetry_schema()
        self.parser = KinematicsParser(schema, calib_factors=config.get("calib_factors"))
        matrix = config.get("calib_matrix")
        if (isinstance(matrix, list) and len(matrix) == 3
                and all(isinstance(r, list) and len(r) == 3 for r in matrix)):
            self.parser.set_calib_matrix(matrix)
        self.abort_flag = False
        self._last_tel_data = {h: 0.0 for _, _, h in schema}
        self._last_tel_data.update({
            "k_angle": 0.0,
            "k_turn_speed": 0.0,
            "k_move_speed": 0.0,
            "k_disp": 0.0,
            "pos_x": 0.0,
            "pos_y": 0.0,
        })
        self.event = None
        self._last_telemetry_push = 0.0
        self._telemetry_interval = 0.03  # 30ms downsampling interval

        self.kinematic_engine = KinematicEngine(
            error_callback=self._kinematic_error_handler
        )
        # Precomputed field lookup for zero-allocation _drain_hardware
        self._field_keys = self.parser.field_keys
        _fk = self._field_keys
        self._ard_time_idx = _fk.index("ard_time") if "ard_time" in _fk else -1
        self._dx_idx = _fk.index("dx") if "dx" in _fk else -1
        self._dy_idx = _fk.index("dy") if "dy" in _fk else -1
        self._dz_idx = _fk.index("dz") if "dz" in _fk else -1

    def _push_telemetry_debounced(self, session_num: int, trial_idx: int, total_trials: int, data: dict, hw_tel: dict = None):
        now = time.monotonic()
        if now - self._last_telemetry_push < self._telemetry_interval:
            return
        self._last_telemetry_push = now

        payload = self._build_telemetry(session_num, trial_idx, total_trials, data, hw_tel)
        try:
            self.telemetry_queue.put_nowait(payload)
        except queue.Full:
            pass
        except (BrokenPipeError, EOFError, ValueError):
            self.abort_flag = True

    def _push(self, frame: dict, force: bool = False):
        try:
            if force:
                # Forced frames (verdicts and terminal signals) take priority
                # over stale downsampled telemetry when the bounded queue is
                # full.  Discarding one old frame is preferable to losing the
                # event that describes the trial or worker outcome.
                try:
                    self.telemetry_queue.put_nowait(frame)
                except queue.Full:
                    try:
                        self.telemetry_queue.get_nowait()
                    except (queue.Empty, ValueError, OSError, EOFError):
                        pass
                    try:
                        self.telemetry_queue.put(frame, timeout=0.1)
                    except queue.Full:
                        self.abort_flag = True
                    except (BrokenPipeError, EOFError, ValueError):
                        self.abort_flag = True
                except (BrokenPipeError, EOFError, ValueError):
                    self.abort_flag = True
                return

            now = time.monotonic()
            if now - self._last_telemetry_push < self._telemetry_interval:
                return
            self._last_telemetry_push = now

            self.telemetry_queue.put_nowait(frame)
        except queue.Full:
            pass
        except (BrokenPipeError, EOFError, ValueError):
            self.abort_flag = True

    def _sync_state(self, clear_keys: bool = True):
        if clear_keys and self.event:
            self.event.getKeys()

        parent = mp.parent_process()
        if parent is not None and not parent.is_alive():
            self.abort_flag = True

        if _shutdown_event.is_set():
            self.abort_flag = True

        if self.abort_flag:
            raise ExperimentAbort("Received abort command")

        try:
            while not self.cmd_queue.empty():
                cmd = self.cmd_queue.get_nowait()
                if cmd.get("action") in ("ABORT", "POISON_PILL"):
                    self.abort_flag = True
                    break
        except queue.Empty:
            pass

        if self.abort_flag:
            raise ExperimentAbort("Received abort command")

    def _drain_hardware(self, logger, hw_daemon) -> dict:
        items = hw_daemon.drain_queue()
        if items:
            # Parse each item ONCE — reuse the parsed result for both logging
            # and kinematic update.  parse() calls _apply_calibration() which
            # mutates the spatial hysteresis accumulator; calling it again via
            # get_telemetry() would double-count every sample.
            #
            # Zero-allocation: field_keys, index lookups precomputed in __init__.
            kin_rows = []
            log_open = logger and logger.is_open()
            g_id = logger.global_trial_id if log_open else 0
            ard_idx = self._ard_time_idx
            dx_idx = self._dx_idx
            dy_idx = self._dy_idx
            dz_idx = self._dz_idx
            field_keys = self._field_keys
            last_row = None
            for sys_t, raw in items:
                row = self.parser.parse(sys_t, raw, g_id)
                if row is None:
                    continue
                if log_open:
                    kin_rows.append(row)
                # row layout: [sys_time_str, field0, field1, ..., g_id]
                # Extract fields directly to avoid a per-sample list slice.
                last_row = row
                _ard = row[1 + ard_idx] if ard_idx >= 0 else None
                t_sec = float(_ard) / 1000.0 if (_ard is not None and float(_ard) > 0.0) else float(sys_t)
                self.kinematic_engine.update(
                    t_sec,
                    float(row[1 + dx_idx]) if dx_idx >= 0 else 0.0,
                    float(row[1 + dy_idx]) if dy_idx >= 0 else 0.0,
                    float(row[1 + dz_idx]) if dz_idx >= 0 else 0.0,
                )

            if last_row is not None:
                # Update pre-allocated dictionary in place for the last item.
                for idx, k in enumerate(field_keys):
                    self._last_tel_data[k] = last_row[1 + idx]

            if kin_rows and log_open:
                logger.log_kinematics_batch(kin_rows)

        return self._inject_kinematics(self._last_tel_data)

    def _kinematic_error_handler(self, err_type: str, msg: str, data: object):
        pass

    def _inject_kinematics(self, hw_tel: dict) -> dict:
        eng = self.kinematic_engine
        hw_tel["k_angle"] = round(eng.cum_dz, 2)
        hw_tel["k_turn_speed"] = round(eng.turn_speed, 2)
        hw_tel["k_move_speed"] = round(eng.move_speed, 2)
        hw_tel["k_disp"] = round(eng.cum_disp, 2)
        hw_tel["pos_x"] = round(getattr(eng, "pos_x", 0.0), 2)
        hw_tel["pos_y"] = round(getattr(eng, "pos_y", 0.0), 2)
        return hw_tel

    @staticmethod
    def _sanitize_metrics(metrics: dict) -> dict:
        sanitized = {}
        for k, v in metrics.items():
            if isinstance(v, numpy.ndarray):
                if v.size <= 4:
                    sanitized[k] = v.tolist()
                else:
                    sanitized[k] = f"[array:{v.shape}]"
            elif isinstance(v, (list, tuple)):
                if len(v) <= 8:
                    sanitized[k] = v
                else:
                    sanitized[k] = f"[list:{len(v)}]"
            elif isinstance(v, dict):
                sanitized[k] = f"[dict:{len(v)}]"
            else:
                sanitized[k] = v
        return sanitized

    def _build_telemetry(
        self, session_num: int, trial_idx: int, total_trials: int, data: dict,
        hw_tel: dict = None,
    ) -> dict:
        payload = {
            "action": "telemetry",
            "session_num": session_num,
            "trial_idx": trial_idx,
            "total_trials": total_trials,
        }
        ui_metrics = data.get("ui_metrics", {})
        if hw_tel:
            for key in ("k_angle", "k_turn_speed", "k_move_speed", "k_disp", "pos_x", "pos_y"):
                if key in hw_tel:
                    ui_metrics[key] = hw_tel[key]
        data = {**data, "ui_metrics": self._sanitize_metrics(ui_metrics)}
        payload.update(data)
        return payload

    def _preflight_wind_delays(self, trials: List[Dict[str, Any]]) -> None:
        """Refuse the session if any trial's wind delay exceeds the firmware limit."""
        # prepare_trial draws from the global RNGs; restore them so the
        # preflight doesn't shift post-stimulus delays for a given seed.
        rng_state, np_state = random.getstate(), numpy.random.get_state()
        try:
            over = []
            for i, trial in enumerate(trials, 1):
                m = _WIND_CMD.fullmatch(self.paradigm.prepare_trial(trial) or "")
                if m and int(m[2]) > FIRMWARE_MAX_DELAY_MS:
                    over.append(f"trial {i} ({trial.get('condition') or trial.get('type')}): {m[2]} ms")
        finally:
            random.setstate(rng_state)
            numpy.random.set_state(np_state)
        if over:
            raise ValueError(
                f"Preflight failed: {len(over)} trial(s) have a wind delay above the "
                f"firmware limit MAX_DELAY_MS={FIRMWARE_MAX_DELAY_MS} ms "
                f"(the firmware would silently drop the command): {'; '.join(over[:3])}"
                f"{' ...' if len(over) > 3 else ''}. Session not started."
            )

    def _trigger_params(self) -> dict:
        """evaluate_trigger arguments from the config.

        Each declared channel binds via its schema ``role``. Unset roles keep
        their disable sentinel: 0.0 for dist/angle, -1.0 for speed and 0.0 for
        the window (a 0.0 SPEED means "stationary", not off).
        """
        trig = {"dist": 0.0, "angle": 0.0, "speed": -1.0, "speed_duration": 0.0}
        for key, meta in self.paradigm.get_kinematic_trigger_schema().items():
            role = meta.get("role")
            if role is None:
                continue
            en_key = meta.get("enable_key")
            if en_key and not bool(self.config.get(en_key, meta.get("enable_default", True))):
                continue
            trig[role] = float(self.config.get(key, meta.get("default", 0.0)))
        return trig

    def _log_session_config(self, logger: GroundTruthLogger, clock: Any) -> None:
        eng = KinematicEngine
        gate = {}
        if self.paradigm.kinematic_trigger_active(self.config):
            # ponytail: mirrors the inline constants in KinematicEngine.update (duration-gated
            # stationary trigger); hoist them to class attributes if they ever change again
            cons = eng.USE_CONSERVATIVE_NOISE_PARAMS
            gate = {"trigger": self._trigger_params(),
                    "quiet_speed_threshold": 15.0 if cons else eng.QUIET_SPEED_THRESHOLD,
                    "noise_gate_s": 0.030 if cons else 0.005}
        logger.log_event(
            "session_config", clock.getTime(),
            seed=self.config.get("Random Seed"),
            firmware=FIRMWARE_VERSION,
            first_global_trial_id=logger.global_trial_id + 1,
            execution_mode=self.config.get("Execution Mode"),
            **gate,
            **self.paradigm.session_metadata(),
        )

    @staticmethod
    def _send_wind_cmd(hw_daemon: Any, logger: GroundTruthLogger, clock: Any, cmd: str) -> None:
        """Queue `<DIR,DELAY_MS>` for the serial daemon and log it, for per-trial audit.

        send_command drops silently when its queue is full, so this proves the
        host issued the command, not that it reached the wire.
        """
        hw_daemon.send_command(cmd)
        m = _WIND_CMD.fullmatch(cmd)
        logger.log_event(
            "wind_cmd_queued", clock.getTime(),
            cmd=cmd, dir=m[1] if m else None, delay_ms=int(m[2]) if m else None,
        )

    def _present(
        self,
        renderer: CoreRenderer,
        cmds: list,
    ):
        renderer.draw_commands(cmds)
        renderer.flip()

    def run(self) -> None:
        hw_daemon, logger, renderer, core_module = None, None, None, None
        try:
            from psychopy import core, event

            core_module = core
            self.event = event

            sp = self.config.get("Serial Port", "mock")
            clock = core.Clock()
            if sp == "mock":
                hw_daemon = MockSerialDaemon()
                hw_daemon.start(
                    time_func=clock.getTime,
                    mock_generator=self.paradigm.get_mock_generator(),
                )
            else:
                hw_daemon = SerialDaemon(sp)
                hw_daemon.start(time_func=clock.getTime)

            self.event.globalKeys.add(
                key=ABORT_KEY, func=lambda: setattr(self, "abort_flag", True)
            )
            logger = GroundTruthLogger(self.config.get("_output_dir", "."))

            debug = self.config.get("Debug Mode", False)
            screen_w_px = int(self.config.get("Screen Width (px)", 3840))
            screen_h_px = int(self.config.get("Screen Height (px)", 1080))
            renderer = CoreRenderer(
                win_size=(screen_w_px // 3, screen_h_px // 2) if debug else (screen_w_px, screen_h_px),
                is_fullscr=not debug,
                screen_id=0 if debug else int(self.config["Stimulus Screen ID"]),
                wait_blanking=not debug,
            )

            # --- Pre-warm: GPU 显存预分配 ---
            # 1) get_idle_frame 创建基础对象（bg rects, bezel, 小半径 circle）
            _warm_cmds, _ = self.paradigm.get_idle_frame({})
            renderer.draw_commands(_warm_cmds)
            renderer.flip()
            # 2) build_prewarm_commands 以 max_deg 半径创建 circle（灰色填充=不可见）
            #    强制 GPU 分配最大尺寸 VBO/纹理，试次首帧仅做轻量属性更新
            if hasattr(self.paradigm, "build_prewarm_commands"):
                _prewarm = self.paradigm.build_prewarm_commands()
                if _prewarm:
                    renderer.draw_commands(_prewarm)
                    renderer.flip()

            # --- Adaptation ---
            self.kinematic_engine.reset()
            t0 = clock.getTime()
            while clock.getTime() - t0 < adaption_duration:
                self._sync_state()
                hw_tel = self._drain_hardware(logger, hw_daemon)
                if hw_daemon and not hw_daemon.is_alive():
                    raise HardwareDisconnectError("Serial daemon died")
                cmds, tel = self.paradigm.get_idle_frame(hw_tel)
                tel["phase"] = "Adaptation"
                tel["ui_color"] = "#ff4d4d"
                self._present(renderer, cmds)
                self._push_telemetry_debounced(0, 0, 0, tel, hw_tel=hw_tel)
            # --- Pre-warm: generate trials & open session before any wait ---
            total_sessions = int(self.config["Total Sessions"])
            first_session_num = int(self.config["Session Number"])
            trials = self.paradigm.generate_trials(
                self.config["Experiment Pattern"]
            )
            self._preflight_wind_delays(trials)
            logger.open_session(
                self.config.get("Subject ID"),
                first_session_num,
                self.parser.get_headers(),
            )
            self._log_session_config(logger, clock)
            # Pre-prepare first trial so SPACE triggers zero-delay rendering
            first_init_cmd = ""
            if trials:
                first_init_cmd = self.paradigm.prepare_trial(trials[0])

            # --- Auto-start wait ---
            if self.config.get("Execution Mode") in ("Auto", "Kinematic"):
                self.kinematic_engine.reset()
                self.event.clearEvents()
                while True:
                    self._sync_state(clear_keys=False)
                    if self.abort_flag:
                        raise ExperimentAbort("Aborted during wait phase")
                    hw_tel = self._drain_hardware(logger, hw_daemon)
                    if hw_daemon and not hw_daemon.is_alive():
                        raise HardwareDisconnectError("Serial daemon died")
                    cmds, tel = self.paradigm.get_idle_frame(hw_tel)
                    tel["phase"] = "WAIT [SPACE] (Auto Start)"
                    tel["ui_color"] = "orange"
                    self._present(renderer, cmds)
                    self._push_telemetry_debounced(0, 0, 0, tel, hw_tel=hw_tel)

                    all_keys = self.event.getKeys()
                    keys = [k for k in all_keys if k in ["space", ABORT_KEY]]
                    if ABORT_KEY in keys:
                        self.abort_flag = True
                        raise ExperimentAbort()
                    if "space" in keys:
                        break

            # --- Initial Baseline ---
            # 全局前置基线采集：确保首个试次 TTC-6000ms 有充足的静止历史数据
            self.kinematic_engine.reset()
            t_baseline = clock.getTime()
            logger.log_event("initial_baseline_start", t_baseline, duration=initial_baseline_dur)
            while clock.getTime() - t_baseline < initial_baseline_dur:
                self._sync_state()
                hw_tel = self._drain_hardware(logger, hw_daemon)
                if hw_daemon and not hw_daemon.is_alive():
                    raise HardwareDisconnectError("Serial daemon died")
                cmds, tel = self.paradigm.get_idle_frame(hw_tel)
                tel["phase"] = "Initial Baseline"
                tel["ui_color"] = "#4488ff"
                self._present(renderer, cmds)
                self._push_telemetry_debounced(0, 0, 0, tel, hw_tel=hw_tel)
            logger.log_event("initial_baseline_end", clock.getTime())

            # --- Session loop ---
            s_idx = 0
            while True:
                if total_sessions != -1 and s_idx >= total_sessions:
                    break

                self._sync_state()

                if s_idx > 0:
                    current_session = int(self.config["Session Number"]) + s_idx
                    trials = self.paradigm.generate_trials(
                        self.config["Experiment Pattern"]
                    )
                    self._preflight_wind_delays(trials)
                    logger.open_session(
                        self.config.get("Subject ID"),
                        current_session,
                        self.parser.get_headers(),
                    )
                    self._log_session_config(logger, clock)
                else:
                    current_session = first_session_num

                for t_idx, trial in enumerate(trials):
                    self._sync_state()
                    if s_idx == 0 and t_idx == 0:
                        init_cmd = first_init_cmd
                    else:
                        init_cmd = self.paradigm.prepare_trial(trial)

                    # --- ITI ---
                    if t_idx > 0:
                        iti_raw = self.config.get("ITI Range (sec)", "0-0")
                        parts = iti_raw.split("-")
                        dur = random.uniform(float(parts[0]), float(parts[1])) if len(parts) == 2 else float(parts[0])
                        if dur <= 0:
                            pass
                        else:
                            self.kinematic_engine.reset()
                            t_iti = clock.getTime()
                            logger.log_event("iti_start", t_iti, duration=dur)
                            while clock.getTime() - t_iti < dur:
                                self._sync_state()
                                hw_tel = self._drain_hardware(logger, hw_daemon)
                                if hw_daemon and not hw_daemon.is_alive():
                                    raise HardwareDisconnectError("Serial daemon died")
                                cmds, tel = self.paradigm.get_idle_frame(
                                    hw_tel
                                )
                                tel["phase"] = f"ITI ({clock.getTime()-t_iti:.1f}s)"
                                tel["ui_color"] = "orange"
                                self._present(renderer, cmds)
                                self._push_telemetry_debounced(
                                    current_session, t_idx, len(trials), tel,
                                    hw_tel=hw_tel,
                                )

                    # --- Manual wait ---
                    if self.config.get("Execution Mode") == "Manual":
                        self.kinematic_engine.reset()
                        self.event.clearEvents()
                        while True:
                            self._sync_state(clear_keys=False)
                            if self.abort_flag:
                                raise ExperimentAbort("Aborted during wait phase")
                            hw_tel = self._drain_hardware(logger, hw_daemon)
                            if hw_daemon and not hw_daemon.is_alive():
                                raise HardwareDisconnectError("Serial daemon died")
                            cmds, tel = self.paradigm.get_idle_frame(
                                hw_tel
                            )
                            tel["phase"] = "Wait [SPACE]"
                            tel["ui_color"] = "orange"
                            self._present(renderer, cmds)
                            self._push_telemetry_debounced(
                                current_session, t_idx, len(trials), tel,
                                hw_tel=hw_tel,
                            )

                            all_keys = self.event.getKeys()
                            keys = [k for k in all_keys if k in ["space", ABORT_KEY]]
                            if ABORT_KEY in keys:
                                self.abort_flag = True
                                raise ExperimentAbort()
                            if "space" in keys:
                                break

                    # --- Kinematic wait ---
                    wait_s = None
                    if self.paradigm.kinematic_trigger_active(self.config):
                        self.kinematic_engine.reset()
                        trig = self._trigger_params()
                        t_wait = clock.getTime()
                        while True:
                            self._sync_state(clear_keys=False)
                            if self.abort_flag:
                                raise ExperimentAbort("Aborted during wait phase")
                            hw_tel = self._drain_hardware(logger, hw_daemon)
                            if hw_daemon and not hw_daemon.is_alive():
                                raise HardwareDisconnectError("Serial daemon died")
                            cmds, tel = self.paradigm.get_idle_frame(
                                hw_tel
                            )
                            tel["phase"] = (
                                f"Kinematic Δ={self.kinematic_engine.cum_disp:.1f}"
                                f" θ={self.kinematic_engine.cum_dz:.1f}"
                                f" S={self.kinematic_engine.move_speed:.1f}"
                            )
                            tel["ui_color"] = "yellow"
                            self._present(renderer, cmds)
                            self._push_telemetry_debounced(
                                current_session, t_idx, len(trials), tel,
                                hw_tel=hw_tel,
                            )

                            all_keys = self.event.getKeys()
                            if ABORT_KEY in all_keys:
                                self.abort_flag = True
                                raise ExperimentAbort()

                            if self.kinematic_engine.evaluate_trigger(
                                trig["dist"],
                                trig["angle"],
                                trig["speed"],
                                trig["speed_duration"],
                            ):
                                wait_s = clock.getTime() - t_wait
                                break

                    # Reset dual-clock drift before next trial
                    hw_daemon._clock_offset = clock.getTime() - time.perf_counter()

                    logger.advance_trial()
                    logger.log_event("trial_start", clock.getTime(), **trial)
                    if wait_s is not None:
                        # record only: how long the kinematic gate held this trial back
                        logger.log_event("kinematic_wait", clock.getTime(), wait_s=round(wait_s, 4))
                    self.kinematic_engine.reset()
                    hw_daemon.flush_input()
                    t_trial = clock.getTime()
                    if init_cmd:
                        self._send_wind_cmd(hw_daemon, logger, clock, init_cmd)

                    # 状态追踪器初始化
                    current_phase = "TrialStart"

                    # --- Trial frame loop ---
                    while True:
                        self._sync_state()
                        elap = clock.getTime() - t_trial
                        hw_tel = self._drain_hardware(logger, hw_daemon)
                        if hw_daemon and not hw_daemon.is_alive():
                            raise HardwareDisconnectError("Serial daemon died")

                        is_done, cmds, tel = self.paradigm.process_frame(
                            elap, trial, hw_tel
                        )

                        # 泛型相变记录：当 paradigm 返回的 phase 发生变化时记录时间戳
                        new_phase = tel.get("phase", "Unknown")
                        if new_phase != current_phase:
                            logger.log_event(
                                "phase_transition",
                                clock.getTime(),
                                from_phase=current_phase,
                                to_phase=new_phase
                            )
                            current_phase = new_phase

                        if tel.get("hw_cmd"):
                            self._send_wind_cmd(hw_daemon, logger, clock, tel["hw_cmd"])

                        self._present(renderer, cmds)
                        self._push_telemetry_debounced(
                            current_session, t_idx + 1, len(trials), tel,
                            hw_tel=hw_tel,
                        )

                        if is_done:
                            break

                    # [新增] 精确记录试次终止时间
                    logger.log_event("trial_stop", clock.getTime())

                    # [新增] 试次后行为判定
                    verdict = self.paradigm.classify_response(
                        self.kinematic_engine, trial, clock.getTime() - t_trial
                    )
                    logger.log_event("trial_verdict", clock.getTime(), **verdict)
                    self._push({
                        "action": "trial_verdict",
                        "session_num": current_session,
                        "trial_idx": t_idx + 1,
                        "condition": trial.get("condition") or "—",
                        "side": trial.get("screen_side") or trial.get("direction") or trial.get("side", "—"),
                        **verdict,
                    }, force=True)

                # --- ISI ---
                if total_sessions == -1 or s_idx < total_sessions - 1:
                    isi_raw = self.config.get("ISI Range (sec)", "0-0")
                    isi_parts = isi_raw.split("-")
                    isi_dur = random.uniform(float(isi_parts[0]), float(isi_parts[1])) if len(isi_parts) == 2 else float(isi_parts[0])
                    if isi_dur <= 0:
                        pass
                    else:
                        self.kinematic_engine.reset()
                        t_isi = clock.getTime()
                        while clock.getTime() - t_isi < isi_dur:
                            self._sync_state()
                            hw_tel = self._drain_hardware(logger, hw_daemon)
                            if hw_daemon and not hw_daemon.is_alive():
                                raise HardwareDisconnectError("Serial daemon died")
                            cmds, tel = self.paradigm.get_idle_frame(hw_tel)
                            tel["phase"] = f"ISI ({clock.getTime()-t_isi:.1f}s)"
                            tel["ui_color"] = "orange"
                            self._present(renderer, cmds)
                            self._push_telemetry_debounced(
                                current_session, 0, len(trials), tel, hw_tel=hw_tel
                            )
                s_idx += 1

            logger.flush_kinematics()
            self._push({"action": "worker_done"}, force=True)

        except ExperimentAbort:
            self._push({"action": "worker_abort"}, force=True)
            time.sleep(0.1)
        except Exception as e:
            self._push({"action": "worker_error", "error": str(e)}, force=True)
            time.sleep(0.1)
        finally:
            # 仅清空 cmd_queue，绝对不能清空 telemetry_queue 以免吞掉发出的终端信号
            if self.cmd_queue:
                try:
                    while not self.cmd_queue.empty():
                        self.cmd_queue.get_nowait()
                except Exception:
                    pass

            # The worker owns telemetry_queue as its producer.  Let its
            # feeder thread finish writing queued terminal/event packets;
            # cancel_join_thread() here could abandon those packets.
            if self.cmd_queue:
                try:
                    self.cmd_queue.cancel_join_thread()
                except Exception:
                    pass

            if hw_daemon:
                hw_daemon.flush_input()
                hw_daemon.stop()
            if logger:
                logger.shutdown()
            if renderer:
                renderer.close()
