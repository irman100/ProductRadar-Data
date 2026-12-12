"use strict";
function evaluate(record, policy, asOf) {
  const p=policy, r=record.ru||{}, c=record.china||{}, e=record.economics||{};
  const finite=v=>typeof v==="number"&&Number.isFinite(v), positive=v=>finite(v)&&v>0;
  const validUrl=v=>typeof v==="string"&&/^https:\/\/[a-z0-9.-]+(?::443)?(?:\/[^\s]*)?$/i.test(v)&&!v.includes("\\");
  const day=v=>typeof v==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(v)?Date.parse(v+"T00:00:00Z"):NaN;
  const age=v=>(day(asOf)-day(v))/86400000, fresh=v=>Number.isFinite(day(v))&&age(v)>=0&&age(v)<=p.max_age_days;
  const round=v=>Math.round((v+Number.EPSILON)*100)/100;
  const median=values=>{const a=[...values].sort((x,y)=>x-y),n=a.length;return n?(n%2?a[(n-1)/2]:(a[n/2-1]+a[n/2])/2):null;};
  const reasons=[], warnings=[], variant=typeof record.variant_key==="string"?record.variant_key.trim():"";
  const platformKey=v=>{const s=String(v||"").trim().toLowerCase();if(s.includes("ozon"))return "ozon";if(s==="wb"||s.includes("wildberries"))return "wildberries";if(s.includes("yandex")||s.includes("яндекс"))return "yandex_market";return s.replace(/\s+/g," ");};
  const rawOffers=Array.isArray(r.offers)?r.offers:[];
  const validOffers=rawOffers.filter(o=>o&&validUrl(o.url)&&positive(o.price_rub)&&o.currency==="RUB"&&o.price_type==="public_unconditional_retail_offer"&&o.in_stock===true&&o.match_confidence==="exact_sku"&&variant&&o.variant_key===variant&&fresh(o.observed_at)&&typeof o.platform==="string"&&o.platform.trim());
  const platformMap=new Map();
  for(const o of validOffers){const key=platformKey(o.platform);const current=platformMap.get(key);if(!current||o.price_rub<current.price_rub)platformMap.set(key,o);}
  const platformOffers=[...platformMap.values()].sort((a,b)=>a.price_rub-b.price_rub);
  const prices=platformOffers.map(o=>o.price_rub);
  const minPrice=prices.length?prices[0]:null, medianPrice=prices.length>=p.minimum_marketplaces?median(prices):null, maxPrice=prices.length?prices[prices.length-1]:null;
  const targetPrice=platformOffers.length>=p.minimum_marketplaces&&positive(minPrice)?round(minPrice*(1-(p.target_undercut_pct||0)/100)):null;
  const market={offers_count:validOffers.length,platform_count:platformOffers.length,platforms:platformOffers.map(o=>({platform:o.platform,price_rub:o.price_rub,url:o.url,observed_at:o.observed_at})),min_price_rub:minPrice,median_price_rub:medianPrice,max_price_rub:maxPrice,target_price_rub:targetPrice,price_anomaly:positive(minPrice)&&positive(medianPrice)&&minPrice<medianPrice*(p.minimum_to_median_ratio||0.7)};
  if(!variant)reasons.push("Не задан идентификатор точного SKU / варианта");
  if(!fresh(record.checked_at))reasons.push("Исследование товара устарело");
  if(platformOffers.length<p.minimum_marketplaces)reasons.push("Меньше двух независимых площадок с актуальными безусловными ценами точного SKU");
  if(!r.availability_verified)reasons.push("Наличие товара в России не подтверждено");
  if(market.price_anomaly)reasons.push("Минимальная цена аномально ниже медианы: проверить комплект, продавца и ошибку цены");
  if(!market.platform_count)reasons.push("Нет подтверждённых рыночных предложений; цена продажи неизвестна");
  const sales=r.sales||{};
  const periodSalesValid=sales.verified===true&&sales.metric_type==="units_sold_period"&&Number.isInteger(sales.units_sold)&&sales.units_sold>=0&&[7,30,90].includes(sales.period_days)&&sales.variant_key===variant&&validUrl(sales.source_url)&&fresh(sales.observed_at)&&typeof sales.platform==="string"&&sales.platform.trim();
  if(!periodSalesValid)reasons.push("Нет подтверждённых продаж точного SKU за период 7 / 30 / 90 дней; отзывы и накопительные счётчики не подходят");
  else if(sales.units_sold===0)reasons.push("За подтверждённый период продаж не было");
  if(!validUrl(r.image_url)||r.image_status!=="exact_photo_verified"||!validUrl(c.image_url)||c.image_status!=="exact_photo_verified")reasons.push("Нет проверенных фотографий точного варианта на российской и китайской стороне");
  if(!validUrl(r.url)||!validUrl(c.url)||!validUrl(c.quote_source_url)||!validUrl(c.match_source_url)||!positive(c.unit_rub)||!Number.isInteger(c.moq)||c.moq<1||c.variant_key!==variant||c.match_verified!==true||c.quote_verified!==true||!fresh(c.quote_date)||!Number.isFinite(day(c.quote_valid_until))||day(c.quote_valid_until)<day(asOf)||c.supplier_verified!==true||!Number.isInteger(c.quote_quantity)||c.quote_quantity<c.moq)reasons.push("Нет точного и действующего предложения поставщика с проверенной комплектацией, MOQ и объёмом партии");
  const costKeys=["import_per_unit_rub","sales_fixed_per_unit_rub","other_per_unit_rub","commission_pct","advertising_pct","tax_pct","returns_pct"];
  const costs=e.verified===true&&fresh(e.checked_at)&&Array.isArray(e.source_urls)&&e.source_urls.length>0&&e.source_urls.every(validUrl)&&costKeys.every(k=>finite(e[k])&&e[k]>=0&&(!k.endsWith("_pct")||e[k]<=100))&&(e.commission_pct+e.advertising_pct+e.tax_pct+e.returns_pct)<100;
  if(!costs)reasons.push("Полная себестоимость, комиссии, логистика, реклама, налоги и возвраты не подтверждены");
  let economics=null;
  if(costs&&positive(c.unit_rub)&&positive(targetPrice)&&Number.isInteger(c.quote_quantity)){
    const deductions=(e.commission_pct+e.advertising_pct+e.tax_pct+e.returns_pct)/100;
    const profit=round(targetPrice*(1-deductions)-c.unit_rub-e.import_per_unit_rub-e.sales_fixed_per_unit_rub-e.other_per_unit_rub);
    const margin=round(profit/targetPrice*100);
    const batch=round((c.unit_rub+e.import_per_unit_rub)*c.quote_quantity);
    economics={target_price_rub:targetPrice,net_profit_per_unit_rub:profit,net_margin_pct:margin,goods_and_import_batch_rub:batch,quantity:c.quote_quantity};
    if(margin<p.target_net_margin_pct)reasons.push("Чистая маржа при консервативной цене ниже целевой");
    if(batch<p.budget_min_rub||batch>p.budget_max_rub)reasons.push("Стоимость проверенной партии вне бюджета 5 000–300 000 ₽");
  }
  if(String(record.review_status||"").startsWith("reject"))reasons.push("Товар отклонён исследователем");
  const demandReady=periodSalesValid&&sales.units_sold>0&&market.platform_count>=p.minimum_marketplaces&&!market.price_anomaly;
  const supplierReady=c.match_verified===true&&c.variant_key===variant&&validUrl(c.url);
  const candidate=demandReady&&supplierReady&&!reasons.some(x=>x.includes("устарело")||x.includes("аномально")||x.includes("отклонён"));
  const approved=reasons.length===0&&economics!==null;
  if(market.platform_count===2)warnings.push("Две площадки — минимальный порог; желательно третье независимое предложение");
  return {status:approved?"approved":candidate?"candidate":"watch",reasons,warnings,market,sales:periodSalesValid?{units_sold:sales.units_sold,period_days:sales.period_days,platform:sales.platform,observed_at:sales.observed_at}:null,economics};
}
if(typeof module!=="undefined")module.exports={evaluate};
