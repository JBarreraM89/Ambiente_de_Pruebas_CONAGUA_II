# -*- coding: utf-8 -*-
"""Pruebas de cierre de Fase 17: resolución de hallazgos Altos y Medios de la re-auditoría."""

import ast
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import openpyxl
import pandas as pd
from docx import Document

DIRECTORIO_RAIZ = Path(__file__).resolve().parent.parent


def _cargar_funcion_desde_archivo(rel_path: str, func_name: str, extra_globals=None):
    src = (DIRECTORIO_RAIZ / rel_path).read_text(encoding="utf-8")
    tree = ast.parse(src)
    target = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == func_name), None)
    assert target is not None, f"No se encontró {func_name} en {rel_path}"
    mod = ast.Module(body=[target], type_ignores=[])
    ns = dict(extra_globals or {})
    exec(compile(mod, filename=rel_path, mode="exec"), ns)
    return ns[func_name]


def test_alto_polybounds_kriging_wgs84_y_dnc_fallback():
    """Verifica los 3 hallazgos Altos: polyBounds plano en Piezo, WGS84 en Kriging y fallback DNC."""
    # 1. polyBounds plano cuando delim_geom is None
    src_p6 = (DIRECTORIO_RAIZ / "pages" / "6_📉_Red_Piezometrica.py").read_text(encoding="utf-8")
    assert "dumps_seguro([bounds[0][1], bounds[0][0], bounds[1][1], bounds[1][0]])" in src_p6
    assert "dumps_seguro([[bounds[0][1], bounds[0][0]], [bounds[1][1], bounds[1][0]]])" not in src_p6

    # 2. WGS84 out-of-range UTM rechazo limpio en resolver_malla_kriging y LOOCV
    from core.piezo_kriging import evaluar_validacion_cruzada_loocv_core, resolver_malla_kriging

    df_utm_corrupto = pd.DataFrame({
        "Pozo": ["P1", "P2", "P3", "P4"],
        "Longitud": [500000.0, 501000.0, 502000.0, 503000.0],
        "Latitud": [2200000.0, 2201000.0, 2202000.0, 2203000.0],
        "Carga": [1800.0, 1802.0, 1801.0, 1803.0],
    })
    res_malla = resolver_malla_kriging(df_utm_corrupto, "Carga", "Esférico (spherical)")
    assert res_malla[0] is None and "WGS84" in str(res_malla[1])
    res_loocv = evaluar_validacion_cruzada_loocv_core(df_utm_corrupto, "Carga")
    assert res_loocv == (None, None, None)

    # 3. Fallback de DNC_hm3 en calcular_resumen_dma cuando TOTAL trae NaN
    calc_dma = _cargar_funcion_desde_archivo(
        "pages/3_🗺️_Visor_y_Descargas.py",
        "calcular_resumen_dma",
        {"pd": pd},
    )
    bal_ent = pd.DataFrame([{"CONCEPTO": "TOTAL", "VOLUMEN_hm3": 20.0}])
    bal_sal = pd.DataFrame([
        {"CONCEPTO": "ETR", "DNC_hm3": 3.5},
        {"CONCEPTO": "Manantiales", "DNC_hm3": 1.5},
        {"CONCEPTO": "TOTAL", "DNC_hm3": None},
    ])
    df_veas = pd.DataFrame([{"CLAVE": "0101", "VEAS_hm3": 5.0}])
    res = calc_dma("0101", bal_ent, bal_sal, df_veas)
    assert res["v_dnc_total"] == 5.0
    assert res["val_dma"] == 10.0


def test_drive_forzar_401_pmtiles_linux_y_json_seguro():
    """Drive 401 refresh forzado, _es_entorno_cloud en Linux local y json_seguro RFC 8259."""
    from core.drive_api import _asegurar_credencial_vigente
    from core.maplibre_builder import dumps_seguro
    from core.pmtiles_server import _es_entorno_cloud

    # 1. _asegurar_credencial_vigente con forzar=True llama refresh aun con token válido
    llamadas = []
    cred = SimpleNamespace(valid=True, expiry=None, refresh=lambda _req: llamadas.append(True))
    _asegurar_credencial_vigente(cred, forzar=False)
    assert len(llamadas) == 0
    _asegurar_credencial_vigente(cred, forzar=True)
    assert len(llamadas) == 1

    # 2. _es_entorno_cloud no debe asumir Cloud solo por os.name != "nt"
    with patch("core.pmtiles_server.os.name", "posix"), \
         patch("core.pmtiles_server.os.path.exists", return_value=False), \
         patch("core.pmtiles_server.os.getenv", return_value=None), \
         patch("core.pmtiles_server._leer_config_url", return_value=""), \
         patch.dict("core.pmtiles_server.os.environ", {}, clear=True):
        assert _es_entorno_cloud() is False

    # 3. json_seguro válido según RFC 8259 (JSON.parse) sin '<!--' literal
    seguro = dumps_seguro({"txt": "<!--comment--></script>\u2028"})
    assert "<!--" not in seguro
    assert "</" not in seguro
    assert "\\u003c!--" in seguro
    assert json.loads(seguro) == {"txt": "<!--comment--></script>\u2028"}


def test_page5_logo_local_page7_csv_y_diagnostico_piezo_hidro():
    """Logo local sin GitHub personal en Página 5, fallback Latin-1 en Página 7 y bordes KMZ/Word/D3."""
    # 1. Sin URL externa de logo en pages/5
    src_p5 = (DIRECTORIO_RAIZ / "pages" / "5_🗺️_Geovisor_Vulnerabilidad.py").read_text(encoding="utf-8")
    assert "raw.githubusercontent.com" not in src_p5
    assert "data:image/png;base64," in src_p5

    # 2. Fallback CSV Latin-1 soporta comas además de punto y coma en Página 7
    src_p7 = (DIRECTORIO_RAIZ / "pages" / "7_🧊_Modelo_Conceptual.py").read_text(encoding="utf-8")
    assert 'sep=None, engine="python", encoding="latin1"' in src_p7

    # 3. Piezo KMZ tolera propiedades None/"" y Word tolera Año todo NaN
    from core.piezo_kmz import _construir_kml_repda, _kmz_float
    from core.piezo_word import generar_docx_dictamen_piezometrico

    assert _kmz_float(None, 5.0) == 5.0
    assert _kmz_float("", 3.0) == 3.0
    kml_repda = _construir_kml_repda({
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [-100.1, 20.1]},
            "properties": {"folio": "R-1", "volumen_m3": None, "profundidad_m": ""},
        }],
    })
    assert len(kml_repda) > 0

    df_pz_nan = pd.DataFrame({
        "Pozo": ["P1"],
        "Latitud": [20.1],
        "Longitud": [-100.1],
        "Año": [float("nan")],
        "Profundidad_NE": [10.0],
    })
    doc_bytes = generar_docx_dictamen_piezometrico(
        "0101", "Acuífero Demo", "Aguascalientes", 100.0, df_pz_nan
    )
    assert isinstance(doc_bytes, (bytes, bytearray)) and len(doc_bytes) > 1000

    # 4. D3 con índice no entero y Hidro KMZ/SHP rechazando fuera de WGS84
    from core.hidro_d3_diagrams import (
        generar_diagrama_gibbs_d3,
        generar_diagrama_riverside_d3,
        generar_diagrama_schoeller_d3,
        generar_diagrama_wilcox_d3,
    )
    from core.hidrogeoquimica import generar_kmz_hidrogeoquimico, generar_shapefile_hidrogeoquimico

    df_idx_str = pd.DataFrame(
        [{
            "Muestra": "Pozo-A", "Ca_meq_L": 2.0, "Mg_meq_L": 1.0, "Na_meq_L": 1.5, "K_meq_L": 0.2,
            "Na_K_meq_L": 1.7, "Cl_meq_L": 1.2, "SO4_meq_L": 1.0, "HCO3_meq_L": 2.5,
            "CE_uS_cm": 500.0, "SDT_mg_L": 320.0, "Pct_Na_Riego": 35.0, "RAS": 1.2,
            "Gibbs_Cationes": 0.45, "Gibbs_Aniones": 0.35, "Facies_Piper": "Bicarbonatada Cálcica",
            "Clasif_RAS": "S1", "CBE_pct": 0.0, "CBE_Calidad": "Confiable",
            "Latitud": 2500000.0, "Longitud": 500000.0,
        }],
        index=["fila-alfanumerica"],
    )
    for fn_d3 in (
        generar_diagrama_schoeller_d3,
        generar_diagrama_wilcox_d3,
        generar_diagrama_riverside_d3,
        generar_diagrama_gibbs_d3,
    ):
        html_d3 = fn_d3(df_idx_str)
        assert isinstance(html_d3, str) and len(html_d3) > 100

    assert generar_kmz_hidrogeoquimico(df_idx_str) == b""
    assert generar_shapefile_hidrogeoquimico(df_idx_str) == b""


def test_excel_formula_injection_etr_y_word_title_subtitle(tmp_path):
    """CWE-1236 saneado en Excel/CSV, df_etr seguro y estilos Title/Subtitle en Word."""
    from core.generador_excel import generar_excel_matriz
    from core.generador_word import modificar_censo_y_bombeo

    df_res = pd.DataFrame([
        {"Concepto": "=1+1", "Volumen (hm³)": 0.0},
        {"Concepto": "Entradas Horizontales (Eh)", "Volumen (hm³)": 5.0},
        {"Concepto": "Evapotranspiración (ETR)", "Volumen (hm³)": 2.0},
        {"Concepto": "RECARGA TOTAL (R)", "Volumen (hm³)": 5.0},
        {"Concepto": "DESCARGA TOTAL (S)", "Volumen (hm³)": 2.0},
    ])
    df_eh = pd.DataFrame([{
        "Celda": "=CMD|'/C calc'!A0",
        "Longitud B [m]": 100.0,
        "Ancho a [m]": 50.0,
        "h2-h1 [m]": 1.0,
        "Transmisividad T [m²/s]": 0.01,
        "Gradiente i": 0.02,
        "Volumen [hm³/año]": 5.0,
    }])
    df_etr = pd.DataFrame([{
        "Polígono / Zona": "+SUMA(A1:A2)",
        "Límite Sup [m]": 1.0,
        "Límite Inf [m]": 2.0,
        "Prof. Media (PM) [m]": "",
        "Área [km²]": "N/D",
        "Lámina ETR [m]": 0.2,
        "% ETR": 100.0,
        "Volumen [hm³/año]": 2.0,
    }])
    df_usos = pd.DataFrame([{"Tipo de Uso": "@Agrícola", "Volumen [hm³/año]": 1.0}])
    df_vacio = pd.DataFrame(columns=["Celda", "Longitud B [m]", "Ancho a [m]", "h2-h1 [m]", "Transmisividad T [m²/s]", "Gradiente i", "Volumen [hm³/año]"])
    df_dvs = pd.DataFrame(columns=["Polígono / Rango", "Límite 1 [m]", "Límite 2 [m]", "Área [km²]", "Sy", "Evolución Media [m]", "Volumen Parcial [hm³]"])

    xlsx_bytes = generar_excel_matriz(
        df_resumen=df_res, df_eh=df_eh, df_usos=df_usos, df_sh=df_vacio,
        df_etr=df_etr, df_dvs=df_dvs, df_eas=df_vacio,
        dvs_anualizado=0.0, fuente_b="CENSO", anio_b=2026, a_base=2020, a_tope=2025, rda=5,
        dnc_detalle=[0.0, 0.0, 0.0, 0.0, 0.0], pme=5.0,
    )
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
    ws_bal = wb["Balance_Oficial"]
    celdas_texto = [ws_bal.cell(r, c).value for r in range(1, ws_bal.max_row + 1) for c in range(1, ws_bal.max_column + 1)]
    assert "'=CMD|'/C calc'!A0" in celdas_texto

    # Word: párrafo VEAS antes de Subtitle no cruza hacia Disponibilidad
    doc = Document()
    doc.add_paragraph("VOLUMEN DE EXTRACCIÓN DE AGUAS SUBTERRÁNEAS", style="Subtitle")
    doc.add_paragraph("DISPONIBILIDAD MEDIA ANUAL SUBTERRÁNEA", style="Subtitle")
    ruta_docx = tmp_path / "prueba_veas.docx"
    doc.save(ruta_docx)

    res_word = modificar_censo_y_bombeo(str(ruta_docx), "Párrafo aprovechamientos.", "Párrafo volumen.", veas_val=12.345678)
    assert res_word.startswith("✅")
    doc_out = Document(ruta_docx)
    textos_out = [p.text.strip() for p in doc_out.paragraphs if p.text.strip()]
    idx_veas = textos_out.index("VOLUMEN DE EXTRACCIÓN DE AGUAS SUBTERRÁNEAS")
    idx_dma = textos_out.index("DISPONIBILIDAD MEDIA ANUAL SUBTERRÁNEA")
    assert any("12.345678" in t for t in textos_out[idx_veas:idx_dma])
