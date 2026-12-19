"""Pure, scenario-only Profit Radar arithmetic for Wildberries and Ozon.

No rate or fee is inferred from the marketplace. Costs labelled per sale are
net per completed order, so return losses and failed fulfilment must be
allocated separately without counting either one twice. All quantities are
units in one lot, and the profit scenario assumes full lot sell-through.
"""
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, localcontext
from urllib.parse import urlsplit


MARKETPLACES = {"wildberries", "ozon"}
LOT_COSTS = (
    "china_delivery", "international_delivery", "customs_duty",
    "import_taxes_nonrecoverable", "import_taxes_recoverable_cash",
    "certification", "labeling", "packaging", "other_lot",
)
SALE_COSTS = (
    "storage", "domestic_logistics", "advertising", "taxes_fixed",
    "returns_net", "other_per_sale",
)
PERCENT_COSTS = ("commission_pct", "tax_pct")
CASH_COSTS = ("fixed_launch", "reserve")
REQUIRED_COSTS = LOT_COSTS + SALE_COSTS + PERCENT_COSTS + CASH_COSTS
_CENT = Decimal("0.01")
_CAP = Decimal("1000000000000")
_WORD_LIMIT = 500


def _obj(value, path):
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected an object")
    return value


def _num(value, path, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError(f"{path}: expected a decimal number")
    try:
        n = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{path}: expected a decimal number") from exc
    if not n.is_finite() or not 0 <= n <= _CAP or n.as_tuple().exponent < -12:
        raise ValueError(f"{path}: expected a finite number from 0 to 10^12 with at most 12 decimal places")
    if positive and n == 0:
        raise ValueError(f"{path}: expected a number above zero")
    return abs(n) if n == 0 else n


def _date(value, path):
    if not isinstance(value, str):
        raise ValueError(f"{path}: expected a YYYY-MM-DD date")
    try:
        d = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{path}: expected a YYYY-MM-DD date") from exc
    if d.isoformat() != value:
        raise ValueError(f"{path}: expected a YYYY-MM-DD date")
    return d


def _source(value, path):
    if not isinstance(value, str) or not value.strip() or len(value) > 2048 or any(ord(c) < 33 for c in value):
        raise ValueError(f"{path}: expected a public HTTPS source URL")
    try:
        u = urlsplit(value)
        if u.scheme != "https" or not u.hostname or u.username or u.password:
            raise ValueError
    except ValueError as exc:
        raise ValueError(f"{path}: expected a public HTTPS source URL") from exc
    return u


def _money(n, round_to=ROUND_HALF_UP):
    rounded = n.quantize(_CENT, rounding=round_to)
    return format(abs(rounded) if rounded == 0 else rounded, ".2f")


def _number_as_text(n):
    return format(n, "f")


def _fx(dataset, day):
    if dataset is None:
        return None, None
    d = _obj(dataset, "fx")
    if (d.get("currency"), d.get("base_currency"), d.get("status")) != ("CNY", "RUB", "ok"):
        raise ValueError("fx: expected the project's official CNY/RUB snapshot marked ok")
    documented_source = _source(d.get("source"), "fx.source")
    if documented_source.hostname not in {"cbr.ru", "www.cbr.ru"}:
        raise ValueError("fx.source: must identify a Bank of Russia source")
    effective = _date(d.get("effective_date"), "fx.effective_date")
    if day is not None and effective > day:
        raise ValueError("fx.effective_date: FX observation is later than the scenario date")
    rate = _num(d.get("rate_rub_per_cny"), "fx.rate_rub_per_cny", positive=True)
    metadata = {
        "rate_rub_per_cny": _number_as_text(rate),
        "effective_date": effective.isoformat(),
        "source_url": d["source"],
    }
    return rate, metadata


def _evidence(raw, path, day, *, positive=False):
    if raw is None:
        return None, None, [path]
    e = _obj(raw, path)
    if set(e)-{"value","kind","source_url","source_ref","observed_at","note"}:
        raise ValueError(f"{path}: unexpected evidence fields")
    if e.get("value") is None:
        return None, None, [path]
    value = _num(e["value"], path + ".value", positive=positive)
    kind = e.get("kind")
    if kind is None:
        return None, None, [path + ".kind"]
    if not isinstance(kind, str) or kind not in {"confirmed", "assumption"}:
        raise ValueError(f"{path}.kind: expected confirmed or assumption")
    meta = {"value": _number_as_text(value)}
    missing = []
    note = e.get("note")
    if note is not None and (not isinstance(note, str) or len(note) > _WORD_LIMIT):
        raise ValueError(f"{path}.note: expected a note of at most {_WORD_LIMIT} characters")
    if kind == "confirmed":
        if e.get("source_url") is None and e.get("source_ref") is None:
            missing.append(path + ".source_url_or_ref")
        if e.get("source_url") is not None:
            _source(e["source_url"], path + ".source_url")
            meta["source_url"] = e["source_url"]
        if e.get("source_ref") is not None:
            ref = e["source_ref"]
            if not isinstance(ref, str) or not ref.strip() or len(ref) > 160 or any(ord(c)<32 for c in ref):
                raise ValueError(f"{path}.source_ref: expected a document identifier of at most 160 characters")
            meta["source_ref"] = ref.strip()
        if e.get("observed_at") is None:
            missing.append(path + ".observed_at")
        else:
            observed = _date(e["observed_at"], path + ".observed_at")
            if day is not None and observed > day:
                raise ValueError(f"{path}.observed_at: observation is later than the scenario date")
            meta["observed_at"] = observed.isoformat()
    elif not note or not note.strip():
        missing.append(path + ".note")
    if note and note.strip():
        meta["note"] = note.strip()
    if missing:
        return None, None, missing
    return value, {"kind": kind, **meta}, []


def calculate(case, fx, target_margin_pct=0):
    """Return one JSON-compatible scenario or incomplete evidence state."""
    case = _obj(case, "case")
    identifier = case.get("id")
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("id: expected a nonempty string")
    market = case.get("marketplace")
    if not isinstance(market, str) or market not in MARKETPLACES:
        raise ValueError("marketplace: expected wildberries or ozon")
    target = _num(target_margin_pct, "target_margin_pct")
    if target >= 100:
        raise ValueError("target_margin_pct: expected a target below 100")
    day = case.get("as_of")
    quantity = case.get("quantity")
    missing = []
    if day is None:
        missing.append("as_of")
    else:
        day = _date(day, "as_of")
    if quantity is None:
        missing.append("quantity")
    else:
        quantity = _num(quantity, "quantity", positive=True)
        if quantity % 1:
            raise ValueError("quantity: expected a whole number")
        quantity = int(quantity)
    costs = {} if case.get("costs") is None else _obj(case["costs"], "costs")
    extra = set(costs).difference(REQUIRED_COSTS)
    if extra:
        raise ValueError(f"costs: unrecognized fields: {', '.join(sorted(extra))}")

    rate, fx_meta = _fx(fx, day)
    if rate is None:
        missing.append("fx")
    confirmed, assumptions, values = {}, {}, {}
    for key in ("purchase_cny", "sale_rub", *REQUIRED_COSTS):
        top_level = key in {"purchase_cny", "sale_rub"}
        path = key if top_level else f"costs.{key}"
        value, e, gaps = _evidence((case if top_level else costs).get(key), path, day, positive=top_level)
        missing.extend(gaps)
        if e:
            values[key] = value
            (confirmed if e["kind"] == "confirmed" else assumptions)[path] = e

    notes = [
        "Scenario only: assumes the entire lot sells at the entered retail price; does not forecast sales.",
        "Percentage fees and taxes are entered against gross retail revenue; fixed taxes and net returns are entered per completed order.",
        "Returns allowance must already include net reverse freight, non-reimbursed costs and write-offs without double counting.",
        "Recoverable import taxes are not an expense but are included in upfront cash until reimbursed. Reserve is cash, not an expense.",
        "CBR reference exchange rate is not the supplier settlement rate.",
    ]
    warnings = []
    if day and fx_meta and (day - _date(fx_meta["effective_date"], "fx.effective_date")).days > 7:
        warnings.append("cny_fx_older_than_7_days")
    if day:
        for path, e in confirmed.items():
            if path in {"sale_rub", "purchase_cny"} and (day - _date(e["observed_at"], path)).days > 7:
                warnings.append(path + "_observation_older_than_7_days")
    result = {
        "id": identifier, "marketplace": market, "as_of": day.isoformat() if day else None,
        "quantity": quantity, "status": "needs_inputs" if missing else "scenario",
        "missing": sorted(missing),
        "basis": {
            "confirmed": confirmed, "assumptions": assumptions, "fx": fx_meta,
            "assumptions_note": notes, "warnings": warnings,
            "full_lot_sell_through": True, "target_margin_pct": _number_as_text(target),
        },
        "metrics": None,
    }
    if missing:
        return result

    with localcontext() as ctx:
        # Keep precision beyond the 12-decimal input limit throughout arithmetic.
        ctx.prec = 100
        sale = values["sale_rub"]
        purchase = values["purchase_cny"]
        fees_rate = sum(values[k] for k in PERCENT_COSTS) / 100
        if fees_rate >= 1:
            raise ValueError("costs: combined commission and tax percentages must be below 100")

        goods_lot = purchase * rate * quantity
        import_cash = values["import_taxes_recoverable_cash"]
        batch_expenses = sum(values[k] for k in LOT_COSTS) - import_cash
        landed = goods_lot + batch_expenses
        landed_unit = landed / quantity
        per_sale_fixed = sum(values[k] for k in SALE_COSTS)
        variable = per_sale_fixed + sale * fees_rate
        net_sale = sale - variable
        contribution_lot = net_sale * quantity - landed
        contribution = contribution_lot / quantity
        fixed_launch = values["fixed_launch"]
        reserve = values["reserve"]

        profit_lot = contribution_lot - fixed_launch
        profit_unit = profit_lot / quantity
        committed_cash = landed + import_cash + fixed_launch
        startup = committed_cash + reserve
        break_even_price = (landed + per_sale_fixed * quantity + fixed_launch) / (quantity * (1 - fees_rate))
        break_even_units = int((fixed_launch * quantity / contribution_lot).to_integral_value(rounding=ROUND_CEILING)) if contribution_lot > 0 else None
        cash_payback_units = int((committed_cash / net_sale).to_integral_value(rounding=ROUND_CEILING)) if net_sale > 0 else None
        max_purchase = ((sale * (1 - fees_rate - target / 100) - per_sale_fixed) * quantity -
                        batch_expenses - fixed_launch) / (rate * quantity)
        if max_purchase <= 0:
            warnings.append("target_margin_unavailable_at_positive_purchase_price")
        result["metrics"] = {
            "purchase_unit_cny": _number_as_text(purchase),
            "purchase_unit_rub": _money(purchase * rate),
            "goods_lot_rub": _money(goods_lot),
            "landed_lot_rub": _money(landed),
            "landed_per_unit_rub": _money(landed_unit),
            "sale_variable_per_unit_rub": _money(variable),
            "sale_unit_contribution_rub": _money(contribution),
            "profit_per_unit_rub": _money(profit_unit),
            "profit_lot_rub": _money(profit_lot),
            "margin_pct": _money(profit_lot * 100 / (sale * quantity)),
            "startup_capital_rub": _money(startup, ROUND_CEILING),
            "committed_cash_rub": _money(committed_cash, ROUND_CEILING),
            "startup_excluding_goods_rub_exact": _number_as_text(startup - goods_lot),
            "target_margin_met": profit_lot * 100 >= target * sale * quantity,
            "roi_pct": _money(profit_lot * 100 / startup),
            "break_even_price_rub": _money(break_even_price, ROUND_CEILING),
            "break_even_units": break_even_units,
            "break_even_within_lot": break_even_units is not None and break_even_units <= quantity,
            "cash_payback_units_before_tax_refund": cash_payback_units,
            "cash_payback_within_lot": cash_payback_units is not None and cash_payback_units <= quantity,
            "max_purchase_cny_for_target_margin": None if max_purchase < 0 else _money(max_purchase, ROUND_FLOOR),
            "target_margin_pct": _number_as_text(target),
        }
        return result
