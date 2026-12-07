import {
  S3_MAP, REF_DIVIDES_PMTILES_URL, RES_DIVIDES_PMTILES_URL, RES_FLOWPATHS_PMTILES_URL,
  COMMUNITY_HF_MERGED,
  MERGED_PMTILES_URL, VPU_PMTILES_URL,
  log, state,
} from '../config.js';
import { ensurePmtilesProtocol } from '../auth.js';
import { showTooltip, buildDivideTooltip, buildFlowpathTooltip, addHoverHighlight } from '../useViewer.js';
import { useDarkStyle } from '../updateMapFilters/dark-style.js';
import { useLightStyle } from '../updateMapFilters/light-style.js';


function getMapDataset(key) {
  if (key === 'researcher') {
    return {
      label: 'Researcher Data',
      divides:   { url: RES_DIVIDES_PMTILES_URL,  sourceLayer: 'divides' },
      flowpaths: { url: RES_FLOWPATHS_PMTILES_URL, sourceLayer: 'flowpaths' },
    };
  }
  if (key === 'community') {
    return {
      label: 'Community HF',
      // merged pmtiles holds flowpath and divide layers with attributes needed for tooltips
      divides:   { url: COMMUNITY_HF_MERGED, sourceLayer: 'conus_divides' },
      flowpaths: { url: COMMUNITY_HF_MERGED, sourceLayer: 'conus_flowpaths' },
    };
  }
  return null;
}

function swapMapDataset(map, prefix, dataset) {
  const ids = {
    divFill: `${prefix}-divides-fill`,
    divLine: `${prefix}-divides-line`,
    fpLine:  `${prefix}-flowpaths-line`,
    divSrc:  `${prefix}-divides-src`,
    fpSrc:   `${prefix}-flowpaths-src`,
  };
  const divVisible = map.getLayer(ids.divFill)
          ? map.getLayoutProperty(ids.divFill, 'visibility') !== 'none' : true;
  const fpVisible = map.getLayer(ids.fpLine)
          ? map.getLayoutProperty(ids.fpLine, 'visibility') !== 'none' : true;

  for (const id of [ids.divFill, ids.divLine, ids.fpLine]) {
    if (map.getLayer(id)) map.removeLayer(id);
  }
  if (map.getSource(ids.divSrc)) map.removeSource(ids.divSrc);
  if (map.getSource(ids.fpSrc))  map.removeSource(ids.fpSrc);

  // promoteId gives each feature an id so hover feature-state works.
  map.addSource(ids.divSrc, {
    type: 'vector', url: `pmtiles://${dataset.divides.url}`,
    promoteId: { [dataset.divides.sourceLayer]: 'divide_id' },
  });
  map.addSource(ids.fpSrc, {
    type: 'vector', url: `pmtiles://${dataset.flowpaths.url}`,
    promoteId: { [dataset.flowpaths.sourceLayer]: 'id' },
  });

  map.addLayer({
    id: ids.divFill, type: 'fill',
    source: ids.divSrc, 'source-layer': dataset.divides.sourceLayer,
    layout: { visibility: divVisible ? 'visible' : 'none' },
    paint: {
      'fill-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#c4b5fd', '#a78bfa'],
      'fill-opacity': ['case', ['boolean', ['feature-state', 'hover'], false], 0.35, 0.15],
    },
  });
  map.addLayer({
    id: ids.divLine, type: 'line',
    source: ids.divSrc, 'source-layer': dataset.divides.sourceLayer,
    layout: { visibility: divVisible ? 'visible' : 'none' },
    paint: {
      'line-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#c4b5fd', '#a78bfa'],
      'line-width': ['case', ['boolean', ['feature-state', 'hover'], false], 2, 0.8],
      'line-opacity': 0.9,
    },
  });
  map.addLayer({
    id: ids.fpLine, type: 'line',
    source: ids.fpSrc, 'source-layer': dataset.flowpaths.sourceLayer,
    layout: { visibility: fpVisible ? 'visible' : 'none' },
    paint: {
      'line-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#7dd3fc', '#38bdf8'],
      'line-width': ['case', ['boolean', ['feature-state', 'hover'], false], 3, 1.2],
      'line-opacity': 0.9,
    },
  });
}

export function useMap() {
    function initMap() {
      ensurePmtilesProtocol();

        const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;

        state.map = new maplibregl.Map({
        container: 'map',
        style: prefersDark ? useDarkStyle() : useLightStyle(),
        center: [-96, 40],
        zoom: 4,
        });
        state.map.addControl(new maplibregl.NavigationControl(), 'bottom-right');
        addHoverHighlight(state.map, 'res-divides-fill');
        addHoverHighlight(state.map, 'res-flowpaths-line');
      }

  function initMapRight() {
    ensurePmtilesProtocol();

    const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;

    state.mapRight = new maplibregl.Map({
      container: 'map-right',
      style: prefersDark ? useDarkStyle() : useLightStyle(),
      center: state.map.getCenter(),
      zoom: state.map.getZoom(),
      bearing: state.map.getBearing(),
      pitch:   state.map.getPitch(),
    });
    state.mapRight.addControl(new maplibregl.NavigationControl(), 'bottom-right');
    addHoverHighlight(state.mapRight, 'ref-divides-fill');
    addHoverHighlight(state.mapRight, 'ref-flowpaths-line');

    state.mapRight.on('styledata', () => {
      if (state.mapRight.getSource('ref-divides-src')) return;

      state.mapRight.addSource('ref-divides-src', {
        type: 'vector', url: `pmtiles://${COMMUNITY_HF_MERGED}`,
        promoteId: { conus_divides: 'divide_id' },
      });
      state.mapRight.addLayer({
        id: 'ref-divides-fill', type: 'fill',
        source: 'ref-divides-src', 'source-layer': 'conus_divides',
        layout: { visibility: 'visible' },
        paint: {
          'fill-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#c4b5fd', '#a78bfa'],
          'fill-opacity': ['case', ['boolean', ['feature-state', 'hover'], false], 0.35, 0.15],
        },
      });
      state.mapRight.addLayer({
        id: 'ref-divides-line', type: 'line',
        source: 'ref-divides-src', 'source-layer': 'conus_divides',
        layout: { visibility: 'visible' },
        paint: {
          'line-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#c4b5fd', '#a78bfa'],
          'line-width': ['case', ['boolean', ['feature-state', 'hover'], false], 2, 0.8],
          'line-opacity': 0.9,
        },
      });

      state.mapRight.addSource('ref-flowpaths-src', {
        type: 'vector', url: `pmtiles://${COMMUNITY_HF_MERGED}`,
        promoteId: { conus_flowpaths: 'id' },
      });
      state.mapRight.addLayer({
        id: 'ref-flowpaths-line', type: 'line',
        source: 'ref-flowpaths-src', 'source-layer': 'conus_flowpaths',
        layout: { visibility: 'visible' },
        paint: {
          'line-color': ['case', ['boolean', ['feature-state', 'hover'], false], '#7dd3fc', '#38bdf8'],
          'line-width': ['case', ['boolean', ['feature-state', 'hover'], false], 3, 1.2],
          'line-opacity': 0.9,
        },
      });

      // Community HF tooltips
      state.mapRight.on('click', 'ref-divides-fill', (e) => {
        showTooltip(e.lngLat, buildDivideTooltip(e.features[0].properties), state.mapRight);
      });
      state.mapRight.on('click', 'ref-flowpaths-line', (e) => {
        showTooltip(e.lngLat, buildFlowpathTooltip(e.features[0].properties), state.mapRight);
      });
    });

    function onMove(src, tgt) {
      if (state.syncing) return;
      state.syncing = true;
      tgt.jumpTo({
        center: src.getCenter(), zoom: src.getZoom(),
        bearing: src.getBearing(), pitch: src.getPitch(),
      });
      state.syncing = false;
    }
    state.map.on('move',      () => { if (state.splitActive && state.mapRight) onMove(state.map, state.mapRight); });
    state.mapRight.on('move', () => { if (state.splitActive) onMove(state.mapRight, state.map); });
  }

  function toggleSplitView(active) {
    state.splitActive = active;
    document.body.classList.toggle('split-view', active);
    if (active) {
      if (!state.mapRight) {
        setTimeout(() => {
          initMapRight();
          state.map.resize();
        }, 0);
      } else {
        setTimeout(() => {
          state.map.resize();
          state.mapRight.resize();
          state.mapRight.jumpTo({
            center: state.map.getCenter(), zoom: state.map.getZoom(),
            bearing: state.map.getBearing(), pitch: state.map.getPitch(),
          });
        }, 0);
      }
    } else {
      setTimeout(() => state.map.resize(), 0);
    }
  }

  function fitToBbox(bbox, targetMap) {
    if (!bbox) return;
    (targetMap || state.map).fitBounds(
      [[bbox[0], bbox[1]], [bbox[2], bbox[3]]],
      { padding: 60, maxZoom: 12, duration: 1200 }
    );
  }

  function refreshStyleSources() {
    const maps = [state.map, state.mapRight].filter(Boolean);
    for (const m of maps) {
      const hf = m.getSource('hydrofabric');
      if (hf?.setUrl) hf.setUrl(`pmtiles://${MERGED_PMTILES_URL}`);
      const vpu = m.getSource('conus_vpu');
      if (vpu?.setUrl) vpu.setUrl(`pmtiles://${VPU_PMTILES_URL}`);
    }
  }

  function setMapDataset(map, prefix, key) {
    const dataset = getMapDataset(key);
    if (!dataset || !map) return false;
    swapMapDataset(map, prefix, dataset);
    return true;
  }

  return { initMap, toggleSplitView, fitToBbox, refreshStyleSources, setMapDataset };
}