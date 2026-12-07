import shutil
from pathlib import Path

import pandas as pd
from docx import Document

from core import config as cfg
from core import estandarizador_acuiferos as est
from core.generador_word import inyectar_todo_en_word

ROOT = Path(__file__).resolve().parent.parent


def test_constantes_compartidas_sin_divergencia():
    assert est.MAPA_ADN is cfg.MAPA_ADN
    assert est.ADN_NORMALIZADO is cfg.ADN_NORMALIZADO
    assert est.VARIABLES_BALANCE is cfg.VARIABLES_BALANCE
    assert est.TEXTOS_REEMPLAZO is cfg.TEXTOS_REEMPLAZO
    for k, v in cfg.CORRECCIONES_TITULOS.items():
        assert est.CORRECCIONES_TITULOS[k] == v
    assert est.CORRECCIONES_TITULOS["HIDROLOGÍA SUPERFICIAL"] == "Hidrografía"
    assert (
        est.CORRECCIONES_TITULOS["CENSO DE APROVECHAMIENTOS E HIDROMETRÍA DEL BOMBEO"]
        == "CENSO DE APROVECHAMIENTOS E HIDROMETRÍA"
    )


def test_inyectar_todo_en_word_unico_pase(tmp_path):
    plantilla = ROOT / "assets" / "PLANTILLA_V3.1.docx"
    assert plantilla.exists()
    destino = tmp_path / "acuifero_test.docx"
    shutil.copy2(plantilla, destino)

    doc_seed = Document(str(destino))
    doc_seed.add_paragraph("Tabla 1. Coordenadas de la poligonal del acuífero")
    if "Heading 3" in [s.name for s in doc_seed.styles]:
        doc_seed.add_paragraph("Bombeo", style="Heading 3")
    doc_seed.add_paragraph("Volumen de extracción de aguas subterráneas")
    doc_seed.add_paragraph("Disponibilidad media anual")
    doc_seed.save(destino)

    df_v = pd.DataFrame(
        {
            "ID_ACUIFERO": ["0101", "0101"],
            "VERTICE": [1, 2],
            "LONG_G": [102, 102],
            "LONG_M": [15, 16],
            "LONG_S": [10.0, 20.0],
            "LAT_G": [21, 21],
            "LAT_M": [50, 51],
            "LAT_S": [5.0, 15.0],
            "OBSERVACIONES": ["", ""],
        }
    )
    msgs = inyectar_todo_en_word(
        str(destino),
        "0101",
        df_vertices=df_v,
        p_aprov="Se contabilizaron 100 aprovechamientos.",
        p_vol="El volumen de bombeo es 15.0 hm³/año.",
        veas_val=15.0,
    )
    assert len(msgs) == 6
    assert all("❌" not in str(m) for m in msgs)
    doc = Document(str(destino))
    assert len(doc.tables) == 1
    assert "15.000000 hm³/año" in "\n".join(p.text for p in doc.paragraphs)
