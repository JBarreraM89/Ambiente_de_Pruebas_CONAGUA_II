# -*- coding: utf-8 -*-
"""Pruebas de Fase 13: PMTiles Cloud-ready, watchdog/estado, seguridad Drive/SQL/CSV y config.py."""

import ast
import os
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import duckdb
import pandas as pd
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

from core import config as cfg
from core import estandarizador_acuiferos as est
from core.drive_api import (
    buscar_metadatos_drive,
    descargar_json_crudo_rapido,
    guardar_balance_drive,
)
from core.hidrogeoquimica import generar_reporte_excel_hidrogeoquimico
from core.maplibre_builder import MAPLIBRE_PMTILES_RESOLVER_JS
from core.pmtiles_server import (
    _es_entorno_cloud,
    _resolver_ruta_pmtiles,
    obtener_url_pmtiles,
)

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


def test_pmtiles_cloud_sin_repo_externo_y_solo_static(tmp_path):
    src_pmt = (ROOT / "core/pmtiles_server.py").read_text(encoding="utf-8")
    assert "JBarreraM89" not in src_pmt

    # /mount/src debe detectarse como entorno Cloud y retornar ./app/static/...
    with patch("core.pmtiles_server.os.path.exists", side_effect=lambda p: p == "/mount/src"), \
         patch("core.pmtiles_server._leer_config_url", return_value=""):
        assert _es_entorno_cloud() is True
        url = obtener_url_pmtiles(nombre_archivo="vulnerabilidad_nacional.pmtiles")
        assert url == "./app/static/vulnerabilidad_nacional.pmtiles"

    # _resolver_ruta_pmtiles solo debe servir static/, nunca data/
    (tmp_path / "static").mkdir()
    (tmp_path / "data").mkdir()
    (tmp_path / "static" / "solo_static.pmtiles").write_bytes(b"ok")
    (tmp_path / "data" / "solo_data.pmtiles").write_bytes(b"secret")
    with patch("core.pmtiles_server._PROJECT_ROOT", str(tmp_path)):
        assert _resolver_ruta_pmtiles("/solo_static.pmtiles") is not None
        assert _resolver_ruta_pmtiles("/solo_data.pmtiles") is None

    # Helper resolvePmtilesUrl cableado en los 4 visores MapLibre
    assert "function resolvePmtilesUrl" in MAPLIBRE_PMTILES_RESOLVER_JS
    for rel in [
        "pages/5_🗺️_Geovisor_Vulnerabilidad.py",
        "pages/6_📉_Red_Piezometrica.py",
        "pages/7_🧊_Modelo_Conceptual.py",
        "pages/8_🧪_Hidrogeoquimica.py",
    ]:
        txt = (ROOT / rel).read_text(encoding="utf-8")
        assert "MAPLIBRE_PMTILES_RESOLVER_JS" in txt, rel
        assert "resolvePmtilesUrl(" in txt, rel


def test_drive_api_valida_https_file_id_y_carpeta_raiz():
    # Rechazar URL http:// o dominio ajeno a Google Apps Script
    for url_bad in ["http://script.google.com/macros/s/abc/exec", "https://evil.example.com/exec"]:
        with patch("core.drive_api.obtener_servicio_drive", return_value=(MagicMock(), MagicMock())), \
             patch("core.drive_api._config_drive", return_value={"url_apps_script": url_bad, "apps_script_token": "tok"}), \
             patch("core.drive_api.obtener_id_carpeta_csvs", return_value="csvs_1"), \
             patch("core.drive_api.requests.post") as mock_post:
            assert guardar_balance_drive("0101", "Prueba", {"x": 1}, "26") is False
            mock_post.assert_not_called()

    # Rechazar file_id con path traversal o parámetros
    for fid_bad in ["../../etc/passwd", "abc/def", "123?alt=json", ""]:
        with patch("core.drive_api.requests.get") as mock_get:
            assert descargar_json_crudo_rapido(fid_bad, "tok") is None
            mock_get.assert_not_called()

    # buscar_metadatos_drive con id_carpeta_raiz debe filtrar archivos fuera de subcarpetas CSVS de esa raíz
    mock_srv = MagicMock()
    mock_srv.files.return_value.list.return_value.execute.side_effect = [
        {"files": [{"id": "ac_1"}]},
        {"files": [{"id": "csvs_1", "parents": ["ac_1"]}, {"id": "csvs_ajeno", "parents": ["otro_root"]}]},
        {
            "files": [
                {"id": "f_ok", "name": "0101_OK_B26.json", "parents": ["csvs_1"]},
                {"id": "f_fuera", "name": "9999_AJENO_B26.json", "parents": ["csvs_ajeno"]},
            ]
        },
    ]
    with patch("core.drive_api.obtener_servicio_drive", return_value=(mock_srv, MagicMock())):
        res = buscar_metadatos_drive(2026, id_carpeta_raiz="root_oficial")
        assert [r["id"] for r in res] == ["f_ok"]


def test_analista_sql_quita_comentarios_y_bloquea_cartesiano():
    validar_sql = _load_func_from_page(
        "pages/4_🤖_Analista_Virtual.py",
        "_validar_sql_solo_lectura",
        {"re": re},
    )

    ok, sql_limpio, err = validar_sql("SELECT COUNT(*) AS total FROM df_maestro -- comentario final")
    assert ok and err == ""
    assert "--" not in sql_limpio

    con = duckdb.connect(":memory:")
    con.register("df_maestro", pd.DataFrame({"Acuifero": ["A", "B"]}))
    out = con.execute(f"SELECT * FROM ({sql_limpio}) AS _conagua_q LIMIT 1000").df()
    con.close()
    assert int(out.iloc[0]["total"]) == 2

    for q_cart in [
        "SELECT * FROM df_maestro CROSS JOIN df_maestro",
        "SELECT * FROM df_maestro a, df_maestro b",
    ]:
        ok_bad, _, _ = validar_sql(q_cart)
        assert not ok_bad, q_cart

    src_p4 = (ROOT / "pages/4_🤖_Analista_Virtual.py").read_text(encoding="utf-8")
    assert "PRAGMA memory_limit='256MB'" in src_p4


def test_reporte_anual_y_exportaciones_neutralizan_traversal_y_formulas(tmp_path):
    src_p2 = (ROOT / "pages/2_📊_Reporte_Anual.py").read_text(encoding="utf-8")
    assert "is_relative_to(" in src_p2
    assert "z.write(ruta_ind, arcname=arc_name)" in src_p2
    assert "finally:" in src_p2

    # Verificar neutralización CSV en pages/6 preservando números negativos
    sanear_df_csv = _load_func_from_page(
        "pages/6_📉_Red_Piezometrica.py",
        "_sanear_df_csv",
        {"pd": pd, "_RE_CSV_NUM_NEG": re.compile(r"^\s*-\d+(?:[.,]\d+)?\s*$")},
    )
    df_in = pd.DataFrame([{"Pozo": "=CMD|'/C calc'!A0", "Obs": "-1+1", "Lon": "-102.291"}])
    df_out = sanear_df_csv(df_in)
    assert df_out.loc[0, "Pozo"].startswith("'=CMD")
    assert df_out.loc[0, "Obs"].startswith("'-1+1")
    assert df_out.loc[0, "Lon"] == "-102.291"

    # Verificar neutralización Excel en core/hidrogeoquimica.py
    df_hid = pd.DataFrame([
        {
            "Muestra": "@SUM(1,1)",
            "Tipo_Fuente": "+1+1",
            "Apta_Piper": True,
            "Iones_Faltantes": "",
            "Facies_Piper": "Cálcica",
            "Cuadrante_Piper": "I",
            "CBE_pct": 1.2,
            "CBE_Calidad": "Aceptable",
        }
    ])
    xlsx_bytes = generar_reporte_excel_hidrogeoquimico(df_hid)
    xlsx_path = tmp_path / "hidro_seguro.xlsx"
    xlsx_path.write_bytes(xlsx_bytes)
    wb = load_workbook(xlsx_path)
    ws = wb["Resultados_Completos"]
    vals = [cell.value for cell in ws[2]]
    assert vals[0] == "'@SUM(1,1)"
    assert vals[1] == "'+1+1"


def test_config_sin_cifras_fijas_y_watchdog_aislado():
    txt_rep = " ".join(" ".join(v) for v in cfg.TEXTOS_REEMPLAZO.values())
    assert "53,087 aprovechamientos" not in txt_rep
    assert "5,127.1 hm3/año" not in txt_rep
    assert "19.116755" not in txt_rep
    assert cfg.MAPA_ADN["SUBTITULOS"].count("Situación Administrativa del Acuífero") == 0
    assert est.TEXTOS_REEMPLAZO is cfg.TEXTOS_REEMPLAZO

    src_app = (ROOT / "app.py").read_text(encoding="utf-8")
    assert '"df_",' not in src_app
    assert '"df_hidro_raw"' in src_app
    assert '"puntos_recien_cargados"' in src_app
    assert '"lista_marcadores_mc"' in src_app

    src_p7 = (ROOT / "pages/7_🧊_Modelo_Conceptual.py").read_text(encoding="utf-8")
    assert "shapely.from_wkb(shapely.to_wkb(datos_ac.geometry))" in src_p7
    assert "shapely.from_wkb(shapely.to_wkb(geom_consulta))" in src_p7

    # Verificar que pages/6 limpia poligono_personalizado al cambiar de acuífero y ya no contiene piezo_local_
    src_p6 = (ROOT / "pages/6_📉_Red_Piezometrica.py").read_text(encoding="utf-8")
    assert "def _limpiar_estado_acuifero_piezo" in src_p6
    assert "piezo_local_" not in src_p6


def test_apptest_red_piezometrica_sin_mediciones_sin_fstring_roto(tmp_path, monkeypatch):
    monkeypatch.setenv("CONAGUA_TEMP_DIR", str(tmp_path / "temp_balances_oficial"))
    prev_cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        at = AppTest.from_file(str(ROOT / "pages/6_📉_Red_Piezometrica.py"), default_timeout=60)
        at.session_state["clave_piezo"] = "2904"
        at.session_state["nombre_piezo"] = "EMILIANO ZAPATA"
        at.session_state["area_total_piezo"] = 266.6
        at.run()
        assert not at.exception
        rendered_md = "\n".join(m.value for m in at.markdown)
        assert "{html.escape" not in rendered_md
        assert "2904 - EMILIANO ZAPATA" in rendered_md
        assert "Mediciones Locales de Campo" not in rendered_md
    finally:
        os.chdir(prev_cwd)
