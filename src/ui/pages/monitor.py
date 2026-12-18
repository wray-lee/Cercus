"""Monitor page — /monitor (read-only, browser-accessible, no controls)."""
from nicegui import ui

from src.ui.controller import ExperimentController
from src.ui.state import AppState
from src.ui.components.trajectory import trajectory_canvas
from src.ui.components.twin_preview import twin_preview_canvas, update_twin
from src.ui.components.verdict_table import verdict_table
from src.ui.components.hw_status import hw_status_panel
from src.ui.components.calibration import calibration_drawer
from src.ui.components.status_strip import build_status_strip, create_tick


def build_monitor(state: AppState, controller: ExperimentController) -> None:
    """Build the read-only monitor UI. Called inside @ui.page handler."""
    from src.ui.theme import apply_theme
    apply_theme()

    with ui.column().classes('w-full p-3 gap-2 flex-nowrap workspace-container').style(
        'min-height: 100dvh; min-width: 0;'
    ):
        # ── Header + shared status strip + collapsible calibration drawer ──
        with ui.row().classes('w-full items-center gap-2'):
            ui.label('Cercus Monitor').classes('text-sm font-bold').style('color: var(--accent);')
            ui.label('READ-ONLY').classes(
                'mono text-[9px] font-bold px-1.5 py-0.5 rounded-full tone-muted'
            )
        strip = build_status_strip(show_subject=False)
        calib_card = calibration_drawer(controller, strip['calib_slot'], show_status_line=True)

        # ── Visuals + Hardware grid (Stimulus+Hardware | Trajectory on >=760px) ──
        with ui.element('div').classes('workspace-grid'):
            with ui.card().classes('w-full flex flex-col workspace-stim telemetry-card'):
                with ui.row().classes('items-center gap-1.5 mb-1'):
                    ui.icon('monitor').classes('text-[14px]').style('color: var(--text-muted);')
                    ui.label('Stimulus Preview').classes('sec-title')
                twin_container = twin_preview_canvas()

            with ui.card().classes('w-full flex flex-col workspace-traj telemetry-card'):
                with ui.row().classes('items-center gap-1.5 mb-1'):
                    ui.icon('route').classes('text-[14px]').style('color: var(--text-muted);')
                    ui.label('Trajectory').classes('sec-title')
                traj_container = trajectory_canvas(state)
                with ui.row().classes('w-full gap-2 justify-center mt-1'):
                    kin_angle = ui.label('θ: —').classes('mono text-[10px] font-semibold').style('color: var(--accent);')
                    kin_turn = ui.label('ω: —').classes('mono text-[10px] font-semibold').style('color: var(--ok);')
                    kin_disp = ui.label('D: —').classes('mono text-[10px] font-semibold').style('color: var(--warn);')

            hw = hw_status_panel(state)
            hw.classes('workspace-hw telemetry-card')

        # ── Full-width Verdicts stage ──
        verd = verdict_table(state)
        verd.classes('w-full telemetry-card')

        # ── Collapsible Configuration snapshot (collapsed by default for mobile) ──
        with ui.expansion('Configuration', icon='tune', value=False).classes(
            'w-full config-expansion'
        ).props('dense header-class="sec-title"'):
            config_grid = ui.element('div').classes('w-full p-2').style(
                'display: grid; gap: 8px; font-size: 11px; '
                'grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));'
            )

    # ── Shared tick loop (same as dashboard, zero duplication) ──
    tick = create_tick(
        state, controller, strip,
        extra_components={
            'hw': hw, 'verd': verd, 'calib': calib_card,
            'kin_angle': kin_angle, 'kin_turn': kin_turn, 'kin_disp': kin_disp,
            'config_grid': config_grid,
            '_update_config_grid': _update_config_grid,
        },
    )
    tick_timer = ui.timer(0.033, tick)

    # Canvas updates at 20Hz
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


# Keys to hide from monitor (internal / uninteresting)
_HIDDEN_KEYS = {'_output_dir', 'calib_matrix', 'Sync Topology'}


def _update_config_grid(grid, cfg):
    if not cfg:
        return
    # Cache check — skip rebuild if config hasn't changed
    prev = getattr(grid, '_last_cfg', None)
    if prev is not None and prev == cfg:
        return
    grid._last_cfg = dict(cfg)
    grid.clear()
    with grid:
        for k, v in cfg.items():
            if k in _HIDDEN_KEYS:
                continue
            v_str = str(v)
            if len(v_str) > 80:
                v_str = v_str[:77] + '…'
            with ui.element('div').classes('cell rounded px-2 py-1'):
                ui.label(k).classes('text-[10px]').style('color: var(--text-muted);')
                ui.label(v_str).classes('text-xs mono').style('color: var(--text);')
