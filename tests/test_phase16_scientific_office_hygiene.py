# -*- coding: utf-8 -*-
"""Pruebas de cierre de Fase 16: rigor científico, consistencia NOM-011/Office e higiene."""

import io
import logging
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from docx import Document

DIRECTORIO_RAIZ = Path(__file__).resolve().parent.parent


def test_piezo_loocv_y_malla_densas_escalables():
    """Redes con N>45 en LOOCV y N>60 en Kriging deben usar vecindad local y converger."""
    from core.piezo_kriging import (
        evaluar_validacion_cruzada_loocv_core,
        resolver_malla_kriging,
    )

    rng = np.random.default_rng(42)
    n_loocv = 50
    lons = -100.2 + rng.uniform(0.0, 0.25, size=n_loocv)
    lats = 20.1 + rng.uniform(0.0, 0.25, size=n_loocv)
    z = 1800.0 + (lons + 100.2) * 40.0 - (lats - 20.1) * 30.0 + rng.normal(0.0, 0.3, size=n_loocv)

    df_loocv = pd.DataFrame({"Longitud": lons, "Latitud": lats, "Carga": z})
    df_res, best, detalles = evaluar_validacion_cruzada_loocv_core(df_loocv, "Carga")
    assert df_res is not None and not df_res.empty
    assert best in df_res["Modelo"].values
    assert detalles and best in detalles and "Observado" in detalles[best].columns

    # Malla densa con N=65 > 60
    lons_m = -100.2 + rng.uniform(0.0, 0.25, size=65)
    lats_m = 20.1 + rng.uniform(0.0, 0.25, size=65)
    z_m = 1800.0 + (lons_m + 100.2) * 40.0
    df_malla = pd.DataFrame({"Longitud": lons_m, "Latitud": lats_m, "Carga": z_m})
    X, Y, Z, *_ = resolver_malla_kriging(
        df_malla,
        "Carga",
        "Esférico (spherical)",
        bounds_limite=(-100.2, 20.1, -99.95, 20.35),
        resolucion=25,
    )
    assert X is not None and Z is not None
    assert np.isfinite(Z).sum() > 0


def test_piezo_vectores_dbf_sin_truncado(recwarn):
    """render_imagen_vectores debe exportar atributos DBF <= 10 caracteres sin warnings de truncado."""
    from core.piezo_kmz import render_imagen_vectores

    gx = np.linspace(-100.2, -100.0, 10)
    gy = np.linspace(20.0, 20.2, 10)
    X, Y = np.meshgrid(gx, gy)
    Z = 1900.0 + (X + 100.2) * 50.0 + (Y - 20.0) * 30.0
    bounds = [[float(gy.min()), float(gx.min())], [float(gy.max()), float(gx.max())]]
    inside = np.ones(X.shape, dtype=bool)

    png_bytes, geojson_bytes, shp_zip = render_imagen_vectores(
        X, Y, Z, gx, gy, bounds, "Carga_Hidraulica", 6, inside, transmisividad=120.0, clave_actual="2904"
    )
    assert len(png_bytes) > 100
    assert b"TRANSMISIVIDAD_M2_DIA" in geojson_bytes
    assert shp_zip is not None

    with zipfile.ZipFile(io.BytesIO(shp_zip), "r") as zf:
        dbf_bytes = [zf.read(n) for n in zf.namelist() if n.endswith(".dbf")][0]
    assert b"TRANS_M2D" in dbf_bytes
    assert b"Q_UNIT_M2D" in dbf_bytes

    dbf_trunc_warnings = [w for w in recwarn if "truncated" in str(w.message).lower() or "10 char" in str(w.message).lower()]
    assert not dbf_trunc_warnings


def test_pagina6_sin_shapely_ops_transform_ni_unary_union():
    """pages/6 no debe importar ni invocar shapely.ops.transform / .unary_union deprecados."""
    texto = (DIRECTORIO_RAIZ / "pages" / "6_📉_Red_Piezometrica.py").read_text(encoding="utf-8")
    assert "shapely.ops" not in texto
    assert "shapely.unary_union(" in texto
    assert ".unary_union()" not in texto
    assert "-90.0 <= val_lat <= 90.0" in texto
    assert "AREA_VACIO" in texto and "DIST_POZO" in texto
    assert "111132.954" in texto
    assert "Cobertura espacial reducida" in texto


def test_hidro_fluoruro_alias_negativos_kmz_y_dbf_utf8():
    """Hidrogeoquímica: F⁻ en CBE, 6 alias NOM-127, filtro <0, innerBoundaryIs en KMZ y DBF UTF-8 <=254B."""
    from core.hidrogeoquimica import (
        ALIAS_COLUMNAS,
        LIMITES_NOM_127_2021,
        auditar_norma_127,
        generar_kmz_hidrogeoquimico,
        generar_shapefile_hidrogeoquimico,
        mapear_dataframe_hidroquimico,
        procesar_muestras_hidroquimicas,
    )

    for clave_alias in ("Turbiedad", "Color", "N_NO2_mg_L", "N_NH3_mg_L", "Cianuros_mg_L", "SAAM_mg_L"):
        assert clave_alias in ALIAS_COLUMNAS

    # 1. Fluoruro incluido en Suma_Aniones_meq
    df_f = pd.DataFrame([
        {
            "Muestra": "M-1",
            "Ca_mg_L": 40.0,
            "Mg_mg_L": 12.0,
            "Na_mg_L": 23.0,
            "K_mg_L": 3.9,
            "HCO3_mg_L": 122.0,
            "Cl_mg_L": 35.5,
            "SO4_mg_L": 48.0,
            "F_mg_L": 1.9,  # ~0.10 meq/L
        }
    ])
    proc_sin_f = procesar_muestras_hidroquimicas(df_f.drop(columns=["F_mg_L"]), unidad_forzada="mg_L")
    proc_con_f = procesar_muestras_hidroquimicas(df_f, unidad_forzada="mg_L")
    aniones_diff = float(proc_con_f["Suma_Aniones_meq"].iloc[0] - proc_sin_f["Suma_Aniones_meq"].iloc[0])
    assert abs(aniones_diff - (1.9 / 18.998)) < 1e-4

    # 2. Alias + rechazo de valores negativos en NOM-127
    df_alias = mapear_dataframe_hidroquimico(pd.DataFrame([
        {
            "Muestra": "P-Neg",
            "Turbidez": 1.0,
            "Color_Verdadero": 5.0,
            "N_NO2": 0.1,
            "Amoniaco": 0.05,
            "Cianuro": -0.02,  # negativo espurio -> omitido
            "SAAM": 0.1,
            "pH": 7.2,
        }
    ]))
    resumen, df_aud = auditar_norma_127(df_alias)
    assert int(df_aud.loc[0, "Total_Evaluados"]) == 6  # Cianuros negativo excluido
    assert "Cianuros" not in str(df_aud.loc[0, "Parametros_Excedidos"])
    assert len(LIMITES_NOM_127_2021) >= 28

    # 3. KMZ con anillo interior (<innerBoundaryIs>)
    geom_hueco = {
        "type": "Feature",
        "geometry": {
            "type": "Polygon",
            "coordinates": [
                [[-100.0, 20.0], [-99.0, 20.0], [-99.0, 21.0], [-100.0, 21.0], [-100.0, 20.0]],
                [[-99.6, 20.4], [-99.4, 20.4], [-99.4, 20.6], [-99.6, 20.6], [-99.6, 20.4]],
            ],
        },
        "properties": {},
    }
    df_geo = pd.DataFrame([
        {
            "Muestra": "M-Hueco",
            "Latitud": 20.2,
            "Longitud": -99.8,
            "Facies_Piper": "Bicarbonatada Cálcica",
            "CBE_pct": 1.5,
            "CBE_Calidad": "Confiable",
            "Clasif_RAS": "S1",
        }
    ])
    kmz_bytes = generar_kmz_hidrogeoquimico(df_geo, clave_ac="0101", geojson_delim=geom_hueco)
    with zipfile.ZipFile(io.BytesIO(kmz_bytes), "r") as zf:
        kml_txt = zf.read("doc.kml").decode("utf-8")
    assert "<innerBoundaryIs>" in kml_txt

    # 4. Shapefile UTF-8 <= 254 bytes y nulos vacíos
    largo_multibyte = "Áéíóúñ" * 40  # 240 chars, 440 bytes UTF-8
    df_shp = df_geo.copy()
    df_shp["Tipo_Fuente"] = [None]
    df_shp["Parametros_Excedidos"] = [largo_multibyte]
    shp_bytes = generar_shapefile_hidrogeoquimico(df_shp, nombre_base="test_utf8")
    import geopandas as gpd
    gdf_leido = gpd.read_file(io.BytesIO(shp_bytes))
    val_exc = str(gdf_leido.loc[0, "NOM127_EXC"])
    assert len(val_exc.encode("utf-8")) <= 254
    val_tf = gdf_leido.loc[0, "TIPO_FUEN"]
    assert val_tf is None or pd.isna(val_tf) or val_tf == ""


def test_excel_bombeo_cero_y_word_warning_imagenes_invalidas(caplog):
    """Usos sin bombeo debe marcar 0% en total y Word debe advertir imágenes inválidas."""
    import openpyxl
    from core.estandarizador_acuiferos import insertar_imagenes_en_documento
    from core.generador_excel import generar_excel_matriz

    df_resumen = pd.DataFrame([
        {"Concepto": "Retornos por Riego (Rr)", "Volumen (hm³)": 0.0},
        {"Concepto": "Entradas Horizontales (Eh)", "Volumen (hm³)": 5.0},
        {"Concepto": "Entradas de Agua Salobre (Eas)", "Volumen (hm³)": 0.0},
        {"Concepto": "Recarga Vertical Resultante (Rv)", "Volumen (hm³)": 5.0},
        {"Concepto": "Recarga Incidental (Ri)", "Volumen (hm³)": 0.0},
        {"Concepto": "RECARGA TOTAL (R)", "Volumen (hm³)": 10.0},
        {"Concepto": "Extracción / Bombeo (B)", "Volumen (hm³)": 0.0},
        {"Concepto": "Evapotranspiración (ETR)", "Volumen (hm³)": 0.0},
        {"Concepto": "Salidas Horizontales (Sh)", "Volumen (hm³)": 2.0},
        {"Concepto": "Salidas de Agua Salobre (Sas)", "Volumen (hm³)": 0.0},
        {"Concepto": "Descarga Flujo Base (Dfb)", "Volumen (hm³)": 0.0},
        {"Concepto": "Descarga Manantiales (Dm)", "Volumen (hm³)": 0.0},
        {"Concepto": "DESCARGA TOTAL (S)", "Volumen (hm³)": 2.0},
        {"Concepto": "Cambio de Almacenamiento ΔV(S)", "Volumen (hm³)": -8.0},
        {"Concepto": "Descarga Natural Comprometida (DNC)", "Volumen (hm³)": 1.0},
        {"Concepto": "DISPONIBILIDAD MEDIA ANUAL (DMA)", "Volumen (hm³)": 9.0},
    ])
    df_usos = pd.DataFrame({"Tipo de Uso": ["Agrícola", "Público Urbano"], "Volumen [hm³/año]": [0.0, 0.0]})
    vacio_flujo = pd.DataFrame(columns=["Celda", "Longitud B [m]", "Ancho a [m]", "h2-h1 [m]", "Transmisividad T [m²/s]", "Gradiente i", "Gasto Q [m³/s]", "Volumen [hm³/año]"])
    vacio_etr = pd.DataFrame(columns=["Polígono / Zona", "Límite Sup [m]", "Límite Inf [m]", "Área [km²]", "Lámina ETR [m]", "Volumen [hm³/año]"])
    vacio_dvs = pd.DataFrame(columns=["Polígono / Rango", "Límite 1 [m]", "Límite 2 [m]", "Área [km²]", "Sy", "Evolución Media [m]", "Volumen Parcial [hm³]"])

    xlsx_bytes = generar_excel_matriz(
        df_resumen=df_resumen, df_eh=vacio_flujo, df_usos=df_usos, df_sh=vacio_flujo,
        df_etr=vacio_etr, df_dvs=vacio_dvs, df_eas=vacio_flujo,
        dvs_anualizado=-8.0, fuente_b="CENSO", anio_b=2026, a_base=2020, a_tope=2025, rda=5,
        dnc_detalle=[0.0, 1.0, 0.0, 0.0, 0.0], pme=5.0,
    )
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws_b = wb["Extraccion_Bombeo"]
    fila_total = None
    for row_idx in range(1, ws_b.max_row + 1):
        if ws_b.cell(row=row_idx, column=1).value == "Total":
            fila_total = row_idx
            break
    assert fila_total is not None
    assert ws_b.cell(row=fila_total, column=3).value == 0.0

    doc = Document()
    with caplog.at_level(logging.WARNING, logger="core.estandarizador_acuiferos"):
        omitidas = insertar_imagenes_en_documento(doc, [(b"not-a-valid-image-emf", 10.0)])
    assert omitidas == 1
    assert any("omitida" in rec.message.lower() for rec in caplog.records)


def test_higiene_nom011_requirements_gemini_y_scripts():
    """Verifica sincronía NOM-011, limpieza de requirements/GEMINI/convertir_estilos y pycache."""
    p1 = (DIRECTORIO_RAIZ / "pages" / "1_🧮_Balance_de_Aguas_Subtarraneas.py").read_text(encoding="utf-8")
    assert "anio_b_init = 2026" not in p1
    assert "_bal_g = calcular_componentes_nom011(" in p1

    p3 = (DIRECTORIO_RAIZ / "pages" / "3_🗺️_Visor_y_Descargas.py").read_text(encoding="utf-8")
    assert "round(round(v_r_total, 1) - round(v_dnc_total, 1) - v_veas, 6)" in p3

    reqs = (DIRECTORIO_RAIZ / "requirements.txt").read_text(encoding="utf-8")
    for pkg in ("pmtiles", "mapbox-vector-tile", "google-auth-oauthlib"):
        assert pkg not in reqs

    gemini = (DIRECTORIO_RAIZ / "GEMINI.md").read_text(encoding="utf-8")
    assert "maxUploadSize = 100" in gemini
    assert "core/ia_groq.py" in gemini

    conv = (DIRECTORIO_RAIZ / "utils" / "estilos" / "convertir_estilos.py").read_text(encoding="utf-8")
    assert 'if __name__ == "__main__":' in conv

    pycache = DIRECTORIO_RAIZ / "pages" / "__pycache__"
    if pycache.exists():
        nombres = [p.name for p in pycache.iterdir()]
        assert not any("descargar_estructuras" in n or n.startswith("revisar") for n in nombres)
