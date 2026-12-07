# -*- coding: utf-8 -*-
"""Pruebas de regresión de Fase 10: DEM baja RAM, escala HD 512px, cachés y topes de carga."""

import ast
import json
import math
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest
import rasterio
from pyproj import Geod
from rasterio.transform import from_origin

ROOT = Path(__file__).resolve().parent.parent


def _load_func_from_page(page_rel: str, func_name: str, extra_globals=None):
    src = (ROOT / page_rel).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=page_rel)
    target = next(
        (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == func_name),
        None,
    )
    assert target is not None, f"No se encontró {func_name} en {page_rel}"
    # Quitar decoradores @st.cache_data para probar la lógica pura directamente
    target.decorator_list = []
    mod = ast.Module(body=[target], type_ignores=[])
    ns = dict(extra_globals or {})
    exec(compile(mod, filename=page_rel, mode="exec"), ns)
    return ns[func_name]


def test_geotiff_dem_lectura_bloques_y_out_shape(tmp_path):
    ruta_tif = tmp_path / "dem_test.tif"
    h, w = 512, 512
    data = np.linspace(100.0, 600.0, h * w, dtype=np.float32).reshape((h, w))
    data[0:10, 0:10] = -9999.0
    transform = from_origin(-101.0, 21.0, 0.0005, 0.0005)

    with rasterio.open(
        ruta_tif,
        "w",
        driver="GTiff",
        height=h,
        width=w,
        count=1,
        dtype="float32",
        crs="EPSG:4326",
        transform=transform,
        nodata=-9999.0,
        tiled=True,
        blockxsize=128,
        blockysize=128,
    ) as dst:
        dst.write(data, 1)

    extra_ns = {
        "np": np,
        "math": math,
        "json": json,
        "MIN_TERRESTRIAL_ELEV_M": -12.0,
        "GEOD_WGS84": Geod(ellps="WGS84"),
        "_json_seguro": lambda s: s,
        "_OmitirCache": RuntimeError,
        "logger": MagicMock(),
    }

    analizar_dem = _load_func_from_page("pages/7_🧊_Modelo_Conceptual.py", "analizar_dem_resumen", extra_ns)
    curvas_fn = _load_func_from_page("pages/7_🧊_Modelo_Conceptual.py", "_generar_curvas_nivel_base_cache", extra_ns)
    malla_fn = _load_func_from_page("pages/7_🧊_Modelo_Conceptual.py", "preparar_malla_terreno_threejs", extra_ns)

    stats = analizar_dem(str(ruta_tif), 1.0)
    assert stats["vmin"] == pytest.approx(100.0, abs=0.5)
    assert stats["vmax"] == pytest.approx(600.0, abs=0.1)
    assert stats["width"] == 512 and stats["height"] == 512

    fc_curvas = json.loads(curvas_fn(str(ruta_tif), intervalo_base=50, mtime=1.0))
    assert fc_curvas["type"] == "FeatureCollection"
    assert len(fc_curvas["features"]) > 0

    malla = json.loads(malla_fn(str(ruta_tif), mtime=1.0, vmin_ref=stats["vmin"], vmax_ref=stats["vmax"]))
    assert malla["rows"] <= 220 and malla["cols"] <= 220
    assert malla["vmin"] == pytest.approx(stats["vmin"], abs=0.1)
    assert malla["vmax"] == pytest.approx(stats["vmax"], abs=0.1)


def test_escala_hd_maplibre_usa_base_512px():
    src_p5 = (ROOT / "pages/5_🗺️_Geovisor_Vulnerabilidad.py").read_text(encoding="utf-8")
    src_p7 = (ROOT / "pages/7_🧊_Modelo_Conceptual.py").read_text(encoding="utf-8")

    assert "78271.516964 * Math.cos(centerLat * Math.PI / 180)" in src_p5
    assert "(156543.03392 * Math.cos(centerLat" not in src_p5

    assert "78271.516964 * Math.cos(cLat * Math.PI / 180.0)" in src_p7
    assert "const mPerCssPx = (156543.03392" not in src_p7
    # Terrarium 256px sigue usando 156543.03392 en resolucion_dem_m
    assert "def resolucion_dem_m(" in src_p7


def test_pages_3_sin_doble_cache_y_tope_previo_upload():
    src_p3 = (ROOT / "pages/3_🗺️_Visor_y_Descargas.py").read_text(encoding="utf-8")
    tree = ast.parse(src_p3, filename="pages/3_🗺️_Visor_y_Descargas.py")

    wrappers = [
        n for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name.startswith("get_df_")
    ]
    assert len(wrappers) >= 12
    assert all(len(fn.decorator_list) == 0 for fn in wrappers)
    assert "_valores_filtro(esquema_loc.field('CLV_ACUI').type, cve_norm)" in src_p3

    cargar_vec = _load_func_from_page(
        "pages/3_🗺️_Visor_y_Descargas.py",
        "cargar_capa_vectorial_usuario",
        {"Path": Path},
    )
    fake_upload = SimpleNamespace(name="enorme.zip", size=60 * 1024 * 1024)
    fake_upload.getvalue = MagicMock(side_effect=AssertionError("No debió leer bytes si size > 50 MB"))

    with pytest.raises(ValueError, match="50 MB"):
        cargar_vec(fake_upload)
    fake_upload.getvalue.assert_not_called()


def test_pages_2_throttling_limpieza_y_limites_config_y_uploads():
    src_p2 = (ROOT / "pages/2_📊_Reporte_Anual.py").read_text(encoding="utf-8")
    assert "def _limpiar_temporales_periodico()" in src_p2
    assert "\n_limpiar_temporales_periodico()" in src_p2
    assert "\nlimpiar_temporales_antiguos()" not in src_p2

    cfg = (ROOT / ".streamlit/config.toml").read_text(encoding="utf-8")
    assert "maxUploadSize = 100" in cfg

    src_p6 = (ROOT / "pages/6_📉_Red_Piezometrica.py").read_text(encoding="utf-8")
    assert 'getattr(archivo_csv, "size", 0) or 0) > 30 * 1024 * 1024' in src_p6
    assert 'getattr(up_geom, "size", 0) or 0) > 50 * 1024 * 1024' in src_p6
    assert "dest.is_relative_to(tmp_root)" in src_p6
    assert "len(gdf_up) > 25000" in src_p6

    src_p8 = (ROOT / "pages/8_🧪_Hidrogeoquimica.py").read_text(encoding="utf-8")
    assert 'getattr(archivo_subido, "size", 0) or 0) > 30 * 1024 * 1024' in src_p8
    assert 'getattr(archivo_main, "size", 0) or 0) > 30 * 1024 * 1024' in src_p8
