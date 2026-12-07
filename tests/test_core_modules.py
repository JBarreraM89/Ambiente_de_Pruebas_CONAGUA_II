import os
import time

import pandas as pd
import pyarrow as pa

from core.data_loader import _valores_filtro, limpiar_cache_disco_lru, normalizar_clave
from core.hidro_d3_diagrams import (
    _build_svg_export_js,
    generar_diagrama_gibbs_d3,
    generar_diagrama_piper_d3,
    generar_diagrama_riverside_d3,
    generar_diagrama_schoeller_d3,
    generar_diagrama_stiff_d3,
    generar_diagrama_wilcox_d3,
)
from core.hidrogeoquimica import mapear_dataframe_hidroquimico, procesar_muestras_hidroquimicas
from core.maplibre_builder import MAPLIBRE_BASE_CSS, MAPLIBRE_HEAD_ASSETS, MAPLIBRE_JS_ESCAPE
from core.pmtiles_server import _resolver_ruta_pmtiles
from core.puntos import detectar_columnas_puntos


def test_data_loader_clave_filtro_y_lru(tmp_path):
    assert normalizar_clave("0101") == "0101"
    assert normalizar_clave("101.0") == "0101"
    vals = _valores_filtro(pa.string(), "0101")
    assert {"0101", "101", "0101.0", "101.0"}.issubset(set(vals))
    assert _valores_filtro(pa.int64(), "0101") == [101]

    f_keep = tmp_path / "smart_cache_oficial.json"
    f_keep.write_bytes(b"k" * 100)
    f_old = tmp_path / "old.tif"
    f_old.write_bytes(b"a" * (600 * 1024))
    (tmp_path / "old.ok").write_text("v1", encoding="utf-8")
    os.utime(f_old, (1000.0, 1000.0))
    f_new = tmp_path / "new.tif"
    f_new.write_bytes(b"b" * (600 * 1024))
    os.utime(f_new, (time.time(), time.time()))

    limpiar_cache_disco_lru(tmp_path, max_mb=1.0, preservar_nombres={"smart_cache_oficial.json"})
    assert f_keep.exists()
    assert not f_old.exists() and not (tmp_path / "old.ok").exists()
    assert f_new.exists()


def test_pmtiles_path_traversal_windows_y_posix():
    assert _resolver_ruta_pmtiles("/..%5C..%5Csecrets.toml") is None
    assert _resolver_ruta_pmtiles("/../../app.py") is None
    assert _resolver_ruta_pmtiles("/no_existe_archivo.pmtiles") is None
    assert _resolver_ruta_pmtiles("/vulnerabilidad_nacional.pmtiles") is not None


def test_detectar_columnas_puntos_exacto():
    cols = ["PROYECTO", "MAX_VAL", "LATITUD", "LONGITUD", "PROFUNDIDAD", "NIVEL_ESTATICO", "NOMBRE/SITIO"]
    det = detectar_columnas_puntos(cols)
    assert det["lat"] == "LATITUD"
    assert det["lon"] == "LONGITUD"
    assert det["profundidad"] == "PROFUNDIDAD"
    assert det["nivel_estatico"] == "NIVEL_ESTATICO"
    assert det["nombre"] == "NOMBRE/SITIO"
    assert det["color"] is None


def test_hidro_utm_y_diagramas_d3():
    df_raw = pd.DataFrame(
        {
            "ID": ["P-1", "P-2"],
            "X": [500000.0, 500000.0],
            "Y": [3200000.0, 2300000.0],
            "ZONA_UTM": ["12N", "16N"],
            "pH": [7.4, 7.6],
            "CE": [650.0, 920.0],
            "SDT": [420.0, 610.0],
            "CA": [45.0, 62.0],
            "MG": [14.0, 20.0],
            "NA": [32.0, 55.0],
            "K": [3.5, 4.2],
            "HCO3": [155.0, 210.0],
            "SO4": [42.0, 75.0],
            "CL": [28.0, 60.0],
        }
    )
    mapeado = mapear_dataframe_hidroquimico(df_raw)
    assert -112.0 < float(mapeado.loc[0, "Longitud"]) < -110.0
    assert -88.0 < float(mapeado.loc[1, "Longitud"]) < -86.0
    assert "12" in str(mapeado.loc[0, "_zona_utm_usada"])

    proc = procesar_muestras_hidroquimicas(mapeado)
    assert "CBE_pct" in proc.columns and "Facies_Piper" in proc.columns

    for html_out in [
        generar_diagrama_piper_d3(proc),
        generar_diagrama_stiff_d3(proc),
        generar_diagrama_schoeller_d3(proc),
        generar_diagrama_wilcox_d3(proc),
        generar_diagrama_riverside_d3(proc),
        generar_diagrama_gibbs_d3(proc),
    ]:
        assert "<!DOCTYPE html>" in html_out or "<svg" in html_out

    js_exp = _build_svg_export_js("svg-schoeller", "out.svg", "out.png")
    assert "descargarSVG" in js_exp and "descargarPNG" in js_exp
    assert "maplibre-gl.js" in MAPLIBRE_HEAD_ASSETS
    assert ".txt-leyenda-editable" in MAPLIBRE_BASE_CSS
    assert "escHtml" in MAPLIBRE_JS_ESCAPE
