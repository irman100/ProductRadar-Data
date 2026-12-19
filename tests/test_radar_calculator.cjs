const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const {spawnSync} = require("node:child_process");
const {calculate, seedValues, resolveRate, mount} = require("../docs/assets/radar-calculator.js");
const root = path.resolve(__dirname, "..");
const research = JSON.parse(fs.readFileSync(path.join(root, "data/research/china/kitchen-organizers-2026-12-19.json")));
const cny = JSON.parse(fs.readFileSync(path.join(root, "data/market/cny_rub.json")));

function input() {
  return {
    sku: "123", quantity: 10, currency: "RUB", unitPrice: 100, salePrice: 500,
    fixedLaunch: 250, reserve: 200, returnsBasis: "Тест: обратная доставка и брак.",
    imports: {international_freight: 200, insurance: 10, customs_duty: 50, nonrecoverable_import_taxes: 20,
      recoverable_import_taxes_cash: 100, brokerage: 20, certification: 50, domestic_inbound: 50, other: 0},
    selling: {fulfillment: 20, advertising: 10, returns: 10, taxes: 5, other: 5},
    rates: {commission: 10, taxes: 5},
  };
}

test("browser formula matches Python CLI for lot totals, margin, cash, break-even", () => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), "radar-calc-"));
  const file = path.join(temp, "scenario.json");
  try {
    for (const [currency, unitPrice, fxRate] of [["RUB",100,null],["CNY","8,25",String(cny.rate_rub_per_cny)]]) {
      const f = {...input(), currency, unitPrice, fxRate};
      const asOf = cny.effective_date;
      const scenario = {id:"parity", as_of:asOf, quantity:f.quantity, quote:{
        currency:f.currency, unit_price:String(f.unitPrice).replace(",","."), moq:10, quantity_min:10,
        quantity_max:49, observed_at:asOf, source_url:"https://example.com/supplier",
        match_status:"exact_verified", price_basis:"published_tier"
      }, sale:{price_rub:f.salePrice,price_basis:"assumption"}, import_lot_rub:f.imports,
      selling_per_unit_rub:f.selling, selling_percent:f.rates, fixed_launch_rub:f.fixedLaunch,
      operating_reserve_rub:f.reserve, returns_basis:f.returnsBasis};
      fs.writeFileSync(file, JSON.stringify(scenario));
      const proc = spawnSync(process.env.PYTHON || "python", ["scripts/sourcing_economics.py", "calculate", file], {cwd:root,encoding:"utf8"});
      assert.equal(proc.status,0,proc.stderr || String(proc.error));
      const py = JSON.parse(proc.stdout).metrics, js = calculate(f);
      assert.equal(js.status,"scenario_only");
      assert.deepEqual([js.landedLot,js.profitLot,js.margin,js.startupCapitalExact,js.breakEvenPrice,js.breakEvenUnits,js.cashPaybackUnits],
        [py.landed_lot_rub,py.full_lot_profit_rub,py.full_lot_margin_pct,py.startup_capital_rub,py.break_even_price_rub,py.break_even_units,py.cash_payback_units_before_tax_refund]);
    }
  } finally { fs.rmSync(temp,{force:true,recursive:true}); }
});

test("handles missing costs, explicit zero, impossible margin and invalid volumes", () => {
  const f = input();
  delete f.imports.certification;
  assert.equal(calculate(f).status,"needs_inputs");
  assert.equal(calculate(f).startupCapital,null);
  assert.match(calculate(f).missing.join(" "),/Сертификация/);
  f.imports.certification = "0";
  assert.equal(calculate(f).status,"scenario_only");
  f.rates = {commission:"95",taxes:"5"};
  assert.equal(calculate(f).status,"invalid");
  assert.equal(calculate({...input(),quantity:"1,5"}).status,"invalid");
  assert.equal(calculate({...input(),quantity:9,tier:{min:10,moq:10,max:19}}).status,"invalid");
  assert.equal(calculate({...input(),quantity:20,tier:{min:10,moq:10,max:19}}).status,"invalid");
  assert.equal(calculate({...input(),quantity:15,tier:{min:10,moq:10,max:19}}).status,"scenario_only");
  assert.equal(calculate({...input(),tier:{min:null,moq:10,max:null}}).status,"invalid");
});

test("does not compute a break-even from nonexistent contribution or proceeds", () => {
  const js = calculate({...input(),salePrice:"50"});
  assert.equal(js.breakEvenUnits,null);
  assert.equal(js.cashPaybackUnits,null);
  assert.equal(js.breakEvenWithinLot,false);
  assert.ok(Number(js.profitLot)<0);
});

test("seeds only defensible tiers; never autopopulates a lot or predicted selling price", () => {
  const item = research.items.find(i=>i.wb_sku==="431991869");
  const direct = item.platforms.alibaba.offers.find(x=>x.evidence_kind==="direct_public_page");
  const product = {...item, price_minor: 38900, currency:"RUB", price_type:"wb_wallet"};
  const good = seedValues(product,direct);
  assert.equal(good.sku,"431991869");
  assert.equal(good.observed,389);
  assert.equal(good.priceType,"wb_wallet");
  assert.equal(good.currency,"USD");
  assert.deepEqual(good.tiers[0],{min:200,max:499,moq:200,currency:"USD",price:"3.7"});
  assert.equal(good.quantity,undefined);
  assert.equal(good.salePrice,undefined);
  const disallowed = [
    item.platforms.alibaba.offers[0],
    {...direct, match_status:"contradictory_listing"},
    {...direct, match_status:"materially_different"},
    {...direct, package:{not_usable:true}},
    {...direct, price_kind:"promotional_listing"},
    {...direct, moq_unit:"set"},
    {...direct, price_tiers:[{...direct.price_tiers[0],quantity_min:null}]},
    {...direct, price_tiers:[{...direct.price_tiers[0],quantity_max:undefined}]},
    {...direct, price_tiers:[{...direct.price_tiers[0],price_min:1.55}]},
    {...direct, price_tiers:[...direct.price_tiers.slice(0,2).reverse()]},
  ];
  for (const offer of disallowed) assert.deepEqual(seedValues(product,offer).tiers,[]);
});

test("conversions never reuse CNY for USD and validate FX provenance", () => {
  assert.equal(resolveRate(cny,"CNY").rate,String(cny.rate_rub_per_cny));
  assert.equal(resolveRate(cny,"USD"),null);
  assert.equal(resolveRate(research,"USD").rate,String(research.reference_fx.USD.rate_rub_per_unit));
  assert.equal(resolveRate({...cny,source:"https://counterfeit.example/cbr"},"CNY"),null);
  assert.equal(resolveRate({...cny,effective_date:"2026-02-31"},"CNY"),null);
  assert.equal(resolveRate(null,"RUB").rate,"1");
});

test("mount builds form, seeds verified tiers by actual lot, handles unsafe seed", () => {
  const doc = {};
  class Node {
    constructor(tag){this.tagName=tag;this.children=[];this.handlers={};this.ownerDocument=doc;this.value="";}
    append(...children){this.children.push(...children);}
    replaceChildren(...children){this.children=children;}
    setAttribute(){}
    addEventListener(name,fn){this.handlers[name]=fn;}
    reset(){walk(this).filter(x=>x.name).forEach(x=>{x.value="";});}
  }
  function walk(x){return [x,...x.children.flatMap(walk)];}
  doc.createElement=(tag)=>new Node(tag);
  const box=new Node("section"), seen=[];
  const calculator=mount(box,{fx:research.reference_fx,onResult:(...args)=>seen.push(args)});
  const item=research.items.find(i=>i.wb_sku==="431991869");
  const offer=item.platforms.alibaba.offers[1];
  calculator.seed({product:item,offer});
  const lookup=(n)=>walk(box).find(x=>x.name===n);
  const form=walk(box).find(x=>x.tagName==="form");
  assert.equal(lookup("unitPrice").value,"");
  assert.equal(lookup("unitPrice").readOnly,true);
  assert.equal(lookup("salePrice").value,"");
  lookup("quantity").value="200"; form.handlers.input({target:lookup("quantity")});
  assert.equal(lookup("unitPrice").value,"3.7");
  assert.equal(lookup("fxRate").value,String(research.reference_fx.USD.rate_rub_per_unit));
  const f=input();
  for(const key of ["salePrice","fixedLaunch","reserve","returnsBasis"]) lookup(key).value=String(f[key]);
  for(const [prefix,key] of [["i.","imports"],["s.","selling"],["r.","rates"]]) for(const [k,v] of Object.entries(f[key])) lookup(prefix+k).value=String(v);
  assert.equal(calculator.calculate().status,"scenario_only");
  assert.equal(seen[0][0].sku,item.wb_sku);
  lookup("quantity").value="199"; form.handlers.input({target:lookup("quantity")});
  assert.equal(lookup("unitPrice").value,"");
  assert.equal(calculator.calculate().status,"needs_inputs");
  assert.equal(seen[1][0],null);
  calculator.seed({product:item,offer:item.platforms.alibaba.offers[0]});
  assert.equal(lookup("unitPrice").value,"");
  assert.equal(lookup("unitPrice").readOnly,false);
});
