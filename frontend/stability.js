import {stabilityMetricsMarkup} from './stability-metrics.js?v=7';
import {request,download} from './api.js';
import {esc,number,date,toast,labelText} from './ui.js?v=7';
import {icon} from './icons.js?v=7';
import {drawStabilityMap} from './stability-map.js?v=7';

const transformNames={brightness:'Затемнение',grayscale:'Удаление цвета',blur:'Размытие',jpeg:'Сжатие JPEG'};
const severityNames={1:'Мягкое',2:'Среднее',3:'Сильное'};
const percent=value=>value==null?'–':(100*value).toFixed(1)+'%';
const decimal=value=>value==null?'–':Number(value).toFixed(3);
const stageNames={pending:'В очереди',loading:'Подготовка',embeddings:'Извлечение признаков',neighbors:'Сравнение соседей',metrics:'Метрики карты',classifier:'Оценка классификатора',completed:'Завершён',failed:'Ошибка'};

export function mountStability(root,{dataset,analysisRuns}){
 const base=`/api/datasets/${dataset.id}/stability-runs`;
 let disposed=false,timer=null,epoch=0,plot=null,plotEpoch=0,inspectorEpoch=0,plotBuild=Promise.resolve(),runs=[],result=null,selectedRunId=null,selectedImageId=null,filter='',mix=1;
 let formValues={transform:'brightness',severity:2,topK:8,includeExcluded:false},busy=false;
 let classificationRows=null,classificationSummary=null,classificationEnabled=false,classificationName='';
 const abort=new AbortController();
 const call=(path,options={})=>request(path,{...options,signal:abort.signal});
 const current=()=>runs.find(run=>run.id===selectedRunId);
 const source=()=>analysisRuns.find(run=>run.status==='completed'&&run.data_revision===dataset.data_revision);
 const active=()=>runs.find(run=>['pending','running'].includes(run.status));
 const button=(action,label,extra='')=>`<button class="button" type="button" data-stability-action="${action}" ${extra}>${label}</button>`;
 const downloadButton=(action,label,disabled=false)=>button(action,label,disabled?'disabled':'');
 function message(text,error=true){if(disposed)return;const box=root.querySelector('#stability-message');if(box){box.hidden=false;box.className=`notice ${error?'error':''}`;box.textContent=text;}else toast(text,error);}
 function snapshotForm(){const form=root.querySelector('#stability-form');if(!form)return;const data=new FormData(form);formValues={transform:String(data.get('transform')),severity:Number(data.get('severity')),topK:Number(data.get('top_k')),includeExcluded:data.has('include_excluded')};}
 function draw(){
  if(disposed)return;plotEpoch++;inspectorEpoch++;plot?.dispose();plot=null;
  const run=current(),canStart=Boolean(source())&&!active()&&!busy;
  root.innerHTML=`<div class="page-heading"><div><div class="eyebrow"><span></span>ИССЛЕДОВАНИЕ УСТОЙЧИВОСТИ</div><h1>Что меняет сходство<span class="title-dot">?</span></h1><p>Посмотрите, как цвет, освещение и качество снимков влияют на визуальные признаки.</p></div><div class="actions"><a class="button" href="#/datasets/${dataset.id}/map">${icon('map',16)}Карта сходства</a>${downloadButton('summary',icon('download',16)+'Сводка CSV',!runs.some(r=>r.status==='completed'))}</div></div><div id="stability-message" hidden></div>
  <section class="panel glass-panel stability-controls"><form id="stability-form"><div class="stability-form-grid"><label class="field">Воздействие<select name="transform">${Object.entries(transformNames).map(([key,title])=>`<option value="${key}" ${formValues.transform===key?'selected':''}>${title}</option>`).join('')}</select></label><label class="field">Степень<select name="severity">${[1,2,3].map(n=>`<option value="${n}" ${formValues.severity===n?'selected':''}>${severityNames[n]}</option>`).join('')}</select></label><label class="field">Ближайших соседей<input type="number" name="top_k" value="${formValues.topK}" min="1" max="50" required></label><button class="button primary" type="submit" ${canStart?'':'disabled'}>${icon('sparkle',16)}${busy?'Отправляем…':'Запустить эксперимент'}</button></div><label class="check-field"><input name="include_excluded" type="checkbox" ${formValues.includeExcluded?'checked':''}>Учитывать изображения, исключённые из экспорта</label><details class="stability-classifier-input" ${classificationRows?'open':''}><summary>Balanced Accuracy, Recall и матрицы ошибок</summary><p class="stability-small">Нужны проверенные метки и независимое разбиение train/test. Классификатор обучается только на исходной train-части.</p><div class="actions"><label class="button">Загрузить CSV<input type="file" id="stability-classifier-csv" accept=".csv,text/csv" hidden ${busy?'disabled':''}></label>${button('demo-split','Демо-разбиение цветов',busy?'disabled':'')}</div><p class="stability-small">Колонки: filename,true_label,split,source_group. До 5 МБ.</p>${classificationRows?`<p class="stability-small">${esc(classificationName)} · train: ${classificationSummary.train_count}, test: ${classificationSummary.test_count}, групп: ${classificationSummary.source_group_count}.</p>`:''}<label class="check-field"><input type="checkbox" id="stability-classifier-enabled" ${classificationEnabled?'checked':''} ${classificationRows?'':'disabled'}>Вычислить метрики классификатора</label></details><p class="stability-safe-note">Воздействия применяются к копиям в памяти. Исходные файлы и метки сохраняются. Анализ выполняется на CPU.</p></form>${!source()?`<div class="notice">Сначала завершите обычный анализ датасета. <a href="#/datasets/${dataset.id}/overview">Открыть обзор ›</a></div>`:''}</section>
  ${active()?`<div class="panel stability-progress"><div><strong>${esc(transformNames[active().config.transform.kind])} · ${stageNames[active().stage]||'Выполняется'}</strong><span>${active().progress}%</span></div><progress max="100" value="${active().progress}"></progress><p>Можно продолжить работу с приложением. Результат сохранится в истории.</p></div>`:''}
  <div class="stability-run-picker"><label class="field">Эксперимент<select id="stability-run">${runs.length?runs.map(r=>`<option value="${r.id}" ${r.id===selectedRunId?'selected':''}>${esc(transformNames[r.config.transform.kind])} · ${severityNames[r.config.transform.severity]} · ${date(r.created_at)} · ${stageNames[r.status]}</option>`).join(''):'<option>Запусков пока нет</option>'}</select></label>${button('refresh','Обновить')}</div>
  <div id="stability-result">${result?resultMarkup():run?.status==='failed'?`<div class="notice error">${esc(run.error_message)}</div>`:run&&['pending','running'].includes(run.status)?'<div class="empty"><h3>Эксперимент выполняется</h3><p>Состояние обновляется автоматически. После перезапуска приложения очередь обрабатывается вместе с обычным анализом.</p></div>':'<div class="empty"><div class="empty-icon">☄</div><h3>Увидеть, что сохраняется</h3><p>Выберите воздействие и запустите эксперимент. На общей карте появятся исходные и изменённые изображения, а рядом – метрики устойчивости.</p></div>'}</div>`;
  if(result){drawPlot().catch(handleError);inspect(selectedImageId).catch(handleError);}
 }
 function resultMarkup(){
  const m=result.metrics;
  const stale=result.data_changed_since_run||result.labels_changed_since_run||result.selection_changed_since_run;
  return `${stale?'<div class="notice">Датасет изменился после этого запуска. Показан сохранённый снимок; для актуальных результатов создайте новый эксперимент.</div>':''}
  ${m.trivial_neighborhood?'<div class="notice">Выбранное число соседей охватывает все уникальные изображения. Сохранение соседей в таком случае малоинформативно; уменьшите k или добавьте данные.</div>':''}
  <div class="stats stability-stats">${[[percent(m.neighbor_retention),'Сохранено соседей','Чем выше, тем стабильнее окружение изображения'],[decimal(m.embedding_cosine),'Сходство с оригиналом','Среднее косинусное сходство признаков пары до/после'],[number(m.processed_count),'Изображений',`Уникальное содержимое: ${number(m.unique_content_count)}`],[Number(m.total_seconds).toFixed(1)+' с','Время эксперимента','Без повторного извлечения исходных признаков']].map(([value,title,hint])=>`<div class="stat" title="${esc(hint)}"><strong>${value}</strong><span>${title}</span></div>`).join('')}</div>
  <div class="stability-workbench"><section class="glass-panel stability-map-panel"><div class="map-toolbar"><div class="map-toolbar-label">${icon('map',17)}<span>${esc(result.transform.name)} · ${severityNames[result.transform.severity]}</span></div><div class="map-tools">${button('reset',icon('reset',16),'title="Сбросить масштаб"')}${button('map-download',icon('download',16),'title="Скачать карту PNG"')}</div></div><div id="stability-map" class="stability-map" aria-label="Карта устойчивости изображений"></div><div class="stability-map-bottom"><label>До<input id="stability-mix" type="range" min="0" max="100" step="1" value="${mix*100}" aria-label="Переход между исходными и изменёнными изображениями">После</label><span id="stability-mix-value">${Math.round(mix*100)}%</span></div><div class="stability-legend"><span class="stability-ghost-dot"></span>Исходное положение<span class="stability-gradient"></span>Меньше соседей › больше соседей</div><p class="stability-map-note">Одна PCA обучена на исходных признаках. Линии показывают смещение выбранного изображения или 12 наиболее изменившихся. Метрики вычислены в полном пространстве признаков.</p></section>
  <aside class="stability-rail"><section class="panel glass-panel"><label class="field">Класс<select id="stability-label"><option value="">Все классы</option>${[...new Set(result.points.map(p=>p.label_snapshot))].sort((a,b)=>String(a).localeCompare(String(b),'ru')).map(label=>`<option value="${esc(label===null?'__unlabeled__':'label:'+label)}" ${filter===(label===null?'__unlabeled__':'label:'+label)?'selected':''}>${esc(labelText(label))}</option>`).join('')}</select></label><h2>Изменились сильнее</h2><p class="stability-small">Сначала меньше сохранённых соседей, затем больше изменение признаков.</p><div id="stability-ranking" class="stability-ranking"></div></section><section class="panel glass-panel" id="stability-inspector"></section></aside></div>
  <section class="panel glass-panel stability-class-panel"><div class="panel-heading"><h2>Устойчивость по классам</h2><div class="actions">${button('recalculate','Пересчитать метрики',active()||busy?'disabled':'')}${button('report','Отчёт JSON')}${button('export','Экспорт эксперимента ZIP')}</div></div><div class="table-scroll"><table><thead><tr><th>Класс</th><th>Изображений</th><th>Сохранено соседей</th><th>Сходство признаков</th><th>Соседей того же класса: до › после</th></tr></thead><tbody>${m.per_class.map(row=>`<tr><td>${esc(labelText(row.label))}</td><td>${row.count}</td><td>${percent(row.neighbor_retention)}</td><td>${decimal(row.embedding_cosine)}</td><td>${percent(row.class_agreement_before)} › ${percent(row.class_agreement_after)}</td></tr>`).join('')}</tbody></table></div><p class="stability-small">Согласованность соседей рассчитана по меткам снимка. Она не является точностью классификатора. Влияние цвета или фона требует отдельной интерпретации; карта не доказывает причину изменения.</p><p class="stability-small">PCA сохраняет ${(100*m.projection_explained_variance).toFixed(1)}% дисперсии исходных признаков. Отсутствие заметного смещения в 2D не гарантирует устойчивость.</p></section>${stabilityMetricsMarkup(m)}`;
 }
 function visible(){return result.points.filter(p=>!filter||(filter==='__unlabeled__'?p.label_snapshot===null:p.label_snapshot===filter.slice(6)));}
 function ranked(){return [...visible()].sort((a,b)=>(a.neighbor_retention??2)-(b.neighbor_retention??2)||b.cosine_distance-a.cosine_distance);}
 function drawPlot(){
  const token=++plotEpoch;const operation=plotBuild.catch(()=>{}).then(async()=>{
  if(disposed||token!==plotEpoch||!result)return;plot?.dispose();plot=null;
  const host=root.querySelector('#stability-map');if(!host)return;
  const ranking=root.querySelector('#stability-ranking');
  ranking.innerHTML=ranked().slice(0,30).map(p=>`<button type="button" class="stability-rank ${p.image_id===selectedImageId?'active':''}" data-stability-action="inspect" data-id="${p.image_id}"><span class="truncate">${esc(p.relative_path)}</span><strong>${percent(p.neighbor_retention)}</strong></button>`).join('')||'<p>Нет изображений этого класса.</p>';
  const controller=await drawStabilityMap(host,visible(),{allPoints:result.points,mix,selectedId:selectedImageId,runId:result.run.id,onOpen:id=>selectImage(id)});
  if(disposed||token!==plotEpoch){controller?.dispose();return;}plot=controller;
  });plotBuild=operation;return operation;
 }
 async function selectImage(id){selectedImageId=id;drawPlot().catch(handleError);await inspect(id);}
 async function inspect(id){
  const token=++inspectorEpoch,host=root.querySelector('#stability-inspector');if(!host||!result)return;
  const point=result.points.find(p=>p.image_id===id);
  if(!point){host.innerHTML='<h2>До и после</h2><p>Выберите изображение на карте.</p>';return;}
  host.innerHTML=`<h2>До и после</h2><p class="stability-filename">${esc(point.relative_path)}</p><div class="stability-previews"><figure><img src="${point.content_url}" alt="Исходное изображение"><figcaption>Оригинал</figcaption></figure><figure><img src="${point.preview_url}" alt="После воздействия"><figcaption>После воздействия</figcaption></figure></div><dl class="stability-point-metrics"><div><dt>Сохранено соседей</dt><dd>${percent(point.neighbor_retention)}</dd></div><div><dt>Сходство с оригиналом</dt><dd>${decimal(point.embedding_cosine)}</dd></div><div><dt>Соседей в сравнении</dt><dd>${point.neighbor_count}</dd></div><div><dt>Метка снимка</dt><dd>${esc(labelText(point.label_snapshot))}</dd></div></dl><div id="stability-neighbors"><p>Загружаем соседей…</p></div>`;
  const neighbors=await call(`${base}/${result.run.id}/images/${id}/neighbors`);
  if(disposed||token!==inspectorEpoch||!host.isConnected)return;
  const retained=new Set(neighbors.before.map(p=>p.sha256));
  host.querySelector('#stability-neighbors').innerHTML=['before','after'].map(key=>`<h3>${key==='before'?'Соседи до (до 12 примеров)':'Соседи после (до 12 примеров)'}</h3><div class="stability-neighbor-grid">${neighbors[key].slice(0,12).map(p=>`<button type="button" data-stability-action="inspect" data-id="${p.image_id}" class="stability-neighbor ${key==='after'&&retained.has(p.sha256)?'retained':''}" title="${esc(p.relative_path)} · ${decimal(p.similarity)}"><img loading="lazy" src="${key==='before'?p.content_url:p.preview_url}" alt="${esc(p.relative_path)}"><span>${esc(labelText(p.label))}</span></button>`).join('')||'<p>Нет уникальных соседей.</p>'}</div>`).join('');
 }
 async function refresh(){
  if(disposed)return;const token=++epoch;clearTimeout(timer);
  try{
   const loaded=await call(base);
   if(disposed||token!==epoch)return;runs=loaded;
   if(!selectedRunId||!runs.some(r=>r.id===selectedRunId))selectedRunId=runs[0]?.id||null;
   const run=current();
   if(run?.status==='completed'&&result?.run.id!==run.id){const data=await call(`${base}/${run.id}/result`);if(disposed||token!==epoch)return;result=data;filter='';mix=1;selectedImageId=ranked()[0]?.image_id||null;}
   else if(run?.status!=='completed')result=null;
   draw();
  }catch(err){if(!disposed&&!root.querySelector('#stability-form'))root.innerHTML='<div class="empty"><h3>Не удалось загрузить эксперименты</h3>'+button('refresh','Повторить')+'</div>';handleError(err);}
  if(!disposed&&active())timer=setTimeout(refresh,2500);
 }
 function handleError(err){if(!disposed&&err.name!=='AbortError')message(err.message);}
 async function loadClassification(file){
  if(busy)return;busy=true;snapshotForm();let uploadError=null;
  try{
   let data;
   if(file){const body=new FormData();body.append('file',file);data=await call(`${base}/classifier-split`,{method:'POST',body});}
   else{data=await call(`${base}/classifier-demo`);formValues.includeExcluded=true;}
   if(disposed)return;
   classificationRows=data.rows;classificationSummary=data.summary;classificationEnabled=true;classificationName=file?.name||'Демонстрационные цветы: рабочий эталон TF Flowers';
   toast('Разбиение загружено. Метрики классификатора включены.');
  }catch(err){uploadError=err;}finally{busy=false;if(!disposed){draw();if(uploadError)handleError(uploadError);}}
 }
 async function recalculate(){
  if(busy||!result)return;busy=true;
  try{
   const old=result.run;
   const run=await call(base,{method:'POST',body:{source_run_id:old.source_run_id,reuse_run_id:old.id,transform:old.config.transform.kind,severity:old.config.transform.severity,top_k:old.config.top_k,include_excluded:old.config.include_excluded,batch_size:8,classification_rows:classificationEnabled?classificationRows:null}});
   if(disposed)return;selectedRunId=run.id;result=null;toast('Метрики добавлены в очередь. Признаки будут использованы повторно.');await refresh();
  }catch(err){handleError(err);}finally{busy=false;}
 }
 async function onSubmit(event){
  if(event.target.id!=='stability-form')return;event.preventDefault();if(busy)return;
  snapshotForm();busy=true;const submit=event.submitter;if(submit)submit.disabled=true;
  try{const run=await call(base,{method:'POST',body:{source_run_id:source()?.id,transform:formValues.transform,severity:formValues.severity,top_k:formValues.topK,include_excluded:formValues.includeExcluded,batch_size:8,classification_rows:classificationEnabled?classificationRows:null}});if(disposed)return;selectedRunId=run.id;result=null;toast('Эксперимент добавлен в очередь');await refresh();}
  catch(err){handleError(err);}finally{busy=false;if(submit?.isConnected)submit.disabled=!source()||Boolean(active());}
 }
 async function onClick(event){
  const button=event.target.closest('[data-stability-action]');if(!button||button.disabled)return;
  const action=button.dataset.stabilityAction;button.disabled=true;
  try{
   if(action==='inspect')await selectImage(button.dataset.id);
   else if(action==='refresh'){snapshotForm();result=null;await refresh();}
   else if(action==='demo-split'){snapshotForm();await loadClassification(null);}
   else if(action==='recalculate'&&result){snapshotForm();await recalculate();}
   else if(action==='reset')await plot?.reset();
   else if(action==='map-download')await plot?.download();
   else if(action==='summary')await download(`${base}/summary.csv`,'stability-summary.csv');
   else if(action==='report'&&result)await download(`${base}/${result.run.id}/report.json`,`stability-${result.run.id}.json`);
   else if(action==='export'&&result)await download(`${base}/${result.run.id}/export`,`stability-${result.run.id}.zip`);
  }catch(err){handleError(err);}finally{button.disabled=false;}
 }
 function onChange(event){
  const target=event.target;
  if(target.closest('#stability-form'))snapshotForm();
  if(target.id==='stability-classifier-enabled')classificationEnabled=target.checked;
  if(target.id==='stability-classifier-csv')loadClassification(target.files[0]).catch(handleError);
  if(target.id==='stability-run'){snapshotForm();selectedRunId=target.value;result=null;refresh();}
  if(target.id==='stability-label'){filter=target.value;selectedImageId=ranked()[0]?.image_id||null;drawPlot().catch(handleError);inspect(selectedImageId).catch(handleError);}
 }
 function onInput(event){if(event.target.id==='stability-mix'){mix=Number(event.target.value)/100;const label=root.querySelector('#stability-mix-value');if(label)label.textContent=Math.round(mix*100)+'%';plot?.setMix(mix)?.catch(handleError);}}
 root.addEventListener('submit',onSubmit);root.addEventListener('click',onClick);root.addEventListener('change',onChange);root.addEventListener('input',onInput);
 root.innerHTML='<div class="loading">Загружаем эксперименты устойчивости…</div>';
 refresh();
 return{dispose(){disposed=true;epoch++;plotEpoch++;inspectorEpoch++;clearTimeout(timer);abort.abort();plot?.dispose();root.removeEventListener('submit',onSubmit);root.removeEventListener('click',onClick);root.removeEventListener('change',onChange);root.removeEventListener('input',onInput);}};
}


