"""What the page shows besides the figures: facts, tiles, tables and result summaries.

Pure functions of the data: they build Dash components and know nothing of callbacks.
"""

from __future__ import annotations

import numpy as np
from dash import html

from billing import BillResult, Billing
from consumption import GroupTotals
from edc_data import (
    SharingData, Summary, exact_gain, per_destination, summarize, with_overlap,
)
from figures import colour_map
from i18n import fmt_date, fmt_duration, fmt_num, fmt_pct, fmt_signed, t, tn
from keyfit import KeyFit
from recompute import Recomputed, grid_loss
from spot import Comparison, Mix, Split, SpotPrices, missing_surplus

from . import members
from .widgets import (
    BLUE, GREEN, GREY, LIGHT_GREY, NBSP, RED, cell, hint, kv, muted, name_cell, num, table,
    tail, tile, tiles, two_lines,
)


def _kwh(x, lang: str) -> str:
    return f"{fmt_num(x, lang)} kWh"


def _share(x, base, lang: str) -> str:
    return fmt_pct(100 * x / base, lang) if base else "—"


# ---------------------------------------------------------------------------
# General information
# ---------------------------------------------------------------------------


def facts(filename: str, data: SharingData, enabled: set[str], names: dict, lang: str):
    s = summarize(data, enabled)
    items = [
        kv(t("file", lang), filename),
        kv(t("report_type", lang), t("type_all" if data.fmt == "all" else "type_part", lang)),
        kv(t("period", lang),
           f"{fmt_date(s.date_from, lang)} – {fmt_date(s.date_to, lang)} "
           f"({s.n_days} {t('days', lang)}, {fmt_num(s.n_rows, lang)} {t('intervals', lang)})"),
        kv(t("producer", lang), ", ".join(f"{names[e]} ({tail(e)})" for e in data.source_eans)),
        kv(t("n_dest", lang), t("selected_of", lang).format(sel=s.n_selected, n=s.n_dests)),
    ]
    if s.peak_production_kw is not None:
        items.append(kv(t("peak", lang), f"{fmt_num(s.peak_production_kw, lang, 2)} kW"))
    if s.best_day is not None:
        items.append(kv(t("best_day", lang), f"{fmt_date(s.best_day, lang)} "
                                             f"({fmt_num(s.best_day_shared, lang, 1)} kWh)"))
    items.append(kv(t("days_sharing", lang), f"{s.days_with_sharing} / {s.n_days}"))
    return html.Dl(className="facts", children=items)


def data_notes(data: SharingData, lang: str):
    if not data.notes:
        return []
    return html.Details(className="notes", children=[
        html.Summary(f"{t('notes', lang)} ({len(data.notes)})"),
        html.Ul([html.Li(n) for n in data.notes]),
    ])


# ---------------------------------------------------------------------------
# Tiles
# ---------------------------------------------------------------------------


def _summary(data: SharingData, enabled: set[str], exact: SharingData | None) -> Summary:
    """``summarize`` where, once the exact recompute exists, "could have been shared"
    of the approximate method is what the exact method really adds to the selection,
    and of the exact method itself 0: it is the most these keys can share (a member
    with key 0 or a reserve for sale leaves surplus that is not "could have been")."""
    s = summarize(data, enabled)
    if exact is None or s.overlap is None:
        return s
    return with_overlap(s, 0.0 if data is exact else exact_gain(data, exact, enabled))


def energy_tiles(data: SharingData, enabled: set[str], lang: str, *,
                 ref: SharingData | None = None, pad: bool = False,
                 exact: SharingData | None = None) -> list:
    """KPI tiles in kWh. With ``ref`` (the EDC report, for the recomputed column) the
    sub-line also shows the difference to it; ``pad`` reserves that line, so paired
    columns stay level. ``exact`` is the recompute (see :func:`_summary`)."""
    s = _summary(data, enabled, exact)
    r = _summary(ref, enabled, exact) if ref is not None else None
    subset = len(enabled & set(data.dest_eans)) < len(data.dest_eans)

    def sub(main: str, field: str, higher_is_better: bool = True):
        cur, old = getattr(s, field), getattr(r, field) if r is not None else None
        if cur is None or old is None:
            return two_lines(main) if pad else main
        d = cur - old
        if abs(d) <= 0.05:                   # unchanged: no "+0,0 kWh vs EDC" line
            return two_lines(main)
        cls = "delta good" if (d > 0) == higher_is_better else "delta bad"
        return two_lines(main, html.Span(f"{fmt_signed(d, lang)} kWh {t('vs_edc', lang)}",
                                         className=cls))

    if data.fmt != "all":
        return tiles([tile(t("kpi_shared", lang), _kwh(s.shared, lang), None, GREEN)])
    prod = s.production or 0.0
    of_prod = lambda x: f"{_share(x, prod, lang)} {t('of_production', lang)}"  # noqa: E731
    wasted_key = "kpi_wasted_max" if subset and exact is None else "kpi_wasted"
    items = [
        tile(t("kpi_production", lang), _kwh(s.production, lang), None, GREEN),
        tile(t("kpi_shared", lang), _kwh(s.shared, lang), sub(of_prod(s.shared), "shared"),
             GREEN),
        tile(t(wasted_key, lang), _kwh(s.overlap, lang),
             sub(of_prod(s.overlap), "overlap", higher_is_better=False), RED),
        tile(t("kpi_unshareable", lang), _kwh(s.unshared_only, lang),
             sub(of_prod(s.unshared_only), "unshared_only", higher_is_better=False), GREY),
        tile(t("kpi_consumption", lang), _kwh(s.consumption, lang), None, None),
        tile(t("kpi_from_grid", lang), _kwh(s.unmet, lang),
             sub(f"{_share(s.unmet, s.consumption, lang)} {t('of_consumption', lang)}",
                 "unmet", higher_is_better=False), LIGHT_GREY),
    ]
    note = t("kpi_note", lang) + (t("kpi_note_max", lang) if subset and exact is None else "")
    return tiles(items, note)


def cons_tiles(g: GroupTotals, n_days: int, lang: str) -> list:
    """The Consumption tab's tiles, for the ticked destinations, in the order of the
    Sharing tab's tiles (production first, consumption last; the same labels, dots and
    first sub-line for the same numbers): the production, the shared energy, the most the
    group can share (min(production, consumption) every 15 min), the consumption (per day,
    and how much of it fell into the 15 min with production)."""
    kwh = lambda x: _kwh(x, lang)  # noqa: E731
    of_prod = lambda x: f"{_share(x, g.production, lang)} {t('of_production', lang)}"  # noqa: E731
    consumption = tile(
        t("kpi_consumption", lang), kwh(g.consumption),
        two_lines(t("cons_t_per_day", lang).format(
            x=fmt_num(g.consumption / max(n_days, 1), lang, 1)),
            t("cons_t_during", lang).format(pct=_share(g.during, g.consumption, lang))
            if g.during is not None else NBSP), None)
    if g.production is None:
        return tiles([tile(t("kpi_shared", lang), kwh(g.shared), two_lines(NBSP), GREEN),
                      consumption])
    items = [
        tile(t("kpi_production", lang), kwh(g.production), two_lines(NBSP), GREEN),
        tile(t("kpi_shared", lang), kwh(g.shared),
             two_lines(of_prod(g.shared), t("cons_t_shared_sub", lang).format(
                 pct=_share(g.shared, g.shareable, lang))), GREEN),
        tile(t("cons_t_shareable", lang), kwh(g.shareable),
             two_lines(of_prod(g.shareable),
                       f"{_share(g.shareable, g.consumption, lang)} {t('of_consumption', lang)}"),
             GREEN),
        consumption,
    ]
    return tiles(items, t("cons_tiles_note", lang))


def cons_table(data: SharingData, stats, enabled: set[str], names: dict, lang: str,
               top=None, has_production: bool = True) -> list:
    """Per destination, like the Sharing tab's table (its title, the same column names
    for the same numbers, percent columns without a unit): consumption, its share, per
    day, the part the production could cover if the destination were alone and its share
    (a starting point for the keys), the peak. Unticked rows dimmed, Σ over all."""
    cmap = colour_map(data, top)
    head = [_name_head(lang), t("col_consumption", lang), t("cons_col_share", lang),
            t("cons_col_daily", lang)]
    if has_production:
        head += [t("cons_col_coverable", lang), t("cons_col_coverable_share", lang)]
    head += [t("cons_col_peak", lang)]
    rows = []
    for r in stats.itertuples():
        cells = (name_cell(names[r.ean], r.ean, cmap[r.ean])
                 + num(fmt_num(r.consumption, lang, 1)) + num(fmt_pct(r.share_pct, lang))
                 + num(fmt_num(r.daily, lang, 1)))
        if has_production:
            cells += (num(fmt_num(r.coverable, lang, 1))
                      + num(fmt_pct(r.coverable_pct, lang)))
        cells += num(fmt_num(r.peak_kw, lang, 1))
        rows.append(("" if r.ean in enabled else "off", cells))
    foot = (cell("<b>Σ</b>") + num(fmt_num(stats["consumption"].sum(), lang, 1), True)
            + num(fmt_pct(100.0, lang), True)
            + num(fmt_num(stats["daily"].sum(), lang, 1), True))
    if has_production:
        foot += (num(fmt_num(stats["coverable"].sum(), lang, 1), True)
                 + num(fmt_pct(100.0, lang), True))
    foot += cell("")
    notes = [hint(t("cons_table_hint", lang))] if has_production else []
    return [table(head, rows, foot), *notes]


def bill_tiles(bill: Billing, lang: str) -> list:
    """Four tiles in Kč, for the whole group: the benefit (and what the EDC sharing
    missed), the producers' and the members' shares, what the producers receive (and
    its feed-in value)."""
    cur = t("currency", lang)
    kc = lambda x: f"{fmt_num(x, lang)} {cur}"  # noqa: E731
    member_share = float(bill.share.sum())
    lost = max(0.0, bill.maximum - bill.realized)
    kwh = float(bill.shared.sum())
    of_benefit = lambda x: f"{_share(x, bill.realized, lang)} {t('bt_of_benefit', lang)}"  # noqa: E731
    income, fiv = float(bill.producer_income.sum()), float(bill.feed_in_value.sum())
    producer_share = float(bill.producer_share.sum())
    unit = f"{fmt_num(income / kwh, lang, 2)} {cur}" if kwh else "—"
    n_prod = len(bill.feed_ins)
    items = [
        tile(t("bt_benefit", lang), kc(bill.realized),
             two_lines(t("bt_benefit_sub", lang).format(
                 eff=fmt_pct(100 * bill.efficiency, lang), max=kc(bill.maximum)),
                 t("bt_lost_sub", lang).format(lost=kc(lost))), GREEN),
        tile(tn("bt_producer", lang, n_prod), kc(producer_share),
             two_lines(of_benefit(producer_share)), GREEN),
        tile(t("bt_members", lang), kc(member_share), two_lines(of_benefit(member_share)), BLUE),
        tile(tn("bt_income", lang, n_prod), kc(income),
             two_lines(t("bt_income_sub", lang).format(unit=unit),
                       t("bt_income_sub2", lang).format(fiv=kc(fiv))), None),
    ]
    return tiles(items, t("bt_note", lang))


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------


def _name_head(lang: str) -> str:
    return f"{t('col_name', lang)} / {t('col_ean', lang)}"


def _sigma(n_sel: int, n: int, lang: str) -> str:
    return "Σ" if n_sel == n else f"Σ {t('cmp_selected', lang).format(n=n_sel, m=n)}"


def dest_table(data: SharingData, enabled: set[str], names: dict, lang: str, top=None):
    """Per destination (EDC report); unticked rows are dimmed, Σ is over all."""
    df = per_destination(data)
    cmap = colour_map(data, top)
    is_all = data.fmt == "all"
    head = [_name_head(lang)]
    head += ([t("col_consumption", lang), t("col_shared", lang), t("col_unmet", lang),
              t("col_coverage", lang)] if is_all else [t("col_shared", lang)])
    head += [t("col_share", lang), t("col_data", lang)]
    rows = []
    for r in df.itertuples():
        cells = name_cell(names[r.ean], r.ean, cmap[r.ean])
        if is_all:
            cells += (num(fmt_num(r.consumption, lang, 1)) + num(fmt_num(r.shared, lang, 1))
                      + num(fmt_num(r.unmet, lang, 1)) + num(fmt_pct(r.coverage_pct, lang)))
        else:
            cells += num(fmt_num(r.shared, lang, 1))
        cells += (num(fmt_pct(r.share_of_shared_pct, lang))
                  + cell(f"{fmt_date(r.first_data, lang)}{muted(fmt_pct(r.data_pct, lang, 0))}",
                         "num", t("col_data_pct", lang)))
        rows.append(("" if r.ean in enabled else "off", cells))
    foot = cell("<b>Σ</b>")
    if is_all:
        c, sh, u = df["consumption"].sum(), df["shared"].sum(), df["unmet"].sum()
        foot += (num(fmt_num(c, lang, 1), True) + num(fmt_num(sh, lang, 1), True)
                 + num(fmt_num(u, lang, 1), True)
                 + num(fmt_pct(100 * sh / c if c else None, lang), True))
    else:
        foot += num(fmt_num(df["shared"].sum(), lang, 1), True)
    foot += num(fmt_pct(100.0, lang), True) + cell("")
    return table(head, rows, foot)


def cmp_table(data: SharingData, exact: Recomputed, enabled: set[str], names: dict,
              lang: str, top=None) -> list:
    """Approximate method (the EDC report, or its replay with the same keys) vs exact
    method per destination; Σ over the ticked ones."""
    a = per_destination(exact.left(data)).set_index("ean")
    b = per_destination(exact.data).set_index("ean")
    keys = dict(zip(data.dest_eans, exact.keys))
    ksum = sum(exact.keys) or 1.0
    cmap = colour_map(data, top)
    head = [_name_head(lang), t("cmp_key", lang), t("col_consumption", lang),
            t("cmp_shared_edc", lang), t("cmp_shared_exact", lang), t("cmp_delta_pct", lang),
            t("cmp_cov", lang)]
    cov = lambda x, dem: fmt_pct(100 * x / dem if dem else None, lang)  # noqa: E731
    err = lambda sa, sb: fmt_pct(100 * (sb - sa) / sb, lang) if sb else "—"  # noqa: E731

    def cells(sa, sb, dem):
        return (num(fmt_num(dem, lang, 1)) + num(fmt_num(sa, lang, 1))
                + num(fmt_num(sb, lang, 1), True) + num(err(sa, sb))
                + num(f"{cov(sa, dem)} → {cov(sb, dem)}"))

    rows = []
    for e in data.dest_eans:
        key = f"{fmt_pct(100 * keys[e], lang, 1)}{muted(fmt_pct(100 * keys[e] / ksum, lang, 1))}"
        rows.append(("" if e in enabled else "off",
                     name_cell(names[e], e, cmap[e]) + num(key)
                     + cells(a.at[e, "shared"], b.at[e, "shared"], a.at[e, "consumption"])))
    sel = [e for e in data.dest_eans if e in enabled]
    sa, sb = a.loc[sel, "shared"].sum(), b.loc[sel, "shared"].sum()
    dem = a.loc[sel, "consumption"].sum()
    foot = (cell(f"<b>{_sigma(len(sel), len(data.dest_eans), lang)}</b>")
            + num(fmt_pct(100 * sum(keys[e] for e in sel), lang, 1), True)
            + num(fmt_num(dem, lang, 1), True) + num(fmt_num(sa, lang, 1), True)
            + num(fmt_num(sb, lang, 1), True)
            + num(fmt_pct(100 * (sb - sa) / sb if sb else None, lang), True)
            + num(f"{cov(sa, dem)} → {cov(sb, dem)}", True))
    return [table(head, rows, foot), hint(t("cmp_error_hint", lang))]


def one_price(bill: Billing) -> bool:
    """Every member has the same supplier price and every producer the same feed-in price."""
    return bool(np.ptp(bill.prices) < 1e-9 and np.ptp(bill.feed_ins) < 1e-9)


def bill_prices_note(bill: Billing, lang: str) -> list:
    """Above the settlement table when everybody has the same prices (the table then has
    no price column): which prices those are."""
    if not one_price(bill):
        return []
    price = lambda x: f"{fmt_num(x, lang, 2)}{NBSP}{t('currency', lang)}/kWh"  # noqa: E731
    return [hint(t("bill_prices_one", lang).format(price=price(bill.prices[0]),
                                                   feed=price(bill.feed_ins[0])))]


def bill_table(bill: Billing, data: SharingData, names: dict, lang: str, top=None):
    """Settlement per member (the whole group); Σ row, then the producers as the other
    side of it. The price column only when the prices differ (else :func:`bill_prices_note`)."""
    cmap = colour_map(data, top)
    n_prod = len(data.source_eans)
    kc = lambda x: fmt_num(x, lang, 2)  # noqa: E731
    unit = lambda pay, kwh: fmt_num(pay / kwh, lang, 2) if kwh > 0 else "—"  # noqa: E731
    priced = not one_price(bill)
    price = lambda x: num(fmt_num(x, lang, 2)) if priced else ""  # noqa: E731
    head = [_name_head(lang), *([t("bill_col_price", lang)] if priced else []),
            t("bill_col_shared", lang), t("bill_col_saving", lang), t("bill_col_share", lang),
            tn("bill_col_payment", lang, n_prod), t("bill_col_unit", lang)]
    pay = lambda text, x: cell(text, "num neg" if x < -0.005 else "num")  # noqa: E731
    rows = [("", name_cell(names[e], e, cmap[e]) + price(bill.prices[j])
             + num(fmt_num(bill.shared[j], lang, 1)) + num(kc(bill.saving[j]))
             + num(kc(bill.share[j]), True) + pay(kc(bill.payment[j]), bill.payment[j])
             + pay(unit(bill.payment[j], bill.shared[j]), bill.payment[j]))
            for j, e in enumerate(data.dest_eans)]
    kwh, paid = float(bill.shared.sum()), float(bill.payment.sum())
    total = (cell("<b>Σ</b>") + (cell("") if priced else "") + num(fmt_num(kwh, lang, 1), True)
             + num(kc(float(bill.saving.sum())), True) + num(kc(float(bill.share.sum())), True)
             + num(kc(paid), True) + num(unit(paid, kwh), True))
    producers = [
        name_cell(t("bill_producer", lang).format(name=names[src]), src, GREEN)
        + price(bill.feed_ins[i]) + num(fmt_num(bill.supplied[i], lang, 1))
        + num(kc(bill.feed_in_value[i]) + muted(t("bill_feed_in_value", lang)))
        + num(kc(bill.producer_share[i]), True)
        + num(kc(bill.producer_income[i]) + muted(t("bill_receives", lang)))
        + num(unit(bill.producer_income[i], bill.supplied[i]))
        for i, src in enumerate(data.source_eans)]
    return table(head, rows, [total, *producers])


def bill_cap(bill: Billing, data: SharingData, names: dict, lang: str) -> list:
    """Under the settlement table, when a production cost was entered: the producer's
    income before the ceiling, the ceiling, what went back to the members, and in words
    how the members' shares changed. Empty without a cost (a producer with a licence)."""
    have = [i for i in range(len(bill.costs)) if not np.isnan(bill.costs[i])]
    if not have:
        return []
    kc = lambda x: fmt_num(x, lang, 2)  # noqa: E731
    unit = lambda inc, kwh: fmt_num(inc / kwh, lang, 2) if kwh > 0 else "—"  # noqa: E731
    head = [_name_head(lang), t("cap_col_before", lang), t("cap_col_unit", lang),
            t("cap_col_cost", lang), t("cap_col_ceiling", lang), t("cap_col_returned", lang),
            t("cap_col_after", lang)]
    rows = [("", name_cell(t("bill_producer", lang).format(name=names[data.source_eans[i]]),
                           data.source_eans[i], GREEN)
             + num(kc(bill.uncapped_income[i])) + num(unit(bill.uncapped_income[i], bill.supplied[i]))
             + num(kc(bill.costs[i])) + num(kc(bill.costs[i] * bill.supplied[i]))
             + num(kc(bill.returned[i]), bill.returned[i] > 0)
             + num(kc(bill.producer_income[i]), True))
            for i in have]
    out = [html.P(t("cap_title", lang), className="cap-title"),
           table(head, rows, [])]
    returned = float(bill.returned.sum())
    if bill.capped:
        base = float(bill.share.sum()) - returned
        factor = float(bill.share.sum()) / base if base > 0 else 1.0
        out.append(hint(t("cap_applied", lang).format(
            returned=kc(returned), factor=fmt_num(factor, lang, 3), n=len(have)),
            "hint cap-note"))
        if bill.overflow > 0.005:
            out.append(hint(t("cap_overflow", lang).format(over=kc(bill.overflow)),
                            "hint neg-note"))
    else:
        out.append(hint(t("cap_inactive", lang), "hint cap-note"))
    low = [i for i in have if bill.costs[i] < bill.feed_ins[i] - 1e-9]
    if low:
        out.append(hint(t("cap_below_feed_in", lang), "hint neg-note"))
    return out


def negative_payment_note(payments, n_producers: int, lang: str) -> list:
    """Why a member's payment is negative (the producers pay it), when one is: the keys
    gave it less electricity than its contribution, the shares do not depend on them."""
    if not (np.asarray(payments, dtype=float) < -0.005).any():
        return []
    return [hint(tn("bill_negative", lang, n_producers), "hint neg-note")]


# ---------------------------------------------------------------------------
# Results in the computation cards
# ---------------------------------------------------------------------------


def fit_summary(fit: KeyFit, data: SharingData, rows: list[dict], lang: str):
    """Summary of the key estimate, and the grid row updates: the estimated key into
    empty key cells, the consistency range as tooltip, a warning mark where the report
    cannot pin the key down."""
    rounds = lambda r: t(f"rounds_{r}", lang)  # noqa: E731
    pct2 = lambda x: fmt_num(100 * x, lang, 2)  # noqa: E731
    other = "".join(t("fit_other", lang).format(rounds=rounds(r), pct=fmt_pct(100 * m, lang))
                    for r, m in fit.tried.items() if r != fit.rounds)
    summary = t("fit_summary", lang).format(
        rounds=rounds(fit.rounds), pct=fmt_pct(100 * fit.match, lang), other=other,
        secs=fmt_duration(fit.seconds, lang))
    idx = {e: i for i, e in enumerate(data.dest_eans)}
    update, wide = [], False
    for r in rows:
        i = idx.get(r.get("ean"))
        if i is None:
            continue
        status = fit.status[i]
        lo, hi = fit.ranges[i] if i < len(fit.ranges) else (fit.keys[i], fit.keys[i])
        warn = False
        if status == "no_data":
            warn, text = True, t("key_nodata", lang)
        elif status == "zero":
            text = t("key_zero", lang).format(hi=pct2(hi))
        elif status == "always_covered" or hi >= 0.999:
            warn, text = True, t("key_lower", lang).format(lo=pct2(lo))
        else:
            warn = hi - lo > max(0.002, 0.05 * fit.keys[i])   # > 0.2 pp or 5 % of the key
            text = t("key_range", lang).format(lo=pct2(lo), hi=pct2(hi))
        wide = wide or warn
        key = r.get("key") if r.get("key") not in (None, "") else members.pct_key(fit.keys[i])
        update.append(dict(r, key=key, range=text, warn=warn))
    notes = [html.P([html.B(f"{t('fit_title', lang)}: "), summary], className="fit-line")]
    if fit.pair_keys:
        pool = "—" if fit.pool_match is None else fmt_pct(100 * fit.pool_match, lang)
        notes.append(hint(t("fit_pool", lang).format(pool=pool)))
    if fit.match < 0.95:
        notes.append(hint(t("fit_low", lang), "stale"))
    elif fit.rough:
        notes.append(hint(t("fit_rough", lang)))
    elif wide:
        notes.append(hint(t("fit_check", lang)))
    return notes, update


def _stat(label: str, value: str, sub: str) -> html.Div:
    return html.Div(className="tstat", children=[
        html.Div(label, className="tstat-label"),
        html.Div(value, className="tstat-value"),
        html.Div(sub, className="tstat-sub"),
    ])


def exact_result(exact: Recomputed, data: SharingData, enabled: set[str], names: dict,
                 lang: str) -> list:
    """Sharing error of the EDC report, timing of the recompute, keys used."""
    tm = exact.timing
    n = lambda x: fmt_num(x, lang)  # noqa: E731
    clock = t("t_clock_cpu" if tm.clock.startswith("thread") else "t_clock_wall", lang)
    stats = html.Div(className="timing-grid", children=[
        _stat(t("t_intervals", lang), n(tm.intervals),
              t("t_breakdown", lang).format(a=n(tm.n_night), b=n(tm.n_enough), c=n(tm.n_full))),
        _stat(t("t_total", lang), fmt_duration(tm.t_total, lang),
              f"{t('t_members', lang)}: {tm.members} · {clock}"),
        _stat(t("t_per", lang), fmt_duration(tm.per_interval, lang),
              f"{fmt_duration(tm.per_full, lang)} {t('t_per_full', lang)}"),
        _stat(t("t_wall", lang), fmt_duration(tm.t_wall, lang), NBSP),
    ])
    loss = grid_loss(exact.left(data), exact.data, enabled)
    n_sel = len([e for e in data.dest_eans if e in enabled])
    scope = ("" if n_sel == len(data.dest_eans)
             else f" — {t('loss_selected', lang).format(n=n_sel, m=len(data.dest_eans))}")
    if loss.negligible:
        loss_box = html.Div(className="loss-box ok", children=[
            html.Div(t("loss_title", lang) + scope, className="loss-title"),
            html.Div(t("loss_none", lang), className="loss-text")])
    else:
        loss_box = html.Div(className="loss-box", children=[
            html.Div([html.Span(fmt_pct(loss.pct_of_max, lang, 1), className="loss-pct"),
                      html.Span(t("loss_title", lang) + scope, className="loss-title")]),
            html.Div(t("loss_text", lang).format(
                max=fmt_num(loss.shared_exact, lang, 1), edc=fmt_num(loss.shared_edc, lang, 1),
                kwh=fmt_num(loss.lost, lang, 1)), className="loss-text")])
    used = " · ".join(f"{names[e]} {fmt_pct(100 * k, lang, 1)}"
                      for e, k in zip(data.dest_eans, exact.keys))
    source = t("keys_est" if exact.keys_estimated else "keys_user", lang)
    keys_used = t("keys_used_pool" if exact.pair_keys else "keys_used", lang)
    reserve = (f" · {t('reserve', lang)}: {fmt_pct(100 * exact.reserve, lang, 1)}"
               if exact.reserve else "")
    return [
        loss_box,
        html.H3(t("timing_title", lang), className="sub-title"),
        stats,
        html.P([html.B(f"{keys_used} ({source}): "), used,
                f" ({t('keys_sum', lang)} {fmt_pct(100 * sum(exact.keys), lang, 1)}){reserve}"],
               className="keys-line"),
        # estimated keys: the fit line above the result already gives this check
        *([] if exact.keys_estimated else [
            hint(t("edc_check", lang).format(rounds=t(f"rounds_{exact.rounds}", lang),
                                             pct=fmt_pct(100 * exact.edc_match, lang, 1)))]),
    ]


def spot_info(prices: SpotPrices, data: SharingData, lang: str) -> list:
    """What was fetched: the period, how many intervals the hourly market priced, gaps."""
    idx = prices.index
    out = [html.P(t("spot_loaded", lang).format(
        a=fmt_date(idx.min(), lang), b=fmt_date(idx.max(), lang),
        n=fmt_num(len(idx) - prices.n_missing, lang)), className="fit-line")]
    if prices.n_hourly:
        out.append(hint(t("spot_hourly_note", lang).format(n=fmt_num(prices.n_hourly, lang))))
    if prices.n_missing:
        out.append(hint(t("spot_missing", lang).format(
            n=fmt_num(prices.n_missing, lang),
            kwh=fmt_num(missing_surplus(data, prices), lang, 1)), "stale"))
    return out


def _kc(x, lang: str, signed: bool = False) -> str:
    cur = t("currency", lang)
    if x is None or not np.isfinite(x):
        return "—"
    return f"{fmt_signed(x, lang, 0) if signed else fmt_num(x, lang)} {cur}"


def _unit(x, lang: str) -> str:
    """Kč/kWh with two decimals."""
    return "—" if x is None or not np.isfinite(x) else (
        f"{fmt_num(x, lang, 2)} {t('currency', lang)}/kWh")


def need_bill(billed: bool, lang: str) -> str:
    """Why there is no split between producers and members: no billing by contribution
    yet, or one computed with other prices."""
    return t("spot_bill_stale" if billed else "spot_bill_missing", lang)


def spot_tiles(cmp: Comparison, sp: Split | None, lang: str, billed: bool = False) -> list:
    """The producers with sharing (paid by the billing by contribution) and on spot,
    what sharing brings them, what the members save, the group's gain, the surplus at
    negative prices. Without the billing the producers' and members' tiles say so."""
    surplus = cmp.surplus_kwh
    need = need_bill(billed, lang)
    if cmp.curtail:
        neg_sub = t("spot_neg_curtailed", lang).format(n=fmt_num(cmp.negative_intervals, lang))
    else:
        neg_sub = t("spot_neg_cost", lang).format(n=fmt_num(cmp.negative_intervals, lang),
                                                  cost=_kc(cmp.negative_cost, lang))
    spot_tile = tile(t("spot_t_prod_spot", lang), _kc(cmp.spot_revenue, lang),
                     two_lines(t("spot_t_revenue_sub", lang).format(
                         kwh=fmt_num(surplus, lang), unit=_unit(cmp.capture, lang)),
                         t("spot_t_mean", lang).format(unit=_unit(cmp.mean_spot, lang))), GREY)
    gain = cmp.gain
    group_tile = tile(t("spot_t_group", lang), _kc(gain, lang, signed=True),
                      two_lines(t("spot_t_group_shared", lang).format(
                          p=_unit(cmp.supplier_avg, lang), cap=_unit(cmp.capture_shared, lang)),
                          t("spot_t_group_rest", lang)),
                      GREEN if np.isfinite(gain) and gain >= 0 else RED)
    neg_tile = tile(t("spot_t_negative", lang), f"{fmt_num(cmp.negative_kwh, lang)} kWh",
                    two_lines(neg_sub), RED)
    if sp is None:
        items = [tile(t("spot_t_prod_sharing", lang), "—", two_lines(need), GREEN), spot_tile,
                 tile(t("spot_t_prod_gain", lang), "—", two_lines(need), None),
                 tile(t("spot_t_members", lang), "—", two_lines(need), BLUE),
                 group_tile, neg_tile]
    else:
        d = sp.producers_sharing - sp.producers_spot
        rel = (f"{fmt_signed(100 * d / abs(sp.producers_spot), lang, 0)}{NBSP}%"
               if abs(sp.producers_spot) > 0 else "—")
        items = [
            tile(t("spot_t_prod_sharing", lang), _kc(sp.producers_sharing, lang),
                 two_lines(t("spot_t_prod_unit", lang).format(unit=_unit(sp.unit_price_avg, lang)),
                           t("spot_t_rest", lang).format(
                               kc=_kc(float(sp.producer_unshared.sum()), lang))), GREEN),
            spot_tile,
            tile(t("spot_t_prod_gain" if d >= 0 else "spot_t_prod_loss", lang),
                 _kc(d, lang, signed=True),
                 two_lines(t("spot_t_prod_need", lang).format(
                     unit=_unit(cmp.break_even_avg, lang)),
                     t("spot_t_gain_rel", lang).format(pct=rel)), GREEN if d >= 0 else RED),
            tile(t("spot_t_members", lang), _kc(sp.members_saving, lang),
                 two_lines(t("spot_t_members_sub", lang), t("spot_t_members_spot", lang)), BLUE),
            group_tile, neg_tile,
        ]
    note = t("spot_note", lang).format(fee=fmt_num(1000 * cmp.fee, lang))
    out = tiles(items, note)
    if not cmp.priced:
        out.insert(0, hint(t("spot_need_prices", lang), "stale"))
    return out


def spot_verdict(cmp: Comparison, m: Mix | None, sp: Split | None, lang: str,
                 curve_note: str | None = None, billed: bool = False):
    """The answer. Sharing means sharing as in the report with the unshared rest on spot.
    With the billing: what the producers get with sharing (paid by the billing by
    contribution) and on spot, what the members save, the group. Without it: the group
    only. Then what the shared electricity would get on spot (the price sharing must
    beat), the best share of the production to offer for sharing, the choice every 15
    min."""
    if not cmp.priced or not cmp.valid.any():
        return []
    pct = lambda x: f"{fmt_num(100 * x, lang)}{NBSP}%"  # noqa: E731
    best_s = m.levels[m.best] if m is not None else None
    group = {"share": cmp.sharing_value, "spot": cmp.spot_revenue}
    if best_s is not None and 0 < best_s < 1:
        group["mix"] = float(m.total[m.best])
    group_best = max(group, key=lambda k: (group[k], k == "share"))
    lines = []
    if sp is not None:
        producers = {"share": sp.producers_sharing, "spot": sp.producers_spot}
        best = max(producers, key=lambda k: (producers[k], k == "share"))
        if best == "spot":
            key = "verdict_spot" if group_best == "spot" else "verdict_split"
        else:
            key = "verdict_share"
        title = t(key, lang)
        ok = best != "spot"
        lines.append(t("verdict_producers", lang).format(
            x=_kc(sp.producers_sharing, lang), unit=_unit(sp.unit_price_avg, lang),
            u=_kc(float(sp.producer_unshared.sum()), lang), r=_kc(sp.producers_spot, lang),
            d=_kc(sp.producers_sharing - sp.producers_spot, lang, signed=True)))
        lines.append(t("verdict_members", lang).format(s=_kc(sp.members_saving, lang)))
        lines.append(t("verdict_group_line", lang).format(
            v=_kc(cmp.sharing_value, lang), r=_kc(cmp.spot_revenue, lang),
            g=_kc(cmp.gain, lang, signed=True)))
    else:
        title = (t("verdict_group_mix", lang).format(pct=pct(best_s)) if group_best == "mix"
                 else t(f"verdict_group_{group_best}", lang))
        ok = group_best == "share"
        lines.append(t("verdict_all", lang).format(v=_kc(cmp.sharing_value, lang),
                                                   r=_kc(cmp.spot_revenue, lang),
                                                   g=_kc(cmp.gain, lang, signed=True)))
        lines.append(need_bill(billed, lang))
    if np.isfinite(cmp.capture_shared):
        units = dict(cap=_unit(cmp.capture_shared, lang), mean=_unit(cmp.mean_spot, lang),
                     p=_unit(cmp.supplier_avg, lang))
        if sp is not None:
            lines.append(t("verdict_capture_bill", lang).format(
                paid=_unit(sp.unit_price_avg, lang), **units))
        else:
            lines.append(t("verdict_capture", lang).format(**units))
    if m is None:
        if curve_note:
            lines.append(curve_note)
    elif 0 < best_s < 1:
        tot = m.total
        lines.append(t("verdict_part_mix", lang).format(
            pct=pct(best_s), v=_kc(tot[m.best], lang), g=_kc(tot[m.best] - tot[-1], lang)))
    elif best_s >= 1:
        lines.append(t("verdict_part_share", lang).format(kc=_kc(m.step_cost, lang)))
    if cmp.spot_better_intervals:
        lines.append(t("verdict_quarter", lang).format(
            n=fmt_num(cmp.spot_better_intervals, lang), kc=_kc(cmp.spot_better_kc, lang),
            kwh=fmt_num(cmp.spot_better_kwh, lang, 1)))
    else:
        lines.append(t("verdict_quarter_none", lang))
    cls = "loss-box ok verdict" if ok else "loss-box verdict spot"
    return html.Div(className=cls, children=[
        html.Div(title, className="verdict-title"), *[html.P(x) for x in lines]])


def spot_table(cmp: Comparison, sp: Split | None, data: SharingData, names: dict, lang: str,
               top=None, enabled: set[str] | None = None, billed: bool = False) -> list:
    """Per producer: paid with sharing (shared electricity by the billing by contribution,
    the unshared surplus on spot) and on spot; per member: what it pays the
    producers and what it saves (on spot nothing)."""
    if sp is None:
        return [hint(need_bill(billed, lang), "stale")]
    enabled = set(data.dest_eans) if enabled is None else enabled
    cmap = colour_map(data, top)
    kc = lambda x: fmt_num(x, lang, 2) if np.isfinite(x) else "—"  # noqa: E731
    per = lambda x, kwh: fmt_num(x / kwh, lang, 2) if kwh > 0 and np.isfinite(x) else "—"  # noqa: E731

    def gain_cell(g):
        if not np.isfinite(g):
            return num("—")
        return cell(f"<b>{fmt_signed(g, lang, 2)}</b>", "num pos" if g >= 0 else "num neg")

    p_head = [_name_head(lang), t("spot_col_shared_kwh", lang), t("spot_col_unshared_kwh", lang),
              t("spot_col_paid_shared", lang), t("spot_col_paid_unshared", lang),
              t("spot_col_sharing", lang), t("spot_col_spot", lang), t("spot_col_gain", lang),
              t("spot_col_paid_unit", lang)]
    p_rows = [("", name_cell(names[src], src, GREEN)
               + num(fmt_num(sp.supplied[i], lang, 1)) + num(fmt_num(cmp.unshared[i], lang, 1))
               + num(kc(sp.producer_shared[i])) + num(kc(sp.producer_unshared[i]))
               + num(kc(sp.producer_sharing[i])) + num(kc(sp.producer_spot[i]))
               + gain_cell(sp.producer_gain[i]) + num(kc(sp.unit_price[i])))
              for i, src in enumerate(data.source_eans)]
    p_foot = []
    if len(data.source_eans) > 1:
        p_foot = [cell("<b>Σ</b>") + num(fmt_num(float(sp.supplied.sum()), lang, 1), True)
                  + num(fmt_num(float(cmp.unshared.sum()), lang, 1), True)
                  + num(kc(float(sp.producer_shared.sum())), True)
                  + num(kc(float(sp.producer_unshared.sum())), True)
                  + num(kc(sp.producers_sharing), True) + num(kc(sp.producers_spot), True)
                  + gain_cell(sp.producers_sharing - sp.producers_spot)
                  + num(kc(sp.unit_price_avg), True)]
    m_head = [_name_head(lang), t("spot_col_price", lang), t("spot_col_kwh", lang),
              t("spot_col_pays", lang), t("spot_col_pays_unit", lang), t("spot_col_saves", lang)]
    pay = lambda text, x: cell(text, "num neg" if x < -0.005 else "num")  # noqa: E731
    m_rows = [("" if e in enabled else "off",
               name_cell(names[e], e, cmap[e]) + num(kc(cmp.prices[j]))
               + num(fmt_num(cmp.shared[j], lang, 1))
               + pay(kc(sp.member_payment[j]), sp.member_payment[j])
               + pay(per(sp.member_payment[j], cmp.shared[j]), sp.member_payment[j])
               + cell(f"<b>{fmt_num(sp.member_saving[j], lang, 2)}</b>", "num pos"))
              for j, e in enumerate(data.dest_eans)]
    kwh = float(cmp.shared.sum())
    m_foot = [cell("<b>Σ</b>") + cell("") + num(fmt_num(kwh, lang, 1), True)
              + num(kc(float(sp.member_payment.sum())), True)
              + num(per(float(sp.member_payment.sum()), kwh), True)
              + cell(f"<b>{fmt_num(sp.members_saving, lang, 2)}</b>", "num pos")]
    notes = [hint(t("spot_producer_line", lang).format(
        name=names[src], unit=_unit(cmp.break_even[i], lang), paid=_unit(sp.unit_price[i], lang)))
        for i, src in enumerate(data.source_eans)]
    return [html.H3(t("spot_table_producers", lang), className="sub-title"),
            table(p_head, p_rows, p_foot), *notes,
            html.H3(t("spot_table_members", lang), className="sub-title"),
            table(m_head, m_rows, m_foot),
            *negative_payment_note(sp.member_payment, len(data.source_eans), lang),
            hint(t("spot_table_hint", lang))]


def bill_timing(result: BillResult, lang: str) -> str:
    """How long the billing took and how (the hint of its "✓ … s" in the card)."""
    res = result.totals
    return t("bill_timing", lang).format(
        secs=fmt_duration(res.seconds, lang), scarce=fmt_num(res.n_scarce, lang),
        covered=fmt_num(res.n_covered, lang), night=fmt_num(res.n_night, lang))


def bill_notes(payments, n_producers: int, lang: str) -> list:
    """Under the settlement table: how a payment is computed, why one is negative (when
    one is), and that it is a proposal for the contract."""
    return [hint(tn("bill_hint", lang, n_producers)),
            *negative_payment_note(payments, n_producers, lang),
            hint(t("bill_legal", lang))]
