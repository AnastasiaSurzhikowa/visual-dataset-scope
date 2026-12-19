import {icon} from './icons.js?v=7';
export const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export const number=value=>new Intl.NumberFormat('ru-RU').format(value??0);
export const date=value=>new Date(value).toLocaleString('ru-RU',{day:'numeric',month:'short',year:'numeric'});
export function bytes(value){if(value<1024)return `${value} Б`;if(value<1024**2)return `${(value/1024).toFixed(1)} КБ`;return `${(value/1024**2).toFixed(1)} МБ`;}
export const imageUrl=(dataset,image)=>`/api/datasets/${encodeURIComponent(dataset)}/images/${encodeURIComponent(image)}/content`;
export const labelText=label=>label??'Без метки';
export const palette=['#79d9f0','#c3a2ef','#e4bc7c','#70d4b0','#ee9dba','#88a9f3','#b7cf77','#e8a483'];
let classColors=new Map();
export function setLabelColors(labels){classColors=new Map([...new Set(labels.filter(label=>label!==null))].sort().map((label,index)=>[label,palette[index%palette.length]]));}
export function labelColor(label){if(label===null)return '#70869b';if(classColors.has(label))return classColors.get(label);let hash=0;for(const char of label)hash=((hash<<5)-hash+char.charCodeAt(0))|0;return palette[(hash>>>0)%palette.length];}
export function toast(message,error=false){const item=document.createElement('div');item.className=`toast ${error?'error':''}`;item.textContent=message;document.querySelector('#toasts').append(item);setTimeout(()=>item.remove(),error?10000:5000);}
export function empty(title,description='',action=''){return `<div class="empty"><div class="empty-icon">${icon('map',32)}</div><h3>${esc(title)}</h3><p>${esc(description)}</p>${action}</div>`;}
export function status(run){const names={pending:'В очереди',running:'Выполняется',completed:'Завершён',failed:'Ошибка'};return run?`<span class="badge ${run.status}">${esc(names[run.status])}</span>`:'<span class="badge">Ещё не запускался</span>';}
export function imageCard(image,{dataset,selected=false,selectable=true,similarity}={}){
 const id=image.id??image.image_id;
 return `<article class="image-card ${selected?'selected':''} ${image.excluded_from_export?'excluded':''}"><div class="image-preview"><button class="preview-button" data-action="view-image" data-id="${esc(id)}" aria-label="Открыть ${esc(image.relative_path)}"><img loading="lazy" src="${imageUrl(dataset,id)}" alt="${esc(image.relative_path)}"></button>${selectable?`<input type="checkbox" class="image-select" aria-label="Выбрать ${esc(image.relative_path)}" data-select="${esc(id)}" ${selected?'checked':''}>`:''}${image.excluded_from_export?'<span class="image-flag">Исключено</span>':''}</div><div class="image-caption"><button class="text-button truncate" data-action="view-image" data-id="${esc(id)}">${esc(image.relative_path)}</button><div class="caption-meta"><span class="label"><i style="background:${labelColor(image.label)}"></i>${esc(labelText(image.label))}</span>${similarity!==undefined?`<b>${(similarity*100).toFixed(1)}%</b>`:image.width?`<span>${image.width} × ${image.height}</span>`:''}</div></div></article>`;
}
export function formDialog(title,body,submitLabel,onSubmit){
 const dialog=document.querySelector('#form-dialog');dialog.innerHTML=`<form><div class="dialog-header"><h2>${esc(title)}</h2><button type="button" class="icon-button" data-close aria-label="Закрыть">×</button></div><div class="dialog-body">${body}</div><div class="dialog-actions"><button type="button" class="button" data-close>Отмена</button><button class="button primary" type="submit">${esc(submitLabel)}</button></div></form>`;
 dialog.querySelectorAll('[data-close]').forEach(button=>button.onclick=()=>dialog.close());
 dialog.querySelector('form').onsubmit=async event=>{event.preventDefault();const button=event.submitter;button.disabled=true;try{await onSubmit(new FormData(event.currentTarget));dialog.close();}catch(error){toast(error.message,true);}finally{button.disabled=false;}};dialog.showModal();
}
export const defaultSettings={theme:'aurora',pageSize:24,threshold:0.95,topK:5,agreement:0.8,minSimilarity:0.5,minVotes:2};
export function normalizeSettings(saved={}){if(!saved||typeof saved!=='object'||Array.isArray(saved))saved={};const value={...defaultSettings};for(const name of Object.keys(defaultSettings))if(Object.hasOwn(saved,name))value[name]=saved[name];value.theme=['arctic','graphite'].includes(value.theme)?'arctic':'aurora';for(const[name,min,max]of[['pageSize',12,100],['threshold',0,1],['topK',2,30],['agreement',0.51,1],['minSimilarity',0,1],['minVotes',2,30]])value[name]=Number.isFinite(Number(value[name]))?Math.min(max,Math.max(min,Number(value[name]))):defaultSettings[name];for(const name of['pageSize','topK','minVotes'])value[name]=Math.floor(value[name]);value.minVotes=Math.min(value.minVotes,value.topK);return value;}
export function loadSettings(){let saved={};try{saved=JSON.parse(localStorage.getItem('vds-settings')||'{}');}catch{}return normalizeSettings(saved);}

