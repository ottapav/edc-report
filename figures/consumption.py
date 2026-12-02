"""The figures of the Consumption tab (kWh): how much and when the members consume,
next to the production.

* total consumption per destination, drawn like the Sharing tab's energy by flow
                                                     (:func:`fig_cons_members`)
* daily consumption per member and the production   (:func:`fig_cons_daily`)
* the average day of a month, per 15 min            (:func:`fig_cons_profile`)
* the selected day, per 15 min                      (:func:`fig_cons_day`)

The member columns come from :func:`consumption.member_frame` (the rest of a large group
folded into OTHER, like the other tabs, with the same colours).
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from edc_data import SharingData
from i18n import fmt_num, month_name, t

from .base import (
    OTHER, OTHER_COLOUR, THEMES, _legend_below, area, colour_map, daily_layout, date_text,
    day_slice, figure, hbars, no_data,
)

UNIT = "kWh"
#: a day drawn on a time axis (the profile has no date of its own)
_DAY0 = pd.Timestamp("2000-01-01")


def _label(key: str, names: dict[str, str], lang: str, n_rest: int) -> str:
    return t("others", lang).format(n=n_rest) if key == OTHER else names.get(key, key)


def production_name(data: SharingData, names: dict[str, str], lang: str) -> str:
    """The production's label, as in the Sharing tab: the producer's name, or "Production"
    for several producers together."""
    if len(data.source_eans) == 1:
        return names.get(data.source_eans[0], t("source", lang))
    return t("source", lang)


def _members(fig: go.Figure, frame: pd.DataFrame, x, data: SharingData, names: dict,
             lang: str, th: dict, top, n_rest: int) -> None:
    """The members as stacked areas."""
    cmap = colour_map(data, top)
    for col in frame.columns:
        area(fig, x, frame[col].to_numpy(), _label(col, names, lang, n_rest),
             cmap.get(col, OTHER_COLOUR), th, UNIT)


def _production(fig: go.Figure, x, y, name: str, th: dict) -> None:
    """The production as a line over the stacked consumption: where it is above the
    stack, there was more production than the members consumed. The dark ink of the
    producers' green: a member's area may be green too (tab10)."""
    fig.add_scatter(x=x, y=y, mode="lines", name=name, hovertemplate="%{y:,.2f} " + UNIT,
                    line=dict(color=th["source_ink"], width=2.4))


def _two(a: float, b: float, what: str, lang: str) -> str:
    """Bar label like the Sharing tab's: "a + b (what) kWh", or "a kWh"."""
    if b > 0.05:
        return f"{fmt_num(a, lang, 1)} + {fmt_num(b, lang, 1)} ({what}) {UNIT}"
    return f"{fmt_num(a, lang, 1)} {UNIT}"


def fig_cons_members(stats: pd.DataFrame, totals, data: SharingData,
                     groups: list[tuple[str, list[str]]], names: dict[str, str], *,
                     lang: str = "cs", th: dict | None = None,
                     top: tuple[str, ...] | None = None) -> go.Figure:
    """Stacked horizontal bars drawn like the Sharing tab's "total energy by flow",
    bottom to top: the ticked destinations ascending by consumption (the part the
    production could cover if the destination were alone, in its colour | the rest),
    the production (the most the group can share | above the consumption), a gap, the
    total consumption (the most the group can share | the rest). ``groups`` from
    :func:`figures.base.member_groups` (the rest of a large group folded), ``totals``
    from :func:`consumption.group_totals`."""
    th = th or THEMES["light"]
    fig = figure(t("cons_members_title", lang), lang, 420, th)
    by = stats.set_index("ean")
    cmap = colour_map(data, top)
    n_rest = next((len(e) for k, e in groups if k == OTHER), 0)
    have_prod = totals.production is not None
    lab_cov, lab_rest = t("cons_coverable", lang), t("cons_rest", lang)
    members = []
    for key, eans in groups:
        cons = float(by.loc[eans, "consumption"].sum())
        cov = float(by.loc[eans, "coverable"].sum()) if have_prod else cons
        members.append((cons, key, cov))
    if not members or sum(m[0] for m in members) <= 0:
        return no_data(fig, lang, th)
    rows: list[dict | None] = []
    for cons, key, cov in sorted(members, key=lambda m: m[0]):
        rest = max(cons - cov, 0.0)
        rows.append(dict(label=_label(key, names, lang, n_rest), summary=False,
                         text=_two(cov, rest, lab_rest, lang) if have_prod
                         else _two(cons, 0.0, "", lang),
                         segs=[(cov, cmap.get(key, OTHER_COLOUR), lab_cov if have_prod
                                else t("col_consumption", lang)),
                               (rest, th["unmet"], lab_rest)]))
    if have_prod:
        share, excess = totals.shareable, max(totals.production - totals.shareable, 0.0)
        rows.append(dict(label=production_name(data, names, lang), summary=False,
                         text=_two(share, excess, t("cons_excess", lang), lang),
                         segs=[(share, th["source"], t("cons_t_shareable", lang)),
                               (excess, th["unshared"], t("cons_excess", lang))]))
    if len(rows) > 1:
        rows.append(None)                                   # visual gap
        share = totals.shareable if have_prod else totals.consumption
        rest = max(totals.consumption - share, 0.0)
        rows.append(dict(label=t("total_destination", lang), summary=True,
                         text=_two(share, rest, lab_rest, lang),
                         segs=[(share, th["total"], t("cons_t_shareable", lang)
                                if have_prod else t("col_consumption", lang)),
                               (rest, th["unmet"], lab_rest)]))
    slots = [dict(name=lab_cov), dict(name=f"{lab_rest} / {t('cons_excess', lang)}")]
    return hbars(fig, rows, slots, th=th, unit=UNIT,
                 hover_decimals=1, xtitle=t("cons_xlabel", lang), xpad=1.35,
                 inside_above=0.55)


def fig_cons_daily(frame: pd.DataFrame, prod: pd.Series | None, data: SharingData,
                   names: dict[str, str], *, n_rest: int = 0, lang: str = "cs",
                   sel_day: str | None = None, th: dict | None = None,
                   top: tuple[str, ...] | None = None) -> go.Figure:
    """Stacked areas of the members' daily consumption and the daily production as a
    line. Click a day to select it, like the daily plots of the other tabs."""
    th = th or THEMES["light"]
    fig = figure(t("cons_daily_title", lang), lang, 460, th)
    daily = frame.resample("D").sum()
    if daily.empty or len(daily.columns) == 0:
        return no_data(fig, lang, th)
    _members(fig, daily, daily.index, data, names, lang, th, top, n_rest)
    if prod is not None:
        p = prod.resample("D").sum()
        _production(fig, p.index, p.to_numpy(), production_name(data, names, lang), th)
    return daily_layout(fig, daily.index, t("daily_ylabel", lang), sel_day, lang, th)


def _day_axis(fig: go.Figure, day0: pd.Timestamp, ylabel: str, y_max: float) -> None:
    """The whole day, 00:00 to 24:00 (consumption matters around the clock)."""
    fig.update_layout(
        xaxis=dict(range=[day0, day0 + pd.Timedelta(days=1)], dtick=3 * 3600 * 1000,
                   tickformat="%H:%M", hoverformat="%H:%M", showgrid=True),
        yaxis=dict(title=ylabel, showgrid=True, zeroline=False, range=[0, y_max * 1.05]),
        hovermode="x unified", legend=_legend_below(-0.12))


def fig_cons_profile(profile: pd.DataFrame, prod_profile: pd.Series | None,
                     data: SharingData, names: dict[str, str], month: pd.Period, *,
                     n_rest: int = 0, lang: str = "cs", th: dict | None = None,
                     top: tuple[str, ...] | None = None) -> go.Figure:
    """The average day of ``month``: the members' consumption per 15 min stacked, the
    production as a line. ``profile`` from :func:`consumption.day_profile`."""
    th = th or THEMES["light"]
    title = t("cons_profile_title", lang).format(month=month_name(month.to_timestamp(), lang))
    fig = figure(title, lang, 440, th)
    if profile.empty:
        _day_axis(fig, _DAY0, t("intraday_ylabel", lang), 1.0)
        return no_data(fig, lang, th, hide_axes=False)
    x = _DAY0 + pd.to_timedelta(profile.index, unit="min")
    _members(fig, profile, x, data, names, lang, th, top, n_rest)
    peak = float(profile.sum(axis=1).max())
    if prod_profile is not None and not prod_profile.empty:
        _production(fig, _DAY0 + pd.to_timedelta(prod_profile.index, unit="min"),
                    prod_profile.to_numpy(), production_name(data, names, lang), th)
        peak = max(peak, float(prod_profile.max()))
    _day_axis(fig, _DAY0, t("intraday_ylabel", lang), peak if peak > 0 else 1.0)
    return fig


def fig_cons_day(frame: pd.DataFrame, prod: pd.Series | None, data: SharingData,
                 names: dict[str, str], day: str | None, *, n_rest: int = 0,
                 lang: str = "cs", th: dict | None = None,
                 top: tuple[str, ...] | None = None) -> go.Figure:
    """The members' consumption per 15 min on one calendar day, stacked, and the
    production as a line."""
    th = th or THEMES["light"]
    day_ts, day_df = day_slice(frame, day)
    fig = figure(t("cons_day_title", lang).format(date=date_text(day_ts, lang)), lang, 440, th)
    if day_df.empty:
        _day_axis(fig, day_ts, t("intraday_ylabel", lang), 1.0)
        return no_data(fig, lang, th, hide_axes=False)
    _members(fig, day_df, day_df.index, data, names, lang, th, top, n_rest)
    peak = float(day_df.sum(axis=1).max())
    if prod is not None:
        p = day_slice(prod.to_frame("p"), str(day_ts.date()))[1]["p"]
        _production(fig, p.index, p.to_numpy(), production_name(data, names, lang), th)
        peak = max(peak, float(p.max()) if len(p) else 0.0)
    _day_axis(fig, day_ts, t("intraday_ylabel", lang), peak if peak > 0 else 1.0)
    return fig
