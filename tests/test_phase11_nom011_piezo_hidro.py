# -*- coding: utf-8 -*-
"""Pruebas de regresión de Fase 11: NOM-011/Excel, Drive 401, Kriging LOOCV, Word/KMZ e Hidrogeoquímica."""

import ast
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import openpyxl
import pandas as pd
from docx import Document

from core.balance_nom011 import calcular_componentes_nom011
from core.drive_api import descargar_json_crudo_rapido
from core.generador_excel import generar_excel_matriz
from core.hidrogeoquimica import (
    auditar_norma_127,
    generar_kmz_hidrogeoquimico,
    generar_shapefile_hidrogeoquimico,
    mapear_dataframe_hidroquimico,
    parse_concatenated_csv,
    procesar_muestras_hidroquimicas,
)
from core.piezo_kmz import generar_kmz_dinamica_flujo, render_imagen_vectores
from core.piezo_kriging import evaluar_validacion_cruzada_loocv_core
from core.piezo_word import generar_docx_dictamen_piezometrico
from core.word_utils import forzar_bordes_tabla

ROOT = Path(__file__).resolve().parent.parent


def _load_func_from_page(page_rel: str, func_name: str, extra_globals=None):
    src = (ROOT / page_rel).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=page_rel)
    target = next(
        (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == func_name),
        None,
    )
    assert target is not None, f"No se encontró {func_name} en {page_rel}"
    target.decorator_list = []
    mod = ast.Module(body=[target], type_ignores=[])
    ns = dict(extra_globals or {})
    exec(compile(mod, filename=page_rel, mode="exec"), ns)
    return ns[func_name]


def test_nom011_dnc_redondeo_y_excel_entradas_sin_doble_conteo():
    res = calcular_componentes_nom011(
        bombeo=10.0, etr=3.34, sh=2.0, ssb=1.5, dfb=0.0, dm=0.0,
        dvs=0.0, eh=2.0, eas=1.5, rr=1.0,
        pct_dnc_etr=50.0, pct_dnc_sh=25.0,
    )
    # 3.3*0.5 = 1.65 -> round(..., 1) = 1.6 o 1.7; la suma debe coincidir con sum(dnc_detalle)
    assert res["dnc_total"] == round(sum(res["dnc_detalle"]), 1)

    df_res = pd.DataFrame([
        {"Concepto": "Retornos por Riego (Rr)", "Volumen (hm³)": 1.0},
        {"Concepto": "Entradas Horizontales (Eh)", "Volumen (hm³)": 2.0},
        {"Concepto": "Entradas de Agua Salobre (Eas)", "Volumen (hm³)": 1.5},
        {"Concepto": "Recarga Vertical Resultante (Rv)", "Volumen (hm³)": 9.0},
        {"Concepto": "Recarga Incidental (Ri)", "Volumen (hm³)": 0.5},
        {"Concepto": "RECARGA TOTAL (R)", "Volumen (hm³)": 12.0},
        {"Concepto": "Extracción / Bombeo (B)", "Volumen (hm³)": 10.0},
        {"Concepto": "Evapotranspiración (ETR)", "Volumen (hm³)": 1.0},
        {"Concepto": "Salidas Horizontales (Sh)", "Volumen (hm³)": 1.0},
        {"Concepto": "Salidas de Agua Salobre (Sas)", "Volumen (hm³)": 1.5},
        {"Concepto": "Descarga Flujo Base (Dfb)", "Volumen (hm³)": 0.0},
        {"Concepto": "Descarga Manantiales (Dm)", "Volumen (hm³)": 0.0},
        {"Concepto": "DESCARGA TOTAL (S)", "Volumen (hm³)": 13.5},
        {"Concepto": "Descarga Natural Comprometida (DNC)", "Volumen (hm³)": 0.5},
    ])
    df_vacio = pd.DataFrame()
    df_dvs_txt = pd.DataFrame([{"Polígono / Rango": "R1", "Volumen Parcial [hm³]": "N/D"}])
    xls_bytes = generar_excel_matriz(
        df_res, df_vacio, df_vacio, df_vacio, df_vacio, df_dvs_txt, df_vacio,
        dvs_anualizado=0.0, fuente_b="CENSO", anio_b=2025, a_base=2020, a_tope=2025, rda=5,
        dnc_detalle=[0.5, 0.0, 0.0, 0.0, 0.0], pme=5.0,
    )
    wb = openpyxl.load_workbook(io.BytesIO(xls_bytes))
    ws = wb["Balance_Oficial"]
    # Tabla ENTRADAS en col Q/R (17, 18): Rv, Rr, Ri, Eh (4 filas sin Eas duplicando R)
    entradas_rows = [ws.cell(r, 17).value for r in range(15, 19)]
    assert entradas_rows == ["Rv", "Rr", "Ri", "Eh"]


def test_drive_refresca_token_en_401():
    r_401 = MagicMock(status_code=401)
    r_200 = MagicMock(status_code=200, content=b'{"ok": true, "v": 1}')
    with patch("core.drive_api.requests.get", side_effect=[r_401, r_200]) as m_get:
        out = descargar_json_crudo_rapido("fid1", "tok_viejo", on_401_refresh=lambda: "tok_nuevo")
        assert out == {"ok": True, "v": 1}
        assert m_get.call_count == 2
        assert m_get.call_args_list[1].kwargs["headers"]["Authorization"] == "Bearer tok_nuevo"


def test_kriging_loocv_sin_columna_pozo_y_subconjunto_comun():
    df_sin_pozo = pd.DataFrame({
        "Longitud": [-101.1, -101.2, -101.3, -101.15, -101.25],
        "Latitud": [21.1, 21.2, 21.15, 21.25, 21.05],
        "Carga_Hidraulica": [1800.0, 1795.0, 1790.0, 1792.0, 1798.0],
    })
    df_rank, opt, detalles = evaluar_validacion_cruzada_loocv_core(df_sin_pozo, "Carga_Hidraulica")
    assert df_rank is not None and not df_rank.empty
    assert opt in detalles
    # Todos los modelos comparados sobre exactamente el mismo número de pozos
    assert df_rank["Muestras"].nunique() == 1


def test_polyfit_anual_y_word_kmz_protegidos():
    pendiente_fn = _load_func_from_page(
        "pages/6_📉_Red_Piezometrica.py",
        "_calcular_pendiente_anual_piezo",
        {"pd": pd, "np": np},
    )
    # Mismo año con mediciones estacionales repetidas -> no debe producir pendiente finita falsa
    df_1yr = pd.DataFrame({"Año": [2024, 2024, 2024], "Profundidad_NE": [10.0, 12.0, 11.0]})
    assert pendiente_fn(df_1yr, "Profundidad_NE") is None

    # 2 años con promedio anual: 2020 -> 10.0 m, 2022 -> 12.0 m => pendiente +1.0 m/año
    df_2yr = pd.DataFrame({"Año": [2020, 2020, 2022], "Profundidad_NE": [9.0, 11.0, 12.0]})
    assert np.isclose(pendiente_fn(df_2yr, "Profundidad_NE"), 1.0, atol=1e-6)

    # Tabla Word de 2 filas solo marca 1 fila como tblHeader
    doc = Document()
    tbl = doc.add_table(rows=2, cols=2)
    forzar_bordes_tabla(tbl)
    headers_xml = [row._tr.xpath("./w:trPr/w:tblHeader") for row in tbl.rows]
    assert len(headers_xml[0]) == 1 and len(headers_xml[1]) == 0

    # Campo constante no genera flechas fantasma al Norte en render_imagen_vectores
    gx = np.linspace(-101.2, -101.0, 10)
    gy = np.linspace(21.0, 21.2, 10)
    X, Y = np.meshgrid(gx, gy)
    Z = np.full_like(X, 1800.0)
    inside = np.ones_like(X, dtype=bool)
    _, gj_vec_b, shp_vec_b = render_imagen_vectores(X, Y, Z, gx, gy, [[21.0, -101.2], [21.2, -101.0]], "Carga_Hidraulica", 8, inside)
    assert json.loads(gj_vec_b.decode("utf-8"))["features"] == [] and shp_vec_b is None

    # KMZ con Año_Medido NaN y Word con aprovechamientos REPDA aunque volumen_total_hm3 == 0
    df_pz = pd.DataFrame([{"Pozo": "P1", "Latitud": 21.1, "Longitud": -101.1, "Carga_Hidraulica": 1800.0, "Año_Medido": np.nan}])
    kmz_b = generar_kmz_dinamica_flujo(
        "0101", "Valle", 2025, "Carga_Hidraulica",
        [[21.0, -101.2], [21.2, -101.0]], b"", b"{}", b"{}", df_pz,
    )
    assert len(kmz_b) > 0

    docx_b = generar_docx_dictamen_piezometrico(
        "0101", "Valle", "Aguascalientes", 100.0, df_pz,
        resumen_repda={"volumen_total_hm3": 0.0, "total_aprovechamientos": 5, "uso_predominante": "AGRÍCOLA", "pct_predominante": 100.0},
    )
    doc_out = Document(io.BytesIO(docx_b))
    assert "5 pozos" in "\n".join(c.text for t in doc_out.tables for r in t.rows for c in r.cells)


def test_hidro_muestra_duplicada_sin_cartesiano_unidades_mixtas_y_sep_punto_coma():
    csv_semi = "Muestra;Ca (mg/L);Mg (mg/L);Na (mg/L);Cl (meq/L);SO4 (mg/L);HCO3 (mg/L);F (ug/L);E_Coli;Latitud;Longitud;Fecha\nP-1;40;12;23;1.0;48;122;1500;ND;21.1;-101.1;2023-01-01\nP-1;44;14;25;1.2;50;130;ND;Ausente;21.1;-101.1;2024-01-01\n"
    df_raw = parse_concatenated_csv(csv_semi)
    assert len(df_raw) == 2

    df_map = mapear_dataframe_hidroquimico(df_raw)
    # Cl (meq/L) = 1.0 debe haberse convertido a ~35.453 mg/L porque coexistía con mg/L
    assert np.isclose(float(df_map.loc[0, "Cl_mg_L"]), 35.453, atol=0.01)
    assert df_map.loc[0, "_unidad_col_detectada"] == "mg_L"
    # F (ug/L) = 1500 -> 1.5 mg/L, y F='ND' -> NaN (no 0.0), mientras E_Coli='ND' -> 0.0
    assert np.isclose(float(df_map.loc[0, "F_mg_L"]), 1.5, atol=1e-6)
    assert pd.isna(df_map.loc[1, "F_mg_L"])
    assert float(df_map.loc[0, "E_Coli"]) == 0.0

    df_proc = procesar_muestras_hidroquimicas(df_map)
    _, df_aud = auditar_norma_127(df_proc)

    # Exportar KMZ y Shapefile con 'Muestra' repetida ('P-1') NO debe multiplicar 2x2:
    # 2 carpetas (Facies + NOM-127) * 2 filas = 4 Placemarks (antes serían 8)
    kmz_bytes = generar_kmz_hidrogeoquimico(df_proc, df_aud, "0101", "Valle")
    with zipfile.ZipFile(io.BytesIO(kmz_bytes), "r") as zf:
        kml_txt = zf.read("doc.kml").decode("utf-8")
    assert kml_txt.count("<Placemark>") == 4

    shp_bytes = generar_shapefile_hidrogeoquimico(df_proc, df_aud, "0101")
    assert len(shp_bytes) > 0
    import geopandas as gpd
    gdf_shp = gpd.read_file(io.BytesIO(shp_bytes))
    assert len(gdf_shp) == 2
