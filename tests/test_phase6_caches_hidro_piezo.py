# -*- coding: utf-8 -*-
"""Pruebas de regresión de Fase 6: rigor científico, cachés en disco, Drive y PMTiles."""

import os
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest
from docx import Document

from core.balance_nom011 import calcular_flujo_vectorizado
from core.data_loader import limpiar_cache_disco_lru
from core.drive_api import ErrorDrive, _cache_carpetas, buscar_metadatos_drive, obtener_id_carpeta_csvs
from core.generador_excel import generar_excel_matriz
from core.generador_word import inyectar_tabla_vertices_en_word
from core.hidrogeoquimica import (
    ALIAS_COLUMNAS,
    generar_kmz_hidrogeoquimico,
    mapear_dataframe_hidroquimico,
    parse_concatenated_csv,
)
from core.pmtiles_server import PMTilesHandler


def test_limpiar_num_conserva_notacion_cientifica():
    df_raw = pd.DataFrame({
        "POZO": ["P-1", "P-2", "P-3"],
        "CA_MG_L": ["1.2e-3", "< 1.5E-4", "2.5e+2"],
    })
    df_map = mapear_dataframe_hidroquimico(df_raw)
    vals = df_map["Ca_mg_L"].tolist()
    assert vals[0] == pytest.approx(0.0012)
    assert vals[1] == pytest.approx(0.00015 / 2.0)
    assert vals[2] == pytest.approx(250.0)


def test_parse_concatenated_csv_no_parte_palabras_normales():
    csv_simple = "ESTACION,CONAGUA,CALIDAD,SALINIDAD\nP-1,ACU1,Buena,120\nP-2,ACU1,Buena,140\n"
    df = parse_concatenated_csv(csv_simple.encode("utf-8"))
    assert len(df) == 2
    assert list(df.columns) == ["ESTACION", "CONAGUA", "CALIDAD", "SALINIDAD"]


def test_parse_concatenated_csv_concatena_bloques_desiguales():
    csv_multi = (
        "ID,CA,NA\nP1,10,20\nP2,12,22\n"
        "ID,SO4,K\nP1,30,5\nP3,40,6\nP4,50,7\n"
    )
    df = parse_concatenated_csv(csv_multi)
    assert len(df) == 5
    assert "CA" in df.columns and "SO4" in df.columns and "K" in df.columns


def test_alias_utm_y_elevacion_msnm_hidrogeoquimica():
    assert "NORTE_UTM" in ALIAS_COLUMNAS["Latitud"]
    assert "ESTE_UTM" in ALIAS_COLUMNAS["Longitud"]
    assert "ELEVACION_MSNM" in ALIAS_COLUMNAS["Elevacion"]
    df_raw = pd.DataFrame({
        "POZO": ["P-1"],
        "ESTE_UTM": [480000.0],
        "NORTE_UTM": [2200000.0],
        "ELEVACION_MSNM": [1850.0],
        "CA_MG_L": [40.0],
    })
    df_map = mapear_dataframe_hidroquimico(df_raw)
    assert "Elevacion" in df_map.columns
    assert float(df_map.loc[0, "Elevacion"]) == pytest.approx(1850.0)
    assert bool(df_map.loc[0, "_utm_sin_zona_explicita"]) is True


def test_generar_kmz_hidrogeoquimico_seguro_con_nans():
    df_proc = pd.DataFrame({
        "ID_Muestra": ["M-1"],
        "Latitud": [21.88],
        "Longitud": [-102.29],
        "Elevacion": [np.nan],
        "TDS_mg_L": [np.nan],
        "pH": [np.nan],
        "Facie_Piper": ["Mixta"],
        "Error_CBE_pct": [np.nan],
    })
    kmz_bytes = generar_kmz_hidrogeoquimico(df_proc, None)
    assert isinstance(kmz_bytes, (bytes, bytearray))
    assert len(kmz_bytes) > 50


def test_generador_excel_dvs_merge_range_orden_paginas():
    df_resumen = pd.DataFrame({"Concepto": ["R", "DNC"], "Volumen (hm³)": [10.0, 8.0]})
    df_vacio = pd.DataFrame()
    df_dvs = pd.DataFrame({
        "Celda": [1, 2],
        "Ev_Media [m]": [1.0, 2.0],
        "Area [km²]": [5.0, 6.0],
        "Coeficiente S": [0.1, 0.1],
        "Volumen Parcial [hm³]": [0.5, 1.2],
    })
    out = generar_excel_matriz(
        df_resumen=df_resumen,
        df_eh=df_vacio,
        df_usos=df_vacio,
        df_sh=df_vacio,
        df_etr=df_vacio,
        df_dvs=df_dvs,
        df_eas=df_vacio,
        dvs_anualizado=0.5,
        fuente_b="REPDA",
        anio_b=2025,
        a_base=2020,
        a_tope=2025,
        rda=5,
        destino_salida=None,
    )
    assert isinstance(out, (bytes, bytearray))
    assert len(out) > 1000


def test_generador_word_preserva_orden_multipoligono_dof():
    doc = Document()
    doc.add_paragraph("Tabla 1. Coordenadas de la poligonal (vertices)")
    df_verts = pd.DataFrame({
        "ID_ACUIFERO": ["0101", "0101", "0101", "0101"],
        "VERTICE": [10, 2, 10, 1],
        "LONG_G": [102, 102, 102, 102],
        "LONG_M": [15, 16, 17, 18],
        "LONG_S": [1.0, 2.0, 3.0, 4.0],
        "LAT_G": [21, 21, 21, 21],
        "LAT_M": [50, 51, 52, 53],
        "LAT_S": [5.0, 6.0, 7.0, 8.0],
        "OBSERVACIONES": ["Polígono 1", "", "Polígono 2", "Cierre"],
    })
    res = inyectar_tabla_vertices_en_word(None, "0101", df_verts, doc=doc)
    assert res.startswith("✅")
    tabla = doc.tables[0]
    vertices_inyectados = [r.cells[0].text.strip() for r in tabla.rows[2:]]
    assert vertices_inyectados == ["10", "2", "10", "1"]


def test_preservar_volumen_existente_con_suma_cero():
    df_in = pd.DataFrame({
        "Longitud B [m]": [np.nan, np.nan],
        "Ancho a [m]": [np.nan, np.nan],
        "h2-h1 [m]": [np.nan, np.nan],
        "Transmisividad T [m²/s]": [np.nan, np.nan],
        "Volumen [hm³/año]": [10.0, -10.0],
    })
    out = calcular_flujo_vectorizado(df_in, preservar_volumen_existente=True)
    assert out["Volumen [hm³/año]"].tolist() == [10.0, -10.0]


def test_lru_cache_empareja_marcadores_y_poda_huerfanos(tmp_path):
    # Archivo antiguo (~600 KB) + marcador .ok + .ver
    viejo = tmp_path / "dem_0101.tif"
    viejo_ok = tmp_path / "dem_0101.ok"
    viejo.write_bytes(b"A" * 600_000)
    viejo_ok.write_text("ok", encoding="utf-8")

    # Marcador huérfano (.ver sin primario)
    huerfano_ver = tmp_path / "GEO_SHP_9999.ver"
    huerfano_ver.write_text("v1", encoding="utf-8")

    # Centinela .empty válido (sin primario)
    empty_sentinel = tmp_path / "ESTRUCTURAS_50K_0102.empty"
    empty_sentinel.write_text("empty", encoding="utf-8")

    # Archivo reciente (~600 KB)
    nuevo = tmp_path / "dem_0102.tif"
    nuevo_ok = tmp_path / "dem_0102.ok"
    nuevo.write_bytes(b"B" * 600_000)
    nuevo_ok.write_text("ok", encoding="utf-8")

    now = time.time()
    os.utime(viejo, (now - 3600, now - 3600))
    os.utime(viejo_ok, (now - 3600, now - 3600))
    os.utime(empty_sentinel, (now - 10, now - 10))
    os.utime(nuevo, (now, now))
    os.utime(nuevo_ok, (now, now))

    limpiar_cache_disco_lru(tmp_path, max_mb=0.9)

    assert not huerfano_ver.exists()
    assert not viejo.exists()
    assert not viejo_ok.exists()
    assert empty_sentinel.exists()
    assert nuevo.exists()
    assert nuevo_ok.exists()


def test_pmtiles_http_416_range_not_satisfiable(tmp_path):
    static_dir = tmp_path / "static"
    static_dir.mkdir()
    sample = static_dir / "sample_test.pmtiles"
    sample.write_bytes(b"0123456789")

    with patch("core.pmtiles_server._PROJECT_ROOT", str(tmp_path)):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), PMTilesHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            req_ok = urllib.request.Request(
                f"http://127.0.0.1:{port}/sample_test.pmtiles",
                headers={"Range": "bytes=0-3"},
            )
            with urllib.request.urlopen(req_ok, timeout=2) as resp:
                assert resp.status == 206
                assert resp.read() == b"0123"

            req_oob = urllib.request.Request(
                f"http://127.0.0.1:{port}/sample_test.pmtiles",
                headers={"Range": "bytes=999-1005"},
            )
            with pytest.raises(urllib.error.HTTPError) as exc_info:
                urllib.request.urlopen(req_oob, timeout=2)
            assert exc_info.value.code == 416
            assert exc_info.value.headers.get("Content-Range") == "bytes */10"
        finally:
            srv.shutdown()
            srv.server_close()


def test_drive_api_prefijo_sin_ceros_y_estricto():
    with patch("core.drive_api.obtener_servicio_drive", return_value=(None, None)):
        with pytest.raises(ErrorDrive):
            buscar_metadatos_drive(2025, estricto=True)

    mock_srv = MagicMock()
    mock_files = mock_srv.files.return_value
    mock_files.list.return_value.execute.side_effect = [
        {"files": [{"id": "folder_101", "name": "101_AGUASCALIENTES"}]},
        {"files": [{"id": "csvs_101", "name": "CSVS"}]},
    ]
    with patch("core.drive_api._id_carpeta_raiz", return_value="root_id"):
        _cache_carpetas.clear()
        res_id = obtener_id_carpeta_csvs(mock_srv, "0101")
        assert res_id == "csvs_101"
