# -*- coding: utf-8 -*-
"""Pruebas de regresión de Fase 8: módulos extraídos de Piezometría, MapLibre, Hidrogeoquímica y Word."""

import io
import zipfile

import numpy as np
import pandas as pd
from docx import Document
from shapely.geometry import box

from core import config as core_config
from core import estandarizador_acuiferos as core_est
from core import hidrogeoquimica as core_hidro
from core.maplibre_builder import (
    MAPLIBRE_BASEMAPS_JS,
    MAPLIBRE_BASE_CSS,
    MAPLIBRE_COMMON_UI_CSS,
    MAPLIBRE_FULLSCREEN_JS,
    MAPLIBRE_HEAD_ASSETS,
    MAPLIBRE_JS_ESCAPE,
)
from core.piezo_kmz import (
    empaquetar_shapefile_zip,
    generar_geotiff_bytes,
    generar_kmz_cobertura,
    generar_kmz_dinamica_flujo,
    generar_kmz_evolucion,
    get_repda_uso_color,
    render_imagen_isolineas,
    render_imagen_kriging,
    render_imagen_vectores,
)
from core.piezo_kriging import (
    _mascara_puntos_en_geometria,
    _resolver_variograma_pykrige,
    evaluar_validacion_cruzada_loocv_core,
    resolver_malla_kriging,
)
from core.piezo_word import generar_docx_dictamen_piezometrico


def _df_piezo_sintetico():
    return pd.DataFrame({
        "Pozo": [f"PZ-{i}" for i in range(6)],
        "Latitud": [21.85, 21.92, 21.96, 21.88, 21.94, 21.90],
        "Longitud": [-102.32, -102.28, -102.24, -102.21, -102.35, -102.26],
        "Año": [2024, 2024, 2024, 2024, 2024, 2024],
        "Profundidad_NE": [42.0, 48.0, 51.0, 44.5, 46.0, 49.0],
        "Carga_Hidraulica": [1820.0, 1812.0, 1805.0, 1818.0, 1815.0, 1810.0],
    })


def test_piezo_kriging_malla_constante_y_loocv():
    v_mod, cfg = _resolver_variograma_pykrige("Raíz Cuadrada (square root)")
    assert v_mod == "power" and cfg["exponent"] == 0.5

    df = _df_piezo_sintetico()
    X, Y, Z, gx, gy, bounds, props, lags, semi, s_lags, s_semi = resolver_malla_kriging(
        df, "Carga_Hidraulica", "Esférico (spherical)", bounds_limite=(-102.38, 21.82, -102.18, 21.98), resolucion=20
    )
    assert X is not None and Z.shape == (20, 20)
    assert np.all(np.isfinite(Z))

    poly = box(-102.36, 21.84, -102.20, 21.97)
    mask = _mascara_puntos_en_geometria(poly, X, Y)
    assert mask.shape == Z.shape and bool(mask.any()) and not bool(mask.all())

    # Campo constante no debe fallar ni producir NaN
    df_const = df.copy()
    df_const["Carga_Hidraulica"] = 1800.0
    _, _, Z_c, *_ = resolver_malla_kriging(df_const, "Carga_Hidraulica", "Esférico (spherical)", resolucion=12)
    assert np.allclose(Z_c, 1800.0)

    df_rank, opt, det = evaluar_validacion_cruzada_loocv_core(df, "Carga_Hidraulica")
    assert df_rank is not None and not df_rank.empty
    assert opt in det


def test_piezo_kmz_y_renders_completos():
    df = _df_piezo_sintetico()
    X, Y, Z, gx, gy, bounds, props, *_ = resolver_malla_kriging(
        df, "Carga_Hidraulica", "Esférico (spherical)", bounds_limite=(-102.38, 21.82, -102.18, 21.98), resolucion=16
    )
    poly = box(-102.36, 21.84, -102.20, 21.97)
    mask = _mascara_puntos_en_geometria(poly, X, Y)
    Z_m = np.where(mask, Z, np.nan)

    img_k, vmin, vmax = render_imagen_kriging(X, Y, Z_m, bounds)
    assert len(img_k) > 200 and vmax >= vmin

    img_iso, g_iso, shp_iso = render_imagen_isolineas(X, Y, Z_m, bounds, 2.0, "Carga_Hidraulica", clave_actual="0101")
    img_vec, g_vec, shp_vec = render_imagen_vectores(X, Y, Z, gx, gy, bounds, "Carga_Hidraulica", 6, mask, transmisividad=120.0, clave_actual="0101")
    tif_bytes = generar_geotiff_bytes(Z_m, bounds)
    assert len(img_iso) > 200 and len(tif_bytes) > 200
    assert isinstance(g_vec, (bytes, bytearray))

    kmz_flujo = generar_kmz_dinamica_flujo(
        "0101", "VALLE DE AGUASCALIENTES", 2024, "Carga_Hidraulica",
        bounds, img_k, g_iso, g_vec, df, delim_geom=poly, props_kriging=props
    )
    with zipfile.ZipFile(io.BytesIO(kmz_flujo)) as zf:
        assert "doc.kml" in zf.namelist()
        assert "kriging_overlay.png" in zf.namelist()

    kmz_evo = generar_kmz_evolucion("0101", "VALLE DE AGUASCALIENTES", 2020, 2024, bounds, img_k, g_iso, None, delim_geom=poly)
    kmz_cob = generar_kmz_cobertura("0101", "VALLE DE AGUASCALIENTES", 7.5, None, None, df, None, delim_geom=poly)
    assert len(kmz_evo) > 300 and len(kmz_cob) > 300
    assert get_repda_uso_color("Agrícola") == "#16a34a"

    import geopandas as gpd
    shp_zip = empaquetar_shapefile_zip(gpd.GeoDataFrame({"ID": [1]}, geometry=[poly], crs="EPSG:4326"), "lim")
    assert len(shp_zip) > 200


def test_piezo_word_dictamen_usa_columnas_y_radio_real():
    df = _df_piezo_sintetico()
    doc_bytes = generar_docx_dictamen_piezometrico(
        clave_acuifero="0101",
        nombre_acuifero="VALLE DE AGUASCALIENTES",
        estado_acuifero="AGUASCALIENTES",
        area_km2=3129.2,
        df_piezo=df,
        resumen_cobertura={"area_cubierta_km2": 1800.0, "pct_cubierta": 57.5, "area_ciega_km2": 1329.2, "pct_ciega": 42.5, "radio_km": 7.5},
    )
    assert len(doc_bytes) > 1000
    doc = Document(io.BytesIO(doc_bytes))
    texto_tablas = "\n".join(c.text for t in doc.tables for row in t.rows for c in row.cells)
    assert "46.75 m.b.n.s." in texto_tablas
    assert "1813.33 m.s.n.m." in texto_tablas
    assert "7.5 km" in texto_tablas


def test_hidro_calculos_cbe_nom127_y_limpieza_plotly():
    assert not hasattr(core_hidro, "generar_diagrama_piper")
    assert not hasattr(core_hidro, "generar_diagrama_schoeller")
    assert not hasattr(core_hidro, "generar_diagrama_gibbs")

    df_in = pd.DataFrame({
        "Muestra": ["P-1", "P-2"],
        "Latitud": [21.88, 21.90],
        "Longitud": [-102.29, -102.30],
        "Ca_mg_L": [40.0, 50.0],
        "Mg_mg_L": [12.0, 15.0],
        "Na_mg_L": [30.0, 45.0],
        "K_mg_L": [3.0, 4.0],
        "HCO3_mg_L": [160.0, 190.0],
        "SO4_mg_L": [40.0, 55.0],
        "Cl_mg_L": [25.0, 40.0],
        "NO3_mg_L": [10.0, 52.0],
    })
    proc = core_hidro.procesar_muestras_hidroquimicas(df_in)
    assert {"CBE_pct", "Facies_Piper", "RAS", "Pct_Na_Riego", "CSR"}.issubset(set(proc.columns))
    resumen, df_aud = core_hidro.auditar_norma_127(proc)
    assert resumen["total_muestras"] == 2
    assert resumen["no_conformes"] >= 1


def test_config_y_maplibre_builder_fuente_unica():
    assert core_est.DICCIONARIO_UNIDADES is core_config.DICCIONARIO_UNIDADES
    assert core_est.PATRON_CIENTIFICO is core_config.PATRON_CIENTIFICO
    assert "escHtml" in MAPLIBRE_JS_ESCAPE
    assert "legend-box" in MAPLIBRE_COMMON_UI_CSS
    assert "MAPLIBRE_BASEMAPS" in MAPLIBRE_BASEMAPS_JS
    assert "toggleMapLibreFullscreen" in MAPLIBRE_FULLSCREEN_JS
    assert "maplibre-gl" in MAPLIBRE_HEAD_ASSETS
    assert ".hud-elevation" in MAPLIBRE_BASE_CSS
