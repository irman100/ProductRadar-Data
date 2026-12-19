(() => {
  'use strict';
  const script = document.currentScript;
  const host = document.getElementById('radar-research');
  if (!host) return;
  const relative = new URL(script.dataset.radarAssets || '.', document.baseURI);
  const el = (tag, cls, value) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value !== undefined) node.textContent = value;
    return node;
  };
  const append = (node, ...children) => { node.append(...children.filter(Boolean)); return node; };
  const amount = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });
  const decimal = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 4 });
  const rub = n => Number.isFinite(n) ? amount.format(n) + ' ₽' : 'не показана';
  const value = n => Number.isFinite(n) ? amount.format(n) : 'нет данных';
  const url = raw => {
    try { const u = new URL(raw); return u.protocol === 'https:' && !u.username && !u.password ? u.href : null; }
    catch { return null; }
  };
  const link = (href, label) => {
    const safe = url(href);
    if (!safe) return null;
    const a = el('a','rr-link',label); a.href = safe; a.target = '_blank'; a.rel = 'noopener noreferrer'; return a;
  };
  const internal = (hash,label) => { const a=el('a',null,label); a.href='#'+hash; return a; };
  const tag = (text,warn=false) => el('span','rr-tag'+(warn?' rr-tag-warn':''),text);
  const section = (id,title,sub) => {
    const s=el('section','rr-section'); s.id=id;
    return append(s,el('h3',null,title),sub?el('p','rr-muted',sub):null);
  };
  const control = (tagName,id,label) => {
    const n=el(tagName); n.id=id;
    const l=el('label',null,label); l.htmlFor=id; l.append(n); return { node:n,label:l };
  };
  const options = (select, pairs, selected) => { select.replaceChildren(...pairs.map(([v,t])=>{const o=el('option',null,t);o.value=v;return o;})); if(selected !== undefined)select.value=selected; };
  const photoBox = (photo,label) => {
    const box=el('figure'); const fallback=el('div','rr-no-photo','Фото не подтверждено');
    if (photo && url(photo.url) && url(photo.source_url)) {
      const img=el('img'); img.alt=label; img.loading='lazy'; img.referrerPolicy='no-referrer';
      fallback.hidden=true;
      img.addEventListener('error',()=>{img.hidden=true;fallback.textContent='Фото не загрузилось';fallback.hidden=false;},{once:true});
      img.src=url(photo.url);
      append(box,img,fallback,append(el('figcaption'),link(photo.source_url,label+' · источник')));
    } else append(box,fallback,el('figcaption',null,label));
    return box;
  };
  const typeLabel = {wb_wallet:'с WB Кошельком',standard:'обычная цена',platform_wallet:'с кошельком площадки',member:'для участников',other_conditional:'условная цена'};
  const matches = {exact_variant_evidenced:'Точный вариант подтверждён',similar_configuration:'Похожая комплектация',functional_analog:'Функциональный аналог',
    same_model_unconfirmed:'Модель не подтверждена',materially_different:'Существенное отличие',contradictory_listing:'Данные карточки противоречат друг другу'};
  const offerId = offer => String(offer?.source_url||'').match(/_(\d+)\.html(?:[?#]|$)/)?.[1];
  const wide = n => Number.isFinite(n) && n > 0;
  const tierLabel = (t,i) => {
    const p = t.price_min===t.price_max || t.price_max==null ? decimal.format(t.price_min) : decimal.format(t.price_min)+'–'+decimal.format(t.price_max);
    let qty='диапазон партии не указан';
    if (t.quantity_min!=null) qty=t.quantity_max!=null ? value(t.quantity_min)+'–'+value(t.quantity_max) : 'от '+value(t.quantity_min);
    return (i+1)+'. '+p+' '+t.currency+(t.unit?' / '+t.unit:' / единица не указана')+' · '+qty;
  };
  const readSnapshot = (d) => {
    if (!d || d.schema_version!==1 || d.status!=='ok' || !Array.isArray(d.observations) || !d.observations.length || d.observations.length>100) return false;
    const skus=new Set();
    if (!/^\d{4}-\d{2}-\d{2}(?:T.+)?$/.test(d.researched_at||'') || ![d.marketplace,d.query,d.region,d.sort].every(s=>typeof s==='string' && s.trim()) || !url(d.source_url)) return false;
    return d.observations.every((x,i,rows)=>{
      if (!x || typeof x.sku!=='string' || !x.sku || skus.has(x.sku) || !(typeof x.name==='string' && x.name.trim()) || !url(x.source_url)
        || !(Number.isInteger(x.position)&&x.position>0) || (i>0&&x.position<=rows[i-1].position)
        || (x.price_minor!==null&&!(Number.isInteger(x.price_minor)&&x.price_minor>0))
        || (x.rating_count!==null&&!(Number.isInteger(x.rating_count)&&x.rating_count>=0)))return false;
      skus.add(x.sku); return true;
    });
  };
  const casefold = s => String(s||'').trim().toLocaleLowerCase('ru').replace(/\s+/gu,' ');
  const scope = run => [run.marketplace,run.query,run.region,run.sort].map(casefold).join('\u0000');
  const stamp = run => run.researched_at;

  async function main(){
    const embedded=document.getElementById('radar-embedded-data');
    let data;
    if(embedded) data=JSON.parse(embedded.textContent);
    else {
      const res=await fetch(new URL('radar-data.json',relative),{cache:'no-cache'});
      if(!res.ok)throw Error('HTTP '+res.status);
      data=await res.json();
    }
    if(data.schema_version!==1 || !Array.isArray(data.runs) || !data.runs.every(readSnapshot) || !Array.isArray(data.research?.items)) throw Error('несовместимый снимок');
    const base=data.runs.find(r=>r.marketplace==='wildberries'&&r.researched_at.slice(0,10)===data.research.researched_at&&r.observations.some(x=>x.sku===data.research.items[0]?.wb_sku));
    if(!base) throw Error('снимок Wildberries не найден');
    const current=data.runs.filter(r=>scope(r)===scope(base)).sort((a,b)=>Date.parse(stamp(b))-Date.parse(stamp(a)))[0]||base;
    const index=new Map(data.research.items.map(x=>[x.wb_sku,x]));
    const allOffers=data.research.items.flatMap(x=>x.platforms?.alibaba?.offers||[]);
    const stats=[
      [current.observations.length,'товаров Wildberries'],
      [allOffers.length,'кандидатов Alibaba'],
      [allOffers.filter(x=>x.match_status==='exact_variant_evidenced').length,'точных совпадений'],
      [stamp(current).slice(0,10),'дата витрины']
    ];
    const hero=append(el('div','rr-hero'),el('span','rr-kicker','Product Radar / исследование витрины'),el('h2',null,'Wildberries ↔ Китай'),
      el('p',null,'Сопоставляйте конкретные артикулы, проверяйте упаковку и считайте полную стоимость партии. Счётчик оценок не означает продажи.'),
      append(el('div','rr-metrics'),...stats.map(([n,t])=>append(el('div','rr-metric'),el('b',null,n),el('small',null,t)))));
    const nav=el('nav','rr-nav');nav.setAttribute('aria-label','Разделы исследования');
    append(nav,internal('radar-matches','Сопоставление'),internal('radar-calculator','Калькулятор'),internal('radar-profit','Profit Radar'),internal('radar-history','История'),internal('radar-collector','Локальный сбор'));
    const comparing=section('radar-matches','Сопоставление товаров','Москва · '+current.query+' · '+current.sort+'. Предложения ниже не являются рекомендациями к закупке.');
    const calculator=section('radar-calculator','Себестоимость, маржа и капитал','Добавьте фактические расходы. Пустое поле не считается нулём; введённые суммы дают сценарий, а не прогноз.');
    const profit=section('radar-profit','Profit Radar: три сценария и бюджеты','Базовый, оптимистичный и пессимистичный расчёты из локального отчёта. Никакие файлы и цифры расходов не отправляются на сервер.');
    const history=section('radar-history','История наблюдений и динамика','Сопоставляются только тот же артикул, регион, запрос, сортировка, валюта и тип цены. Оценки показываются отдельно от цены.');
    const collector=section('radar-collector','Локальный сбор данных','Этот сайт не управляет Windows напрямую и не запрашивает токены. Сбор через обычный браузер и импорт запускаются под вашим контролем.');
    host.replaceChildren(hero,nav,comparing,calculator,profit,history,collector);
    const profitBox=el('div');profitBox.id='radar-profit-mount';profit.append(profitBox);
    if(window.RadarProfitView) window.RadarProfitView.mount(profitBox,data.profit||{});
    else profitBox.append(el('p','rr-note','Не удалось загрузить Profit Radar.'));
    const calcBox=el('div');calcBox.id='radar-calc-mount';calculator.append(calcBox);
    const q=control('input','radar-search','Товар, артикул или поставщик');q.node.type='search';q.node.placeholder='например, лоток';
    const proof=control('select','radar-proof','Достоверность предложения');
    options(proof.node,[['all','Все'],['direct','Есть прямая карточка Alibaba'],['catalogue','Только выдача или объявление'],['missing','Нет подходящего предложения'],['exact','Есть точное совпадение']]);
    const budget=control('input','radar-budget','Лимит стартового бюджета, ₽');budget.node.type='number';budget.node.min=1;budget.node.step=1;budget.node.placeholder='Не задан';
    const budgetMode=control('select','radar-budget-mode','Показывать с бюджетом');
    options(budgetMode.node,[['all','Любой статус'],['fit','Расчёт в бюджете'],['unknown','Без расчёта']]);
    const status=el('p','rr-muted');status.id='radar-result-status';status.setAttribute('role','status');
    const budgetHint=el('p','rr-note','Стартовый бюджет проверяется по рассчитанному капиталу, а не по цене Alibaba × MOQ. Свяжите расчёт с карточкой: нерассчитанные предложения остаются с пометкой.');
    const grid=el('div','rr-grid');grid.id='radar-match-grid';
    append(comparing,append(el('div','rr-controls'),q.label,proof.label,budget.label,budgetMode.label),budgetHint,status,grid);
    const reverse = data.research.reverse_examples?.[0];
    if(reverse?.wb_source_url && reverse.source_url){
      const sample=append(el('details','rr-offer'),el('summary',null,'Проверенный пример поиска Китай → Россия'),
        el('p','rr-muted',reverse.match_note),
        append(el('div','rr-pair'),link(reverse.source_url,'Исходный товар Alibaba ↗'),link(reverse.wb_source_url,'Функциональный аналог WB ↗')));
      comparing.append(sample);
    }
    const costs=new Map();
        const calc=window.RadarCalculator?.mount(calcBox,{fx:{cny:data.cny,usd:data.research.reference_fx?.USD,eur:data.research.reference_fx?.EUR},onResult: (result, previous)=>{
      if(!result && previous?.sku) costs.delete(previous.sku);
      else if(result && result.sku && Number.isFinite(result.startupCapital))costs.set(result.sku,result.startupCapital);
      draw();
    }});
    if(!calc)calcBox.append(el('p','rr-note','Не удалось загрузить калькулятор.'));
    function goCalc(product,offer){
      if(!calc)return;
      calc.seed({product,offer});
      calculator.scrollIntoView({block:'start'});
      calcBox.querySelector('[name="quantity"]')?.focus({preventScroll:true});
    }
    function offerCard(offer,product,leading){
      const o=el('details','rr-offer'); if(leading)o.open=true;
      append(o,el('summary',null,offer.supplier_name||offer.title||'Поставщик не указан'),
        append(el('p','rr-meta'),tag(offer.evidence_kind==='direct_public_page'?'Прямая карточка':'Выдача / объявление'),
          tag(matches[offer.match_status]||'Соответствие не подтверждено',offer.match_status!=='exact_variant_evidenced')));
      const pack=offer.package||{};
      const dimensions=wide(pack.length_cm)&&wide(pack.width_cm)&&wide(pack.height_cm)?[pack.length_cm,pack.width_cm,pack.height_cm].map(x=>amount.format(x)).join(' × ')+' см':'размеры не показаны';
      append(o,el('p',null,'MOQ: '+value(offer.moq)+(offer.moq_unit?' '+unit(offer.moq_unit):offer.moq?' (единица не показана)':'')+' · упаковка: '+dimensions+' · '+(wide(pack.gross_kg)?amount.format(pack.gross_kg)+' кг брутто':'вес не показан')),
        pack.not_usable?el('p','rr-note','Не использовать эту упаковку для расчёта доставки.'):null,
        ...((offer.price_tiers||[]).length?offer.price_tiers.map((t,i)=>el('p','rr-meta',tierLabel(t,i))):[el('p','rr-muted','Цена не показана')]),
        offer.price_kind==='promotional_listing'?el('p','rr-note','Временная промоцена; не котировка.'):null,
        el('p','rr-muted',offer.match_note||'Проверка соответствия не проводилась.'),
        (offer.specifications||[]).length?append(el('ul'),...offer.specifications.map(x=>el('li',null,x))):el('p','rr-muted','Характеристики не показаны.'));
      const b=el('button',null,'Открыть в калькуляторе');b.type='button';b.disabled=!calc;b.addEventListener('click',()=>goCalc(product,offer));
      if(!leading)append(o,photoBox(data.photos?.alibaba?.[offerId(offer)],'Фото карточки Alibaba'));
      append(o,append(el('div','rr-pair'),link(offer.source_url,'Карточка Alibaba ↗'),offer.evidence_url!==offer.source_url?link(offer.evidence_url,'Источник цифр ↗'):null,link(offer.supplier_url,'Профиль поставщика ↗'),b));
      return o;
    }
    function unit(s){return {piece:'шт.',set:'компл.',pack:'уп.'}[s]||s;}
    function draw(){
      const query=casefold(q.node.value), lim=budget.node.value.trim()?Number(budget.node.value):null;
      const filtered=current.observations.filter(p=>{
        const item=index.get(p.sku), offers=item?.platforms?.alibaba?.offers||[];
        if(query&&!casefold([p.sku,p.name,item?.query_zh,...offers.map(x=>x.supplier_name)].join(' ')).includes(query))return false;
        if(proof.node.value==='direct'&&!offers.some(x=>x.evidence_kind==='direct_public_page'))return false;
        if(proof.node.value==='catalogue'&&(!offers.length||offers.some(x=>x.evidence_kind==='direct_public_page')))return false;
        if(proof.node.value==='missing'&&offers.length)return false;
        if(proof.node.value==='exact'&&!offers.some(x=>x.match_status==='exact_variant_evidenced'))return false;
        if(budgetMode.node.value==='fit'&&(!wide(lim)||!costs.has(p.sku)||costs.get(p.sku)>lim))return false;
        return budgetMode.node.value!=='unknown'||!costs.has(p.sku);
      });
      status.textContent='Показано '+filtered.length+' из '+current.observations.length+(budgetMode.node.value==='fit'&&!wide(lim)?' · сначала введите положительный лимит':'');
      grid.replaceChildren(...(filtered.length?filtered.map(card):[el('p','rr-note','Нет товаров по выбранным условиям.')]));
    }
    function card(p){
      const item=index.get(p.sku);
      const offers=item?.platforms?.alibaba?.offers||[];
      const first=offers.find(o=>data.photos?.alibaba?.[offerId(o)])||offers[0];
      const root=el('article','rr-card');root.dataset.sku=p.sku;
      const b=el('div','rr-card-body');
      append(root,append(el('div','rr-photo-grid'),
        photoBox(data.photos?.wildberries?.[p.sku],'Фото карточки WB'),
        photoBox(data.photos?.alibaba?.[offerId(first)],'Фото аналога Alibaba')),b);
      append(b,append(el('div','rr-pair'),tag('WB #'+p.sku),tag('Позиция '+p.position),tag('Alibaba: '+offers.length)),
        el('h4',null,p.name),el('p','rr-muted',(p.price_minor==null?'Цена не показана':rub(p.price_minor/100))+' · '+(typeLabel[p.price_type]||'тип цены не указан')+' · '+value(p.rating)+' рейтинг · '+value(p.rating_count)+' оценок'));
      const limit=Number(budget.node.value);
      const cap=costs.get(p.sku);
      const btext=cap===undefined?'Бюджет: не рассчитано':'Капитал: '+rub(cap)+(wide(limit)?(cap<=limit?' · в бюджете':' · выше бюджета'):'');
      append(b,tag(btext,cap===undefined||wide(limit)&&cap>limit),link(p.source_url,'Открыть Wildberries ↗'));
      if(item?.match_checks)append(b,el('p','rr-muted',item.match_checks));
      if(item?.query_zh)append(b,el('p','rr-muted','Поисковый запрос: '+item.query_zh));
      if(!offers.length)append(b,el('p','rr-note',item?.platforms?.alibaba?.note||'Подходящее предложение Alibaba не подтверждено.'));
      for(const o of (first?[first,...offers.filter(o=>o!==first)]:[]))b.append(offerCard(o,p,o===first));
      append(b,el('p','rr-muted','1688: '+(item?.platforms?.['1688']?.offers?.length?'есть наблюдения':'нет подтверждённых предложений')));
      return root;
    }
    for(const n of [q.node,proof.node,budget.node,budgetMode.node])n.addEventListener(n.tagName==='SELECT'?'change':'input',draw);
    draw();
    drawHistory(data, base, current, history);
    collectorTools(collector);
  }

  function drawHistory(data,base,current,history){
    const select=control('select','radar-history-sku','Артикул на Wildberries');
    const known=new Map();
    for(const run of [current,...data.runs.filter(r=>scope(r)===scope(base))])for(const p of run.observations)if(!known.has(p.sku))known.set(p.sku,p.name);
    options(select.node,[...known].map(([sku,name])=>[sku,sku+' · '+name]));
    const report=el('div');report.id='radar-history-body';
    append(history,append(el('div','rr-controls'),select.label),report);
    function draw(){
      const rows=data.runs.filter(r=>scope(r)===scope(base)).map(r=>[r,r.observations.find(x=>x.sku===select.node.value)]).filter(x=>x[1]).sort((a,b)=>Date.parse(stamp(a[0]))-Date.parse(stamp(b[0])));
      const tr=(tagName,...s)=>append(el('tr'),...s.map(v=>el(tagName,null,v)));
      const tbody=el('tbody');const lines=[];
      for(let i=0;i<rows.length;i++){
        const [run,p]=rows[i];const old=i?rows[i-1]:null;
        const prior=old?.[1];
        const diff=prior&&dateComparable(old[0],run)&&p.price_minor!=null&&prior.price_minor!=null&&p.price_type&&p.price_type===prior.price_type&&p.currency===prior.currency?(p.price_minor-prior.price_minor)/100:null;
        const ratings=prior&&dateComparable(old[0],run)&&p.rating_count!=null&&prior.rating_count!=null?p.rating_count-prior.rating_count:null;
        const signed=(n,s='')=>n===null?'—':(n>0?'+':'')+amount.format(n)+s;
        tbody.append(tr('td',stamp(run),p.price_minor==null?'—':p.currency==='RUB'?rub(p.price_minor/100):amount.format(p.price_minor/100)+' '+p.currency,typeLabel[p.price_type]||'не указан',signed(diff,p.currency==='RUB'?' ₽':' '+p.currency),value(p.rating_count),signed(ratings)));
        if(p.price_minor!=null&&p.price_type)lines.push([stamp(run),p.price_minor/100,p.currency,p.price_type]);
      }
      const table=append(el('table'),append(el('thead'),tr('th','Наблюдение','Цена','Тип цены','Изменение цены','Оценок','Изменение оценок')),tbody);
      const comp=lines.length>=2&&rows.every((r,i)=>!i||dateComparable(rows[i-1][0],r[0]))&&lines.every(l=>l[2]===lines[0][2]&&l[3]===lines[0][3]);
      const message=rows.length===1?'Есть только одно наблюдение. Динамика появится после второго сопоставимого снимка.':
        !rows.length?'Наблюдений для этого артикула нет.':!comp?'Не все цены сопоставимы; график не строится.':'Разница в оценках не отражает продажи.';
      report.replaceChildren(el('p','rr-note',message),comp?chart(lines):el('div'),append(el('div','rr-wrap'),table));
    }
    select.node.addEventListener('change',draw);draw();
  }
  function dateComparable(a,b){
    const sa=stamp(a),sb=stamp(b);
    if(sa.length===10||sb.length===10)return sa.slice(0,10)<sb.slice(0,10);
    return Date.parse(sa)<Date.parse(sb);
  }
  function chart(lines){
    const s=document.createElementNS('http://www.w3.org/2000/svg','svg');
    s.setAttribute('viewBox','0 0 640 160');s.setAttribute('role','img');s.setAttribute('aria-label','Изменение сопоставимой цены');
    const ps=lines.map(r=>r[1]),min=Math.min(...ps),max=Math.max(...ps);
    const xs=lines.map((_,i)=>29+i*580/(lines.length-1));
    const ys=ps.map(p=>max===min?80:132-(p-min)*107/(max-min));
    const line=document.createElementNS(s.namespaceURI,'polyline');line.setAttribute('points',xs.map((x,i)=>x+','+ys[i]).join(' '));line.setAttribute('stroke','#11634e');line.setAttribute('stroke-width','4');line.setAttribute('fill','none');s.append(line);
    xs.forEach((x,i)=>{const a=document.createElementNS(s.namespaceURI,'circle');a.setAttribute('cx',x);a.setAttribute('cy',ys[i]);a.setAttribute('r',5);a.setAttribute('fill','#11634e');
      const title=document.createElementNS(s.namespaceURI,'title');title.textContent=lines[i][0]+': '+amount.format(ps[i])+' '+lines[i][2];a.append(title);s.append(a);});
    return append(el('div','rr-chart'),s);
  }
  function collectorTools(section){
    const example=String.fromCharCode(36)+'env:ProgramData + "\\ProductRadarRunner\\Tools\\radar-runner.ps1"';
    const code='& ('+example+') -CheckOnly\n& ('+example+')';
    const copy=el('button','rr-quiet','Копировать команды PowerShell');copy.type='button';
    const f=control('input','radar-local-file','Проверить структуру локального JSON');f.node.type='file';f.node.accept='.json,application/json';
    const feedback=el('p','rr-muted');feedback.id='radar-local-feedback';feedback.setAttribute('role','status');
    copy.addEventListener('click',async()=>{try{await navigator.clipboard.writeText(code);feedback.textContent='Команды скопированы.';}
      catch{feedback.textContent='Буфер недоступен. Команды можно выделить и скопировать вручную.';}});
    f.node.addEventListener('change',async()=>{
      const file=f.node.files?.[0];if(!file)return;
      try{
        if(file.size>2e6)throw Error('файл больше 2 МБ');
        const d=JSON.parse((await file.text()).replace(/^\uFEFF/,''));
        if(!readSnapshot(d))throw Error('файл не похож на завершённый снимок');
        feedback.textContent='Структура читается: '+d.observations.length+' строк. Файл не отправлен и не добавлен в историю; для строгой проверки используйте локальный импортер.';
      }catch(e){feedback.textContent='Не принят: '+e.message+'. Ничего не сохранено.';}
    });
    section.append(el('p','rr-muted','Закрытая панель задач запускается через отдельный приватный HTTPS-адрес. Публичный сайт не принимает ключи оператора.'));
    append(section,el('p','rr-note','1688: доступ с пользовательского Windows-ПК ещё не проверен. Не обходите CAPTCHA или отказ в доступе.'),
      el('p','rr-muted','Команды действуют только после установки локального контроля. Возможный удалённый запуск: вручную из приватного репозитория с выделенным Windows-раннером.'),
      el('pre',null,code),copy,append(el('div','rr-controls'),f.label),feedback);
  }
  main().catch(err=>{host.replaceChildren(append(el('div','rr-section'),el('h2',null,'Исследование пока не загружено'),
    el('p','rr-note','Не удалось открыть встроенный снимок: '+err.message+'. Старые разделы сайта не изменены.')));});
})();
