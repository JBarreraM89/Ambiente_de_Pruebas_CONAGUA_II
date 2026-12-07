# -*- coding: utf-8 -*-
"""
core/hidrogeoquimica.py
===============================================================================
MÓDULO CIENTÍFICO DE HIDROGEOQUÍMICA Y AUDITORÍA DE CALIDAD DEL AGUA
Comisión Nacional del Agua (CONAGUA) - Gerencia de Aguas Subterráneas

Funcionalidades:
  1. Conversión de concentraciones mg/L <-> meq/L <-> mmol/L.
  2. Auditoría de Balance Iónico (% CBE - Charge Balance Error).
  3. Diagrama de Piper interactivo con proyección ternaria y diamante de facies.
  4. Diagramas de Stiff multiescala por pozo/manantial.
  5. Diagrama de Schöeller-Berkaloff semilogarítmico.
  6. Evaluación de aptitud para riego: RAS (SAR), %Na, CSR, Wilcox y USSL (Riverside).
  7. Génesis y procesos geoquímicos: Diagrama de Gibbs y relaciones molares.
  8. Auditoría normativa NOM-127-SSA1-2021 (Agua para uso y consumo humano).
  9. Generación de plantilla Excel oficial normalizada (.xlsx).
 10. Normalizador universal de datos (mapeo flexible de columnas de laboratorio).
===============================================================================
"""

import logging
import math
import zipfile
import html
import io
import re
import unicodedata
import numpy as np
import pandas as pd

from utils.formatters import sanear_df_excel as _sanear_df_excel

logger = logging.getLogger(__name__)

# =============================================================================
# 1. CONSTANTES HIDROGEOQUÍMICAS Y PESOS EQUIVALENTES
# =============================================================================
# Peso atómico / molecular y valencia iónica para cálculo de meq/L
# meq/L = mg/L / (peso_molecular / valencia)
PESOS_EQUIVALENTES = {
    # Cationes principales
    'Ca': {'mw': 40.078, 'z': 2, 'eq_wt': 20.039, 'nombre': 'Calcio (Ca²⁺)', 'tipo': 'catión'},
    'Mg': {'mw': 24.305, 'z': 2, 'eq_wt': 12.1525, 'nombre': 'Magnesio (Mg²⁺)', 'tipo': 'catión'},
    'Na': {'mw': 22.990, 'z': 1, 'eq_wt': 22.990, 'nombre': 'Sodio (Na⁺)', 'tipo': 'catión'},
    'K':  {'mw': 39.098, 'z': 1, 'eq_wt': 39.098, 'nombre': 'Potasio (K⁺)', 'tipo': 'catión'},
    # Aniones principales
    'HCO3': {'mw': 61.017, 'z': 1, 'eq_wt': 61.017, 'nombre': 'Bicarbonato (HCO₃⁻)', 'tipo': 'anión'},
    'CO3':  {'mw': 60.009, 'z': 2, 'eq_wt': 30.0045, 'nombre': 'Carbonato (CO₃²⁻)', 'tipo': 'anión'},
    'Cl':   {'mw': 35.453, 'z': 1, 'eq_wt': 35.453, 'nombre': 'Cloruro (Cl⁻)', 'tipo': 'anión'},
    'SO4':  {'mw': 96.063, 'z': 2, 'eq_wt': 48.0313, 'nombre': 'Sulfato (SO₄²⁻)', 'tipo': 'anión'},
    'NO3':  {'mw': 62.005, 'z': 1, 'eq_wt': 62.005, 'nombre': 'Nitrato (NO₃⁻)', 'tipo': 'anión'},
    'F':    {'mw': 18.998, 'z': 1, 'eq_wt': 18.998, 'nombre': 'Fluoruro (F⁻)', 'tipo': 'anión'}
}

# Límites Máximos Permisibles (LMP) NOM-127-SSA1-2021 para agua de uso y consumo humano
LIMITES_NOM_127_2021 = {
    # Fisicoquímicos y Estéticos
    'pH_min': {'lmp': 6.5, 'unidad': 'UpH', 'tipo': 'min', 'categoria': 'Fisicoquímicos', 'nombre': 'Potencial de Hidrógeno (pH Mínimo)'},
    'pH_max': {'lmp': 8.5, 'unidad': 'UpH', 'tipo': 'max', 'categoria': 'Fisicoquímicos', 'nombre': 'Potencial de Hidrógeno (pH Máximo)'},
    'SDT':    {'lmp': 1000.0, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Fisicoquímicos', 'nombre': 'Sólidos Disueltos Totales (SDT)'},
    'Dureza': {'lmp': 500.0, 'unidad': 'mg/L CaCO₃', 'tipo': 'max', 'categoria': 'Fisicoquímicos', 'nombre': 'Dureza Total (como CaCO₃)'},
    'Turbiedad': {'lmp': 4.0, 'unidad': 'UNT', 'tipo': 'max', 'categoria': 'Fisicoquímicos', 'nombre': 'Turbiedad'},
    'Color':  {'lmp': 15.0, 'unidad': 'u Pt-Co', 'tipo': 'max', 'categoria': 'Fisicoquímicos', 'nombre': 'Color Verdadero'},
    # Aniones y Nutrientes
    'Cl':     {'lmp': 250.0, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Aniones', 'nombre': 'Cloruros (Cl⁻)'},
    'SO4':    {'lmp': 400.0, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Aniones', 'nombre': 'Sulfatos (SO₄²⁻)'},
    'F':      {'lmp': 1.5, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Aniones', 'nombre': 'Fluoruros (F⁻)'},
    'NO3':    {'lmp': 45.0, 'unidad': 'mg/L NO₃', 'tipo': 'max', 'categoria': 'Nutrientes', 'nombre': 'Nitratos (como NO₃⁻)'},
    'N_NO3':  {'lmp': 10.0, 'unidad': 'mg/L N', 'tipo': 'max', 'categoria': 'Nutrientes', 'nombre': 'Nitrógeno de Nitratos (N-NO₃)'},
    'N_NO2':  {'lmp': 0.9, 'unidad': 'mg/L N', 'tipo': 'max', 'categoria': 'Nutrientes', 'nombre': 'Nitrógeno de Nitritos (N-NO₂)'},
    'N_NH3':  {'lmp': 0.5, 'unidad': 'mg/L N', 'tipo': 'max', 'categoria': 'Nutrientes', 'nombre': 'Nitrógeno Amoniacal'},
    'Cianuros': {'lmp': 0.05, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Tóxicos Inorgánicos', 'nombre': 'Cianuros Totales'},
    'SAAM':   {'lmp': 0.5, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Surfactantes', 'nombre': 'Sustancias Activas al Azul de Metileno'},
    # Metales y Metaloides Tóxicos (NOM-127-SSA1-2021)
    'As':     {'lmp': 0.010, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales Tóxicos', 'nombre': 'Arsénico Total (As)'},
    'Pb':     {'lmp': 0.010, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales Tóxicos', 'nombre': 'Plomo Total (Pb)'},
    'Cd':     {'lmp': 0.005, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales Tóxicos', 'nombre': 'Cadmio Total (Cd)'},
    'Cr':     {'lmp': 0.050, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales Tóxicos', 'nombre': 'Cromo Total (Cr)'},
    'Hg':     {'lmp': 0.001, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales Tóxicos', 'nombre': 'Mercurio Total (Hg)'},
    'Ba':     {'lmp': 0.700, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales', 'nombre': 'Bario Total (Ba)'},
    'Al':     {'lmp': 0.200, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales', 'nombre': 'Aluminio Total (Al)'},
    'Cu':     {'lmp': 1.500, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales', 'nombre': 'Cobre Total (Cu)'},
    'Fe':     {'lmp': 0.300, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales', 'nombre': 'Hierro Total (Fe)'},
    'Mn':     {'lmp': 0.150, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales', 'nombre': 'Manganeso Total (Mn)'},
    'Zn':     {'lmp': 5.000, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales', 'nombre': 'Zinc Total (Zn)'},
    'Ni':     {'lmp': 0.070, 'unidad': 'mg/L', 'tipo': 'max', 'categoria': 'Metales', 'nombre': 'Níquel Total (Ni)'},
    # Microbiológicos
    'E_Coli': {'lmp': 0.0, 'unidad': 'NMP/100 mL', 'tipo': 'max', 'categoria': 'Microbiológicos', 'nombre': 'Escherichia coli (Ausente)'},
    'Coliformes': {'lmp': 0.0, 'unidad': 'NMP/100 mL', 'tipo': 'max', 'categoria': 'Microbiológicos', 'nombre': 'Coliformes Totales'}
}

# =============================================================================
# 2. MAPEO Y NORMALIZACIÓN INTELIGENTE DE COLUMNAS
# =============================================================================
ALIAS_COLUMNAS = {
    'Muestra': ['MUESTRA', 'ID_MUESTRA', 'NOMBRE', 'SITIO', 'POZO', 'MANANTIAL', 'ID', 'ESTACION', 'CLAVE', 'IDENTIFICADOR'],
    'Tipo_Fuente': ['TIPO_FUENTE', 'TIPO', 'FUENTE', 'MATRIZ', 'ORIGEN', 'SUBTIPO'],
    'Fecha': ['FECHA', 'FECHA_MUESTREO', 'DATE', 'FECHA_TOMA', 'ANO', 'AÑO'],
    'Latitud': ['LATITUD', 'LAT', 'Y', 'NORTH', 'NORTE', 'NORTE_UTM', 'UTM_Y'],
    'Longitud': ['LONGITUD', 'LON', 'LNG', 'X', 'WEST', 'OESTE', 'ESTE', 'EAST', 'ESTE_UTM', 'UTM_X'],
    'Elevacion': ['ELEVACION', 'ELEV', 'ALTITUD', 'COTA', 'MSNM', 'ELEVACION_MSNM', 'Z'],
    'Temp_C': ['TEMP', 'TEMPERATURA', 'TEMP_C', 'T_C', 'GRADOS_C'],
    'pH': ['PH', 'POTENCIAL_HIDROGENO', 'UPH'],
    'CE_uS_cm': ['CE', 'CONDUCTIVIDAD', 'CONDUCTIVIDAD_ELECTRICA', 'COND', 'CE_US_CM', 'COND_ELEC', 'EC'],
    'SDT_mg_L': ['SDT', 'TDS', 'SOLIDOS_DISUELTOS_TOTALES', 'SDT_MG_L', 'SOLIDOS_TOTALES_DISUELTOS'],
    'Dureza_mg_L': ['DUREZA', 'DUREZA_TOTAL', 'DUREZA_MG_L', 'DUREZA_CACO3', 'TH'],
    'Turbiedad': ['TURBIEDAD', 'TURBIDEZ', 'TURBIDITY', 'TURB', 'TURBIEDAD_UNT', 'NTU', 'UNT'],
    'Color': ['COLOR', 'COLOR_VERDADERO', 'COLOR_APARENTE', 'COLOR_PT_CO', 'PT_CO'],
    # Cationes
    'Ca_mg_L': ['CA', 'CALCIO', 'CA_MG_L', 'CA2', 'CA_DISUELTO', 'CALCIO_TOTAL', 'CA_MEQ', 'CA_MEQ_L'],
    'Mg_mg_L': ['MG', 'MAGNESIO', 'MG_MG_L', 'MG2', 'MG_DISUELTO', 'MAGNESIO_TOTAL', 'MG_MEQ', 'MG_MEQ_L'],
    'Na_mg_L': ['NA', 'SODIO', 'NA_MG_L', 'NA1', 'NA_DISUELTO', 'SODIO_TOTAL', 'NA_MEQ', 'NA_MEQ_L'],
    'K_mg_L':  ['K', 'POTASIO', 'K_MG_L', 'K1', 'K_DISUELTO', 'POTASIO_TOTAL', 'K_MEQ', 'K_MEQ_L'],
    'Na_K_meq_L': ['NA_K', 'NA+K', 'NA_MAS_K', 'SODIO_POTASIO', 'NAK'],
    # Aniones
    'HCO3_mg_L': ['HCO3', 'BICARBONATOS', 'BICARBONATO', 'HCO3_MG_L', 'ALCALINIDAD_HCO3', 'ALC_HCO3', 'HCO3_MEQ', 'HCO3_MEQ_L'],
    'CO3_mg_L':  ['CO3', 'CARBONATOS', 'CARBONATO', 'CO3_MG_L', 'ALCALINIDAD_CO3', 'CO3_MEQ', 'CO3_MEQ_L'],
    'HCO3_CO3_meq_L': ['HCO3_CO3', 'HCO3+CO3', 'BICARBONATO_CARBONATO'],
    'Alcalinidad_CaCO3_mg_L': ['ALCALINIDAD', 'ALCALINIDAD_TOTAL', 'ALC_TOTAL', 'ALCALINIDAD_CACO3', 'ALCALINIDAD_MG_L', 'ALCALINIDAD_TOTAL_CACO3'],
    'Cl_mg_L':   ['CL', 'CLORUROS', 'CLORURO', 'CL_MG_L', 'CHLORIDE', 'CL_MEQ', 'CL_MEQ_L'],
    'SO4_mg_L':  ['SO4', 'SULFATOS', 'SULFATO', 'SO4_MG_L', 'SULFATE', 'SO4_MEQ', 'SO4_MEQ_L'],
    'NO3_mg_L':  ['NO3', 'NITRATOS', 'NITRATO', 'NO3_MG_L', 'NITRATE'],
    'N_NO3_mg_L': ['N_NO3', 'N-NITRATOS', 'N_NITRATOS', 'NITROGENO_NITRATOS'],
    'N_NO2_mg_L': ['N_NO2', 'NITRITOS', 'NITRITO', 'NO2', 'N-NITRITOS', 'N_NITRITOS', 'N_NO2_MG_L'],
    'N_NH3_mg_L': ['N_NH3', 'AMONIACO', 'NITROGENO_AMONIACAL', 'NH3', 'NH4', 'N_NH3_MG_L'],
    'F_mg_L':    ['F', 'FLUORUROS', 'FLUORURO', 'F_MG_L', 'FLUOR'],
    'Cianuros_mg_L': ['CIANUROS', 'CIANURO', 'CN', 'CIANUROS_TOTALES', 'CIANUROS_MG_L', 'CN_MG_L'],
    'SAAM_mg_L': ['SAAM', 'MBAS', 'DETERGENTES', 'SURFACTANTES', 'TENSIOACTIVOS', 'SAAM_MG_L'],
    # Metales
    'As_mg_L': ['AS', 'ARSENICO', 'AS_TOTAL', 'AS_MG_L', 'ARSENICO_TOTAL'],
    'Pb_mg_L': ['PB', 'PLOMO', 'PB_TOTAL', 'PB_MG_L', 'PLOMO_TOTAL'],
    'Cd_mg_L': ['CD', 'CADMIO', 'CD_TOTAL', 'CD_MG_L'],
    'Cr_mg_L': ['CR', 'CROMO', 'CR_TOTAL', 'CR_MG_L'],
    'Hg_mg_L': ['HG', 'MERCURIO', 'HG_TOTAL', 'HG_MG_L'],
    'Fe_mg_L': ['FE', 'HIERRO', 'FE_TOTAL', 'FE_MG_L'],
    'Mn_mg_L': ['MN', 'MANGANESO', 'MN_TOTAL', 'MN_MG_L'],
    'Zn_mg_L': ['ZN', 'ZINC', 'ZN_TOTAL', 'ZN_MG_L'],
    'Al_mg_L': ['AL', 'ALUMINIO', 'AL_TOTAL', 'AL_MG_L'],
    'Ba_mg_L': ['BA', 'BARIO', 'BA_TOTAL', 'BA_MG_L'],
    'Cu_mg_L': ['CU', 'COBRE', 'CU_TOTAL', 'CU_MG_L'],
    'Ni_mg_L': ['NI', 'NIQUEL', 'NI_TOTAL', 'NI_MG_L'],
    # Microbiológicos
    'E_Coli': ['E_COLI', 'ESCHERICHIA_COLI', 'ECOLI', 'COLI'],
    'Coliformes': ['COLIFORMES', 'COLIFORMES_TOTALES']
}

_TRACE_METAL_COLS = {
    'As_mg_L', 'Pb_mg_L', 'Cd_mg_L', 'Cr_mg_L', 'Hg_mg_L',
    'Fe_mg_L', 'Mn_mg_L', 'Zn_mg_L', 'Al_mg_L', 'Ba_mg_L', 'Cu_mg_L', 'Ni_mg_L',
    'F_mg_L', 'NO3_mg_L', 'N_NO3_mg_L', 'N_NO2_mg_L', 'N_NH3_mg_L', 'Cianuros_mg_L', 'SAAM_mg_L',
}
_BASE_MAJOR_ION_COLS = {
    'Ca_mg_L', 'Mg_mg_L', 'Na_mg_L', 'K_mg_L',
    'HCO3_mg_L', 'CO3_mg_L', 'Cl_mg_L', 'SO4_mg_L'
}
_UNIT_SUFFIXES = (
    '_MG_L_CACO3', '_NMP_100_ML', '_UFC_100_ML', '_CACO3',
    '_MEQ_L', '_MCG_L', '_US_CM', '_S_CM', '_MG_L', '_UG_L',
    '_MEQ', '_PPM', '_PPB', '_UNT', '_UPH', '_MSNM'
)
_QUAL_SUFFIXES = ('_DISUELTOS', '_DISUELTO', '_TOTALES', '_TOTAL')

def normalizar_texto_col(col):
    if not col: return ""
    t = str(col).strip().replace('\u00b5', 'u').replace('\u03bc', 'u').upper()
    t = ''.join(c for c in unicodedata.normalize('NFD', t) if unicodedata.category(c) != 'Mn')
    t = re.sub(r'[^A-Z0-9]', '_', t)
    return re.sub(r'_+', '_', t).strip('_')

def parse_concatenated_csv(raw_text):
    """
    Detecta y fusiona tablas hidroquimicas concatenadas en un mismo archivo de texto/CSV
    (por ejemplo, cuando se exporta una tabla de cationes/aniones combinados y otra con el desglose de Na, K, HCO3, CO3).
    """
    if not raw_text:
        return pd.DataFrame()
    if isinstance(raw_text, (bytes, bytearray)):
        raw_text = bytes(raw_text).decode("utf-8", errors="replace")
    if not str(raw_text).strip():
        return pd.DataFrame()

    lines = [linea.strip() for linea in raw_text.strip().splitlines() if linea.strip()]
    if not lines:
        return pd.DataFrame()

    # Detectar separador predominante en el encabezado/contenido (soporta ',', ';', '\t')
    sep_detectado = ','
    muestra_hdr = lines[:min(10, len(lines))]
    conteos_sep = {sep: sum(ln.count(sep) for ln in muestra_hdr) for sep in (',', ';', '\t')}
    if max(conteos_sep.values()) > 0:
        sep_detectado = max(conteos_sep, key=conteos_sep.get)

    _TOKENS_HDR = {'CA', 'NA', 'K', 'MG', 'CL', 'SO4', 'HCO3', 'CO3', 'ID', 'MUESTRA', 'PH', 'CE', 'SDT'}
    header_indices = []
    for idx, line in enumerate(lines):
        parts = [p.strip() for p in line.split(sep_detectado)]
        matches = []
        for p in parts:
            pn = normalizar_texto_col(p)
            for suf in _UNIT_SUFFIXES:
                if pn.endswith(suf):
                    pn = pn[:-len(suf)]
                    break
            if pn in _TOKENS_HDR:
                matches.append(pn)
        if len(matches) >= 3:
            header_indices.append(idx)

    if len(header_indices) <= 1:
        return pd.read_csv(io.StringIO(raw_text), sep=sep_detectado)

    dfs = []
    for i, h_idx in enumerate(header_indices):
        end_idx = header_indices[i + 1] if i + 1 < len(header_indices) else len(lines)
        table_lines = lines[h_idx:end_idx]
        df_sub = pd.read_csv(io.StringIO('\n'.join(table_lines)), sep=sep_detectado)
        dfs.append(df_sub)

    if len(dfs) == 2 and len(dfs[0]) == len(dfs[1]):
        df_merged = dfs[0].copy()
        for col in dfs[1].columns:
            clean_col = col.strip()
            if clean_col not in df_merged.columns:
                df_merged[clean_col] = dfs[1][col].values
        return df_merged

    return pd.concat(dfs, ignore_index=True)


_RE_UG_L = re.compile(r'(?:^|_)(UG_L|UG|MCG_L|MCG|PPB)(?:_|$)')

def _extraer_zona_utm_valor(val):
    """Extrae un entero de zona UTM (1..60) desde valores como 14, '14N', 'Zona 12', 'EPSG:32613'."""
    if val is None or pd.isna(val):
        return None
    s = str(val).strip().upper()
    if not s:
        return None
    m_epsg = re.search(r"32[67](\d{2})", s)
    if m_epsg:
        z = int(m_epsg.group(1))
        return z if 1 <= z <= 60 else None
    m_num = re.search(r"(?<!\d)(\d{1,2})(?!\d)", s)
    if m_num:
        z = int(m_num.group(1))
        return z if 1 <= z <= 60 else None
    return None


def mapear_dataframe_hidroquimico(df_raw, zona_utm_default=None):
    """
    Toma un DataFrame crudo proveniente de Excel, CSV o tabla de laboratorio
    y normaliza sus columnas hacia los nombres canónicos estandarizados.
    `zona_utm_default`: zona UTM (ej. 11..16) usada cuando el archivo trae coords UTM sin columna de zona.
    """
    if df_raw is None or df_raw.empty:
        return pd.DataFrame()

    df = df_raw.copy()
    col_zona_utm = next(
        (c for c in df.columns if normalizar_texto_col(c) in {"ZONA_UTM", "UTM_ZONA", "ZONA", "HUSO", "HUSO_UTM", "EPSG"}),
        None,
    )
    zonas_utm_serie = df[col_zona_utm].apply(_extraer_zona_utm_valor) if col_zona_utm else pd.Series([None] * len(df), index=df.index)
    mapa_renombrado = {}
    canonicos_usados = set()
    cols_ug_l = set()
    cols_meq_detectadas = set()
    meq_hits = 0
    mg_hits = 0

    for col_orig in df.columns:
        c_norm = normalizar_texto_col(col_orig)
        matched_canon = None

        # 1. Si ya coincide exactamente con un canónico
        if col_orig in ALIAS_COLUMNAS and col_orig not in canonicos_usados:
            matched_canon = col_orig
        else:
            # 2. Si su versión normalizada coincide con algún canónico
            for canonico in ALIAS_COLUMNAS.keys():
                if c_norm == normalizar_texto_col(canonico) and canonico not in canonicos_usados:
                    matched_canon = canonico
                    break

        # 3. Buscar en la lista de aliases explícitos (coincidencia exacta)
        if not matched_canon:
            for canonico, aliases in ALIAS_COLUMNAS.items():
                if canonico in canonicos_usados:
                    continue
                if c_norm in aliases:
                    matched_canon = canonico
                    break

        # 4. Intentar recortando sufijos de unidades / calificadores (ej. "Calcio (mg/L)" -> CALCIO)
        if not matched_canon and c_norm:
            candidates = []
            cur = c_norm
            changed = True
            while changed:
                changed = False
                for suf in _UNIT_SUFFIXES:
                    if cur.endswith(suf) and len(cur) > len(suf):
                        cur = cur[:-len(suf)].strip('_')
                        candidates.append(cur)
                        changed = True
                        break
                if not changed:
                    for qsuf in _QUAL_SUFFIXES:
                        if cur.endswith(qsuf) and len(cur) > len(qsuf):
                            cur = cur[:-len(qsuf)].strip('_')
                            candidates.append(cur)
                            changed = True
                            break
            for cand in candidates:
                for canonico in ALIAS_COLUMNAS.keys():
                    if cand == normalizar_texto_col(canonico) and canonico not in canonicos_usados:
                        matched_canon = canonico
                        break
                if matched_canon:
                    break
                for canonico, aliases in ALIAS_COLUMNAS.items():
                    if canonico in canonicos_usados:
                        continue
                    if cand in aliases:
                        matched_canon = canonico
                        break
                if matched_canon:
                    break

        if matched_canon:
            mapa_renombrado[col_orig] = matched_canon
            canonicos_usados.add(matched_canon)
            if matched_canon in _BASE_MAJOR_ION_COLS:
                if 'MEQ' in c_norm:
                    meq_hits += 1
                    cols_meq_detectadas.add(matched_canon)
                elif 'MG_L' in c_norm or 'PPM' in c_norm:
                    mg_hits += 1
            if matched_canon in _TRACE_METAL_COLS and _RE_UG_L.search(c_norm):
                cols_ug_l.add(matched_canon)

    df = df.rename(columns=mapa_renombrado)

    # Guardar señal de unidad detectada desde los encabezados originales
    if meq_hits > 0 and mg_hits == 0:
        unidad_col_detectada = 'meq_L'
    elif mg_hits > 0 and meq_hits == 0:
        unidad_col_detectada = 'mg_L'
    elif meq_hits > 0 and mg_hits > 0:
        # Columnas mixtas explícitas (unas en meq/L y otras en mg/L): homologar a mg/L
        unidad_col_detectada = 'mg_L_mixto'
    else:
        unidad_col_detectada = 'auto'

    # Si no tiene columna 'Muestra', usar la primera columna disponible distinta a metadatos internos
    if 'Muestra' not in df.columns and len(df.columns) > 0:
        primera_col = df.columns[0]
        df['Muestra'] = df[primera_col].astype(str)

    cols_no_analiticas = {'Muestra', 'Tipo_Fuente', 'Fecha', '_unidad_col_detectada', '_zona_utm_usada', '_utm_sin_zona_explicita'}
    if col_zona_utm:
        cols_no_analiticas.add(col_zona_utm)
    cols_micro = {'E_Coli', 'Coliformes'}

    # Limpiar cadenas de texto numéricas, valores censurados ('< 0.010', 'Ausente', 'ND') y comas de miles
    for col in df.columns:
        if col in cols_no_analiticas:
            continue
        es_micro = (col in cols_micro)
        try:
            dtype_str = str(df[col].dtype).lower()
            if df[col].dtype == object or dtype_str in ('str', 'string') or pd.api.types.is_string_dtype(df[col]):
                def limpiar_num(v, _micro=es_micro):
                    if pd.isna(v):
                        return np.nan
                    v_str = str(v).strip()
                    if not v_str:
                        return np.nan
                    v_up = v_str.upper()
                    if v_up in {'NAN', 'NONE', 'NULL', '-', '--', 'N/D', 'NA', 'S/D'}:
                        return np.nan
                    if _micro:
                        if v_str.startswith('<') or v_up in {'AUSENTE', 'ND', 'NO DETECTADO', 'NEGATIVO', 'AUS'}:
                            return 0.0
                    else:
                        if v_up in {'CERO'}:
                            return 0.0
                        if v_up in {'ND', 'NO DETECTADO', 'AUSENTE'}:
                            return np.nan
                        if v_str.startswith('<'):
                            m = re.search(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?', v_str.replace(',', ''))
                            if m:
                                return float(m.group()) / 2.0  # Criterio estándar OMM/EPA: mitad del límite de detección
                            return np.nan
                    v_clean = v_str.replace(',', '')
                    m = re.search(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?', v_clean)
                    if m:
                        try:
                            return float(m.group())
                        except Exception:
                            return np.nan
                    return np.nan
                df[col] = df[col].apply(limpiar_num)
            else:
                df[col] = pd.to_numeric(df[col], errors='coerce')
        except Exception:
            pass

    # Conversión de metales traza reportados en ug/L o ppb a mg/L
    for col_m in cols_ug_l:
        if col_m in df.columns:
            df[col_m] = pd.to_numeric(df[col_m], errors='coerce') / 1000.0

    # Si hubo mezcla explícita de columnas meq/L y mg/L, convertir solo las meq/L a mg/L
    if unidad_col_detectada == 'mg_L_mixto':
        for col_meq_mix in cols_meq_detectadas:
            ion_key = col_meq_mix[:-5] if col_meq_mix.endswith('_mg_L') else col_meq_mix
            if col_meq_mix in df.columns and ion_key in PESOS_EQUIVALENTES:
                df[col_meq_mix] = pd.to_numeric(df[col_meq_mix], errors='coerce') * PESOS_EQUIVALENTES[ion_key]['eq_wt']
        unidad_col_detectada = 'mg_L'

    # Eliminar filas completamente vacías en todas las columnas analíticas
    cols_analiticas = [c for c in df.columns if c not in cols_no_analiticas]
    if cols_analiticas:
        df = df.dropna(subset=cols_analiticas, how='all').reset_index(drop=True)

    if df.empty:
        return df

    # Normalización geoespacial de coordenadas (UTM con zona real -> WGS84 y longitudes positivas en México)
    utm_sin_zona_explicita = False
    zonas_usadas = set()
    if 'Latitud' in df.columns and 'Longitud' in df.columns:
        df['Latitud'] = pd.to_numeric(df['Latitud'], errors='coerce')
        df['Longitud'] = pd.to_numeric(df['Longitud'], errors='coerce')
        mask_utm = df['Longitud'].between(100000.0, 900000.0) & df['Latitud'].between(1500000.0, 3700000.0)
        if mask_utm.any():
            try:
                from pyproj import Transformer
                zona_default_int = _extraer_zona_utm_valor(zona_utm_default)
                zonas_filas = zonas_utm_serie.loc[mask_utm]
                transformers_utm = {}
                for idx_fila in df.index[mask_utm]:
                    z_f = zonas_filas.get(idx_fila)
                    if z_f is None:
                        if zona_default_int is not None:
                            z_f = zona_default_int
                        else:
                            z_f = 14
                            utm_sin_zona_explicita = True
                    z_int = int(z_f)
                    zonas_usadas.add(z_int)
                    tr = transformers_utm.get(z_int)
                    if tr is None:
                        tr = Transformer.from_crs(f"EPSG:{32600 + z_int}", "EPSG:4326", always_xy=True)
                        transformers_utm[z_int] = tr
                    lon_w, lat_w = tr.transform(float(df.at[idx_fila, 'Longitud']), float(df.at[idx_fila, 'Latitud']))
                    df.at[idx_fila, 'Longitud'] = lon_w
                    df.at[idx_fila, 'Latitud'] = lat_w
            except Exception as exc_utm:
                logger.warning("No se pudo transformar lote de coordenadas UTM a WGS84: %s", exc_utm)
        mask_pos_mx = df['Latitud'].between(14.0, 33.5) & df['Longitud'].between(86.0, 119.0)
        if mask_pos_mx.any():
            df.loc[mask_pos_mx, 'Longitud'] = -df.loc[mask_pos_mx, 'Longitud']

    df['_unidad_col_detectada'] = unidad_col_detectada
    df['_zona_utm_usada'] = ",".join(str(z) for z in sorted(zonas_usadas)) if zonas_usadas else ""
    df['_utm_sin_zona_explicita'] = utm_sin_zona_explicita
    return df

# =============================================================================
# 3. CÁLCULOS HIDROGEOQUÍMICOS (meq/L, CBE, ÍNDICES Y FACIES)
# =============================================================================
def procesar_muestras_hidroquimicas(df_muestras, unidad_forzada=None, estimar_ce_sdt=True):
    """
    Calcula meq/L, suma de cationes/aniones, error de balance iónico (% CBE),
    facies de Piper, índices de riego (RAS, %Na, CSR) y coordenadas de Gibbs.
    Detecta automáticamente si los datos vienen en meq/L o mg/L.
    Permite estimación canónica opcional de CE y SDT según USGS (Hem, 1985).
    """
    if df_muestras is None or df_muestras.empty:
        return pd.DataFrame()

    df = df_muestras.copy()

    # Detección inteligente de unidades (meq/L vs mg/L)
    unidad_col = None
    if '_unidad_col_detectada' in df.columns:
        u_vals = df['_unidad_col_detectada'].dropna().unique()
        if len(u_vals) > 0 and u_vals[0] in ('meq_L', 'mg_L'):
            unidad_col = u_vals[0]

    es_meq = False
    if unidad_forzada == 'meq_L':
        es_meq = True
    elif unidad_forzada == 'mg_L':
        es_meq = False
    elif unidad_col == 'meq_L':
        es_meq = True
    elif unidad_col == 'mg_L':
        es_meq = False
    else:
        # Inferencia estadística + contraste físico por Error de Balance Iónico (% CBE)
        cols_iones = [f"{ion}_mg_L" for ion in ['Ca', 'Mg', 'Na', 'Cl', 'HCO3', 'SO4'] if f"{ion}_mg_L" in df.columns]
        if cols_iones:
            vals = []
            for c in cols_iones:
                v = pd.to_numeric(df[c], errors='coerce').dropna()
                if len(v) > 0:
                    vals.extend(v.tolist())
            hco3_vals = pd.to_numeric(df['HCO3_mg_L'], errors='coerce').dropna() if 'HCO3_mg_L' in df.columns else pd.Series(dtype=float)
            med_hco3 = float(hco3_vals.median()) if len(hco3_vals) > 0 else 0.0

            if vals:
                p75 = float(np.percentile(vals, 75))
                med_all = float(np.median(vals))
                if med_hco3 > 25.0 or p75 > 35.0:
                    es_meq = False
                else:
                    def _calc_cbe_hipotesis(assum_meq):
                        cat_s = pd.Series(0.0, index=df.index)
                        an_s = pd.Series(0.0, index=df.index)
                        n_cat, n_an = 0, 0
                        for ion_c in ['Ca', 'Mg', 'Na', 'K']:
                            col_c = f"{ion_c}_mg_L"
                            if col_c in df.columns:
                                v_c = pd.to_numeric(df[col_c], errors='coerce')
                                if v_c.notna().any():
                                    n_cat += 1
                                    cat_s = cat_s + (v_c.fillna(0.0) if assum_meq else (v_c.fillna(0.0) / PESOS_EQUIVALENTES[ion_c]['eq_wt']))
                        if 'Na_K_meq_L' in df.columns:
                            v_nk = pd.to_numeric(df['Na_K_meq_L'], errors='coerce')
                            if v_nk.notna().any() and ('Na_mg_L' not in df.columns or df['Na_mg_L'].isna().all()):
                                n_cat += 1
                                cat_s = cat_s + v_nk.fillna(0.0)
                        for ion_a in ['HCO3', 'CO3', 'Cl', 'SO4']:
                            col_a = f"{ion_a}_mg_L"
                            if col_a in df.columns:
                                v_a = pd.to_numeric(df[col_a], errors='coerce')
                                if v_a.notna().any():
                                    n_an += 1
                                    an_s = an_s + (v_a.fillna(0.0) if assum_meq else (v_a.fillna(0.0) / PESOS_EQUIVALENTES[ion_a]['eq_wt']))
                        if 'HCO3_CO3_meq_L' in df.columns:
                            v_hc = pd.to_numeric(df['HCO3_CO3_meq_L'], errors='coerce')
                            if v_hc.notna().any() and ('HCO3_mg_L' not in df.columns or df['HCO3_mg_L'].isna().all()):
                                n_an += 1
                                an_s = an_s + v_hc.fillna(0.0)
                        if 'Alcalinidad_CaCO3_mg_L' in df.columns and ('HCO3_mg_L' not in df.columns or df['HCO3_mg_L'].isna().all()):
                            v_al = pd.to_numeric(df['Alcalinidad_CaCO3_mg_L'], errors='coerce')
                            if v_al.notna().any():
                                n_an += 1
                                an_s = an_s + (v_al.fillna(0.0) if assum_meq else (v_al.fillna(0.0) / 50.04345))
                        if n_cat >= 2 and n_an >= 2:
                            den = cat_s + an_s
                            valid = den > 0
                            if valid.any():
                                cbe_abs = ((cat_s[valid] - an_s[valid]).abs() / den[valid]) * 100.0
                                return float(cbe_abs.median())
                        return None

                    cbe_meq = _calc_cbe_hipotesis(True)
                    cbe_mg = _calc_cbe_hipotesis(False)
                    if cbe_meq is not None and cbe_mg is not None:
                        es_meq = (cbe_meq < cbe_mg)
                    else:
                        es_meq = (p75 < 20.0 and med_all < 10.0)

    # 1. Conversión de concentraciones (Estricto: SIN estimaciones ni fillna(0.0) arbitrarios)
    for ion, datos in PESOS_EQUIVALENTES.items():
        col_mg = f"{ion}_mg_L"
        col_meq = f"{ion}_meq_L"
        if es_meq:
            if col_mg in df.columns:
                df[col_meq] = pd.to_numeric(df[col_mg], errors='coerce')
                df[col_mg] = df[col_meq] * datos['eq_wt']
            else:
                df[col_meq] = np.nan
                df[col_mg] = np.nan
        else:
            if col_mg in df.columns:
                df[col_meq] = pd.to_numeric(df[col_mg], errors='coerce') / datos['eq_wt']
            else:
                df[col_meq] = np.nan
                df[col_mg] = np.nan

    # Manejo de Na+K:
    if 'Na_K_meq_L' not in df.columns or df['Na_K_meq_L'].isna().all():
        if 'Na_meq_L' in df.columns and 'K_meq_L' in df.columns and df['Na_meq_L'].notna().any():
            df['Na_K_meq_L'] = df['Na_meq_L'] + df['K_meq_L'].fillna(0.0)
        elif 'Na_meq_L' in df.columns and df['Na_meq_L'].notna().any():
            df['Na_K_meq_L'] = df['Na_meq_L']
        else:
            df['Na_K_meq_L'] = np.nan
    else:
        df['Na_K_meq_L'] = pd.to_numeric(df['Na_K_meq_L'], errors='coerce')
        # Si sólo se reportó Na+K conjunto (común en Grapher/RockWare), asignar a Na como proxy mayoritario (Na >> K)
        if 'Na_meq_L' not in df.columns or df['Na_meq_L'].isna().all():
            df['Na_meq_L'] = df['Na_K_meq_L']
            df['Na_mg_L'] = df['Na_meq_L'] * PESOS_EQUIVALENTES['Na']['eq_wt']
        if 'K_meq_L' not in df.columns or df['K_meq_L'].isna().all():
            df['K_meq_L'] = 0.0
            df['K_mg_L'] = 0.0

    # Manejo de HCO3+CO3:
    if 'HCO3_CO3_meq_L' in df.columns and ('HCO3_meq_L' not in df.columns or df['HCO3_meq_L'].isna().all()):
        df['HCO3_meq_L'] = pd.to_numeric(df['HCO3_CO3_meq_L'], errors='coerce')
        df['CO3_meq_L'] = 0.0
        df['HCO3_mg_L'] = df['HCO3_meq_L'] * PESOS_EQUIVALENTES['HCO3']['eq_wt']
        df['CO3_mg_L'] = 0.0

    # Conversión de Alcalinidad Total como CaCO3 a HCO3 (Standard Methods 2320 B: eq_wt CaCO3 = 50.04345)
    if 'Alcalinidad_CaCO3_mg_L' in df.columns and ('HCO3_meq_L' not in df.columns or df['HCO3_meq_L'].isna().all()):
        alc_val = pd.to_numeric(df['Alcalinidad_CaCO3_mg_L'], errors='coerce')
        if es_meq:
            df['HCO3_meq_L'] = alc_val
        else:
            df['HCO3_meq_L'] = alc_val / 50.04345
        df['HCO3_mg_L'] = df['HCO3_meq_L'] * PESOS_EQUIVALENTES['HCO3']['eq_wt']
        df['CO3_meq_L'] = np.where(df['HCO3_meq_L'].notna(), 0.0, np.nan)
        df['CO3_mg_L'] = np.where(df['HCO3_meq_L'].notna(), 0.0, np.nan)

    # Conversión N-NO3 a NO3 si aplica
    if ('NO3_mg_L' not in df.columns or df['NO3_mg_L'].isna().all()) and 'N_NO3_mg_L' in df.columns:
        df['NO3_mg_L'] = df['N_NO3_mg_L'] * 4.427
        df['NO3_meq_L'] = df['NO3_mg_L'] / PESOS_EQUIVALENTES['NO3']['eq_wt']

    # Asegurar presencia de columnas requeridas para evitar KeyErrors con datos incompletos
    for col_req in ['Ca_meq_L', 'Mg_meq_L', 'Na_K_meq_L', 'HCO3_meq_L', 'SO4_meq_L', 'Cl_meq_L']:
        if col_req not in df.columns:
            df[col_req] = np.nan

    # Carbonato CO3 por defecto en 0.0 solo si HCO3 está medido (aguas naturales pH < 8.3)
    if 'CO3_meq_L' not in df.columns or df['CO3_meq_L'].isna().all():
        df['CO3_meq_L'] = np.where(df['HCO3_meq_L'].notna(), 0.0, np.nan)
        df['CO3_mg_L'] = np.where(df['HCO3_meq_L'].notna(), 0.0, np.nan)
    else:
        df['CO3_meq_L'] = df['CO3_meq_L'].fillna(0.0)

    # Evaluación de completitud analítica para el Diagrama de Piper
    # Requiere obligatoriamente: Ca²⁺, Mg²⁺, (Na⁺+K⁺), HCO₃⁻, SO₄²⁻, Cl⁻ (todos medidos >= 0) y sumas > 0
    has_ca = df['Ca_meq_L'].notna() & (df['Ca_meq_L'] >= 0)
    has_mg = df['Mg_meq_L'].notna() & (df['Mg_meq_L'] >= 0)
    has_nak = df['Na_K_meq_L'].notna() & (df['Na_K_meq_L'] >= 0)
    has_hco3 = df['HCO3_meq_L'].notna() & (df['HCO3_meq_L'] >= 0)
    has_so4 = df['SO4_meq_L'].notna() & (df['SO4_meq_L'] >= 0)
    has_cl = df['Cl_meq_L'].notna() & (df['Cl_meq_L'] >= 0)

    cat_gt0 = (df['Ca_meq_L'].fillna(0.0) + df['Mg_meq_L'].fillna(0.0) + df['Na_K_meq_L'].fillna(0.0)) > 0
    an_gt0 = (df['HCO3_meq_L'].fillna(0.0) + df['CO3_meq_L'].fillna(0.0) + df['SO4_meq_L'].fillna(0.0) + df['Cl_meq_L'].fillna(0.0)) > 0

    apta_piper = has_ca & has_mg & has_nak & has_hco3 & has_so4 & has_cl & cat_gt0 & an_gt0
    df['Apta_Piper'] = apta_piper

    def identificar_faltantes(r):
        falt = []
        if pd.isna(r.get('Ca_meq_L')): falt.append('Ca²⁺')
        if pd.isna(r.get('Mg_meq_L')): falt.append('Mg²⁺')
        if pd.isna(r.get('Na_K_meq_L')): falt.append('Na⁺/K⁺')
        if pd.isna(r.get('HCO3_meq_L')): falt.append('HCO₃⁻')
        if pd.isna(r.get('SO4_meq_L')): falt.append('SO₄²⁻')
        if pd.isna(r.get('Cl_meq_L')): falt.append('Cl⁻')
        if falt:
            return f"Faltan: {', '.join(falt)}"
        if not bool(r.get('Apta_Piper', True)):
            return "Concentraciones iónicas en cero"
        return "Completo"

    df['Iones_Faltantes'] = df.apply(identificar_faltantes, axis=1)

    # 2. Sumas iónicas (Sólo si los iones requeridos están presentes; de lo contrario NaN)
    df['Suma_Cationes_meq'] = np.where(
        has_ca & has_mg & has_nak,
        df['Ca_meq_L'] + df['Mg_meq_L'] + df['Na_K_meq_L'],
        np.nan
    )
    
    no3_val = df['NO3_meq_L'].fillna(0.0) if 'NO3_meq_L' in df.columns else 0.0
    f_val = df['F_meq_L'].fillna(0.0) if 'F_meq_L' in df.columns else 0.0
    df['Suma_Aniones_meq'] = np.where(
        has_hco3 & has_so4 & has_cl,
        df['HCO3_meq_L'] + df['CO3_meq_L'].fillna(0.0) + df['Cl_meq_L'] + df['SO4_meq_L'] + no3_val + f_val,
        np.nan
    )

    # 3. Error de Balance Iónico (% CBE - Charge Balance Error)
    denom = df['Suma_Cationes_meq'] + df['Suma_Aniones_meq']
    df['CBE_pct'] = np.where(
        apta_piper & (denom > 0),
        ((df['Suma_Cationes_meq'] - df['Suma_Aniones_meq']) / denom) * 100.0,
        np.nan
    )

    def clasificar_cbe(val):
        if pd.isna(val): return "Sin datos de iones mayores"
        abs_v = abs(val)
        if abs_v <= 5.0: return "Excelente (≤ 5%)"
        elif abs_v <= 10.0: return "Aceptable (5 - 10%)"
        else: return "Discrepancia Analítica (> 10%)"

    df['CBE_Calidad'] = np.where(
        apta_piper,
        df['CBE_pct'].apply(clasificar_cbe),
        "Incompleta (Faltan iones mayores)"
    )

    # 4. Porcentajes para Piper (Normalización Ternaria Estricta - Sólo muestras aptas)
    cat_tot = df['Suma_Cationes_meq']
    df['pct_Ca'] = np.where(apta_piper & (cat_tot > 0), (df['Ca_meq_L'] / cat_tot) * 100.0, np.nan)
    df['pct_Mg'] = np.where(apta_piper & (cat_tot > 0), (df['Mg_meq_L'] / cat_tot) * 100.0, np.nan)
    df['pct_Na_K'] = np.where(apta_piper & (cat_tot > 0), (df['Na_K_meq_L'] / cat_tot) * 100.0, np.nan)

    an_piper_tot = df['HCO3_meq_L'] + df['CO3_meq_L'].fillna(0.0) + df['SO4_meq_L'] + df['Cl_meq_L']
    df['pct_HCO3_CO3'] = np.where(apta_piper & (an_piper_tot > 0), ((df['HCO3_meq_L'] + df['CO3_meq_L'].fillna(0.0)) / an_piper_tot) * 100.0, np.nan)
    df['pct_SO4'] = np.where(apta_piper & (an_piper_tot > 0), (df['SO4_meq_L'] / an_piper_tot) * 100.0, np.nan)
    df['pct_Cl'] = np.where(apta_piper & (an_piper_tot > 0), (df['Cl_meq_L'] / an_piper_tot) * 100.0, np.nan)

    # 5. Determinación Jerárquica Dinámica de Facies Hidroquímica (Back 1966 / Custodio & Llamas)
    def clasificar_facies(row):
        if not row.get('Apta_Piper', False):
            falt = row.get('Iones_Faltantes', '')
            return f"Análisis Incompleto ({falt})" if falt else "Análisis Incompleto"

        ca = float(row.get('pct_Ca', 0.0))
        mg = float(row.get('pct_Mg', 0.0))
        na_k = float(row.get('pct_Na_K', 0.0))

        cationes = sorted([
            (ca, "Cálcica"),
            (mg, "Magnésica"),
            (na_k, "Sódica")
        ], key=lambda x: x[0], reverse=True)

        val1_c, nom1_c = cationes[0]
        val2_c, nom2_c = cationes[1]
        val3_c, nom3_c = cationes[2]

        if val1_c >= 50.0:
            cat_dom = nom1_c
        elif (val1_c - val3_c) < 5.0 and (val1_c - val2_c) < 3.0:
            cat_dom = "Mixta Catiónica"
        else:
            cat_dom = f"{nom1_c}-{nom2_c}"

        hco3 = float(row.get('pct_HCO3_CO3', 0.0))
        so4 = float(row.get('pct_SO4', 0.0))
        cl = float(row.get('pct_Cl', 0.0))

        aniones = sorted([
            (hco3, "Bicarbonatada"),
            (so4, "Sulfatada"),
            (cl, "Clorurada")
        ], key=lambda x: x[0], reverse=True)

        val1_a, nom1_a = aniones[0]
        val2_a, nom2_a = aniones[1]
        val3_a, nom3_a = aniones[2]

        if val1_a >= 50.0:
            an_dom = nom1_a
        elif (val1_a - val3_a) < 5.0 and (val1_a - val2_a) < 3.0:
            an_dom = "Mixta Aniónica"
        else:
            an_dom = f"{nom1_a}-{nom2_a}"

        return f"{an_dom} {cat_dom}"

    df['Facies_Piper'] = df.apply(clasificar_facies, axis=1)

    # 5b. Cuadrante del Rombo Central de Piper (Langguth 1966 / Piper 1944)
    def clasificar_rombo_piper(row):
        if not row.get('Apta_Piper', False):
            return "Incompleto"
        ca_mg = float(row.get('pct_Ca', 0.0)) + float(row.get('pct_Mg', 0.0))
        na_k = float(row.get('pct_Na_K', 0.0))
        hco3_co3 = float(row.get('pct_HCO3_CO3', 0.0))
        so4_cl = float(row.get('pct_SO4', 0.0)) + float(row.get('pct_Cl', 0.0))

        if ca_mg >= 50.0 and hco3_co3 >= 50.0:
            return "Oeste - Bicarbonatada Cálcica/Magnésica (Recarga Reciente)"
        elif na_k >= 50.0 and so4_cl >= 50.0:
            return "Este - Clorurada/Sulfatada Sódica (Evolucionada / Salina)"
        elif na_k >= 50.0 and hco3_co3 >= 50.0:
            return "Sur - Bicarbonatada Sódica (Intercambio Catiónico / Ablandamiento)"
        elif ca_mg >= 50.0 and so4_cl >= 50.0:
            return "Norte - Sulfatada/Clorurada Cálcica (Dureza Permanente / Yesos)"
        else:
            return "Centro - Transición / Mezcla Hidroquímica"

    df['Cuadrante_Piper'] = df.apply(clasificar_rombo_piper, axis=1)
    # 6. Índices para Uso Agrícola y Riego
    # Relación de Adsorción de Sodio (RAS / SAR)
    ca_mg_half = (df['Ca_meq_L'] + df['Mg_meq_L']) / 2.0
    na_eff = df['Na_meq_L'] if ('Na_meq_L' in df.columns and df['Na_meq_L'].notna().any()) else df['Na_K_meq_L']
    df['RAS'] = np.where(ca_mg_half > 0, na_eff / np.sqrt(ca_mg_half), np.nan)

    # % Sodio Soluble (%Na)
    cat_suma = df['Suma_Cationes_meq']
    nak_tot = df['Na_K_meq_L'] if ('Na_K_meq_L' in df.columns and df['Na_K_meq_L'].notna().any()) else (df['Na_meq_L'].fillna(0.0) + df['K_meq_L'].fillna(0.0))
    df['Pct_Na_Riego'] = np.where(cat_suma > 0, (nak_tot / cat_suma) * 100.0, np.nan)

    # Carbonato de Sodio Residual (CSR en meq/L)
    # CSR = (HCO3 + CO3) - (Ca + Mg)
    df['CSR'] = (df['HCO3_meq_L'] + df['CO3_meq_L']) - (df['Ca_meq_L'] + df['Mg_meq_L'])

    # Estimación hidrogeológica de CE y SDT a partir de balance iónico si faltan en el análisis de laboratorio
    # Cita oficial: USGS Water-Supply Paper 2254 (Hem, 1985, p. 67) y Standard Methods 1030 E (APHA, 2017)
    if 'CE_uS_cm' not in df.columns or df['CE_uS_cm'].isna().all():
        if estimar_ce_sdt and 'Suma_Cationes_meq' in df.columns and df['Suma_Cationes_meq'].notna().any():
            # Regla canónica Hem (1985): En aguas naturales dulces, 1 meq/L de cationes ≈ 100 µS/cm a 25 °C
            df['CE_uS_cm'] = df['Suma_Cationes_meq'] * 100.0
            df['CE_Estimada'] = True
        else:
            df['CE_uS_cm'] = np.nan
            df['CE_Estimada'] = False
    else:
        df['CE_Estimada'] = False

    if 'SDT_mg_L' not in df.columns or df['SDT_mg_L'].isna().all():
        if estimar_ce_sdt:
            # Suma iónica oficial con pérdida térmica de bicarbonato por evaporación a 180 °C (factor 0.4917)
            ca_mg = df['Ca_mg_L'].fillna(0.0) if 'Ca_mg_L' in df.columns else 0.0
            mg_mg = df['Mg_mg_L'].fillna(0.0) if 'Mg_mg_L' in df.columns else 0.0
            na_mg = df['Na_mg_L'].fillna(0.0) if 'Na_mg_L' in df.columns else 0.0
            k_mg = df['K_mg_L'].fillna(0.0) if 'K_mg_L' in df.columns else 0.0
            cl_mg = df['Cl_mg_L'].fillna(0.0) if 'Cl_mg_L' in df.columns else 0.0
            so4_mg = df['SO4_mg_L'].fillna(0.0) if 'SO4_mg_L' in df.columns else 0.0
            no3_mg = df['NO3_mg_L'].fillna(0.0) if 'NO3_mg_L' in df.columns else 0.0
            hco3_mg = df['HCO3_mg_L'].fillna(0.0) if 'HCO3_mg_L' in df.columns else 0.0
            co3_mg = df['CO3_mg_L'].fillna(0.0) if 'CO3_mg_L' in df.columns else 0.0

            sdt_calc = ca_mg + mg_mg + na_mg + k_mg + cl_mg + so4_mg + no3_mg + co3_mg + (0.4917 * hco3_mg)
            df['SDT_mg_L'] = np.where(sdt_calc > 0, sdt_calc, np.nan)
            df['SDT_Estimado'] = df['SDT_mg_L'].notna()
        else:
            df['SDT_mg_L'] = np.nan
            df['SDT_Estimado'] = False
    else:
        df['SDT_Estimado'] = False

    def clasificar_ras(val, ce=None):
        if pd.isna(val): return "N/D"
        if ce is not None and pd.notna(ce) and float(ce) > 0:
            log_c = np.log10(max(100.0, min(5000.0, float(ce))))
            s1_lim = max(1.0, 18.87 - 4.44 * log_c)
            s2_lim = max(2.0, 31.31 - 6.66 * log_c)
            s3_lim = max(3.0, 43.75 - 8.87 * log_c)
        else:
            s1_lim, s2_lim, s3_lim = 10.0, 18.0, 26.0

        if val < s1_lim: return "S1 - Bajo Riesgo (Excelente)"
        elif val < s2_lim: return "S2 - Riesgo Medio (Bueno)"
        elif val < s3_lim: return "S3 - Riesgo Alto (Dudoso)"
        else: return "S4 - Muy Alto (Inadecuado)"

    def clasificar_csr(val):
        if pd.isna(val): return "N/D"
        if val < 1.25: return "Seguro (Apto para todo suelo)"
        elif val <= 2.50: return "Marginal (Requiere manejo)"
        else: return "Inadecuado (Peligro de sodificación)"

    # Clasificación RAS con ajuste semilogarítmico Richards USSL
    if 'CE_uS_cm' in df.columns and df['CE_uS_cm'].notna().any():
        df['Clasif_RAS'] = df.apply(lambda r: clasificar_ras(r.get('RAS'), r.get('CE_uS_cm')), axis=1)
    else:
        df['Clasif_RAS'] = df['RAS'].apply(clasificar_ras)
    df['Clasif_CSR'] = df['CSR'].apply(clasificar_csr)

    # 7. Diagrama de Gibbs (Ratios en peso mg/L según Gibbs 1970, con fallback a meq/L)
    if 'Na_mg_L' in df.columns and df['Na_mg_L'].notna().any() and 'Ca_mg_L' in df.columns and df['Ca_mg_L'].notna().any():
        k_mg = df['K_mg_L'].fillna(0.0) if 'K_mg_L' in df.columns else 0.0
        denom_gibbs_cat_mg = df['Na_mg_L'] + k_mg + df['Ca_mg_L']
        df['Gibbs_Cationes'] = np.where(denom_gibbs_cat_mg > 0, (df['Na_mg_L'] + k_mg) / denom_gibbs_cat_mg, np.nan)
    elif 'Na_K_meq_L' in df.columns and df['Na_K_meq_L'].notna().any() and 'Ca_meq_L' in df.columns:
        denom_gibbs_cat = df['Na_K_meq_L'] + df['Ca_meq_L']
        df['Gibbs_Cationes'] = np.where(denom_gibbs_cat > 0, df['Na_K_meq_L'] / denom_gibbs_cat, np.nan)
    else:
        denom_gibbs_cat = df['Na_meq_L'].fillna(0.0) + df['K_meq_L'].fillna(0.0) + df['Ca_meq_L']
        df['Gibbs_Cationes'] = np.where(denom_gibbs_cat > 0, (df['Na_meq_L'].fillna(0.0) + df['K_meq_L'].fillna(0.0)) / denom_gibbs_cat, np.nan)

    if 'Cl_mg_L' in df.columns and df['Cl_mg_L'].notna().any() and 'HCO3_mg_L' in df.columns and df['HCO3_mg_L'].notna().any():
        denom_gibbs_an_mg = df['Cl_mg_L'] + df['HCO3_mg_L']
        df['Gibbs_Aniones'] = np.where(denom_gibbs_an_mg > 0, df['Cl_mg_L'] / denom_gibbs_an_mg, np.nan)
    else:
        denom_gibbs_an = df['Cl_meq_L'] + df['HCO3_meq_L']
        df['Gibbs_Aniones'] = np.where(denom_gibbs_an > 0, df['Cl_meq_L'] / denom_gibbs_an, np.nan)

    # 8. Relaciones Molares / Iónicas e Indicadores Geoquímicos (en meq/meq)
    df['rNa_rCl'] = np.where(df['Cl_meq_L'] > 0, df['Na_meq_L'] / df['Cl_meq_L'], np.nan)
    df['rCa_rSO4'] = np.where(df['SO4_meq_L'] > 0, df['Ca_meq_L'] / df['SO4_meq_L'], np.nan)
    hco3_tot = df['HCO3_meq_L'] + df['CO3_meq_L']
    df['rCaMg_rHCO3'] = np.where(hco3_tot > 0, (df['Ca_meq_L'] + df['Mg_meq_L']) / hco3_tot, np.nan)
    df['rMg_rCa'] = np.where(df['Ca_meq_L'] > 0, df['Mg_meq_L'] / df['Ca_meq_L'], np.nan)

    # Índice de Revelle (Cl / HCO3): trazador sensible de salinización e intrusión marina
    df['Indice_Revelle'] = np.where(hco3_tot > 0, df['Cl_meq_L'] / hco3_tot, np.nan)
    def clasif_revelle(val):
        if pd.isna(val): return 'N/D'
        if val < 1.0: return 'Agua Continental Dulce (Sin afectación)'
        elif val <= 2.8: return 'Ligera Salinización'
        elif val <= 6.6: return 'Afectación Salina Moderada'
        else: return 'Fuerte Intrusión Marina / Salinidad Crítica'
    df['Clasif_Revelle'] = df['Indice_Revelle'].apply(clasif_revelle)

    # Dureza Total Calculada como CaCO3 (mg/L)
    df['Dureza_Calculada_mg_L'] = (df['Ca_meq_L'] + df['Mg_meq_L']) * 50.04

    return df

# =============================================================================
# 4. AUDITORÍA NORMATIVA NOM-127-SSA1-2021
# =============================================================================
def auditar_norma_127(df_muestras):
    """
    Evalúa cada muestra frente a los Límites Máximos Permisibles de la NOM-127-SSA1-2021.
    Retorna un diccionario con resumen estadístico y DataFrame detallado con semáforos.
    """
    if df_muestras is None or df_muestras.empty:
        return {}, pd.DataFrame()

    df = df_muestras.copy()
    resultados_auditoria = []

    for idx, row in df.iterrows():
        id_m = str(row.get('Muestra', f"Muestra-{idx+1}"))
        tipo = str(row.get('Tipo_Fuente', 'Agua Subterránea'))

        total_evaluados = 0
        conformes = 0
        alertas = 0
        no_conformes = 0
        parametros_excedidos = []
        parametros_alerta = []

        ph_evaluado = False
        tiene_n_no3 = pd.notna(row.get('N_NO3_mg_L'))

        for p_key, info in LIMITES_NOM_127_2021.items():
            if p_key in ('pH_min', 'pH_max'):
                if ph_evaluado:
                    continue
                val_ph = row.get('pH')
                if pd.isna(val_ph):
                    ph_evaluado = True
                    continue
                try:
                    val_ph = float(val_ph)
                except Exception:
                    ph_evaluado = True
                    continue
                ph_evaluado = True
                if not math.isfinite(val_ph) or val_ph < 0.0:
                    continue
                total_evaluados += 1
                if val_ph < 6.5:
                    no_conformes += 1
                    parametros_excedidos.append(f"pH ({val_ph:.2f} UpH < Mín 6.5)")
                elif val_ph > 8.5:
                    no_conformes += 1
                    parametros_excedidos.append(f"pH ({val_ph:.2f} UpH > Máx 8.5)")
                elif val_ph < 6.7 or val_ph > 8.3:
                    alertas += 1
                    parametros_alerta.append(f"pH ({val_ph:.2f} UpH, próximo a límite 6.5–8.5)")
                else:
                    conformes += 1
                continue

            if p_key == 'NO3' and tiene_n_no3:
                continue

            if p_key == 'SDT':
                if bool(row.get('SDT_Estimado', False)):
                    continue
                val = row.get('SDT_mg_L')
                if pd.isna(val):
                    val = row.get('SDT')
            elif p_key == 'Dureza':
                val = row.get('Dureza_mg_L')
                if pd.isna(val):
                    val = row.get('Dureza')
                if pd.isna(val):
                    val = row.get('Dureza_Calculada_mg_L')
            else:
                if p_key in ('Color', 'Turbiedad', 'E_Coli', 'Coliformes'):
                    col_nom = p_key if p_key in row else f"{p_key}_mg_L"
                else:
                    col_nom = f"{p_key}_mg_L" if f"{p_key}_mg_L" in row else p_key
                val = row.get(col_nom)

            if pd.isna(val):
                continue

            try:
                val = float(val)
            except Exception:
                continue

            if not math.isfinite(val) or val < 0.0:
                continue

            total_evaluados += 1
            lmp = info['lmp']
            tipo_lim = info['tipo']
            fmt_dec = f"{val:.4f}" if lmp > 0 and lmp < 0.05 else f"{val:.3f}"

            if tipo_lim == 'max':
                if lmp == 0.0:  # Microbiológico (debe ser 0)
                    if val > 0:
                        no_conformes += 1
                        parametros_excedidos.append(f"{info['nombre']} ({val:g} {info['unidad']} > {lmp:g})")
                    else:
                        conformes += 1
                else:
                    if val > lmp:
                        no_conformes += 1
                        parametros_excedidos.append(f"{info['nombre']} ({fmt_dec} {info['unidad']} > LMP {lmp})")
                    elif val >= (lmp * 0.80):
                        alertas += 1
                        parametros_alerta.append(f"{info['nombre']} ({fmt_dec} {info['unidad']}, ≥80% LMP)")
                    else:
                        conformes += 1
            elif tipo_lim == 'min':
                if val < lmp:
                    no_conformes += 1
                    parametros_excedidos.append(f"{info['nombre']} ({val:.2f} < Mín {lmp})")
                else:
                    conformes += 1

        if no_conformes > 0:
            estatus_global = "🚨 No Conforme (Excede Norma)"
            color_estatus = "#9f2241"
        elif alertas > 0:
            estatus_global = "⚠️ Alerta Preventiva (≥ 80% LMP)"
            color_estatus = "#d97706"
        elif total_evaluados > 0:
            estatus_global = "✅ Conforme (Dentro de Norma)"
            color_estatus = "#16a34a"
        else:
            estatus_global = "ℹ️ Sin Parámetros Evaluados"
            color_estatus = "#64748b"

        resultados_auditoria.append({
            'Muestra': id_m,
            'Tipo_Fuente': tipo,
            'Estatus_NOM127': estatus_global,
            'Color_Estatus': color_estatus,
            'Total_Evaluados': total_evaluados,
            'Conformes': conformes,
            'Alertas': alertas,
            'No_Conformes': no_conformes,
            'Parametros_Excedidos': "; ".join(parametros_excedidos) if parametros_excedidos else "Ninguno",
            'Parametros_Alerta': "; ".join(parametros_alerta) if parametros_alerta else "Ninguno"
        })

    df_res = pd.DataFrame(resultados_auditoria)
    resumen = {
        'total_muestras': len(df_res),
        'conformes': len(df_res[df_res['Estatus_NOM127'].str.contains(r"Conforme \(Dentro")]),
        'alertas': len(df_res[df_res['Estatus_NOM127'].str.contains("Alerta")]),
        'no_conformes': len(df_res[df_res['Estatus_NOM127'].str.contains("No Conforme")])
    }
    return resumen, df_res


# =============================================================================
# 10. GENERADOR DE PLANTILLA EXCEL OFICIAL (.XLSX)
# =============================================================================
def generar_plantilla_excel_hidroquimica():
    """
    Genera un archivo Excel normalizado en memoria con dos hojas:
      1. Muestras_Hidroquimicas (con encabezados, tipos y datos de ejemplo reales).
      2. Guia_Parametros_NOM127 (definición, LMP y métodos).
    """
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        df_ejemplo = pd.DataFrame([
            {
                'Muestra': 'MANANTIAL-01',
                'Tipo_Fuente': 'Manantial',
                'Fecha': '2026-10-07',
                'Latitud': 19.7485,
                'Longitud': -97.2452,
                'Elevacion_msnm': 1720.0,
                'pH': 7.42,
                'CE_uS_cm': 365.0,
                'SDT_mg_L': 235.0,
                'Dureza_mg_L': 185.0,
                'Ca_mg_L': 52.4,
                'Mg_mg_L': 13.2,
                'Na_mg_L': 14.8,
                'K_mg_L': 2.1,
                'HCO3_mg_L': 210.0,
                'CO3_mg_L': 0.0,
                'Cl_mg_L': 11.5,
                'SO4_mg_L': 18.0,
                'NO3_mg_L': 2.7,
                'F_mg_L': 0.35,
                'As_mg_L': 0.003,
                'Pb_mg_L': 0.002,
                'Fe_mg_L': 0.045,
                'Mn_mg_L': 0.012,
                'Zn_mg_L': 0.080,
                'E_Coli': 0.0
            },
            {
                'Muestra': 'MANANTIAL-02',
                'Tipo_Fuente': 'Manantial',
                'Fecha': '2026-10-07',
                'Latitud': 19.7610,
                'Longitud': -97.2618,
                'Elevacion_msnm': 1680.0,
                'pH': 7.65,
                'CE_uS_cm': 240.0,
                'SDT_mg_L': 156.0,
                'Dureza_mg_L': 120.0,
                'Ca_mg_L': 34.0,
                'Mg_mg_L': 8.5,
                'Na_mg_L': 9.2,
                'K_mg_L': 1.5,
                'HCO3_mg_L': 142.0,
                'CO3_mg_L': 0.0,
                'Cl_mg_L': 7.8,
                'SO4_mg_L': 12.0,
                'NO3_mg_L': 1.9,
                'F_mg_L': 0.20,
                'As_mg_L': 0.002,
                'Pb_mg_L': 0.001,
                'Fe_mg_L': 0.020,
                'Mn_mg_L': 0.005,
                'Zn_mg_L': 0.040,
                'E_Coli': 0.0
            },
            {
                'Muestra': 'POZO-01',
                'Tipo_Fuente': 'Pozo Profundo',
                'Fecha': '2026-10-07',
                'Latitud': 19.7820,
                'Longitud': -97.2890,
                'Elevacion_msnm': 1610.0,
                'pH': 7.85,
                'CE_uS_cm': 720.0,
                'SDT_mg_L': 468.0,
                'Dureza_mg_L': 310.0,
                'Ca_mg_L': 84.0,
                'Mg_mg_L': 24.5,
                'Na_mg_L': 42.0,
                'K_mg_L': 5.2,
                'HCO3_mg_L': 295.0,
                'CO3_mg_L': 0.0,
                'Cl_mg_L': 38.0,
                'SO4_mg_L': 76.0,
                'NO3_mg_L': 8.4,
                'F_mg_L': 0.82,
                'As_mg_L': 0.012,  # Alerta NOM-127
                'Pb_mg_L': 0.004,
                'Fe_mg_L': 0.285,
                'Mn_mg_L': 0.040,
                'Zn_mg_L': 0.105,
                'E_Coli': 3.0  # No conforme microbiológico
            },
            {
                'Muestra': 'POZO-02',
                'Tipo_Fuente': 'Pozo Profundo',
                'Fecha': '2026-10-08',
                'Latitud': 19.7315,
                'Longitud': -97.2105,
                'Elevacion_msnm': 1750.0,
                'pH': 7.20,
                'CE_uS_cm': 1250.0,
                'SDT_mg_L': 812.0,
                'Dureza_mg_L': 520.0,  # Excede dureza NOM-127
                'Ca_mg_L': 142.0,
                'Mg_mg_L': 40.5,
                'Na_mg_L': 88.0,
                'K_mg_L': 7.8,
                'HCO3_mg_L': 340.0,
                'CO3_mg_L': 0.0,
                'Cl_mg_L': 125.0,
                'SO4_mg_L': 220.0,
                'NO3_mg_L': 52.0,  # Excede nitratos (LMP 45.0 mg/L)
                'F_mg_L': 1.65,   # Excede fluoruros
                'As_mg_L': 0.015,  # Excede arsénico
                'Pb_mg_L': 0.008,
                'Fe_mg_L': 0.420,  # Excede hierro
                'Mn_mg_L': 0.180,  # Excede manganeso
                'Zn_mg_L': 0.350,
                'E_Coli': 0.0
            }
        ])
        df_ejemplo.to_excel(writer, sheet_name='Muestras_Hidroquimicas', index=False)

        # Hoja de Guía y Parámetros
        guia_data = []
        for k, v in LIMITES_NOM_127_2021.items():
            guia_data.append({
                'Columna_Excel': f"{k}_mg_L" if k not in ['pH_min', 'pH_max', 'SDT', 'Dureza', 'Color', 'Turbiedad', 'E_Coli', 'Coliformes'] else k,
                'Parametro': v['nombre'],
                'Categoria': v['categoria'],
                'LMP_NOM_127_2021': v['lmp'],
                'Unidades': v['unidad'],
                'Criterio': "Máximo Permisible" if v['tipo'] == 'max' else "Mínimo"
            })
        df_guia = pd.DataFrame(guia_data)
        df_guia.to_excel(writer, sheet_name='Guia_Parametros_NOM127', index=False)

    return output.getvalue()


# =============================================================================
# 11. EXPORTACIÓN PERICIAL: KMZ, SHAPEFILE Y LIBRO EXCEL
# =============================================================================
def generar_kmz_hidrogeoquimico(df_procesado, df_auditoria=None, clave_ac="Acuifero", nom_ac="Acuífero Oficial", geojson_delim=None):
    """
    Genera un archivo KMZ completo para Google Earth Móvil y Desktop:
      - LookAt automático centrado en el acuífero.
      - Puntos 3D con clamping al terreno y simbología doble (Facies y NOM-127).
      - Popups interactivos con tabla HTML de análisis de laboratorio.
      - Polígono perimetral del acuífero oficial (si se suministra).
    """
    if df_procesado is None or df_procesado.empty:
        return b""
    if 'Latitud' not in df_procesado.columns or 'Longitud' not in df_procesado.columns:
        return b""

    df_geo = df_procesado.copy()
    df_geo['Latitud'] = pd.to_numeric(df_geo['Latitud'], errors='coerce')
    df_geo['Longitud'] = pd.to_numeric(df_geo['Longitud'], errors='coerce')
    df_geo = df_geo[
        np.isfinite(df_geo['Latitud']) & np.isfinite(df_geo['Longitud'])
        & df_geo['Latitud'].between(-90.0, 90.0)
        & df_geo['Longitud'].between(-180.0, 180.0)
    ].copy()
    if df_geo.empty:
        return b""

    c_lat = float(df_geo['Latitud'].mean())
    c_lon = float(df_geo['Longitud'].mean())

    lat_min, lat_max = df_geo['Latitud'].min(), df_geo['Latitud'].max()
    lon_min, lon_max = df_geo['Longitud'].min(), df_geo['Longitud'].max()
    diag_km = math.sqrt((lat_max - lat_min)**2 + (lon_max - lon_min)**2) * 111.0
    alt_range = max(14000, int(diag_km * 2500))

    if 'Estatus_NOM127' not in df_geo.columns and df_auditoria is not None and not df_auditoria.empty:
        cols_aud = [c for c in ['Estatus_NOM127', 'Parametros_Excedidos', 'Parametros_Alerta'] if c in df_auditoria.columns]
        if df_geo.index.isin(df_auditoria.index).all():
            df_geo[cols_aud] = df_auditoria.reindex(df_geo.index)[cols_aud]
        else:
            claves_m = ['Muestra', 'Fecha'] if ('Fecha' in df_geo.columns and 'Fecha' in df_auditoria.columns) else ['Muestra']
            aud_dedup = df_auditoria[claves_m + cols_aud].drop_duplicates(subset=claves_m, keep='first')
            df_geo = df_geo.merge(aud_dedup, on=claves_m, how='left')

    def _kml_cdata(html_fragment):
        seguro = str(html_fragment or "").replace("]]>", "]]]]><![CDATA[>")
        return f"<![CDATA[{seguro}]]>"

    clave_esc = html.escape(str(clave_ac))
    kml = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        '<Document>',
        f'  <name>Análisis Hidrogeoquímico - {html.escape(str(nom_ac))} ({clave_esc})</name>',
        '  <open>1</open>',
        '  <LookAt>',
        f'    <longitude>{c_lon:.6f}</longitude>',
        f'    <latitude>{c_lat:.6f}</latitude>',
        '    <altitude>0</altitude>',
        '    <heading>0</heading>',
        '    <tilt>20</tilt>',
        f'    <range>{alt_range}</range>',
        '    <altitudeMode>clampToGround</altitudeMode>',
        '  </LookAt>',
        '  <Style id="est-conf"><IconStyle><scale>0.9</scale><color>ff34a853</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle></Style>',
        '  <Style id="est-alert"><IconStyle><scale>0.9</scale><color>ff00a5ff</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle></Style>',
        '  <Style id="est-noconf"><IconStyle><scale>1.0</scale><color>ff2222b0</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle></Style>',
        '  <Style id="est-bic-ca"><IconStyle><scale>0.9</scale><color>ffd35400</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle></Style>',
        '  <Style id="est-clor-na"><IconStyle><scale>0.9</scale><color>ff1665d9</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle></Style>',
        '  <Style id="est-fac-gral"><IconStyle><scale>0.85</scale><color>ff7e3af2</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle></Style>'
    ]

    # Polígono oficial
    if geojson_delim and 'geometry' in geojson_delim:
        geom = geojson_delim['geometry']
        kml.append('  <Folder><name>1. Límite Oficial del Acuífero</name>')
        kml.append('    <Placemark>')
        kml.append(f'      <name>Polígono Oficial ({clave_esc})</name>')
        kml.append('      <Style><LineStyle><color>ff321c69</color><width>2.5</width></LineStyle><PolyStyle><color>22321c69</color><fill>1</fill><outline>1</outline></PolyStyle></Style>')
        def _polygon_kml(rings, indent="      "):
            outer_str = " ".join(f"{c[0]},{c[1]},0" for c in rings[0])
            partes = [
                f"{indent}<Polygon><altitudeMode>clampToGround</altitudeMode>"
                f"<outerBoundaryIs><LinearRing><coordinates>{outer_str}</coordinates></LinearRing></outerBoundaryIs>"
            ]
            for hole in rings[1:]:
                hole_str = " ".join(f"{c[0]},{c[1]},0" for c in hole)
                partes.append(f"{indent}<innerBoundaryIs><LinearRing><coordinates>{hole_str}</coordinates></LinearRing></innerBoundaryIs>")
            partes.append(f"{indent}</Polygon>")
            return "".join(partes)

        if geom['type'] == 'Polygon' and geom.get('coordinates'):
            kml.append(_polygon_kml(geom['coordinates'], "      "))
        elif geom['type'] == 'MultiPolygon' and geom.get('coordinates'):
            kml.append('      <MultiGeometry>')
            for poly in geom['coordinates']:
                if poly:
                    kml.append(_polygon_kml(poly, "        "))
            kml.append('      </MultiGeometry>')
        kml.append('    </Placemark>')
        kml.append('  </Folder>')

    def _fmt_kmz(row_obj, col_name, fmt_spec, fallback="N/D"):
        val = row_obj.get(col_name, np.nan)
        try:
            f_val = float(val)
            if not math.isfinite(f_val):
                return fallback
            return format(f_val, fmt_spec)
        except (TypeError, ValueError):
            return fallback

    # Carpeta Facies
    kml.append('  <Folder><name>2. Muestras por Facies Hidroquímica (Piper)</name>')
    for _, r in df_geo.iterrows():
        id_m = html.escape(str(r.get('Muestra', 'Muestra')))
        facies = str(r.get('Facies_Piper', 'N/D'))
        facies_esc = html.escape(facies)
        fuente_esc = html.escape(str(r.get('Tipo_Fuente', 'Captación')))
        cbe_cal_esc = html.escape(str(r.get('CBE_Calidad', '')))
        clasif_ras_esc = html.escape(str(r.get('Clasif_RAS', '')))
        lat = float(r['Latitud'])
        lon = float(r['Longitud'])
        s_id = "#est-bic-ca" if "Bicarbonatada Cálcica" in facies else ("#est-clor-na" if "Clorurada Sódica" in facies else "#est-fac-gral")

        desc = _kml_cdata(f"""
        <div style="font-family: Arial, sans-serif; font-size: 12px; color: #1e293b; max-width: 320px;">
          <div style="background: #691C32; color: white; padding: 6px 10px; font-weight: bold; border-radius: 4px 4px 0 0;">
            🧪 {id_m} ({fuente_esc})
          </div>
          <div style="padding: 8px; border: 1px solid #cbd5e1; border-top: none; background: #ffffff;">
            <b>Facies Piper:</b> <span style="color:#691C32; font-weight:bold;">{facies_esc}</span><br>
            <b>Balance Iónico (CBE):</b> {_fmt_kmz(r, 'CBE_pct', '+.2f')}% ({cbe_cal_esc})<br>
            <b>SDT:</b> {_fmt_kmz(r, 'SDT_mg_L', ',.1f')} mg/L | <b>CE:</b> {_fmt_kmz(r, 'CE_uS_cm', ',.0f')} µS/cm<br>
            <b>Dureza Total:</b> {_fmt_kmz(r, 'Dureza_mg_L', ',.1f')} mg/L CaCO₃<br>
            <hr style="border:0; border-top:1px dashed #cbd5e1; margin:6px 0;">
            <b>Cationes (mg/L):</b> Ca={_fmt_kmz(r, 'Ca_mg_L', '.1f')}, Mg={_fmt_kmz(r, 'Mg_mg_L', '.1f')}, Na={_fmt_kmz(r, 'Na_mg_L', '.1f')}, K={_fmt_kmz(r, 'K_mg_L', '.1f')}<br>
            <b>Aniones (mg/L):</b> HCO₃={_fmt_kmz(r, 'HCO3_mg_L', '.1f')}, Cl={_fmt_kmz(r, 'Cl_mg_L', '.1f')}, SO₄={_fmt_kmz(r, 'SO4_mg_L', '.1f')}<br>
            <hr style="border:0; border-top:1px dashed #cbd5e1; margin:6px 0;">
            <b>Riego:</b> RAS={_fmt_kmz(r, 'RAS', '.2f')} ({clasif_ras_esc}) | CSR={_fmt_kmz(r, 'CSR', '+.2f')} meq/L
          </div>
        </div>
        """)

        kml.append('    <Placemark>')
        kml.append(f'      <name>{id_m} - {facies_esc}</name>')
        kml.append(f'      <styleUrl>{s_id}</styleUrl>')
        kml.append(f'      <description>{desc}</description>')
        kml.append(f'      <Point><altitudeMode>clampToGround</altitudeMode><coordinates>{lon:.6f},{lat:.6f},0</coordinates></Point>')
        kml.append('    </Placemark>')
    kml.append('  </Folder>')

    # Carpeta NOM-127
    kml.append('  <Folder><name>3. Semáforo Normativo NOM-127-SSA1-2021</name>')
    for _, r in df_geo.iterrows():
        id_m = html.escape(str(r.get('Muestra', 'Muestra')))
        estatus = str(r.get('Estatus_NOM127', 'N/D'))
        estatus_esc = html.escape(estatus)
        exc_esc = html.escape(str(r.get('Parametros_Excedidos', 'Ninguno')))
        lat = float(r['Latitud'])
        lon = float(r['Longitud'])

        if "No Conforme" in estatus:
            s_id = "#est-noconf"
            color_badge = "#991b1b"
        elif "Alerta" in estatus:
            s_id = "#est-alert"
            color_badge = "#b45309"
        else:
            s_id = "#est-conf"
            color_badge = "#166534"

        desc = _kml_cdata(f"""
        <div style="font-family: Arial, sans-serif; font-size: 12px; color: #1e293b; max-width: 320px;">
          <div style="background: {color_badge}; color: white; padding: 6px 10px; font-weight: bold; border-radius: 4px 4px 0 0;">
            🚨 {id_m} - Dictamen NOM-127-SSA1-2021
          </div>
          <div style="padding: 8px; border: 1px solid #cbd5e1; border-top: none; background: #ffffff;">
            <b>Dictamen Sanitario:</b> <span style="color:{color_badge}; font-weight:bold;">{estatus_esc}</span><br>
            <b>Parámetros Fuera de Norma:</b> <span style="color:#b91c1c;">{exc_esc}</span><br>
            <hr style="border:0; border-top:1px dashed #cbd5e1; margin:6px 0;">
            <b>Arsénico:</b> {_fmt_kmz(r, 'As_mg_L', '.4f')} mg/L (LMP 0.010)<br>
            <b>Fluoruros:</b> {_fmt_kmz(r, 'F_mg_L', '.2f')} mg/L (LMP 1.5)<br>
            <b>Hierro:</b> {_fmt_kmz(r, 'Fe_mg_L', '.3f')} mg/L (LMP 0.300)<br>
            <b>E. coli:</b> {_fmt_kmz(r, 'E_Coli', '.1f')} NMP/100 mL (LMP 0)<br>
          </div>
        </div>
        """)

        kml.append('    <Placemark>')
        kml.append(f'      <name>{id_m} - {estatus_esc}</name>')
        kml.append(f'      <styleUrl>{s_id}</styleUrl>')
        kml.append(f'      <description>{desc}</description>')
        kml.append(f'      <Point><altitudeMode>clampToGround</altitudeMode><coordinates>{lon:.6f},{lat:.6f},0</coordinates></Point>')
        kml.append('    </Placemark>')
    kml.append('  </Folder>')

    kml.append('</Document>')
    kml.append('</kml>')

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('doc.kml', "\n".join(kml).encode('utf-8'))
    buf.seek(0)
    return buf.getvalue()


def generar_shapefile_hidrogeoquimico(df_procesado, df_auditoria=None, nombre_base="muestras_hidroquimicas"):
    """
    Genera un archivo Shapefile (.zip) con geometría puntual y tabla de atributos completa.
    """
    import tempfile
    import zipfile
    import os
    import shutil
    import geopandas as gpd
    from shapely.geometry import Point

    if df_procesado is None or df_procesado.empty:
        return b""
    if 'Latitud' not in df_procesado.columns or 'Longitud' not in df_procesado.columns:
        return b""

    df_geo = df_procesado.copy()
    df_geo['Latitud'] = pd.to_numeric(df_geo['Latitud'], errors='coerce')
    df_geo['Longitud'] = pd.to_numeric(df_geo['Longitud'], errors='coerce')
    df_geo = df_geo[
        np.isfinite(df_geo['Latitud']) & np.isfinite(df_geo['Longitud'])
        & df_geo['Latitud'].between(-90.0, 90.0)
        & df_geo['Longitud'].between(-180.0, 180.0)
    ].copy()
    if df_geo.empty:
        return b""

    if df_auditoria is not None and not df_auditoria.empty and 'Estatus_NOM127' not in df_geo.columns:
        cols_aud = [c for c in ['Estatus_NOM127', 'Parametros_Excedidos'] if c in df_auditoria.columns]
        if df_geo.index.isin(df_auditoria.index).all():
            df_geo[cols_aud] = df_auditoria.reindex(df_geo.index)[cols_aud]
        else:
            claves_m = ['Muestra', 'Fecha'] if ('Fecha' in df_geo.columns and 'Fecha' in df_auditoria.columns) else ['Muestra']
            aud_dedup = df_auditoria[claves_m + cols_aud].drop_duplicates(subset=claves_m, keep='first')
            df_geo = df_geo.merge(aud_dedup, on=claves_m, how='left')

    rename_dbf = {
        'Muestra': 'MUESTRA',
        'Tipo_Fuente': 'TIPO_FUEN',
        'Fecha': 'FECHA',
        'Latitud': 'LATITUD',
        'Longitud': 'LONGITUD',
        'Elevacion': 'ELEV_MSNM',
        'pH': 'PH',
        'CE_uS_cm': 'CE_US_CM',
        'SDT_mg_L': 'SDT_MG_L',
        'Dureza_mg_L': 'DUREZA_MG',
        'Ca_mg_L': 'CA_MG_L',
        'Mg_mg_L': 'MG_MG_L',
        'Na_mg_L': 'NA_MG_L',
        'K_mg_L': 'K_MG_L',
        'HCO3_mg_L': 'HCO3_MG_L',
        'CO3_mg_L': 'CO3_MG_L',
        'Cl_mg_L': 'CL_MG_L',
        'SO4_mg_L': 'SO4_MG_L',
        'NO3_mg_L': 'NO3_MG_L',
        'F_mg_L': 'F_MG_L',
        'As_mg_L': 'AS_MG_L',
        'Pb_mg_L': 'PB_MG_L',
        'Fe_mg_L': 'FE_MG_L',
        'Mn_mg_L': 'MN_MG_L',
        'Zn_mg_L': 'ZN_MG_L',
        'E_Coli': 'E_COLI',
        'Suma_Cationes_meq': 'SUM_CAT_ME',
        'Suma_Aniones_meq': 'SUM_ANI_ME',
        'CBE_pct': 'CBE_PCT',
        'CBE_Calidad': 'CBE_CALID',
        'Facies_Piper': 'FACIES_PIP',
        'Cuadrante_Piper': 'CUAD_PIPER',
        'Apta_Piper': 'APTA_PIP',
        'Iones_Faltantes': 'FALTANTES',
        'RAS': 'RAS_SAR',
        'Clasif_RAS': 'CLASIF_RAS',
        'Pct_Na_Riego': 'PCT_NA_RIE',
        'CSR': 'CSR_MEQ_L',
        'Clasif_CSR': 'CLASIF_CSR',
        'Gibbs_Cationes': 'GIBBS_CAT',
        'Gibbs_Aniones': 'GIBBS_ANI',
        'rNa_rCl': 'R_NA_CL',
        'rCa_rSO4': 'R_CA_SO4',
        'Indice_Revelle': 'IND_REVELL',
        'Clasif_Revelle': 'CLAS_REVEL',
        'Estatus_NOM127': 'NOM127_EST',
        'Parametros_Excedidos': 'NOM127_EXC'
    }

    cols_to_keep = [c for c in df_geo.columns if c in rename_dbf]
    df_dbf = df_geo[cols_to_keep].copy().rename(columns=rename_dbf)

    def _truncar_utf8_dbf(val, max_bytes=254):
        if pd.isna(val):
            return ""
        s = str(val)
        if s in ("nan", "None", "NaT", "<NA>"):
            return ""
        raw = s.encode("utf-8")
        if len(raw) <= max_bytes:
            return s
        return raw[:max_bytes].decode("utf-8", errors="ignore")

    for col in df_dbf.select_dtypes(include=['object', 'string']).columns:
        df_dbf[col] = df_dbf[col].map(_truncar_utf8_dbf)

    geometrias = [Point(xy) for xy in zip(df_geo['Longitud'], df_geo['Latitud'])]
    gdf = gpd.GeoDataFrame(df_dbf, geometry=geometrias, crs="EPSG:4326")

    temp_dir = tempfile.mkdtemp()
    buf_zip = io.BytesIO()
    try:
        shp_base = os.path.join(temp_dir, f"{nombre_base}")
        shp_file = f"{shp_base}.shp"
        gdf.to_file(shp_file, driver='ESRI Shapefile', encoding='utf-8')

        with zipfile.ZipFile(buf_zip, 'w', zipfile.ZIP_DEFLATED) as zf:
            for fname in os.listdir(temp_dir):
                full_p = os.path.join(temp_dir, fname)
                zf.write(full_p, arcname=fname)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    buf_zip.seek(0)
    return buf_zip.getvalue()


def generar_reporte_excel_hidrogeoquimico(df_procesado, df_auditoria=None, clave_ac="Acuifero", nom_ac="Acuífero Oficial"):
    """
    Genera un libro técnico Excel (.xlsx) estructurado en 5 hojas analíticas.
    """
    out = io.BytesIO()
    df_proc_seguro = _sanear_df_excel(df_procesado)
    df_aud_seguro = _sanear_df_excel(df_auditoria) if df_auditoria is not None else None
    with pd.ExcelWriter(out, engine='openpyxl') as writer:
        if df_aud_seguro is not None and not df_aud_seguro.empty:
            df_aud_seguro.to_excel(writer, sheet_name='Auditoria_NOM127', index=False)
        df_proc_seguro.to_excel(writer, sheet_name='Resultados_Completos', index=False)

        cols_meq = ['Muestra', 'Tipo_Fuente', 'Apta_Piper', 'Iones_Faltantes', 'Facies_Piper', 'Cuadrante_Piper', 'CBE_pct', 'CBE_Calidad',
                    'Ca_meq_L', 'Mg_meq_L', 'Na_meq_L', 'K_meq_L', 'Suma_Cationes_meq',
                    'HCO3_meq_L', 'CO3_meq_L', 'Cl_meq_L', 'SO4_meq_L', 'NO3_meq_L', 'Suma_Aniones_meq']
        c_meq_pres = [c for c in cols_meq if c in df_proc_seguro.columns]
        df_proc_seguro[c_meq_pres].to_excel(writer, sheet_name='Concentraciones_meq_L', index=False)

        cols_riego = ['Muestra', 'Tipo_Fuente', 'CE_uS_cm', 'SDT_mg_L', 'RAS', 'Clasif_RAS', 'Pct_Na_Riego', 'CSR', 'Clasif_CSR']
        c_r_pres = [c for c in cols_riego if c in df_proc_seguro.columns]
        df_proc_seguro[c_r_pres].to_excel(writer, sheet_name='Aptitud_Riego_Agricola', index=False)

        cols_geoq = ['Muestra', 'Tipo_Fuente', 'rNa_rCl', 'rCa_rSO4', 'rCaMg_rHCO3', 'rMg_rCa', 'Indice_Revelle', 'Clasif_Revelle', 'Gibbs_Cationes', 'Gibbs_Aniones']
        c_g_pres = [c for c in cols_geoq if c in df_proc_seguro.columns]
        df_proc_seguro[c_g_pres].to_excel(writer, sheet_name='Geoquimica_Relaciones', index=False)

    return out.getvalue()
