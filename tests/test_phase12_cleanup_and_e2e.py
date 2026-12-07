# -*- coding: utf-8 -*-
"""Pruebas de Fase 12: limpieza modular, dependencias Cloud, warnings cero y AppTest post-carga."""

import os
import re
from pathlib import Path

from streamlit.testing.v1 import AppTest

from core.maplibre_builder import (
    MAPLIBRE_9_BASEMAPS_IDS_JS,
    MAPLIBRE_9_BASEMAPS_LAYERS_JS,
    MAPLIBRE_9_BASEMAPS_SOURCES_JS,
    MAPLIBRE_JS_ESCAPE,
)

ROOT = Path(__file__).resolve().parent.parent


def test_codigo_muerto_retirado_y_maplibre_cableado():
    assert not (ROOT / "core" / "geo_web.py").exists()

    src_p6 = (ROOT / "pages/6_📉_Red_Piezometrica.py").read_text(encoding="utf-8")
    assert "def generar_plantilla_excel_piezo" not in src_p6
    assert "def procesar_archivo_piezo_local" not in src_p6
    assert "MAPLIBRE_9_BASEMAPS_SOURCES_JS" in src_p6
    assert "MAPLIBRE_9_BASEMAPS_LAYERS_JS" in src_p6
    assert "MAPLIBRE_9_BASEMAPS_IDS_JS" in src_p6
    assert "MAPLIBRE_JS_ESCAPE" in src_p6

    src_p8 = (ROOT / "pages/8_🧪_Hidrogeoquimica.py").read_text(encoding="utf-8")
    assert "MAPLIBRE_9_BASEMAPS_SOURCES_JS" in src_p8
    assert "MAPLIBRE_9_BASEMAPS_LAYERS_JS" in src_p8
    assert "MAPLIBRE_9_BASEMAPS_IDS_JS" in src_p8
    assert "MAPLIBRE_JS_ESCAPE" in src_p8

    assert "const escH = escHtml;" in MAPLIBRE_JS_ESCAPE
    assert "base-google" in MAPLIBRE_9_BASEMAPS_SOURCES_JS
    assert "base-google-layer" in MAPLIBRE_9_BASEMAPS_LAYERS_JS
    assert "base-light-layer" in MAPLIBRE_9_BASEMAPS_IDS_JS


def test_sin_use_container_width_y_requirements_acotado():
    for page_py in (ROOT / "pages").glob("*.py"):
        assert "use_container_width=" not in page_py.read_text(encoding="utf-8"), page_py.name

    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
    paquetes = [l.strip() for l in reqs if l.strip() and not l.strip().startswith("#")]
    assert "streamlit==1.58.0" in paquetes
    for line in paquetes:
        assert re.search(r"(==|>=)", line), f"Dependencia sin cota de versión: {line}"


def test_apptest_hidrogeoquimica_post_carga_sin_excepciones(tmp_path, monkeypatch):
    monkeypatch.setenv("CONAGUA_TEMP_DIR", str(tmp_path / "temp_balances_oficial"))
    prev_cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        at = AppTest.from_file(str(ROOT / "pages/8_🧪_Hidrogeoquimica.py"), default_timeout=60)
        at.run()
        at.button(key="btn_demo_hidro").click().run()
        assert not at.exception, f"Excepción en Hidrogeoquímica post-carga: {[e.value for e in at.exception]}"
        assert len(at.tabs) >= 6
    finally:
        os.chdir(prev_cwd)


def test_apptest_red_piezometrica_post_carga_sin_excepciones(tmp_path, monkeypatch):
    monkeypatch.setenv("CONAGUA_TEMP_DIR", str(tmp_path / "temp_balances_oficial"))
    prev_cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        at = AppTest.from_file(str(ROOT / "pages/6_📉_Red_Piezometrica.py"), default_timeout=60)
        at.session_state["clave_piezo"] = "0101"
        at.session_state["nombre_piezo"] = "VALLE DE AGUASCALIENTES"
        at.session_state["area_total_piezo"] = 3129.2
        at.run()
        assert not at.exception, f"Excepción en Red Piezométrica post-carga: {[e.value for e in at.exception]}"
        assert len(at.tabs) >= 3
    finally:
        os.chdir(prev_cwd)
