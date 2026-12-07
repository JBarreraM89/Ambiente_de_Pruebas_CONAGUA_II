# -*- coding: utf-8 -*-
"""Pruebas de Fase 14: data_loader (column pruning, sin full-scan OOM), RAM y try-finally."""

import ast
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point
from streamlit.testing.v1 import AppTest

from core import data_loader as dl
from core.hidrogeoquimica import generar_shapefile_hidrogeoquimico
from core.piezo_kmz import render_imagen_kriging

ROOT = Path(__file__).resolve().parent.parent


def _load_func_from_page(page_rel: str, func_name: str, extra_globals=None):
    src = (ROOT / page_rel).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=page_rel)
    target = next(
        (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == func_name),
        None,
    )
    assert target is not None, f"No se encontró {func_name} en {page_rel}"
    mod = ast.Module(body=[target], type_ignores=[])
    ns = dict(extra_globals or {})
    exec(compile(mod, filename=page_rel, mode="exec"), ns)
    return ns[func_name]


def test_normalizacion_coherente_y_column_pruning(tmp_path, monkeypatch):
    # Coherencia entre normalizar_clave y normalizar_serie_clave
    for val in ("0101", "101.0", "101.5", "", None):
        s_res = dl.normalizar_serie_clave(pd.Series([val])).iloc[0]
        assert dl.normalizar_clave(val) == s_res
    assert dl.normalizar_clave("101.5") == "101.5"
    assert dl.normalizar_clave("101.0") == "0101"

    # Verificar max_entries=10 en _cargar_parquet_cache
    src_dl = (ROOT / "core/data_loader.py").read_text(encoding="utf-8")
    assert "max_entries=10" in src_dl

    # Probar column pruning en parquet, csv y excel
    monkeypatch.setattr(dl, "CARPETA_DATOS", tmp_path)
    dl.cargar_parquet.clear()
    dl.cargar_csv.clear()
    dl.cargar_excel.clear()
    dl.cargar_historico_excel.clear()

    pd.DataFrame({"CLV_ACUI": [101], "COL_A": [1], "COL_B": [2]}).to_parquet(tmp_path / "tab.parquet", index=False)
    df_pq = dl.cargar_parquet("tab.parquet", col_cve="CLV_ACUI", columns=("CLV_ACUI", "COL_A"))
    assert list(df_pq.columns) == ["CLV_ACUI", "COL_A"]
    assert df_pq.loc[0, "CLV_ACUI"] == "0101"

    pd.DataFrame({"clave": [101], "link": ["u"], "extra": ["x"]}).to_csv(tmp_path / "tab.csv", index=False)
    df_csv = dl.cargar_csv("tab.csv", col_cve="clave", columns=("clave", "link"))
    assert list(df_csv.columns) == ["clave", "link"]
    assert df_csv.loc[0, "clave"] == "0101"

    pd.DataFrame({"CLAVE": [101], "DMA_2025": [1.5], "VEAS_2025": [2.5], "OTRA": [9]}).to_excel(
        tmp_path / "hist.xlsx", index=False
    )
    hist = dl.cargar_historico_excel("hist.xlsx", 2025)
    assert hist["0101"] == {"DMA": 1.5, "VEAS": 2.5}


def test_cargar_fraccion_bloquea_fullscan_en_capas_pesadas(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "CARPETA_DATOS", tmp_path)
    monkeypatch.setattr(dl, "_MAX_BYTES_FULLSCAN_FRACCION", 10)
    dl.cargar_fraccion.clear()

    gdf = gpd.GeoDataFrame({"CLV_ACUI": ["0101"]}, geometry=[Point(-102.0, 21.0)], crs="EPSG:4326")
    gdf.to_parquet(tmp_path / "Fracciones_pesada.parquet", index=False)

    with patch("core.data_loader.gpd.read_parquet", side_effect=RuntimeError("filtro roto")) as mock_read:
        res = dl.cargar_fraccion("pesada", "0101")
        assert res is None
        assert mock_read.call_count == 1  # No intenta leer completo sin filters


def test_temporales_portables_y_lazy_en_paginas(tmp_path, monkeypatch):
    src_p2 = (ROOT / "pages/2_📊_Reporte_Anual.py").read_text(encoding="utf-8")
    assert "cols_gdf = [c for c in (\"CLV_ACUI\", \"NOM_ACUI\", \"geometry\")" in src_p2

    resolver_temp_p2 = _load_func_from_page(
        "pages/2_📊_Reporte_Anual.py",
        "_resolver_carpeta_temporal",
        {"os": os, "tempfile": tempfile, "DIRECTORIO_RAIZ": tmp_path},
    )
    monkeypatch.delenv("CONAGUA_TEMP_DIR", raising=False)
    with patch("os.makedirs", side_effect=PermissionError("solo lectura")):
        ruta_fb = resolver_temp_p2()
        assert Path(ruta_fb).parent == Path(tempfile.gettempdir())

    src_p6 = (ROOT / "pages/6_📉_Red_Piezometrica.py").read_text(encoding="utf-8")
    assert 'os.path.join("core"' not in src_p6
    assert "def _lazy_geotiff_tab1" in src_p6
    assert "def _lazy_malla_shp_tab1" in src_p6

    resolver_cache_p7 = _load_func_from_page(
        "pages/7_🧊_Modelo_Conceptual.py",
        "_resolver_carpeta_cache_escribible",
        {"os": os, "Path": Path, "tempfile": tempfile, "threading": __import__("threading"), "DIRECTORIO_RAIZ": tmp_path},
    )
    with patch.object(Path, "write_bytes", side_effect=PermissionError("solo lectura")):
        cache_fb = resolver_cache_p7("cache_dem", "conagua_cache_dem")
        assert cache_fb.name == "conagua_cache_dem"
        assert cache_fb.parent == Path(tempfile.gettempdir())


def test_try_finally_limpia_temp_dir_y_cierra_figuras(tmp_path):
    # 1. hidrogeoquimica: temp_dir debe limpiarse aunque gdf.to_file falle
    df_geo = pd.DataFrame([{"Muestra": "M1", "Latitud": 21.88, "Longitud": -102.29}])
    fake_tmp = tmp_path / "shp_leak_check"
    fake_tmp.mkdir()
    with patch("tempfile.mkdtemp", return_value=str(fake_tmp)), \
         patch("geopandas.GeoDataFrame.to_file", side_effect=RuntimeError("fallo shp")):
        with pytest.raises(RuntimeError):
            generar_shapefile_hidrogeoquimico(df_geo)
    assert not fake_tmp.exists()

    # 2. piezo_kmz: plt.close debe ejecutarse aunque savefig falle
    x = np.linspace(-102.5, -102.0, 5)
    y = np.linspace(21.5, 22.0, 5)
    X, Y = np.meshgrid(x, y)
    Z = X + Y
    with patch("matplotlib.pyplot.savefig", side_effect=RuntimeError("fallo png")), \
         patch("matplotlib.pyplot.close") as mock_close:
        with pytest.raises(RuntimeError):
            render_imagen_kriging(X, Y, Z, [[21.5, -102.5], [22.0, -102.0]])
        assert mock_close.call_count == 1


@pytest.mark.parametrize(
    "rel_path",
    [
        "pages/2_📊_Reporte_Anual.py",
        "pages/3_🗺️_Visor_y_Descargas.py",
        "pages/4_🤖_Analista_Virtual.py",
    ],
)
def test_apptest_pages_post_fase14(rel_path, tmp_path, monkeypatch):
    monkeypatch.setenv("CONAGUA_TEMP_DIR", str(tmp_path / "temp_balances_oficial"))
    prev_cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        at = AppTest.from_file(str(ROOT / rel_path), default_timeout=45)
        at.run()
        assert not at.exception
    finally:
        os.chdir(prev_cwd)
