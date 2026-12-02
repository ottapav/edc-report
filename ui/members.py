"""The two grids of the panel and reading what the user typed in them: the producers
(name, feed-in price) and the members (tick, name, key, supplier price).

One AG Grid holds every destination: a group of 150 members would otherwise put 600
pattern-matching inputs on the page, and the Dash renderer needs tens of seconds per
update. The producers use the same kind of grid, so every value is typed the same way.
EANs are shown by their last three digits only (anonymity, room).
"""

from __future__ import annotations

from string import ascii_uppercase

from dash import ctx

from edc_data import POOL, SharingData
from keyfit import pooled_keys
from figures import colour_map, top_dests
from i18n import LANGS, decimal_char, t

from .widgets import tail


#: the grids that hold names, keys and prices
GRIDS = ("producers", "members", "pair-keys")


def default_names(data: SharingData, lang: str) -> dict[str, str]:
    """Generic labels: ``Výroba A`` / ``Spotřeba 1`` … in file order (and the pool of
    several producers)."""
    names = {e: f"{t('source_a', lang)} {ascii_uppercase[i % 26]}"
             for i, e in enumerate(data.source_eans)}
    names[POOL] = t("pool_name", lang)
    names.update({e: f"{t('destination', lang)} {i}"
                  for i, e in enumerate(data.dest_eans, 1)})
    return names


def names(data: SharingData, lang: str, src_rows: list[dict] | None,
          rows: list[dict] | None) -> dict[str, str]:
    """Display names: typed in the two grids, or the defaults."""
    out = default_names(data, lang)
    typed = [(r.get("ean"), r.get("name")) for r in [*(src_rows or []), *(rows or [])]]
    for ean, value in typed:
        if value and str(value).strip() and ean in out:
            out[ean] = str(value).strip()
    return out


def enabled(data: SharingData, selected: list[dict] | None) -> set[str]:
    """Ticked destinations; None (grid not ready yet) means all."""
    if selected is None:
        return set(data.dest_eans)
    return {r["ean"] for r in selected if r and "ean" in r}


def number(v) -> float | None:
    """A number typed in a cell or input (decimal comma allowed); None when empty."""
    try:
        return None if v in (None, "") else float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def keys(data: SharingData, rows: list[dict] | None) -> list[float | None]:
    """Key column (percent) -> fractions in destination order; None = not set. Negative
    values are kept, so :func:`key_problem` can report them."""
    by_ean = {r.get("ean"): number(r.get("key")) for r in rows or []}
    return [None if by_ean.get(e) is None else by_ean[e] / 100 for e in data.dest_eans]


def merged_keys(typed: list[float | None], fit) -> list[float | None]:
    """Typed keys, empty cells filled with the estimate (None while there is none)."""
    return [k if k is not None else (fit.keys[i] if fit is not None else None)
            for i, k in enumerate(typed)]


def key_problem(typed: list[float | None], fit) -> str | None:
    """i18n key of what is wrong with the keys (negative, sum over 100 %, all zero), or
    None. Empty cells count with their estimate; without one only the typed keys are
    checked."""
    keys = [k for k in merged_keys(typed, fit) if k is not None]
    if any(k < 0 for k in keys):
        return "keys_negative"
    if sum(keys) > 1 + 1e-9:
        return "keys_sum_over"
    if len(keys) == len(typed) and not any(k > 0 for k in keys):
        return "keys_all_zero"
    return None


# ---------------------------------------------------------------------------
# Several producers: the keys of the pairs producer -> member (the "pair-keys" grid)
# ---------------------------------------------------------------------------


def pair_field(i: int) -> str:
    """Column of producer ``i`` in the pair-keys grid."""
    return f"k{i}"


def pair_keys(data: SharingData, rows: list[dict] | None) -> list[list[float | None]]:
    """The pair-keys grid (percent) -> fractions, np × n in report order; None = not set."""
    by_ean = {r.get("ean"): r for r in rows or []}
    out = []
    for i in range(len(data.source_eans)):
        row = []
        for e in data.dest_eans:
            v = number((by_ean.get(e) or {}).get(pair_field(i)))
            row.append(None if v is None else v / 100)
        out.append(row)
    return out


def merged_pair_keys(typed: list[list[float | None]], fit) -> list[list[float | None]]:
    """Typed pair keys, empty cells filled with the estimate (None while there is none)."""
    est = getattr(fit, "pair_keys", None) if fit is not None else None
    return [[k if k is not None else (est[i][j] if est is not None else None)
             for j, k in enumerate(row)] for i, row in enumerate(typed)]


def pair_problem(typed: list[list[float | None]], fit) -> str | None:
    """i18n key of what is wrong with the pair keys (negative, a producer over 100 %,
    all zero), or None; empty cells count with their estimate."""
    merged = merged_pair_keys(typed, fit)
    flat = [k for row in merged for k in row if k is not None]
    if any(k < 0 for k in flat):
        return "keys_negative"
    if any(sum(k for k in row if k is not None) > 1 + 1e-9 for row in merged):
        return "pair_sum_over"
    if len(flat) == sum(len(r) for r in merged) and not any(k > 0 for k in flat):
        return "keys_all_zero"
    return None


def pool_keys(data: SharingData, merged: list[list[float | None]]) -> list[float | None]:
    """The pool's key of every member over the period (:func:`keyfit.pooled_keys`: each
    producer's keys as ratios, weighted by its production); all None while a pair key is
    missing (a producer's ratios need all its keys)."""
    if any(k is None for row in merged for k in row):
        return [None] * len(data.dest_eans)
    return [float(x) for x in pooled_keys(merged, production_energy(data))]


def production_energy(data: SharingData) -> list[float]:
    """kWh each producer produced over the report."""
    return [float(data.productions[e].clip(lower=0).sum()) if e in data.productions else 0.0
            for e in data.source_eans]


def pair_columns(data: SharingData, lang: str, names: dict) -> list[dict]:
    """Pair-keys grid: member name and EAN, then one key column per producer (header:
    its name and EAN), in report order = priority."""
    return [
        {"field": "name", "headerName": t("col_name", lang), "editable": False, "flex": 1,
         "minWidth": 110, "cellStyle": {"function": "({borderLeft: '6px solid ' + params.data.colour})"}},
        _TAIL_COLUMN,
        *[_number_column(pair_field(i), f"{names.get(e, e)} {tail(e)}", True, 96, lang,
                         negative=True, wrapHeaderText=True, autoHeaderHeight=True,
                         cellClassRules={"key-bad": "params.value != null && params.value < 0"})
          for i, e in enumerate(data.source_eans)],
    ]


def pair_rows(data: SharingData, names: dict) -> list[dict]:
    cmap = colour_map(data, top_dests(data.frame, data))
    return [{"ean": e, "tail": tail(e), "name": names.get(e, e), "colour": cmap[e],
             **{pair_field(i): None for i in range(len(data.source_eans))}}
            for e in data.dest_eans]


def pair_options() -> dict:
    return {"singleClickEdit": True, "stopEditingWhenCellsLoseFocus": True,
            "rowHeight": 32, "headerHeight": 34, "domLayout": "autoHeight",
            "suppressHorizontalScroll": False}


def prices(data: SharingData, rows: list[dict] | None, default) -> list[float | None]:
    """Price column (Kč/kWh) in destination order; empty cells take ``default``."""
    by_ean = {r.get("ean"): number(r.get("price")) for r in rows or []}
    fallback = number(default)
    out = []
    for e in data.dest_eans:
        v = by_ean.get(e)
        v = fallback if v is None else v
        out.append(None if v is None else max(0.0, v))
    return out


def feed_ins(data: SharingData, src_rows: list[dict] | None, default) -> list[float | None]:
    """Feed-in price (Kč/kWh) per producer in report order (producers grid); empty cells
    take ``default``."""
    typed = {r.get("ean"): number(r.get("price")) for r in src_rows or []}
    fallback = number(default)
    out = []
    for e in data.source_eans:
        v = typed.get(e)
        v = fallback if v is None else v
        out.append(None if v is None else max(0.0, v))
    return out


def costs(data: SharingData, src_rows: list[dict] | None, default) -> list[float]:
    """Production cost (Kč/kWh) per producer in report order, the ceiling of the income of
    a producer without a licence: the producers grid's Cost column, an empty cell takes
    ``default``; NaN = no ceiling (a producer with a licence)."""
    typed = {r.get("ean"): number(r.get("cost")) for r in src_rows or []}
    fallback = number(default)
    out = []
    for e in data.source_eans:
        v = typed.get(e)
        v = fallback if v is None else v
        out.append(float("nan") if v is None else max(0.0, v))
    return out


def reserve(value) -> float:
    """Reserve for sale, percent input -> fraction 0..1."""
    return min(max(number(value) or 0.0, 0.0), 100.0) / 100


def pct_key(x: float) -> float:
    """A key fraction as shown in the grid: percent with two decimals."""
    return round(x * 100, 2)


def key_only_edit() -> bool:
    """True when the callback fired only because a key or price cell was edited in one
    of the grids (names and selection unchanged): the figures need not be redrawn."""
    edits = {f"{g}.cellValueChanged" for g in GRIDS}
    trig = set(ctx.triggered_prop_ids or {})
    if not trig or not trig <= edits:
        return False
    for item in ctx.triggered or []:
        changes = item.get("value")
        changes = changes if isinstance(changes, list) else [changes or {}]
        if any((c or {}).get("colId") == "name" for c in changes):
            return False
    return True


# ---------------------------------------------------------------------------
# Grid definition
# ---------------------------------------------------------------------------


def _name_column(lang: str) -> dict:
    # the language comes from the browser and ends up in grid code: only a known one
    lang = lang if lang in LANGS else "cs"
    return {"field": "name", "headerName": t("col_name", lang), "editable": True, "flex": 1,
            "minWidth": 84,
            "valueFormatter": {"function": f"params.value || params.data.default_{lang}"},
            "cellClassRules": {"muted-name": "!params.value"},
            "cellStyle": {"function": "({borderLeft: '6px solid ' + params.data.colour})"}}


_TAIL_COLUMN = {"field": "tail", "headerName": "EAN", "width": 48, "cellClass": "mono-cell"}


def _number_column(field: str, header: str, editable: bool, width: int, lang: str,
                   negative: bool = False, **extra) -> dict:
    dec = decimal_char(lang)
    # typed as text, so a decimal comma works in every browser locale (the number editor
    # drops it: "1,1" became 11); anything that is not a number keeps the old value, and
    # so does a negative one unless ``negative`` (keys: kept and reported as an error).
    # Grid functions are expressions without globals (no String, Math, isNaN).
    num = "(+((params.newValue + '').trim().replace(',', '.')))"
    ok = f"{num} === {num}" if negative else f"{num} === {num} && {num} >= 0"
    return {"field": field, "headerName": header, "editable": editable, "width": width,
            "type": "rightAligned", "cellEditor": "agTextCellEditor",
            "valueParser": {"function":
                            f"(params.newValue == null || (params.newValue + '').trim() === '') ? null"
                            f" : ({ok} ? {num} : params.oldValue)"},
            "valueFormatter": {"function":
                               f"params.value == null ? '' : (params.value + '').replace('.', '{dec}')"},
            **extra}


def columns(lang: str, editable: bool, pool: bool = False, prices: bool = True) -> list[dict]:
    """Grid columns; formatters depend on the language (decimal comma, default names).
    Keys and prices are editable only for an all report. With several producers
    (``pool``) the key column shows the pool's key, made of the keys per producer
    (typed in their own grid), and cannot be edited here. ``prices``: the price column
    shows (on the tabs that use the prices; hidden it keeps what was typed)."""
    key = (_number_column("key", t("key_pool_col", lang), False, 64, lang, negative=True,
                          headerTooltip=t("key_pool_tip", lang))
           if pool else
           _number_column("key", t("keys", lang), editable, 64, lang, negative=True,
                          tooltipField="range",
                          cellClassRules={"key-warn": "params.data.warn",
                                          "key-bad": "params.value != null && params.value < 0"}))
    return [
        _name_column(lang),
        _TAIL_COLUMN,
        key,
        _number_column("price", t("price_col", lang), editable, 58, lang,
                       headerTooltip=t("price_col_tip", lang), hide=not prices),
    ]


def rows(data: SharingData) -> list[dict]:
    cmap = colour_map(data, top_dests(data.frame, data))
    default = {lg: default_names(data, lg) for lg in LANGS}
    return [{"ean": e, "tail": tail(e), "name": "",
             **{f"default_{lg}": default[lg][e] for lg in LANGS},
             "colour": cmap[e], "key": None, "range": "", "warn": False, "price": None}
            for e in data.dest_eans]


def producer_columns(lang: str, prices: bool = True) -> list[dict]:
    """Producers grid: name, EAN, feed-in price (typed like the members' keys and prices;
    shown on the tabs that use the prices)."""
    return [
        _name_column(lang),
        _TAIL_COLUMN,
        _number_column("price", t("feed_col", lang), True, 64, lang,
                       headerTooltip=t("feed_tip", lang), hide=not prices),
        _number_column("cost", t("cost_col", lang), True, 64, lang,
                       headerTooltip=t("cost_tip", lang), hide=not prices),
    ]


def producer_rows(data: SharingData) -> list[dict]:
    default = {lg: default_names(data, lg) for lg in LANGS}
    return [{"ean": e, "tail": tail(e), "name": "",
             **{f"default_{lg}": default[lg][e] for lg in LANGS},
             "colour": "#339933", "price": None, "cost": None}
            for e in data.source_eans]


def producer_options() -> dict:
    return {"singleClickEdit": True, "stopEditingWhenCellsLoseFocus": True,
            "tooltipShowDelay": 250, "rowHeight": 32, "headerHeight": 30,
            "domLayout": "autoHeight"}


def options(many: bool) -> dict:
    return {
        "rowSelection": {"mode": "multiRow", "enableClickSelection": False},
        # the tick column as narrow as its checkbox: the whole grid fits the panel
        "selectionColumnDef": {"width": 34, "minWidth": 34, "maxWidth": 34},
        "singleClickEdit": True, "stopEditingWhenCellsLoseFocus": True,
        "tooltipShowDelay": 250, "rowHeight": 32, "headerHeight": 30,
        "domLayout": "normal" if many else "autoHeight",
    }
