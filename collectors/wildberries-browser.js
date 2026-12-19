(options) => {
  // A standalone expression for browser_evaluate. It reads the rendered page
  // only: no navigation, background requests, credentials or retries.
  const fail = (message) => { throw new Error('Wildberries: ' + message); };
  const clean = (value) => String(value ?? '').replace(/\s+/gu, ' ').trim();
  const matches = (a, b) => clean(a).toLocaleLowerCase('ru') === clean(b).toLocaleLowerCase('ru');
  const shown = (el) => !!el?.getClientRects().length &&
    !el.closest('[hidden], [aria-hidden="true"]');
  const lines = (el) => (el?.innerText ?? '').split(/\r?\n/u).map(clean).filter(Boolean);
  const knownHost = (host) => host === 'www.wildberries.ru' || host === 'wildberries.ru';

  const { query, region, collector, limit = 20 } = options ?? {};
  const sort = options?.sort ?? 'По популярности';
  if (!clean(query) || !clean(region) || !clean(sort) ||
      !['playwright_mcp', 'embedded_browser'].includes(collector) ||
      !Number.isSafeInteger(limit) || limit < 1 || limit > 20) {
    fail('expected query, region, collector and limit 1–20');
  }

  const page = new URL(document.URL);
  if (page.protocol !== 'https:' || !knownHost(page.host) ||
      page.pathname !== '/catalog/0/search.aspx' ||
      !matches(page.searchParams.get('search'), query)) {
    fail('not the expected public search URL');
  }
  const main = document.querySelector('#mainContainer') ?? document.querySelector('main');
  const header = document.querySelector('#header') ?? document.querySelector('header');
  const guard = /проверяем браузер|подтвердите,? что вы (?:не робот|человек)|доступ ограничен|пройдите проверку|attention required|access denied/iu;
  if (guard.test(lines(document.body).slice(0, 80).join('\n')) ||
      Array.from(document.querySelectorAll('#wait_msg, iframe[title*="CAPTCHA" i], iframe[title*="challenge" i]')).some(shown)) {
    fail('verification or access restriction; stop without importing');
  }
  const title = Array.from(main?.querySelectorAll('h1') ?? []).find(shown);
  if (!shown(title) || !matches(title.innerText, query)) fail('search heading not verified');
  if (!shown(header) || !lines(header).some((line) => matches(line, region))) {
    fail('region not verified in the public header');
  }
  // The unopened sort button exposes the active sort. If the control was
  // changed or hidden, do not stamp another context on the observation.
  const sortMatches = Array.from(main?.querySelectorAll('button') ?? [])
    .filter((button) => shown(button) && matches(button.innerText, sort));
  if (sortMatches.length !== 1) fail('sort not verified');

  const parsePrice = (text) => {
    const m = clean(text).match(/^([0-9][0-9 ]*)(?:[,.]([0-9]{2}))?\s*₽$/u);
    if (!m) return null;
    const minor = Number(m[1].replace(/ /gu, '')) * 100 + Number(m[2] ?? 0);
    return Number.isSafeInteger(minor) && minor > 0 ? minor : null;
  };
  const cards = Array.from(main.querySelectorAll('[class*="catalogCard--"]')).filter(shown);
  if (!cards.length) fail('no visible product cards; selector or layout may have changed');
  const observations = [];
  const seen = new Set();
  for (const [index, card] of cards.entries()) {
    const nameEl = card.querySelector('h2');
    const linkEl = card.querySelector('a[href*="/detail.aspx"]');
    if (!shown(nameEl) || !shown(linkEl)) fail('unexpected product card at position ' + (index + 1));
    const name = clean(nameEl.innerText);
    const link = new URL(linkEl.href);
    const sku = link.pathname.match(/^\/catalog\/([0-9]+)\/detail\.aspx$/u)?.[1];
    if (!name || !sku || link.protocol !== 'https:' || !knownHost(link.host)) {
      fail('invalid name or product link at position ' + (index + 1));
    }
    const delivery = card.querySelector('a[href*="/lk/basket"]');
    // Known evidence of availability from the search UI. A missing delivery
    // action does not mean zero stock: omit the row but keep its real rank.
    if (!shown(delivery) || !clean(delivery.innerText)) continue;
    if (seen.has(sku)) fail('ambiguous duplicate SKU in the sample');
    seen.add(sku);
    const priceEls = Array.from(card.querySelectorAll('ins')).filter(shown);
    const price = priceEls.length === 1 ? parsePrice(priceEls[0].innerText) : null;
    const text = lines(card).join('\n');
    const rate = text.match(/(?:^|\n)([0-5](?:[,.][0-9]+)?)\s*·\s*([0-9][0-9 ]*)\s+оцен(?:ка|ки|ок)(?:\n|$)/u);
    const r = rate ? Number(rate[1].replace(',', '.')) : null;
    const c = rate ? Number(rate[2].replace(/ /gu, '')) : null;
    observations.push({
      sku, name, price_minor: price, currency: 'RUB',
      price_type: price !== null && /(?:^|\n)с WB Кошельком(?:\n|$)/iu.test(text) ? 'wb_wallet' : null,
      rating: r !== null && r >= 1 && r <= 5 ? r : null,
      rating_count: Number.isSafeInteger(c) && c >= 0 ? c : null,
      position: index + 1, source_url: link.origin + link.pathname,
    });
    if (observations.length === limit) break;
  }
  if (observations.length !== limit) {
    fail('only ' + observations.length + ' of ' + limit + ' visible available results; no full snapshot');
  }
  return {
    schema_version: 1, marketplace: "wildberries", query: page.searchParams.get("search").trim(), region: clean(region),
    sort: clean(sort), researched_at: new Date().toISOString(), source_url: page.href,
    collector, status: 'ok', observations,
  };
}
