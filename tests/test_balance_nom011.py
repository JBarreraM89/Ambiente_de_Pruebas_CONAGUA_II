import math
import numpy as np
import pandas as pd

from core.balance_nom011 import (
    calcular_componentes_nom011,
    calcular_dvs_vectorizado,
    calcular_etr_vectorizado,
    calcular_flujo_vectorizado,
)


def test_calcular_flujo_vectorizado_y_nan():
    df_in = pd.DataFrame(
        [
            {"Celda": "E1", "Longitud B [m]": 1000.0, "Ancho a [m]": 500.0, "h2-h1 [m]": 10.0, "Transmisividad T [m²/s]": 0.002},
            {"Celda": "E2", "Longitud B [m]": 1000.0, "Ancho a [m]": np.nan, "h2-h1 [m]": 5.0, "Transmisividad T [m²/s]": 0.001},
        ]
    )
    out = calcular_flujo_vectorizado(df_in)
    assert math.isclose(float(out.loc[0, "Gradiente i"]), 0.02, rel_tol=1e-6)
    assert math.isclose(float(out.loc[0, "Caudal Q [m³/s]"]), 0.04, rel_tol=1e-6)
    assert math.isclose(float(out.loc[0, "Volumen [hm³/año]"]), 0.04 * 31.536, rel_tol=1e-6)
    assert pd.isna(out.loc[1, "Volumen [hm³/año]"])


def test_calcular_flujo_preservar_volumen_historico():
    df_hist = pd.DataFrame(
        [
            {"Celda": "H1", "Longitud B [m]": 0.0, "Ancho a [m]": 0.0, "h2-h1 [m]": 0.0, "Transmisividad T [m²/s]": 0.0, "Volumen [hm³/año]": 12.4}
        ]
    )
    out = calcular_flujo_vectorizado(df_hist, cols_salida=["Celda", "Volumen [hm³/año]"], preservar_volumen_existente=True)
    assert list(out.columns) == ["Celda", "Volumen [hm³/año]"]
    assert math.isclose(float(out.loc[0, "Volumen [hm³/año]"]), 12.4, rel_tol=1e-6)


def test_calcular_etr_y_dvs_vectorizado():
    df_etr = pd.DataFrame(
        [
            {"Polígono / Zona": "Z1", "Límite Sup [m]": 1.0, "Límite Inf [m]": 3.0, "Área [km²]": 10.0, "Lámina ETR [m]": 0.5},
            {"Polígono / Zona": "Z2", "Límite Sup [m]": 8.0, "Límite Inf [m]": np.nan, "Área [km²]": 10.0, "Lámina ETR [m]": 0.5},
        ]
    )
    out_etr = calcular_etr_vectorizado(df_etr, pme=5.0)
    # PM = 2.0, %ETR = (5-2)/5 * 100 = 60%, Vol = 10 * 0.5 * 0.6 = 3.0
    assert math.isclose(float(out_etr.loc[0, "Prof. Media (PM) [m]"]), 2.0, rel_tol=1e-6)
    assert math.isclose(float(out_etr.loc[0, "% ETR"]), 60.0, rel_tol=1e-6)
    assert math.isclose(float(out_etr.loc[0, "Volumen [hm³/año]"]), 3.0, rel_tol=1e-6)
    # PM = 8.0 > PME=5.0 -> 0% ETR
    assert math.isclose(float(out_etr.loc[1, "% ETR"]), 0.0, abs_tol=1e-9)

    df_dvs = pd.DataFrame(
        [{"Polígono / Rango": "R1", "Límite 1 [m]": -2.0, "Límite 2 [m]": np.nan, "Área [km²]": 20.0, "Sy": 0.05}]
    )
    out_dvs = calcular_dvs_vectorizado(df_dvs)
    assert math.isclose(float(out_dvs.loc[0, "Evolución Media [m]"]), -2.0, rel_tol=1e-6)
    assert math.isclose(float(out_dvs.loc[0, "Volumen Parcial [hm³]"]), -2.0, rel_tol=1e-6)


def test_calcular_componentes_nom011():
    res = calcular_componentes_nom011(
        bombeo=20.0,
        etr=3.0,
        sh=2.0,
        ssb=0.0,
        dfb=1.0,
        dm=0.0,
        dvs=-4.0,
        eh=5.0,
        eas=0.0,
        rr=1.0,
        pct_dnc_etr=50.0,
        pct_dnc_sh=100.0,
        pct_ri=10.0,
        veas=18.5,
    )
    # Rv = 20+3+2+0+1+0+(-4) - 5 - 0 - 1 = 16.0
    assert res["rv"] == 16.0
    assert res["ri"] == 1.6
    # DNC = 3*0.5 + 2*1.0 = 3.5
    assert res["dnc_total"] == 3.5
    # R = 1 + 5 + 16 = 22.0; S = 20+2+3+0+1+0 = 26.0
    assert res["recarga_total"] == 22.0
    assert res["descarga_total"] == 26.0
    # DMA = 22.0 - 3.5 - 18.5 = 0.0
    assert res["disponibilidad"] == 0.0
