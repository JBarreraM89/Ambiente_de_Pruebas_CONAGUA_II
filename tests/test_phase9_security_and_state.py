# -*- coding: utf-8 -*-
"""Pruebas de regresión de Fase 9: XSS </script>, bypass SQL '"..."', watchdog y Drive/PMTiles."""

import ast
import http.server
import re
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from pathlib import Path

import pandas as pd

from core.drive_api import (
    _guardado_exitoso,
    guardar_balance_drive,
    listar_balances_json,
    obtener_id_carpeta_csvs,
    _cache_carpetas,
)
from core.hidro_d3_diagrams import generar_diagrama_piper_d3
from core.maplibre_builder import dumps_seguro, json_seguro
from core.pmtiles_server import (
    _es_servidor_pmtiles_propio,
    asegurar_servidor_pmtiles,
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


def test_json_seguro_y_piper_neutralizan_cierre_script():
    payload = {"Muestra": "</script><script>alert('xss')</script><!--"}
    seguro = dumps_seguro(payload)
    assert "</script>" not in seguro
    assert "<\\/script>" in seguro
    assert "<!--" not in seguro

    df = pd.DataFrame([
        {
            "Muestra": "P-01</script><script>alert(1)</script>",
            "Facies_Piper": "Bicarbonatada Cálcica",
            "Apta_Piper": True,
            "pct_Ca": 50.0,
            "pct_Mg": 25.0,
            "pct_Na_K": 25.0,
            "pct_HCO3_CO3": 60.0,
            "pct_SO4": 20.0,
            "pct_Cl": 20.0,
            "SDT_mg_L": 320.0,
            "CE_uS_cm": 500.0,
        }
    ])
    html_out = generar_diagrama_piper_d3(df, muestra_aislada="M</script>")
    assert "</script><script>alert(1)" not in html_out
    assert "M<\\/script>" in html_out
    assert json_seguro("a\u2028b\u2029c") == "a\\u2028b\\u2029c"


def test_pages_6_y_8_usan_dumps_seguro_en_script():
    src_p6 = (ROOT / "pages/6_📉_Red_Piezometrica.py").read_text(encoding="utf-8")
    src_p8 = (ROOT / "pages/8_🧪_Hidrogeoquimica.py").read_text(encoding="utf-8")
    assert "dumps_seguro" in src_p6 and "json_seguro" in src_p6
    assert "geojson_pozos_str = dumps_seguro" in src_p6
    assert "geojson_add_str = dumps_seguro" in src_p6
    assert "geojson_muestras_str = dumps_seguro" in src_p8
    assert "geojson_poly_str = dumps_seguro" in src_p8


def test_duckdb_bloquea_bypass_comillas_dobles_y_catalogos():
    validar_sql = _load_func_from_page(
        "pages/4_🤖_Analista_Virtual.py",
        "_validar_sql_solo_lectura",
        {"re": re},
    )

    for q_bad in [
        'SELECT * FROM "duckdb_tables"()',
        'SELECT * FROM "main"."duckdb_secrets"()',
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM pg_catalog.pg_tables",
        'SELECT * FROM "pg_read_file"(\'.streamlit/secrets.toml\')',
    ]:
        ok, _, _ = validar_sql(q_bad)
        assert not ok, f"Debió bloquearse: {q_bad}"

    ok_valid, _, err = validar_sql(
        'SELECT "Acuifero", COUNT(*) AS total FROM df_maestro GROUP BY "Acuifero"'
    )
    assert ok_valid and err == ""


def test_analista_historial_acotado_en_todas_las_ramas():
    fake_st = SimpleNamespace(session_state=SimpleNamespace(ui_history_groq=[]))
    agregar_hist = _load_func_from_page(
        "pages/4_🤖_Analista_Virtual.py",
        "_agregar_historial_ia",
        {"st": fake_st},
    )
    for i in range(25):
        agregar_hist({"role": "assistant", "content": f"msg {i}", "figura": object(), "dataframe": [i]})

    hist = fake_st.session_state.ui_history_groq
    assert len(hist) == 20
    assert hist[0]["content"] == "msg 5"
    assert all("figura" not in m and "dataframe" not in m for m in hist[:-6])
    assert "figura" in hist[-1] and "dataframe" in hist[-1]

    src_p4 = (ROOT / "pages/4_🤖_Analista_Virtual.py").read_text(encoding="utf-8")
    assert src_p4.count("_agregar_historial_ia(") >= 4
    assert "timeout=30.0" in src_p4
    assert "ttl=3600" in src_p4


def test_app_watchdog_limpia_firmas_acumulados_historial_y_zip(tmp_path):
    zip_dummy = tmp_path / "cierre.zip"
    zip_dummy.write_bytes(b"PK\x05\x06")

    src = (ROOT / "app.py").read_text(encoding="utf-8")
    tree = ast.parse(src, filename="app.py")
    if_idx, if_node = next(
        (idx, n) for idx, n in enumerate(tree.body)
        if isinstance(n, ast.If)
        and isinstance(n.test, ast.Compare)
        and "_pagina_previa" in ast.unparse(n.test)
    )
    watchdog_nodes = tree.body[max(0, if_idx - 2):if_idx + 1]
    mod = ast.Module(body=watchdog_nodes, type_ignores=[])

    import gc
    import os

    session = {
        "_pagina_previa": "otra",
        "df_hidro_raw": pd.DataFrame({"a": [1]}),
        "hidro_ultimo_archivo_sig": ("id1", "lab.csv", 123),
        "es_demostracion_hidro": True,
        "eh_acumulado": 42.5,
        "eas_acumulado": 3.0,
        "last_clave_cache": "0101",
        "editor_reactivo_eh_0101": {"edited_rows": {}},
        "ruta_zip_generado": str(zip_dummy),
        "ui_history_groq": [{"role": "assistant", "content": "x", "figura": object()} for _ in range(24)],
    }
    fake_st = SimpleNamespace(session_state=session)
    fake_page = SimpleNamespace(url_path="sig", title="SIG")
    exec(
        compile(mod, filename="app.py", mode="exec"),
        {"st": fake_st, "pagina_actual": fake_page, "gc": gc, "os": os},
    )

    assert "df_hidro_raw" not in session
    assert "hidro_ultimo_archivo_sig" not in session
    assert "es_demostracion_hidro" not in session
    assert "eh_acumulado" not in session
    assert "last_clave_cache" not in session
    assert "editor_reactivo_eh_0101" not in session
    assert "ruta_zip_generado" not in session
    assert not zip_dummy.exists()
    assert len(session["ui_history_groq"]) == 20
    assert "figura" not in session["ui_history_groq"][0]


def test_drive_api_validacion_estricta_token_clave_y_paginacion():
    class Resp:
        def __init__(self, status_code, text="", json_data=None):
            self.status_code = status_code
            self.text = text
            self._json = json_data

        def json(self):
            if self._json is None:
                raise ValueError("not json")
            return self._json

    assert _guardado_exitoso(Resp(200, json_data={"ok": True})) is True
    assert _guardado_exitoso(Resp(200, json_data={"ok": False})) is False
    assert _guardado_exitoso(Resp(200, text="Guardado exitosamente")) is True
    assert _guardado_exitoso(Resp(200, text="No se guardó exitosamente")) is False
    assert _guardado_exitoso(Resp(200, text="Error: no procesado exitosamente")) is False
    assert _guardado_exitoso(Resp(500, text="Guardado exitosamente")) is False

    # Sin apps_script_token debe bloquear escritura por defecto
    with patch("core.drive_api.obtener_servicio_drive", return_value=(MagicMock(), MagicMock())), \
         patch("core.drive_api._config_drive", return_value={"url_apps_script": "https://script.example/exec"}), \
         patch("core.drive_api.obtener_id_carpeta_csvs", return_value="folder_csvs"), \
         patch("core.drive_api.requests.post") as mock_post:
        assert guardar_balance_drive("0101", "Prueba", {"a": 1}, "26") is False
        mock_post.assert_not_called()

    # Normalización de clave '101.0' -> '0101'
    _cache_carpetas.clear()
    srv = MagicMock()
    srv.files.return_value.list.return_value.execute.side_effect = [
        {"files": [{"id": "acq_1", "name": "0101_VALLE"}]},
        {"files": [{"id": "csv_1", "name": "CSVS"}]},
    ]
    with patch("core.drive_api._id_carpeta_raiz", return_value="root_id"):
        assert obtener_id_carpeta_csvs(srv, "101.0") == "csv_1"

    # Paginación en listar_balances_json
    srv_pag = MagicMock()
    srv_pag.files.return_value.list.return_value.execute.side_effect = [
        {"files": [{"id": "1", "name": "a.json"}], "nextPageToken": "tok2"},
        {"files": [{"id": "2", "name": "b.json"}]},
    ]
    with patch("core.drive_api.obtener_servicio_drive", return_value=(srv_pag, MagicMock())), \
         patch("core.drive_api.obtener_id_carpeta_csvs", return_value="csv_1"):
        res = listar_balances_json("0101")
        assert [r["id"] for r in res] == ["1", "2"]


def test_pmtiles_server_distingue_puerto_ajeno_y_fallback():
    class DummyHandler(http.server.BaseHTTPRequestHandler):
        def do_OPTIONS(self):
            self.send_response(200)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    srv_ajeno = http.server.ThreadingHTTPServer(("127.0.0.1", 0), DummyHandler)
    port_ajeno = srv_ajeno.server_address[1]
    t = threading.Thread(target=srv_ajeno.serve_forever, daemon=True)
    t.start()
    try:
        assert _es_servidor_pmtiles_propio(port_ajeno, "127.0.0.1") is False
        with patch("core.pmtiles_server._is_port_in_use", return_value=True), \
             patch("core.pmtiles_server._es_servidor_pmtiles_propio", return_value=False):
            assert asegurar_servidor_pmtiles(port=port_ajeno, host="127.0.0.1") == "./app/static"
    finally:
        srv_ajeno.shutdown()
        srv_ajeno.server_close()
