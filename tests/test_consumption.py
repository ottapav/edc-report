"""The Consumption tab: the numbers per member and of the group, the figures, the callbacks."""

import numpy as np
import pandas as pd
import pytest

import consumption as C
import edc_data as core
import figures
import store
from conftest import all_report_csv, synthetic_group
from figures.base import member_groups
from i18n import t
from ui import consumption as ui_cons
from ui import views


@pytest.fixture(scope="module")
def group():
    P, D, S, _ = synthetic_group(5, 96 * 40, 5, seed=7)
    return P, D, S, core.load_report(all_report_csv(P, D, S))


@pytest.fixture(autouse=True)
def _outside_a_callback(monkeypatch):
    from ui import members
    monkeypatch.setattr(members, "key_only_edit", lambda: False)


@pytest.fixture
def entry_key(group):
    key = store.put("t.csv", group[3])
    yield key
    store.drop(key)


def _part_report() -> bytes:
    idx = pd.date_range("2026-06-01", periods=96, freq="15min")
    df = pd.DataFrame({"Datum": idx.strftime("%d.%m.%Y"), "Cas od": idx.strftime("%H:%M"),
                       "Cas do": (idx + pd.Timedelta(minutes=15)).strftime("%H:%M"),
                       "859182400699900000-859182400600000000": ["0,10"] * 96})
    return df.to_csv(sep=";", index=False).encode("utf-8")


def test_per_member_matches_the_report(group):
    P, D, S, data = group
    stats = C.per_member(data)
    assert list(stats["ean"]) == data.dest_eans
    assert stats["consumption"].to_numpy() == pytest.approx(D.sum(axis=0) / 100, abs=0.01)
    assert stats["share_pct"].sum() == pytest.approx(100.0)
    # coverable = Σ min(consumption, production), the member alone in the group
    alone = np.minimum(D, P[:, None]).sum(axis=0) / 100
    assert stats["coverable"].to_numpy() == pytest.approx(alone, abs=0.01)
    assert stats["coverable_pct"].sum() == pytest.approx(100.0)
    assert np.all(stats["coverable"] <= stats["consumption"] + 1e-9)
    assert stats["peak_kw"].to_numpy() == pytest.approx(D.max(axis=0) / 100 * 4, abs=0.01)
    n_days = len(pd.date_range("2026-06-01", periods=len(P), freq="15min").normalize().unique())
    assert stats["daily"].to_numpy() == pytest.approx(D.sum(axis=0) / 100 / n_days, abs=0.01)


def test_group_totals_follow_the_selection(group):
    P, D, S, data = group
    every = C.group_totals(data, set(data.dest_eans))
    assert every.consumption == pytest.approx(D.sum() / 100, abs=0.05)
    assert every.production == pytest.approx(P.sum() / 100, abs=0.05)
    # most that can be shared: min(production, consumption) in every 15 min
    assert every.shareable == pytest.approx(np.minimum(P, D.sum(axis=1)).sum() / 100, abs=0.05)
    assert every.shared == pytest.approx(S.sum() / 100, abs=0.05)
    assert every.shared <= every.shareable + 0.05
    assert every.during == pytest.approx(D[P > 0].sum() / 100, abs=0.05)
    two = C.group_totals(data, set(data.dest_eans[:2]))
    assert two.consumption == pytest.approx(D[:, :2].sum() / 100, abs=0.05)
    assert two.shared == pytest.approx(S[:, :2].sum() / 100, abs=0.05)


def test_day_profile_and_month(group):
    data = group[3]
    frame = C.member_frame(data, member_groups(data, set(data.dest_eans), None))
    month = C.month_of(data, "2026-06-10")
    assert str(month) == "2026-06"
    prof = C.day_profile(frame, month)
    assert len(prof) == 96 and list(prof.index[:2]) == [0, 15]
    june = frame[frame.index.to_period("M") == month]
    assert prof.mean().to_numpy() == pytest.approx(june.mean().to_numpy())
    assert C.month_of(data, "2030-01-01") == data.frame.index.max().to_period("M")   # clamped


def test_figures(group):
    data = group[3]
    names = {e: f"M{i}" for i, e in enumerate(data.dest_eans)}
    stats = C.per_member(data)
    th = figures.theme("light")
    ticked = set(data.dest_eans[:3])
    bars = figures.fig_cons_members(stats, C.group_totals(data, ticked), data,
                                    member_groups(data, ticked, None), names, th=th)
    labels = [c[0] for c in bars.data[0].customdata]      # the ticked members, the production,
    assert sum(names[e] in labels for e in ticked) == 3   # and the total, bottom to top
    assert len(labels) == 5
    frame = C.member_frame(data, member_groups(data, set(data.dest_eans), None))
    prod = C.production(data)
    daily = figures.fig_cons_daily(frame, prod, data, names, th=th)
    assert [tr.name for tr in daily.data][-1] == figures.consumption.production_name(data, names, "cs")
    assert len(daily.data) == len(data.dest_eans) + 1
    month = C.month_of(data, None)
    prof = figures.fig_cons_profile(C.day_profile(frame, month),
                                    C.day_profile(prod.to_frame("p"), month)["p"],
                                    data, names, month, th=th)
    assert len(prof.data) == len(data.dest_eans) + 1
    day = figures.fig_cons_day(frame, prod, data, names, "2026-06-05", th=th)
    assert len(day.data[0].x) == 96


def test_large_group_folds_like_the_other_tabs():
    P, D, S, _ = synthetic_group(14, 96 * 5, 5, seed=2)
    data = core.load_report(all_report_csv(P, D, S))
    top = figures.top_dests(data.frame, data)
    groups = member_groups(data, set(data.dest_eans), top)
    frame = C.member_frame(data, groups)
    assert frame.shape[1] == 10                           # 9 members + the rest
    assert frame.to_numpy().sum() == pytest.approx(D.sum() / 100, abs=0.1)


def test_tab_callbacks(entry_key, group):
    data = group[3]
    rows = [{"ean": e} for e in data.dest_eans]
    out = ui_cons.render_consumption(entry_key, None, None, None, "cs", "light", rows, [],
                                     "2026-06-03")
    assert out["body"] == {} and out["empty"] == []
    table = " ".join(str(getattr(c, "children", c)) for c in out["table"])
    assert t("cons_col_coverable", "cs") in table and "Σ" in table
    assert out["bars"].data and out["daily"].data
    prof, _, day, _ = ui_cons.cons_day("2026-06-03", entry_key, None, None, None, "cs",
                                        "light", rows, [])
    assert "červen" in prof.layout.title.text and day.data
    # a tick off changes the tiles and the figures
    off = ui_cons.render_consumption(entry_key, [{"ean": data.dest_eans[0]}], None, None,
                                     "en", "light", rows, [], None)
    assert len(off["bars"].data[0].y) == 2              # the member, the production (no Σ)


def test_part_report_says_there_is_no_consumption():
    data = core.load_report(_part_report())
    assert data.fmt == "part" and not C.has_consumption(data)
    key = store.put("p.csv", data)
    try:
        out = ui_cons.render_consumption(key, None, None, None, "cs", "light", [], [], None)
        assert out["body"] == {"display": "none"}
        assert out["empty"].children == t("cons_part", "cs")
        assert ui_cons.cons_day("2026-06-01", key, None, None, None, "cs", "light", [], []) \
            == ({}, {}, {}, {})
    finally:
        store.drop(key)


def test_tiles_and_table_texts(group):
    data = group[3]
    g = C.group_totals(data, set(data.dest_eans))
    text = str(views.cons_tiles(g, 40, "cs"))
    assert t("cons_t_shareable", "cs") in text and t("kpi_shared", "cs") in text
    names = {e: f"M{i}" for i, e in enumerate(data.dest_eans)}
    tbl = views.cons_table(data, C.per_member(data), set(data.dest_eans[:1]), names, "de")
    assert 'class="off"' in str(tbl[0].children)          # the unticked rows dimmed


def test_member_bars_without_production(group):
    """An all report without its IN columns: the bars are the consumption, no
    production row, the Σ row for several members, labels without a unit."""
    data = group[3]
    names = {e: f"M{i}" for i, e in enumerate(data.dest_eans)}
    stats = C.per_member(data).assign(coverable=float("nan"), coverable_pct=float("nan"))
    ticked = set(data.dest_eans)
    g = C.group_totals(data, ticked)
    totals = C.GroupTotals(g.consumption, None, None, g.shared, None)
    bars = figures.fig_cons_members(stats, totals, data, member_groups(data, ticked, None),
                                    names, th=figures.theme("light"))
    labels = [c[0] for c in bars.data[0].customdata]
    assert len(labels) == len(ticked) + 1                 # the members and Σ, no production
    assert bars.data[0].x[-1] == pytest.approx(g.consumption)
    assert {c[1] for c in bars.data[0].customdata} == {t("tab_consumption", "cs")}
