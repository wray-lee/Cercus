"""Dashboard page — /dashboard (token-gated, native window, full controls)."""
from nicegui import ui

from src.ui.controller import ExperimentController
from src.ui.state import AppState
from src.ui.components.titlebar import titlebar
from src.ui.components.config_panel import config_panel
from src.ui.components.calibration import calibration_drawer
from src.ui.components.trajectory import trajectory_canvas
from src.ui.components.twin_preview import twin_preview_canvas, update_twin
from src.ui.components.verdict_table import verdict_table
from src.ui.components.hw_status import hw_status_panel
from src.ui.components.status_strip import build_status_strip, create_tick


def build_dashboard(state: AppState, controller: ExperimentController) -> None:
    """Build the full dashboard UI. Called inside @ui.page handler."""
    from src.ui.theme import apply_theme
    apply_theme()

    # ── Frameless window layout: titlebar + body ──
    sidebar_state = {'collapsed': False, 'el': None, 'btn': None}

    def _toggle_sidebar() -> None:
        sidebar_state['collapsed'] = not sidebar_state['collapsed']
        collapsed = sidebar_state['collapsed']
        if sidebar_state['el'] is not None:
            sidebar_state['el'].set_visibility(not collapsed)
        if sidebar_state['btn'] is not None:
            sidebar_state['btn'].props(
                f'icon="{"menu" if collapsed else "menu_open"}" '
                f'aria-expanded="{"false" if collapsed else "true"}"'
            )

    with ui.column().classes('w-full h-screen gap-0 overflow-hidden').style('height: 100dvh;'):
        sidebar_state['btn'] = titlebar(on_toggle_sidebar=_toggle_sidebar)

        # ── Main body: two columns ──
        with ui.row().classes('w-full flex-grow gap-0 flex-nowrap').style('min-height: 0; overflow: hidden;'):

            # ── Left column: scrollable config + sticky START/STOP footer ──
            with ui.column().classes(
                'h-full p-0 gap-0 overflow-hidden flex-nowrap'
            ).style(
                'width: 340px; min-width: 260px; flex-shrink: 1; min-height: 0; '
                'border-right: 1px solid var(--border);'
            ) as sidebar:
                sidebar_state['el'] = sidebar
                with ui.column().classes('w-full flex-grow overflow-y-auto p-3 gap-2').style(
                    'min-height: 0; scrollbar-gutter: stable; overscroll-behavior: contain;'
                ):
                    cfg_card, get_form_values, set_locked = config_panel()

                with ui.row().classes('w-full p-3 gap-2 flex-nowrap').style(
                    'flex-shrink: 0; background: var(--surface); '
                    'border-top: 1px solid var(--border);'
                ):
                    start_btn = ui.button(
                        'START',
                        on_click=lambda: _start(controller, get_form_values, state, start_btn, stop_btn, _btn_state, set_locked),
                    ).classes('flex-grow font-bold').props('dense unelevated no-caps').style(
                        'background-color: var(--btn-start) !important; color: white !important;'
                    )
                    stop_btn = ui.button(
                        'STOP',
                        on_click=lambda: _stop(controller, state, stop_btn),
                    ).classes('flex-grow font-bold').props('dense unelevated no-caps').style(
                        'background-color: var(--btn-stop) !important; color: white !important;'
                    )
                    stop_btn.disable()

            # ── Sync button & form lock state with worker on page load/refresh ──
            _btn_state = {'started': False}
            if controller.worker_alive:
                _btn_state['started'] = True
                start_btn.disable()
                stop_btn.enable()
                set_locked(True)

            # ── Right column: live workspace (hot zone + verdict stage) ──
            with ui.column().classes(
                'h-full overflow-y-auto p-3 gap-2 flex-nowrap workspace-container'
            ).style(
                'flex: 1 1 0%; min-width: 0; min-height: 0; '
                'scrollbar-gutter: stable; overscroll-behavior: contain;'
            ):
                # ── Status strip + collapsible calibration drawer ──
                strip = build_status_strip(show_subject=True)
                calib = calibration_drawer(controller, strip['calib_slot'], show_status_line=True)

                # ── Visuals + Hardware grid (Stimulus+Hardware | Trajectory on >=760px) ──
                with ui.element('div').classes('workspace-grid'):
                    with ui.card().classes('w-full flex flex-col workspace-stim telemetry-card'):
                        with ui.row().classes('items-center gap-1.5 mb-1'):
                            ui.icon('monitor').classes('text-[14px]').style('color: var(--text-muted);')
                            ui.label('Stimulus').classes('sec-title')
                        twin_container = twin_preview_canvas()

                    with ui.card().classes('w-full flex flex-col workspace-traj telemetry-card'):
                        with ui.row().classes('items-center gap-1.5 mb-1'):
                            ui.icon('route').classes('text-[14px]').style('color: var(--text-muted);')
                            ui.label('Trajectory').classes('sec-title')
                        traj_container = trajectory_canvas(state)
                        with ui.row().classes('w-full gap-2 justify-center mt-1'):
                            kin_angle = ui.label('θ: —').classes(
                                'mono text-[10px] font-semibold'
                            ).style('color: var(--accent);')
                            kin_turn = ui.label('ω: —').classes(
                                'mono text-[10px] font-semibold'
                            ).style('color: var(--ok);')
                            kin_disp = ui.label('D: —').classes(
                                'mono text-[10px] font-semibold'
                            ).style('color: var(--warn);')

                    hw = hw_status_panel(state)
                    hw.classes('workspace-hw telemetry-card')

                # ── Full-width Verdicts stage ──
                verd = verdict_table(state)
                verd.classes('w-full telemetry-card')

    # ── Dynamic favicon ──
    _setup_favicon()

    # ── Re-enable start on worker death (dashboard-only) ──
    # _btn_state was initialized above (line ~50) synced with controller.worker_alive

    def _check_worker_death():
        # Use controller.worker_alive directly — state.worker_died is transient (16ms)
        if _btn_state['started'] and not controller.worker_alive:
            _btn_state['started'] = False
            start_btn.enable()
            stop_btn.disable()
            set_locked(False)

    # ── Shared tick loop ──
    tick = create_tick(
        state, controller, strip,
        extra_components={
            'hw': hw, 'verd': verd, 'calib': calib,
            'kin_angle': kin_angle, 'kin_turn': kin_turn, 'kin_disp': kin_disp,
        },
        favicon_fn=_update_favicon,
    )

    def dashboard_tick() -> None:
        _check_worker_death()
        tick()

    tick_timer = ui.timer(0.033, dashboard_tick)

    # Trajectory + twin update at lower rate (50ms ≈ 20Hz)
    async def visual_tick() -> None:
        try:
            if hasattr(traj_container, '_traj_update'):
                await traj_container._traj_update()
            await update_twin(twin_container, state.ui_twin,
                              (state.hardware_metrics or {}).get('stim_state')
                              if state.worker_status == 'running' else 0)
        except Exception:
            pass

    visual_timer = ui.timer(0.05, visual_tick)

    from nicegui import context
    context.client.on_disconnect(lambda: (tick_timer.cancel(), visual_timer.cancel()))


# ── Favicon helpers ──
def _setup_favicon():
    ui.add_head_html('''
    <script>
    window._cercusFavicon = function(running) {
        const c = document.createElement('canvas'); c.width=32; c.height=32;
        const x = c.getContext('2d');
        x.clearRect(0,0,32,32);
        x.fillStyle = running ? '#C75449' : '#6EDBA1';
        x.beginPath(); x.arc(16,16,13,0,Math.PI*2); x.fill();
        if (!running) { x.fillStyle='#111110'; x.beginPath(); x.arc(16,16,5,0,Math.PI*2); x.fill(); }
        let link = document.querySelector('link[rel*="icon"]');
        if (!link) { link = document.createElement('link'); link.rel='icon'; document.head.appendChild(link); }
        link.href = c.toDataURL();
    };
    </script>
    ''')


def _update_favicon(is_running):
    try:
        ui.run_javascript(f'window._cercusFavicon && window._cercusFavicon({"true" if is_running else "false"})')
    except Exception:
        pass


def _start(controller, get_form_values, state, start_btn, stop_btn, btn_state, set_locked):
    # Guard: don't reset state if worker is already running (e.g. page refresh)
    if controller.worker_alive:
        return
    from src.ui.controller import ExperimentController
    import logging
    log = logging.getLogger(__name__)
    try:
        form = get_form_values()
        config = ExperimentController.build_config(form)
        if controller.calib_matrix:
            config['calib_matrix'] = controller.calib_matrix
        state.reset()
        state.status_text = 'Running...'
        state.worker_status = 'running'
        state.config_snapshot = config

        # Grant foreground permission BEFORE spawning, while we're still foreground
        import sys
        if sys.platform == 'win32':
            try:
                import ctypes
                ASFW_ANY = 0xFFFFFFFF
                ctypes.windll.user32.AllowSetForegroundWindow(ASFW_ANY)
            except Exception:
                pass

        controller.start_experiment(config)
    except Exception as exc:
        log.error('start_experiment failed: %s', exc, exc_info=True)
        controller.terminal_status = None
        controller.terminal_error = ""
        state.status_text = f'Start failed: {exc}'
        state.worker_status = 'worker_error'
        state.worker_error = str(exc)
        start_btn.enable()
        stop_btn.disable()
        set_locked(False)
        return
    btn_state['started'] = True
    start_btn.disable()
    stop_btn.enable()
    set_locked(True)


def _stop(controller, state, stop_btn):
    controller.stop_experiment()
    state.set_aborting()
    stop_btn.disable()
    # Do NOT enable start_btn here — _check_worker_death() does it
    # once the worker process has actually terminated.


