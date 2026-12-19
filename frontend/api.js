export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}
export async function request(path, {body, method = 'GET', meta = false, ...options} = {}) {
  const headers = new Headers(options.headers);
  if (body !== undefined && !(body instanceof FormData)) { headers.set('Content-Type','application/json'); body = JSON.stringify(body); }
  let response;
  try { response = await fetch(path, {...options, headers, method, body}); }
  catch { throw new ApiError('Нет связи с приложением. Убедитесь, что локальный сервер запущен.',0); }
  if (!response.ok) {
    let message = `Не удалось выполнить запрос (${response.status}).`;
    try { const error = await response.json(); message = Array.isArray(error.detail) ? error.detail.map(item=>`${item.loc?.slice(-1).join('') || 'Поле'}: ${item.msg}`).join('; ') : error.detail || message; }
    catch { if(response.status===500) message='Ошибка сервера. Подробности находятся в терминале приложения.'; }
    throw new ApiError(message,response.status);
  }
  if(response.status===204) return null;
  const data = await response.json();
  return meta ? {items:data,total:Number(response.headers.get('X-Total-Count') ?? data.length)} : data;
}
export function query(values) { const params=new URLSearchParams(); for(const [key,value] of Object.entries(values)) if(value!==undefined && value!==null && value!=='') params.set(key,value); return params.size ? `?${params}` : ''; }
export async function download(path,fallback) {
  let response; try {response=await fetch(path);} catch {throw new ApiError('Нет связи с приложением.',0);}
  if(!response.ok) {let message='Не удалось подготовить экспорт.';try{message=(await response.json()).detail||message;}catch{}throw new ApiError(message,response.status);}
  const url=URL.createObjectURL(await response.blob());const link=document.createElement('a');link.href=url;link.download=fallback;link.click();setTimeout(()=>URL.revokeObjectURL(url),30000);
}

