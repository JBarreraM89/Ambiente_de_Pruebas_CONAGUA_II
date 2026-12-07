import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parent.parent
TARGETS = [ROOT / "app.py", *sorted((ROOT / "pages").glob("[1-8]_*.py"))]


@pytest.mark.parametrize("script_path", TARGETS, ids=[p.name for p in TARGETS])
def test_pagina_carga_sin_excepciones(script_path: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CONAGUA_TEMP_DIR", str(tmp_path / "temp_balances_oficial"))
    prev_cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        at = AppTest.from_file(str(script_path), default_timeout=45)
        at.run()
        assert not at.exception, f"Excepción en {script_path.name}: {[e.value for e in at.exception]}"
    finally:
        os.chdir(prev_cwd)
