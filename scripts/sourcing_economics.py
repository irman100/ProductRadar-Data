#!/usr/bin/env python3
"""Scenario-only China sourcing economics; does not determine legal tax rates.

Money inputs are in RUB unless the supplier quote says otherwise. Import costs
are for the whole lot; sales costs (including returns) are per completed order.
A return allowance must already include net reverse freight, unrecovered
goods and unreimbursed costs of failed orders, without counting costs twice.
Operating reserve is cash, not an expense. No sales volume is inferred.
"""
from argparse import ArgumentParser
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_HALF_UP, localcontext
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit

DEFAULT_FX = Path(__file__).resolve().parents[1] / "data/market/cny_rub.json"
IMPORT_KEYS = (
    "international_freight", "insurance", "customs_duty",
    "nonrecoverable_import_taxes", "recoverable_import_taxes_cash", "brokerage",
    "certification", "domestic_inbound", "other",
)
SELL_KEYS = ("fulfillment", "advertising", "returns", "taxes", "other")
RATE_KEYS = ("commission", "taxes")
MATCH = {"exact_verified", "close_analogue", "unverified"}
SALE_BASIS = {"observed_unconditional", "observed_conditional", "assumption"}
QUOTE_BASIS = {"published_tier", "supplier_quote", "assumption"}
TWO = Decimal("0.01")


def obj(value, field):
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def dec(value, field):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError(f"{field} must be a non-negative number")
    try:
        n = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{field} must be a non-negative number") from exc
    if not n.is_finite() or not 0 <= n <= Decimal("1000000000000"):
        raise ValueError(f"{field} must be a finite non-negative number ≤ 10^12")
    if n.as_tuple().exponent < -12:
        raise ValueError(f"{field} may have at most 12 decimal places")
    return n


def positive(value, field):
    n = dec(value, field)
    if n <= 0:
        raise ValueError(f"{field} must be positive")
    return n


def whole(value, field):
    n = positive(value, field)
    if n != n.to_integral_value():
        raise ValueError(f"{field} must be a positive whole number")
    return int(n)


def day(raw, field):
    if not isinstance(raw, str):
        raise ValueError(f"{field} must be YYYY-MM-DD")
    try:
        dt = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{field} must be YYYY-MM-DD") from exc
    if dt.isoformat() != raw:
        raise ValueError(f"{field} must be YYYY-MM-DD")
    return dt


def source(raw, field):
    try:
        u = urlsplit(raw)
        if u.scheme != "https" or not u.hostname or u.username or u.password:
            raise ValueError
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError(f"{field} must be an HTTPS source URL") from exc
    return raw


def money(n, rounding=ROUND_HALF_UP):
    return str(n.quantize(TWO, rounding=rounding)) if n is not None else None


def ceil_positive(n):
    return int(n.to_integral_value(rounding=ROUND_CEILING))


def check_fx(currency, quote, cny_fx, as_of):
    if currency == "RUB":
        return Decimal(1), {"currency": "RUB", "effective_date": None, "source_url": None, "rate": "1"}, None
    if currency == "CNY":
        fx = obj(cny_fx, "CNY rate")
        if (fx.get("currency"), fx.get("base_currency"), fx.get("status")) != ("CNY", "RUB", "ok"):
            raise ValueError("official CNY/RUB rate dataset is not marked ok")
        rate = positive(fx.get("rate_rub_per_cny"), "rate_rub_per_cny")
        url = source(fx.get("source"), "CNY source")
        if urlsplit(url).hostname not in {"cbr.ru", "www.cbr.ru"}:
            raise ValueError("CNY rate must identify a Bank of Russia source")
    elif currency in {"USD", "EUR"}:
        fx = obj(quote.get("fx"), "quote.fx")
        if fx.get("currency") != currency or fx.get("base_currency") != "RUB":
            raise ValueError("quote.fx currencies must match the quote; CNY cannot convert USD/EUR")
        rate = positive(fx.get("rate_rub_per_unit"), "quote.fx.rate_rub_per_unit")
        url = source(fx.get("source_url"), "quote.fx.source_url")
    else:
        raise ValueError("quote.currency must be CNY, USD, EUR or RUB")
    effective = day(fx.get("effective_date"), "FX effective_date")
    lag = (as_of - effective).days
    if lag < 0:
        raise ValueError("FX date is later than scenario as_of")
    stale = "FX is more than seven days before the scenario date; refresh the rate before using this for screening." if lag > 7 else None
    return rate, {"currency": currency, "effective_date": effective.isoformat(), "source_url": url, "rate": str(rate)}, stale


def required(scenario, field, keys):
    result = []
    value = scenario.get(field)
    if value is None:
        return [f"{field}.{k}" for k in keys]
    group = obj(value, field)
    return [f"{field}.{k}" for k in keys if group.get(k) is None]


def calculate(input_data, cny_fx=None):
    s = obj(input_data, "scenario")
    ident = s.get("id")
    if not isinstance(ident, str) or not ident.strip():
        raise ValueError("scenario.id is required")
    missing = [k for k in ("as_of", "quantity", "fixed_launch_rub", "operating_reserve_rub") if s.get(k) is None]
    missing += required(s, "quote", ("currency", "unit_price", "moq", "quantity_min", "observed_at",
                                    "source_url", "match_status", "price_basis"))
    missing += required(s, "sale", ("price_rub", "price_basis"))
    missing += required(s, "import_lot_rub", IMPORT_KEYS)
    missing += required(s, "selling_per_unit_rub", SELL_KEYS)
    missing += required(s, "selling_percent", RATE_KEYS)
    quote = s.get("quote") or {}
    sale = s.get("sale") or {}
    if "quantity_max" not in quote:
        missing.append("quote.quantity_max (set null only for an explicitly open-ended tier)")
    if quote.get("currency") == "CNY" and cny_fx is None:
        missing.append("official CNY rate")
    if quote.get("currency") in {"USD", "EUR"}:
        missing += ["quote." + k for k in required(quote, "fx", ("currency", "base_currency", "rate_rub_per_unit", "effective_date", "source_url"))]
    if sale.get("price_basis") in {"observed_unconditional", "observed_conditional"}:
        missing += [f"sale.{k}" for k in ("source_url", "observed_at") if sale.get(k) is None]
    if missing:
        return {"id": ident, "status": "needs_inputs", "missing": sorted(missing), "metrics": None}

    as_of = day(s["as_of"], "as_of")
    quote_date = day(quote["observed_at"], "quote.observed_at")
    quote_age = (as_of - quote_date).days
    if quote_age < 0:
        raise ValueError("quote date is later than scenario as_of")
    quote_url = source(quote["source_url"], "quote.source_url")
    sale_url = source(sale["source_url"], "sale.source_url") if sale.get("source_url") else None
    sale_date = day(sale["observed_at"], "sale.observed_at") if sale.get("observed_at") is not None else None
    sale_age = (as_of - sale_date).days if sale_date is not None else None
    if sale_age is not None and sale_age < 0:
        raise ValueError("sale observation is later than scenario as_of")
    if quote["match_status"] not in MATCH or sale["price_basis"] not in SALE_BASIS or quote["price_basis"] not in QUOTE_BASIS:
        raise ValueError("invalid match_status or price_basis")
    qty = whole(s["quantity"], "quantity")
    lower = max(whole(quote["quantity_min"], "quote.quantity_min"), whole(quote["moq"], "quote.moq"))
    upper = None if quote["quantity_max"] is None else whole(quote["quantity_max"], "quote.quantity_max")
    if qty < lower or upper is not None and qty > upper:
        raise ValueError("quantity outside the quoted tier or below the MOQ")

    with localcontext() as ctx:
        ctx.prec = 64
        fx, fx_meta, fx_warning = check_fx(quote["currency"], quote, cny_fx, as_of)
        supplier = positive(quote["unit_price"], "quote.unit_price")
        selling = positive(sale["price_rub"], "sale.price_rub")
        imp = {k: dec(s["import_lot_rub"][k], f"import_lot_rub.{k}") for k in IMPORT_KEYS}
        sell = {k: dec(s["selling_per_unit_rub"][k], f"selling_per_unit_rub.{k}") for k in SELL_KEYS}
        rates = {k: dec(s["selling_percent"][k], f"selling_percent.{k}") for k in RATE_KEYS}
        rate = sum(rates.values()) / 100
        if rate >= 1:
            raise ValueError("combined selling_percent must be below 100")
        if not isinstance(s.get("returns_basis"), str) or not s["returns_basis"].strip():
            return {"id": ident, "status": "needs_inputs", "missing": ["returns_basis (explain even an explicit zero)"], "metrics": None}
        fixed = dec(s["fixed_launch_rub"], "fixed_launch_rub")
        reserve = dec(s["operating_reserve_rub"], "operating_reserve_rub")
        goods = supplier * fx * qty
        tax_float = imp["recoverable_import_taxes_cash"]
        landed = goods + sum(imp.values()) - tax_float
        landed_unit = landed / qty
        variable_sell = sum(sell.values()) + selling * rate
        proceeds = selling - variable_sell
        contribution = proceeds - landed_unit
        full_lot_profit = contribution * qty - fixed
        cash_committed = landed + tax_float + fixed
        startup = cash_committed + reserve
        break_even_units = ceil_positive(fixed / contribution) if contribution > 0 else None
        cash_payback_units = ceil_positive(cash_committed / proceeds) if proceeds > 0 else None
        if break_even_units is not None and break_even_units > qty:
            break_even_status = "beyond_lot"
        elif break_even_units is None:
            break_even_status = "no_positive_unit_contribution"
        else:
            break_even_status = "within_lot"
        warnings = [w for w in (
            fx_warning,
            "Supplier price observation is more than seven days old." if quote_age > 7 else None,
            "Retail price observation is more than seven days old." if sale_age is not None and sale_age > 7 else None,
            "Chinese item is not verified as the exact variant." if quote["match_status"] != "exact_verified" else None,
            "Retail comparison is conditional or assumed, not a confirmed unconditional price." if sale["price_basis"] != "observed_unconditional" else None,
            "Supplier price is an assumption." if quote["price_basis"] == "assumption" else None,
        ) if w]
        return {
            "id": ident, "status": "scenario_only", "as_of": as_of.isoformat(), "quantity": qty,
            "fx": fx_meta,
            "evidence": {"quote_source_url": quote_url, "quote_observed_at": quote_date.isoformat(),
                         "quote_price_basis": quote["price_basis"], "match_status": quote["match_status"],
                         "sale_source_url": sale_url, "sale_observed_at": sale_date.isoformat() if sale_date else None,
                         "sale_price_basis": sale["price_basis"]},
            "warnings": warnings, "metrics": {
                "supplier_unit_rub": money(supplier * fx), "goods_lot_rub": money(goods),
                "landed_lot_rub": money(landed), "landed_unit_rub": money(landed_unit),
                "sales_variable_unit_rub": money(variable_sell), "unit_contribution_rub": money(contribution),
                "full_lot_profit_rub": money(full_lot_profit), "fully_loaded_profit_unit_rub": money(full_lot_profit / qty),
                "full_lot_margin_pct": money(full_lot_profit * 100 / (selling * qty)),
                "startup_capital_rub": money(startup, ROUND_CEILING), "cash_committed_rub": money(cash_committed, ROUND_CEILING),
                "recoverable_import_tax_cash_rub": money(tax_float), "operating_reserve_rub": money(reserve),
                "break_even_price_rub": money((landed_unit + sum(sell.values()) + fixed / qty) / (1 - rate), ROUND_CEILING),
                "break_even_units": break_even_units, "break_even_status": break_even_status,
                "cash_payback_units_before_tax_refund": cash_payback_units,
                "cash_payback_within_lot": cash_payback_units <= qty if cash_payback_units is not None else False,
            },
            "notice": "Scenario assumes all units sell for stated price. Returns input is a net allowance per completed sale; startup includes a user-entered operating reserve. No buyer demand, tax rate, product legality or return behavior is inferred.",
        }


def rank(input_data, cny_fx=None):
    p = obj(input_data, "portfolio")
    budget = positive(p.get("budget_rub"), "budget_rub")
    scenarios = p.get("scenarios")
    if not isinstance(scenarios, list):
        raise ValueError("scenarios must be a list")
    buckets = {k: [] for k in ("screening", "watchlist", "over_budget", "negative_or_zero_profit", "needs_inputs")}
    seen = set()
    for s in scenarios:
        result = calculate(s, cny_fx)
        ident = result["id"]
        if ident in seen:
            raise ValueError(f"duplicate scenario id: {ident}")
        seen.add(ident)
        m = result["metrics"]
        if not m:
            bucket = "needs_inputs"
        else:
            startup = Decimal(m["startup_capital_rub"])
            profit = Decimal(m["full_lot_profit_rub"])
            result["profit_to_startup_pct"] = money(profit * 100 / startup)
            if startup > budget:
                bucket = "over_budget"
            elif profit <= 0:
                bucket = "negative_or_zero_profit"
            elif result["warnings"]:
                bucket = "watchlist"
            else:
                bucket = "screening"
        buckets[bucket].append(result)
    for k in ("screening", "watchlist", "over_budget", "negative_or_zero_profit"):
        buckets[k].sort(key=lambda s: (-Decimal(s["profit_to_startup_pct"]), Decimal(s["metrics"]["startup_capital_rub"]), s["id"]))
    return {"budget_rub": money(budget), **buckets,
            "notice": "Each candidate is compared separately to budget; this is not a portfolio allocation or a recommendation to purchase."}


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), parse_float=Decimal)


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("calculate", "rank"))
    parser.add_argument("input", type=Path)
    parser.add_argument("--fx", type=Path, default=DEFAULT_FX, help="dated official CNY/RUB JSON")
    args = parser.parse_args(argv)
    try:
        fx = read(args.fx) if args.fx.exists() else None
        result = (calculate if args.action == "calculate" else rank)(read(args.input), fx)
        sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8"))
    except (ValueError, TypeError, OSError, ArithmeticError) as exc:
        print(f"Sourcing: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
