/* Report viewer only. All calculations are made by offline profit_radar.py. */
(function (scope) {
  "use strict";
  const BUDGETS = [5000,10000,20000,50000,100000];
  const SCENARIOS = {optimistic:"Оптимистичный",base:"Базовый",pessimistic:"Пессимистичный"};
  const GROUPS = {
    screening:"На дальнейшую проверку", watchlist:"Нужна дополнительная проверка",
    over_budget:"Выше бюджета", negative_or_zero_profit:"Убыток или нулевая прибыль", needs_inputs:"Не хватает данных"
  };
  const STATES = {inputs_documented:"Данные со ссылками",assumptions_present:"Есть допущения",incomplete:"Не хватает данных"};
  const REASONS = {
    not_all_scenarios_complete:"Не заполнены все три сценария", at_least_one_scenario_over_budget:"Хотя бы один сценарий превышает бюджет",
    at_least_one_scenario_not_profitable:"Хотя бы один сценарий не приносит прибыли",
    target_margin_not_met_in_all_scenarios:"Целевая маржа достигнута не во всех сценариях",
    assumptions_or_warnings:"Есть допущения или предупреждения"
  };
  const GROUP_REASONS = {
    screening:[null], watchlist:["target_margin_not_met_in_all_scenarios","assumptions_or_warnings"],
    over_budget:["at_least_one_scenario_over_budget"], negative_or_zero_profit:["at_least_one_scenario_not_profitable"],
    needs_inputs:["not_all_scenarios_complete"]
  };
  const WARNINGS = {
    cny_fx_older_than_7_days:"Курс CNY старше семи дней",
    purchase_cny_observation_older_than_7_days:"Закупочная цена наблюдалась более семи дней назад",
    sale_rub_observation_older_than_7_days:"Розничная цена наблюдалась более семи дней назад",
    scenario_labels_not_ordered_by_profit:"Прибыль не убывает от оптимистичного к пессимистичному сценарию",
    target_margin_unavailable_at_positive_purchase_price:"При положительной закупочной цене целевая маржа недостижима"
  };
  const LABELS = {
    purchase_cny:["Закупочная цена","CNY / шт."], sale_rub:["Цена продажи","₽ / шт."],
    "costs.china_delivery":["Доставка по Китаю","₽ / партия"],
    "costs.international_delivery":["Международная доставка","₽ / партия"],
    "costs.customs_duty":["Пошлины","₽ / партия"],
    "costs.import_taxes_nonrecoverable":["Невозмещаемые налоги при ввозе","₽ / партия"],
    "costs.import_taxes_recoverable_cash":["Возмещаемые налоги при ввозе (касса)","₽ / партия"],
    "costs.certification":["Сертификация","₽ / партия"], "costs.labeling":["Маркировка","₽ / партия"],
    "costs.packaging":["Упаковка","₽ / партия"], "costs.other_lot":["Прочие расходы партии","₽ / партия"],
    "costs.storage":["Хранение","₽ / заказ"], "costs.domestic_logistics":["Логистика продажи","₽ / заказ"],
    "costs.advertising":["Реклама","₽ / заказ"], "costs.taxes_fixed":["Фиксированные налоги","₽ / заказ"],
    "costs.returns_net":["Чистые расходы на возвраты","₽ / заказ"], "costs.other_per_sale":["Прочие расходы продажи","₽ / заказ"],
    "costs.commission_pct":["Комиссия площадки","%"], "costs.tax_pct":["Налог с выручки","%"],
    "costs.fixed_launch":["Фиксированные расходы запуска","₽ / партия"],
    "costs.reserve":["Оборотный резерв","₽ / партия"], fx:["Справочный курс CNY","₽ / CNY"],
  };
  const METRICS = {
    purchase_unit_cny:"CNY / шт.",purchase_unit_rub:"₽ / шт.",goods_lot_rub:"₽",landed_lot_rub:"₽",
    landed_per_unit_rub:"₽ / шт.",sale_variable_per_unit_rub:"₽ / шт.",sale_unit_contribution_rub:"₽ / шт.",
    profit_per_unit_rub:"₽ / шт.",profit_lot_rub:"₽",margin_pct:"%",startup_capital_rub:"₽",
    committed_cash_rub:"₽",startup_excluding_goods_rub_exact:"₽",roi_pct:"%",break_even_price_rub:"₽ / шт.",
    max_purchase_cny_for_target_margin:"CNY / шт.",target_margin_pct:"%"
  };
  const NEGATIVE_METRICS = new Set(["sale_unit_contribution_rub","profit_per_unit_rub","profit_lot_rub","margin_pct","roi_pct"]);
  const METRIC_BOOL = ["target_margin_met","break_even_within_lot","cash_payback_within_lot"];
  const METRIC_INT = ["break_even_units","cash_payback_units_before_tax_refund"];
  const MAX_BYTES = 32_000_000;
  const has = (o,k) => Object.prototype.hasOwnProperty.call(o,k);
  const object = (o) => o !== null && typeof o === "object" && (Object.getPrototypeOf(o) === Object.prototype || Object.getPrototypeOf(o) === null);
  const text = (v,max=500,{empty=false}={}) => typeof v === "string" && v.length <= max && (empty || !!v.trim());
  const id = (v) => typeof v === "string" && /^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/.test(v);
  const whole = (v) => Number.isSafeInteger(v) && v > 0;
  const count = (v) => Number.isSafeInteger(v) && v >= 0;
  const member = (table,key) => typeof key === "string" && has(table,key);
  const signed = (v) => typeof v === "string" && /^-?(?:0|[1-9]\d{0,95})(?:\.\d{1,40})?$/.test(v);
  const decimal = (v) => signed(v) && !v.startsWith("-");
  const percent = (v) => decimal(v) && Number(v) < 100;
  const day = (v) => typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(Date.parse(v)) && new Date(v).toISOString().slice(0,10) === v;
  const market = (v) => v === "wildberries" || v === "ozon";
  const nullable = (v,fn) => v === null || fn(v);
  const list = (v,fn,max) => Array.isArray(v) && v.length <= max && v.every(fn);
  const keys = (v,required,allowed=required) => object(v) && required.every(k=>has(v,k)) && Object.keys(v).every(k=>allowed.includes(k));
  function source(v) {
    if (!text(v,2048)||/[\s\u0000-\u0020\u007f]/u.test(v) || !v.startsWith("https://")) return null;
    try {
      const u = new URL(v);
      return u.protocol === "https:" && u.hostname.includes(".") && !/^(?:[0-9.]+|localhost(?:\.|$))/i.test(u.hostname) &&
        !/\.(?:local|localhost|internal)\.?$/i.test(u.hostname) && !u.username && !u.password ? u.href : null;
    } catch { return null; }
  }
  function assert(valid,field) {
    if (!valid) throw new TypeError("Неверный формат отчёта: " + field + ".");
  }
  function proofMap(doc, kind, asOf) {
    assert(object(doc) && Object.keys(doc).length < Object.keys(LABELS).length,"основания расчёта");
    for (const [k,v] of Object.entries(doc)) {
      assert(k !== "fx" && has(LABELS,k) && keys(v,["kind","value"],["kind","value","note","source_url","source_ref","observed_at"]) &&
        v.kind === kind && decimal(v.value) && (!has(v,"note") || text(v.note)),"строка основания");
      if (kind === "confirmed") {
        assert((has(v,"source_url") || has(v,"source_ref")) && day(v.observed_at) && v.observed_at <= asOf,"дата и источник значения");
        if (has(v,"source_url")) assert(source(v.source_url),"ссылка подтверждения");
        if (has(v,"source_ref")) assert(text(v.source_ref,160) && !/[\u0000-\u001f]/u.test(v.source_ref),"идентификатор документа");
      } else {
        assert(text(v.note) && !has(v,"source_url") && !has(v,"source_ref") && !has(v,"observed_at"),"описание допущения");
      }
    }
  }
  function scenario(doc, lot, report) {
    assert(keys(doc,["id","marketplace","as_of","quantity","status","missing","basis","metrics"]) &&
      doc.id === lot.id && doc.marketplace === lot.marketplace && doc.as_of === report.as_of &&
      doc.quantity === lot.quantity && ["scenario","needs_inputs"].includes(doc.status) &&
      list(doc.missing,x=>text(x,90) && (has(LABELS,x) || (x.includes(".") && ["kind","source_url_or_ref","observed_at","note"].includes(x.split(".").at(-1)) && has(LABELS,x.split(".").slice(0,-1).join(".")))),60),"параметры сценария");
    const b = doc.basis;
    assert(keys(b,["confirmed","assumptions","fx","assumptions_note","warnings","full_lot_sell_through","target_margin_pct"]) &&
      list(b.assumptions_note,x=>text(x),20) && list(b.warnings,x=>member(WARNINGS,x),20) &&
      b.full_lot_sell_through === true && b.target_margin_pct === report.target_margin_pct,"основания сценария");
    proofMap(b.confirmed,"confirmed",report.as_of); proofMap(b.assumptions,"assumption",report.as_of);
    assert(!Object.keys(b.confirmed).some(k=>has(b.assumptions,k)),"противоречивые основания");
    assert(b.fx === null || (keys(b.fx,["rate_rub_per_cny","effective_date","source_url"]) && decimal(b.fx.rate_rub_per_cny) &&
      Number(b.fx.rate_rub_per_cny) > 0 && day(b.fx.effective_date) && b.fx.effective_date <= report.as_of &&
      source(b.fx.source_url) && ["cbr.ru","www.cbr.ru"].includes(new URL(b.fx.source_url).hostname)),"курс Банка России");
    if (doc.status === "needs_inputs") {
      assert(doc.metrics === null && doc.missing.length > 0,"неполный сценарий не должен содержать прибыль");
      return;
    }
    const m = doc.metrics;
    assert(!doc.missing.length && b.fx && Object.keys(b.confirmed).length + Object.keys(b.assumptions).length === Object.keys(LABELS).length - 1 &&
      keys(m,[...Object.keys(METRICS),...METRIC_BOOL,...METRIC_INT]),"метрики завершённого сценария");
    assert(Object.keys(METRICS).every(k=>k === "max_purchase_cny_for_target_margin" ? nullable(m[k],decimal) : NEGATIVE_METRICS.has(k) ? signed(m[k]) : decimal(m[k])) &&
      METRIC_BOOL.every(k=>typeof m[k] === "boolean") &&
      METRIC_INT.every(k=>nullable(m[k],count)) && m.target_margin_pct === report.target_margin_pct,"типы значений метрик");
  }
  function validateReport(report) {
    assert(keys(report,["schema_version","dataset_kind","as_of","target_margin_pct","results","budgets","notice"]) &&
      report.schema_version === 1 && ["synthetic_test","research_inputs"].includes(report.dataset_kind) &&
      day(report.as_of) && percent(report.target_margin_pct) && text(report.notice,1000),"шапка");
    assert(Array.isArray(report.results) && report.results.length > 0 && report.results.length <= 500,"список партий");
    const lots = new Map();
    for (const lot of report.results) {
      assert(keys(lot,["id","name","marketplace","quantity","source_sku","source_url","offer_url","status",
        "evidence_state","scenarios","warnings","scenario_labels_ordered","worst_profit_lot_rub","max_startup_capital_rub"]) &&
        id(lot.id) && !lots.has(lot.id) && text(lot.name,250) && market(lot.marketplace) && whole(lot.quantity) && lot.quantity <= 1_000_000 &&
        nullable(lot.source_sku,id) && nullable(lot.source_url,source) && nullable(lot.offer_url,source) &&
        ["scenario","needs_inputs"].includes(lot.status) && member(STATES,lot.evidence_state) && keys(lot.scenarios,Object.keys(SCENARIOS)) &&
        list(lot.warnings,v=>member(WARNINGS,v),20),"партия");
      for (const s of Object.keys(SCENARIOS)) scenario(lot.scenarios[s],lot,report);
      const complete = Object.values(lot.scenarios).every(v=>v.status === "scenario");
      const assumptions = Object.values(lot.scenarios).some(v=>Object.keys(v.basis.assumptions).length);
      assert(complete ? lot.status === "scenario" && lot.evidence_state === (assumptions ? "assumptions_present" : "inputs_documented") &&
          signed(lot.worst_profit_lot_rub) && decimal(lot.max_startup_capital_rub) && typeof lot.scenario_labels_ordered === "boolean" :
        lot.status === "needs_inputs" && lot.evidence_state === "incomplete" && lot.worst_profit_lot_rub === null &&
          lot.max_startup_capital_rub === null && lot.scenario_labels_ordered === null,"полнота партии");
      lots.set(lot.id,lot);
    }
    assert(Array.isArray(report.budgets) && report.budgets.length === BUDGETS.length,"пять размеров бюджета");
    for (let i=0;i<BUDGETS.length;i++) {
      const b=report.budgets[i];
      assert(keys(b,["budget_rub",...Object.keys(GROUPS)]) && b.budget_rub === BUDGETS[i],"порог бюджета");
      const seen = new Set();
      for (const group of Object.keys(GROUPS)) {
        assert(Array.isArray(b[group]) && b[group].length <= lots.size,"категория бюджета");
        for (const row of b[group]) {
          assert(keys(row,["id","marketplace","quantity","evidence_state","reason","base_roi_pct","worst_profit_lot_rub",
            "max_startup_capital_rub","headroom_rub","max_purchase_cny_budget_and_margin"]),"бюджетная строка");
          const lot = lots.get(row.id);
          const base = lot?.scenarios.base.metrics;
          assert(lot && !seen.has(row.id) && row.marketplace === lot.marketplace && row.quantity === lot.quantity &&
            row.evidence_state === lot.evidence_state && row.worst_profit_lot_rub === lot.worst_profit_lot_rub &&
            row.max_startup_capital_rub === lot.max_startup_capital_rub && row.base_roi_pct === (base?.roi_pct ?? null) &&
            GROUP_REASONS[group].includes(row.reason) &&
            (group === "needs_inputs") === (lot.status === "needs_inputs") &&
            nullable(row.max_purchase_cny_budget_and_margin,decimal) &&
            (lot.status === "scenario" ? signed(row.headroom_rub) : row.headroom_rub === null &&
              row.max_purchase_cny_budget_and_margin === null),"связь бюджетной строки с партией");
          // Validate the backend's classification against its stated values;
          // do not recalculate profit, margins, price ceilings or capital.
          if (lot.status === "scenario") {
            const beyondBudget = Number(row.max_startup_capital_rub) > b.budget_rub;
            const nonpositive = Number(row.worst_profit_lot_rub) <= 0;
            const missesMargin = Object.values(lot.scenarios).some(x=>!x.metrics.target_margin_met);
            const weakEvidence = lot.evidence_state !== "inputs_documented" || lot.warnings.length > 0;
            const expected = beyondBudget ? "over_budget" : nonpositive ? "negative_or_zero_profit" :
              missesMargin || weakEvidence ? "watchlist" : "screening";
            assert(expected === group && (group !== "watchlist" ||
              row.reason === (missesMargin ? "target_margin_not_met_in_all_scenarios" : "assumptions_or_warnings")),"обоснование бюджетной категории");
          }
          seen.add(row.id);
        }
      }
      assert(seen.size === lots.size,"не все партии распределены по бюджету");
    }
    return report;
  }

  function fmt(value,unit="") {
    if (value === null || value === undefined) return "—";
    const [int,frac] = String(value).split(".");
    const display = int.replace(/\B(?=(\d{3})+(?!\d))/g,"\u00a0") + (frac === undefined ? "" : "," + frac);
    return display + (unit ? "\u00a0" + unit : "");
  }

  function mount(container,{template=null,synthetic=null}={}) {
    if (!container?.ownerDocument) throw new TypeError("Profit Radar requires a DOM container");
    const doc = container.ownerDocument;
    const el = (tag,txt=null,cls=null) => {
      const n = doc.createElement(tag);
      if (txt !== null) n.textContent = txt;
      if (cls !== null) n.className = cls;
      return n;
    };
    const nest = (n,...children) => { n.append(...children.filter(Boolean)); return n; };
    const btn = (label,fn) => {
      const n = el("button",label,"rr-quiet");
      n.type="button"; n.addEventListener("click",fn); return n;
    };
    const link = (url, label) => {
      const safe = source(url); if (!safe) return null;
      const n=el("a",label); n.href=safe; n.target="_blank"; n.rel="noopener noreferrer"; return n;
    };
    const controls = el("div",null,"rr-controls");
    const wrapper = el("div",null,"rr-controls");
    const status = el("p",null,"rr-muted"); status.setAttribute("role","status"); status.setAttribute("aria-live","polite");
    const content = el("div");
    let report=null, generation=0, selectedBudget=String(BUDGETS[0]), selectedLot="", selectedScenario="base";
    const file = el("input"); file.type="file"; file.accept=".json,application/json";
    const fileLabel = nest(el("label"),el("span","Локальный отчёт JSON"),file);
    controls.append(fileLabel);
    if (object(template)) controls.append(btn("Скачать пустой шаблон",() => {
      const blob = new Blob([JSON.stringify(template,null,2)+"\n"],{type:"application/json;charset=utf-8"});
      const url = URL.createObjectURL(blob);
      const a = el("a"); a.href=url; a.download="profit-radar-template-input.json";
      a.click(); setTimeout(()=>URL.revokeObjectURL(url),1000);
    }));
    if (object(synthetic) && synthetic.dataset_kind === "synthetic_test") {
      controls.append(btn("Открыть синтетический пример",() => load(synthetic)));
    }
    controls.append(btn("Очистить",clear));
    container.replaceChildren(
      el("h3","Profit Radar: прибыль и стартовый капитал по партиям"),
      el("p","Сравните три сценария из локального отчёта. Здесь не рассчитываются новые суммы. Сценарий предполагает продажу всей партии; это не прогноз и не совет закупать.","rr-note"),
      el("p","Отчёт читается только в браузере. Файл не загружается на сервер и не сохраняется после закрытия страницы.","rr-muted"),
      controls,status,wrapper,content
    );

    function clear() {
      generation++; report=null; file.value=""; status.className="rr-muted";
      status.textContent="Выберите отчёт, рассчитанный profit_radar.py, или откройте синтетический пример, если он доступен.";
      wrapper.replaceChildren(); content.replaceChildren();
    }
    function load(raw) {
      generation++;
      try {
        if (typeof raw === "string" && raw.length > MAX_BYTES) throw new RangeError("report too large");
        report=validateReport(typeof raw === "string" ? JSON.parse(raw.replace(/^\uFEFF/,"")) : raw);
      } catch {
        report=null; status.className="rr-note";
        wrapper.replaceChildren(); content.replaceChildren();
        status.textContent="Файл не принят. Нужен выходной JSON-отчёт Profit Radar версии 1, а не шаблон ввода.";
        return false;
      }
      selectedBudget=String(BUDGETS[0]); selectedLot=report.results[0].id; selectedScenario="base";
      status.className=report.dataset_kind === "synthetic_test" ? "rr-note" : "rr-muted";
      status.textContent=report.dataset_kind === "synthetic_test" ? "СИНТЕТИЧЕСКИЙ ПРИМЕР. Не реальные товары, цены или рекомендации." :
        "Локальный отчёт загружен. Сайт проверил формат, но не достоверность источников.";
      draw();
      return true;
    }
    file.addEventListener("change",async()=>{
      const f=file.files?.[0]; const thisRead=++generation;
      if (!f) return;
      if (f.size > MAX_BYTES) {
        clear(); status.textContent="Файл больше 32 МБ; он не был прочитан."; return;
      }
      try {
        const raw=await f.text();
        if (thisRead === generation) load(raw);
      } catch {
        if (thisRead === generation) {
          clear(); status.textContent="Файл не удалось прочитать.";
        }
      } finally {
        if (file.files?.[0] === f) file.value="";
      }
    });
    function select(label, entries, value, changed) {
      const n=el("select");
      for (const [v,l] of entries) { const opt=el("option",l);opt.value=v;n.append(opt); }
      n.value=value;
      n.addEventListener("change",()=>{changed(n.value);renderContent();});
      return {node:n,label:nest(el("label"),el("span",label),n)};
    }
    let lotSelect=null;
    function draw() {
      const budgets=select("Бюджет",BUDGETS.map(b=>[String(b),fmt(b,"₽")]),selectedBudget,v=>selectedBudget=v);
      lotSelect=select("Партия",report.results.map(x=>[x.id,x.name+" · "+x.quantity+" шт."]),selectedLot,v=>selectedLot=v);
      const variants=select("Сценарий",Object.entries(SCENARIOS),selectedScenario,v=>selectedScenario=v);
      wrapper.replaceChildren(budgets.label,lotSelect.label,variants.label);
      renderContent();
    }
    function details(heading,count,children,open=false) {
      const d=el("details",null,"rr-offer"); d.open=open;
      return nest(d,el("summary",heading+" · "+count),...children);
    }
    function evidenceRows(values) {
      return Object.entries(values).map(([field,item])=>{
        const [label,unit]=LABELS[field];
        return nest(el("li"),el("strong",label+": "+fmt(item.value,unit)),
          item.observed_at ? el("span"," · "+item.observed_at) : null,
          item.note ? el("p",item.note,"rr-muted") : null,
          item.source_ref ? el("p","Документ: "+item.source_ref,"rr-muted") : null,
          link(item.source_url,"Открыть источник ↗"));
      });
    }
    function missingLabel(x) {
      if (has(LABELS,x)) return LABELS[x][0];
      const bits=x.split(".");
      const suffix=bits.pop();
      return LABELS[bits.join(".")][0]+" · "+({kind:"тип основания",source_url_or_ref:"ссылка или документ",observed_at:"дата наблюдения",note:"обоснование"}[suffix]);
    }
    function metrics(items) {
      return nest(el("div",null,"radar-calc-results"),nest(el("dl"),...items.map(([label,value])=>
        nest(el("div"),el("dt",label),el("dd",value)))));
    }
    function renderContent() {
      const b = report.budgets.find(x=>String(x.budget_rub)===selectedBudget);
      const l = report.results.find(x=>x.id===selectedLot);
      const s = l.scenarios[selectedScenario];
      const buckets=el("section");
      buckets.append(el("h4","Партии по бюджету "+fmt(b.budget_rub,"₽")));
      const model = new Map(report.results.map(x=>[x.id,x]));
      const activeGroup=Object.keys(GROUPS).find(g=>b[g].some(x=>x.id===l.id));
      for (const [group,caption] of Object.entries(GROUPS)) {
        const rows=b[group];
        const entries=rows.map(row=>{
          const name=model.get(row.id).name;
          return nest(el("li"),btn(name,()=>{selectedLot=row.id;lotSelect.node.value=row.id;renderContent();
            lotSelect.node.focus();}),
            row.reason ? el("span"," · "+REASONS[row.reason],"rr-muted") : null);
        });
        buckets.append(details(caption,rows.length,entries.length?[nest(el("ul"),...entries)]:[el("p","Нет партий","rr-muted")],group===activeGroup));
      }
      const row=b[activeGroup].find(x=>x.id===l.id);
      const selected=nest(el("section",null,"radar-calc"),
        el("h4",l.name),
        el("p",(l.marketplace === "wildberries" ? "Wildberries" : "Ozon")+" · "+fmt(l.quantity,"шт.")+(l.source_sku?" · артикул "+l.source_sku:"")+" · "+SCENARIOS[selectedScenario]),
        el("p",GROUPS[activeGroup]+" · "+STATES[l.evidence_state],"rr-note"),
        row.reason?el("p",REASONS[row.reason],"rr-muted"):null,
        nest(el("div",null,"rr-pair"),link(l.source_url,"Товар ↗"),link(l.offer_url,"Поставщик ↗"))
      );
      selected.append(metrics([
        ["Максимальный капитал по трём сценариям",fmt(row.max_startup_capital_rub,"₽")],
        ["Остаток бюджета при максимальном капитале",fmt(row.headroom_rub,"₽")],
        ["Макс. закупочная цена: бюджет и целевая маржа",fmt(row.max_purchase_cny_budget_and_margin,"CNY / шт.")],
      ]));
      if (s.metrics) {
        const m=s.metrics;
        selected.append(metrics([
          ["Прибыль партии",fmt(m.profit_lot_rub,"₽")],["Прибыль за единицу",fmt(m.profit_per_unit_rub,"₽")],
          ["Маржа",fmt(m.margin_pct,"%")],["ROI",fmt(m.roi_pct,"%")],
          ["Стартовый капитал сценария",fmt(m.startup_capital_rub,"₽")],["Себестоимость на складе",fmt(m.landed_per_unit_rub,"₽ / шт.")],
          ["Цена безубыточности",fmt(m.break_even_price_rub,"₽ / шт.")],
          ["Количество до безубыточности",m.break_even_units === null ? "Недостижимо при этих условиях" : fmt(m.break_even_units,"шт.")+(m.break_even_within_lot===false?" · больше партии":"")],
          ["Макс. закупочная цена: целевая маржа",fmt(m.max_purchase_cny_for_target_margin,"CNY / шт.")],
          ["Возврат вложенных денег до возмещения налогов",m.cash_payback_units_before_tax_refund === null ? "Недостижимо при этих условиях" :
            fmt(m.cash_payback_units_before_tax_refund,"шт.")+(m.cash_payback_within_lot===false?" · больше партии":"")],
          ["Целевая маржа",fmt(report.target_margin_pct,"%")+(m.target_margin_met?" · достигнута":" · не достигнута")]
        ]));
      } else {
        selected.append(el("p","Сценарий не рассчитан. Пропуски не заменены нулями.","rr-note"));
      }
      const warnings=[...new Set([...l.warnings,...s.basis.warnings])];
      if (warnings.length) selected.append(nest(el("ul",null,"rr-note"),...warnings.map(k=>el("li",WARNINGS[k]))));
      const confirmed=evidenceRows(s.basis.confirmed), assumptions=evidenceRows(s.basis.assumptions);
      const missing=s.missing.map(x=>el("li",missingLabel(x)));
      const fx=s.basis.fx;
      selected.append(el("h4","Основания выбранного сценария"),el("p","Пометки взяты из файла и не заменяют проверку документов.","rr-muted"));
      if (fx) selected.append(nest(el("p"),el("span","Справочный курс на "+fx.effective_date+": "+fmt(fx.rate_rub_per_cny,"₽ / CNY")+" · "),
        link(fx.source_url,"Банк России ↗")));
      selected.append(
        details("Подтверждённые в отчёте",confirmed.length,confirmed.length?[nest(el("ul"),...confirmed)]:[el("p","Не указаны","rr-muted")]),
        details("Допущения",assumptions.length,assumptions.length?[nest(el("ul"),...assumptions)]:[el("p","Не указаны","rr-muted")]),
        details("Недостающие данные",missing.length,missing.length?[nest(el("ul"),...missing)]:[el("p","Нет отмеченных пропусков","rr-muted")],missing.length>0)
      );
      content.replaceChildren(el("p","Дата расчёта: "+report.as_of+" · целевая маржа: "+fmt(report.target_margin_pct,"%"),"rr-muted"),selected,buckets);
    }
    clear();
    return {load,clear};
  }

  const api = {mount,validateReport,formatDecimal:fmt};
  if (typeof module !== "undefined" && module.exports) module.exports=api;
  if (scope) scope.RadarProfitView=api;
})(typeof window !== "undefined" ? window : null);
