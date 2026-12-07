# -*- coding: utf-8 -*-
"""Pruebas de regresión de Fase 7: Parquet espacial con bbox, lectura por ventana, cachés sin errores y watchdog RAM."""

from pathlib import Path

import geopandas as gpd
import numpy as np
import pyarrow.parquet as pq
import rasterio
from rasterio.transform import from_bounds
from rasterio.windows import Window
from shapely.geometry import Point

from core.data_loader import (
    CARPETA_DATOS,
    cargar_csv,
    cargar_datos_maestros,
    cargar_fraccion,
    obtener_datos_maestros_compartidos,
)
from scripts.reempaquetar_geologia_espacial import reempaquetar_geoparquet_espacial

ROOT = Path(__file__).resolve().parent.parent


def test_reempaquetar_geoparquet_espacial_y_poda_row_groups(tmp_path):
    pts = [Point(-115.0 + i * 0.25, 16.0 + (i % 16)) for i in range(60)]
    gdf = gpd.GeoDataFrame({"CLAVE_SGM": [f"K{i}" for i in range(60)]}, geometry=pts, crs="EPSG:4326")
    ruta = tmp_path / "lito_test.parquet"
    gdf.to_parquet(ruta, index=False)

    res = reempaquetar_geoparquet_espacial(ruta, row_group_size=10)
    assert res["filas"] == 60
    assert res["row_groups"] == 6

    pf = pq.ParquetFile(ruta)
    names = pf.schema_arrow.names
    assert {"_bbox_xmin", "_bbox_ymin", "_bbox_xmax", "_bbox_ymax"}.issubset(set(names))

    # Consultar una zona pequeña debe descartar la mayoría de los 6 row groups usando solo estadísticas del footer
    qx0, qy0, qx1, qy1 = -103.0, 20.0, -101.0, 23.0
    ix = [names.index(c) for c in ("_bbox_xmin", "_bbox_ymin", "_bbox_xmax", "_bbox_ymax")]
    rgs_match = []
    for rg_i in range(pf.num_row_groups):
        rg_m = pf.metadata.row_group(rg_i)
        if (
            rg_m.column(ix[2]).statistics.max >= qx0
            and rg_m.column(ix[0]).statistics.min <= qx1
            and rg_m.column(ix[3]).statistics.max >= qy0
            and rg_m.column(ix[1]).statistics.min <= qy1
        ):
            rgs_match.append(rg_i)
    assert 0 < len(rgs_match) < 6


def test_geoparquet_nacionales_sgm_tienen_bbox_y_row_groups():
    for nombre in ("Litologia_Nacional_SGM.parquet", "Estructuras_Nacional_SGM.parquet"):
        ruta = ROOT / "data" / "geologia" / nombre
        if not ruta.exists():
            continue
        pf = pq.ParquetFile(ruta)
        assert pf.num_row_groups > 1
        assert {"_bbox_xmin", "_bbox_ymin", "_bbox_xmax", "_bbox_ymax"}.issubset(set(pf.schema_arrow.names))


def test_cargar_fraccion_rechaza_claves_vacias():
    vacio_str = cargar_fraccion("municipios", "")
    vacio_none = cargar_fraccion("municipios", None)
    vacio_nan = cargar_fraccion("municipios", float("nan"))
    assert vacio_str is not None and vacio_str.empty
    assert vacio_none is not None and vacio_none.empty
    assert vacio_nan is not None and vacio_nan.empty


def test_datos_maestros_unico_recurso_en_ram():
    comp = obtener_datos_maestros_compartidos()
    copia = cargar_datos_maestros()
    assert comp is not None and copia is not None
    assert comp is not copia
    assert len(comp) == len(copia)


def test_cargar_csv_no_cachea_archivo_faltante_por_una_hora():
    cargar_csv.clear()
    nombre_tmp = "_test_phase7_transitorio.csv"
    ruta_tmp = CARPETA_DATOS / nombre_tmp
    try:
        if ruta_tmp.exists():
            ruta_tmp.unlink()
        assert cargar_csv(nombre_tmp) is None

        ruta_tmp.write_text("CLV_ACUI,VALOR\n101,42\n", encoding="utf-8")
        df_leido = cargar_csv(nombre_tmp, col_cve="CLV_ACUI")
        assert df_leido is not None and not df_leido.empty
        assert df_leido.loc[0, "CLV_ACUI"] == "0101"
    finally:
        if ruta_tmp.exists():
            ruta_tmp.unlink()
        cargar_csv.clear()


def test_lectura_geotiff_por_ventana_2x2(tmp_path):
    ruta_tif = tmp_path / "dem_test.tif"
    arr = np.arange(100, dtype=np.float32).reshape(10, 10) + 1000.0
    transform = from_bounds(-103.0, 21.0, -102.0, 22.0, 10, 10)
    with rasterio.open(
        ruta_tif, "w", driver="GTiff", height=10, width=10, count=1, dtype="float32", crs="EPSG:4326", transform=transform, nodata=-9999.0
    ) as dst:
        dst.write(arr, 1)

    with rasterio.open(ruta_tif) as src:
        patch = src.read(1, window=Window(2, 3, 2, 2))
        assert patch.shape == (2, 2)
        assert float(patch[0, 0]) == float(arr[3, 2])


def test_app_watchdog_y_pages_7_sin_lectura_completa_en_enriquecer():
    app_txt = (ROOT / "app.py").read_text(encoding="utf-8")
    for k in ("lista_marcadores", "sig_capas_usuario", "datos_reporte_nacional", "repda_custom_df", "loocv_resultados", "csv_up_mc_"):
        assert k in app_txt

    p7_txt = (ROOT / "pages" / "7_🧊_Modelo_Conceptual.py").read_text(encoding="utf-8")
    assert "from rasterio.windows import Window" in p7_txt
    assert "if fallidas == 0:" in p7_txt
