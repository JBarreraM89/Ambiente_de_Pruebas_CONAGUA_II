# -*- coding: utf-8 -*-
"""
Motor unificado de cálculo hidráulico y balance hídrico conforme a NOM-011-CONAGUA-2015.
Compartido por el Generador BAS (pages/1) y el Reporte Anual (pages/2).
"""

import numpy as np
import pandas as pd

SEGUNDOS_POR_ANIO_DARCY = 31.536  # factor de conversión m³/s -> hm³/año (31,536,000 s / 1e6)


def calcular_flujo_vectorizado(df_in, cols_salida=None, preservar_volumen_existente=False):
    """Calcula gradiente hidráulico i, caudal Darcy Q [m³/s] y volumen [hm³/año]."""
    df = pd.DataFrame(df_in).copy()
    if df.empty:
        return pd.DataFrame(columns=list(cols_salida)) if cols_salida else df

    cols_editables = ["Longitud B [m]", "Ancho a [m]", "h2-h1 [m]", "Transmisividad T [m²/s]"]
    for col in cols_editables:
        if col not in df.columns:
            df[col] = np.nan
        else:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    vol_prev = None
    if preservar_volumen_existente and "Volumen [hm³/año]" in df.columns:
        vol_prev = pd.to_numeric(df["Volumen [hm³/año]"], errors="coerce")

    filas_completas = df[cols_editables].notna().all(axis=1)
    df["Gradiente i"] = np.nan
    df["Caudal Q [m³/s]"] = np.nan
    df["Volumen [hm³/año]"] = np.nan

    if filas_completas.any():
        ancho = df.loc[filas_completas, "Ancho a [m]"]
        h2_h1 = df.loc[filas_completas, "h2-h1 [m]"]
        trans = df.loc[filas_completas, "Transmisividad T [m²/s]"]
        long_b = df.loc[filas_completas, "Longitud B [m]"]
        gradiente = np.where(ancho > 0, h2_h1 / ancho, 0.0)
        caudal = trans * gradiente * long_b
        df.loc[filas_completas, "Gradiente i"] = gradiente
        df.loc[filas_completas, "Caudal Q [m³/s]"] = caudal
        df.loc[filas_completas, "Volumen [hm³/año]"] = caudal * SEGUNDOS_POR_ANIO_DARCY

    if vol_prev is not None and bool(vol_prev.notna().any()):
        df["Volumen [hm³/año]"] = vol_prev.fillna(0.0)

    if cols_salida:
        for col in cols_salida:
            if col not in df.columns:
                df[col] = ""
        return df[list(cols_salida)]
    return df


def calcular_etr_vectorizado(df_in, pme, preservar_volumen_existente=False):
    """Calcula evapotranspiración real (ETR) por polígono respecto a profundidad de extinción `pme`."""
    df = pd.DataFrame(df_in).copy()
    if df.empty:
        return df

    for col in ["Límite Sup [m]", "Área [km²]", "Lámina ETR [m]"]:
        df[col] = pd.to_numeric(df[col], errors="coerce") if col in df.columns else np.nan
    df["Límite Inf [m]"] = pd.to_numeric(df["Límite Inf [m]"], errors="coerce") if "Límite Inf [m]" in df.columns else np.nan

    vol_prev = None
    if preservar_volumen_existente and "Volumen [hm³/año]" in df.columns:
        vol_prev = pd.to_numeric(df["Volumen [hm³/año]"], errors="coerce")

    pme_num = pd.to_numeric(pme, errors="coerce")
    pme_val = float(pme_num) if pd.notna(pme_num) else 0.0
    lsup = df["Límite Sup [m]"]
    linf = df["Límite Inf [m]"]
    area_etr = df["Área [km²]"]
    lamina = df["Lámina ETR [m]"]
    filas_completas = df[["Límite Sup [m]", "Área [km²]", "Lámina ETR [m]"]].notna().all(axis=1)

    df["Prof. Media (PM) [m]"] = np.nan
    df["% ETR"] = np.nan
    df["Volumen [hm³/año]"] = np.nan

    if filas_completas.any():
        lsup_c = lsup[filas_completas]
        linf_c = linf[filas_completas]
        pm = np.where(linf_c.isna(), lsup_c, (lsup_c + linf_c) / 2.0)
        pct_etr = np.where((pm < pme_val) & (pme_val > 0), ((pme_val - pm) / pme_val) * 100.0, 0.0)
        vol = area_etr[filas_completas] * lamina[filas_completas] * (pct_etr / 100.0)
        df.loc[filas_completas, "Prof. Media (PM) [m]"] = pm
        df.loc[filas_completas, "% ETR"] = pct_etr
        df.loc[filas_completas, "Volumen [hm³/año]"] = vol

    if vol_prev is not None and bool(vol_prev.notna().any()):
        df["Volumen [hm³/año]"] = vol_prev

    return df


def calcular_dvs_vectorizado(df_in, preservar_volumen_existente=False):
    """Calcula el cambio de almacenamiento ΔV(S) por rango o polígono."""
    df = pd.DataFrame(df_in).copy()
    if df.empty:
        return df

    for col in ["Límite 1 [m]", "Área [km²]", "Sy"]:
        df[col] = pd.to_numeric(df[col], errors="coerce") if col in df.columns else np.nan
    df["Límite 2 [m]"] = pd.to_numeric(df["Límite 2 [m]"], errors="coerce") if "Límite 2 [m]" in df.columns else np.nan

    vol_prev = None
    if preservar_volumen_existente and "Volumen Parcial [hm³]" in df.columns:
        vol_prev = pd.to_numeric(df["Volumen Parcial [hm³]"], errors="coerce")

    l1 = df["Límite 1 [m]"]
    l2 = df["Límite 2 [m]"]
    area = df["Área [km²]"]
    sy = df["Sy"]
    filas_completas = df[["Límite 1 [m]", "Área [km²]", "Sy"]].notna().all(axis=1)

    df["Evolución Media [m]"] = np.nan
    df["Volumen Parcial [hm³]"] = np.nan

    if filas_completas.any():
        ev_media = np.where(l2[filas_completas].isna(), l1[filas_completas], (l1[filas_completas] + l2[filas_completas]) / 2.0)
        vol_parcial = ev_media * area[filas_completas] * sy[filas_completas]
        df.loc[filas_completas, "Evolución Media [m]"] = ev_media
        df.loc[filas_completas, "Volumen Parcial [hm³]"] = vol_parcial

    if vol_prev is not None and bool(vol_prev.notna().any()):
        df["Volumen Parcial [hm³]"] = vol_prev

    return df


def calcular_componentes_nom011(
    *,
    bombeo=0.0,
    etr=0.0,
    sh=0.0,
    ssb=0.0,
    dfb=0.0,
    dm=0.0,
    dvs=0.0,
    eh=0.0,
    eas=0.0,
    rr=0.0,
    pct_dnc_etr=0.0,
    pct_dnc_sh=0.0,
    pct_dnc_ssb=0.0,
    pct_dnc_dfb=0.0,
    pct_dnc_dm=0.0,
    pct_ri=0.0,
    veas=0.0,
    dnc_override=None,
    rv_override=None,
    ri_override=None,
):
    """Homologa componentes a 1 decimal y determina Rv, Ri, R, DNC, S y DMA según NOM-011-CONAGUA-2015."""
    def _num(v):
        try:
            x = float(v)
            return x if np.isfinite(x) else 0.0
        except (TypeError, ValueError):
            return 0.0

    b_1d = round(_num(bombeo), 1)
    etr_1d = round(_num(etr), 1)
    sh_1d = round(_num(sh), 1)
    ssb_1d = round(_num(ssb), 1)
    dfb_1d = round(_num(dfb), 1)
    dm_1d = round(_num(dm), 1)
    dvs_1d = round(_num(dvs), 1)
    eh_1d = round(_num(eh), 1)
    eas_1d = round(_num(eas), 1)
    rr_1d = round(_num(rr), 1)

    dnc_detalle = [
        round(etr_1d * (_num(pct_dnc_etr) / 100.0), 1),
        round(sh_1d * (_num(pct_dnc_sh) / 100.0), 1),
        round(ssb_1d * (_num(pct_dnc_ssb) / 100.0), 1),
        round(dfb_1d * (_num(pct_dnc_dfb) / 100.0), 1),
        round(dm_1d * (_num(pct_dnc_dm) / 100.0), 1),
    ]
    dnc_total = _num(dnc_override) if dnc_override is not None else round(float(sum(dnc_detalle)), 1)

    rv = (
        _num(rv_override)
        if rv_override is not None
        else round(b_1d + etr_1d + sh_1d + ssb_1d + dfb_1d + dm_1d + dvs_1d - eh_1d - eas_1d - rr_1d, 1)
    )
    ri = _num(ri_override) if ri_override is not None else round(rv * (_num(pct_ri) / 100.0), 1)
    recarga_total = round(rr_1d + eh_1d + rv, 1)
    descarga_total = round(b_1d + sh_1d + etr_1d + ssb_1d + dfb_1d + dm_1d, 1)
    veas_val = _num(veas)
    disponibilidad = round(recarga_total - dnc_total - veas_val, 6)

    return {
        "b_1d": b_1d,
        "etr_1d": etr_1d,
        "sh_1d": sh_1d,
        "ssb_1d": ssb_1d,
        "dfb_1d": dfb_1d,
        "dm_1d": dm_1d,
        "dvs_1d": dvs_1d,
        "eh_1d": eh_1d,
        "eas_1d": eas_1d,
        "rr_1d": rr_1d,
        "dnc_detalle": dnc_detalle,
        "dnc_total": dnc_total,
        "rv": rv,
        "ri": ri,
        "recarga_total": recarga_total,
        "descarga_total": descarga_total,
        "veas": veas_val,
        "disponibilidad": disponibilidad,
    }
