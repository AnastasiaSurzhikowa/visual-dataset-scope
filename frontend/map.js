import {labelColor, labelText} from './ui.js?v=7';

// Координаты остаются результатом PCA: оформление не изменяет геометрию данных.
export async function drawMap(element, points, {onSelect, onOpen, selectedIds = [], mode = 'lasso'}) {
  if (!window.Plotly) throw new Error('Не удалось загрузить карту. Обновите страницу после запуска сервера.');
  const styles=getComputedStyle(document.documentElement);
  const themeValue=(name,fallback)=>styles.getPropertyValue(name).trim()||fallback;
  const axisColor=themeValue('--plot-axis','#a8a2c2');
  const groups = new Map();
  for (const point of points) {
    const key = point.label ?? null;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(point);
  }
  const selected = new Set(selectedIds);
  const cleanText = value => String(value).replace(/[<>&]/g, '');
  const traces = [];
  if (points.length <= 8000) {
    traces.push({
      type:'scattergl', mode:'markers', x:points.map(p=>p.x), y:points.map(p=>p.y),
      hoverinfo:'skip', showlegend:false,
      marker:{size:27, color:points.map(p=>labelColor(p.label)), opacity:0.075},
      selected:{marker:{opacity:0.065}}, unselected:{marker:{opacity:0.04}},
    });
  }
  for (const [label, group] of groups) {
    traces.push({
      type:'scattergl', mode:'markers', name:cleanText(labelText(label)), showlegend:false,
      x:group.map(p=>p.x), y:group.map(p=>p.y), customdata:group.map(p=>p.image_id),
      text:group.map(p=>cleanText(p.relative_path)),
      hovertemplate:'<b>%{text}</b><br>%{fullData.name}<extra></extra>',
      marker:{size:10, color:labelColor(label), opacity:group.map(p=>p.excluded_from_export ? 0.22 : 0.95), line:{width:0.8,color:'rgba(242,246,255,0.75)'}},
      selectedpoints:selected.size ? group.flatMap((p,index)=>selected.has(p.image_id) ? [index] : []) : null,
      selected:{marker:{opacity:1,size:13}}, unselected:{marker:{opacity:0.19}},
    });
  }
  const grid=themeValue('--plot-grid','rgba(196,172,226,0.08)');
  const axis = title => ({
    title:{text:title,font:{size:11,color:axisColor},standoff:14},
    gridcolor:grid, zeroline:false, tickfont:{size:10,color:axisColor},
    showline:false, ticks:'', automargin:true,
  });
  await window.Plotly.newPlot(element, traces, {
    paper_bgcolor:'rgba(0,0,0,0)', plot_bgcolor:'rgba(0,0,0,0)',
    font:{family:'Segoe UI, sans-serif',color:themeValue('--text','#f0eafa'),size:11},
    margin:{l:50,r:24,t:22,b:45}, dragmode:mode, hovermode:'closest',
    xaxis:axis('PCA 1'), yaxis:axis('PCA 2'), showlegend:false, autosize:true,
    hoverlabel:{bgcolor:themeValue('--plot-tooltip','#2b1d3c'),bordercolor:themeValue('--accent','#edb7eb'),font:{color:'#f9f5ff',size:12}},
    selectionrevision:0, uirevision:'dataset-map',
  }, {
    responsive:true, displayModeBar:false, displaylogo:false, scrollZoom:true,
    locale:'ru', doubleClick:'reset',
  });
  if (!element.isConnected) { window.Plotly.purge(element); return null; }
  element.on('plotly_selected', event => onSelect([...new Set((event?.points ?? []).map(p=>p.customdata).filter(Boolean))]));
  element.on('plotly_deselect', () => onSelect([]));
  element.on('plotly_click', event => {
    const point = event.points?.find(p=>typeof p.customdata==='string');
    if (point) onOpen(point.customdata);
  });
  let frame = 0;
  let disposed = false;
  const resize = () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => { if (!disposed && element.isConnected && element.clientWidth) window.Plotly.Plots.resize(element); });
  };
  const observer = new ResizeObserver(resize);
  observer.observe(element);
  return {
    setMode(next) { return window.Plotly.relayout(element,{dragmode:next}); },
    reset() { return window.Plotly.relayout(element,{'xaxis.autorange':true,'yaxis.autorange':true}); },
    select(ids) {
      const chosen=new Set(ids);
      return window.Plotly.restyle(element,{selectedpoints:traces.map(trace=>!chosen.size || !trace.customdata ? null : trace.customdata.flatMap((id,index)=>chosen.has(id)?[index]:[]))});
    },
    download() { return window.Plotly.downloadImage(element,{format:'png',filename:'dataset-similarity-map',scale:2}); },
    resize,
    dispose() { disposed=true;observer.disconnect();cancelAnimationFrame(frame);window.Plotly.purge(element); },
  };
}

