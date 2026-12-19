const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const http = require('node:http');
const path = require('node:path');
const { chromium } = require('playwright');

const repo = path.resolve(__dirname, '..');
const screenshotDir = process.env.RADAR_SCREENSHOTS || path.join(require('node:os').tmpdir(), 'product-radar-screenshots');
const mime = {
  '.html':'text/html; charset=utf-8', '.js':'text/javascript; charset=utf-8',
  '.json':'application/json; charset=utf-8', '.css':'text/css; charset=utf-8',
  '.png':'image/png', '.jpg':'image/jpeg', '.jpeg':'image/jpeg', '.webp':'image/webp', '.svg':'image/svg+xml', '.webmanifest':'application/manifest+json',
};
const ghPrefix = '/irman100/ProductRadar-Data/main/';
const sections = ['radar-research','radar-matches','radar-calculator','radar-history','radar-collector'];

function cleanPath(pathname) {
  let name = decodeURIComponent(pathname);
  if (name.endsWith('/')) name += 'index.html';
  const file = path.resolve(repo, '.' + name);
  if (['docs','data','web','collectors'].some(dir => file.startsWith(path.join(repo,dir) + path.sep))) return file;
  throw new Error('Forbidden path');
}

async function serve(req, res) {
  try {
    const file = cleanPath(new URL(req.url, 'http://localhost').pathname);
    const bytes = await fs.readFile(file);
    res.writeHead(200, {
      'Content-Type': mime[path.extname(file)] || 'application/octet-stream',
      'Cache-Control':'no-store',
    });
    res.end(bytes);
  } catch {
    res.writeHead(404);
    res.end('Not found');
  }
}

async function initContext(browser, options, origin) {
  const cachedImages = process.env.RADAR_PHOTO_CACHE ? JSON.parse(await fs.readFile(process.env.RADAR_PHOTO_CACHE,'utf8')) : {};
  const allowedImages = process.env.RADAR_LIVE_IMAGES === '1' || process.env.RADAR_PHOTO_CACHE ? new Set(
    Object.values(JSON.parse(await fs.readFile(path.join(repo,'docs/assets/radar-data.json'),'utf8')).photos)
      .flatMap(m => Object.values(m).map(x => x.url))
  ) : null;
  const pageErrors = [], localFailures = [];
  const ctx = await browser.newContext({...options, serviceWorkers:'block'});
  await ctx.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === origin) return route.continue();
    if (allowedImages?.has(url.href) && url.protocol === 'https:' && route.request().resourceType() === 'image') {
      const match = cachedImages[url.href];
      if (match) return route.fulfill({ path:match.file, contentType:match.mime });
      if (process.env.RADAR_LIVE_IMAGES === '1') return route.continue();
    }
    // Existing legacy panels point to GitHub raw; feed the actual checkout
    // JSON in the browser so this acceptance test is fully reproducible offline.
    if (url.hostname === 'raw.githubusercontent.com' && url.pathname.startsWith(ghPrefix)) {
      const file = cleanPath('/' + url.pathname.slice(ghPrefix.length));
      try {
        return await route.fulfill({ path:file, headers:{
          'access-control-allow-origin':'*',
          'content-type': mime[path.extname(file)] || 'application/octet-stream',
        }});
      } catch {
        localFailures.push(url.pathname);
        return route.fulfill({status:404});
      }
    }
    // External links are not followed. Old external image links fall back as
    // they would in a browser with unavailable merchant CDN.
    return route.abort();
  });
  const page = await ctx.newPage();
  page.setDefaultTimeout(8000);
  page.on('pageerror', err => pageErrors.push(err.message));
  page.on('response', r => {
    if (r.url().startsWith(origin + '/') && r.status() >= 400) localFailures.push(r.url());
  });
  return { ctx, page, pageErrors, localFailures };
}

async function screenshotSection(page, id, prefix='') {
  const section = page.locator('#' + id);
  await section.waitFor({state:'attached'});
  if (!await section.isVisible()) {
    await page.locator(`[href="#${id}"],[aria-controls="${id}"]`).filter({visible:true}).first().click();
  }
  await section.waitFor({state:'visible'});
  await section.evaluate(el => el.scrollIntoView({block:'start', behavior:'instant'}));
  await page.screenshot({path:path.join(screenshotDir,prefix + id + '.png'),animations:'disabled'});
}

async function verifyCalculator(page) {
  const panel = page.locator('#radar-calculator');
  const ready = panel.getByRole('button',{name:'Рассчитать',exact:true});
  await ready.click();
  await panel.getByText('Расчёт пока невозможен',{exact:true}).waitFor();
  const manual = panel.getByRole('button',{name:'Ввести свой сценарий'});
  if (await manual.isVisible()) await manual.click();
  await panel.locator('[name="currency"]').selectOption('RUB');
  const zeroCosts = await panel.locator('input[name^="i."],input[name^="s."],input[name^="r."]').all();
  assert.equal(zeroCosts.length,16);
  for (const input of zeroCosts) await input.fill('0');
  for (const [field, value] of Object.entries({
    quantity:'10', unitPrice:'100', salePrice:'240', 'i.international_freight':'200',
    'r.commission':'10', 's.advertising':'10', fixedLaunch:'50', reserve:'100',
    returnsBasis:'Тестовый сценарий, нулевые возвраты заданы явно.',
  })) await panel.locator('[name="' + field + '"]').fill(value);
  await ready.click();
  const results = panel.locator('.radar-calc-results');
  await results.getByText('Расчёт сценария',{exact:true}).waitFor();
  for (const [label, expected] of [
    ['Прибыль при продаже всей партии','810,00 ₽'],
    ['Полная себестоимость с ввозом','1 200,00 ₽ / партия'],
    ['Нужный стартовый капитал','1 350,00 ₽'],
  ]) {
    const raw = await results.locator('dl > div').filter({hasText:label}).locator('dd').innerText();
    assert.equal(raw.replace(/\s+/gu,' ').trim(), expected);
  }
  await results.evaluate(el => el.scrollIntoView({block:'center', behavior:'instant'}));
  await page.screenshot({path:path.join(screenshotDir,'radar-calculator-result.png'),animations:'disabled'});
}
async function assertNoOverflow(page, label) {
  const dimensions = await page.evaluate(() => ({
    viewport: document.documentElement.clientWidth, document: document.documentElement.scrollWidth,
    offending: [...document.querySelectorAll('body *')].filter(e => e.getBoundingClientRect().right > document.documentElement.clientWidth + 2).slice(0, 8).map(e => e.id || e.className || e.tagName),
  }));
  assert.ok(dimensions.document <= dimensions.viewport + 1, label + ': ' + JSON.stringify(dimensions));
}

async function main() {
  const server = http.createServer(serve);
  let browser;
  try {
    await new Promise((resolve,reject) => {
      server.once('error',reject); server.listen(0,'127.0.0.1',resolve);
    });
    const origin = 'http://127.0.0.1:' + server.address().port;
    await fs.mkdir(screenshotDir,{recursive:true});
    const executablePath = process.env.RADAR_CHROMIUM || undefined;
    browser = await chromium.launch({executablePath, args:['--disable-dev-shm-usage']});

    const desktop = await initContext(browser,{viewport:{width:1440,height:1000}},origin);
    const p = desktop.page;
    await p.goto(origin + '/docs/', {waitUntil:'networkidle'});
    await p.locator('#radar-research').waitFor();
    await p.getByText('Полка раздвижная для кухни настольная', {exact:false}).first().waitFor({state:'visible'});
    for (const id of sections) await screenshotSection(p,id);
    const allCards = p.locator('#radar-match-grid article[data-sku]');
    assert.equal(await allCards.count(),20);
    const search = p.locator('#radar-search');
    await search.fill('431991869');
    assert.equal(await allCards.count(),1);
    assert.equal(await allCards.first().getAttribute('data-sku'),'431991869');
    await p.locator('#radar-proof').selectOption('exact');
    assert.equal(await allCards.count(),0);
    await p.locator('#radar-proof').selectOption('direct');
    assert.equal(await allCards.count(),1);
    await screenshotSection(p,'radar-matches','example-');
    const photoCount = await p.locator('#radar-match-grid img').evaluateAll(imgs=>imgs.filter(i=>i.complete&&i.naturalWidth>0).length);
    console.log('Verified photos loaded on selected SKU:',photoCount);
    const offer = allCards.locator('details').filter({hasText:/Qingyuan/i}).first();
    if ((await offer.getAttribute('open')) === null) await offer.locator('summary').click();
    await offer.getByRole('button',{name:'Открыть в калькуляторе',exact:true}).click();
    await p.locator('#radar-calculator').getByText(/Артикул WB 431991869/).waitFor();
    await verifyCalculator(p);
    await p.locator('#radar-budget').fill('1400');
    await p.locator('#radar-budget-mode').selectOption('fit');
    assert.equal(await allCards.count(),1);
    await p.locator('#radar-budget').fill('1300');
    assert.equal(await allCards.count(),0);
    await p.locator('#radar-budget-mode').selectOption('all');
    await search.fill('');
    await p.locator('#radar-proof').selectOption('all');
    assert.equal(await allCards.count(),20);
    await p.locator('#radar-history-sku').selectOption('431991869');
    await p.locator('#radar-history-body').getByText(/Есть только одно наблюдение/).waitFor();
    assert.equal(await p.locator('#radar-history-body tbody tr').count(),1);
    const actualFixture = path.join(repo,'data/research/observations/2026-12-19-wildberries-f6d1bf7f812a6de0.json');
    await p.locator('#radar-local-file').setInputFiles(actualFixture);
    await p.getByText(/Структура читается: 20 строк.*не отправлен/).waitFor();
    await p.locator('#radar-local-file').setInputFiles({name:'invalid.json',mimeType:'application/json',buffer:Buffer.from('{}')});
    await p.getByText(/Не принят:.*Ничего не сохранено/).waitFor();
    await assertNoOverflow(p,'desktop research');
    assert.deepEqual(desktop.pageErrors,[]);
    assert.deepEqual(desktop.localFailures,[]);
    await desktop.ctx.close();

    const procurement = await initContext(browser,{viewport:{width:1440,height:1000}},origin);
    const q = procurement.page;
    await q.goto(origin + '/web/procurement/',{waitUntil:'networkidle'});
    await q.getByRole('heading',{name:'Закупки с расчётом прибыли'}).waitFor();
    await q.getByText(/Исследование: .*архив прежнего каталога/).waitFor();
    await q.locator('a[href="#radar-research"]').first().click();
    await q.locator('#radar-research').getByText('Полка раздвижная для кухни настольная', {exact:false}).first().waitFor();
    await screenshotSection(q,'radar-research','procurement-');
    assert.equal(new URL(q.url()).hash,'#radar-research');
    assert.deepEqual(procurement.pageErrors,[]);
    assert.deepEqual(procurement.localFailures,[]);
    await procurement.ctx.close();

    const mobile = await initContext(browser,{
      viewport:{width:390,height:844}, deviceScaleFactor:1, isMobile:true, hasTouch:true,
    },origin);
    const m = mobile.page;
    await m.goto(origin + '/docs/',{waitUntil:'networkidle'});
    await m.getByText('Полка раздвижная для кухни настольная',{exact:false}).first().waitFor();
    for (const id of sections) {
      await screenshotSection(m,id,'mobile-');
      await assertNoOverflow(m,'mobile #' + id);
    }
    assert.deepEqual(mobile.pageErrors,[]);
    assert.deepEqual(mobile.localFailures,[]);
    await mobile.ctx.close();

    // Separate synthetic fixture purely to prove that a second comparable run
    // renders nonzero deltas and a price graph. It never writes study data.
    const delta = await initContext(browser,{viewport:{width:1440,height:1000}},origin);
    const d = JSON.parse(await fs.readFile(path.join(repo,'docs/assets/radar-data.json'),'utf8'));
    const second = structuredClone(d.runs[0]);
    second.researched_at = new Date(Date.parse(second.researched_at) + 86400000).toISOString();
    second.observations[0].price_minor += 1234;
    second.observations[0].rating_count += 17;
    d.runs.push(second);
    await delta.ctx.route('**/docs/assets/radar-data.json', route => route.fulfill({json:d}));
    await delta.page.goto(origin + '/docs/',{waitUntil:'networkidle'});
    await delta.page.locator('#radar-history-sku').selectOption(second.observations[0].sku);
    await delta.page.getByRole('img',{name:'Изменение сопоставимой цены'}).waitFor();
    const syntheticRows = delta.page.locator('#radar-history-body tbody tr');
    assert.equal(await syntheticRows.count(),2);
    assert.deepEqual((await syntheticRows.last().locator('td').allTextContents()).slice(3).map(s=>s.replace(/\s+/gu,' ').trim()).filter((_,i)=>i!==1),['+12,34 ₽','+17']);
    assert.deepEqual(delta.pageErrors,[]);
    assert.deepEqual(delta.localFailures,[]);
    await delta.ctx.close();

    console.log(JSON.stringify({ok:true, browser:browser.version(), screenshots:screenshotDir},null,2));
  } finally {
    await browser?.close();
    await new Promise(resolve => server.close(resolve));
  }
}
main().catch(e=>{ console.error(e); process.exitCode = 1; });
