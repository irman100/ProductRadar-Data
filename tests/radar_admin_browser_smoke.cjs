const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const cp = require('node:child_process');
const { chromium } = require('playwright');

const repo = path.resolve(__dirname,'..');
const python = process.env.RADAR_PYTHON || 'python3';
const screenshot = process.env.RADAR_ADMIN_SCREENSHOT;
async function setup() {
  const temp=await fs.mkdtemp(path.join(os.tmpdir(),'radar-admin-check-'));
  const root=path.join(temp,'windows-fixture');
  const state=path.join(temp,'private');
  const web=path.join(temp,'webroot');
  try {
    for(const dir of [web,'Tools','Inbox/Observations','Inbox/Profit','Data','History','Reports','Secrets'].map((p,i)=>i?path.join(root,p):p)){
      await fs.mkdir(dir,{recursive:true});
    }
    const init=cp.spawnSync(python,['ops/radar_control.py','init','--state',state,'--public-root',web],{cwd:repo,encoding:'utf8'});
    assert.equal(init.status,0,init.stderr || init.stdout);
    await fs.copyFile(path.join(state,'worker-token.txt'),path.join(root,'Secrets','worker-token.txt'));
    if (process.env.RADAR_PROFIT_CHECKOUT){
      for(const file of ['profit_radar.py','profit_radar_core.py']){
        await fs.copyFile(path.join(process.env.RADAR_PROFIT_CHECKOUT,'scripts',file),path.join(root,'Tools',file));
      }
      await fs.copyFile(path.join(process.env.RADAR_PROFIT_CHECKOUT,'data/profit-radar/example-input.json'),path.join(root,'Inbox/Profit/profit_batch.json'));
    }
    for(const file of ['radar.py','sourcing_economics.py']){
      await fs.copyFile(path.join(repo,'scripts',file),path.join(root,'Tools',file));
    }
    await fs.copyFile(path.join(repo,'data/research/observations/2026-12-19-wildberries-f6d1bf7f812a6de0.json'),path.join(root,'Inbox/Observations/approved-fixture.json'));
    await fs.copyFile(path.join(repo,'data/market/cny_rub.json'),path.join(root,'Data/cny_rub.json'));
    const key=(await fs.readFile(path.join(state,'operator-key.txt'),'utf8')).trim();
    return {temp,root,state,web,key};
  }catch(e){await fs.rm(temp,{recursive:true,force:true});throw e}
}
async function freePort(){
  const s=http.createServer();
  await new Promise((ok,no)=>{s.once('error',no);s.listen(0,'127.0.0.1',ok)});
  const port=s.address().port;
  await new Promise(r=>s.close(r));
  return port;
}
function ready(child){
  return new Promise((ok,no)=>{
    const timer=setTimeout(()=>no(Error('broker start timeout')),5000);
    child.once('exit',code=>{clearTimeout(timer);no(Error('broker stopped: '+code));});
    child.stdout.on('data',v=>{if(String(v).includes('listening')){clearTimeout(timer);ok();}});
  });
}
async function main(){
  const local=await setup();
  const port=await freePort();
  const origin='http://127.0.0.1:'+port;
  const broker=cp.spawn(python,['ops/radar_control.py','serve','--state',local.state,'--public-root',local.web,'--port',String(port),'--origin',origin,'--test-http'],{cwd:repo,stdio:['ignore','pipe','pipe']});
  let b;
  try{
    await ready(broker);
    b=await chromium.launch({executablePath:process.env.RADAR_CHROMIUM||undefined,args:['--disable-dev-shm-usage']});
    const p=await b.newPage({viewport:{width:1250,height:910}});
    const errors=[];
    p.on('pageerror',e=>errors.push(String(e)));
    await p.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
    await p.goto(origin+'/radar-admin/');
    await p.getByRole('heading',{name:'Вход оператора'}).waitFor();
    assert.equal(await p.locator('#dashboard').isVisible(),false);
    await p.getByLabel('Ключ оператора').fill(local.key);
    await p.getByRole('button',{name:'Войти'}).click();
    await p.getByRole('heading',{name:'Запуск разрешённых задач'}).waitFor();
    async function worker(expected){
      const worker=cp.spawnSync(python,['ops/radar_worker.py','--base-url',origin,'--test-http','--root',local.root,...(process.env.RADAR_PROFIT_CHECKOUT?['--profit-radar']:[])],{cwd:repo,encoding:'utf8',timeout:15000});
      assert.equal(worker.status,expected,worker.stdout || worker.stderr);
    }
    await p.getByRole('button',{name:'Запустить импорт'}).click();
    await p.locator('#jobs').getByText('В очереди',{exact:true}).waitFor();
    await worker(0);
    await p.getByRole('button',{name:'Обновить'}).click();
    await p.locator('#jobs').getByText('Готово',{exact:true}).waitFor();
    assert.equal((await fs.readdir(path.join(local.root,'History'))).filter(x=>x.endsWith('.json')).length,1);
    await p.getByRole('button',{name:'Запросить сбор'}).click();
    await p.locator('#jobs').getByText('В очереди',{exact:true}).waitFor();
    await worker(0);
    await p.getByRole('button',{name:'Обновить'}).click();
    await p.locator('#jobs').getByText('Нужен оператор Windows',{exact:true}).waitFor();
    await p.getByRole('button',{name:'Запустить расчёт'}).click();
    await p.locator('#jobs').getByText('В очереди',{exact:true}).waitFor();
    await worker(process.env.RADAR_PROFIT_CHECKOUT?0:2);
    await p.getByRole('button',{name:'Обновить'}).click();
    const profit=p.locator('#jobs li').filter({hasText:'Расчёт экономики'});
    if (process.env.RADAR_PROFIT_CHECKOUT){
      await profit.getByText('Готово',{exact:true}).waitFor();
      const names=await fs.readdir(path.join(local.root,'Reports'));
      assert.equal(names.length,1);
      const data=JSON.parse(await fs.readFile(path.join(local.root,'Reports',names[0]),'utf8'));
      assert.equal(data.dataset_kind,'synthetic_test');
      assert.equal(data.budgets.length,5);
    }else{
      await profit.getByText('Ошибка',{exact:true}).waitFor();
    }
    assert.equal((await p.locator('body').innerText()).includes(local.key),false);
    assert.deepEqual(errors,[]);
    if(screenshot)await p.screenshot({path:screenshot,animations:'disabled',fullPage:true});
    await p.getByRole('button',{name:'Выйти'}).click();
    await p.getByRole('heading',{name:'Вход оператора'}).waitFor();
    console.log(JSON.stringify({ok:true,chromium:b.version(),worker:'local fixture only',optionalProfit:!!process.env.RADAR_PROFIT_CHECKOUT}));
  }finally{
    await b?.close();
    broker.kill();
    if(broker.exitCode===null&&broker.signalCode===null)await new Promise(r=>broker.once('exit',r));
    await fs.rm(local.temp,{recursive:true,force:true});
  }
}
main().catch(e=>{ console.error(e);process.exitCode=1; });
