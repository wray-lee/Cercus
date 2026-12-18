"""Verdict table + summary — NiceGUI component."""
from typing import Any
from nicegui import ui

def verdict_table(state: Any) -> ui.element:
    """Create Run-scoped cross-session verdict stage bound to AppState."""
    # Per-client selection state so Dashboard and LAN Monitor tabs never collide
    view: dict = {
        'mode': 'live',          # 'live' | 'session' | 'all'
        'pinned_session': None,  # int | None
        'run_id': None,
    }
    _cache: dict = {}

    with ui.card().classes('w-full') as card:
        with ui.row().classes('w-full items-center gap-2 mb-1.5 flex-wrap'):
            ui.icon('checklist').classes('text-[14px]').style('color: var(--text-muted);')
            ui.label('Verdicts').classes('sec-title')
            summary_label = ui.label('').classes('text-[10px] mono').style('color: var(--text-muted);')
            tabs_row = ui.row().classes('items-center gap-1 ml-auto flex-wrap')

        columns = [
            {'name': 'trial', 'label': '#', 'field': 'trial', 'align': 'center', 'style': 'width: 48px; font-size: 10px'},
            {'name': 'condition', 'label': 'Cond', 'field': 'condition', 'align': 'center', 'style': 'font-size: 10px'},
            {'name': 'side', 'label': 'Side', 'field': 'side', 'align': 'center', 'style': 'font-size: 10px'},
            {'name': 'response', 'label': 'Response', 'field': 'response', 'align': 'center', 'style': 'font-size: 10px'},
            {'name': 'disp', 'label': 'Disp', 'field': 'disp', 'align': 'right', 'style': 'font-size: 10px'},
            {'name': 'angle', 'label': 'Angle', 'field': 'angle', 'align': 'right', 'style': 'font-size: 10px'},
        ]
        table = (
            ui.table(columns=columns, rows=[], row_key='row_key')
            .props('dense flat tabindex="0" no-data-label="No verdicts recorded yet"')
            .classes('w-full text-[10px] verdict-scroll')
        )

        # Color-coded response chips (token-backed)
        table.add_slot('body-cell-response', r'''
            <q-td :props="props">
                <q-badge
                    :style="'background: ' + ({'escape':'var(--verdict-escape)','startle':'var(--verdict-startle)','no_response':'var(--verdict-none)'}[props.value] || 'var(--verdict-none)') + '; color: var(--bg); font-size: 9px; font-weight: 700;'"
                    :label="props.value"
                />
            </q-td>
        ''')

    def _current_live_session() -> Any:
        sessions = state.verdict_sessions
        return (
            state.active_session
            if state.active_session is not None
            else (sessions[-1] if sessions else None)
        )

    def _select_session(target: Any) -> None:
        if target == 'all':
            view['mode'] = 'all'
            view['pinned_session'] = None
        elif target == _current_live_session():
            view['mode'] = 'live'
            view['pinned_session'] = None
        else:
            view['mode'] = 'session'
            view['pinned_session'] = target
        refresh()

    def refresh() -> None:
        if state.run_id != view['run_id']:
            view['run_id'] = state.run_id
            view['mode'] = 'live'
            view['pinned_session'] = None

        sessions = state.verdict_sessions
        live_sess = _current_live_session()

        if view['mode'] == 'all' and len(sessions) >= 2:
            selected: Any = 'all'
        elif view['mode'] == 'session' and view['pinned_session'] in sessions:
            selected = view['pinned_session']
        else:
            view['mode'] = 'live'
            view['pinned_session'] = None
            selected = live_sess

        is_running = state.worker_status == 'running'
        dirty_key = (
            state.run_id,
            state.verdict_version,
            state.active_session,
            is_running,
            view['mode'],
            view['pinned_session'],
        )
        if _cache.get('key') == dirty_key:
            return
        _cache['key'] = dirty_key

        # Rebuild session selector chips
        tabs_row.clear()
        if sessions:
            with tabs_row:
                for s in sessions:
                    cnt = len(state.get_verdicts(s))
                    s_live = is_running and s == state.active_session
                    if s_live:
                        lbl = f'S{s} · LIVE ({cnt})' if cnt > 0 else f'S{s} · LIVE'
                    else:
                        lbl = f'S{s} ({cnt})'
                    tone = 'tone-accent' if selected == s else 'tone-muted'
                    (
                        ui.button(lbl, color=None, on_click=lambda _e, target=s: _select_session(target))
                        .props('dense unelevated no-caps size=xs')
                        .classes(f'mono text-[9px] font-bold px-2 py-0.5 rounded-full {tone}')
                    )
                if len(sessions) >= 2:
                    total_cnt = len(state.get_verdicts('all'))
                    tone = 'tone-accent' if selected == 'all' else 'tone-muted'
                    (
                        ui.button(f'All ({total_cnt})', color=None, on_click=lambda _e: _select_session('all'))
                        .props('dense unelevated no-caps size=xs')
                        .classes(f'mono text-[9px] font-bold px-2 py-0.5 rounded-full {tone}')
                    )

        items = state.get_verdicts(selected) if selected is not None else []
        rows = []
        total_items = len(items)
        for rev_i, v in enumerate(reversed(items)):
            seq = total_items - rev_i
            sess = v.get('session_num', 1)
            t_idx = v.get('trial_idx', '—')
            try:
                disp = round(float(v.get('cum_disp') or 0), 2)
            except (ValueError, TypeError):
                disp = 0.0
            try:
                angle = round(float(v.get('cum_dz') or 0), 2)
            except (ValueError, TypeError):
                angle = 0.0
            rows.append({
                'row_key': f'{sess}-{t_idx}-{seq}',
                'trial': f'S{sess}·{t_idx}' if selected == 'all' else t_idx,
                'condition': v.get('condition') or '—',
                'side': v.get('side', '—'),
                'response': v.get('response', '—'),
                'disp': disp,
                'angle': angle,
            })
        table.rows = rows
        table.update()

        c = state.get_verdict_counts(selected) if selected is not None else {}
        parts = []
        if c.get('escape'):
            parts.append(f"{c['escape']} escape")
        if c.get('startle'):
            parts.append(f"{c['startle']} startle")
        if c.get('no_response'):
            parts.append(f"{c['no_response']} no_resp")
        summary_label.text = ' · '.join(parts)

    card._verdict_refresh = refresh
    card._verdict_table = table
    card._verdict_view = view
    refresh()
    return card
