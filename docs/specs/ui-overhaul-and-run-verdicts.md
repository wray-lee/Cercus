# Spec: Dashboard & Monitor UI Overhaul and Cross-Session Run Verdicts

## Problem Statement

Researchers operating Cercus on the native Dashboard and observing runs remotely on the LAN Monitor face several recurring usability and reliability problems during multi-session behavioral experiments:

1. **Verdict history is wiped on session transitions**: Moving from Session 1 to Session 2 clears the entire verdict list and summary counters. During a 4-session LV Grid or 3-session Opening-Edge Probe run, the operator cannot check how the cricket performed in earlier sessions without manually inspecting CSV files on disk.
2. **Verdict table requires constant manual scrolling and fights user input**: The verdict area is capped at a tiny height (only 3–4 rows visible), appends new trials at the bottom, and unconditionally pushes a full table update every 0.5 seconds even when nothing has changed. Operators must repeatedly scroll down to see the latest trial, and scrolling up to inspect an earlier trial gets disrupted.
3. **Verdict rows lack experimental condition context**: In multi-condition paradigms (LV Grid, Opening-Edge Probe), each row only displays trial number, side, response, displacement, and angle, making it hard to tell at a glance which condition (`V120`, `L120_308`, `W120_PROBE`, etc.) just completed.
4. **Unbalanced, fragile layout across screen sizes**:
   - The wide 8:3 Stimulus preview and the square 1:1 Trajectory canvas are stretched side-by-side in equal-height flex cards, leaving a large empty void beneath the Stimulus canvas.
   - The bottom row packs three mismatched cards (high-frequency Hardware metrics, a growing Verdict table, and a static 3×3 Calibration matrix) into one flex row, breaking into an awkward 2+1 wrap on narrower windows and mobile browsers.
   - On the Dashboard, the `START` and `STOP` buttons live at the bottom of the scrolling configuration column and scroll out of view when a paradigm exposes many parameters.
   - On the Monitor, mobile viewers have to scroll past cramped or poorly stacked blocks to reach live verdicts and status.
5. **Visual inconsistency and hidden runtime bugs**:
   - Hardcoded hex colors in verdict badges, status pills, and the trajectory canvas diverge from the `Warm Instrument` design tokens.
   - The session progress ring divides `session_num` by `Total Sessions`, reporting 100% completion immediately on resumed runs (e.g., `Session Start = 3`, `Total Sessions = 2`).
   - The twin stimulus preview fires JavaScript updates at 20 Hz even while idle and stretches on container resize because it lacks a resize observer.
   - Configuration inputs remain editable while a worker is actively running, allowing misleading edits that have no effect on the active run.

## Solution

Reorganize both the native Dashboard (`/dashboard`) and the read-only LAN Monitor (`/monitor`) around a disciplined **Warm Instrument** visual system, a cold-vs-hot information hierarchy, and a **Run**-scoped in-memory verdict archive:

- **Run-scoped cross-session verdicts**: Introduce the concept of a **Run** (a single START-to-next-START execution spanning 1..N sessions) in `AppState`. Retain all verdicts and response summaries grouped by session in memory for the duration of the Run, clearing only on the next START (never reading CSV files from disk).
- **Zero-scroll, newest-first Verdict stage**: Promote Verdicts to a dedicated full-width section with an 8–12 row viewport, newest completed trial pinned at the top, sticky column headers, a `Cond` column populated by the worker's `trial_verdict` payload, per-client session selector chips (`S1`, `S2`, `S3 · LIVE`, `All`), and dirty-checked updates so scrolling older entries is never interrupted.
- **Cold-vs-hot responsive layout**:
  - Pin Dashboard `START` / `STOP` controls to a sticky footer in the left configuration column, lock form inputs while a run is active, and add a sidebar collapse toggle to give the monitoring workspace full width during acquisition.
  - Collapse the static 3×3 Calibration matrix into a compact status pill/drawer (`Calib · LOADED ▾`) in the status strip instead of a permanent one-third-width card.
  - Pair the 8:3 Stimulus preview vertically above the Hardware odometers beside the 1:1 Trajectory card using CSS Grid and `@container` queries, eliminating blank voids on wide screens and awkward 2+1 wraps on narrow/mobile viewports.
  - On `/monitor`, preserve strict read-only isolation, use dynamic viewport height (`dvh`), and present Configuration as a collapsible section below live telemetry and verdicts.
- **Bug & token cleanup**: Unify all component and canvas colors under `theme` design tokens, respect `prefers-reduced-motion`, fix resume-aware session progress ring math, dirty-check twin preview pushes, and attach a resize observer to the twin preview canvas.

## User Stories

1. As an experimenter running a multi-session paradigm, I want verdicts from earlier sessions in the current Run to remain viewable after advancing to later sessions, so that I can track how the animal's responsiveness evolves across S1, S2, S3, and S4 without leaving the Dashboard.
2. As an experimenter, I want compact session selector tabs (e.g., `S1 (20)`, `S2 (12)`, `S3 · LIVE`) at the top of the Verdicts panel, so that I can jump to any completed session in the current Run with one click.
3. As an experimenter, I want the Verdicts panel to default to following the active live session automatically as sessions progress, so that I do not have to switch tabs manually during normal acquisition.
4. As an experimenter inspecting an earlier session (e.g., `S1`) while `S3` is running, I want my selected tab to stay pinned to `S1` until I switch back, so that incoming trials in `S3` do not yank me away from what I am reading.
5. As an experimenter, I want an `All` view in the Verdicts panel once a Run has multiple sessions, so that I can see the Run-wide verdict stream and cumulative response counts in one place.
6. As an experimenter, I want the response summary (`escape · startle · no_resp`) to reflect whichever session tab (or `All`) I currently have selected, so that summary numbers always match the table rows below them.
7. As an experimenter starting a new Run by clicking `START`, I want the previous Run's in-memory verdicts cleared and my view reset to live-follow mode, so that data from a previous animal never mixes with the new animal.
8. As an experimenter, I want the most recently completed trial to appear at the top row of the Verdicts table, so that I immediately see the latest outcome without ever scrolling down.
9. As an experimenter, I want the Verdicts table to display roughly 8 to 12 rows at once with sticky column headers, so that I can read recent trial patterns at a glance while keeping column names visible during deeper scrolling.
10. As an experimenter scrolling through older verdicts, I want the table to only re-render when new verdict data or my tab selection actually changes, so that background UI ticks never disrupt my scroll position.
11. As an experimenter running multi-condition paradigms (such as LV Grid or Opening-Edge Probe), I want each verdict row to show a `Cond` column (falling back to `—` for generic paradigms without named conditions), so that I can immediately connect a cricket's reaction to the stimulus condition.
12. As an experimenter, I want Adaptation, Wait, and Initial Baseline telemetry frames (before session 1 begins) to never create a bogus `S0` session tab, so that session tabs strictly represent real experimental sessions.
13. As an experimenter, I want a clear empty state message in the Verdicts table before the first trial completes, so that an empty table communicates status rather than looking broken.
14. As an experimenter on the Dashboard, I want `START` and `STOP` buttons pinned permanently to the bottom of the left configuration column, so that emergency stops and run starts are always reachable without scrolling past long paradigm parameter lists.
15. As an experimenter watching a running experiment, I want a one-click toggle to collapse the left configuration sidebar, so that the live Stimulus, Trajectory, Hardware, and Verdicts panels can use the full window width.
16. As an experimenter, I want all configuration inputs (fixed fields, `New` subject button, paradigm/pattern selectors, and dynamic paradigm parameters) locked to read-only/disabled while the worker is running and unlocked automatically when it stops, so that I cannot accidentally make edits that silently fail to take effect.
17. As an experimenter who refreshes the Dashboard while a worker is already alive, I want the configuration inputs to remain locked and `START`/`STOP` button states to stay synchronized with the live worker, so that UI state always reflects actual worker state.
18. As an experimenter, I want the Stimulus preview (8:3) stacked neatly above the Hardware odometers next to the square Trajectory canvas (1:1) on wide screens, so that the two columns balance vertically with no awkward empty gap beneath the Stimulus panel.
19. As an experimenter resizing the native Dashboard window to a narrower width, I want panels to reflow cleanly via container queries instead of breaking into unbalanced 2+1 rows or overflowing horizontally, so that every panel stays readable at any reasonable window size.
20. As an experimenter, I want the static 3×3 Calibration matrix tucked into a compact `Calib · LOADED` / `Calib · NONE` drawer toggle in the status strip, so that I can verify calibration status at a glance and expand the full matrix on demand without sacrificing a third of the dashboard to static numbers.
21. As an experimenter resuming a multi-session paradigm from a mid-plan session (e.g., `Session Start = 3`, `Total Sessions = 2`), I want the status strip session ring and label to show progress within the current Run alongside the actual session number (e.g., `S3 (1/2)` at 50%, `S4 (2/2)` at 100%), so that resumed runs do not falsely display 100% on the first session.
22. As an experimenter running in Manual (unbounded) mode, I want the session status display to show the current session number cleanly without division errors or misleading percentage fill, so that Manual sessions remain clear.
23. As a researcher monitoring an experiment from a laptop, tablet, or phone browser over the LAN (`/monitor`), I want the Monitor page to present the same clear visual hierarchy—Status Strip, Visuals + Hardware, full-width Verdicts with session tabs, and collapsible Configuration—adapted cleanly to narrow portrait screens with `dvh` viewport sizing, so that I can check animal responsiveness from across the lab.
24. As a LAN Monitor viewer browsing historical session `S1`, I want my tab selection to be isolated to my browser session, so that I never change what the primary Dashboard operator sees on the experiment PC.
25. As a lab administrator, I want `/monitor` to remain strictly read-only with no `START`/`STOP` controls or mutation endpoints, so that LAN observers cannot disrupt an active experiment.
26. As an experimenter resizing the window or collapsing the sidebar, I want both the Stimulus twin canvas and the Trajectory canvas to redraw crisply at the new container size immediately, so that neither canvas stretches a stale bitmap.
27. As an experimenter leaving the Dashboard idle between animals, I want the twin stimulus preview to skip redundant JavaScript pushes when its payload has not changed, so that idle UI traffic and CPU usage stay minimal.
28. As an experimenter working in a dark behavioral room, I want all UI elements—verdict badges, status pills, hardware odometers, and the trajectory stroke—to draw from a single cohesive `Warm Instrument` design token set with restrained low-glare contrast and `prefers-reduced-motion` support, so that the interface feels like one precision laboratory instrument.
29. As a data custodian, I want cross-session verdict retention to live strictly in memory for the active Run without reading or scanning the data output directory, so that sealed experimental data custody boundaries remain intact.

## Implementation Decisions

### Domain Model & Terminology

- **Run**: One execution lifecycle from clicking `START` (calling `AppState.reset()`) until the next `START`. A Run encompasses 1..N consecutive Sessions. Existing ubiquitous language in the project context document remains unchanged (no breaking term renames).
- **Run-scoped Verdict Archive (`AppState`)**:
  - Remove the clearing of verdicts when `session_num` changes during telemetry ingestion.
  - Store verdicts per session in an ordered mapping (`verdicts_by_session`) alongside per-session response counts (`verdict_counts_by_session`), plus a monotonically increasing `run_id` (incremented on every `reset()`) and a monotonically increasing `verdict_version` (incremented on `reset()`, on registering a new active session, and on appending any verdict). Never reset `verdict_version` to zero on `reset()`, preventing stale-cache ABA misses.
  - Expose `active_session` (latest positive integer `session_num` seen in the Run, or `None` before session start), `verdict_sessions` (ordered list of positive session numbers in the Run), `get_verdicts(session=None)` (returns list for a specific session integer, or the Run-wide chronological list when `session == "all"` or `None`), and `get_verdict_counts(session=None)` (returns `{"escape", "startle", "no_response"}` scoped to that session or Run-wide).
  - Preserve `verdict_history` and `verdict_counts` as Run-wide views for backward compatibility with existing single-session consumers.
  - Telemetry frames with non-positive or non-integer `session_num` (such as `0` during Adaptation, Auto-start Wait, and Initial Baseline, or `"—"` when idle) must not register a session entry in `verdicts_by_session`.
  - When telemetry enters a new positive `session_num`, immediately ensure an empty bucket exists for that session so the UI displays the new `S{n} · LIVE` tab before trial 1 completes.
  - When a `trial_verdict` arrives, resolve its session from the payload's `session_num` field, falling back to `active_session` if positive and otherwise `1`; normalize missing or empty `condition` to `"—"`.

### Worker IPC Contract (`GenericWorker`)

- Extend the `trial_verdict` telemetry event pushed to `telemetry_queue` after each trial with two flat fields:
  - `session_num`: the current session integer.
  - `condition`: `trial.get("condition") or "—"` (keeping paradigms without a `condition` key fully supported).
- Do not alter the CSV event logger schema or `BaseParadigm.classify_response` return signature; offline QC and CSV parsers remain unaffected.

### Verdict Table Component (`verdict_table`)

- **Per-client view state**: Each page instance keeps its own local selection state (`mode: "live" | "session" | "all"`, `pinned_session: int | None`). When `state.run_id` changes, reset selection to `"live"`. Monitor clients and Dashboard never overwrite each other's tab selection.
- **Session tab bar**: Rendered in the card header. Displays one chip per session in `state.verdict_sessions` showing `S{n} ({count})`, highlighting the active session with a live indicator while the worker is running. Displays an `All ({total})` chip once a Run has two or more sessions.
- **Table presentation & ordering**:
  - Columns: `#`, `Cond`, `Side`, `Response`, `Disp`, `Angle`.
  - In single-session view, `#` displays the trial index; in `All` view, `#` displays `S{session}·{trial}` so columns do not shift horizontally between views.
  - `row_key` uses a composite key `"{session}-{trial}"` (with unique sequence suffix if duplicates ever occur) so Quasar table diffing never collides across sessions.
  - Rows are reversed into **newest-first** order before rendering.
  - Scroll container uses `max-block-size: clamp(260px, 36dvh, 460px)`, `overflow-y: auto`, `scrollbar-gutter: stable`, `overscroll-behavior: contain`, `tabindex="0"`, and a sticky table header (`position: sticky; inset-block-start: 0`).
  - Dirty check keys on `(state.run_id, state.verdict_version, state.active_session, state.worker_status == "running", selection_mode, pinned_session)`. If unchanged, `refresh()` is a strict no-op (no `table.update()`, no tab rebuild).
  - Response badges derive background and foreground strictly from theme CSS variables (`--verdict-escape`, `--verdict-startle`, `--verdict-none`, `--bg`), with zero hardcoded hex strings in the component.

### Session Progress Calculation (`status_strip`)

- Extract a pure helper `compute_session_progress(session_num, config_snapshot) -> tuple[str, float]` so it is directly unit-testable without NiceGUI:
  - Non-positive or non-integer `session_num` → `("session —", 0.0)`.
  - `Total Sessions == -1` (Manual mode) → `(f"S{s}", 0.0)`.
  - `Total Sessions > 0`: compute `step = max(1, s - start + 1)` where `start = int(cfg.get("Session Number", 1))` and `pct = min(1.0, step / total)`. Format label as `f"S{s} / {total}"` when `start == 1`, or `f"S{s} ({step}/{total})"` when `start > 1` (resumed run).
- Include `(state.session_num, start, total)` in the status strip tick cache key so a fresh Run starting at the same session number with a different total recomputes immediately.

### Configuration Panel Locking & Sidebar Collapse (`config_panel`, `dashboard`, `titlebar`)

- `config_panel` remains strictly paradigm-agnostic (no paradigm or parameter names). It exposes a `set_locked(locked: bool)` control alongside its existing return values (updated at its single Dashboard call site).
- `set_locked(True)` disables all fixed form controls, the `New` subject button, and every currently rendered widget in `param_widgets` (and preserves the locked flag across schema-driven rebuilds). `set_locked(False)` re-enables them.
- `dashboard` synchronizes form lock state on initial render (`controller.worker_alive`), on start, and on worker exit.
- Left configuration column uses a flex-column shell (`min-height: 0`): the scrollable configuration area sits in an independently scrolling region (`overflow-y: auto`, `scrollbar-gutter: stable`, `overscroll-behavior: contain`), while `START` and `STOP` sit in a non-scrolling sticky footer bar separated by a hairline border.
- `titlebar` exposes an optional sidebar toggle button (icon + tooltip) wired by `dashboard` to toggle a collapsed CSS state on the left column. Collapsing hides the sidebar cleanly and lets the monitoring workspace expand to 100% width.

### Calibration Compact Drawer (`calibration`)

- Replace the permanent full-width calibration card in the bottom row with a compact drawer component usable on both `/dashboard` and `/monitor`:
  - A status pill trigger (`Calib · LOADED` / `Calib · NONE` with chevron) sits in the status strip.
  - Clicking toggles an inline collapsible panel displaying the 3×3 matrix and status message (collapsed by default).
  - Keeps the existing matrix change-detection cache so steady-state ticks never rebuild DOM cells.

### Responsive Grid Architecture (`dashboard`, `monitor`, `theme`)

- Follow modern CSS layout best practices: CSS Grid for 2D page regions, Flexbox for 1D strips/toolbars, `@container` queries (`container-type: inline-size`) for component-driven breakpoints, `dvh` for viewport sizing, and `contain: layout style` on high-frequency panels to prevent global reflows.
- **Monitoring workspace layout** (shared structural rhythm between Dashboard right column and Monitor main column):
  - Container name `workspace` (`container-type: inline-size`).
  - **Status Strip**: flex-wrap row with `gap`, `align-items: center`, and the Calibration drawer toggle pill.
  - **Visuals + Hardware Grid**:
    - Default (narrow `< 760px`): single column (`Stimulus` → `Trajectory` → `Hardware`).
    - Wide (`@container workspace (inline-size >= 760px)`): two explicit columns (`minmax(0, 1.55fr) minmax(240px, 1fr)`), with `Stimulus` + `Hardware` stacked in the left track and `Trajectory` in the right track. This aligns the combined intrinsic height of 8:3 Stimulus + Hardware with the 1:1 Trajectory square and eliminates dead whitespace.
  - **Verdicts Stage**: full-width block directly below Visuals + Hardware.
  - **Monitor-only Configuration Snapshot**: placed below Verdicts inside a collapsible expansion panel (collapsed by default on narrow viewports so mobile LAN users land directly on live status, visuals, and verdicts).

### Canvas Hygiene (`twin_preview`, `trajectory`)

- `twin_preview`: add Python-side payload signature caching so updates skip JavaScript execution when `state.ui_twin` is unchanged (still drawing once on mount to render the clean black viewport).
- `twin_preview` JS renderer: cache the latest payload per `canvasId` and register a `ResizeObserver` so window resizes and sidebar collapse/expand redraw immediately without stretching.
- `trajectory` JS renderer: read the trail stroke color from CSS custom property `--traj-stroke` via `getComputedStyle(document.documentElement)` with a safe fallback, replacing the hardcoded cyan hex.

### Design Token System (`theme`, `common`)

- Keep the `Warm Instrument` palette (`#111110` charcoal canvas, `#1A1A18` surface, `#232320` raised surface, `#2E2E2A` hairline borders, `#E8E6E1` warm off-white text, `#807D75` muted ink, `#6EDBA1` mint accent, `#8DB954` olive ok, `#D4883A` amber warn, `#C75449` rust error, plus saturated `--btn-start` and `--btn-stop` with `!important` Quasar overrides).
- Add explicit semantic tokens in `theme`: `--verdict-escape`, `--verdict-startle`, `--verdict-none`, `--traj-stroke`.
- Replace all hardcoded hex color strings in `common` (phase pills, worker badges) and `verdict_table` with token-backed CSS variables or classes.
- Add `:focus-visible` outlines using `--accent` for keyboard accessibility and a `@media (prefers-reduced-motion: reduce)` rule that disables pulsing dot, phase glow, and row flash animations.
- No new external Python or JS dependencies; `requirements.txt` remains locked.

## Testing Decisions

### What Makes a Good Test Here

- Tests assert **external behavior at public module seams**—given concrete telemetry payloads, config dicts, or token contracts, verify the resulting observable state, formatted outputs, or structural invariants.
- Avoid asserting on internal NiceGUI widget private attributes or brittle DOM tree shapes; keep pure logic (state transitions, progress computation, payload fields, token contracts) separated from NiceGUI rendering so it can be verified deterministically without launching a browser.
- Expected values are independent literals (e.g., resumed run Start=3/Total=2 at session 3 yields `("S3 (1/2)", 0.5)`), not recomputed with the production formula.

### Seams Under Test

1. **Seam 1 — `AppState.apply(poll_result)` & query API (existing seam)**
   - Module: `AppState`.
   - Coverage:
     - Multi-session retention across session transitions (`S1` → `S2` → `S3`) without clearing prior sessions.
     - Scoped queries (`get_verdicts(1)`, `get_verdicts(2)`, `get_verdicts("all")`) and matching scoped counts (`get_verdict_counts(...)`).
     - Monotonic `verdict_version` and `run_id` incrementing on new verdicts, new active session registration, and `reset()`.
     - Pre-session telemetry (`session_num = 0` during Adaptation/Wait/Baseline) never creates an `S0` session tab.
     - Fallback behavior when `trial_verdict` omits `session_num` or `condition`.
     - `reset()` clears all prior-Run session buckets and counts while advancing `run_id` and `verdict_version`.
2. **Seam 2 — `GenericWorker.run()` telemetry queue output (existing seam)**
   - Module: `GenericWorker`.
   - Coverage:
     - Emitted `trial_verdict` events include integer `session_num` and string `condition` (using trial's condition when present, `"—"` fallback when absent).
3. **Seam 3 — Design tokens, progress math, and UI boundary contracts (existing seam)**
   - Modules: `theme`, `common`, `verdict_table`, `status_strip`, `monitor`, `dashboard`.
   - Coverage:
     - Token definitions (`--btn-start`, `--btn-stop`, `--verdict-escape`, `--verdict-startle`, `--verdict-none`, `--traj-stroke`) and `prefers-reduced-motion` rule exist in `theme`.
     - No hardcoded hex values leak into `verdict_table`, `common`, or `dashboard` action buttons.
     - Pure `compute_session_progress` cases: idle (`"—"`), pre-session (`0`), normal run (`Start=1, Total=4` at S1..S4), resumed run (`Start=3, Total=2` at S3 → 50%, S4 → 100%), Manual mode (`Total=-1`), and out-of-range clamping.
     - Read-only `/monitor` guard: monitor module contains no `start_experiment` / `stop_experiment` calls or control buttons.
4. **Seam 4 — Live App Visual & Interaction Verification (manual / Playwright smoke check)**
   - No JS unit-test framework exists in the repository and none will be added.
   - Verify the running NiceGUI app across desktop wide (`1400×900`), desktop narrow (`900×760`), and mobile portrait (`390×844` on `/monitor`): sticky `START`/`STOP`, sidebar collapse + crisp canvas redraw, form locking during active mock run, calibration drawer toggle, cross-session tab switching without scroll jump, and newest-first verdict updates.

### Prior Art

- `tests/test_state.py` — `AppState.apply()` unit tests (`test_apply_session_change_clears_verdicts` will be updated to verify cross-session retention in a Run).
- `tests/test_stimulus_worker.py` — `GenericWorker.run()` end-to-end mocked PsychoPy telemetry queue tests.
- `tests/test_theme_tokens.py` — CSS token contract and no-hardcoded-hex guards.
- `tests/test_audit_docs.py` — documentation-to-code alignment checks.

## Out of Scope

- **Reading or replaying historical CSV files from `data/`**: Cross-session history is strictly in-memory for the active Run; persisting or reloading verdicts from disk after an app restart is excluded (and respects the strict data-custody boundary).
- **Adding new external libraries or frontend build pipelines**: No npm/Vite bundling, no virtual-scroll libraries, no charting libraries; `requirements.txt` stays locked.
- **Modifying behavioral verdict classification thresholds or CSV log schemas**: `BaseParadigm.classify_response` and `GroundTruthLogger` CSV formats remain unchanged.
- **Changing paradigm session schemas or adding a `max = 3` cap to `OpeningEdgeProbeParadigm`**: Tracked separately from this UI overhaul.
- **Interactive calibration editing**: Calibration remains display-only (loaded from `calibration_cfg.json`), matching ADR 0001.
- **Keyboard shortcuts for starting/stopping experiments or switching verdict tabs**: Not requested in this iteration.

## Further Notes

- **ADR Alignment**: Fully preserves ADR 0001 (single-process NiceGUI server, token-gated `/dashboard`, strictly read-only `/monitor`, single global 30 Hz `app.timer` updating `AppState`) and ADR 0005 (zero hot-loop overhead for post-trial verdicts; adding two flat keys to the once-per-trial queue push adds negligible microseconds).
- **Multi-client concurrency**: Because `AppState` is shared across the Dashboard and all connected LAN Monitor browsers while verdict tab selection and calibration drawer open/closed state live per-client, multiple observers can inspect different sessions simultaneously without interfering with each other or with the operator.
- **Modern Web Baseline**: All CSS features used (`display: grid`, `@container` inline-size queries, `position: sticky`, `dvh`, `aspect-ratio`, `scrollbar-gutter: stable`, `overscroll-behavior: contain`, `contain: layout style`, `ResizeObserver`, `prefers-reduced-motion`) are Baseline Widely/Newly Available and natively supported in the Windows WebView2 runtime used by `pywebview` as well as modern mobile/desktop LAN browsers.
