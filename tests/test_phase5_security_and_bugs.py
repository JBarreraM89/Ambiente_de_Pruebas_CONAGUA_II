import ast
from pathlib import Path

import numpy as np
import pandas as pd
from docx import Document

from core.estandarizador_acuiferos import ejecutar_estandarizacion_v31
from core.generador_word import modificar_censo_y_bombeo
from scripts.descargar_estructuras_nacional import _parse_features, esri_geom_a_shapely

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


def test_duckdb_sql_bloquea_getenv_recursive_y_funciones_sistema():
    import re

    validar_sql = _load_func_from_page(
        "pages/4_🤖_Analista_Virtual.py",
        "_validar_sql_solo_lectura",
        {"re": re},
    )

    ok, _, err = validar_sql("SELECT getenv('GROQ_API_KEY') AS k FROM df_maestro")
    assert not ok and ("GETENV" in err or "no permitida" in err or "no autorizada" in err)

    ok_tbl, _, _ = validar_sql("SELECT * FROM duckdb_tables()")
    assert not ok_tbl

    ok_rec, _, _ = validar_sql("WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM t) SELECT * FROM t")
    assert not ok_rec

    ok_good, sql_clean, err_good = validar_sql(
        "SELECT ESTADO, COUNT(*) AS n, ROUND(AVG(Disponibilidad_DMA), 2) AS dma "
        "FROM df_maestro GROUP BY ESTADO ORDER BY dma ASC"
    )
    assert ok_good and err_good == "" and "SELECT ESTADO" in sql_clean


def test_visor_zip_bomb_acumulado_multiples_entradas():
    src = (ROOT / "pages/3_🗺️_Visor_y_Descargas.py").read_text(encoding="utf-8")
    # Verificar que el contador ZIP es acumulado fuera del bucle y existe límite sin compresión y de entidades
    assert "total_bytes_leidos = 0" in src
    assert "max_raw_upload_bytes = 50 * 1024 * 1024" in src
    assert "if len(gdf) > 25000:" in src
    # Verificar xmlEsc escapa comillas dobles y simples globalmente
    assert """.replace(/"/g, '&quot;')""" in src
    assert """.replace(/'/g, '&#39;')""" in src


def test_word_no_filtra_cifra_fija_19_116755_cuando_veas_es_none(tmp_path):
    plantilla = ROOT / "assets" / "PLANTILLA_V3.1.docx"
    origen = tmp_path / "origen.docx"
    estandarizado = tmp_path / "estandarizado.docx"

    doc_in = Document(str(plantilla))
    doc_in.add_paragraph("GENERALIDADES")
    doc_in.add_paragraph("Bombeo (B)")
    doc_in.add_paragraph("Texto previo de bombeo.")
    doc_in.add_paragraph("Volumen de extracción de aguas subterráneas (VEAS)")
    doc_in.add_paragraph(
        "El volumen anual de extracción, de acuerdo con los valores proporcionados, es de 19.116755 hm3/año."
    )
    doc_in.add_paragraph("Disponibilidad media anual de agua subterránea (DMA)")
    doc_in.save(origen)

    ejecutar_estandarizacion_v31(str(plantilla), str(origen), str(estandarizado))
    msg = modificar_censo_y_bombeo(
        str(estandarizado),
        "Se contabilizaron 12 aprovechamientos.",
        "El volumen de bombeo es 1.5 hm³/año.",
        veas_val=None,
    )
    assert "❌" not in msg
    doc_out = Document(str(estandarizado))
    texto = "\n".join(p.text for p in doc_out.paragraphs)
    assert "19.116755" not in texto
    assert "53,087" not in texto
    assert "Se contabilizaron 12 aprovechamientos." in texto


def test_kriging_power_utm_scale_calibrada():
    from core.piezo_kriging import resolver_malla_kriging

    src = (ROOT / "pages/6_📉_Red_Piezometrica.py").read_text(encoding="utf-8")
    assert "${{radio_km}}" not in src
    assert 'st.session_state["_pending_sel_krig_modelo"] = modelo_optimo_sugerido' in src
    assert 'st.session_state["sel_krig_param_box"] = _pending_mod' in src

    df = pd.DataFrame(
        {
            "Pozo": [f"P{i}" for i in range(6)],
            "Longitud": [-102.30, -102.25, -102.20, -102.32, -102.18, -102.27],
            "Latitud": [21.85, 21.90, 21.95, 21.92, 21.88, 21.96],
            "Nivel": [1800.0, 1795.0, 1790.0, 1798.0, 1792.0, 1788.0],
        }
    )
    X, Y, Z, _, _, _, props, _, _, smooth_lags, theo_semi = resolver_malla_kriging(
        df, "Nivel", "Raíz Cuadrada (square root)", bounds_limite=(-102.35, 21.82, -102.15, 21.98), resolucion=15
    )
    assert X is not None and np.all(np.isfinite(Z))
    # La semivarianza teórica ajustada debe mantenerse del mismo orden que var_z (~17), no ~1e6
    assert float(np.max(theo_semi)) < 500.0, f"Escala descalibrada: max theo_semi={np.max(theo_semi)}"
    r2_val = float(props["Determination (R²)"])
    assert r2_val > -5.0, f"R² descalibrado por escala UTM: {r2_val}"


def test_sgm_extractor_rechaza_error_y_geometria_degenerada():
    assert esri_geom_a_shapely({"paths": [[[1.0, 2.0]]]}) is None
    assert _parse_features({"error": {"code": 500, "message": "Timeout"}}) is None

