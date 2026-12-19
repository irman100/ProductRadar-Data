/* Scenario-only browser calculator. No network, storage or account access. */
(function (scope) {
  "use strict";
  const imports = [
    ["international_freight", "Международная доставка"], ["insurance", "Страхование"],
    ["customs_duty", "Таможенные пошлины"], ["nonrecoverable_import_taxes", "Невозмещаемые налоги при ввозе"],
    ["recoverable_import_taxes_cash", "Возмещаемые платежи при ввозе"],
    ["brokerage", "Брокер и оформление"], ["certification", "Сертификация"],
    ["domestic_inbound", "Доставка до склада в России"], ["other", "Другие расходы партии"]
  ];
  const selling = [
    ["fulfillment", "Фулфилмент и доставка до покупателя"], ["advertising", "Реклама"],
    ["returns", "Возвраты: чистый расход"], ["taxes", "Налоги: фиксированная часть"],
    ["other", "Другие расходы продажи"]
  ];
  const rates = [["commission", "Комиссия маркетплейса, %"], ["taxes", "Налог с выручки, %"]];
  const currencies = ["CNY", "USD", "EUR", "RUB"];
  const has = (obj, key) => Object.prototype.hasOwnProperty.call(obj ?? {}, key);
  const fraction = (n, d = 1n) => ({n, d});
  // Exact decimal arithmetic until display rounding. Caps also bound input work.
  function decimal(raw) {
    if (!["string", "number"].includes(typeof raw) || (typeof raw === "number" && !Number.isFinite(raw))) return null;
    const value = String(raw).trim().replace(",", ".");
    if (!/^\d{1,13}(?:\.\d{1,12})?$/.test(value)) return null;
    const [int, frac = ""] = value.split(".");
    const d = 10n ** BigInt(frac.length);
    const n = BigInt(int + frac);
    return n <= 1000000000000n * d ? fraction(n, d) : null;
  }
  const add = (a, b) => fraction(a.n * b.d + b.n * a.d, a.d * b.d);
  const sub = (a, b) => fraction(a.n * b.d - b.n * a.d, a.d * b.d);
  const mul = (a, b) => fraction(a.n * b.n, a.d * b.d);
  const div = (a, b) => fraction(a.n * b.d, a.d * b.n);
  const zero = fraction(0n), hundred = fraction(100n);
  const total = (a) => a.reduce(add, zero);
  const isInt = (v) => v && v.n > 0n && v.n % v.d === 0n;
  const validDate = (d) => typeof d === "string" && /^\d{4}-\d{2}-\d{2}$/.test(d) &&
    Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0, 10) === d;
  const numberOf = (v) => Number(v.n) / Number(v.d);
  const ceil = (v) => Number((v.n + v.d - 1n) / v.d);
  function printed(value, mode = "half") {
    const n = value.n * 100n;
    let cents = n / value.d;
    const rem = n % value.d;
    if (mode === "ceil" ? rem > 0n : (rem < 0n ? -rem : rem) * 2n >= value.d) {
      cents += n < 0n ? -1n : 1n;
    }
    const mag = cents < 0n ? -cents : cents;
    return (cents < 0n ? "-" : "") + (mag / 100n) + "." + String(mag % 100n).padStart(2, "0");
  }

  function resultFor(v = {}) {
    const missing = [], errors = [];
    function get(raw, label, {positive = false, integer = false} = {}) {
      if (raw === null || raw === undefined || (typeof raw === "string" && !raw.trim())) {
        missing.push(label); return null;
      }
      const n = decimal(raw);
      if (!n || (positive && n.n <= 0n) || (integer && !isInt(n))) {
        errors.push(label + ": " + (integer ? "нужно целое число больше нуля" : positive ? "нужно число больше нуля" : "нужно число от нуля"));
        return null;
      }
      return n;
    }
    const group = (keys, src) => Object.fromEntries(keys.map(([k, label]) => [k, get(src?.[k], label)]));
    const q = get(v.quantity, "Размер партии", {integer: true});
    const price = get(v.unitPrice, "Закупочная цена", {positive: true});
    const target = get(v.salePrice, "Предполагаемая цена продажи", {positive: true});
    const fixed = get(v.fixedLaunch, "Разовые расходы запуска");
    const reserve = get(v.reserve, "Оборотный резерв");
    if (typeof v.returnsBasis !== "string" || !v.returnsBasis.trim()) missing.push("Обоснование расхода на возвраты");
    if (!currencies.includes(v.currency)) missing.push("Валюта закупки");
    const fx = v.currency === "RUB" ? fraction(1n) : get(v.fxRate, "Курс в рублях", {positive: true});
    const imp = group(imports, v.imports);
    const costs = group(selling, v.selling);
    const percentages = group(rates, v.rates);
    const combined = percentages.commission && percentages.taxes ? add(percentages.commission, percentages.taxes) : null;
    if (combined && combined.n >= 100n * combined.d) errors.push("Сумма комиссии и налога с выручки должна быть меньше 100%.");
    if (q && v.tier) {
      const moq = decimal(v.tier.moq), low = decimal(v.tier.min), high = decimal(v.tier.max);
      if (!isInt(moq) || !isInt(low) || (v.tier.max !== null && !isInt(high))) errors.push("Границы цены партии не подтверждены.");
      else {
        const qty = numberOf(q);
        if (qty < Math.max(numberOf(moq), numberOf(low)) || (high && qty > numberOf(high))) errors.push("Партия не соответствует ценовому уровню или MOQ.");
      }
    }
    if (missing.length || errors.length) return {status: missing.length ? "needs_inputs" : "invalid", missing, errors, sku: v.sku ?? null, startupCapital: null};
    const comm = div(combined, hundred);
    const goods = mul(mul(price, fx), q);
    const landed = sub(add(goods, total(Object.values(imp))), imp.recoverable_import_taxes_cash);
    const landedUnit = div(landed, q);
    const unitSell = add(total(Object.values(costs)), mul(target, comm));
    const netProceeds = sub(target, unitSell);
    const contribution = sub(netProceeds, landedUnit);
    const profit = sub(mul(contribution, q), fixed);
    const upfront = total([landed, imp.recoverable_import_taxes_cash, fixed]);
    const startup = add(upfront, reserve);
    const breakEven = contribution.n > 0n ? ceil(div(fixed, contribution)) : null;
    const cashPayback = netProceeds.n > 0n ? ceil(div(upfront, netProceeds)) : null;
    const breakEvenPrice = div(total([landedUnit, total(Object.values(costs)), div(fixed, q)]), sub(fraction(1n), comm));
    const result = {
      status: "scenario_only", sku: v.sku ?? null, quantity: numberOf(q),
      goodsLot: printed(goods), landedLot: printed(landed), landedUnit: printed(landedUnit), variableUnit: printed(unitSell),
      contribution: printed(contribution), profitLot: printed(profit), profitUnit: printed(div(profit, q)),
      margin: printed(div(mul(profit, hundred), mul(target, q))),
      startupCapital: Number(printed(startup, "ceil")), startupCapitalExact: printed(startup, "ceil"),
      breakEvenPrice: printed(breakEvenPrice, "ceil"), breakEvenUnits: breakEven, cashPaybackUnits: cashPayback,
      breakEvenWithinLot: breakEven !== null && breakEven <= numberOf(q),
      cashPaybackWithinLot: cashPayback !== null && cashPayback <= numberOf(q)
    };
    return result;
  }

  function safeOffer(offer) {
    if (!offer || offer.evidence_kind !== "direct_public_page" || offer.price_evidence !== "public_listing" ||
        offer.price_kind !== "listed_tiers" || offer.moq_unit !== "piece" || !isInt(decimal(offer.moq)) || !validDate(offer.observed_at) ||
        offer.package?.not_usable || !["exact_variant_evidenced", "similar_configuration", "functional_analog"].includes(offer.match_status)) return [];
    if (!Array.isArray(offer.price_tiers)) return [];
    const provided = offer.price_tiers;
    const result = provided.map((t, i) => {
      if (!t || !has(t, "quantity_max") || !has(t, "quantity_min")) return null;
      const lo = decimal(t.quantity_min), hi = decimal(t.quantity_max), a = decimal(t.price_min), b = decimal(t.price_max);
      if (!isInt(lo) || (t.quantity_max !== null && !isInt(hi)) ||
          (t.quantity_max === null && i !== provided.length - 1) ||
          !a || !b || a.n <= 0n || a.n * b.d !== b.n * a.d || !currencies.includes(t.currency) || t.unit !== "piece") return null;
      const min = numberOf(lo), max = hi ? numberOf(hi) : null;
      const moq = numberOf(decimal(offer.moq));
      if (max !== null && Math.max(moq, min) > max) return null;
      return {min, max, moq, currency: t.currency, price: String(t.price_min).replace(",", ".")};
    });
    if (result.some((t) => !t)) return [];
    for (let i = 1; i < result.length; i++) {
      const prev = result[i-1], here = result[i];
      if (prev.max === null || here.min <= prev.max || here.currency !== prev.currency) return [];
    }
    return result;
  }

  function seedValues(product = {}, offer = null) {
    product ??= {};
    const wb = product.observation ?? product.wb ?? product;
    const sku = product.wb_sku ?? product.sku ?? wb.sku ?? null;
    const observed = wb.currency === "RUB" && Number.isSafeInteger(wb.price_minor) && wb.price_minor > 0 ? wb.price_minor / 100 : null;
    const tiers = safeOffer(offer);
    return {
      sku: typeof sku === "string" || typeof sku === "number" ? String(sku) : null,
      name: product.name ?? wb.name ?? null, observed, priceType: wb.price_type ?? null, offer,
      tiers, currency: tiers[0]?.currency ?? "CNY"
    };
  }

  function resolveRate(refs, currency) {
    if (currency === "RUB") return {rate: "1", date: null};
    if (!currencies.includes(currency)) return null;
    const root = refs?.reference_fx ?? refs;
    const datum = root?.[currency] ?? root?.[currency.toLowerCase()] ?? (currency === "CNY" && (root?.currency === "CNY" || has(root, "rate_rub_per_cny")) ? root : null);
    if (!datum || (datum.status && datum.status !== "ok") || (datum.currency && datum.currency !== currency) ||
        (datum.base_currency && datum.base_currency !== "RUB")) return null;
    const raw = datum.rate_rub_per_unit ?? (currency === "CNY" ? datum.rate_rub_per_cny : null);
    const amt = decimal(raw);
    const date = datum.effective_date;
    if (!amt || amt.n <= 0n || !validDate(date)) return null;
    try {
      const url = new URL(datum.source_url ?? datum.source);
      if (url.protocol !== "https:" || !["www.cbr.ru", "cbr.ru"].includes(url.hostname)) return null;
      return {rate: String(raw).replace(",", "."), date, source: url.href};
    } catch { return null; }
  }

  function mount(container, options = {}) {
    if (!container || !container.ownerDocument) throw new TypeError("Calculator container is required");
    const doc = container.ownerDocument;
    const el = (tag, text, cls) => {
      const node = doc.createElement(tag);
      if (text !== undefined) node.textContent = text;
      if (cls) node.className = cls;
      return node;
    };
    const seen = new Map(), change = options.onResult;
    const focusScope = el("div", undefined, "radar-calc");
    const heading = el("h2", "Калькулятор закупки");
    const intro = el("p", "Посчитайте сценарий для одной партии. Цены и прибыль не подтверждают будущие продажи. Неизвестные затраты оставьте пустыми, ноль указывайте только если расходов точно нет.", "radar-calc-note");
    const context = el("p", undefined, "radar-calc-context");
    const reference = el("p", undefined, "radar-calc-note");
    const form = el("form", undefined, "radar-calc-form");
    form.noValidate = true;
    const panel = el("div", undefined, "radar-calc-results");
    panel.setAttribute("aria-live", "polite");
    panel.setAttribute("aria-atomic", "true");
    const status = el("p", "Заполните исходные данные для расчёта.", "radar-calc-note");
    panel.append(status);
    focusScope.append(heading, intro, context, reference, form, panel);
    container.replaceChildren(focusScope);

    function fieldset(caption) {
      const fs = el("fieldset");
      fs.append(el("legend", caption));
      const grid = el("div", undefined, "radar-calc-grid");
      fs.append(grid); form.append(fs); return grid;
    }
    function field(place, name, label, choices = null, isCount = false) {
      const wrapper = el("label", undefined, "radar-calc-field");
      wrapper.append(el("span", label));
      const node = el(choices ? "select" : "input");
      node.name = name;
      if (choices) {
        for (const [value, title] of choices) {
          const option = el("option", title); option.value = value; node.append(option);
        }
      } else {
        node.type = "text";
        node.inputMode = name === "returnsBasis" ? "text" : isCount ? "numeric" : "decimal";
        node.maxLength = name === "returnsBasis" ? 280 : 28;
        node.placeholder = name === "returnsBasis" ? "Как получена сумма, в том числе 0" : "Не указано";
      }
      wrapper.append(node); place.append(wrapper); seen.set(name, node);
      return node;
    }
    const batch = fieldset("Партия и выручка");
    field(batch, "quantity", "Размер партии, единиц", null, true);
    field(batch, "currency", "Валюта закупки", currencies.map((c) => [c,c]));
    field(batch, "unitPrice", "Закупочная цена за единицу");
    field(batch, "fxRate", "Рублей за 1 единицу валюты");
    const fxNote = el("p", undefined, "radar-calc-note"); batch.append(fxNote);
    const tierNote = el("p", undefined, "radar-calc-note"); batch.append(tierNote);
    field(batch, "salePrice", "Предполагаемая цена продажи, ₽");
    const importGrid = fieldset("Ввоз и закупка · расходы на всю партию, ₽");
    for (const [k,label] of imports) field(importGrid, "i." + k, label);
    const sellGrid = fieldset("Продажа · расходы на один завершённый заказ");
    for (const [k,label] of selling) field(sellGrid, "s." + k, label + ", ₽");
    for (const [k,label] of rates) field(sellGrid, "r." + k, label);
    field(sellGrid, "returnsBasis", "Обоснование расхода на возвраты");
    sellGrid.append(el("p", "Включите обратную логистику, списания и другие невозмещённые расходы. Не дублируйте их в других строках.", "radar-calc-note"));
    const startupGrid = fieldset("Запуск · на всю партию, ₽");
    field(startupGrid, "fixedLaunch", "Разовые расходы запуска");
    field(startupGrid, "reserve", "Оборотный резерв");
    const actions = el("div", undefined, "radar-calc-actions");
    const submit = el("button", "Рассчитать"); submit.type = "submit";
    const manual = el("button", "Ввести свой сценарий", "radar-calc-secondary"); manual.type = "button";
    actions.append(submit, manual); form.append(actions);

    const fmt = new Intl.NumberFormat("ru-RU", {minimumFractionDigits: 2, maximumFractionDigits: 2});
    const countFmt = new Intl.NumberFormat("ru-RU");
    let source = seedValues(), tierMode = false, selectedTier = null, published = false;
    const get = (k) => seen.get(k).value;
    const set = (k, v) => { seen.get(k).value = v; };
    function clear(message = "Заполните исходные данные для расчёта.", invalidate = true) {
      panel.replaceChildren(el("p", message, "radar-calc-note"));
      if (published) {
        published = false;
        if (invalidate && typeof change === "function") change(null, {sku:source.sku});
      }
    }
    function rateUpdate() {
      const currency = get("currency"), fx = resolveRate(options.fx, currency);
      const n = seen.get("fxRate");
      n.readOnly = currency === "RUB" || currency === "CNY";
      set("fxRate", fx?.rate ?? "");
      fxNote.textContent = fx?.date ? "Справочный курс Банка России на " + fx.date + ". Курс оплаты может отличаться." :
        currency === "RUB" ? "Закупка в рублях: конвертация не нужна." :
        currency === "CNY" ? "Курс CNY не подтверждён: требуется официальный файл проекта." : "Введите подтверждённый курс этой валюты; курс CNY здесь не применяется.";
    }
    function tierUpdate() {
      selectedTier = null;
      if (!tierMode) return;
      const qty = decimal(get("quantity"));
      if (isInt(qty)) selectedTier = source.tiers.find(t => numberOf(qty) >= Math.max(t.moq, t.min) && (t.max === null || numberOf(qty) <= t.max)) ?? null;
      set("unitPrice", selectedTier?.price ?? "");
      tierNote.textContent = selectedTier ? "Опубликованная цена применима для " + countFmt.format(Math.max(selectedTier.moq,selectedTier.min)) +
        (selectedTier.max === null ? "+ шт." : "–" + countFmt.format(selectedTier.max) + " шт.") + " Это не котировка поставщика." :
        "Введите объём, который попадает в опубликованный ценовой диапазон (MOQ " + countFmt.format(source.tiers[0].moq) + " шт.).";
    }
    function mode(useTier) {
      tierMode = useTier;
      seen.get("unitPrice").readOnly = useTier;
      seen.get("currency").disabled = useTier;
      manual.hidden = !useTier;
      tierNote.textContent = "";
      tierUpdate();
    }
    function seed({product, offer} = {}) {
      const next = seedValues(product, offer);
      clear(undefined, next.sku === source.sku);
      source = next;
      form.reset();
      set("currency", source.currency);
      context.textContent = source.sku ? "Артикул WB " + source.sku + (source.name ? ": " + source.name : "") : "Ручной сценарий";
      const bits = [];
      if (source.observed !== null) bits.push("Ориентир WB: " + fmt.format(source.observed) + " ₽" + (source.priceType === "wb_wallet" ? " с WB Кошельком" : "") + ". Это не плановая цена продажи.");
      if (offer) {
        const match = ({
          exact_variant_evidenced: "Вариант сопоставлен.",
          similar_configuration: "Похожая комплектация, не точное совпадение.",
          functional_analog: "Функциональный аналог, не точное совпадение."
        })[offer.match_status];
        bits.push(source.tiers.length ?
          "Публичный оффер" + (offer.supplier_name ? " · " + offer.supplier_name : "") +
          (offer.observed_at ? " · " + offer.observed_at : "") + ". " + match + " Проверьте условия поставщика." :
          "Оффер не подставлен: цена, количество, единица или сопоставимость не установлены однозначно. Можно заполнить ручной сценарий.");
      }
      reference.textContent = bits.join(" ");
      mode(source.tiers.length > 0);
      rateUpdate();
      return source;
    }
    function formValues() {
      const values = {};
      for (const k of ["quantity", "currency", "unitPrice", "fxRate", "salePrice", "fixedLaunch", "reserve", "returnsBasis"]) values[k] = get(k);
      values.imports = Object.fromEntries(imports.map(([k]) => [k,get("i."+k)]));
      values.selling = Object.fromEntries(selling.map(([k]) => [k,get("s."+k)]));
      values.rates = Object.fromEntries(rates.map(([k]) => [k,get("r."+k)]));
      values.sku = source.sku; values.tier = selectedTier;
      return values;
    }
    function calculate() {
      const result = resultFor(formValues());
      if (result.status !== "scenario_only") {
        clear();
        panel.replaceChildren(el("strong", "Расчёт пока невозможен"));
        if (tierMode && !selectedTier && get("quantity")) panel.append(el("p","Размер партии не входит в опубликованные границы цены."));
        for (const [title, list] of [["Не заполнено", result.missing], ["Проверьте значения", result.errors]]) {
          if (!list.length) continue;
          panel.append(el("p", title + ": " + list.join(", ") + "."));
        }
        return result;
      }
      const money = (x) => fmt.format(Number(x)) + " ₽";
      const unit = (value, within) => value === null ? "Недостижима при этих условиях" : countFmt.format(value) + " шт." + (within ? "" : " · больше партии");
      const rows = [
        ["Полная себестоимость с ввозом", money(result.landedLot) + " / партия"], ["Себестоимость на складе", money(result.landedUnit) + " / шт."],
        ["Расходы на продажу", money(result.variableUnit) + " / шт."], ["Прибыль при продаже всей партии", money(result.profitLot)],
        ["Маржа при продаже всей партии", fmt.format(Number(result.margin)) + " %"], ["Нужный стартовый капитал", money(result.startupCapitalExact)],
        ["Цена безубыточности на всю партию", money(result.breakEvenPrice) + " / шт."], ["Безубыточность в штуках", unit(result.breakEvenUnits,result.breakEvenWithinLot)],
        ["Возврат вложенных денег до возмещения налогов", unit(result.cashPaybackUnits,result.cashPaybackWithinLot)]
      ];
      const dl = el("dl");
      for (const [label, value] of rows) {
        const box = el("div"); box.append(el("dt",label),el("dd",value)); dl.append(box);
      }
      panel.replaceChildren(el("strong","Расчёт сценария"),dl,el("p","Прибыль показана только при продаже всей партии по введённой цене. Возмещаемые налоги и резерв входят в стартовый капитал, но не уменьшают прибыль.","radar-calc-note"));
      published = true;
      if (typeof change === "function") change(result, {sku:source.sku});
      return result;
    }
    form.addEventListener("input", (event) => {
      clear("Ввод изменился. Пересчитайте сценарий.");
      if (event.target === seen.get("currency")) rateUpdate();
      if (event.target === seen.get("quantity")) tierUpdate();
    });
    form.addEventListener("submit", (event) => { event.preventDefault(); calculate(); });
    manual.addEventListener("click", () => {
      clear(); mode(false); set("unitPrice", ""); set("quantity", "");
      reference.textContent = "Ручной сценарий: закупочная цена и количество не подтверждены автоматически.";
    });
    seed();
    return {seed, calculate};
  }

  const api = {mount, calculate: resultFor, seedValues, resolveRate};
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (scope) scope.RadarCalculator = api;
})(typeof window !== "undefined" ? window : null);
