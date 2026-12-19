(() => {
  'use strict';
  const get=id=>document.getElementById(id);
  const api=(endpoint,options)=>fetch('./api/'+endpoint,{credentials:'same-origin',cache:'no-store',...options});
  let csrf=null, processing=false;
  const kinds={collect_wb_attended:'Браузерный сбор Wildberries',import_observations:'Импорт наблюдений',profit_batch:'Расчёт экономики'};
  const states={queued:'В очереди',running:'Выполняется',succeeded:'Готово',failed:'Ошибка',needs_operator:'Нужен оператор Windows',cancelled:'Отменено'};
  const errors={invalid_input:'Некорректный локальный файл. Подробности только на ПК.',local_error:'Ошибка локальной операции. Проверьте конфигурацию на ПК.',
    browser_required:'Откройте сбор под своим пользователем Windows. После ручной проверки экспорт импортируется отдельной задачей.',
    blocked:'Доступ не подтверждён или запуск не разрешён.',lease_expired:'Windows не вернул результат вовремя. Повторный запуск не сделан.',
    not_authorized:'Войдите как оператор.',csrf_denied:'Сессия устарела. Обновите страницу или войдите снова.',
    origin_denied:'Запрос не с настроенного адреса панели.',already_pending:'Такая задача уже выполняется или ожидает.',
    job_not_queued:'Задачу уже нельзя отменить.',service_unavailable:'Сервис временно недоступен.',login_rate_limited:'Слишком много попыток. Подождите минуту.'};
  const notify=s=>{get('notice').textContent=s;};
  const tag=(n,s,c)=>{const a=document.createElement(n);if(s!==undefined)a.textContent=s;if(c)a.className=c;return a;};
  async function send(path,body,authenticate=true){
    const headers={'Content-Type':'application/json'};
    if(authenticate)headers['X-CSRF-Token']=csrf||'';
    const response=await api(path,{method:'POST',headers,body:JSON.stringify(body)});
    const d=await response.json();
    if(!response.ok)throw Error(errors[d.error]||'Операция не выполнена.');
    return d;
  }
  async function refresh(){
    try{
      const response=await api('status');
      if(response.status===401){csrf=null;get('login').hidden=false;get('dashboard').hidden=true;notify(errors.not_authorized);return;}
      if(!response.ok)throw Error('Не удалось получить состояние.');
      const d=await response.json();csrf=d.csrf;
      get('login').hidden=true;get('dashboard').hidden=false;
      get('worker').textContent=d.worker_last_seen?'Последний ответ Windows: '+time(d.worker_last_seen):'Windows пока не отмечался';
      get('jobs').replaceChildren(...(d.jobs.length?d.jobs.map(row):[tag('li','Очередь пуста.')]));
      if(!processing)notify('Статус обновлён.');
    }catch{notify('Не удалось получить статус. Проверьте соединение и настройку маршрута панели.');}
  }
  const time=t=>new Date(t*1000).toLocaleString('ru-RU');
  function row(r){
    const item=tag('li');
    item.append(tag('strong',kinds[r.kind]||'Задача'),document.createTextNode(' '),tag('span',states[r.state]||'Неизвестно','status'),
      tag('div',undefined),tag('small',time(r.updated)+(errors[r.code]?' · '+errors[r.code]:'')));
    if(r.state==='queued'){
      const cancel=tag('button','Отменить','secondary');cancel.type='button';
      cancel.addEventListener('click',()=>action('cancel',{id:r.id},'Задача снята с очереди.'));
      item.append(cancel);
    }
    return item;
  }
  async function action(path,params,title){
    if(processing)return;
    processing=true;
    try{await send(path,params);await refresh();notify(title);}
    catch(e){notify(e.message);}
    finally{processing=false;}
  }
  get('login').addEventListener('submit',async ev=>{
    ev.preventDefault();
    let key=get('key').value;get('key').value='';
    try{await send('login',{key},false);await refresh();}
    catch(e){notify(e.message);}
    finally{key='';}
  });
  document.querySelectorAll('button[data-kind]').forEach(n=>n.addEventListener('click',()=>action('jobs',{kind:n.dataset.kind},'Задача поставлена в очередь.')));
  get('logout').addEventListener('click',()=>action('logout',{},'Сессия закрыта.'));
  get('refresh').addEventListener('click',refresh);
  refresh();
  setInterval(()=>{if(csrf&&!processing&&!document.hidden)refresh();},15000);
})();
