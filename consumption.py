"""What the Consumption tab shows: how much and when each member consumes, next to the
production, so the group can see who can use the production (and set the keys).

Only the all report has the members' consumption (``SharingData.demand``); the part
report has the shared energy only.

* per member (:func:`per_member`): consumption, its share of the group's, the part of it
  the production could cover if the member were alone in the group (``min(consumption,
  production)`` in every 15 min; summed over the period) and its share of that, the peak;
* the group (:func:`group_totals`): consumption of the ticked members, production, the
  most the group can share (``min(production, their consumption)`` every 15 min: what the
  exact static method shares with any positive keys), the energy shared in the report;
* the plots' frames (:func:`member_frame`, :func:`day_profile`).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from edc_data import SharingData, memoized, shared_cols, key_dest

#: kWh per 15 min below this is no production (rounding noise of the report)
EPS = 0.005


def has_consumption(data: SharingData) -> bool:
    """The report carries the members' consumption (all report)."""
    return data.fmt == "all" and bool(data.demand)


@memoized
def production(data: SharingData) -> pd.Series | None:
    """The producers' production per 15 min (kWh, ≥ 0), None when the report lacks it."""
    if data.production is None:
        return None
    return data.production.clip(lower=0).fillna(0)


@memoized
def n_days(data: SharingData) -> int:
    """Calendar days of the report (at least 1)."""
    return max(int(data.frame.index.normalize().nunique()), 1)


@memoized
def demand_frame(data: SharingData) -> pd.DataFrame:
    """kWh per 15 min of every member (columns = destination EANs, report order)."""
    return pd.DataFrame({e: data.demand[e] for e in data.dest_eans if e in data.demand},
                        index=data.frame.index).fillna(0).clip(lower=0)


@memoized
def per_member(data: SharingData) -> pd.DataFrame:
    """One row per member (all members, the selection does not matter): ``consumption``
    kWh, ``share_pct`` of the group's consumption, ``coverable`` kWh = Σ min(consumption,
    production) (what the production could cover if the member were alone), its
    ``coverable_pct`` share of the members' coverable sum, ``peak_kw`` (the highest 15-min
    consumption × 4) and ``daily`` kWh per day on average."""
    D = demand_frame(data)
    P = production(data)
    total = D.sum()
    cover = (np.minimum(D.to_numpy(), P.to_numpy()[:, None]).sum(axis=0)
             if P is not None else np.full(len(D.columns), np.nan))
    cover = pd.Series(cover, index=D.columns)
    g, c = float(total.sum()), float(np.nansum(cover))
    return pd.DataFrame({
        "ean": list(D.columns),
        "consumption": total.to_numpy(),
        "share_pct": (100 * total / g).to_numpy() if g > 0 else np.zeros(len(total)),
        "coverable": cover.to_numpy(),
        "coverable_pct": (100 * cover / c).to_numpy() if c > 0 else np.full(len(cover), np.nan),
        "peak_kw": (D.max() * 4).to_numpy(),
        "daily": (total / n_days(data)).to_numpy(),
    })


@dataclass(frozen=True)
class GroupTotals:
    consumption: float              # kWh, the ticked members
    production: float | None        # kWh, the producers
    shareable: float | None         # kWh, Σ min(production, the ticked members' consumption)
    shared: float                   # kWh shared to the ticked members in the report
    #: kWh of the members' consumption in the 15 min with some production
    during: float | None


@memoized
def group_totals(data: SharingData, enabled: frozenset[str]) -> GroupTotals:
    D = demand_frame(data)
    sel = [e for e in D.columns if e in enabled]
    d = D[sel].sum(axis=1) if sel else pd.Series(0.0, index=D.index)
    P = production(data)
    cols = [c for c in shared_cols(data.frame) if key_dest(c) in enabled]
    shared = float(data.frame[cols].to_numpy(dtype=float).sum()) if cols else 0.0
    if P is None:
        return GroupTotals(float(d.sum()), None, None, shared, None)
    return GroupTotals(
        consumption=float(d.sum()), production=float(P.sum()),
        shareable=float(np.minimum(d.to_numpy(), P.to_numpy()).sum()), shared=shared,
        during=float(d[P > EPS].sum()))


def member_frame(data: SharingData, groups: list[tuple[str, list[str]]]) -> pd.DataFrame:
    """kWh per 15 min of the plotted members: one column per group key of
    :func:`figures.base.member_groups` (a member, or the folded rest summed)."""
    D = demand_frame(data)
    return pd.DataFrame({key: D[eans].sum(axis=1) for key, eans in groups}, index=D.index)


def month_of(data: SharingData, day: str | None) -> pd.Period:
    """The calendar month of ``day``, clamped into the report (default: its last month)."""
    idx = data.frame.index
    ts = pd.Timestamp(day) if day else idx.max()
    ts = min(max(ts, idx.min()), idx.max())
    return ts.to_period("M")


def day_profile(frame: pd.DataFrame, month: pd.Period | None = None) -> pd.DataFrame:
    """Average kWh per 15 min by time of day (rows: minutes since midnight, 0 … 1425) over
    the days of ``month`` (all days when None); the columns of ``frame`` kept."""
    if month is not None:
        frame = frame[frame.index.to_period("M") == month]
    if frame.empty:
        return frame
    minutes = frame.index.hour * 60 + frame.index.minute
    return frame.groupby(minutes).mean()
