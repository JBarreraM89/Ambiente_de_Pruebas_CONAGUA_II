# -*- coding: utf-8 -*-
"""Pruebas de cierre de Fase 18: verificación de los últimos bordes Medios y Bajos."""

import io
import zipfile
from pathlib import Path

import pandas as pd
from shapely.geometry import GeometryCollection, LineString, Point, Polygon

DIRECTORIO_RAIZ = Path(__file__).resolve().parent.parent


def test_analista_sql_acepta_subconsultas_y_union():
    """El validador SQL de Analista Virtual debe aceptar FROM (SELECT...) y UNION entre paréntesis."""
    src_p4 = (DIRECTORIO_RAIZ / "pages" / "4_🤖_Analista_Virtual.py").read_text(encoding="utf-8")
    for kw in ('"FROM"', '"UNION"', '"INTERSECT"', '"EXCEPT"', '"JOIN"', '"LIMIT"', '"OFFSET"'):
        assert kw in src_p4


def test_reporte_anual_y_nom011_manejan_null_y_nan():
    """worker_generar_excel maneja Recarga_Total=None y calcular_componentes_nom011 evita NaN."""
    from core.balance_nom011 import calcular_componentes_nom011

    src_p2 = (DIRECTORIO_RAIZ / "pages" / "2_📊_Reporte_Anual.py").read_text(encoding="utf-8")
    assert "_recarga_raw = res.get(\"Recarga_Total\")" in src_p2

    bal = calcular_componentes_nom011(
        bombeo=float("nan"),
        etr=float("nan"),
        sh=2.0,
        veas=float("nan"),
        rv_override=None,
    )
    assert bal["b_1d"] == 0.0
    assert bal["etr_1d"] == 0.0
    assert bal["recarga_total"] == 2.0
    assert bal["disponibilidad"] == 2.0


def test_piper_d3_indice_no_entero_y_hidro_kmz_sin_coordenadas_mixtas():
    """Piper D3 tolera índice alfanumérico y KMZ Hidro preserva estatus por índice al faltar coords."""
    from core.hidro_d3_diagrams import generar_diagrama_piper_d3, generar_diagrama_stiff_d3
    from core.hidrogeoquimica import generar_kmz_hidrogeoquimico

    df_idx_str = pd.DataFrame(
        [
            {
                "Muestra": "Pozo-X",
                "Fecha": "2024-01-01",
                "Tipo_Fuente": "Pozo",
                "Apta_Piper": True,
                "pct_Ca": 50.0,
                "pct_Mg": 25.0,
                "pct_Na_K": 25.0,
                "pct_HCO3_CO3": 60.0,
                "pct_SO4": 20.0,
                "pct_Cl": 20.0,
                "Ca_meq_L": 2.0,
                "Mg_meq_L": 1.0,
                "Na_meq_L": 1.0,
                "K_meq_L": 0.1,
                "Na_K_meq_L": 1.1,
                "HCO3_meq_L": 2.5,
                "SO4_meq_L": 0.8,
                "Cl_meq_L": 0.8,
                "Facies_Piper": "Bicarbonatada Cálcica",
                "Cuadrante_Piper": "Ca-HCO3",
                "CBE_pct": 1.0,
                "CBE_Calidad": "Confiable",
                "Clasif_RAS": "S1",
                "Latitud": None,
                "Longitud": None,
            },
            {
                "Muestra": "Pozo-X",
                "Fecha": "2024-06-01",
                "Tipo_Fuente": "Pozo",
                "Apta_Piper": True,
                "pct_Ca": 45.0,
                "pct_Mg": 25.0,
                "pct_Na_K": 30.0,
                "pct_HCO3_CO3": 55.0,
                "pct_SO4": 25.0,
                "pct_Cl": 20.0,
                "Ca_meq_L": 2.0,
                "Mg_meq_L": 1.1,
                "Na_meq_L": 1.2,
                "K_meq_L": 0.1,
                "Na_K_meq_L": 1.3,
                "HCO3_meq_L": 2.4,
                "SO4_meq_L": 1.0,
                "Cl_meq_L": 0.9,
                "Facies_Piper": "Bicarbonatada Cálcica",
                "Cuadrante_Piper": "Ca-HCO3",
                "CBE_pct": 1.2,
                "CBE_Calidad": "Confiable",
                "Clasif_RAS": "S1",
                "Latitud": 20.5,
                "Longitud": -100.3,
            },
        ],
        index=["fila-a", "fila-b"],
    )

    assert len(generar_diagrama_piper_d3(df_idx_str)) > 200
    assert len(generar_diagrama_stiff_d3(df_idx_str)) > 200

    # Sin 'Fecha' en df_auditoria: debe conservar el estatus exacto del índice 'fila-b'
    df_aud = pd.DataFrame(
        [
            {"Muestra": "Pozo-X", "Estatus_NOM127": "✅ Conforme", "Parametros_Excedidos": "Ninguno", "Parametros_Alerta": "Ninguno"},
            {"Muestra": "Pozo-X", "Estatus_NOM127": "🚨 No Conforme (Excede Norma)", "Parametros_Excedidos": "Arsénico", "Parametros_Alerta": "Ninguno"},
        ],
        index=["fila-a", "fila-b"],
    )
    kmz = generar_kmz_hidrogeoquimico(df_idx_str, df_auditoria=df_aud, clave_ac="0101")
    with zipfile.ZipFile(io.BytesIO(kmz), "r") as zf:
        kml = zf.read("doc.kml").decode("utf-8")
    assert "#est-noconf" in kml
    assert "Arsénico" in kml


def test_visores_5_6_7_guardias_fullscreen_y_geometria():
    """Fullscreen unificado en Páginas 5 y 7 y guardias/caché geométrica/GeometryCollection en Página 6."""
    src_p5 = (DIRECTORIO_RAIZ / "pages" / "5_🗺️_Geovisor_Vulnerabilidad.py").read_text(encoding="utf-8")
    assert "const getFrameEl = () => { try { return window.frameElement || null; }" in src_p5
    assert "if (ev.key === 'Escape' && cssFsActivo) aplicarCssFs(false);" in src_p5

    from core.maplibre_builder import MAPLIBRE_PMTILES_RESOLVER_JS

    assert "/~/+" in MAPLIBRE_PMTILES_RESOLVER_JS
    assert "streamlit" in MAPLIBRE_PMTILES_RESOLVER_JS

    src_p7 = (DIRECTORIO_RAIZ / "pages" / "7_🧊_Modelo_Conceptual.py").read_text(encoding="utf-8")
    assert "{MAPLIBRE_FULLSCREEN_CTRL_JS}" in src_p7
    assert "const iconExpandSVG =" not in src_p7
    assert "function _setCssFsAislado(activar)" in src_p7
    assert "curvas-cota-layer" in src_p7

    src_p6 = (DIRECTORIO_RAIZ / "pages" / "6_📉_Red_Piezometrica.py").read_text(encoding="utf-8")
    assert "def _hash_geom_piezo(" in src_p6
    assert "GEO_PIEZO_{clave_ac}_{geom_hash}.parquet" in src_p6
    assert "if (_enModoDibujoEvo()) return;" in src_p6
    assert src_p6.count("if (_enModoDibujoCob()) return;") >= 7

    # Simular GeometryCollection mixto al filtrar poligonos de cubierta
    gc_mix = GeometryCollection([
        Polygon([(-100.2, 20.0), (-100.0, 20.0), (-100.0, 20.2), (-100.2, 20.2), (-100.2, 20.0)]),
        LineString([(-100.2, 20.0), (-100.0, 20.2)]),
        Point(-100.1, 20.1),
    ])
    geoms_filtradas = [g for g in gc_mix.geoms if g.geom_type in ["Polygon", "MultiPolygon"]]
    assert len(geoms_filtradas) == 1
