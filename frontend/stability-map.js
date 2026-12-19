import {esc} from './ui.js?v=7';

// Одна PCA, обученная только на исходных признаках; общий масштаб до/после.
export async function drawStabilityMap(element,points,{allPoints=points,mix=1,selectedId=null,runId,onOpen}){
 if(!window.Plotly)throw new Error('Карта не загрузилась. Обновите страницу приложения.');
 const styles=getComputedStyle(document.documentElement);
 const color=(key,fallback)=>styles.getPropertyValue(key).trim()||fallback;
 const risk=value=>value===null?'#aab0c7':`rgb(${Math.round(239-116*value)},${Math.round(109+111*value)},${Math.round(192+42*value)})`;
 const end=(p,axis,t=mix)=>p[axis]+t*(p['after_'+axis]-p[axis]);
 const selected=points.find(p=>p.image_id===selectedId);
 const links=selected?[selected]:[...points].sort((a,b)=>b.cosine_distance-a.cosine_distance).slice(0,12);
 const lineCoordinates=axis=>links.flatMap(p=>[p[axis],end(p,axis),null]);
 const traces=[
  {type:'scattergl',mode:'lines',x:lineCoordinates('x'),y:lineCoordinates('y'),line:{color:'rgba(207,189,238,.48)',width:1.2},hoverinfo:'skip',showlegend:false},
  {type:'scattergl',mode:'markers',name:'Исходные',x:points.map(p=>p.x),y:points.map(p=>p.y),customdata:points.map(p=>p.image_id),text:points.map(p=>esc(p.relative_path)),marker:{size:8,color:'rgba(206,211,235,.35)',symbol:'circle-open',line:{width:1.3}},hovertemplate:'%{text}<br>Исходное положение<extra></extra>'},
  {type:'scattergl',mode:'markers',name:'После воздействия',x:points.map(p=>end(p,'x')),y:points.map(p=>end(p,'y')),customdata:points.map(p=>p.image_id),text:points.map(p=>`${esc(p.relative_path)}<br>Сохранено соседей: ${p.neighbor_retention===null?'нет соседей':(100*p.neighbor_retention).toFixed(1)+'%'}`),marker:{size:10,color:points.map(p=>risk(p.neighbor_retention)),line:{width:.6,color:'rgba(255,255,255,.65)'}},hovertemplate:'%{text}<extra></extra>'},
  {type:'scattergl',mode:'markers',x:selected?[end(selected,'x')]:[],y:selected?[end(selected,'y')]:[],marker:{size:23,color:'rgba(0,0,0,0)',line:{width:2,color:color('--accent','#edb7eb')}},hoverinfo:'skip',showlegend:false},
 ];
 function range(axis){const values=allPoints.flatMap(p=>[p[axis],p['after_'+axis]]);let lo=Infinity,hi=-Infinity;for(const value of values){lo=Math.min(lo,value);hi=Math.max(hi,value);}const pad=Math.max((hi-lo)*.08,.015);return[lo-pad,hi+pad];}
 const axis=name=>({range:range(name),title:{text:name==='x'?'PCA 1':'PCA 2',font:{size:11}},gridcolor:color('--plot-grid','rgba(196,172,226,.08)'),zeroline:false,tickfont:{size:10,color:color('--plot-axis','#aaa3c1')}});
 await window.Plotly.newPlot(element,traces,{paper_bgcolor:'rgba(0,0,0,0)',plot_bgcolor:'rgba(0,0,0,0)',font:{family:'Segoe UI, sans-serif',color:color('--text','#f5efff')},margin:{l:44,r:20,t:20,b:42},xaxis:axis('x'),yaxis:axis('y'),dragmode:'pan',hovermode:'closest',showlegend:false,uirevision:`stability-${runId}`,hoverlabel:{bgcolor:color('--plot-tooltip','#2b1d3c'),font:{color:'#fff'}}},{responsive:true,displayModeBar:false,scrollZoom:true,displaylogo:false});
 if(!element.isConnected){window.Plotly.purge(element);return null;}
 element.on('plotly_click',event=>{const p=event.points?.find(p=>typeof p.customdata==='string');if(p)onOpen(p.customdata);});
 let disposed=false,frame=0,pending=Promise.resolve();
 const observer=new ResizeObserver(()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(()=>{if(!disposed&&element.isConnected)window.Plotly.Plots.resize(element);});});observer.observe(element);
 return{
  setMix(value){mix=value;pending=pending.catch(()=>{}).then(()=>{if(disposed)return;return window.Plotly.restyle(element,{x:[lineCoordinates('x'),points.map(p=>p.x),points.map(p=>end(p,'x')),selected?[end(selected,'x')]:[]],y:[lineCoordinates('y'),points.map(p=>p.y),points.map(p=>end(p,'y')),selected?[end(selected,'y')]:[]]});});return pending;},
  reset(){return window.Plotly.relayout(element,{'xaxis.range':range('x'),'yaxis.range':range('y')});},
  download(){return window.Plotly.downloadImage(element,{format:'png',filename:'dataset-stability-map',scale:2});},
  dispose(){disposed=true;observer.disconnect();cancelAnimationFrame(frame);window.Plotly.purge(element);},
 };
}

