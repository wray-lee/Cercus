"""Twin stimulus preview — NiceGUI component wrapping HTML5 Canvas."""
import json
import time
from pathlib import Path
from typing import Any
from nicegui import ui

# ponytail: read per page build, so a JS edit goes live on browser F5 without restarting
# the server (and the running worker). Cost: one small file read per page load.
_JS_PATH = Path(__file__).parent / 'twin_preview.js'


def twin_preview_canvas() -> ui.element:
    """Create a twin preview canvas element.

    The canvas uses CSS aspect-ratio:8/3 matching the v1.0.0 virtual
    coordinate system (400x150).  The JS renderer derives pixel height
    from clientWidth (sizeCanvas pattern from v1.0.0), so it works
    correctly regardless of the CSS height.
    """
    # Inject JS per-page (not global) — each NiceGUI page context needs its own script
    ui.add_body_html(f"<script>{_JS_PATH.read_text(encoding='utf-8')}</script>")

    container = ui.element('div').classes('w-full twin-wrap').style(
        'background: var(--canvas-bg); border-radius: 6px; overflow: hidden; '
        'aspect-ratio: 8/3; min-height: 60px;'
    )
    canvas_id = f'twin-{id(container)}'
    with container:
        ui.html(
            f'<canvas id="{canvas_id}" '
            f'style="width:100%;aspect-ratio:8/3;display:block;"></canvas>'
        )
        ui.html('<div class="wind-flag" aria-hidden="true"><span>WIND</span></div>')
    container._twin_canvas_id = canvas_id
    return container


_UNSET = object()

# A valve pulse is 100-400 ms; hold the flag so even the shortest one is noticeable.
WIND_HOLD_S = 0.6


def _update_wind_flag(container: Any, stim_state: Any) -> None:
    """Show the WIND flag while the valve is open (stim_state from Arduino), plus a hold window."""
    now = time.monotonic()
    try:
        if float(stim_state or 0) > 0.5:
            container._wind_until = now + WIND_HOLD_S
    except (TypeError, ValueError):
        pass
    on = now < getattr(container, '_wind_until', 0.0)
    if on != getattr(container, '_wind_on', False):
        container._wind_on = on
        if on:
            container.classes(add='wind-on')
        else:
            container.classes(remove='wind-on')


async def update_twin(container: Any, twin_data: Any, stim_state: Any = None) -> None:
    """Push new twin data to the canvas, skipping unchanged payloads."""
    _update_wind_flag(container, stim_state)
    payload = json.dumps({'canvasId': container._twin_canvas_id, 'twin': twin_data}, sort_keys=True)
    if getattr(container, '_last_twin_payload', _UNSET) == payload:
        return
    await ui.run_javascript(f'window.cercusTwin && window.cercusTwin({payload})')
    container._last_twin_payload = payload
