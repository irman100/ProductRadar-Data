const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');

const source = fs.readFileSync(path.resolve(__dirname, '../collectors/wildberries-browser.js'), 'utf8');
const selector = {
  search: '#mainContainer',
  header: '#header',
  card: '[class*="catalogCard--"]',
  product: 'a[href*="/detail.aspx"]',
  basket: 'a[href*="/lk/basket"]',
  challenge: '#wait_msg, iframe[title*="CAPTCHA" i], iframe[title*="challenge" i]',
};
const options = {
  query: 'органайзер для кухни',
  region: 'Москва',
  sort: 'По популярности',
  collector: 'embedded_browser',
  limit: 1,
};

function element(innerText = '', { href, visible = true, hidden = false, children = {} } = {}) {
  const all = (sel) => children[sel] ?? [];
  return {
    innerText, href,
    getClientRects: () => visible ? [{}] : [],
    closest: () => hidden ? {} : null,
    querySelector: (sel) => all(sel)[0] ?? null,
    querySelectorAll: all,
  };
}

function card({
  sku = '40827252', title = 'DArHome\n/\nПолка раздвижная',
  price = '579\xa0₽', label = 'с\xa0WB\xa0Кошельком', ratings = '4,8\n· 34\xa0975 оценок',
  delivery = '22 декабря', visible = true, hidden = false, href,
} = {}) {
  return element(['ХОРОШАЯ ЦЕНА', price, '2 650 ₽', label, title, ratings, delivery].join('\n'), {
    visible, hidden,
    children: {
      h2: [element(title)],
      [selector.product]: [element('', { href: href ?? 'https://www.wildberries.ru/catalog/' + sku + '/detail.aspx?x=tracking' })],
      [selector.basket]: delivery === null ? [] : [element(delivery)],
      ins: price === null ? [] : [element(price)],
    },
  });
}

function collect({
  cards = [card()], region = 'Москва', sort = 'По популярности',
  heading = 'Органайзер для кухни', body = '', challenge = false, page,
  params = options,
} = {}) {
  const query = new URLSearchParams({search: options.query});
  const document = element('', {
    children: {
      [selector.search]: [element('', {
        children: { h1: [element(heading)], button: [element(sort)], [selector.card]: cards },
      })],
      [selector.header]: [element(region + '\nRUB')],
      [selector.challenge]: challenge ? [element()] : [],
    },
  });
  document.URL = page ?? 'https://www.wildberries.ru/catalog/0/search.aspx?' + query;
  document.body = element(body);
  const sandbox = { document, URL, options: params };
  return JSON.parse(JSON.stringify(vm.runInNewContext('(' + source + ')(options)', sandbox)));
}

test('reads displayed wallet pricing and exact rating count; strips tracking from source', () => {
  const result = collect();
  assert.equal(result.schema_version, 1);
  assert.equal(result.collector, 'embedded_browser');
  assert.equal(result.marketplace, 'wildberries');
  assert.equal(result.status, 'ok');
  assert.equal(result.region, 'Москва');
  assert.equal(result.sort, 'По популярности');
  assert.ok(Math.abs(Date.now() - Date.parse(result.researched_at)) < 1000);
  assert.deepEqual(result.observations, [{
    sku: '40827252', name: 'DArHome / Полка раздвижная', price_minor: 57900, currency: 'RUB',
    price_type: 'wb_wallet', rating: 4.8, rating_count: 34975, position: 1,
    source_url: 'https://www.wildberries.ru/catalog/40827252/detail.aspx',
  }]);
});

test('nullable fields stay null and optional decimal retail price is exact', () => {
  let row = collect({cards: [card({price: null, ratings: 'Нет оценок'})]}).observations[0];
  assert.equal(row.price_minor, null);
  assert.equal(row.price_type, null);
  assert.equal(row.rating, null);
  assert.equal(row.rating_count, null);
  row = collect({cards: [card({price: '1\u202f421,30 ₽', label: '', ratings: '5 · 2 оценки'})]}).observations[0];
  assert.equal(row.price_minor, 142130);
  assert.equal(row.price_type, null);
  assert.equal(row.rating_count, 2);
});

test('ignores hidden cards and counts visible nonavailable card in positions', () => {
  const result = collect({cards: [card({visible:false}), card({delivery:null}), card({hidden:true}), card()]});
  assert.equal(result.observations[0].position, 2);
});

test('stops on CAPTCHA/denial without a result', () => {
  assert.throws(() => collect({body:'Проверяем браузер'}), /verification or access restriction/);
  assert.throws(() => collect({challenge:true}), /verification or access restriction/);
  assert.throws(() => collect({body:'Доступ ограничен'}), /verification or access restriction/);
});

test('rejects mismatched context, foreign product URL, ambiguous duplicates and short samples', () => {
  assert.throws(() => collect({region:'Казань'}), /region not verified/);
  assert.throws(() => collect({sort:'По цене'}), /sort not verified/);
  assert.throws(() => collect({heading:'Полки'}), /heading not verified/);
  assert.throws(() => collect({page:'https://wildberries.ru/catalog/0/search.aspx?search=other'}), /expected public search/);
  assert.throws(() => collect({cards:[card({href:'https://example.com/catalog/123/detail.aspx'})]}), /invalid name or product link/);
  assert.throws(() => collect({cards:[card(),card()], params:{...options,limit:2}}), /duplicate SKU/);
  assert.throws(() => collect({params:{...options,limit:2}}), /no full snapshot/);
});
