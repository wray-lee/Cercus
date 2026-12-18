"""Custom titlebar for frameless window."""
from typing import Any, Callable, Optional
from nicegui import app, ui


def titlebar(
    on_toggle_sidebar: Optional[Callable[[], Any]] = None,
) -> Optional[ui.button]:
    """Build draggable titlebar with window controls and optional sidebar toggle."""
    toggle_btn: Optional[ui.button] = None
    with ui.row().classes('w-full items-center px-4 gap-2 drag-handle').style(
        'height: 28px; '
        'background: var(--surface); '
        'border-bottom: 1px solid var(--border); '
        'flex-shrink: 0;'
    ):
        if on_toggle_sidebar is not None:
            toggle_btn = _ctrl_btn('menu_open', on_toggle_sidebar)
            toggle_btn.props('aria-label="Toggle sidebar" aria-expanded="true"').tooltip('Toggle sidebar')
        ui.label('Cercus').classes('text-[13px] font-bold').style('color: var(--accent);')
        ui.label('·').style('color: var(--border);')
        ui.label('Experiment Dashboard').classes('text-[11px]').style('color: var(--text-muted);')

        ui.element('div').classes('flex-grow')  # spacer

        with ui.row().classes('gap-0.5 items-center'):
            _ctrl_btn('remove', _minimize)
            _ctrl_btn('crop_square', _maximize)
            _ctrl_btn('close', _close, hover_bg='rgba(199, 84, 73, 0.25)')
    return toggle_btn


def _ctrl_btn(icon: str, handler: Callable[[], Any], hover_bg: str = 'rgba(255,255,255,0.06)') -> ui.button:
    """Window control button — minimal, 24×24."""
    btn = ui.button(icon=icon, on_click=handler).props('flat dense round size=xs')
    btn.style(
        f'width: 24px; height: 24px; color: var(--text-muted); '
        f'--q-btn-hover-bg: {hover_bg};'
    )
    return btn


def _minimize() -> None:
    if app.native.main_window:
        app.native.main_window.minimize()


def _maximize() -> None:
    if app.native.main_window:
        app.native.main_window.toggle_fullscreen()


def _close() -> None:
    if app.native.main_window:
        app.native.main_window.destroy()
