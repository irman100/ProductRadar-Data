#!/usr/bin/env node
"use strict";
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {evaluate}=require("./procurement_gate.js");
const root=path.resolve(__dirname,".."),read=p=>fs.readFileSync(path.join(root,p),"utf8");
const data=JSON.parse(read("data/procurement/evidence.json"));
assert.equal(data.dataset,"procurement_evidence");assert.ok(Array.isArray(data.records));assert.equal(new Set(data.records.map(r=>r.id)).size,data.records.length);
const policy={minimum_purchases:100,max_age_days:7,target_net_margin_pct:15,budget_min_rub:5000,budget_max_rub:300000,scenario_sales_pct:20,minimum_marketplaces:2,target_undercut_pct:2,minimum_to_median_ratio:0.7};
const gate=read("scripts/procurement_gate.js").trim(),html=read("web/procurement/index.html");
assert.ok(html.includes(gate),"Browser and Node must use the same gate");
const script=html.slice(html.indexOf("<script>")+8,html.indexOf("</script>"));new Function(script);
const day=process.argv[2]||new Date().toISOString().slice(0,10);assert.match(day,/^\d{4}-\d{2}-\d{2}$/);
for(const r of data.records){assert.ok(r.id&&r.name&&r.model&&r.ru&&r.china&&r.economics);assert.notEqual(evaluate(r,policy,day).status,"approved","Legacy records without period sales must never be auto-approved");}
const report=JSON.parse(read("data/reports/watch-2026-12-11.json"));
assert.equal(report.schema_version,"2.0");assert.ok(Array.isArray(report.items));
const pageScript=html.slice(html.indexOf("<script>")+8,html.indexOf("</script>"));
const estimateStart=pageScript.indexOf("function indicativePrice(item,x){"),estimateEnd=pageScript.indexOf("function renderWatchCards()",estimateStart);
assert.ok(estimateStart>=0&&estimateEnd>estimateStart,"Indicative price helper must exist in the browser page");
const indicativePrice=new Function("safe","fmt",pageScript.slice(estimateStart,estimateEnd)+";return indicativePrice;")(u=>typeof u==="string"&&u.startsWith("https://"),v=>String(v));
let estimateCount=0;
for(const item of report.items){
 assert.ok(item.ru&&Array.isArray(item.ru.offers));assert.equal(item.ru.offers.length,0);assert.equal(item.ru.sales,null);assert.equal(item.china.quote_verified,false);assert.equal(item.economics.verified,false);assert.ok(!("scenario" in item),"Speculative scenario prices must not be published");assert.equal(evaluate(item,policy,day).market.target_price_rub,null);
 assert.ok(Array.isArray(item.observations),"Market observations should be retained separately from procurement evidence");
 const samples=item.observations.filter(o=>o.price_sample_batch===true);
 for(const o of samples){assert.ok(Number.isFinite(o.price_rub)&&o.price_rub>0);assert.ok(o.index_age_days>=0&&o.index_age_days<=7);assert.ok(o.url&&o.platform);}
 const estimate=indicativePrice(item,{market:{median_price_rub:null}});
 if(samples.length){estimateCount++;const expected=Math.round(samples.reduce((s,o)=>s+o.price_rub,0)/samples.length);assert.equal(estimate.value,expected);assert.equal(estimate.count,samples.length);assert.notEqual(evaluate(item,policy,day).status,"approved","Indicative averages must not auto-approve procurement");}
 else assert.equal(estimate.value,null);
}
assert.ok(estimateCount>=1,"At least one product should have an indicative market price");
const url="https://example.com/product/1",variant="fixture-exact-sku";
const fixture={id:"test",name:"TEST ONLY",model:"TEST",variant_key:variant,checked_at:day,review_status:"verified",ru:{url,image_url:url,image_status:"exact_photo_verified",availability_verified:true,sales:{metric_type:"units_sold_period",units_sold:250,period_days:30,platform:"Ozon",variant_key:variant,source_url:url,verified:true,observed_at:day},offers:["Ozon","Wildberries","Yandex Market"].map((platform,i)=>({platform,url:url+"?p="+i,price_rub:[4000,4200,4300][i],currency:"RUB",price_type:"public_unconditional_retail_offer",in_stock:true,match_confidence:"exact_sku",variant_key:variant,observed_at:day}))},china:{url,image_url:url,image_status:"exact_photo_verified",variant_key:variant,match_verified:true,match_source_url:url,unit_rub:1000,moq:20,quote_quantity:20,quote_verified:true,quote_date:day,quote_valid_until:day,quote_source_url:url,supplier_verified:true},economics:{verified:true,checked_at:day,source_urls:[url],import_per_unit_rub:200,sales_fixed_per_unit_rub:100,commission_pct:10,advertising_pct:3,tax_pct:6,returns_pct:1,other_per_unit_rub:100}};
const ok=evaluate(fixture,policy,day);
assert.equal(ok.status,"approved");assert.equal(ok.market.min_price_rub,4000);assert.equal(ok.market.median_price_rub,4200);assert.equal(ok.market.max_price_rub,4300);assert.equal(ok.market.target_price_rub,3920);assert.equal(ok.economics.net_profit_per_unit_rub,1736);assert.equal(ok.economics.goods_and_import_batch_rub,24000);
const onePlatform=structuredClone(fixture);onePlatform.ru.offers=onePlatform.ru.offers.slice(0,1);assert.equal(evaluate(onePlatform,policy,day).market.target_price_rub,null);
const aliases=structuredClone(fixture);["Ozon.ru","OZON","Ozon"].forEach((name,i)=>aliases.ru.offers[i].platform=name);assert.equal(evaluate(aliases,policy,day).market.platform_count,1);
const twoPlatforms=structuredClone(fixture);twoPlatforms.ru.offers=twoPlatforms.ru.offers.slice(0,2);const twoResult=evaluate(twoPlatforms,policy,day);assert.equal(twoResult.market.median_price_rub,4100);assert.equal(twoResult.market.target_price_rub,3920);
const priceOutlier=structuredClone(fixture);priceOutlier.ru.offers[0].price_rub=100;assert.equal(evaluate(priceOutlier,policy,day).market.price_anomaly,true);assert.notEqual(evaluate(priceOutlier,policy,day).status,"approved");
const mutations=[
 r=>r.economics.import_per_unit_rub=null,
 r=>r.economics.commission_pct=100,
 r=>r.ru.offers.forEach(o=>o.platform="Ozon"),
 r=>r.ru.offers.forEach(o=>o.price_type="coupon_price"),
 r=>r.china.variant_key="wrong",
 r=>r.ru.sales.metric_type="reviews",
 r=>r.ru.sales.period_days=14,
 r=>r.ru.sales.units_sold=0,
 r=>r.china.quote_valid_until="2000-01-01",
 r=>r.china.unit_rub=3500,
 r=>r.china.image_url=null,
 r=>r.china.quote_quantity=1000,
 r=>r.ru.offers.forEach(o=>o.observed_at="2000-01-01"),
 r=>r.ru.offers.forEach(o=>o.in_stock=false),
 r=>r.ru.offers.forEach(o=>o.variant_key="different")
];
for(const mutate of mutations){const copy=structuredClone(fixture);mutate(copy);assert.notEqual(evaluate(copy,policy,day).status,"approved");}
const anomalous=structuredClone(fixture);anomalous.ru.offers[0].price_rub=100;assert.equal(evaluate(anomalous,policy,day).market.price_anomaly,true);assert.notEqual(evaluate(anomalous,policy,day).status,"approved");
const cumulative=structuredClone(fixture);cumulative.ru.sales={metric_type:"cumulative_purchases",units_sold:500,period_days:null,platform:"Ozon",variant_key:variant,source_url:url,verified:true,observed_at:day};assert.notEqual(evaluate(cumulative,policy,day).status,"approved");
assert.notEqual(evaluate(fixture,policy,"2099-01-01").status,"approved");
for(const r of data.records){const x=evaluate(r,policy,day);console.log(r.id,x.status,x.market.target_price_rub??"no verified market price");}
console.log("PASS: schema, indicative price averages, strict exact-SKU procurement gate, period sales, profitability and negative eligibility fixtures");
