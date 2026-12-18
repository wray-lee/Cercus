"""Tests for theme design tokens.

Seam: theme._THEME_CSS token definitions + component token references.

Guards the START/STOP button color contract: colors live in theme.py as
CSS custom properties (per theme.py's no-hardcoded-hex rule), and the
components must apply them with !important — without it Quasar's
.bg-primary rule wins and both buttons render default blue.
"""
import asyncio
import inspect
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.ui.components import common, twin_preview, verdict_table
from src.ui.pages import dashboard
from src.ui.theme import _THEME_CSS

_HEX_COLOR_RE = re.compile(r'#[0-9A-Fa-f]{3,8}\b')


def test_action_button_tokens_defined() -> None:
    """theme.py defines the saturated START/STOP action colors."""
    assert '--btn-start:' in _THEME_CSS
    assert '--btn-stop:' in _THEME_CSS


def test_semantic_tokens_and_a11y_rules_defined() -> None:
    """theme.py centralizes verdict/trajectory tokens, focus-visible, and reduced motion."""
    for token in (
        '--verdict-escape:',
        '--verdict-startle:',
        '--verdict-none:',
        '--traj-stroke:',
    ):
        assert token in _THEME_CSS, f'missing token {token} in theme.py'
    assert ':focus-visible' in _THEME_CSS
    assert 'prefers-reduced-motion: reduce' in _THEME_CSS


def test_shared_status_helpers_and_verdict_avoid_hardcoded_hex() -> None:
    """Colors in status helpers, verdict badges, and trajectory JS come from tokens."""
    for mod in (common, verdict_table):
        src = inspect.getsource(mod)
        assert not _HEX_COLOR_RE.findall(src), (
            f'{mod.__name__} contains hardcoded hex colors: {_HEX_COLOR_RE.findall(src)}'
        )
    traj_js = (Path(__file__).resolve().parent.parent / 'src/ui/components/trajectory.js').read_text(encoding='utf-8')
    assert not _HEX_COLOR_RE.findall(traj_js), (
        f'trajectory.js contains hardcoded hex colors: {_HEX_COLOR_RE.findall(traj_js)}'
    )
    assert '--traj-stroke' in traj_js


def test_status_strip_avoids_hardcoded_hex() -> None:
    """status_strip falls back to theme token rather than hardcoded hex."""
    from src.ui.components import status_strip
    src = inspect.getsource(status_strip)
    assert not _HEX_COLOR_RE.findall(src), (
        f'status_strip contains hardcoded hex colors: {_HEX_COLOR_RE.findall(src)}'
    )


def test_twin_preview_dirty_check_and_resize_observer() -> None:
    """update_twin draws on mount, skips unchanged payloads, and JS observes resizes."""
    container = SimpleNamespace(_twin_canvas_id='twin-test-1')
    mock_js = AsyncMock()
    with patch.object(twin_preview.ui, 'run_javascript', mock_js):
        asyncio.run(twin_preview.update_twin(container, None))
        assert mock_js.call_count == 1
        asyncio.run(twin_preview.update_twin(container, None))
        assert mock_js.call_count == 1
        payload = {'side': 'left', 'radius_ratio': 0.2}
        asyncio.run(twin_preview.update_twin(container, payload))
        assert mock_js.call_count == 2
        # Same payload value again (new dict instance) -> skipped
        asyncio.run(twin_preview.update_twin(container, {'side': 'left', 'radius_ratio': 0.2}))
        assert mock_js.call_count == 2

    twin_js = (Path(__file__).resolve().parent.parent / 'src/ui/components/twin_preview.js').read_text(encoding='utf-8')
    assert 'ResizeObserver' in twin_js


def test_compute_session_progress_cases() -> None:
    """Session progress ring accounts for resumed runs, Manual mode, and pre-session."""
    from src.ui.components.status_strip import compute_session_progress

    assert compute_session_progress('—', {}) == ('session —', 0.0)
    assert compute_session_progress(0, {'Session Number': 1, 'Total Sessions': 4}) == ('session —', 0.0)
    assert compute_session_progress(None, {'Session Number': 1, 'Total Sessions': 4}) == ('session —', 0.0)
    assert compute_session_progress(True, {'Session Number': 1, 'Total Sessions': 4}) == ('session —', 0.0)

    # Normal run starting at S1
    cfg_full = {'Session Number': 1, 'Total Sessions': 4}
    assert compute_session_progress(1, cfg_full) == ('S1 / 4', 0.25)
    assert compute_session_progress(4, cfg_full) == ('S4 / 4', 1.0)

    # Resumed run: Start=3, Total=2 -> S3 is step 1/2 (50%), S4 is step 2/2 (100%)
    cfg_resume = {'Session Number': 3, 'Total Sessions': 2}
    assert compute_session_progress(3, cfg_resume) == ('S3 (1/2)', 0.5)
    assert compute_session_progress(4, cfg_resume) == ('S4 (2/2)', 1.0)
    # Out-of-range session clamps cleanly to [0.0, 1.0]
    assert compute_session_progress(6, cfg_resume) == ('S6 (4/2)', 1.0)
    assert compute_session_progress(1, cfg_resume) == ('S1 (1/2)', 0.5)

    # Manual mode (unbounded) and missing/zero totals
    assert compute_session_progress(2, {'Session Number': 1, 'Total Sessions': -1}) == ('S2', 0.0)
    assert compute_session_progress(2, {'Session Number': 1, 'Total Sessions': 0}) == ('S2', 0.0)
    assert compute_session_progress(2, {}) == ('S2', 0.0)


def test_config_panel_set_locked_and_rebuild_preserves_lock() -> None:
    """config_panel exposes set_locked and keeps newly rebuilt widgets locked."""
    from nicegui import ui
    from src.ui.components.config_panel import config_panel

    with ui.column():
        card, get_form_values, set_locked = config_panel()

    def _iter_controls(root):
        stack = [root]
        while stack:
            el = stack.pop()
            if isinstance(el, (ui.input, ui.select, ui.number, ui.switch, ui.checkbox, ui.button)):
                yield el
            stack.extend(el.default_slot.children if hasattr(el, 'default_slot') else [])

    controls = list(_iter_controls(card))
    assert len(controls) >= 10
    assert all(not c.props.get('disable') for c in controls)

    set_locked(True)
    locked_controls = list(_iter_controls(card))
    assert all(c.props.get('disable') for c in locked_controls), [
        (type(c).__name__, c.props.get('label'), c.props.get('disable'))
        for c in locked_controls
        if not c.props.get('disable')
    ]

    # Switch paradigm while locked: rebuilt dynamic controls must remain locked.
    paradigm_sel = next(c for c in locked_controls if isinstance(c, ui.select) and c.props.get('label') == 'Paradigm')
    options = list(paradigm_sel.options) if isinstance(paradigm_sel.options, (list, tuple)) else list(paradigm_sel.options.keys())
    if len(options) >= 2:
        paradigm_sel.set_value(options[1])
        rebuilt_controls = list(_iter_controls(card))
        assert all(c.props.get('disable') for c in rebuilt_controls), [
            (type(c).__name__, c.props.get('label'), c.props.get('disable'))
            for c in rebuilt_controls
            if not c.props.get('disable')
        ]

    set_locked(False)
    unlocked_controls = list(_iter_controls(card))
    assert all(not c.props.get('disable') for c in unlocked_controls)
    assert isinstance(get_form_values(), dict)


def test_titlebar_supports_sidebar_toggle() -> None:
    """titlebar renders an accessible toggle button when given on_toggle_sidebar."""
    from nicegui import ui
    from src.ui.components.titlebar import titlebar

    calls = []
    with ui.column() as root:
        btn = titlebar(on_toggle_sidebar=lambda: calls.append(1))
    assert btn is not None
    assert btn.props.get('aria-label')
    listener = list(btn._event_listeners.values())[0]
    listener.handler(None)
    assert calls == [1]
    assert root is not None


def test_tone_contrast_meets_wcag_aa() -> None:
    """Badge/pill token pairs meet WCAG AA 4.5:1 for small text."""
    tokens = dict(re.findall(r'(--[\w-]+):\s*(#[0-9A-Fa-f]{6})', _THEME_CSS))

    def _lum(hex_c: str) -> float:
        rgb = [int(hex_c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    def _ratio(fg: str, bg: str) -> float:
        a, b = sorted((_lum(fg), _lum(bg)), reverse=True)
        return (a + 0.05) / (b + 0.05)

    bg = tokens['--bg']
    pairs = [
        (tokens['--text'], tokens['--border']),   # .tone-muted
        (bg, tokens['--err']),                    # .tone-err
        (bg, tokens['--verdict-none']),
        (bg, tokens['--verdict-escape']),
        (bg, tokens['--verdict-startle']),
    ]
    for fg, b in pairs:
        assert _ratio(fg, b) >= 4.5, f'contrast {_ratio(fg, b):.2f}:1 below AA for {fg} on {b}'


def test_twin_preview_retries_failed_js_push() -> None:
    """A transient JS timeout must not poison the payload cache."""
    container = SimpleNamespace(_twin_canvas_id='twin-test-2')
    mock_js = AsyncMock(side_effect=[TimeoutError('slow'), None, None])
    with patch.object(twin_preview.ui, 'run_javascript', mock_js):
        try:
            asyncio.run(twin_preview.update_twin(container, {'side': 'left'}))
        except TimeoutError:
            pass
        assert mock_js.call_count == 1
        asyncio.run(twin_preview.update_twin(container, {'side': 'left'}))
        assert mock_js.call_count == 2
        asyncio.run(twin_preview.update_twin(container, {'side': 'left'}))
        assert mock_js.call_count == 2


def test_twin_preview_wind_flag_holds_short_pulses() -> None:
    """stim_state=1 shows the WIND flag; it stays up >= hold window so a 100 ms pulse is visible."""
    toggles = []
    container = SimpleNamespace(
        _twin_canvas_id='twin-test-3',
        classes=lambda add=None, remove=None: toggles.append(add or f'-{remove}'),
    )
    with patch.object(twin_preview.ui, 'run_javascript', AsyncMock()), \
         patch.object(twin_preview.time, 'monotonic') as clock:
        clock.return_value = 10.0
        asyncio.run(twin_preview.update_twin(container, None, stim_state=0))
        assert toggles == []
        asyncio.run(twin_preview.update_twin(container, None, stim_state=1))
        assert toggles == ['wind-on']
        clock.return_value = 10.1  # valve already closed, still inside hold window
        asyncio.run(twin_preview.update_twin(container, None, stim_state=0))
        assert toggles == ['wind-on']
        clock.return_value = 10.0 + twin_preview.WIND_HOLD_S + 0.01
        asyncio.run(twin_preview.update_twin(container, None, stim_state=0))
        assert toggles == ['wind-on', '-wind-on']


def test_twin_preview_js_redraws_on_payload_change() -> None:
    """Changing radius_ratio/side must actually redraw the canvas, not hit a stale cache."""
    node = shutil.which('node')
    if not node:
        return  # JS runtime not installed; covered by Playwright verification
    js_path = Path(__file__).resolve().parent.parent / 'src/ui/components/twin_preview.js'
    harness = r'''
const fs = require('fs'), vm = require('vm');
const code = fs.readFileSync(process.argv[1], 'utf8');
let draws = 0;
const ctx = {
  setTransform(){}, clearRect(){ draws++; }, fillRect(){},
  beginPath(){}, ellipse(){}, stroke(){}, moveTo(){}, lineTo(){}, setLineDash(){}, fill(){},
};
const cv = { id: 'twin-1', clientWidth: 400, width: 0, height: 0, getContext: () => ctx };
const sandbox = {
  window: { devicePixelRatio: 1 },
  document: { getElementById: id => (id === 'twin-1' ? cv : null) },
  ResizeObserver: class { observe(){} },
};
vm.createContext(sandbox);
vm.runInContext(code, sandbox);
const c = sandbox.window.cercusTwin;
c({ canvasId: 'twin-1', twin: { side: 'left', radius_ratio: 0.2 } });
const afterFirst = draws;
c({ canvasId: 'twin-1', twin: { side: 'left', radius_ratio: 0.9 } });
const afterChanged = draws;
c({ canvasId: 'twin-1', twin: { side: 'left', radius_ratio: 0.9 } });
const afterSame = draws;
console.log(JSON.stringify({ afterFirst, afterChanged, afterSame }));
'''
    out = subprocess.run(
        [node, '-e', harness, str(js_path)], capture_output=True, text=True, check=True
    )
    res = json.loads(out.stdout)
    assert res == {'afterFirst': 1, 'afterChanged': 2, 'afterSame': 2}


def _walk(el):
    yield el
    for ch in (el.default_slot.children if hasattr(el, 'default_slot') else []):
        yield from _walk(ch)


def test_verdict_table_tab_pinning_survives_live_session_advance() -> None:
    """Clicking S1 after active_session moves to 2 pins S1 instead of following live."""
    from nicegui import ui
    from src.ui.state import AppState

    st = AppState()
    st.apply({'telemetry': {'phase': 'Trial 1', 'session_num': 1, 'trial_idx': 1, 'total_trials': 5}})
    st.apply({'verdicts': [{'trial_idx': 1, 'side': 'L', 'response': 'escape', 'cum_disp': 1.0, 'cum_dz': 2.0, 'condition': 'V120'}],
              'telemetry': {'phase': 'Trial 2', 'session_num': 1, 'trial_idx': 2, 'total_trials': 5}})
    with ui.column():
        card = verdict_table.verdict_table(st)

    # Advance active session before refresh runs; S1 chip still holds render-time state.
    st.apply({'telemetry': {'phase': 'Trial 1', 'session_num': 2, 'trial_idx': 1, 'total_trials': 5}})
    s1 = next(b for b in _walk(card) if isinstance(b, ui.button) and b.text.startswith('S1'))
    list(s1._event_listeners.values())[0].handler(None)

    assert card._verdict_view['mode'] == 'session'
    assert card._verdict_view['pinned_session'] == 1
    assert card._verdict_table.rows[0]['trial'] == 1

    # New Run resets selection back to live.
    st.reset()
    card._verdict_refresh()
    assert card._verdict_view['mode'] == 'live'
    assert card._verdict_view['pinned_session'] is None


def test_calibration_drawer_toggle_and_empty_matrix_cache() -> None:
    """Drawer starts collapsed, toggles to LOADED/matrix, and caches empty matrix."""
    from nicegui import ui
    from src.ui.components.calibration import calibration_drawer

    class _Ctrl:
        def __init__(self) -> None:
            self.calib_matrix = None

        def load_calibration_matrix(self) -> None:
            pass

    ctrl = _Ctrl()
    with ui.column():
        drawer = calibration_drawer(ctrl, show_status_line=True)
    assert drawer.visible is False
    assert 'NONE' in drawer._calib_trigger.text

    ctrl.calib_matrix = [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [7.0, 8.0, 9.0]]
    drawer._calib_toggle()
    assert drawer.visible is True
    assert 'LOADED' in drawer._calib_trigger.text
    texts = [e.text for e in _walk(drawer) if isinstance(e, ui.label)]
    assert 'LOADED' in texts and '1.000' in texts

    ctrl.calib_matrix = []
    drawer._calib_refresh()
    grid = next(e for e in _walk(drawer) if isinstance(e, ui.element) and hasattr(e, '_last_matrix'))
    first_children = list(grid.default_slot.children)
    drawer._calib_refresh()
    assert grid._last_matrix == []
    assert list(grid.default_slot.children) == first_children


def test_hw_status_panel_renders_existing_metrics_on_mount() -> None:
    """hw_status_panel paints current state.hardware_metrics immediately."""
    from nicegui import ui
    from src.ui.components.hw_status import hw_status_panel

    st = SimpleNamespace(hardware_metrics={'dx': 1.25, 'dy': 2.5, 'dz': 3.75, 'fps': 30})
    with ui.column():
        card = hw_status_panel(st)
    texts = [e.text for e in _walk(card) if isinstance(e, ui.label)]
    assert '1.25' in texts and '2.50' in texts and '3.75' in texts and '30' in texts


def test_dashboard_start_error_clears_stale_terminal_status() -> None:
    """_start failure must clear prior terminal_status so the status strip shows the error."""
    from src.ui.controller import ExperimentController
    from src.ui.state import AppState

    class _Btn:
        def enable(self) -> None:
            pass

        def disable(self) -> None:
            pass

    class _Ctrl:
        worker_alive = False
        calib_matrix = None

        def __init__(self) -> None:
            self.terminal_status = 'worker_done'
            self.terminal_error = ''

    ctrl = _Ctrl()
    st = AppState()
    locked = []
    with patch.object(ExperimentController, 'build_config', staticmethod(lambda form: (_ for _ in ()).throw(ValueError('bad form')))):
        dashboard._start(
            ctrl,
            lambda: {'Subject ID': 'T1'},
            st,
            _Btn(),
            _Btn(),
            {'started': False},
            lambda flag: locked.append(flag),
        )
    assert ctrl.terminal_status is None
    assert ctrl.terminal_error == ''
    assert 'bad form' in st.status_text
    assert st.worker_status == 'worker_error'
    assert locked == [False]



def test_workspace_responsive_grid_and_containment_rules() -> None:
    """Dashboard and Monitor share the named @container workspace grid and containment."""
    from src.ui.pages import monitor

    assert '.workspace-container' in _THEME_CSS
    assert 'inline-size' in _THEME_CSS
    assert '@container workspace (inline-size >= 760px)' in _THEME_CSS
    assert 'grid-template-areas' in _THEME_CSS
    assert 'contain: layout style' in _THEME_CSS

    for page_fn in (dashboard.build_dashboard, monitor.build_monitor):
        src = inspect.getsource(page_fn)
        for cls in (
            'workspace-container',
            'workspace-grid',
            'workspace-stim',
            'workspace-traj',
            'workspace-hw',
            'telemetry-card',
        ):
            assert cls in src, f'{page_fn.__name__} missing layout class {cls}'

    mon_src = inspect.getsource(monitor.build_monitor)
    assert '100dvh' in mon_src
    assert 'ui.expansion' in mon_src


def test_monitor_is_strictly_read_only() -> None:
    """/monitor must contain no experiment control buttons or mutation endpoints."""
    from src.ui.pages import monitor

    mon_src = inspect.getsource(monitor)
    for forbidden in (
        'start_experiment',
        'stop_experiment',
        'save_calibration_matrix',
        'config_panel',
        'set_locked',
        'ui.button',
        "'START'",
        "'STOP'",
    ):
        assert forbidden not in mon_src, f'monitor.py violates read-only boundary: {forbidden}'


def test_action_buttons_reference_tokens_with_important() -> None:
    """dashboard.py references the tokens and forces them over Quasar."""
    source = inspect.getsource(dashboard.build_dashboard)
    assert 'var(--btn-start) !important' in source, (
        'START button must apply var(--btn-start) with !important; '
        'plain background/var() loses to Quasar .bg-primary'
    )
    assert 'var(--btn-stop) !important' in source, (
        'STOP button must apply var(--btn-stop) with !important'
    )
    assert '#22A55B' not in source and '#E03C31' not in source, (
        'button colors must come from theme.py tokens, not hardcoded hex'
    )
