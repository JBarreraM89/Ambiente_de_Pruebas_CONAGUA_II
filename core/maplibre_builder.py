# -*- coding: utf-8 -*-
"""
Utilidades compartidas de cabecera, CDN, estilos base y escapado seguro
para componentes embebidos de MapLibre GL JS (pages/5, pages/6, pages/7 y pages/8).
"""

import json
import streamlit as st


def json_seguro(texto: str) -> str:
    """JSON apto para incrustar en <script>: evita rupturas con '</script>', '<!--' o separadores Unicode."""
    return (
        str(texto)
        .replace("</", "<\\/")
        .replace("<!--", "\\u003c!--")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def dumps_seguro(obj, **kwargs) -> str:
    """Serializa a JSON seguro para incrustar directamente dentro de etiquetas <script>."""
    return json_seguro(json.dumps(obj, **kwargs))


def renderizar_html_iframe(html_code: str, height: int = 760) -> None:
    """Renderiza HTML embebido mediante st.iframe (Streamlit >=1.58) sin warnings de components.html."""
    if hasattr(st, "iframe"):
        st.iframe(html_code, height=height)
    else:
        import streamlit.components.v1 as components
        components.html(html_code, height=height)


MAPLIBRE_CORE_CSS = """
    <link href="https://unpkg.com/maplibre-gl@3.6.2/dist/maplibre-gl.css" rel="stylesheet" crossorigin="anonymous" />
"""

MAPLIBRE_CORE_JS = """
    <script src="https://unpkg.com/maplibre-gl@3.6.2/dist/maplibre-gl.js" crossorigin="anonymous"></script>
    <script src="https://unpkg.com/pmtiles@2.11.0/dist/index.js" crossorigin="anonymous"></script>
"""

MAPLIBRE_CORE_ASSETS = MAPLIBRE_CORE_CSS + MAPLIBRE_CORE_JS

MAPLIBRE_HEAD_ASSETS = """
    <link href="https://unpkg.com/maplibre-gl@3.6.2/dist/maplibre-gl.css" rel="stylesheet" crossorigin="anonymous" />
    <script src="https://unpkg.com/maplibre-gl@3.6.2/dist/maplibre-gl.js" crossorigin="anonymous"></script>
    <script src="https://unpkg.com/pmtiles@2.11.0/dist/index.js" crossorigin="anonymous"></script>
    <link rel="stylesheet" href="https://api.mapbox.com/mapbox-gl-js/plugins/mapbox-gl-draw/v1.4.3/mapbox-gl-draw.css" type="text/css" crossorigin="anonymous" />
    <script src="https://api.mapbox.com/mapbox-gl-js/plugins/mapbox-gl-draw/v1.4.3/mapbox-gl-draw.js" crossorigin="anonymous"></script>
    <script src="https://cdn.jsdelivr.net/npm/@turf/turf@6.5.0/turf.min.js" crossorigin="anonymous"></script>
"""

MAPLIBRE_BASE_CSS = """
    .txt-leyenda-editable {
        cursor: text; padding: 1px 4px; border-radius: 3px; outline: none;
        border-bottom: 1px dashed transparent; transition: background-color 0.2s;
    }
    .txt-leyenda-editable:hover {
        background-color: rgba(0,0,0,0.05); border-bottom: 1px dashed #888;
    }
    .txt-leyenda-editable:focus {
        background-color: #ffffff; border-bottom: 1.5px solid #2980b9;
        box-shadow: 0 1px 3px rgba(0,0,0,0.15);
    }
    .hud-elevation {
        position: absolute; top: 12px; right: 55px; z-index: 1000;
        background: rgba(255, 255, 255, 0.94); backdrop-filter: blur(8px);
        color: #1e293b; padding: 7px 14px; border-radius: 8px;
        border: 1.5px solid #691C32; box-shadow: 0 4px 15px rgba(0,0,0,0.15);
        font-size: 11.5px; display: flex; gap: 14px; align-items: center; pointer-events: none;
    }
    .hud-elevation b { color: #691C32; margin-right: 4px; }
"""

MAPLIBRE_COMMON_UI_CSS = """
    .legend-box {
        background: rgba(255, 255, 255, 0.94); backdrop-filter: blur(8px);
        padding: 10px 12px; border-radius: 8px; border: 1px solid #cbd5e1;
        box-shadow: 0 4px 12px rgba(0,0,0,0.12); font-size: 11px; color: #1e293b;
        max-height: 290px; overflow-y: auto; min-width: 195px;
    }
    .btn-fullscreen-ml {
        position: absolute; top: 12px; right: 12px; z-index: 1001;
        width: 34px; height: 34px; border-radius: 6px; border: 1px solid #cbd5e1;
        background: rgba(255, 255, 255, 0.95); color: #1e293b; font-size: 16px;
        cursor: pointer; display: flex; align-items: center; justify-content: center;
        box-shadow: 0 2px 8px rgba(0,0,0,0.15);
    }
    .btn-fullscreen-ml:hover { background: #fdf4f6; color: #691C32; border-color: #9f2241; }
"""

MAPLIBRE_JS_ESCAPE = """
    function escHtml(v) {
        return String(v ?? '').replace(/[&<>"']/g, function(c) {
            return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
        });
    }
    const escH = escHtml;
"""

MAPLIBRE_PMTILES_RESOLVER_JS = """
    function resolvePmtilesUrl(rawUrl) {
        var u = String(rawUrl || '').trim();
        if (!u || /^https?:\\/\\//i.test(u)) return u;
        var baseOrigin = '';
        var parentHref = '';
        try {
            if (window.parent && window.parent.location) {
                if (window.parent.location.origin && window.parent.location.origin !== 'null') {
                    baseOrigin = window.parent.location.origin;
                }
                if (window.parent.location.href && window.parent.location.href !== 'about:srcdoc') {
                    parentHref = window.parent.location.href;
                }
            }
        } catch (e) {}
        if (!baseOrigin && window.location && window.location.origin && window.location.origin !== 'null') {
            baseOrigin = window.location.origin;
        }
        if (!parentHref && document.referrer) {
            parentHref = document.referrer;
        }
        if (!baseOrigin && parentHref) {
            try { baseOrigin = new URL(parentHref).origin; } catch (e) {}
        }
        var prefix = '';
        if (parentHref) {
            try {
                var pPath = new URL(parentHref).pathname || '';
                var mCloud = pPath.match(/^(\\/~\\/\\+)(?:\\/|$)/);
                if (mCloud) prefix = mCloud[1];
            } catch (e) {}
        }
        var cleanPath = u.replace(/^\\.\\//, '/');
        if (!cleanPath.startsWith('/')) cleanPath = '/' + cleanPath;
        if (!prefix && baseOrigin && /^https?:\\/\\/[^/]+\\.streamlit\\.app$/i.test(baseOrigin) && cleanPath.indexOf('/app/static/') === 0) {
            prefix = '/~/+';
        }
        if (prefix && cleanPath.indexOf(prefix + '/') !== 0) {
            cleanPath = prefix + cleanPath;
        }
        return baseOrigin ? (baseOrigin.replace(/\\/$/, '') + cleanPath) : u;
    }
"""

MAPLIBRE_9_BASEMAPS_SOURCES_JS = """{
    'base-light': { 'type': 'raster', 'tiles': ['https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}'], 'tileSize': 256, 'attribution': 'Esri' },
    'base-sat': { 'type': 'raster', 'tiles': ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'], 'tileSize': 256, 'attribution': 'Esri, Maxar' },
    'base-topo': { 'type': 'raster', 'tiles': ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}'], 'tileSize': 256, 'attribution': 'Esri, USGS' },
    'base-osm': { 'type': 'raster', 'tiles': ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'], 'tileSize': 256, 'attribution': '© OpenStreetMap' },
    'base-street': { 'type': 'raster', 'tiles': ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}'], 'tileSize': 256, 'attribution': 'Esri' },
    'base-terrain': { 'type': 'raster', 'tiles': ['https://server.arcgisonline.com/ArcGIS/rest/services/World_Terrain_Base/MapServer/tile/{z}/{y}/{x}'], 'tileSize': 256, 'attribution': 'Esri, USGS' },
    'base-ocean': { 'type': 'raster', 'tiles': ['https://server.arcgisonline.com/ArcGIS/rest/services/Ocean/World_Ocean_Base/MapServer/tile/{z}/{y}/{x}'], 'tileSize': 256, 'attribution': 'Esri, GEBCO' },
    'base-dark': { 'type': 'raster', 'tiles': ['https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}'], 'tileSize': 256, 'attribution': 'Esri' },
    'base-google': { 'type': 'raster', 'tiles': ['https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}'], 'tileSize': 256, 'attribution': 'Google Satellite' }
}"""

MAPLIBRE_9_BASEMAPS_LAYERS_JS = """[
    { 'id': 'base-light-layer', 'type': 'raster', 'source': 'base-light', 'layout': { 'visibility': 'visible' } },
    { 'id': 'base-sat-layer', 'type': 'raster', 'source': 'base-sat', 'layout': { 'visibility': 'none' } },
    { 'id': 'base-topo-layer', 'type': 'raster', 'source': 'base-topo', 'layout': { 'visibility': 'none' } },
    { 'id': 'base-osm-layer', 'type': 'raster', 'source': 'base-osm', 'layout': { 'visibility': 'none' } },
    { 'id': 'base-street-layer', 'type': 'raster', 'source': 'base-street', 'layout': { 'visibility': 'none' } },
    { 'id': 'base-terrain-layer', 'type': 'raster', 'source': 'base-terrain', 'layout': { 'visibility': 'none' } },
    { 'id': 'base-ocean-layer', 'type': 'raster', 'source': 'base-ocean', 'layout': { 'visibility': 'none' } },
    { 'id': 'base-dark-layer', 'type': 'raster', 'source': 'base-dark', 'layout': { 'visibility': 'none' } },
    { 'id': 'base-google-layer', 'type': 'raster', 'source': 'base-google', 'layout': { 'visibility': 'none' }, 'paint': { 'raster-opacity': 0.35, 'raster-saturation': -1.0 } }
]"""

MAPLIBRE_9_BASEMAPS_IDS_JS = """[
    'base-light-layer', 'base-sat-layer', 'base-topo-layer',
    'base-osm-layer', 'base-street-layer', 'base-terrain-layer',
    'base-ocean-layer', 'base-dark-layer', 'base-google-layer'
]"""

MAPLIBRE_BASEMAPS_JS = """
    const MAPLIBRE_BASEMAPS = {
        "OSM": ["https://a.tile.openstreetmap.org/{z}/{x}/{y}.png", "https://b.tile.openstreetmap.org/{z}/{x}/{y}.png"],
        "Satelite": ["https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}"],
        "Hibrido": ["https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}"],
        "Topografico": ["https://a.tile.opentopomap.org/{z}/{x}/{y}.png"],
        "Positron": ["https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}.png"]
    };
"""

MAPLIBRE_FULLSCREEN_JS = """
    function toggleMapLibreFullscreen(containerId) {
        const target = document.getElementById(containerId) || document.documentElement;
        if (!document.fullscreenElement && !document.webkitFullscreenElement) {
            const req = target.requestFullscreen || target.webkitRequestFullscreen;
            if (req) req.call(target);
        } else {
            const exit = document.exitFullscreen || document.webkitExitFullscreen;
            if (exit) exit.call(document);
        }
    }
"""

MAPLIBRE_FULLSCREEN_CTRL_JS = """
    const iconExpandSVG = `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#111111" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M8 3H5a2 2 0 0 0-2 2v3m18 0V5a2 2 0 0 0-2-2h-3m0 18h3a2 2 0 0 0 2-2v-3M3 16v3a2 2 0 0 0 2 2h3"/></svg>`;
    const iconCompressSVG = `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#111111" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M8 3v3a2 2 0 0 1-2 2H3m18 0h-3a2 2 0 0 1-2-2V3m0 18v-3a2 2 0 0 1 2-2h3M3 16h3a2 2 0 0 1 2 2v3"/></svg>`;

    class FullscreenCustomControl {
        onAdd(mapInstance) {
            this._map = mapInstance;
            this._cssFsActive = false;
            this._savedFrameCss = null;
            this._savedBodyCss = null;
            this._container = document.createElement('div');
            this._container.className = 'maplibregl-ctrl maplibregl-ctrl-group';

            const btn = document.createElement('button');
            btn.id = 'btn-fs-visor';
            btn.type = 'button';
            btn.innerHTML = iconExpandSVG;
            btn.title = 'Pantalla Completa';
            btn.style.width = '30px';
            btn.style.height = '30px';
            btn.style.display = 'flex';
            btn.style.alignItems = 'center';
            btn.style.justifyContent = 'center';
            btn.style.background = '#ffffff';
            btn.style.cursor = 'pointer';
            btn.style.border = 'none';

            const getFrameEl = () => { try { return window.frameElement || null; } catch (e) { return null; } };
            const updateBtnUI = (active) => {
                btn.innerHTML = active ? iconCompressSVG : iconExpandSVG;
                btn.title = active ? 'Salir de Pantalla Completa (Esc)' : 'Pantalla Completa';
                setTimeout(() => { mapInstance.resize(); }, 160);
            };
            const setCssFs = (enable) => {
                const frameEl = getFrameEl();
                if (enable) {
                    if (frameEl) {
                        if (this._savedFrameCss === null) this._savedFrameCss = frameEl.style.cssText || '';
                        frameEl.style.cssText = (this._savedFrameCss ? this._savedFrameCss + ';' : '') +
                            'position:fixed !important; inset:0px !important; width:100vw !important; height:100vh !important; max-width:100vw !important; z-index:999999 !important; background:#ffffff !important; border:none !important; border-radius:0 !important;';
                    } else {
                        if (this._savedBodyCss === null) this._savedBodyCss = document.body.style.cssText || '';
                        document.body.style.cssText = (this._savedBodyCss ? this._savedBodyCss + ';' : '') +
                            'position:fixed !important; inset:0px !important; width:100vw !important; height:100vh !important; z-index:999999 !important; border-radius:0 !important;';
                    }
                    this._cssFsActive = true;
                    updateBtnUI(true);
                } else {
                    if (frameEl && this._savedFrameCss !== null) {
                        frameEl.style.cssText = this._savedFrameCss;
                        this._savedFrameCss = null;
                    }
                    if (this._savedBodyCss !== null) {
                        document.body.style.cssText = this._savedBodyCss;
                        this._savedBodyCss = null;
                    }
                    this._cssFsActive = false;
                    updateBtnUI(false);
                }
            };

            btn.onclick = () => {
                const isFull = !!(document.fullscreenElement || document.webkitFullscreenElement || this._cssFsActive);
                if (isFull) {
                    if (this._cssFsActive) setCssFs(false);
                    if (document.fullscreenElement && document.exitFullscreen) {
                        document.exitFullscreen().catch(() => {});
                    } else if (document.webkitFullscreenElement && document.webkitExitFullscreen) {
                        document.webkitExitFullscreen();
                    }
                    return;
                }
                const frameEl = getFrameEl();
                if (frameEl) {
                    try {
                        frameEl.setAttribute('allowfullscreen', 'true');
                        const cur = frameEl.getAttribute('allow') || '';
                        if (!cur.includes('fullscreen')) frameEl.setAttribute('allow', (cur ? cur + '; ' : '') + 'fullscreen');
                    } catch (e) {}
                }
                const target = document.documentElement;
                const req = target.requestFullscreen || target.webkitRequestFullscreen;
                if (req) {
                    try {
                        Promise.resolve(req.call(target))
                            .then(() => updateBtnUI(true))
                            .catch(() => setCssFs(true));
                    } catch (e) {
                        setCssFs(true);
                    }
                } else {
                    setCssFs(true);
                }
            };

            const onNativeFsChange = () => {
                const nativeActive = !!(document.fullscreenElement || document.webkitFullscreenElement);
                if (!nativeActive && !this._cssFsActive) updateBtnUI(false);
                else if (nativeActive) updateBtnUI(true);
            };
            const onEscKey = (ev) => {
                if (ev.key === 'Escape' && this._cssFsActive) setCssFs(false);
            };
            this._onNativeFsChange = onNativeFsChange;
            this._onEscKey = onEscKey;
            document.addEventListener('fullscreenchange', onNativeFsChange);
            document.addEventListener('webkitfullscreenchange', onNativeFsChange);
            window.addEventListener('keydown', onEscKey);

            this._container.appendChild(btn);
            return this._container;
        }
        onRemove() {
            if (this._onNativeFsChange) {
                document.removeEventListener('fullscreenchange', this._onNativeFsChange);
                document.removeEventListener('webkitfullscreenchange', this._onNativeFsChange);
            }
            if (this._onEscKey) window.removeEventListener('keydown', this._onEscKey);
            if (this._container && this._container.parentNode) {
                this._container.parentNode.removeChild(this._container);
            }
            this._map = undefined;
        }
    }
"""
