const assert = require("node:assert/strict");
const test = require("node:test");
const path = require("node:path");
const {spawnSync} = require("node:child_process");
const {validateReport,mount,formatDecimal} = require("../docs/assets/radar-profit-view.js");

const root = path.resolve(__dirname,"..");
function compute(name) {
  const cmd = spawnSync(process.env.PYTHON || "python",
    ["scripts/profit_radar.py","data/profit-radar/" + name],
    {cwd:root,encoding:"utf8",maxBuffer:2_000_000});
  assert.equal(cmd.error,undefined);
  assert.equal(cmd.status,0,cmd.stderr);
  return JSON.parse(cmd.stdout);
}
const demo = compute("example-input.json");
const incomplete = compute("template-input.json");
const alter = (fn) => {const a=structuredClone(demo);fn(a);return a;};

class Element {
  constructor(tag,document) {this.tagName=tag;this.ownerDocument=document;this.children=[];this.handlers={};this.attrs={};this.value="";this._text="";}
  set textContent(t) {this._text=String(t);this.children=[];}
  get textContent() {return this._text + this.children.map(x=>x.textContent).join(" ");}
  set innerHTML(_) {assert.fail("view must never use innerHTML");}
  append(...children) {this.children.push(...children);}
  replaceChildren(...children) {this.children=children;this._text="";}
  addEventListener(name,fn){this.handlers[name]=fn;}
  setAttribute(name,val){this.attrs[name]=val;}
  click(){return this.handlers.click?.();}
  focus(){}
  all(predicate) {
    return [...(predicate(this)?[this]:[]),...this.children.flatMap(x=>x.all(predicate))];
  }
}
function dom() {
  const d={createElement(tag){return new Element(tag,d);}};
  return d.createElement("main");
}

test("actual complete and incomplete backend reports pass; dollars, prices, and negative quantities not fabricated", () => {
  assert.strictEqual(validateReport(demo),demo);
  assert.strictEqual(validateReport(incomplete),incomplete);
  assert.deepEqual(demo.budgets.map(b=>b.budget_rub),[5000,10000,20000,50000,100000]);
  assert.equal(demo.results[0].scenarios.base.metrics.roi_pct,"68.26");
  assert.equal(incomplete.results[0].scenarios.base.metrics,null);
  assert.equal(formatDecimal("-1234567890123456789.90","₽"),"-1\u00a0234\u00a0567\u00a0890\u00a0123\u00a0456\u00a0789,90\u00a0₽");
  assert.equal(formatDecimal(null,"₽"),"—");
});

test("unknown report versions, queues and unsupported value types are rejected", () => {
  for (const bad of [
    alter(r=>r.schema_version=100),
    alter(r=>r.dataset_kind="audited_actual_sales"),
    alter(r=>r.as_of="2026-02-31"),
    alter(r=>r.budgets[0].budget_rub=1),
    alter(r=>r.budgets[1].watchlist[0].reason="buy_now"),
    alter(r=>r.budgets[1].screening.push(r.budgets[1].watchlist[0])),
    alter(r=>r.budgets[1].watchlist[0].id="unknown"),
    alter(r=>r.results[0].scenarios.base.metrics.profit_lot_rub="Infinity"),
    alter(r=>r.results[0].scenarios.base.metrics.break_even_units=-4),
    alter(r=>r.results[0].scenarios.base.metrics.target_margin_met=null),
    alter(r=>r.results[0].scenarios.base.quantity=500),
  ]) assert.throws(()=>validateReport(bad),/Неверный формат отчёта/);
});

test("published backend warning, zero break-even, and absent price cap have explicit representations", () => {
  const report=alter(r=>{
    const sc=r.results[0].scenarios.base;
    sc.metrics.break_even_units=0;
    sc.metrics.max_purchase_cny_for_target_margin=null;
    sc.basis.warnings.push("target_margin_unavailable_at_positive_purchase_price");
    r.results[0].warnings.push("target_margin_unavailable_at_positive_purchase_price");
  });
  assert.strictEqual(validateReport(report),report);
});

test("evidence requires traceable dates, source links/refs, and distinct assumptions", () => {
  const writeProof=(r,item)=>{
    const b=r.results[0].scenarios.base.basis;
    delete b.assumptions.purchase_cny; b.confirmed.purchase_cny=item;
  };
  const yes=alter(r=>writeProof(r,{kind:"confirmed",value:"12",source_ref:"Approved invoice 17",observed_at:r.as_of}));
  assert.strictEqual(validateReport(yes),yes);
  for (const bad of [
    alter(r=>writeProof(r,{kind:"confirmed",value:"12",observed_at:r.as_of})),
    alter(r=>writeProof(r,{kind:"confirmed",value:"12",source_url:"javascript:alert(1)",observed_at:r.as_of})),
    alter(r=>writeProof(r,{kind:"confirmed",value:"12",source_url:"https://admin:x@example.com",observed_at:r.as_of})),
    alter(r=>writeProof(r,{kind:"confirmed",value:"12",source_url:"https://127.0.0.1/admin",observed_at:r.as_of})),
    alter(r=>writeProof(r,{kind:"confirmed",value:"12",source_ref:"Invoice",observed_at:"2080-12-19"})),
    alter(r=>{delete r.results[0].scenarios.base.basis.assumptions.purchase_cny.note;}),
    alter(r=>{r.results[0].scenarios.base.basis.fx.source_url="https://example.net/fx";}),
  ]) assert.throws(()=>validateReport(bad),/Неверный формат отчёта/);
});

test("mounted UI starts empty then shows distinct demo, scenario/budget controls and local-only evidence", () => {
  const panel=dom(), api=mount(panel,{synthetic:demo});
  assert.match(panel.textContent,/Выберите отчёт/);
  assert.equal(panel.all(n=>n.tagName==="select").length,0);
  panel.all(n=>n.tagName==="button"&&n.textContent.includes("синтетический"))[0].click();
  assert.match(panel.textContent,/СИНТЕТИЧЕСКИЙ ПРИМЕР/);
  assert.match(panel.textContent,/68,26/);
  const [budget,,scenario]=panel.all(n=>n.tagName==="select");
  assert.equal(budget.children.length,5);
  assert.equal(scenario.children.length,3);
  assert.match(panel.textContent,/Выше бюджета/);
  scenario.value="pessimistic";
  scenario.handlers.change();
  assert.match(panel.textContent,/Пессимистичный/);
  budget.value="10000";
  budget.handlers.change();
  assert.match(panel.textContent,/Нужна дополнительная проверка/);
  api.clear();
  assert.match(panel.textContent,/Выберите отчёт/);
  assert.equal(panel.all(n=>n.tagName==="select").length,0);
});

test("untrusted names render as text and invalid files discard previously selected result",async()=>{
  const text="<img src=x onerror=alert(1)>";
  const panel=dom(), api=mount(panel);
  const f=panel.all(n=>n.tagName==="input"&&n.type==="file")[0];
  f.files=[{size:1024,text:async()=>JSON.stringify(alter(r=>r.results[0].name=text))}];
  await f.handlers.change();
  assert.ok(panel.textContent.includes(text));
  assert.equal(panel.all(n=>n.tagName==="img").length,0);
  f.files=[{size:1024,text:async()=>"bad JSON"}];
  await f.handlers.change();
  assert.match(panel.textContent,/Файл не принят/);
  assert.ok(!panel.textContent.includes(text));
  assert.equal(api.load(incomplete),true);
  assert.match(panel.textContent,/Сценарий не рассчитан/);
  assert.match(panel.textContent,/Недостающие данные/);
});
