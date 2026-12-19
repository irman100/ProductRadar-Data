const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const http = require('node:http');
const path = require('node:path');
const {chromium} = require('playwright');

const repo = path.resolve(__dirname,'..');
const MIME = {'.html':'text/html; charset=utf-8','.css':'text/css; charset=utf-8','.js':'text/javascript; charset=utf-8',
  '.json':'application/json; charset=utf-8','.svg':'image/svg+xml','.png':'image/png','.webmanifest':'application/manifest+json'};
const oldCache='product-radar-shell-v3';
const otherCache='unrelated-fixture-v1';
const oldSW=`
self.addEventListener('install',event=>event.waitUntil((async()=>{
 await (await caches.open('${oldCache}')).put('/stale',new Response('old radar bytes'));
 await (await caches.open('${otherCache}')).put('/stale',new Response('unrelated'));
 await self.skipWaiting();
})()));
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
`;
async function serverFor(dir){
  let legacy=false;
  const server=http.createServer(async(req,res)=>{
    const u=new URL(req.url,'http://127.0.0.1');
    const p=decodeURIComponent(u.pathname);
    if(p==='/warm-old'){res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'});res.end('<!doctype html><title>Test</title>');
      return;}
    if(p==='/sw.js'&&legacy){
      res.writeHead(200,{'Content-Type':MIME['.js'],'Cache-Control':'no-store'});res.end(oldSW);return;
    }
    const name=path.resolve(dir,'.'+(p==='/'?'/index.html':p));
    if(!name.startsWith(dir+path.sep)){res.writeHead(404);res.end();return;}
    try {const b=await fs.readFile(name);res.writeHead(200,{'Content-Type':MIME[path.extname(name)]||'application/octet-stream','Cache-Control':'no-store'});
      res.end(b);
    }catch{res.writeHead(404);res.end();}
  });
  await new Promise((ok,no)=>{server.once('error',no);server.listen(0,'127.0.0.1',ok)});
  return {origin:'http://127.0.0.1:'+server.address().port,setOld(v){legacy=v},close:()=>new Promise(r=>server.close(r))};
}

async function setup(browser,origin,opts){
  const c=await browser.newContext(opts);
  await c.route('**/*',async r=>{
    const u=new URL(r.request().url());
    if(u.origin===origin)return r.continue();
    if(u.hostname==='raw.githubusercontent.com'&&u.pathname.startsWith('/irman100/ProductRadar-Data/main/data/')){
      const local=path.resolve(repo,'data',u.pathname.slice('/irman100/ProductRadar-Data/main/data/'.length));
      if(local.startsWith(path.join(repo,'data')+path.sep)){
        try {
          const body=await fs.readFile(local);
          return r.fulfill({status:200,body,headers:{'access-control-allow-origin':'*','content-type':MIME['.json']}});
        }catch{}
      }
    }
    return r.abort();
  });
  return c;
}

async function examine(page,dir,view,screenshot){
  const manifest=JSON.parse(await fs.readFile(path.join(dir,'release.json'),'utf8'));
  const errors=[];const failures=[];const responses=[];
  page.on('pageerror',e=>errors.push(String(e)));
  const localOrigin=new URL(page.url()).origin;
  page.on('response',r=>{if(r.url().startsWith(localOrigin+'/'))responses.push(r.url());
    if(r.url().startsWith(localOrigin+'/radar-releases/')&&r.status()>=400)failures.push(r.url());});
  await page.goto(localOrigin+'/',{waitUntil:'networkidle'});
  await page.locator('#radar-release-version').getByText(manifest.commit,{exact:true}).waitFor();
  assert.ok((await page.locator('#radar-release-version').innerText()).includes(manifest.commit_at.slice(0,10)));
  const label=await page.locator('#radar-release-version').boundingBox();
  assert.ok(label && label.y >= 0 && label.y + label.height < page.viewportSize().height, 'release stamp must be visible without scrolling');
  await page.locator('#radar-result-status').getByText(/Показано 20 из 20/).waitFor();
  const pn=page.locator('#radar-profit');
  assert.equal(await pn.locator('input[type=file]').count(),1);
  await pn.getByRole('button',{name:'Открыть синтетический пример'}).click();
  await pn.getByText(/СИНТЕТИЧЕСКИЙ ПРИМЕР/).waitFor();
  const digits=await pn.getByRole('combobox').all();
  const opts=await Promise.all(digits.map(x=>x.locator('option').allTextContents()));
  assert.ok(opts.some(x=>x.length===5));
  assert.ok(opts.some(x=>x.some(s=>s.includes('Базовый'))&&x.some(s=>s.includes('Пессимистичный'))));
  if(view==='mobile'){
    const dim=await page.evaluate(()=>[document.documentElement.clientWidth,document.documentElement.scrollWidth]);
    assert.ok(dim[1]<=dim[0]+1,JSON.stringify(dim));
    await pn.scrollIntoViewIfNeeded();
  }
  if(screenshot)await page.screenshot({path:screenshot,animations:'disabled'});
  assert.ok(responses.some(url=>url.includes('/'+manifest.commit+'/radar-profit-view.js')));
  assert.ok(responses.some(url=>url.includes('/'+manifest.commit+'/radar-data.json')));
  assert.deepEqual(errors,[]);
  assert.deepEqual(failures,[]);
}

async function main(){
  const dirs=[process.env.RADAR_RELEASE_MAIN,process.env.RADAR_RELEASE_PROCUREMENT].map(d=>{
    if(!d)throw Error('Set RADAR_RELEASE_MAIN and RADAR_RELEASE_PROCUREMENT');
    return path.resolve(d);
  });
  const a=await serverFor(dirs[0]), p=await serverFor(dirs[1]);
  let browser;
  try {
    browser=await chromium.launch({executablePath:process.env.RADAR_CHROMIUM||undefined,args:['--disable-dev-shm-usage']});
    const desk=await setup(browser,a.origin,{viewport:{width:1440,height:1000}});
    const d=await desk.newPage();
    a.setOld(true);
    await d.goto(a.origin+'/warm-old');
    await d.evaluate(async()=>{ await navigator.serviceWorker.register('/sw.js');await navigator.serviceWorker.ready; });
    await d.waitForFunction(()=>navigator.serviceWorker.controller!==null);
    const before=await d.evaluate(()=>caches.keys());
    assert.ok(before.includes(oldCache)&&before.includes(otherCache));
    a.setOld(false);
    await d.evaluate(async()=>{const r=await navigator.serviceWorker.getRegistration(); if(r)await r.update();});
    const deadline=Date.now()+10000;
    let after;
    do{
      after=await d.evaluate(async()=>({keys:await caches.keys(),registrations:(await navigator.serviceWorker.getRegistrations()).length}));
      if(!after.keys.includes(oldCache)&&after.keys.includes(otherCache)&&!after.registrations)break;
      await new Promise(resolve=>setTimeout(resolve,80));
    }while(Date.now()<deadline);
    assert.ok(!after.keys.includes(oldCache)&&after.keys.includes(otherCache)&&!after.registrations,JSON.stringify({before,after}));
    await examine(d,dirs[0],'desktop');
    await desk.close();

    const mobile=await setup(browser,p.origin,{viewport:{width:390,height:844},isMobile:true,hasTouch:true,deviceScaleFactor:1});
    const m=await mobile.newPage();await m.goto(p.origin+'/warm-old');
    await examine(m,dirs[1],'mobile',process.env.RADAR_RELEASE_SCREENSHOT);
    await m.getByRole('heading',{name:'Закупки с расчётом прибыли'}).waitFor();
    await mobile.close();
    console.log(JSON.stringify({ok:true,browser:browser.version(),mobileWidth:390,oldServiceWorkerRetired:true,unrelatedCachePreserved:true},null,2));
  }finally{await browser?.close();await Promise.all([a.close(),p.close()]);}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
