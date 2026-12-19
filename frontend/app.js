import {mountStability} from './stability.js?v=7';
import {initCloud,accountPage,mountAccount,saveCloudSettings,cloudSignedIn} from './cloud.js?v=7';
import {request,query,download} from './api.js';
import {esc,number,date,bytes,imageUrl,labelText,labelColor,setLabelColors,toast,empty,status,imageCard,formDialog,loadSettings} from './ui.js?v=7';
import {drawMap} from './map.js?v=7';
import {icon} from './icons.js?v=7';

const content=document.querySelector('#content');
const state={settings:loadSettings(),id:null,tab:'overview',selection:new Set(),gallery:{q:'',label:'',excluded:''},galleryOffset:0,catalogQ:'',catalogOffset:0,qualityMode:'exact',qualityOffset:0,qualityStatus:'all',reports:new Map(),epoch:0,viewerEpoch:0,uploadBusy:false,mapMode:'lasso',mapLabel:'',mapShowExcluded:true,mapController:null,mapInspectId:null,mapInspectEpoch:0,mapNeighbors:[]};
document.documentElement.dataset.theme=state.settings.theme;
let pollTimer;
const base=()=>`/api/datasets/${state.id}`;
const btn=(action,text,extra='',classes='')=>`<button class="button ${classes}" data-action="${action}" ${extra}>${text}</button>`;
const pageNames={overview:'Обзор датасета',gallery:'Галерея',map:'Карта сходства',quality:'Контроль качества',stability:'Карта устойчивости'};
const activeRun=()=>state.runs?.find(run=>['pending','running'].includes(run.status));
const completedRun=()=>state.runs?.find(run=>run.status==='completed'&&run.data_revision===state.dataset.data_revision);
const fail=error=>toast(error.message||'Не удалось выполнить действие.',true);

function navigation(){
 const links=[['#/datasets','grid','Мои датасеты',!state.id&&!['settings','account'].includes(state.tab)]];
 if(state.id)for(const[tab,symbol]of[['map','map'],['overview','overview'],['gallery','images'],['quality','quality'],['stability','sparkle']])links.push([`#/datasets/${state.id}/${tab}`,symbol,pageNames[tab],state.tab===tab]);
 links.push(['#/settings','settings','Настройки',state.tab==='settings']);
 links.push(['#/account','overview','Облачный профиль',state.tab==='account']);
 document.querySelector('#navigation').innerHTML=links.map(([href,symbol,name,active])=>`<a class="nav-link ${active?'active':''} ${symbol==='map'?'nav-map':''}" href="${href}" title="${esc(name)}" ${active?'aria-current="page"':''}><span class="nav-icon">${icon(symbol)}</span><span class="nav-label">${name}</span>${symbol==='map'?'<span class="nav-feature-dot" aria-hidden="true"></span>':''}</a>`).join('');
 document.querySelector('#breadcrumbs').innerHTML=state.id?`<a href="#/datasets">Мои датасеты</a> &nbsp;/&nbsp; ${esc(state.dataset?.name||'Датасет')} &nbsp;/&nbsp; ${pageNames[state.tab]}`:state.tab==='settings'?'Настройки':state.tab==='account'?'Облачный профиль':'Мои датасеты';
 const shortcut=document.querySelector('#workspace-map-link');shortcut.hidden=!state.id;shortcut.href=state.id?`#/datasets/${state.id}/map`:'#/datasets';
 const themeButton=document.querySelector('#theme-toggle');themeButton.innerHTML=icon('sparkle',15)+(state.settings.theme==='arctic'?'Арктика':'Аврора');themeButton.title='Переключить оформление: '+(state.settings.theme==='arctic'?'Аврора':'Арктика');
}
function heading(title,description,actions=''){return `<div class="page-heading"><div><div class="eyebrow"><span></span>ВИЗУАЛЬНОЕ ИССЛЕДОВАНИЕ</div><h1>${esc(title)}</h1><p>${esc(description)}</p></div><div class="actions">${actions}</div></div>`;}
function datasetHeading(){return heading(state.dataset.name,state.dataset.description||pageNames[state.tab],`<a class="button soft" href="#/datasets/${state.id}/map">${icon('map',16)}Карта сходства</a>`+btn('edit-dataset','Редактировать')+btn('export',icon('download',16)+'Экспорт ZIP','','primary'));}
function pager(kind,offset,size,more,total){return `<div class="pager">${btn(`${kind}-prev`,'← Назад',offset===0?'disabled':'')}<span>${number(offset+1)}${total!==undefined?`–${number(Math.min(offset+size,total))} из ${number(total)}`:''}</span>${btn(`${kind}-next`,'Далее ›',!more?'disabled':'')}</div>`;}
function statsCards(){return `<div class="stats">${[['images',number(state.stats.total_images),'Изображений'],['layers',number(state.stats.classes_count),'Классов'],['quality',number(state.stats.unlabeled_images),'Без метки'],['grid',bytes(state.stats.total_size_bytes),'Общий размер']].map(([symbol,value,title])=>`<div class="stat"><div class="stat-icon">${icon(symbol,19)}</div><strong>${value}</strong><span>${title}</span></div>`).join('')}</div>`;}
function analysisPanel(){const run=state.runs[0];return `<section class="panel"><div class="panel-heading"><h2>Исследование изображений</h2><span id="run-status">${status(run)}</span></div><div class="analysis-banner"><div><h3>Посмотрите на данные с новой стороны</h3><p>Постройте карту, найдите похожие примеры и проверьте метки.</p></div>${btn('start-analysis',activeRun()?'Анализ выполняется…':'Запустить анализ',activeRun()||state.stats.total_images<2?'disabled':'','primary')}</div>${run?.status==='pending'?'<p class="run-message muted">Задача ожидает обработчика. При запуске командой python -m backend он включается автоматически.</p>':''}${run?.error_message?`<div class="notice error">${esc(run.error_message)}</div>`:''}${state.stats.total_images<2?'<p class="run-message muted">Для построения карты нужны минимум два изображения.</p>':''}${state.runs.length?`<div class="table-scroll"><table class="run-table"><thead><tr><th>Создан</th><th>Состояние</th><th>Изображений</th><th>Время</th></tr></thead><tbody>${state.runs.slice(0,5).map(r=>`<tr><td>${date(r.created_at)}</td><td>${status(r)}</td><td>${r.metrics.processed_count??'–'}</td><td>${r.metrics.total_seconds!==undefined?`${r.metrics.total_seconds.toFixed(2)} с`:'–'}</td></tr>`).join('')}</tbody></table></div>`:''}</section>`;}
function report(){const r=state.reports.get(state.id);return r?`<div class="import-result"><strong>${esc(r.title)}</strong><div>${esc(r.message)}</div>${r.errors.length?`<details><summary>Подробности: ${r.errors.length}</summary><ul>${r.errors.map(e=>`<li>${esc(e.filename||'Строка '+e.row)}: ${esc(e.message)}</li>`).join('')}</ul></details>`:''}</div>`:'';}
function overview(){const distribution=state.stats.class_distribution;const max=Math.max(1,...distribution.map(r=>r.count));return datasetHeading()+statsCards()+`<a class="map-entry glass-panel" href="#/datasets/${state.id}/map"><span class="map-entry-symbol">${icon('map',37)}</span><div><span class="eyebrow">ГЛАВНЫЙ ИНСТРУМЕНТ</span><h2>Исследуйте коллекцию на карте</h2><p>Похожие изображения, связи между классами и отдельные примеры – в одном пространстве.</p></div><span class="map-entry-link">Открыть карту ${icon('arrow',18)}</span></a><div class="two-columns"><section class="panel"><div class="panel-heading"><h2>Добавить данные</h2><span class="count-label">JPEG / PNG</span></div><div class="upload-zone" id="drop-zone"><div class="upload-icon">↥</div><h3>Перетащите изображения сюда</h3><p>До 20 МБ на изображение. Большие коллекции загружаются пакетами.</p><div class="actions" style="justify-content:center"><label class="button primary">Выбрать файлы<input id="image-upload" type="file" accept="image/jpeg,image/png,.jpg,.jpeg,.png" multiple ${state.uploadBusy?'disabled':''}></label><label class="button">Выбрать папку<input id="folder-upload" type="file" webkitdirectory multiple ${state.uploadBusy?'disabled':''}></label></div></div><div class="toolbar" style="margin:20px 0 0"><label class="button">Загрузить метки CSV<input id="labels-upload" type="file" accept=".csv" hidden ${state.uploadBusy?'disabled':''}></label><span class="count-label">Колонки: filename,label · UTF-8</span></div><div id="upload-progress"></div>${report()}</section><section class="panel"><div class="panel-heading"><h2>Распределение классов</h2><span class="count-label">${number(state.stats.labeled_images)} размечено</span></div>${distribution.length?distribution.map(row=>`<div class="distribution-row"><span class="label" title="${esc(labelText(row.label))}"><i style="background:${labelColor(row.label)}"></i>${esc(labelText(row.label))}</span><div class="bar"><i style="width:${row.count/max*100}%;background:${labelColor(row.label)}"></i></div><strong>${number(row.count)}</strong></div>`).join(''):'<p>Загрузите изображения, чтобы увидеть распределение.</p>'}</section></div>`+analysisPanel()+`<section class="panel"><h2>Путь к подготовленному датасету</h2><ol class="help-list"><li>Загрузите изображения и при наличии CSV с метками.</li><li>Запустите анализ и исследуйте карту сходства.</li><li>Проверьте дубликаты и предложения по меткам. Примените нужные исправления.</li><li>Экспортируйте подготовленные изображения и актуальную разметку.</li></ol><div class="danger-zone"><div><strong>Удалить датасет</strong><p>Удалятся изображения, результаты анализа и решения.</p></div>${btn('delete-dataset','Удалить','','danger')}</div></section>`;}
function labelOptions(current=''){return `<option value="">Все классы</option><option value="__unlabeled__" ${current==='__unlabeled__'?'selected':''}>Без метки</option>${state.stats.class_distribution.filter(r=>r.label!==null).map(r=>`<option value="${esc('label:'+r.label)}" ${current==='label:'+r.label?'selected':''}>${esc(r.label)}</option>`).join('')}`;}
function selectionBar(){return state.selection.size?`<div class="selection-bar"><strong>Выбрано: ${number(state.selection.size)}</strong>${btn('bulk-label','Назначить метку','','small')}${btn('bulk-exclude','Исключить из экспорта','','small')}${btn('bulk-include','Вернуть в экспорт','','small')}${btn('clear-selection','Снять выбор','','small')}</div>`:'';}
function updateSelection(){const bar=document.querySelector('#selection');if(bar)bar.innerHTML=selectionBar();document.querySelectorAll('[data-select]').forEach(input=>{input.checked=state.selection.has(input.dataset.select);input.closest('.image-card').classList.toggle('selected',input.checked);});state.mapController?.select([...state.selection]).catch(()=>{});}
async function gallery(epoch){const filter=state.gallery;const data=await request(base()+'/images'+query({offset:state.galleryOffset,limit:state.settings.pageSize,q:filter.q,label:filter.label.startsWith('label:')?filter.label.slice(6):null,unlabeled_only:filter.label==='__unlabeled__',excluded:filter.excluded===''?null:filter.excluded==='true'}),{meta:true});if(epoch!==state.epoch)return;state.pageImages=data.items;
 content.innerHTML=datasetHeading()+`<section class="panel"><div class="panel-heading"><h2>Галерея изображений</h2><span class="count-label">${number(data.total)} по текущему фильтру</span></div><form class="toolbar" id="gallery-filter"><input class="search" name="q" placeholder="Поиск по имени файла" value="${esc(filter.q)}" aria-label="Поиск по имени"><select name="label" aria-label="Класс">${labelOptions(filter.label)}</select><select name="excluded" aria-label="Участие в экспорте"><option value="">Все изображения</option><option value="false" ${filter.excluded==='false'?'selected':''}>Включены в экспорт</option><option value="true" ${filter.excluded==='true'?'selected':''}>Исключены из экспорта</option></select><button class="button">Найти</button></form><div class="toolbar">${btn('select-page','Выбрать страницу','','small')}${btn('clear-selection','Снять выбор','','small')}</div><div id="selection">${selectionBar()}</div>${data.items.length?`<div class="image-grid">${data.items.map(image=>imageCard(image,{dataset:state.id,selected:state.selection.has(image.id)})).join('')}</div>`:empty('Изображения не найдены','Измените фильтры или загрузите изображения в обзоре датасета.')} ${data.total?pager('gallery',state.galleryOffset,state.settings.pageSize,state.galleryOffset+data.items.length<data.total,data.total):''}</section>`;
}
function mapHeading() {
  return `<div class="page-heading map-heading"><div><div class="eyebrow"><span></span>${esc(state.dataset.name)}</div><h1>Карта сходства</h1><p>Увидеть структуру коллекции. Найти связи. Подготовить лучшие данные.</p></div><div class="actions"><span class="ready-indicator"><i></i>Анализ завершён</span>${btn('export',icon('download',16)+'Экспорт ZIP','','primary')}<a class="button" href="#/datasets/${state.id}/stability">${icon('sparkle',16)}Карта устойчивости</a></div></div>`;
}
function mapTool(action, symbol, title, extra='') {
  return `<button class="map-tool" type="button" data-action="${action}" title="${title}" aria-label="${title}" ${extra}>${icon(symbol,18)}</button>`;
}
async function mapPage(epoch) {
  const run=completedRun();
  if(!run) {
    content.innerHTML=datasetHeading()+analysisPanel()+empty('Пространство для исследования','Загрузите изображения и завершите анализ, чтобы открыть интерактивную карту.',`<a class="button primary" href="#/datasets/${state.id}/overview">${icon('images',16)}Открыть обзор датасета</a>`);
    return;
  }
  content.innerHTML=mapHeading()+`<section class="map-workbench" aria-label="Рабочее пространство карты"><div class="map-main glass-panel"><div class="map-toolbar"><div class="map-toolbar-label">${icon('map',17)}<span>Визуальное пространство</span><span class="method-chip" title="Двумерная проекция признаков изображений">PCA · 2D</span></div><div class="map-tools" role="group" aria-label="Инструменты карты">${mapTool('map-mode','move','Перемещение','data-mode="pan" aria-pressed="false" disabled')}${mapTool('map-mode','lasso','Выделить лассо','data-mode="lasso" aria-pressed="true" disabled')}${mapTool('map-mode','select','Выделить рамкой','data-mode="select" aria-pressed="false" disabled')}<span class="tool-divider"></span>${mapTool('map-reset','reset','Сбросить масштаб','disabled')}${mapTool('map-download','download','Скачать изображение карты','disabled')}${mapTool('map-fullscreen','expand','На весь экран','disabled')}</div></div><div class="map-stage"><div class="map-corner corner-tl" aria-hidden="true"></div><div class="map-corner corner-tr" aria-hidden="true"></div><div class="map-corner corner-bl" aria-hidden="true"></div><div class="map-corner corner-br" aria-hidden="true"></div><div id="map-loading" class="loading map-loading">Подготавливаем визуальное пространство…</div><div id="map-canvas" class="map-canvas" aria-label="Интерактивная карта сходства изображений" aria-busy="true"></div><div class="map-gesture-hint">${icon('eye',14)}Нажмите на точку, чтобы рассмотреть изображение</div></div><div class="map-stage-footer"><div class="map-live-label"><i></i><span id="map-count">Загрузка изображений…</span></div><span id="map-selected-indicator">Ничего не выбрано</span><span class="map-wheel-hint">Колесо мыши – масштаб</span></div><div id="selection">${selectionBar()}</div></div><aside class="map-rail"><section class="rail-card glass-panel"><div class="rail-heading"><h2>${icon('layers',16)}Коллекция</h2><span class="rail-count">${number(state.stats.classes_count)} классов</span></div><label class="field map-filter-label">Отобразить класс<select id="map-label" aria-label="Фильтр класса карты">${labelOptions(state.mapLabel)}</select></label><div class="class-legend" id="map-legend"></div><label class="check-field map-exclusion-filter"><input type="checkbox" id="map-show-excluded" ${state.mapShowExcluded?'checked':''}>Показывать исключённые</label></section><section class="rail-card glass-panel inspector-panel"><div class="rail-heading"><h2>${icon('eye',16)}<span id="map-inspection-title">Предпросмотр</span></h2><span class="inspection-indicator" aria-hidden="true"></span></div><p id="map-selection-count" class="inspector-description">Выберите точку или область на карте.</p><div id="map-selection"></div></section><div class="rail-footnote">${icon('sparkle',16)}<p>Расположение помогает исследовать коллекцию. Точное сходство определяется по визуальным признакам.</p></div></aside></section>`;
  const points=[];
  let total=0;
  do {
    const page=await request(base()+`/analysis-runs/${run.id}/map`+query({offset:points.length,limit:5000}));
    if(epoch!==state.epoch)return;
    total=page.total_points;points.push(...page.points);
    if(!page.points.length)break;
  }while(points.length<total);
  state.mapPoints=points;
  await redrawMap(epoch,state.mapLabel);
}
function mapThumb(image) {
  const id=image.id??image.image_id;
  return `<button class="map-thumb ${state.mapInspectId===id?'is-focused':''}" data-action="map-inspect" data-id="${esc(id)}" title="${esc(image.relative_path)}"><img loading="lazy" src="${imageUrl(state.id,id)}" alt="${esc(image.relative_path)}"><span class="map-thumb-label"><i style="background:${labelColor(image.label)}"></i>${esc(image.relative_path)}</span></button>`;
}
async function redrawMap(epoch,filter) {
  const element=document.querySelector('#map-canvas');
  if(!element||epoch!==state.epoch)return;
  state.mapLabel=filter;
  const points=state.mapPoints.filter(p=>(state.mapShowExcluded||!p.excluded_from_export)&&(!filter||(filter==='__unlabeled__'?p.label===null:p.label===filter.slice(6))));
  if(state.mapInspectId&&!points.some(point=>point.image_id===state.mapInspectId)) {
    state.mapInspectId=null;state.mapNeighbors=[];state.mapInspectEpoch++;
  }
  state.mapController?.dispose();state.mapController=null;
  const controller=await drawMap(element,points,{
    selectedIds:[...state.selection],mode:state.mapMode,
    onSelect:ids=>{state.selection=new Set(ids);updateSelection();mapSelection();},
    onOpen:id=>inspectMapImage(id).catch(fail),
  });
  if(epoch!==state.epoch){controller?.dispose();return;}
  state.mapController=controller;
  document.querySelector('#map-count').textContent=`${number(points.length)} из ${number(state.mapPoints.length)} изображений`;
  const loading=document.querySelector('#map-loading');if(loading)loading.hidden=true;
  element.setAttribute('aria-busy','false');
  document.querySelectorAll('.map-tools button').forEach(button=>{
    button.disabled=false;
    if(button.dataset.mode)button.setAttribute('aria-pressed',String(button.dataset.mode===state.mapMode));
  });
  document.querySelector('#map-legend').innerHTML=state.stats.class_distribution.map(row=>{
    const value=row.label===null?'__unlabeled__':'label:'+row.label;
    return `<button class="class-legend-item ${filter===value?'is-active':''}" data-action="map-class" data-filter="${esc(value)}" aria-pressed="${filter===value}"><i style="--class-color:${labelColor(row.label)}"></i><span class="truncate">${esc(labelText(row.label))}</span><strong>${number(row.count)}</strong></button>`;
  }).join('');
  mapSelection();
}
function mapSelection() {
  const box=document.querySelector('#map-selection');if(!box)return;
  const selected=state.mapPoints.filter(point=>state.selection.has(point.image_id));
  const focused=state.mapPoints.find(point=>point.image_id===state.mapInspectId);
  document.querySelector('#map-selected-indicator').textContent=selected.length?`Выбрано ${number(selected.length)}`:'Ничего не выбрано';
  document.querySelector('#map-inspection-title').textContent=focused?'В фокусе':selected.length?'Выбранная область':'Предпросмотр';
  document.querySelector('#map-selection-count').textContent=focused?'Откройте карточку для редактирования метки.':selected.length?`${number(selected.length)} изображений · превью первых 30`:'Нажмите на точку или выделите область лассо.';
  if(focused) {
    box.innerHTML=`<div class="inspection-cover"><button data-action="view-image" data-id="${esc(focused.image_id)}" aria-label="Открыть ${esc(focused.relative_path)}"><img src="${imageUrl(state.id,focused.image_id)}" alt="${esc(focused.relative_path)}"></button><div class="inspection-image-meta"><strong class="truncate">${esc(focused.relative_path)}</strong><span class="label"><i style="background:${labelColor(focused.label)}"></i>${esc(labelText(focused.label))}</span></div></div>${btn('view-image','Открыть карточку '+icon('arrow',15),`data-id="${esc(focused.image_id)}"`,'small inspection-open')}<div class="inspector-subheading">Похожие изображения</div><div id="map-neighbors">${state.mapNeighbors.length?`<div class="map-thumb-list">${state.mapNeighbors.map(item=>mapThumb(item.image)).join('')}</div>`:'<p class="inspector-description">Подготавливаем похожие примеры…</p>'}</div>`;
  }else{
    const previews=selected.length?selected.slice(0,30):state.mapPoints.filter(point=>(state.mapShowExcluded||!point.excluded_from_export)&&(!state.mapLabel||(state.mapLabel==='__unlabeled__'?point.label===null:point.label===state.mapLabel.slice(6)))).slice(0,6);
    box.innerHTML=previews.length?`<div class="map-thumb-list">${previews.map(mapThumb).join('')}</div>`:'<div class="map-preview-empty">'+icon('map',36)+'<span>Нет изображений по текущему фильтру</span></div>';
  }
}
async function inspectMapImage(id) {
  if(state.tab!=='map')return;
  state.mapInspectId=id;state.mapNeighbors=[];mapSelection();
  const epoch=state.epoch;const inspectEpoch=++state.mapInspectEpoch;
  try {
    const result=await request(base()+`/similarity/${encodeURIComponent(id)}?top_k=4`);
    if(epoch!==state.epoch||inspectEpoch!==state.mapInspectEpoch)return;
    state.mapNeighbors=result.neighbors;
    const box=document.querySelector('#map-neighbors');
    if(box)box.innerHTML=result.neighbors.length?`<div class="map-thumb-list">${result.neighbors.map(item=>mapThumb(item.image)).join('')}</div>`:'<p class="inspector-description">Других изображений нет.</p>';
  }catch(error){
    if(epoch===state.epoch&&inspectEpoch===state.mapInspectEpoch){const box=document.querySelector('#map-neighbors');if(box)box.textContent=error.message;}
  }
}
function reviewBadge(key){const decision=state.reviews?.decisions[key];return decision?`<span class="badge ${decision}">${decision==='accepted'?'Подтверждено':'Отклонено'}</span>`:'<span class="badge">Не проверено</span>';}
function reviewButtons(key){return btn('review-accept','Подтвердить',`data-key="${esc(key)}"`,'small soft')+btn('review-dismiss','Отклонить',`data-key="${esc(key)}"`,'small');}
async function quality(epoch){const mode=state.qualityMode;const run=completedRun();let result;
 const reviewsPromise=request(base()+'/reviews');
 try{
  if(mode==='exact'){const data=await request(base()+'/quality/exact-duplicates');result={items:data.groups.slice(state.qualityOffset,state.qualityOffset+20).map(group=>({...group,issue_key:'exact:'+group.sha256})),has_more:state.qualityOffset+20<data.groups.length};}
  else if(run){const path=mode==='similar'?'similar-pairs':'label-candidates';result=await request(base()+'/quality/'+path+query({run_id:run.id,offset:state.qualityOffset,limit:20,...(mode==='similar'?{threshold:state.settings.threshold}:{top_k:state.settings.topK,min_similarity:state.settings.minSimilarity,agreement:state.settings.agreement,min_votes:state.settings.minVotes})}));}
  state.reviews=await reviewsPromise;
 }catch(error){await reviewsPromise.catch(()=>{});throw error;}
 if(epoch!==state.epoch)return;state.qualityData=result?.items||[];
 content.innerHTML=datasetHeading()+`<div class="tabs">${[['exact','Точные дубликаты'],['similar','Визуально похожие'],['labels','Подозрительные метки']].map(([key,title])=>`<button class="tab-button ${mode===key?'active':''}" data-action="quality-mode" data-mode="${key}">${title}</button>`).join('')}</div><div class="toolbar"><p class="quality-note" style="flex:1;margin:0">${mode==='exact'?'Файлы с полностью одинаковым содержимым. Выберите копию, которую нужно оставить.':mode==='similar'?`Кандидаты со сходством не ниже ${(state.settings.threshold*100).toFixed(0)}%. Решение о дубликате принимаете вы.`:'Предложения по меткам ближайших размеченных соседей. Каждую метку нужно проверить.'}</p><select id="review-filter" aria-label="Решения"><option value="all">Все предложения</option><option value="pending">Не проверены</option><option value="accepted">Подтверждены</option><option value="dismissed">Отклонены</option></select></div>${mode!=='exact'&&!run?empty('Сначала выполните анализ','Для поиска сходства нужны эмбеддинги текущих изображений.',btn('start-analysis','Запустить анализ',activeRun()||state.stats.total_images<2?'disabled':'','primary')):`<div id="quality-cards"></div>${pager('quality',state.qualityOffset,20,result.has_more)}`}<p class="muted" style="font-size:11px">Параметры сходства и соседей доступны в настройках. Фильтр решений применяется к текущей странице предложений.</p>`;
 document.querySelector('#review-filter').value=state.qualityStatus;renderQualityCards();
}
function renderQualityCards(){const box=document.querySelector('#quality-cards');if(!box)return;const items=state.qualityData.filter(item=>state.qualityStatus==='all'||(state.reviews.decisions[item.issue_key]||'pending')===state.qualityStatus);
 box.innerHTML=items.map((item,index)=>{const key=esc(item.issue_key);if(state.qualityMode==='exact')return `<article class="quality-card"><div class="quality-heading"><h3>Группа одинаковых файлов · ${item.images.length} шт</h3>${reviewBadge(item.issue_key)}</div><div class="image-grid">${item.images.map(image=>`<div>${imageCard(image,{dataset:state.id,selectable:false})}${btn('keep-copy','Оставить эту копию',`data-id="${image.id}" data-key="${key}"`,'small')}</div>`).join('')}</div><div class="quality-actions">${reviewButtons(item.issue_key)}</div></article>`;
 if(state.qualityMode==='similar')return `<article class="quality-card"><div class="quality-heading"><h3>Сходство ${(item.similarity*100).toFixed(1)}%</h3>${reviewBadge(item.issue_key)}</div><div class="image-grid">${imageCard(item.left,{dataset:state.id,selectable:false})}${imageCard(item.right,{dataset:state.id,selectable:false})}</div><div class="quality-actions">${btn('exclude-proposal','Исключить левое',`data-id="${item.left.id}" data-key="${key}"`,'small')}${btn('exclude-proposal','Исключить правое',`data-id="${item.right.id}" data-key="${key}"`,'small')}${reviewButtons(item.issue_key)}</div></article>`;
 return `<article class="quality-card"><div class="quality-heading"><h3>Проверьте метку изображения</h3>${reviewBadge(item.issue_key)}</div><div class="proposal"><span>${esc(item.image.label)}</span> › <strong>${esc(item.suggested_label)}</strong><span>${Math.round(item.agreement*100)}% соседей</span></div><div class="image-grid">${imageCard(item.image,{dataset:state.id,selectable:false})}${item.neighbors.slice(0,5).map(n=>imageCard(n.image,{dataset:state.id,selectable:false,similarity:n.similarity})).join('')}</div><div class="quality-actions">${btn('apply-proposal','Применить предложенную метку',`data-id="${item.image.id}" data-key="${key}"`,'primary small')}${reviewButtons(item.issue_key)}</div></article>`;
 }).join('')||empty('Предложений нет','Измените фильтр, параметры поиска или перейдите к следующей странице. Отсутствие предложений само по себе не подтверждает качество датасета.');
}
function settingsPage() {
 const s=state.settings;
 return heading('Настройки','Оформление и параметры вашего рабочего пространства.')+`<form id="settings-form" class="panel settings-panel"><h2>Оформление</h2><p class="theme-introduction">Матовое стекло, мягкий свет и два настроения. Выберите своё.</p><div class="theme-choice-grid"><label class="theme-choice"><input type="radio" name="theme" value="aurora" ${s.theme==='aurora'?'checked':''}><span class="theme-swatch swatch-aurora" aria-hidden="true"><i></i><i></i><i></i></span><span class="theme-choice-copy"><strong>Аврора</strong><small>Розовый свет и фиолетовая глубина</small></span><span class="theme-check" aria-hidden="true">✓</span></label><label class="theme-choice"><input type="radio" name="theme" value="arctic" ${s.theme==='arctic'?'checked':''}><span class="theme-swatch swatch-arctic" aria-hidden="true"><i></i><i></i><i></i></span><span class="theme-choice-copy"><strong>Арктика</strong><small>Холодные голубые и серебристые тона</small></span><span class="theme-check" aria-hidden="true">✓</span></label></div><h2>Галерея</h2><label class="field">Изображений на странице<input type="number" name="pageSize" min="12" max="100" value="${s.pageSize}" required></label><h2>Сходство и проверка меток</h2><div class="form-grid">${[['threshold','Порог сходства для похожих пар',0,1,.01],['topK','Число соседей для проверки метки',2,30,1],['minSimilarity','Минимальное сходство соседа',0,1,.01],['agreement','Доля соседей с предлагаемой меткой',.51,1,.01],['minVotes','Минимальное число голосов',2,30,1]].map(([name,label,min,max,step])=>`<label class="field">${label}<input type="number" name="${name}" min="${min}" max="${max}" step="${step}" value="${s[name]}" required></label>`).join('')}</div><p>${cloudSignedIn()?'Параметры и оформление сохраняются на устройстве и синхронизируются с облачным профилем.':'Параметры и оформление сохраняются в этом браузере. Для синхронизации войдите в облачный профиль.'} <a href="#/account">Открыть профиль ›</a></p><button class="button primary" type="submit">Сохранить настройки</button></form>`;
}
async function catalog(epoch) {
  const datasets=await request('/api/datasets'+query({q:state.catalogQ,offset:state.catalogOffset,limit:20}));
  if(epoch!==state.epoch)return;
  const explore=datasets.length?`<a class="button primary" href="#/datasets/${datasets[0].id}/map">${icon('map',17)}Исследовать коллекцию ${icon('arrow',16)}</a>`:btn('new-dataset',icon('plus',17)+'Создать первый датасет','','primary');
  content.innerHTML=heading('Мои датасеты','Ваше пространство для визуального исследования изображений.',btn('new-dataset',icon('plus',16)+'Новый датасет','','primary'))+`<section class="catalog-hero glass-panel"><div class="catalog-hero-copy"><span class="hero-kicker">ОТ ИЗОБРАЖЕНИЙ – К ПОНИМАНИЮ</span><h2>Все связи<br><em>На одной карте</em></h2><p>Исследуйте сходство, находите дубликаты и улучшайте разметку – с целой коллекцией перед глазами.</p>${explore}</div><div class="catalog-hero-aside"><span class="hero-orbit" aria-hidden="true">${icon('map',92)}</span><div class="hero-step"><b>01</b><span>Загрузить изображения</span></div><div class="hero-step"><b>02</b><span>Исследовать связи</span></div><div class="hero-step"><b>03</b><span>Подготовить датасет</span></div></div></section><div class="section-title"><h2>Ваши коллекции</h2><span>Изображения · метки · результаты анализа</span></div><form class="toolbar catalog-search" id="catalog-filter"><div class="search-shell">${icon('eye',17)}<input class="search" name="q" value="${esc(state.catalogQ)}" placeholder="Найти коллекцию по названию" aria-label="Название датасета"></div><button class="button">Найти</button></form>${datasets.length?`<div class="dataset-grid">${datasets.map(dataset=>`<a class="dataset-card" href="#/datasets/${dataset.id}/map"><div class="dataset-art"><span class="dataset-art-orbit">${icon('map',52)}</span><span class="dataset-art-type">КОЛЛЕКЦИЯ ИЗОБРАЖЕНИЙ</span>${icon('arrow',20)}</div><div class="dataset-card-body"><h3 class="truncate">${esc(dataset.name)}</h3><p>${esc(dataset.description||'Коллекция для визуального исследования и подготовки данных.')}</p><div class="dataset-card-footer"><span>${date(dataset.created_at)}</span><strong>Открыть карту ${icon('arrow',14)}</strong></div></div></a>`).join('')}</div>${pager('catalog',state.catalogOffset,20,datasets.length===20)}`:empty('Пространство для новых данных',state.catalogQ?'Измените поисковый запрос, чтобы найти коллекцию.':'Добавьте изображения и начните визуальное исследование.',btn('new-dataset',icon('plus',16)+'Создать датасет','','primary'))}`;
}
async function render(){state.stabilityController?.dispose();state.stabilityController=null;const epoch=++state.epoch;clearTimeout(pollTimer);const oldMap=document.querySelector('#map-canvas');if(state.mapController){state.mapController.dispose();state.mapController=null;}else if(oldMap&&window.Plotly)window.Plotly.purge(oldMap);state.mapInspectEpoch++;document.body.classList.remove('map-immersive');state.viewerEpoch++;document.querySelector('#image-dialog').close();content.innerHTML='<div class="loading">Загрузка…</div>';
 const parts=location.hash.replace(/^#\/?/,'').split('/');const nextId=parts[0]==='datasets'&&parts[1]?parts[1]:null;
 if(nextId&&!/^[0-9a-f]{8}-[0-9a-f-]{27}$/i.test(nextId)){content.innerHTML=empty('Адрес датасета некорректен','Вернитесь в каталог.','<a class="button" href="#/datasets">Открыть каталог</a>');return;}
 if(nextId!==state.id){state.selection.clear();state.galleryOffset=0;state.gallery={q:'',label:'',excluded:''};state.qualityOffset=0;state.qualityMode='exact';state.mapLabel='';state.mapInspectId=null;state.mapNeighbors=[];state.mapMode='lasso';}
 state.id=nextId;state.tab=parts[0]==='settings'?'settings':parts[0]==='account'?'account':state.id?(pageNames[parts[2]]?parts[2]:'map'):'catalog';document.body.dataset.view=state.tab;
 try{if(state.id){const[dataset,stats,runs]=await Promise.all([request(base()),request(base()+'/stats'),request(base()+'/analysis-runs?limit=100')]);if(epoch!==state.epoch)return;Object.assign(state,{dataset,stats,runs});setLabelColors(stats.class_distribution.map(row=>row.label));}else state.dataset=null;navigation();
 if(state.tab==='account'){content.innerHTML=accountPage();mountAccount();}else if(state.tab==='settings')content.innerHTML=settingsPage();else if(!state.id)await catalog(epoch);else if(state.tab==='overview')content.innerHTML=overview();else if(state.tab==='gallery')await gallery(epoch);else if(state.tab==='map')await mapPage(epoch);else if(state.tab==='quality')await quality(epoch);else if(state.tab==='stability'){content.innerHTML='<div id="stability-workspace"></div>';state.stabilityController=mountStability(document.querySelector('#stability-workspace'),{dataset:state.dataset,analysisRuns:state.runs});}
 if(epoch===state.epoch&&state.id&&state.tab!=='stability'&&activeRun())schedulePoll(epoch);
 }catch(error){if(epoch===state.epoch){navigation();content.innerHTML=empty('Не удалось открыть страницу',error.message,btn('refresh','Повторить'));}}
}
function schedulePoll(epoch){pollTimer=setTimeout(async()=>{if(epoch!==state.epoch)return;try{state.runs=await request(base()+'/analysis-runs?limit=100');if(epoch!==state.epoch)return;if(!activeRun()){await render();return;}const badge=document.querySelector('#run-status');if(badge)badge.innerHTML=status(state.runs[0]);schedulePoll(epoch);}catch(error){if(epoch===state.epoch)fail(error);}},3000);}

async function openImage(id){const epoch=++state.viewerEpoch;const dataset=state.id;const image=await request(`/api/datasets/${dataset}/images/${id}`);if(epoch!==state.viewerEpoch)return;const dialog=document.querySelector('#image-dialog');dialog.innerHTML=`<div class="dialog-header"><h2>${esc(image.relative_path)}</h2><button class="icon-button" data-action="close-image" aria-label="Закрыть">×</button></div><div class="viewer-layout"><div class="viewer-image"><img src="${imageUrl(dataset,id)}" alt="${esc(image.relative_path)}"></div><div class="viewer-details"><h3>Карточка изображения</h3><div class="metadata"><div>Разрешение<strong>${image.width} × ${image.height}</strong></div><div>Размер<strong>${bytes(image.size_bytes)}</strong></div><div>Загружено<strong>${date(image.created_at)}</strong></div><div>Экспорт<strong>${image.excluded_from_export?'Исключено':'Включено'}</strong></div></div><form id="image-edit" data-id="${id}"><label class="field">Метка класса<input name="label" maxlength="200" value="${esc(image.label||'')}" placeholder="Без метки"><small>Пустое поле снимает метку.</small></label><label class="check-field"><input name="excluded" type="checkbox" ${image.excluded_from_export?'checked':''}>Исключить из экспорта</label><button class="button primary" style="margin-top:20px">Сохранить изменения</button></form></div></div><div class="viewer-neighbors"><h3>Похожие изображения</h3><div id="viewer-neighbors" class="muted">Загрузка…</div></div>`;if(!dialog.open)dialog.showModal();
 try{const result=await request(`/api/datasets/${dataset}/similarity/${id}?top_k=8`);if(epoch!==state.viewerEpoch||!dialog.open)return;document.querySelector('#viewer-neighbors').innerHTML=result.neighbors.length?`<div class="image-grid">${result.neighbors.map(n=>imageCard(n.image,{dataset,selectable:false,similarity:n.similarity})).join('')}</div>`:'Других изображений пока нет.';}catch(error){if(epoch===state.viewerEpoch&&dialog.open)document.querySelector('#viewer-neighbors').textContent=error.message;}
}
function datasetForm(edit=false){const dataset=edit?state.dataset:null;formDialog(edit?'Изменить датасет':'Новый датасет',`<label class="field">Название<input name="name" required maxlength="200" value="${esc(dataset?.name||'')}" placeholder="Например, Городские сцены"></label><label class="field">Описание<textarea name="description" maxlength="5000" placeholder="Что находится в коллекции и для чего она нужна">${esc(dataset?.description||'')}</textarea></label>`,edit?'Сохранить':'Создать',async data=>{const result=await request(edit?base():'/api/datasets',{method:edit?'PUT':'POST',body:{name:data.get('name'),description:data.get('description')}});if(edit)await render();else location.hash=`#/datasets/${result.id}/overview`;toast(edit?'Изменения сохранены':'Датасет создан');});}
async function bulkUpdate(patch){const ids=[...state.selection];for(let offset=0;offset<ids.length;offset+=1000)await request(base()+'/images/bulk',{method:'PATCH',body:{image_ids:ids.slice(offset,offset+1000),...patch}});state.selection.clear();toast(`Обновлено изображений: ${ids.length}`);await render();}
async function saveDecision(key,decision){const revisions=state.reviews||await request(base()+'/reviews');await request(base()+'/reviews',{method:'PUT',body:{issue_key:key,decision,expected_data_revision:revisions.data_revision,expected_labels_revision:revisions.labels_revision}});toast('Решение сохранено');await render();}
async function uploadImages(files){if(state.uploadBusy)return;const dataset=state.id;const apiBase=base();const candidates=[...files];if(!candidates.length)return;state.uploadBusy=true;let uploaded=0,rejected=0;const errors=[];const initialEpoch=state.epoch;
 try{for(let offset=0;offset<candidates.length;offset+=100){const body=new FormData();for(const file of candidates.slice(offset,offset+100))body.append('files',file,file.webkitRelativePath||file.name);const progress=document.querySelector('#upload-progress');if(progress)progress.textContent=`Загружаем ${offset+1}–${Math.min(offset+100,candidates.length)} из ${candidates.length}…`;const result=await request(apiBase+'/images',{method:'POST',body});uploaded+=result.uploaded_count;rejected+=result.rejected_count;errors.push(...result.errors);}
 state.reports.set(dataset,{title:'Импорт изображений',message:`Загружено: ${uploaded}. Отклонено: ${rejected}.`,errors});toast(`Загружено изображений: ${uploaded}`);
 }catch(error){state.reports.set(dataset,{title:'Импорт прерван',message:`Успешно загружено до остановки: ${uploaded}. ${error.message}`,errors});fail(error);}finally{state.uploadBusy=false;if(initialEpoch===state.epoch)await render();}
}
async function uploadLabels(file){if(!file||state.uploadBusy)return;state.uploadBusy=true;const dataset=state.id;const epoch=state.epoch;try{const body=new FormData();body.append('file',file);const result=await request(base()+'/labels/import',{method:'POST',body});state.reports.set(dataset,{title:'Импорт меток',message:`Обновлено: ${result.updated_count}. Без изменений: ${result.unchanged_count}. Отклонено: ${result.rejected_count}.`,errors:result.errors});toast('Импорт меток завершён');}catch(error){fail(error);}finally{state.uploadBusy=false;if(epoch===state.epoch)await render();}}

document.addEventListener('click',async event=>{const button=event.target.closest('[data-action]');if(!button||button.disabled)return;const action=button.dataset.action;button.disabled=true;
 try{switch(action){
 case 'refresh':await render();break;
 case 'theme-toggle':{
  state.settings.theme=state.settings.theme==='arctic'?'aurora':'arctic';
  localStorage.setItem('vds-settings',JSON.stringify(state.settings));
  saveCloudSettings(state.settings).catch(fail);
  document.documentElement.dataset.theme=state.settings.theme;
  await render();break;
 }
 case 'new-dataset':datasetForm();break;
 case 'edit-dataset':datasetForm(true);break;
 case 'delete-dataset':{const dataset={...state.dataset};formDialog('Удалить датасет?',`<p>Коллекция «${esc(dataset.name)}», исходные изображения и результаты будут удалены без возможности восстановления.</p><label class="field">Для подтверждения введите название<input name="confirmation" required autocomplete="off"></label>`,'Удалить',async data=>{if(data.get('confirmation')!==dataset.name)throw new Error('Название не совпадает.');await request(`/api/datasets/${dataset.id}`,{method:'DELETE'});location.hash='#/datasets';toast('Датасет удалён');});break;}
 case 'export':await download(base()+'/export',`dataset-${state.id}.zip`);toast('Архив подготовлен для скачивания');break;
 case 'start-analysis':await request(base()+'/analysis-runs',{method:'POST',body:{batch_size:8}});toast('Анализ добавлен в очередь');await render();break;
 case 'view-image':await openImage(button.dataset.id);break;
 case 'close-image':state.viewerEpoch++;document.querySelector('#image-dialog').close();break;
 case 'select-page':state.pageImages.forEach(image=>state.selection.add(image.id));updateSelection();break;
 case 'clear-selection':state.selection.clear();updateSelection();mapSelection();break;
 case 'map-inspect':await inspectMapImage(button.dataset.id);break;
 case 'map-mode':
  state.mapMode=button.dataset.mode;await state.mapController?.setMode(state.mapMode);
  document.querySelectorAll('[data-action="map-mode"]').forEach(tool=>tool.setAttribute('aria-pressed',String(tool.dataset.mode===state.mapMode)));break;
 case 'map-reset':await state.mapController?.reset();break;
 case 'map-download':await state.mapController?.download();break;
 case 'map-class':{
  state.mapLabel=state.mapLabel===button.dataset.filter?'':button.dataset.filter;
  const filter=document.querySelector('#map-label');if(filter)filter.value=state.mapLabel;
  await redrawMap(state.epoch,state.mapLabel);break;
 }
 case 'map-fullscreen':{
  const workbench=document.querySelector('.map-workbench');
  if(document.fullscreenElement){await document.exitFullscreen();}
  else if(workbench?.requestFullscreen){try{await workbench.requestFullscreen();}catch{document.body.classList.toggle('map-immersive');}}
  else document.body.classList.toggle('map-immersive');
  state.mapController?.resize();break;
 }
 case 'bulk-label':formDialog('Назначить метку',`<p>Выбрано изображений: ${state.selection.size}</p><label class="field">Метка класса<input name="label" maxlength="200" placeholder="Пустое поле снимает метку"></label>`,'Применить',async data=>bulkUpdate({label:String(data.get('label')).trim()||null}));break;
 case 'bulk-exclude':await bulkUpdate({excluded_from_export:true});break;
 case 'bulk-include':await bulkUpdate({excluded_from_export:false});break;
 case 'gallery-prev':state.galleryOffset=Math.max(0,state.galleryOffset-state.settings.pageSize);await render();break;
 case 'gallery-next':state.galleryOffset+=state.settings.pageSize;await render();break;
 case 'catalog-prev':state.catalogOffset=Math.max(0,state.catalogOffset-20);await render();break;
 case 'catalog-next':state.catalogOffset+=20;await render();break;
 case 'quality-prev':state.qualityOffset=Math.max(0,state.qualityOffset-20);await render();break;
 case 'quality-next':state.qualityOffset+=20;await render();break;
 case 'quality-mode':state.qualityMode=button.dataset.mode;state.qualityOffset=0;state.qualityStatus='all';await render();break;
 case 'review-accept':await saveDecision(button.dataset.key,'accepted');break;
 case 'review-dismiss':await saveDecision(button.dataset.key,'dismissed');break;
 case 'keep-copy':{const group=state.qualityData.find(item=>item.issue_key===button.dataset.key);await request(base()+`/quality/exact-duplicates/${group.sha256}/resolve`,{method:'POST',body:{keep_image_id:button.dataset.id}});toast('Выбранная копия оставлена, остальные исключены из экспорта');await render();break;}
 case 'exclude-proposal':await request(base()+`/images/${button.dataset.id}`,{method:'PATCH',body:{excluded_from_export:true}});await saveDecision(button.dataset.key,'accepted');break;
 case 'apply-proposal':{const proposal=state.qualityData.find(item=>item.issue_key===button.dataset.key);await request(base()+`/images/${proposal.image.id}`,{method:'PATCH',body:{label:proposal.suggested_label}});state.reviews=await request(base()+'/reviews');await saveDecision(button.dataset.key,'accepted');break;}
 }}catch(error){fail(error);}finally{button.disabled=false;}
});
document.addEventListener('change',event=>{const target=event.target;if(target.matches('[data-select]')){target.checked?state.selection.add(target.dataset.select):state.selection.delete(target.dataset.select);updateSelection();mapSelection();}else if(target.id==='image-upload'||target.id==='folder-upload')uploadImages(target.files).catch(fail);else if(target.id==='labels-upload')uploadLabels(target.files[0]).catch(fail);else if(target.id==='map-label')redrawMap(state.epoch,target.value).catch(fail);else if(target.id==='map-show-excluded'){state.mapShowExcluded=target.checked;redrawMap(state.epoch,state.mapLabel).catch(fail);}else if(target.id==='review-filter'){state.qualityStatus=target.value;renderQualityCards();}});
document.addEventListener('submit',async event=>{const form=event.target;if(!['catalog-filter','gallery-filter','settings-form','image-edit'].includes(form.id))return;event.preventDefault();const button=event.submitter;if(button)button.disabled=true;const data=new FormData(form);
 try{if(form.id==='catalog-filter'){state.catalogQ=String(data.get('q'));state.catalogOffset=0;await render();}else if(form.id==='gallery-filter'){state.gallery={q:String(data.get('q')),label:String(data.get('label')),excluded:String(data.get('excluded'))};state.galleryOffset=0;await render();}else if(form.id==='settings-form'){const next=Object.fromEntries(data);for(const name of Object.keys(state.settings))if(name!=='theme')next[name]=Number(next[name]);if(next.minVotes>next.topK)throw new Error('Минимум голосов не может превышать число соседей.');localStorage.setItem('vds-settings',JSON.stringify(next));state.settings=loadSettings();document.documentElement.dataset.theme=state.settings.theme;state.galleryOffset=0;toast(cloudSignedIn()?'Настройки сохранены на устройстве. Синхронизируем…':'Настройки сохранены на устройстве');await render();if(cloudSignedIn()){await saveCloudSettings(state.settings);toast('Настройки сохранены в облаке');}}else if(form.id==='image-edit'){const id=form.dataset.id;await request(base()+`/images/${id}`,{method:'PATCH',body:{label:String(data.get('label')).trim()||null,excluded_from_export:data.has('excluded')}});document.querySelector('#image-dialog').close();toast('Изменения сохранены');await render();await openImage(id);}}catch(error){fail(error);}finally{if(button)button.disabled=false;}
});
document.addEventListener('dragover',event=>{const zone=event.target.closest('#drop-zone');if(zone){event.preventDefault();zone.classList.add('dragging');}});
document.addEventListener('dragleave',event=>{const zone=event.target.closest('#drop-zone');if(zone&&!zone.contains(event.relatedTarget))zone.classList.remove('dragging');});
document.addEventListener('drop',event=>{const zone=event.target.closest('#drop-zone');if(zone){event.preventDefault();zone.classList.remove('dragging');uploadImages(event.dataTransfer.files).catch(fail);}});
document.querySelector('#image-dialog').addEventListener('close',()=>state.viewerEpoch++);
window.addEventListener('hashchange',()=>render());
window.addEventListener('vds-cloud-settings',()=>{state.settings=loadSettings();document.documentElement.dataset.theme=state.settings.theme;state.galleryOffset=0;render();});
initCloud().catch(fail);
if(!location.hash)location.hash='#/datasets';else render();

document.addEventListener('fullscreenchange',()=>{
  const button=document.querySelector('[data-action="map-fullscreen"]');
  if(button){const expanded=Boolean(document.fullscreenElement);button.title=expanded?'Выйти из полноэкранного режима':'На весь экран';button.setAttribute('aria-label',button.title);button.innerHTML=icon(expanded?'close':'expand',18);}
  state.mapController?.resize();
});
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&document.body.classList.contains('map-immersive')){document.body.classList.remove('map-immersive');state.mapController?.resize();}
});

