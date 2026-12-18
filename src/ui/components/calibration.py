"""Calibration matrix compact trigger pill + inline collapsible drawer."""
from typing import Any, Optional
from nicegui import ui

_UNSET = object()


def calibration_drawer(
    controller: Any,
    trigger_slot: Optional[ui.element] = None,
    *,
    show_status_line: bool = True,
) -> ui.element:
    """Create a collapsed-by-default calibration drawer toggled by a status-strip pill.

    Per-client open/closed state lives in the closure returned to the page, so
    Dashboard and LAN Monitor viewers toggle independently.
    """
    view = {'open': False, 'loaded': _UNSET}

    def _trigger_text(is_loaded: bool) -> str:
        chevron = '▴' if view['open'] else '▾'
        return f"Calib · {'LOADED' if is_loaded else 'NONE'} {chevron}"

    def _build_trigger() -> ui.button:
        btn = ui.button('', color=None, on_click=lambda: _toggle()).props(
            'dense unelevated no-caps size=xs aria-expanded="false"'
        ).classes('mono text-[9px] font-bold px-2 py-0.5 rounded-full tone-muted')
        return btn

    if trigger_slot is not None:
        with trigger_slot:
            trigger_btn = _build_trigger()
    else:
        trigger_btn = _build_trigger()

    with ui.card().classes('w-full') as drawer:
        with ui.row().classes('items-center gap-2 mb-1'):
            ui.icon('grid_on').classes('text-[14px]').style('color: var(--text-muted);')
            ui.label('Calibration Matrix').classes('sec-title')
            status_badge = ui.label('NONE').classes(
                'mono text-[9px] font-bold px-1.5 py-0.5 rounded-full tone-muted'
            )
        matrix_grid = ui.element('div').classes(
            'grid grid-cols-3 gap-1 mono text-[10px] text-center max-w-xs'
        )
        status_line = None
        if show_status_line:
            status_line = ui.label('').classes('text-[9px] mono mt-1 truncate').style(
                'color: var(--text-muted);'
            )

    drawer.set_visibility(False)

    def _sync_trigger(is_loaded: bool) -> None:
        trigger_btn.text = _trigger_text(is_loaded)
        tone = 'tone-accent' if is_loaded else 'tone-muted'
        trigger_btn.classes(replace=f'mono text-[9px] font-bold px-2 py-0.5 rounded-full {tone}')
        trigger_btn.props(f'aria-expanded="{"true" if view["open"] else "false"}"')

    def _toggle() -> None:
        view['open'] = not view['open']
        drawer.set_visibility(view['open'])
        refresh()

    def refresh() -> None:
        matrix = controller.calib_matrix
        _render_matrix(matrix_grid, matrix)
        is_loaded = bool(matrix)
        if view['loaded'] == is_loaded:
            return
        view['loaded'] = is_loaded
        _sync_trigger(is_loaded)
        if is_loaded:
            status_badge.text = 'LOADED'
            status_badge.classes(replace='mono text-[9px] font-bold px-1.5 py-0.5 rounded-full tone-accent')
            if status_line is not None:
                status_line.text = '✓ Matrix loaded from calibration_cfg.json'
                status_line.style('color: var(--ok);')
        else:
            status_badge.text = 'NONE'
            status_badge.classes(replace='mono text-[9px] font-bold px-1.5 py-0.5 rounded-full tone-muted')
            if status_line is not None:
                status_line.text = 'No calibration matrix available'
                status_line.style('color: var(--text-muted);')

    drawer._calib_refresh = refresh
    drawer._calib_toggle = _toggle
    drawer._calib_trigger = trigger_btn
    controller.load_calibration_matrix()
    refresh()
    return drawer


def _render_matrix(grid: ui.element, matrix: Any) -> None:
    # Cache check — skip rebuild if matrix hasn't changed
    prev = getattr(grid, '_last_matrix', _UNSET)
    if prev is not _UNSET and prev == matrix:
        return
    grid._last_matrix = [row[:] for row in matrix] if matrix else []
    grid.clear()
    if not matrix:
        with grid:
            for _ in range(9):
                ui.label('—').classes('cell rounded px-1 py-0.5 text-[10px]').style(
                    'color: var(--text-muted);'
                )
        return
    with grid:
        for row in matrix:
            for val in row:
                v = f'{val:.3f}' if isinstance(val, (int, float)) else str(val)
                ui.label(v).classes('cell rounded px-1 py-0.5 text-[10px]').style(
                    'color: var(--text);'
                )
