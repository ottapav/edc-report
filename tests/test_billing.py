"""Billing by the Shapley value: exactness against brute force, settlement, job, callbacks."""
import time
from itertools import combinations
from math import factorial

import numpy as np
import pandas as pd
import pytest

import billing as B
import figures
import jobs
import store
from ui import compute, members, panel, report, views
import edc_data as core
from conftest import all_report_csv, synthetic_group


def _v(S, P, d, p, f):
    """Benchmark coalition value: player 0 is the producer, P goes to the highest prices."""
    if 0 not in S:
        return 0.0
    left, val = P, 0.0
    for j in sorted((i - 1 for i in S if i > 0), key=lambda j: -p[j]):
        if p[j] <= f:
            break
        q = min(left, d[j])
        val += q * (p[j] - f)
        left -= q
    return val


def _brute(P, d, p, f):
    n = len(d) + 1
    phi = np.zeros(n)
    for i in range(n):
        others = [x for x in range(n) if x != i]
        for k in range(n):
            w = factorial(k) * factorial(n - 1 - k) / factorial(n)
            for S in combinations(others, k):
                phi[i] += w * (_v(S + (i,), P, d, p, f) - _v(S, P, d, p, f))
    return phi


def test_shapley_equals_brute_force_with_mixed_prices():
    rng = np.random.default_rng(7)
    for _ in range(40):
        m = int(rng.integers(1, 8))
        P = rng.integers(0, 500, 4)
        D = rng.integers(0, 250, (4, m))
        D[rng.random((4, m)) < 0.2] = 0                      # members without demand
        p = list(rng.choice([2.5, 3.9, 4.4, 5.1, 6.0], m))
        f = float(rng.choice([1.0, 2.5, 3.0, 4.4]))          # some prices not above feed-in
        r = B.compute_shapley(P, D, p, f)
        ref = sum(_brute(int(P[t]) / 100, D[t] / 100, p, f) for t in range(4))
        assert np.abs(r.consumers - ref[1:]).max() < 1e-9
        assert abs(r.producer - ref[0]) < 1e-9
        assert r.maximum == pytest.approx(r.producer + r.consumers.sum())


def _v_pool(S, g, d, p, f):
    """Benchmark with several producers (players 0..np-1): the cheapest surplus goes to
    the dearest demand while the price is above the feed-in price."""
    k = len(g)
    prod = sorted([[f[i], g[i]] for i in S if i < k])
    cons = sorted([[-p[j - k], d[j - k]] for j in S if j >= k])
    val, i, j = 0.0, 0, 0
    while i < len(prod) and j < len(cons) and -cons[j][0] > prod[i][0]:
        q = min(prod[i][1], cons[j][1])
        val += q * (-cons[j][0] - prod[i][0])
        prod[i][1] -= q
        cons[j][1] -= q
        i += prod[i][1] == 0
        j += cons[j][1] == 0
    return val


def _brute_pool(g, d, p, f):
    n = len(g) + len(d)
    phi = np.zeros(n)
    for i in range(n):
        others = [x for x in range(n) if x != i]
        for k in range(n):
            w = factorial(k) * factorial(n - 1 - k) / factorial(n)
            for S in combinations(others, k):
                phi[i] += w * (_v_pool(S + (i,), g, d, p, f) - _v_pool(S, g, d, p, f))
    return phi


def test_several_producers_equal_brute_force():
    """A pool of producers with their own feed-in prices, exact for every player."""
    rng = np.random.default_rng(11)
    for _ in range(30):
        npr, m = int(rng.integers(2, 4)), int(rng.integers(1, 6))
        P = rng.integers(0, 400, (3, npr))
        D = rng.integers(0, 250, (3, m))
        D[rng.random((3, m)) < 0.15] = 0
        p = list(rng.choice([2.5, 3.9, 4.4, 5.1, 6.0], m))
        f = list(rng.choice([1.0, 1.0, 2.5, 3.0, 4.4], npr))
        r = B.compute_shapley(P, D, p, f)
        ref = sum(_brute_pool(list(P[t] / 100), list(D[t] / 100), p, f) for t in range(3))
        assert np.abs(r.producers - ref[:npr]).max() < 1e-9
        assert np.abs(r.consumers - ref[npr:]).max() < 1e-9
        assert r.maximum == pytest.approx(r.producers.sum() + r.consumers.sum())


def test_one_producer_split_in_two():
    """Two equal halves of a producer: the same best benefit, equal shares (symmetry),
    and each half less indispensable than the whole, so the halves get less together."""
    P, D, _S, _k = synthetic_group(8, 96 * 3, 5, seed=5)
    prices = [3.9, 4.2, 4.2, 5.1, 3.0, 4.6, 4.4, 4.0]
    one = B.compute_shapley(2 * P, D, prices, 1.5)
    two = B.compute_shapley(np.stack([P, P], axis=1), D, prices, [1.5, 1.5])
    assert two.maximum == pytest.approx(one.maximum, rel=1e-12)
    assert two.producers[0] == pytest.approx(two.producers[1], rel=1e-12)
    assert two.producers.sum() < one.producer


def test_fewer_nodes_than_exact_still_match():
    """The error bound lets large groups use far fewer nodes than m // 2 + 1."""
    assert B.nodes_needed(150) < 150 // 2 + 1
    P, D, _S, _k = synthetic_group(60, 96 * 4, 5, seed=2)
    prices = list(np.random.default_rng(1).choice([3.8, 4.4, 5.0], 60))
    a = B.compute_shapley(P, D, prices, 1.2)
    saved = B.nodes_needed
    try:
        B.nodes_needed = lambda m, rel=0: (m // 2 + 1) + ((m // 2 + 1) % 2)
        b = B.compute_shapley(P, D, prices, 1.2)
    finally:
        B.nodes_needed = saved
    assert np.abs(a.consumers - b.consumers).max() < 1e-9


def test_one_price_splits_like_kwh_and_covered_intervals_halve():
    # production covers everyone: each consumer and the producer split (p - f) d evenly
    P = np.array([1000, 0])
    D = np.array([[100, 200, 50], [30, 30, 30]])
    r = B.compute_shapley(P, D, [4.0, 4.0, 4.0], 1.0)
    assert r.n_covered == 1 and r.n_night == 1 and r.n_scarce == 0
    assert np.allclose(r.consumers, np.array([100, 200, 50]) / 100 * 3 / 2)
    assert r.producer == pytest.approx(3.5 * 3 / 2)


def test_settlement_adds_up():
    P, D, S, _ = synthetic_group(6, 96 * 20, 5, seed=4)
    prices = [3.9, 4.2, 4.2, 5.1, 3.0, 4.6]
    res = B.compute_shapley(P, D, prices, 1.5)
    bill = B.settle(res, S.sum(axis=0) / 100)
    assert bill.realized <= bill.maximum + 1e-9
    # consumers' shares + producer's share = realized benefit (to the haléř rounding)
    assert bill.share.sum() + bill.producer_share.sum() == pytest.approx(bill.realized,
                                                                        abs=0.01 * 6)
    assert bill.producer_income.sum() == pytest.approx(bill.payment.sum())
    assert np.all(np.round(bill.payment * 100) == bill.payment * 100)   # whole haléř
    # nobody pays more than the supplier price, and the producer earns at least feed-in
    assert np.all(bill.payment <= bill.saving + 1e-9)
    assert np.all(bill.producer_income >= bill.feed_in_value - 1e-9)


def test_settlement_of_a_pool_adds_up():
    P, D, S, _ = synthetic_group(6, 96 * 10, 5, seed=4)
    P3 = np.stack([P // 2, P // 3, P - P // 2 - P // 3], axis=1)
    prices = [3.9, 4.2, 4.2, 5.1, 3.0, 4.6]
    res = B.compute_shapley(P3, D, prices, [1.0, 1.5, 2.2])
    shared = S.sum(axis=0) / 100
    bill = B.settle(res, shared, [shared.sum() * 0.5, shared.sum() * 0.3, shared.sum() * 0.21])
    assert bill.supplied.sum() == pytest.approx(shared.sum())          # scaled to balance
    assert bill.producer_income.sum() == pytest.approx(bill.payment.sum(), abs=1e-9)
    assert np.all(np.round(bill.producer_income * 100) == bill.producer_income * 100)
    assert np.all(bill.producer_share > -0.01)
    assert bill.realized == pytest.approx((bill.prices * shared).sum()
                                          - (bill.feed_ins * bill.supplied).sum())


# --- web app ---------------------------------------------------------------------------


@pytest.fixture
def entry_key():
    P, D, S, _ = synthetic_group(5, 96 * 30, 5, seed=3)
    key = store.put("t.csv", core.load_report(all_report_csv(P, D, S)))
    yield key
    store.drop(key)


def _wait(job_id, seconds=60):
    job = jobs.get(job_id)
    t0 = time.perf_counter()
    while not job.done and time.perf_counter() - t0 < seconds:
        time.sleep(0.05)
    assert job.done and job.error is None and job.error_key is None


def _billed(key, lang="cs", default=None):
    """Run the billing of the stored report with prices 4.0, 4.3, … Kč/kWh."""
    entry = store.get(key)
    rows = [{"ean": e, "price": None if default else 4.0 + 0.3 * j}
            for j, e in enumerate(entry.data.dest_eans)]
    job_id = compute.start_bill(1, key, rows, [], 1.2, default, lang)["job"]
    _wait(job_id)
    return entry, rows, job_id


def test_prices_from_the_grid_with_default():
    P, D, S, _ = synthetic_group(3, 96, 5, seed=1)
    d = core.load_report(all_report_csv(P, D, S))
    rows = [{"ean": d.dest_eans[0], "price": 4.5}, {"ean": d.dest_eans[1], "price": "3,9"},
            {"ean": d.dest_eans[2], "price": None}]
    assert members.prices(d, rows, None) == [4.5, 3.9, None]
    assert members.prices(d, rows, 4.1) == [4.5, 3.9, 4.1]
    assert compute.bill_inputs(d, rows, [], None, 4.1) == (None, "bill_need_feed_in")
    assert compute.bill_inputs(d, rows, [], 1.2, None) == (None, "bill_need_prices")
    assert compute.bill_inputs(d, rows, [], "1,2", 4.1) == (([4.5, 3.9, 4.1], [1.2]), None)
    # a producer's own price (producers grid) wins over the default
    src = [{"ean": d.source_eans[0], "price": "0,9"}]
    assert compute.bill_inputs(d, rows, src, 1.2, 4.1)[0][1] == [0.9]


def test_bill_job_and_result(entry_key):
    entry, rows, job_id = _billed(entry_key, default=4.3)
    state = compute.poll_state(job_id, 0, "cs")
    assert state[2] == "progress done" and state[5] == 1
    assert len(entry.bill.totals.consumers) == 5
    out = compute.bill_result(1, entry_key, "cs", 1.2, 4.3, None, None, rows, [])
    assert out["table"] and out["stale"] == [] and "s" in out["timing"]
    notes = " ".join(str(n.children) for n in out["table"][1:])     # under the table
    assert "×" in notes and "ERÚ" in notes
    # a changed price marks the billing as stale until the button is pressed again
    assert compute.bill_result(1, entry_key, "cs", 1.2, 4.4, None, None, rows, [])["stale"]
    src = [{"ean": entry.data.source_eans[0], "price": 1.3}]
    assert compute.bill_result(1, entry_key, "cs", 1.2, 4.3, None, None, rows, src)["stale"]


def test_bill_needs_prices(entry_key):
    entry = store.get(entry_key)
    rows = [{"ean": e, "price": None} for e in entry.data.dest_eans]
    out = compute.start_bill(1, entry_key, rows, [], 1.2, None, "en")
    assert out["cls"] == "progress error" and "price" in out["text"]


def test_billing_tab_figures(entry_key):
    """The billing tab: four tiles, where the benefit went, the producer's share by month,
    the daily and 15-min share; its per-interval values add up to the settlement. The
    columns of the sharing tab stay the exact method's."""
    entry, _rows, _job = _billed(entry_key, "en")
    data, bill = entry.data, entry.bill.settlement
    assert report.right_mode(entry) is None                     # no recompute yet
    cols, n_rest = figures.bill_columns(entry.bill.per_interval, data, None)  # all members
    assert n_rest == 0
    prod = B.producer_col(data.source_eans[0])
    assert list(cols.columns) == list(data.dest_eans) + [prod]
    assert cols.drop(columns=prod).to_numpy().sum() == pytest.approx(bill.share.sum(),
                                                                     rel=1e-5)
    assert cols[prod].sum() == pytest.approx(bill.producer_share.sum(), abs=0.05)
    names = members.default_names(data, "en")
    th = figures.theme("dark")
    pie = figures.fig_bill_pie(bill, data, "en", th)
    assert list(pie.data[0].labels) == ["producer's share", "members' share",
                                        "missed by the EDC sharing"][:len(pie.data[0].labels)]
    assert sum(pie.data[0].values) == pytest.approx(bill.maximum, abs=0.01 * len(data.dest_eans))
    day = str(data.frame.index[len(data.frame) // 2].date())
    assert figures.fig_bill_daily(cols, data, names, lang="en", sel_day=day, th=th).data
    assert figures.fig_bill_intraday(cols, data, names, day, lang="en", th=th).data
    monthly = figures.fig_bill_monthly(entry.bill.per_interval, entry.bill.producer_cols,
                                       lang="en", th=th)
    bars, half, whole = monthly.data
    per = entry.bill.per_interval
    m = per.resample("MS").sum()
    expect = 100 * m[entry.bill.producer_cols].sum(axis=1) / m.sum(axis=1)
    assert list(bars.y) == pytest.approx(list(expect[m.sum(axis=1) > 0.005]))
    assert list(half.y) == [50, 50] and "whole period" in whole.name
    assert whole.y[0] == pytest.approx(100 * bill.producer_share.sum() / bill.realized, abs=0.1)
    tiles = views.bill_tiles(bill, "cs")[0].children
    assert len(tiles) == 4


def test_german_interface(entry_key):
    """The German strings drive the same figures, tiles and member grid as the others."""
    entry, _rows, _job = _billed(entry_key, "de")
    data, bill = entry.data, entry.bill.settlement
    names = members.default_names(data, "de")
    assert names[data.dest_eans[0]].startswith("Verbrauch")
    th = figures.theme("light")
    assert figures.fig_bill_monthly(entry.bill.per_interval, entry.bill.producer_cols,
                                    lang="de", th=th).data
    assert figures.fig_bill_pie(bill, data, "de", th).data
    assert views.bill_tiles(bill, "de")
    assert views.bill_table(bill, data, names, "de")
    rows = members.rows(data)
    assert all(r["default_de"] and r["default_cs"] and r["default_en"] for r in rows)
    assert [c["field"] for c in members.columns("de", True)] == ["name", "tail", "key", "price"]


def test_paired_figures_line_up(entry_key):
    """Paired figures take one height and the same number of legend rows."""
    entry, _rows, _job = _billed(entry_key)
    data = entry.data
    enabled = set(data.dest_eans)
    names = members.default_names(data, "cs")
    df = core.filter_dests(data, enabled)
    cols, _ = figures.bill_columns(entry.bill.per_interval, data, None)
    fa = figures.fig_daily(df, data, names, lang="cs")
    fb = figures.fig_bill_daily(cols, data, names, lang="cs")
    figures.pair_figures(fa, fb)
    assert fa.layout.height == fb.layout.height
    assert figures.legend_entries(fa) == figures.legend_entries(fb)
    assert figures.legend_entries(fa) % 2 == 0


# --- several producers -----------------------------------------------------------------


@pytest.fixture
def pool_key():
    P, D, S, _ = synthetic_group(5, 96 * 20, 5, seed=6)
    P3 = np.stack([P // 2, P // 3, P - P // 2 - P // 3], axis=1)
    key = store.put("pool.csv", core.load_report(all_report_csv(P3, D, S)))
    yield key
    store.drop(key)


def test_report_with_several_producers_loads_as_a_pool(pool_key):
    data = store.get(pool_key).data
    assert len(data.source_eans) == 3 and set(data.productions) == set(data.source_eans)
    assert {core.key_source(c) for c in core.shared_cols(data.frame)} == {core.POOL}
    assert members.default_names(data, "cs")[core.POOL] == "Výrobny (bazén)"
    supplied = core.supplied_per_source(data)
    assert supplied.sum() == pytest.approx(core.per_destination(data)["shared"].sum(), abs=0.05)
    P, D = core.producer_arrays(data)
    assert P.shape == (data.n_rows, 3) and D.shape == (data.n_rows, 5)


def test_billing_of_several_producers(pool_key):
    entry = store.get(pool_key)
    data = entry.data
    rows = [{"ean": e, "price": 4.0 + 0.3 * j} for j, e in enumerate(data.dest_eans)]
    src = [{"ean": e, "price": p} for e, p in zip(data.source_eans, [1.0, None, 2.0])]
    job_id = compute.start_bill(1, pool_key, rows, src, 1.5, None, "cs")["job"]
    _wait(job_id)
    res = entry.bill.totals
    assert res.feed_ins == [1.0, 1.5, 2.0] and len(res.producers) == 3
    bill = entry.bill.settlement
    assert bill.producer_income.sum() == pytest.approx(bill.payment.sum(), abs=1e-9)
    names = members.default_names(data, "cs")
    cols, _ = figures.bill_columns(entry.bill.per_interval, data, None)
    assert [c for c in cols.columns if B.is_producer_col(c)] == entry.bill.producer_cols
    th = figures.theme("light")
    monthly = figures.fig_bill_monthly(entry.bill.per_interval, entry.bill.producer_cols,
                                       lang="cs", th=th)
    assert monthly.layout.title.text.startswith("Podíl výrobců")     # all three together
    assert figures.fig_bill_daily(cols, data, names, lang="cs", th=th).data
    table = views.bill_table(bill, data, names, "cs")
    assert table is not None


def test_panel_grids_and_ean_tails(pool_key):
    """Producers have their own grid (name, EAN, feed-in price); EANs show three digits."""
    data = store.get(pool_key).data
    prow = members.producer_rows(data)
    assert [r["ean"] for r in prow] == data.source_eans
    assert all(r["tail"] == "…" + r["ean"][-3:] for r in prow + members.rows(data))
    assert [c["field"] for c in members.producer_columns("cs")] == ["name", "tail", "price", "cost"]
    prow[0]["name"] = "Střecha"
    names = members.names(data, "cs", prow, [{"ean": data.dest_eans[0], "name": "Škola"}])
    assert names[data.source_eans[0]] == "Střecha" and names[data.dest_eans[0]] == "Škola"
    facts = str(views.facts("x.csv", data, set(data.dest_eans), names, "cs"))
    assert data.source_eans[0] not in facts and "…" + data.source_eans[0][-3:] in facts


def test_a_member_kept_short_by_the_keys_is_paid_the_difference():
    """The article's example: keys 70/30/0 give Filip nothing, though he would take 6 of
    the 12 kWh. The shares do not depend on the keys, so his share (scaled to what the
    report realized) is more than he saved: his payment is negative, the producer pays it,
    and the page says why."""
    res = B.compute_shapley(np.array([1200]), np.array([[400, 500, 600]]), [4, 4, 4], 1.0)
    bill = B.settle(res, [4.0, 5.0, 0.0])
    assert bill.efficiency == pytest.approx(27 / 36)
    assert list(bill.share) == pytest.approx([3.75 * 0.75, 5.25 * 0.75, 6.75 * 0.75])
    assert bill.payment[2] == pytest.approx(-5.06, abs=0.005)
    assert float(bill.producer_income.sum()) == pytest.approx(float(bill.payment.sum()), abs=0.005)
    note = views.negative_payment_note(bill.payment, 1, "cs")
    assert note and "Rozdíl mu doplatí výrobce" in note[0].children
    assert views.negative_payment_note(B.settle(res, [4.0, 4.8, 3.2]).payment, 1, "cs") == []
    assert "výrobci" in views.negative_payment_note(bill.payment, 2, "cs")[0].children


def test_two_producers_that_each_cover_everybody_get_a_third():
    """The article's example with several producers: two producers of 10 kWh, each enough
    for Dana (4 kWh) and Emil (5 kWh). The producers compete, so the members get two
    thirds of their savings (8 and 10 Kč, 2 Kč/kWh) and each producer 4.50 Kč."""
    res = B.compute_shapley(np.array([[1000, 1000]]), np.array([[400, 500]]), [4, 4], [1, 1])
    assert list(res.consumers) == pytest.approx([8.0, 10.0])
    assert list(res.producers) == pytest.approx([4.5, 4.5])
    bill = B.settle(res, [4.0, 5.0], [4.5, 4.5])
    assert list(bill.unit_price) == pytest.approx([2.0, 2.0])
    assert float(bill.producer_income.sum()) == pytest.approx(18.0, abs=0.005)


def test_one_price_for_everybody_moves_out_of_the_table(entry_key):
    """The same prices for all: no price column, a line above the table says them; as
    soon as one member's price differs, the column is back."""
    entry, rows, _job = _billed(entry_key, default=4.3)
    data, bill = entry.data, entry.bill.settlement
    names = members.default_names(data, "cs")
    same = bill.prices.copy()
    bill.prices[:] = 4.3
    try:
        head = str(views.bill_table(bill, data, names, "cs"))
        note = str(views.bill_prices_note(bill, "cs"))
        assert "Cena [Kč/kWh]" not in head and "4,30" in note and "pro všechny členy" in note
        bill.prices[0] = 5.0
        assert "Cena [Kč/kWh]" in str(views.bill_table(bill, data, names, "cs"))
        assert views.bill_prices_note(bill, "cs") == []
    finally:
        bill.prices[:] = same


def test_price_columns_only_on_the_tabs_that_use_them(entry_key):
    """The members' price and the producers' feed-in price (and the hint about it) show on
    the billing and the spot tabs; on the sharing tab they are hidden, keeping what was typed."""
    hidden = lambda cols: {c["field"]: c.get("hide", False) for c in cols}["price"]  # noqa: E731
    for tab, shown in (("sharing", False), ("bill", True), ("spot", True)):
        cols, src_cols, hint_style = panel._grid_columns("cs", entry_key, tab)
        assert hidden(cols) is not shown and hidden(src_cols) is not shown
        assert (hint_style == {}) is shown


def test_settlement_scales_every_interval_on_its_own():
    """Interval 0: the report shares all it can (its shares stay whole); interval 1: it
    shares a third of what it could (its shares shrink to a third). The shares add up to
    the realized benefit, and per interval to what was realized there."""
    P = np.array([1200, 1200])
    D = np.array([[400, 500, 600], [400, 500, 600]])
    res = B.compute_shapley(P, D, [4, 4, 4], 1.0)
    shared_t = np.array([[4.0, 4.8, 3.2], [4.0, 0.0, 0.0]])          # kWh
    bill = B.settle(res, shared_t.sum(axis=0), shared_t=shared_t)
    assert bill.by_interval and list(bill.t_scale) == pytest.approx([1.0, 1 / 3])
    one = np.array([3.75, 5.25, 6.75])                               # one interval, whole
    assert list(bill.share) == pytest.approx(list(one * (1 + 1 / 3)))
    assert bill.realized == pytest.approx(36 + 12)
    assert float(bill.share.sum() + bill.producer_share.sum()) == pytest.approx(48, abs=0.01)
    # the global factor would shrink both intervals alike
    whole = B.settle(res, shared_t.sum(axis=0))
    assert not whole.by_interval and list(whole.t_scale) == pytest.approx([2 / 3, 2 / 3])
    assert list(whole.share) == pytest.approx(list(one * 2 * 48 / 72))
    r = B.BillResult.build(res, None, None, pd.date_range("2026-06-01 12:00", periods=2,
                           freq="15min"), ["a", "b", "c"], ["p"], shared_t=shared_t)
    per = r.per_interval
    assert per.sum(axis=1).tolist() == pytest.approx([36.0, 12.0], abs=1e-4)
    assert per.sum().to_numpy()[:3] == pytest.approx(r.settlement.share)


def test_one_interval_scales_alike_both_ways():
    res = B.compute_shapley(np.array([1200]), np.array([[400, 500, 600]]), [4, 4, 4], 1.0)
    shared = np.array([4.0, 5.0, 0.0])
    a = B.settle(res, shared)
    b = B.settle(res, shared, shared_t=shared[None, :])
    assert list(b.share) == pytest.approx(list(a.share), abs=1e-5)
    assert list(b.payment) == pytest.approx(list(a.payment), abs=0.01)


def test_an_interval_that_lost_money_gives_no_shares():
    """Member 2's price is below the feed-in price: an interval where the report shares
    only to it loses money; it gives no shares, its loss is spread over the rest pro
    rata, and the shares still add up to the realized benefit."""
    P = np.array([600, 600])
    D = np.array([[300, 300], [300, 300]])
    res = B.compute_shapley(P, D, [4.0, 0.5], 1.0)
    shared_t = np.array([[3.0, 0.0], [0.0, 3.0]])
    bill = B.settle(res, None, shared_t=shared_t)
    realized = 3 * 3.0 - 3 * 0.5
    assert bill.realized == pytest.approx(realized)
    assert bill.t_scale[1] == 0.0 and bill.t_scale[0] == pytest.approx(realized / 9)
    assert float(bill.share.sum() + bill.producer_share.sum()) == pytest.approx(realized,
                                                                               abs=0.01)
    assert bill.share[1] == 0.0


def test_sharing_per_interval_adds_up_to_the_report(entry_key):
    """The sharing per interval the job settles with: members' columns add up to the
    per-destination totals, the producers' to what the members got."""
    from edc_data import per_destination, sharing_per_interval
    data = store.get(entry_key).data
    S, Q = sharing_per_interval(data)
    assert S.sum(axis=0) == pytest.approx(per_destination(data)["shared"].to_numpy())
    assert Q.sum(axis=1) == pytest.approx(S.sum(axis=1))


# ---------------------------------------------------------------------------
# The income ceiling of a producer without a licence (production cost)
# ---------------------------------------------------------------------------


def _article_example():
    """12 kWh of production, Dana 4, Emil 5, Filip 6 kWh needed, 4 / 1 Kč/kWh; the
    report shares 4, 4.8 and 3.2 kWh (the article's table 2)."""
    res = B.compute_shapley(np.array([12.0]), np.array([[4.0, 5.0, 6.0]]), [4, 4, 4], [1.0])
    return res, [4.0, 4.8, 3.2]


def test_no_cost_changes_nothing():
    res, shared = _article_example()
    a, b = B.settle(res, shared), B.settle(res, shared, costs=[float("nan")])
    assert not a.capped and not b.capped
    assert list(a.payment) == list(b.payment) and list(a.share) == list(b.share)
    assert list(a.member_factor) == [1.0] * 3 and list(a.returned) == [0.0]
    # a cost above the income per kWh is no ceiling either (here 2.69 Kč/kWh)
    c = B.settle(res, shared, costs=[3.0])
    assert not c.capped and list(c.payment) == list(a.payment)
    assert c.uncapped_income[0] == pytest.approx(32.25)


def test_ceiling_caps_the_income_and_returns_the_rest_to_the_members():
    res, shared = _article_example()
    base = B.settle(res, shared)
    bill = B.settle(res, shared, costs=[2.5])
    assert bill.capped
    # income = cost × shared kWh (to the haléř), the excess goes back
    assert bill.producer_income[0] == pytest.approx(2.5 * 12, abs=0.005)
    assert bill.uncapped_income[0] == pytest.approx(32.25)
    assert bill.returned[0] == pytest.approx(32.25 - 30.0)
    # the members' shares grow by one factor, so their ratio stays (3.75 : 5.25 : 6.75)
    f = (base.share.sum() + bill.returned[0]) / base.share.sum()
    assert list(bill.member_factor) == pytest.approx([f] * 3)     # all have room: one factor
    assert bill.overflow == 0
    assert list(bill.share) == pytest.approx(list(base.share * f))
    # nothing is lost: the shares still add up to the realized benefit, payments to income
    assert bill.share.sum() + bill.producer_share.sum() == pytest.approx(bill.realized, abs=0.01)
    assert bill.payment.sum() == pytest.approx(bill.producer_income.sum(), abs=1e-9)
    assert np.all(bill.payment <= base.payment + 1e-9)           # every member pays less
    assert np.all(np.round(bill.payment * 100) == bill.payment * 100)


def test_ceiling_at_the_feed_in_price_leaves_the_producer_the_feed_in_value_only():
    res, shared = _article_example()
    bill = B.settle(res, shared, costs=[1.0])
    assert bill.producer_income[0] == pytest.approx(12.0, abs=0.005)
    assert bill.producer_share[0] == pytest.approx(0.0, abs=0.005)
    assert bill.share.sum() == pytest.approx(bill.realized, abs=0.01)    # members get all


def test_ceiling_of_one_of_several_producers():
    P, D, S, _ = synthetic_group(5, 96 * 10, 5, seed=9)
    P3 = np.stack([P * 0.5, P * 0.3, P * 0.2], axis=1)
    res = B.compute_shapley(P3, D, [4.0, 4.3, 3.9, 4.6, 4.1], [1.0, 1.0, 1.0])
    sh = S.sum(axis=0) / 100
    base = B.settle(res, sh, [sh.sum() * 0.5, sh.sum() * 0.3, sh.sum() * 0.2])
    bill = B.settle(res, sh, [sh.sum() * 0.5, sh.sum() * 0.3, sh.sum() * 0.2],
                    costs=[float("nan"), 1.2, float("nan")])
    assert bill.returned[0] == 0 and bill.returned[2] == 0 and bill.returned[1] > 0
    assert bill.producer_income[1] == pytest.approx(1.2 * bill.supplied[1], abs=0.01)
    assert bill.producer_income.sum() == pytest.approx(bill.payment.sum(), abs=1e-9)
    assert bill.share.sum() + bill.producer_share.sum() == pytest.approx(base.realized, abs=0.05)
    assert bill.producer_share[0] < base.producer_share[0] + 1e-9 or bill.producer_share[0] >= 0


def test_ceiling_is_in_the_shares_per_interval():
    P, D, S, _ = synthetic_group(4, 96 * 8, 5, seed=5)
    res = B.compute_shapley(P, D, [4.0, 4.4, 3.8, 4.2], 1.0)
    idx = pd.date_range("2026-06-01", periods=len(P), freq="15min")
    ms = [f"m{j}" for j in range(4)]
    kw = dict(shared_t=S / 100, supplied_t=None)
    plain = B.BillResult.build(res, None, None, idx, ms, ["p"], **kw)
    cap = B.BillResult.build(res, None, None, idx, ms, ["p"], costs=[1.5], **kw)
    assert cap.settlement.capped
    per = cap.per_interval
    assert per[ms].sum().to_numpy() == pytest.approx(cap.settlement.share, abs=0.05)
    assert per[cap.producer_cols].sum().sum() == pytest.approx(cap.settlement.producer_share.sum(), abs=0.05)
    assert per.to_numpy().sum() == pytest.approx(plain.per_interval.to_numpy().sum(), abs=0.05)


def test_costs_from_the_grid_with_default():
    P, D, S, _ = synthetic_group(3, 96, 5, seed=1)
    d = core.load_report(all_report_csv(P, D, S))
    src = [{"ean": d.source_eans[0], "cost": "1,8"}]
    assert members.costs(d, src, None) == [1.8]
    assert members.costs(d, [], "2,2") == [2.2]
    assert np.isnan(members.costs(d, [], None)[0]) and np.isnan(members.costs(d, [], "")[0])
    assert members.costs(d, [{"ean": d.source_eans[0], "cost": 1.8}], 2.2) == [1.8]


def test_bill_with_a_cost_in_the_page(entry_key):
    entry = store.get(entry_key)
    rows = [{"ean": e, "price": 4.0 + 0.3 * j} for j, e in enumerate(entry.data.dest_eans)]
    job_id = compute.start_bill(1, entry_key, rows, [], 1.2, None, "cs", cost=1.5)["job"]
    _wait(job_id)
    bill = entry.bill.settlement
    assert list(bill.costs) == [1.5] and bill.capped
    assert bill.producer_income[0] == pytest.approx(1.5 * bill.supplied[0], abs=0.01)
    out = compute.bill_result(1, entry_key, "cs", 1.2, None, None, None, rows, [], cost=1.5)
    assert out["stale"] == []
    text = " ".join(str(getattr(n, "children", n)) for n in out["table"])
    assert "Strop příjmu výrobce bez licence" in text and "Vráceno členům" in text
    # another cost (or none) marks the billing as stale
    assert compute.bill_result(1, entry_key, "cs", 1.2, None, None, None, rows, [], cost=1.4)["stale"]
    assert compute.bill_result(1, entry_key, "cs", 1.2, None, None, None, rows, [])["stale"]
    # ... and a producer's own cost in the grid wins over the default
    src = [{"ean": entry.data.source_eans[0], "cost": 1.5}]
    assert compute.bill_result(1, entry_key, "cs", 1.2, None, None, None, rows, src)["stale"] == []


def test_ceiling_never_lowers_a_payment_below_zero():
    """The excess goes to the members in proportion to their shares, but not above their
    savings: the payments that were not negative stay non-negative, the negative ones stay."""
    res, shared = _article_example()
    base = B.settle(res, shared)
    bill = B.settle(res, shared, costs=[1.0])            # all of the producer's share goes back
    assert bill.overflow == 0
    assert np.all(bill.payment >= np.minimum(base.payment, 0) - 0.006)
    assert np.all(bill.payment <= base.payment + 0.006)
    assert bill.payment[2] == pytest.approx(0.0, abs=0.006)     # Filip: all he saved is his share
    assert bill.share.sum() + bill.producer_share.sum() == pytest.approx(bill.realized, abs=0.01)
    # a member with no share (price not above the feed-in price) gets nothing from it
    res0 = B.compute_shapley(np.array([12.0]), np.array([[4.0, 5.0, 6.0]]), [4, 0.9, 4], [1.0])
    b0 = B.settle(res0, shared, costs=[1.0])
    assert b0.share[1] == 0.0 and b0.member_factor[1] == 1.0
    # synthetic group: no payment goes below zero because of the ceiling
    P, D, S, _ = synthetic_group(6, 96 * 20, 5, seed=4)
    res = B.compute_shapley(P, D, [3.9, 4.2, 4.2, 5.1, 3.0, 4.6], 1.0)
    sh = S.sum(axis=0) / 100
    a, c = B.settle(res, sh), B.settle(res, sh, costs=[1.1])
    assert c.capped and c.overflow == 0
    assert np.all(c.payment >= np.minimum(a.payment, 0) - 0.006)
    assert c.share.sum() + c.producer_share.sum() == pytest.approx(c.realized, abs=0.06)
