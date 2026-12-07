# -*- coding: utf-8 -*-
"""Pruebas de Fase 15: st.iframe único, MapLibre/D3 unificados, core/ia_groq.py y core/visor_export.py."""

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd
from shapely.geometry import Polygon

from core import hidrogeoquimica as hg
from core import ia_groq
from core import maplibre_builder as mlb
from core.hidro_d3_diagrams import (
    generar_diagrama_piper_d3,
    generar_diagrama_stiff_d3,
)
from core.hidrogeoquimica import mapear_dataframe_hidroquimico, procesar_muestras_hidroquimicas
from core.visor_export import _kml_cdata, exportar_acuifero_a_kmz

ROOT = Path(__file__).resolve().parent.parent


def test_cero_components_html_directo_y_maplibre_unificado():
    for page_py in (ROOT / "pages").glob("*.py"):
        src = page_py.read_text(encoding="utf-8")
        assert "components.html(" not in src, f"Sigue components.html en {page_py.name}"
        assert "_components.html(" not in src, f"Sigue _components.html en {page_py.name}"

    with patch.object(mlb.st, "iframe", MagicMock()) as mock_iframe:
        mlb.renderizar_html_iframe("<div>ok</div>", height=500)
        mock_iframe.assert_called_once_with("<div>ok</div>", height=500)

    src_p5 = (ROOT / "pages/5_🗺️_Geovisor_Vulnerabilidad.py").read_text(encoding="utf-8")
    assert "MAPLIBRE_JS_ESCAPE" in src_p5
    assert "MAPLIBRE_CORE_CSS" in src_p5
    assert "escHtml(m.nombre)" in src_p5

    src_p7 = (ROOT / "pages/7_🧊_Modelo_Conceptual.py").read_text(encoding="utf-8")
    assert "MAPLIBRE_JS_ESCAPE" in src_p7
    assert "MAPLIBRE_CORE_ASSETS" in src_p7

    for rel in ("pages/6_📉_Red_Piezometrica.py", "pages/8_🧪_Hidrogeoquimica.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "MAPLIBRE_FULLSCREEN_CTRL_JS" in src
        assert "CustomFullscreenControl" not in src


def test_ia_groq_unificado_sin_modelo_legado():
    src_p3 = (ROOT / "pages/3_🗺️_Visor_y_Descargas.py").read_text(encoding="utf-8")
    assert "llama3-8b-8192" not in src_p3
    assert "crear_cliente_groq" in src_p3

    mock_cli = MagicMock()
    mock_cli.models.list.return_value = SimpleNamespace(
        data=[
            SimpleNamespace(id="whisper-large-v3"),
            SimpleNamespace(id="llama-3.1-8b-instant"),
            SimpleNamespace(id="llama-3.3-70b-versatile"),
        ]
    )
    modelo = ia_groq.obtener_modelo_activo_groq("k_test", preferencia="analista", cliente=mock_cli)
    assert modelo == "llama-3.3-70b-versatile"

    mock_cli_fail = MagicMock()
    mock_cli_fail.models.list.side_effect = RuntimeError("sin red")
    assert ia_groq.obtener_modelo_activo_groq("k_test", preferencia="rapido", cliente=mock_cli_fail) == ia_groq.FALLBACK_MODELO_RAPIDO
    assert ia_groq.DEFAULT_GROQ_TIMEOUT == 30.0


def test_visor_export_kmz_puro_sin_streamlit():
    poly = Polygon([(-102.5, 21.8), (-102.2, 21.8), (-102.2, 22.0), (-102.5, 22.0), (-102.5, 21.8)])
    datos_ac = pd.Series({"CLV_ACUI": "0101", "NOM_ACUI": "VALLE DE AGUASCALIENTES", "geometry": poly})
    marcadores = [{"nombre": "Pozo QuerÃ©taro ]]> 1", "tipo": "Pozo existente", "lat": 21.9, "lon": -102.3}]
    capas_usr = [
        {
            "nombre": "Polígono Usuario",
            "color": "#9f2241",
            "opacidad": 0.3,
            "geojson": {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {"nombre": "Zona Demo"},
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": [[[-102.4, 21.85], [-102.3, 21.85], [-102.3, 21.95], [-102.4, 21.95], [-102.4, 21.85]]],
                        },
                    }
                ],
            },
        }
    ]
    kmz_bytes = exportar_acuifero_a_kmz(
        "0101",
        "VALLE DE AGUASCALIENTES",
        datos_ac,
        [],
        {},
        marcadores,
        capas_usuario=capas_usr,
    )
    with zipfile.ZipFile(io.BytesIO(kmz_bytes), "r") as zf:
        assert "doc.kml" in zf.namelist()
        kml = zf.read("doc.kml").decode("utf-8")
        assert "Querétaro" in kml
        assert "]]&gt;" in kml
        assert "Zona Demo" in kml
    assert _kml_cdata("a]]>b") == "<![CDATA[a]]]]><![CDATA[>b]]>"


def test_hidrogeoquimica_sin_puentes_y_d3_unificado():
    for fn_name in (
        "generar_diagrama_piper_d3",
        "generar_diagrama_stiff_d3",
        "generar_diagrama_schoeller_d3",
        "generar_diagrama_wilcox_d3",
        "generar_diagrama_riverside_d3",
        "generar_diagrama_gibbs_d3",
    ):
        assert not hasattr(hg, fn_name), f"Aún existe puente redundante {fn_name} en core/hidrogeoquimica.py"

    df_raw = pd.DataFrame(
        [
            {
                "ID": "P-01</script>",
                "pH": 7.4,
                "CE": 650.0,
                "SDT": 420.0,
                "CA": 45.0,
                "MG": 14.0,
                "NA": 32.0,
                "K": 3.5,
                "HCO3": 155.0,
                "SO4": 42.0,
                "CL": 28.0,
            }
        ]
    )
    proc = procesar_muestras_hidroquimicas(mapear_dataframe_hidroquimico(df_raw))
    html_piper = generar_diagrama_piper_d3(proc)
    html_stiff = generar_diagrama_stiff_d3(proc)
    assert "_descargarTextoBlob" in html_piper and "_rasterizarSvgAPng" in html_piper
    assert "_descargarTextoBlob" in html_stiff and "_rasterizarSvgAPng" in html_stiff
    assert "P-01</script>" not in html_piper
