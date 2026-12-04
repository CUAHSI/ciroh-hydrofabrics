import {
  state, log, setProgress,
  PARQUET_URLS,
} from './config.js';
import { useNetwork } from './composables/useNetwork.js';
import { useParquet } from './composables/useParquet.js';
import { clearPresignedUrlCache } from './auth.js';

const { getUpstreamIdsFromNexus } = useNetwork();
const { initHyparquet, readParquetAll } = useParquet();

// ── NAD83 Conus Albers (EPSG:5070) -> WGS84 ───────────────
const _ALB = (() => {
  const D=Math.PI/180, a=6378137.0, f=1/298.257222101;
  const e2=2*f-f*f, e=Math.sqrt(e2);
  const phi0=23*D, lam0=-96*D, phi1=29.5*D, phi2=45.5*D;
  const m=phi=>{const s=Math.sin(phi);return Math.cos(phi)/Math.sqrt(1-e2*s*s);};
  const q=phi=>{const s=Math.sin(phi);return (1-e2)*(s/(1-e2*s*s)-1/(2*e)*Math.log((1-e*s)/(1+e*s)));};
  const m1=m(phi1),m2=m(phi2),q0=q(phi0),q1=q(phi1),q2=q(phi2);
  const n=(m1*m1-m2*m2)/(q2-q1),C=m1*m1+n*q1,rho0=a*Math.sqrt(C-n*q0)/n;
  return (x,y)=>{
    const rho=Math.sqrt(x*x+(rho0-y)*(rho0-y)),theta=Math.atan2(x,rho0-y);
    const qv=(C-(rho*n/a)**2)/n;
    let phi=Math.asin(qv/2);
    for(let i=0;i<10;i++){const sp=Math.sin(phi),cp=Math.cos(phi),f2=1-e2*sp*sp;phi+=f2*f2/(2*cp)*(qv/(1-e2)-sp/f2+1/(2*e)*Math.log((1-e*sp)/(1+e*sp)));}
    return [lam0/D+theta/n/D,phi/D];
  };
})();

function _ensureBytes(v) {
  if (v instanceof Uint8Array) return v;
  if (v instanceof ArrayBuffer) return new Uint8Array(v);
  if (v?.buffer instanceof ArrayBuffer) return new Uint8Array(v.buffer,v.byteOffset,v.byteLength);
  if (typeof v==='string'){const b=new Uint8Array(v.length);for(let i=0;i<v.length;i++)b[i]=v.charCodeAt(i)&0xff;return b;}
  return null;
}

function _stripGpHeader(bytes) {
  if (bytes[0]===0x47&&bytes[1]===0x50) return bytes.subarray(8+[0,32,48,48,64][(bytes[3]&0x0E)>>1]);
  return bytes;
}

function _readRing(dv,off,n,le) {
  const coords=[];
  for(let i=0;i<n;i++,off+=16) coords.push(_ALB(dv.getFloat64(off,le),dv.getFloat64(off+8,le)));
  return {coords,end:off};
}

function geomCol(rows) {
  if (!rows?.length) return null;
  return Object.keys(rows[0]).find(k=>k==='geom'||k==='geometry')??null;
}

function wkbToGeojsonGeom(rawV) {
  let bytes=_ensureBytes(rawV);
  if (!bytes||bytes.length<5) return null;
  try {
    bytes=_stripGpHeader(bytes);
    const le=bytes[0]===1,dv=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
    const gt=dv.getUint32(1,le)&0xffff;
    if(gt===1) return {type:'Point',coordinates:_ALB(dv.getFloat64(5,le),dv.getFloat64(13,le))};
    if(gt===2){const n=dv.getUint32(5,le);return {type:'LineString',coordinates:_readRing(dv,9,n,le).coords};}
    if(gt===3){const nr=dv.getUint32(5,le);const rings=[];let off=9;for(let r=0;r<nr;r++){const n=dv.getUint32(off,le);off+=4;const res=_readRing(dv,off,n,le);off=res.end;rings.push(res.coords);}return {type:'Polygon',coordinates:rings};}
    if(gt===5){const ng=dv.getUint32(5,le);let off=9;const lines=[];for(let g=0;g<ng;g++){off+=5;const n=dv.getUint32(off,le);off+=4;const res=_readRing(dv,off,n,le);off=res.end;lines.push(res.coords);}return {type:'MultiLineString',coordinates:lines};}
    if(gt===6){const ng=dv.getUint32(5,le);let off=9;const polys=[];for(let g=0;g<ng;g++){off+=5;const nr=dv.getUint32(off,le);off+=4;const rings=[];for(let r=0;r<nr;r++){const n=dv.getUint32(off,le);off+=4;const res=_readRing(dv,off,n,le);off=res.end;rings.push(res.coords);}polys.push(rings);}return {type:'MultiPolygon',coordinates:polys};}
    return null;
  } catch(e){return null;}
}

function rowsToGeojson(rows,col) {
  const features=[];let bbox=null;
  for(const row of rows){
    const rawGeom=row[col];if(!rawGeom)continue;
    const geom=wkbToGeojsonGeom(rawGeom);if(!geom)continue;
    const props={};
    for(const [k,v] of Object.entries(row)){if(k!==col)props[k]=(v instanceof Uint8Array)?null:v;}
    features.push({type:'Feature',geometry:geom,properties:props});
    const sample=geom.type==='Point'?[geom.coordinates]:geom.type==='LineString'?geom.coordinates:geom.type==='MultiLineString'?geom.coordinates[0]:geom.type==='Polygon'?geom.coordinates[0]:geom.type==='MultiPolygon'?geom.coordinates[0][0]:[];
    for(const [lon,lat] of sample){
      if(!isFinite(lon)||!isFinite(lat))continue;
      if(!bbox)bbox=[lon,lat,lon,lat];
      else{if(lon<bbox[0])bbox[0]=lon;if(lat<bbox[1])bbox[1]=lat;if(lon>bbox[2])bbox[2]=lon;if(lat>bbox[3])bbox[3]=lat;}
    }
  }
  return {type:'FeatureCollection',features,bbox};
}

function inferVpuid(rows) {
  if (!rows?.length) return null;
  const keys=Object.keys(rows[0]);
  const col=keys.find(k=>k==='vpuid')??keys[5];
  if (!col) return null;
  const val=rows[0][col];
  return val!=null?String(val):null;
}

// ── Layer management ──────────────────────────────────────
const VIEWER_LAYERS  = ['res-divides-fill', 'res-divides-line', 'res-flowpaths-line', 'res-nexus-circle'];
const VIEWER_SOURCES = ['res-divides-src', 'res-flowpaths-src', 'res-nexus-src'];

function teardownViewer() {
  const { map } = state;
  if (!map) return;
  for (const id of VIEWER_LAYERS)  { if (map.getLayer(id))  map.removeLayer(id); }
  for (const id of VIEWER_SOURCES) { if (map.getSource(id)) map.removeSource(id); }
  const right = state.mapRight;
  if (right?.getLayer('ref-nexus-circle')) right.removeLayer('ref-nexus-circle');
  if (right?.getSource('ref-nexus-src'))   right.removeSource('ref-nexus-src');
  researcherNexusGeojson = null;
  state.fileHandleCache = {};
  state.researcherBbox = null;
  clearPresignedUrlCache();
}

function addGeojsonLayers(divGeoJSON, fpGeoJSON) {
  const { map } = state;

  map.addSource('res-divides-src', { type: 'geojson', data: divGeoJSON, generateId: true });
  map.addLayer({
    id: 'res-divides-fill', type: 'fill', source: 'res-divides-src',
    layout: { visibility: 'visible' },
    paint: {
      'fill-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#c4b5fd', '#a78bfa'],
      'fill-opacity': ['case', ['boolean', ['feature-state', 'hover'], false], 0.35, 0.15],
    },
  });
  map.addLayer({
    id: 'res-divides-line', type: 'line', source: 'res-divides-src',
    layout: { visibility: 'visible' },
    paint: {
      'line-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#c4b5fd', '#a78bfa'],
      'line-width': ['case', ['boolean', ['feature-state', 'hover'], false], 2, 0.8],
      'line-opacity': 0.9,
    },
  });

  map.addSource('res-flowpaths-src', { type: 'geojson', data: fpGeoJSON, generateId: true });
  map.addLayer({
    id: 'res-flowpaths-line', type: 'line', source: 'res-flowpaths-src',
    layout: { visibility: 'visible' },
    paint: {
      'line-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#7dd3fc', '#38bdf8'],
      'line-width': ['case', ['boolean', ['feature-state', 'hover'], false], 3, 1.2],
      'line-opacity': 0.9,
    },
  });

   // ── Click handlers for tooltip ────────────────────────
  map.on('click', 'res-divides-fill', (e) => {
    const f = e.features[0];
    showTooltip(e.lngLat, buildDivideTooltip(f.properties), map);
  });
  map.on('click', 'res-flowpaths-line', (e) => {
    const f = e.features[0];
    showTooltip(e.lngLat, buildFlowpathTooltip(f.properties), map);
  });

  // ── Divide hover feedback ──────────────────────────────
  let hoveredDivideId = null;
  map.on('mousemove', 'res-divides-fill', (e) => {
    map.getCanvas().style.cursor = 'pointer';
    const id = e.features[0]?.id;
    if (id === undefined || id === hoveredDivideId) return;
    if (hoveredDivideId !== null) {
      map.setFeatureState({ source: 'res-divides-src', id: hoveredDivideId }, { hover: false });
    }
    hoveredDivideId = id;
    map.setFeatureState({ source: 'res-divides-src', id: hoveredDivideId }, { hover: true });
  });
  map.on('mouseleave', 'res-divides-fill', () => {
    map.getCanvas().style.cursor = '';
    if (hoveredDivideId !== null) {
      map.setFeatureState({ source: 'res-divides-src', id: hoveredDivideId }, { hover: false });
    }
    hoveredDivideId = null;
  });

  // ── Flowpath hover feedback ────────────────────────────
  let hoveredFlowpathId = null;
  map.on('mousemove', 'res-flowpaths-line', (e) => {
    map.getCanvas().style.cursor = 'pointer';
    const id = e.features[0]?.id;
    if (id === undefined || id === hoveredFlowpathId) return;
    if (hoveredFlowpathId !== null) {
      map.setFeatureState({ source: 'res-flowpaths-src', id: hoveredFlowpathId }, { hover: false });
    }
    hoveredFlowpathId = id;
    map.setFeatureState({ source: 'res-flowpaths-src', id: hoveredFlowpathId }, { hover: true });
  });
  map.on('mouseleave', 'res-flowpaths-line', () => {
    map.getCanvas().style.cursor = '';
    if (hoveredFlowpathId !== null) {
      map.setFeatureState({ source: 'res-flowpaths-src', id: hoveredFlowpathId }, { hover: false });
    }
    hoveredFlowpathId = null;
  });
}

// ── Nexus selection (drives the Subset & Download button) ─────
function selectNexus(nexusId) {
  const btn = document.getElementById('btn-subset');
  const numeric = parseInt(String(nexusId).split('-')[1], 10);
  if (!nexusId || Number.isNaN(numeric)) return;

  if (!state.adjacency || !state.downstream) {
    log('Network graph still loading, try again in a moment.', 'error');
    return;
  }

  state.outletCatId = nexusId;
  state.upstreamNumericIds = getUpstreamIdsFromNexus(numeric);
  if (btn) btn.disabled = false;
}

//Tooltip content builders
export function buildDivideTooltip(props) {
  return {
    title: props.divide_id || 'Unknown Catchment',
    rows: [
      ['Area', `${Number(props.areasqkm).toFixed(4)} km²`],
      ['Total Drainage Area', `${Number(props.tot_drainage_areasqkm).toFixed(4)} km²`],
      ['Length', `${Number(props.lengthkm).toFixed(3)} km`],
      ['Type', props.type],
      ['Has Flowline', (props.has_flowline === true || props.has_flowline === 'true') ? 'Yes' : 'No'],
      ['VPU', props.vpuid],
    ],
  };
}

export function buildFlowpathTooltip(props) {
  return {
    title: props.id || 'Unknown Flowpath',
    rows: [
      ['Divide ID', props.divide_id],
      ['Length', `${Number(props.lengthkm).toFixed(3)} km`],
      ['Area', `${Number(props.areasqkm).toFixed(3)} km²`],
      ['Total Drainage Area', `${Number(props.tot_drainage_areasqkm).toFixed(4)} km²`],
      ['Hydro Sequence', props.hydroseq],
      ['Mainstem', props.mainstem],
      ['Has Divide', (props.has_divide === true || props.has_divide === 'true') ? 'Yes' : 'No'],
      ['VPU', props.vpuid],
    ],
  };
}

function buildNexusTooltip(props) {
  return {
    title: props.id || 'Unknown Nexus',
    rows: [
      ['Type', props.type],
      ['To', props.toid],
    ],
  };
}

//Tooltip Popup
let _activePopup = null;
export function showTooltip(lngLat, { title, rows }, map) {
  if (_activePopup) _activePopup.remove();

  const html = `
    <div class="hf-tooltip">
      <div class="hf-tooltip-title">${title}</div>
      ${rows.map(([k, v]) => `
        <div class="hf-tooltip-row">
          <span class="hf-tooltip-key">${k}</span>
          <span class="hf-tooltip-val">${v}</span>
        </div>
      `).join('')}
    </div>
  `;

  _activePopup = new maplibregl.Popup({ closeButton: true, closeOnClick: true, maxWidth: '260px' })
    .setLngLat(lngLat)
    .setHTML(html)
    .addTo(map);
}

// Researcher nexus points, parsed once and shared by both panes.
let researcherNexusGeojson = null;

async function loadResearcherNexus() {
  if (researcherNexusGeojson) return researcherNexusGeojson;
  await initHyparquet();
  const rows = await readParquetAll(PARQUET_URLS['nexus']);
  const col = geomCol(rows);
  if (!col || rows.length === 0) return null;
  researcherNexusGeojson = rowsToGeojson(rows, col);
  return researcherNexusGeojson;
}

// Add the researcher nexus layer to a pane's map (left: 'res', right: 'ref').
// Nexus points drive subset selection, which only the left pane supports.
export async function ensureNexusLayer(map = state.map, prefix = 'res') {
  const srcId = `${prefix}-nexus-src`;
  const layerId = `${prefix}-nexus-circle`;
  if (!map || map.getSource(srcId)) return;
  log('Loading nexus...', 'info');
  try {
    const gj = await loadResearcherNexus();
    if (gj && !map.getSource(srcId)) {
      map.addSource(srcId, { type: 'geojson', data: gj, generateId: true });
      map.addLayer({
        id: layerId, type: 'circle', source: srcId,
        layout: { visibility: 'visible' },
        paint: {
          'circle-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#fbbf24', '#f59e0b'],
          'circle-radius': ['case', ['boolean', ['feature-state', 'hover'], false], 5, 3],
          'circle-opacity': 0.85,
        },
      });

      map.on('click', layerId, (e) => {
        const f = e.features[0];
        showTooltip(e.lngLat, buildNexusTooltip(f.properties), map);
        if (map === state.map) selectNexus(f.properties.id);
      });

      let hoveredNexusId = null;
      map.on('mousemove', layerId, (e) => {
        map.getCanvas().style.cursor = 'pointer';
        const id = e.features[0]?.id;
        if (id === undefined || id === hoveredNexusId) return;
        if (hoveredNexusId !== null) map.setFeatureState({ source: srcId, id: hoveredNexusId }, { hover: false });
        hoveredNexusId = id;
        map.setFeatureState({ source: srcId, id: hoveredNexusId }, { hover: true });
      });
      map.on('mouseleave', layerId, () => {
        map.getCanvas().style.cursor = '';
        if (hoveredNexusId !== null) map.setFeatureState({ source: srcId, id: hoveredNexusId }, { hover: false });
        hoveredNexusId = null;
      });

    }
  } catch (e) { log(`nexus error: ${e.message}`, 'error'); }
}

// ── Main boot ─────────────────────────────────────────────
export function useViewer() {
  async function bootViewer() {
    teardownViewer();
    await initHyparquet();

    log('Loading divides...', 'info');
    log(`  url: ${PARQUET_URLS['divides']}`, 'info');
    setProgress(20);
    const divRows = await readParquetAll(PARQUET_URLS['divides']);
    const divCol = geomCol(divRows);
    if (!divCol) throw new Error('No geometry column found in divides parquet');
    const divGeoJSON = rowsToGeojson(divRows, divCol);

    log('Loading flowpaths...', 'info');
    setProgress(50);
    let fpRows = [], fpGeoJSON = { type: 'FeatureCollection', features: [] };
    try {
      fpRows = await readParquetAll(PARQUET_URLS['flowpaths']);
      const fpCol = geomCol(fpRows);
      if (fpCol) fpGeoJSON = rowsToGeojson(fpRows, fpCol);
    } catch (e) { log(`  flowpaths unavailable: ${e.message}`, 'info'); }

    log('Rendering layers...', 'info');
    setProgress(80);
    addGeojsonLayers(divGeoJSON, fpGeoJSON);
    await ensureNexusLayer();
    setProgress(90);

    if (divGeoJSON.bbox) {
      state.researcherBbox = divGeoJSON.bbox;
    }

    const vpuid = inferVpuid(divRows);
    state.inferredVpuid = vpuid;
    log(`  vpuid: ${vpuid}, catchments: ${divRows.length}`, 'success');

    return {
      vpuid,
      catchments: divRows.length,
      flowpaths: fpRows.length || null,
      renderMode: 'GeoJSON',
      bbox: divGeoJSON.bbox ?? null,
    };
  }

  function setLayerVisibility(layerIds, visible) {
    const v = visible ? 'visible' : 'none';
    for (const id of layerIds) {
      if (state.map?.getLayer(id)) state.map.setLayoutProperty(id, 'visibility', v);
    }
  }

  return { bootViewer, setLayerVisibility };
}