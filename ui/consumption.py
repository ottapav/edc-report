"""Callbacks of the Consumption tab: how much and when the ticked members consume, next
to the production (all report; the part report has no consumption, the tab says so).

The tiles, the table, the members' bars and the daily plot follow the report and the
selection; the average day (of the selected day's month) and the selected day follow
the day picker too. Pure computing in :mod:`consumption`, the figures in
:mod:`figures.consumption`, the tiles and the table in :mod:`ui.views`.
"""

from __future__ import annotations

import dash
from dash import Input, Output, State, callback, html

import consumption as C
from figures import fig_cons_daily, fig_cons_day, fig_cons_members, fig_cons_profile
from figures.base import OTHER, member_groups
from i18n import t

from . import members, views
from .report import _MEMBER_STATE, _MEMBERS, HIDDEN, _day, _height, _scope

_INPUTS = dict(key=Input("data-key", "data"), **_MEMBERS, lang=Input("lang", "value"),
               theme_name=Input("theme", "data"))


def _frame(s):
    """(kWh per 15 min of the plotted members, the number of folded members)."""
    groups = member_groups(s.data, s.enabled, s.top)
    n_rest = next((len(eans) for key, eans in groups if key == OTHER), 0)
    return C.member_frame(s.data, groups), n_rest


@callback(
    output=dict(body=Output("cons-body", "style"), empty=Output("cons-empty", "children"),
                tiles=Output("cons-tiles", "children"), table=Output("cons-table", "children"),
                bars=Output("fig-cons-members", "figure"),
                bars_h=Output("fig-cons-members", "style"),
                daily=Output("fig-cons-daily", "figure"),
                daily_h=Output("fig-cons-daily", "style")),
    inputs=_INPUTS,
    state=dict(**_MEMBER_STATE, sel_day=State("day-picker", "date")),
)
def render_consumption(key, selected, changed, src_changed, lang, theme_name, rows, src_rows,
                       sel_day):
    if members.key_only_edit():
        raise dash.exceptions.PreventUpdate      # a key or price changed: nothing here
    s = _scope(key, selected, lang, theme_name, src_rows, rows)
    empty = dict(body=HIDDEN, empty=[], tiles=[], table=[], bars={}, bars_h={}, daily={},
                 daily_h={})
    if s is None:
        return empty
    data = s.data
    if not C.has_consumption(data):
        return {**empty, "empty": html.P(t("cons_part", lang), className="hint stale")}
    stats = C.per_member(data)
    has_prod = C.production(data) is not None
    frame, n_rest = _frame(s)
    n_days = int(data.frame.index.normalize().nunique())
    bars = fig_cons_members(stats, C.group_totals(data, s.enabled), data,
                            member_groups(data, s.enabled, s.top), s.names, lang=lang, th=s.th,
                            top=s.top)
    daily = fig_cons_daily(frame, C.production(data), data, s.names, n_rest=n_rest,
                           sel_day=_day(sel_day), **s.opts)
    return dict(body={}, empty=[],
                tiles=views.cons_tiles(C.group_totals(data, s.enabled), n_days, lang),
                table=views.cons_table(data, stats, s.enabled, s.names, lang, s.top,
                                       has_production=has_prod),
                bars=bars, bars_h=_height(bars), daily=daily, daily_h=_height(daily))


@callback(
    output=[Output("fig-cons-profile", "figure"), Output("fig-cons-profile", "style"),
            Output("fig-cons-day", "figure"), Output("fig-cons-day", "style")],
    inputs=dict(day=Input("day-picker", "date"), **_INPUTS),
    state=dict(_MEMBER_STATE),      # a copy: Dash adds the inputs to the dict it gets
)
def cons_day(day, key, selected, changed, src_changed, lang, theme_name, rows, src_rows):
    """The average day of the selected day's month and the selected day itself."""
    if members.key_only_edit():
        raise dash.exceptions.PreventUpdate
    s = _scope(key, selected, lang, theme_name, src_rows, rows)
    if s is None or not C.has_consumption(s.data):
        return {}, {}, {}, {}
    frame, n_rest = _frame(s)
    prod = C.production(s.data)
    month = C.month_of(s.data, _day(day))
    profile = fig_cons_profile(C.day_profile(frame, month),
                               C.day_profile(prod.to_frame("p"), month)["p"]
                               if prod is not None else None,
                               s.data, s.names, month, n_rest=n_rest, **s.opts)
    one = fig_cons_day(frame, prod, s.data, s.names, _day(day), n_rest=n_rest, **s.opts)
    return profile, _height(profile), one, _height(one)
