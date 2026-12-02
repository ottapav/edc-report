"""The figures of the Consumption tab (kWh): how much and when the members consume,
next to the production.

* each member's consumption, the part the production could cover and the rest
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
    day_slice, figure, no_data,
)

UNIT = "kWh"
#: a day drawn on a time axis (the profile has no date of its own)
_DAY0 = pd.Timestamp("2000-01-01")


def _label(key: str, names: dict[str, str], lang: str, n_rest: int) -> str:
    return t("others", lang).format(n=n_rest) if key == OTHER else names.get(key, key)


def _members(fig: go.Figure, frame: pd.DataFrame, x, data: SharingData, names: dict,
             lang: str, th: dict, top, n_rest: int) -> None:
    """The members as stacked areas."""
    cmap = colour_map(data, top)
    for col in frame.columns:
        area(fig, x, frame[col].to_numpy(), _label(col, names, lang, n_rest),
             cmap.get(col, OTHER_COLOUR), th, UNIT)


def _production(fig: go.Figure, x, y, lang: str, th: dict) -> None:
    """The production as a line over the stacked consumption: where it is above the
    stack, there was more production than the members consumed."""
    # the dark ink of the producers' green: a member's area may be green too (tab10)
    fig.add_scatter(x=x, y=y, mode="lines", name=t("cons_production", lang),
                    hovertemplate="%{y:,.2f} " + UNIT,
                    line=dict(color=th["source_ink"], width=2.4))


def fig_cons_members(stats: pd.DataFrame, enabled: set[str], names: dict[str, str], *,
                     lang: str = "cs", th: dict | None = None,
                     has_production: bool = True) -> go.Figure:
    """Horizontal bars, one per ticked member (the biggest on top): the consumption the
    production could cover if the member were alone in the group, and the rest."""
    th = th or THEMES["light"]
    rows = stats[stats["ean"].isin(enabled)].sort_values("consumption")
    height = 140 + 34 * max(len(rows), 1)
    fig = figure(t("cons_members_title", lang), lang, min(height, 1400), th)
    if rows.empty or rows["consumption"].sum() <= 0:
        return no_data(fig, lang, th)
    labels = [names.get(e, e) for e in rows["ean"]]
    if has_production:
        cover = rows["coverable"].fillna(0).to_numpy()
        rest = rows["consumption"].to_numpy() - cover
        parts = [(cover, t("cons_coverable", lang), th["source"]),
                 (rest, t("cons_rest", lang), th["unmet"])]
    else:
        parts = [(rows["consumption"].to_numpy(), t("cons_consumption", lang), th["members"])]
    for vals, name, colour in parts:
        fig.add_bar(y=labels, x=vals, orientation="h", name=name, marker_color=colour,
                    hovertemplate="%{x:,.1f} " + UNIT + "<extra>" + name + "</extra>")
    totals = rows["consumption"].to_numpy()
    fig.add_scatter(y=labels, x=totals, mode="text", showlegend=False, hoverinfo="skip",
                    text=[f"  {fmt_num(v, lang, 0)} {UNIT}" for v in totals],
                    textposition="middle right", textfont=dict(size=11, color=th["muted"]))
    fig.update_layout(barmode="stack", bargap=0.3, hovermode="y unified",
                      xaxis=dict(title=f"{t('cons_consumption', lang)} [{UNIT}]",
                                 showgrid=True, range=[0, float(totals.max()) * 1.18]),
                      yaxis=dict(automargin=True),
                      legend={**_legend_below(-0.06 * 600 / height), "traceorder": "normal"})
    return fig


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
        _production(fig, p.index, p.to_numpy(), lang, th)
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
                    prod_profile.to_numpy(), lang, th)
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
        _production(fig, p.index, p.to_numpy(), lang, th)
        peak = max(peak, float(p.max()) if len(p) else 0.0)
    _day_axis(fig, day_ts, t("intraday_ylabel", lang), peak if peak > 0 else 1.0)
    return fig
