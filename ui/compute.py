"""Callbacks of the two computation cards (exact static method, billing): start a job,
draw its progress bar, show the results and whether the inputs changed since.

Only the poll callback writes the progress bar, its text and the button state while a
job runs: with a second writer a large response applied late could overwrite the poll's
"done" and leave the bar stuck at 0 %.
"""

from __future__ import annotations

import time

import numpy as np

import dash
from dash import Input, Output, State, callback, no_update

import jobs
import store
from edc_data import SharingData
from figures import top_dests
from i18n import fmt_duration, fmt_num, fmt_pct, t

from . import members, panel, views
from .layout import JOB_KINDS, job_ids

_EXACT, _BILL = job_ids("exact"), job_ids("bill")
_PHASES = {"fit": "phase_fit", "compute": "phase_compute", "bill": "phase_bill",
           "spot": "phase_spot"}


def start_outputs(kind: str) -> dict:
    """Outputs of a callback that starts the job of the card ``kind``."""
    ids = job_ids(kind)
    return dict(job=Output(ids["job"], "data"), poll_off=Output(ids["poll"], "disabled"),
                busy=Output(ids["btn"], "disabled"), cls=Output(ids["progress"], "className"),
                bar=Output(ids["bar"], "style"), text=Output(ids["text"], "children"))


def refused(reason: str, lang: str) -> dict:
    """The card's outputs when the job cannot start: ``reason`` (i18n key) under the bar."""
    return dict(job=no_update, poll_off=True, busy=False, cls="progress error",
                bar={"width": "0%"}, text=t(reason, lang))


def started(job_id: str) -> dict:
    """The card's outputs of a job that started (its poll draws the bar from now on)."""
    return dict(job=job_id, poll_off=False, busy=True, cls=no_update, bar=no_update,
                text=no_update)                       # the poll draws the bar


def start_job(start, lang: str, *args, **kwargs) -> dict:
    """``started(start(*args, **kwargs))``, or refused when the server is busy."""
    try:
        return started(start(*args, **kwargs))
    except jobs.Busy:
        return refused("server_busy", lang)


def _usable(entry, lang: str, part_reason: str) -> dict | None:
    """Why a computation cannot start, as the card's outputs; None if it can."""
    if entry is None:                    # server restarted / went to sleep since the upload
        return refused("session_lost", lang)
    if entry.data.fmt != "all":
        return refused(part_reason, lang)
    return None


def bill_inputs(data: SharingData, rows, src_rows, feed_default, default):
    """(supplier prices, feed-in prices) for the billing from the two grids and the
    defaults, or (None, i18n key of what is missing)."""
    feed_ins = members.feed_ins(data, src_rows, feed_default)
    if any(f is None for f in feed_ins):
        return None, "bill_need_feed_in"
    prices = members.prices(data, rows, default)
    if any(p is None for p in prices):
        return None, "bill_need_prices"
    return (prices, feed_ins), None


def bill_stale(entry: store.Entry, rows, src_rows, feed_default, default,
               cost_default=None) -> bool:
    """The prices or the production costs in the grids and the card are no longer the ones
    the last billing used (or some prices are missing): the page and the export say so."""
    inputs, _missing = bill_inputs(entry.data, rows, src_rows, feed_default, default)
    totals = entry.bill.totals
    if inputs is None or any(
            abs(a - b) > 1e-9 for a, b in zip([*inputs[0], *inputs[1]],
                                              [*totals.prices, *totals.feed_ins])):
        return True
    now = np.array(members.costs(entry.data, src_rows, cost_default))
    used = np.asarray(entry.bill.settlement.costs, dtype=float)
    return bool(len(now) != len(used) or (np.isnan(now) != np.isnan(used)).any()
                or (np.abs(np.nan_to_num(now) - np.nan_to_num(used)) > 1e-9).any())


@callback(
    output=start_outputs("exact"),
    inputs=dict(n=Input(_EXACT["btn"], "n_clicks")),
    state=dict(key=State("data-key", "data"), rows=State("members", "rowData"),
               reserve=State("reserve", "value"), lang=State("lang", "value"),
               pair_rows=State("pair-keys", "rowData")),
    prevent_initial_call=True,
)
def start_exact(n, key, rows, reserve, lang, pair_rows=None):
    if not n:
        raise dash.exceptions.PreventUpdate
    entry = store.get(key)
    stop = _usable(entry, lang, "part_no_recompute")
    if stop:
        return stop
    if len(entry.data.source_eans) > 1:              # several producers: the pair keys
        typed = members.pair_keys(entry.data, pair_rows)
        problem = members.pair_problem(typed, entry.fit)
        if problem:
            return refused(problem, lang)
        return start_job(jobs.start_exact, lang, key, None, members.reserve(reserve),
                         pairs=typed)
    typed = members.keys(entry.data, rows)
    problem = members.key_problem(typed, entry.fit)
    if problem:
        return refused(problem, lang)
    return start_job(jobs.start_exact, lang, key, typed, members.reserve(reserve))


@callback(
    output=start_outputs("bill"),
    # the billing card's button, or the spot tab's (who gets what needs the billing)
    inputs=dict(n=Input(_BILL["btn"], "n_clicks"), n_spot=Input("spot-bill-btn", "n_clicks")),
    state=dict(key=State("data-key", "data"), rows=State("members", "rowData"),
               src_rows=State("producers", "rowData"),
               feed_in=State("feed-in", "value"), default=State("price-default", "value"),
               cost=State("cost", "value"), lang=State("lang", "value")),
    prevent_initial_call=True,
)
def start_bill(n, key, rows, src_rows, feed_in, default, lang, n_spot=None, cost=None):
    if not (n or n_spot):
        raise dash.exceptions.PreventUpdate
    entry = store.get(key)
    stop = _usable(entry, lang, "part_no_bill")
    if stop:
        return stop
    inputs, missing = bill_inputs(entry.data, rows, src_rows, feed_in, default)
    if missing:
        return refused(missing, lang)
    return start_job(jobs.start_bill, lang, key, *inputs,
                     members.costs(entry.data, src_rows, cost))


# ---------------------------------------------------------------------------
# Progress (one poll callback per card)
# ---------------------------------------------------------------------------


def poll_state(job_id: str | None, rev: int | None, lang: str) -> tuple:
    """(poll disabled, button disabled, bar class, bar style, text, new revision)."""
    nu = no_update
    job = jobs.get(job_id)
    if job is None:
        # The job is not in this process: the server restarted / went to sleep, or
        # (misconfigured) another worker answered. Never leave the button dead.
        if not job_id:
            return True, False, nu, nu, nu, nu
        return True, False, "progress error", {"width": "0%"}, t("job_lost", lang), nu
    job.seen = time.perf_counter()                       # the page is alive
    store.get(job.data_key)                              # ... and so is its report
    if job.final is not None:
        # Idempotent: the interval may fire again before the first "done" response
        # arrives, and Dash then drops that first response as outdated - so every
        # later poll repeats the complete final state instead of no_update.
        return job.final
    elapsed = time.perf_counter() - job.t0
    if not job.done:
        if job.phase == "queued":
            return False, True, "progress running", {"width": "0%"}, f"{t('queued', lang)}…", nu
        frac = job.fraction
        count = ""
        entry = store.get(job.data_key)
        if job.phase == "compute" and entry is not None:
            n = entry.data.n_rows
            count = f" · {fmt_num(job.frac * n, lang)} / {fmt_num(n, lang)}"
        text = (f"{t(_PHASES.get(job.phase, 'phase_compute'), lang)}… "
                f"{fmt_pct(100 * frac, lang, 0)}{count} · {fmt_duration(elapsed, lang)}")
        return False, True, "progress running", {"width": f"{100 * frac:.1f}%"}, text, nu
    job.reported = True
    if job.error_key or job.error:
        msg = (t(job.error_key, lang).replace("{detail}", job.error or "") if job.error_key
               else f"{t('phase_error', lang)}: {job.error}")
        job.final = (True, False, "progress error", {"width": "100%"}, msg, nu)
    else:
        job.final = (True, False, "progress done", {"width": "100%"},
                     f"✓ {fmt_duration(elapsed, lang)}", (rev or 0) + 1)
    return job.final


for _kind in JOB_KINDS:
    _ids = job_ids(_kind)
    callback(
        Output(_ids["poll"], "disabled", allow_duplicate=True),
        Output(_ids["btn"], "disabled", allow_duplicate=True),
        Output(_ids["progress"], "className", allow_duplicate=True),
        Output(_ids["bar"], "style", allow_duplicate=True),
        Output(_ids["text"], "children", allow_duplicate=True),
        Output(_ids["rev"], "data"),
        Input(_ids["poll"], "n_intervals"),
        State(_ids["job"], "data"),
        State(_ids["rev"], "data"),
        State("lang", "value"),
        prevent_initial_call=True,
    )(lambda _n, job_id, rev, lang: poll_state(job_id, rev, lang))


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------

#: a name or price typed in either grid; the grids' contents
_EDITS = dict(changed=Input("members", "cellValueChanged"),
              src_changed=Input("producers", "cellValueChanged"))
_GRIDS = dict(rows=State("members", "rowData"), src_rows=State("producers", "rowData"))


@callback(
    Output("fit-info", "children"),
    Output("members", "rowTransaction", allow_duplicate=True),
    Output("pair-keys", "rowTransaction", allow_duplicate=True),
    Input(_EXACT["rev"], "data"),
    Input("lang", "value"),
    Input("data-key", "data"),
    State("members", "rowData"),
    State("pair-keys", "rowData"),
    prevent_initial_call="initial_duplicate",
)
def fit_info(_rev, lang, key, rows, pair_rows):
    """Summary of the key estimate; per member the estimate, its range and a warning.
    Several producers: the estimated pair keys into the empty cells of their grid, and
    the pool's key of every member into the panel."""
    entry = store.get(key)
    if entry is None or entry.fit is None or not rows:
        return [], no_update, no_update
    data = entry.data
    notes, update = views.fit_summary(entry.fit, data, rows, lang)
    pairs = no_update
    if entry.fit.pair_keys:
        pairs = panel.pair_update(data, entry.fit, pair_rows)
        filled = members.pair_keys(data, pairs["update"] if pairs is not no_update else pair_rows)
        pool = members.pool_keys(data, members.merged_pair_keys(filled, entry.fit))
        by_ean = dict(zip(data.dest_eans, pool))
        update = [dict(r, key=None if by_ean.get(r["ean"]) is None
                       else members.pct_key(by_ean[r["ean"]])) for r in update]
    return notes, {"update": update}, pairs


@callback(
    Output("members", "rowTransaction", allow_duplicate=True),
    Input("pair-keys", "cellValueChanged"),
    State("pair-keys", "rowData"),
    State("members", "rowData"),
    State("data-key", "data"),
    prevent_initial_call=True,
)
def pool_from_pairs(_changed, pair_rows, rows, key):
    """A pair key typed: the pool's key of the members in the panel follows."""
    entry = store.get(key)
    if entry is None or not rows:
        raise dash.exceptions.PreventUpdate
    data = entry.data
    merged = members.merged_pair_keys(members.pair_keys(data, pair_rows), entry.fit)
    by_ean = dict(zip(data.dest_eans, members.pool_keys(data, merged)))
    return {"update": [dict(r, key=None if by_ean.get(r.get("ean")) is None
                            else members.pct_key(by_ean[r["ean"]]))
                       for r in rows if r.get("ean") in by_ean]}


@callback(
    Output("exact-stale", "children"),
    Input("members", "cellValueChanged"),
    Input("members", "rowData"),
    Input("pair-keys", "cellValueChanged"),
    Input("reserve", "value"),
    Input(_EXACT["rev"], "data"),
    Input("lang", "value"),
    State("pair-keys", "rowData"),
    State("data-key", "data"),
)
def exact_stale(_changed, rows, _pair_changed, reserve, _rev, lang, pair_rows, key):
    """Invalid keys (negative, sum over 100 %), or "keys changed since the last
    recompute" - a tiny callback, so typing a key does not re-render any figure.
    Several producers: the pair keys are what counts."""
    entry = store.get(key)
    if entry is None:
        return []
    multi = len(entry.data.source_eans) > 1
    if multi:
        typed = members.pair_keys(entry.data, pair_rows)
        problem = members.pair_problem(typed, entry.fit)
    else:
        current = members.keys(entry.data, rows)
        problem = members.key_problem(current, entry.fit)
    if problem:
        return views.hint(t(problem, lang), "stale bad")
    exact = entry.exact
    if exact is None:
        return []
    if multi:
        merged = members.merged_pair_keys(typed, entry.fit)
        used = exact.pair_keys or []
        changed = any(k is not None and abs(k - u) > 1e-6
                      for row, urow in zip(merged, used) for k, u in zip(row, urow))
    else:
        merged = members.merged_keys(current, entry.fit)
        changed = any(k is not None and abs(k - u) > 1e-6 for k, u in zip(merged, exact.keys))
    changed = changed or abs(members.reserve(reserve) - exact.reserve) > 1e-9
    return views.hint(t("stale", lang), "stale") if changed else []


@callback(
    output=Output("exact-result", "children"),
    inputs=dict(rev=Input(_EXACT["rev"], "data"), key=Input("data-key", "data"),
                lang=Input("lang", "value"), selected=Input("members", "selectedRows"),
                **_EDITS),
    state=dict(_GRIDS),             # a copy: Dash adds the inputs to the dict it gets
)
def exact_result(rev, key, lang, selected, changed, src_changed, rows, src_rows):
    """Sharing error of the EDC report (for the ticked members), timing, keys used."""
    if members.key_only_edit():
        raise dash.exceptions.PreventUpdate
    entry = store.get(key)
    if entry is None or entry.exact is None:
        return []
    data = entry.data
    return views.exact_result(entry.exact, data, members.enabled(data, selected),
                              members.names(data, lang, src_rows, rows), lang)


@callback(
    output=dict(timing=Output(_BILL["text"], "title"), stale=Output("bill-stale", "children"),
                table=Output("settle-table", "children")),
    inputs=dict(rev=Input(_BILL["rev"], "data"), key=Input("data-key", "data"),
                lang=Input("lang", "value"),
                feed_in=Input("feed-in", "value"), default=Input("price-default", "value"),
                cost=Input("cost", "value"), **_EDITS),
    state=dict(_GRIDS),             # a copy: Dash adds the inputs to the dict it gets
)
def bill_result(rev, key, lang, feed_in, default, changed, src_changed, rows, src_rows, cost=None):
    """The settlement table with its notes, the timing as the hint of the card's "✓ … s",
    and a note in the card when the prices have changed since the last billing."""
    entry = store.get(key)
    if entry is None or entry.bill is None:
        return dict(timing="", stale=[], table=[])
    data, result = entry.data, entry.bill
    names = members.names(data, lang, src_rows, rows)
    table = views.bill_table(result.settlement, data, names, lang, top_dests(data.frame, data))
    notes = views.bill_notes(result.settlement.payment, len(data.source_eans), lang)
    stale = bill_stale(entry, rows, src_rows, feed_in, default, cost)
    return dict(timing=views.bill_timing(result, lang),
                table=[*views.bill_prices_note(result.settlement, lang), table,
                       *views.bill_cap(result.settlement, data, names, lang), *notes],
                stale=views.hint(t("bill_stale", lang), "stale") if stale else [])
