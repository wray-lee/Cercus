"""Shared UI helpers used by both dashboard and monitor pages."""
from typing import Any


def fmt_val(v: Any) -> str:
    """Format a telemetry value for display."""
    if v is None:
        return '—'
    try:
        return f'{float(v):.2f}'
    except (ValueError, TypeError):
        return str(v)


# Phase dot / pill CSS token references (for inline style= usage)
COLOR_HEX = {
    'cyan': 'var(--accent)', 'lime': 'var(--ok)', 'green': 'var(--ok)',
    'orange': 'var(--warn)', 'red': 'var(--err)', 'gray': 'var(--text-muted)',
    'white': 'var(--text)', 'yellow': 'var(--warn)',
}

# Worker badge states
WORKER_COLORS = {
    'running':      ('tone-ok', 'RUNNING'),
    'worker_done':  ('tone-accent', 'DONE'),
    'worker_abort': ('tone-err', 'ABORTED'),
    'worker_error': ('tone-err', 'ERROR'),
    'idle':         ('tone-muted', 'IDLE'),
}


def update_worker_badge(badge: Any, status: str, error: str) -> None:
    cls, label = WORKER_COLORS.get(status, WORKER_COLORS['idle'])
    text = label + (f' · {error}' if error else '')
    badge.text = text
    badge.classes(replace=f'mono text-[9px] font-bold px-2 py-0.5 rounded-full {cls}')


# Terminal status → (display text, CSS color var)
_TERMINAL_TEXT = {
    'worker_done':  ('Experiment completed', 'var(--ok)'),
    'worker_abort': ('ABORTED', 'var(--err)'),
}


def update_status_label(label: Any, state: Any, controller: Any) -> None:
    """Set status label text + color from shared state. Used by both pages."""
    # Use controller.terminal_status directly — state.worker_died is transient (16ms)
    if controller.terminal_status:
        status = controller.terminal_status
        if status == 'worker_error':
            err = controller.terminal_error or ''
            text = f'ERROR: {err}' if err else 'ERROR'
            color = 'var(--err)'
        else:
            text, color = _TERMINAL_TEXT.get(
                status, ('Worker disconnected', 'var(--err)')
            )
    else:
        text = state.status_text
        color = 'var(--warn)' if state.is_aborting else 'var(--text-muted)'
    label.text = text
    label.style(f'color: {color};')
