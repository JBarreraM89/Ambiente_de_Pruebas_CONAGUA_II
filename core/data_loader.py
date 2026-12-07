# -*- coding: utf-8 -*-
"""
Core Data Loader optimizado para Streamlit Cloud.
Usa predicate pushdown con inspección de esquema (PyArrow).

Cambios respecto a la versión anterior:
- `cargar_fraccion`: UNA sola lectura filtrada según el tipo real de la columna de
  clave. Un resultado vacío es un resultado válido (ya no dispara la lectura
  completa del parquet, que en unidades_riego/municipios pesa 60-80 MB). La
  lectura completa solo ocurre si el filtro lanza una excepción.
- Normalización de claves unificada (`normalizar_clave` / `normalizar_serie_clave`):
  sin el `.replace('.0', '')` literal y sin '0nan' para valores nulos.
- Sin `except:` desnudos: los errores se registran con `logging`.
- CSV con respaldo de codificación (utf-8-sig -> cp1252).
- `cargar_datos_maestros` avisa con st.error si falta el archivo.

Contratos que se conservan (para no romper las páginas):
- `cargar_excel/csv/parquet` devuelven None si fallan.
- `cargar_fraccion` devuelve None si no existe la capa y un GeoDataFrame vacío si la
  capa no tiene columna de clave.
- `cargar_historico_excel` sigue devolviendo {"error_columnas": True, ...} cuando
  faltan columnas.
"""

import logging
import re
import threading
from pathlib import Path
from typing import Optional

import geopandas as gpd
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import streamlit as st

logger = logging.getLogger(__name__)

DIRECTORIO_RAIZ = Path(__file__).resolve().parent.parent
CARPETA_DATOS = DIRECTORIO_RAIZ / "data"

COLUMNAS_CLAVE = ("CLV_ACUI", "CLAVE_SIGM", "CLAVE", "CLVE_ACUIF")
_VALORES_NULOS = ["", "nan", "none", "<na>", "nat"]


# ==========================================
# NORMALIZACIÓN DE CLAVES
# ==========================================
def normalizar_clave(val, padding: int = 4) -> str:
    """Normaliza una clave de acuífero a texto con ceros a la izquierda ('101.0' -> '0101').

    Mantiene coherencia exacta con `normalizar_serie_clave`: elimina sufijo '.0+' sin truncar
    decimales no enteros y devuelve '' si el valor es nulo.
    """
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    texto = str(val).strip()
    if texto.lower() in _VALORES_NULOS:
        return ""
    texto = re.sub(r"\.0+$", "", texto)
    if texto.lower() in _VALORES_NULOS:
        return ""
    return texto.zfill(padding)


def normalizar_serie_clave(serie: pd.Series, padding: int = 4) -> pd.Series:
    """Versión vectorizada de `normalizar_clave`. Los nulos quedan como ''."""
    s = serie.astype("string").str.strip().fillna("")
    s = s.str.replace(r"\.0+$", "", regex=True)
    s = s.mask(s.str.lower().isin(_VALORES_NULOS), "")
    s = s.mask(s != "", s.str.zfill(padding))
    return s.astype(object)


class _OmitirCache(Exception):
    """Señal interna para evitar que @st.cache_data/resource guarde fallos transitorios."""


# ==========================================
# DATOS MAESTROS
# ==========================================
def _leer_gdf_maestro() -> Optional[gpd.GeoDataFrame]:
    """Lectura cruda (sin caché) del GeoDataFrame maestro: GeoParquet y, si no, GeoJSON."""
    ruta = CARPETA_DATOS / "Acuiferos_Dashboard_V4.parquet"
    if ruta.exists():
        return gpd.read_parquet(ruta)
    ruta_alt = CARPETA_DATOS / "Acuiferos_Dashboard_V4.geojson"
    if ruta_alt.exists():
        logger.warning("Usando GeoJSON como respaldo; convertir a GeoParquet mejora la velocidad.")
        return gpd.read_file(ruta_alt)
    return None


@st.cache_resource(show_spinner=False, max_entries=1, ttl=3600)
def _leer_datos_maestros_compartido() -> gpd.GeoDataFrame:
    gdf = _leer_gdf_maestro()
    if gdf is None:
        raise _OmitirCache("No se encontró Acuiferos_Dashboard_V4")
    return gdf


def obtener_datos_maestros_compartidos() -> Optional[gpd.GeoDataFrame]:
    """Devuelve el GeoDataFrame maestro compartido (solo lectura, sin copiar en cada llamada).

    Ahorra RAM en Streamlit Cloud; usar `.copy()` si se requiere mutar el resultado.
    """
    try:
        return _leer_datos_maestros_compartido()
    except _OmitirCache:
        st.error("❌ No se encontró 'Acuiferos_Dashboard_V4.parquet' (ni .geojson) en la carpeta data/.")
        return None


def cargar_datos_maestros() -> Optional[gpd.GeoDataFrame]:
    """GeoDataFrame maestro de acuíferos (copia segura desde el recurso único en RAM)."""
    gdf = obtener_datos_maestros_compartidos()
    return gdf.copy() if gdf is not None else None


cargar_datos_maestros.clear = _leer_datos_maestros_compartido.clear  # compatibilidad con .clear()
obtener_datos_maestros_compartidos.clear = _leer_datos_maestros_compartido.clear


_LRU_LOCK = threading.Lock()
_MARCADORES_ACOMPANANTES = (".ok", ".ver", ".empty")


def limpiar_cache_disco_lru(carpeta: Path, max_mb: float = 200.0, preservar_nombres: Optional[set] = None) -> None:
    """Aplica cuota de disco LRU en `carpeta`: si excede `max_mb`, elimina los más antiguos hasta 80%."""
    try:
        carpeta = Path(carpeta)
        if not carpeta.exists() or not carpeta.is_dir():
            return
        max_bytes = int(float(max_mb) * 1024 * 1024)
        objetivo_bytes = int(max_bytes * 0.80)
        preservar = {str(n) for n in (preservar_nombres or set())}

        with _LRU_LOCK:
            grupos: dict[Path, dict] = {}
            marcadores_sueltos: list[tuple[float, int, Path]] = []
            total_bytes = 0

            for p in carpeta.iterdir():
                if not p.is_file() or p.name in preservar:
                    continue
                try:
                    st_info = p.stat()
                except OSError:
                    continue
                sz = int(st_info.st_size)
                ts = max(float(getattr(st_info, "st_atime", 0.0)), float(st_info.st_mtime))
                total_bytes += sz
                suf = p.suffix.lower()
                if suf in _MARCADORES_ACOMPANANTES:
                    marcadores_sueltos.append((ts, sz, p))
                else:
                    clave_base = p.with_suffix("")
                    entry = grupos.setdefault(clave_base, {"ts": 0.0, "sz": 0, "files": []})
                    entry["ts"] = max(entry["ts"], ts)
                    entry["sz"] += sz
                    entry["files"].append(p)

            # Emparejar marcadores con su archivo primario; podar .ok/.ver huérfanos
            for ts_m, sz_m, p_m in marcadores_sueltos:
                clave_base = p_m.with_suffix("")
                if clave_base in grupos:
                    entry = grupos[clave_base]
                    entry["ts"] = max(entry["ts"], ts_m)
                    entry["sz"] += sz_m
                    entry["files"].append(p_m)
                elif p_m.suffix.lower() in (".ok", ".ver"):
                    try:
                        p_m.unlink()
                        total_bytes = max(0, total_bytes - sz_m)
                    except OSError:
                        pass
                else:
                    # .empty independiente es caché válida de ausencia de geometrías
                    grupos[p_m] = {"ts": ts_m, "sz": sz_m, "files": [p_m]}

            if total_bytes <= max_bytes:
                return

            entradas = sorted(grupos.values(), key=lambda g: g["ts"])
            for entry in entradas:
                if total_bytes <= objetivo_bytes:
                    break
                for fp in entry["files"]:
                    try:
                        sz_fp = int(fp.stat().st_size) if fp.exists() else 0
                        fp.unlink()
                        total_bytes = max(0, total_bytes - sz_fp)
                    except OSError:
                        continue
    except Exception:
        logger.debug("Limpieza LRU omitida en %s", carpeta, exc_info=True)


# ==========================================
# FRACCIONES (CAPAS GRANDES, FILTRADAS POR ACUÍFERO)
# ==========================================
def _valores_filtro(tipo: pa.DataType, clave: str) -> list:
    """Valores equivalentes de la clave según el tipo de la columna en el parquet."""
    if pa.types.is_integer(tipo):
        try:
            return [int(clave)]
        except ValueError:
            return []
    if pa.types.is_floating(tipo):
        try:
            return [float(clave)]
        except ValueError:
            return []
    sin_ceros = clave.lstrip("0") or "0"
    variantes = [clave] if sin_ceros == clave else [clave, sin_ceros]
    # Cubrir cadenas tipo '101.0', '0101.0', padding 5 dígitos o espacios marginales
    variantes.extend([f"{v}.0" for v in list(variantes)])
    if len(clave) < 5:
        variantes.append(clave.zfill(5))
    variantes.extend([f" {clave}", f"{clave} "])
    return list(dict.fromkeys(variantes))


_MAX_BYTES_FULLSCAN_FRACCION = 20 * 1024 * 1024


@st.cache_data(show_spinner=False, max_entries=12, ttl=3600)
def _cargar_fraccion_cache(nombre_capa: str, clave_norm: str):
    ruta = CARPETA_DATOS / f"Fracciones_{nombre_capa}.parquet"
    if not ruta.exists():
        raise _OmitirCache(f"No existe {ruta.name}")

    col_cve = None
    try:
        esquema = pq.read_schema(ruta)
        col_cve = next((c for c in COLUMNAS_CLAVE if c in esquema.names), None)
        if col_cve is None:
            return gpd.GeoDataFrame()  # la capa no trae clave de acuífero
        valores = _valores_filtro(esquema.field(col_cve).type, clave_norm)
        if not valores:
            return gpd.GeoDataFrame()
        # Un resultado vacío es válido: el acuífero simplemente no tiene elementos en la capa.
        return gpd.read_parquet(ruta, filters=[(col_cve, "in", valores)])
    except Exception as exc:
        tam_bytes = ruta.stat().st_size if ruta.exists() else 0
        if tam_bytes > _MAX_BYTES_FULLSCAN_FRACCION:
            logger.error(
                "Filtro por parquet falló en '%s' (%.1f MB); lectura completa bloqueada para evitar OOM.",
                nombre_capa,
                tam_bytes / (1024 * 1024),
                exc_info=True,
            )
            raise _OmitirCache(f"Filtro fallido en capa pesada {ruta.name}") from exc
        logger.warning("Filtro por parquet falló en '%s'; usando respaldo en memoria (capa pequeña).", nombre_capa)

    # Respaldo solo para capas pequeñas (<= 20 MB) si el filtro lanzó excepción.
    try:
        gdf = gpd.read_parquet(ruta)
    except Exception as exc:
        raise _OmitirCache(f"Fallo leyendo {ruta.name}") from exc
    col = col_cve or next((c for c in COLUMNAS_CLAVE if c in gdf.columns), None)
    if col is None:
        return gpd.GeoDataFrame()
    return gdf[normalizar_serie_clave(gdf[col]) == clave_norm].copy()


def cargar_fraccion(nombre_capa: str, clave_ac=None, permitir_completa: bool = False):
    """Capa 'Fracciones_<nombre_capa>.parquet' filtrada por acuífero.

    Normaliza la clave ANTES de entrar al caché y rechaza claves vacías/nulas para evitar
    cargas completas accidentales (salvo `permitir_completa=True` explícito).
    """
    clave_norm = normalizar_clave(clave_ac) if clave_ac is not None else ""
    if not clave_norm:
        if not permitir_completa:
            return gpd.GeoDataFrame()
        ruta = CARPETA_DATOS / f"Fracciones_{nombre_capa}.parquet"
        return gpd.read_parquet(ruta) if ruta.exists() else None
    try:
        return _cargar_fraccion_cache(nombre_capa, clave_norm)
    except _OmitirCache:
        return None


cargar_fraccion.clear = _cargar_fraccion_cache.clear  # compatibilidad con .clear()


# ==========================================
# TABLAS (EXCEL / CSV / PARQUET)
# ==========================================
def _normalizar_tupla_cols(columns) -> Optional[tuple]:
    if columns is None:
        return None
    cols = tuple(dict.fromkeys(str(c) for c in columns if c is not None))
    return cols or None


@st.cache_data(show_spinner=False, max_entries=5, ttl=3600)
def _cargar_excel_cache(
    nombre_archivo: str,
    col_cve: Optional[str] = None,
    padding: int = 4,
    columns: Optional[tuple] = None,
):
    ruta = CARPETA_DATOS / nombre_archivo
    if not ruta.exists():
        logger.warning("No existe %s", ruta)
        raise _OmitirCache(nombre_archivo)
    try:
        if columns:
            cols_hdr = pd.read_excel(ruta, nrows=0).columns.tolist()
            cols_leer = [c for c in columns if c in cols_hdr]
            df = pd.read_excel(ruta, usecols=cols_leer) if cols_leer else pd.DataFrame(columns=list(columns))
        else:
            df = pd.read_excel(ruta)
    except Exception as exc:
        logger.exception("No se pudo leer el Excel %s", nombre_archivo)
        raise _OmitirCache(nombre_archivo) from exc
    if col_cve and col_cve in df.columns:
        df[col_cve] = normalizar_serie_clave(df[col_cve], padding)
    return df


def cargar_excel(
    nombre_archivo: str,
    col_cve: Optional[str] = None,
    padding: int = 4,
    columns=None,
):
    """Lee un Excel de data/ (con column pruning opcional). Normaliza `col_cve` si existe."""
    try:
        return _cargar_excel_cache(nombre_archivo, col_cve, padding, _normalizar_tupla_cols(columns))
    except _OmitirCache:
        return None


cargar_excel.clear = _cargar_excel_cache.clear


def _leer_csv_robusto(
    ruta: Path,
    usecols: Optional[list] = None,
    col_cve: Optional[str] = None,
) -> pd.DataFrame:
    """Lee un CSV probando utf-8-sig, cp1252 y latin1 con column pruning y tipo texto en clave."""
    kwargs = {"low_memory": False}
    if usecols:
        kwargs["usecols"] = usecols
    if col_cve:
        kwargs["dtype"] = {col_cve: str}
    ultimo_err = None
    for enc in ("utf-8-sig", "cp1252", "latin1"):
        try:
            return pd.read_csv(ruta, encoding=enc, **kwargs)
        except UnicodeDecodeError as exc:
            ultimo_err = exc
    raise ultimo_err  # pragma: no cover


@st.cache_data(show_spinner=False, max_entries=5, ttl=3600)
def _cargar_csv_cache(
    nombre_archivo: str,
    col_cve: Optional[str] = None,
    padding: int = 4,
    columns: Optional[tuple] = None,
):
    ruta = CARPETA_DATOS / nombre_archivo
    if not ruta.exists():
        logger.warning("No existe %s", ruta)
        raise _OmitirCache(nombre_archivo)
    try:
        cols_leer = list(columns) if columns else None
        df = _leer_csv_robusto(ruta, usecols=cols_leer, col_cve=col_cve)
    except Exception as exc:
        logger.exception("No se pudo leer el CSV %s", nombre_archivo)
        raise _OmitirCache(nombre_archivo) from exc
    if col_cve and col_cve in df.columns:
        df[col_cve] = normalizar_serie_clave(df[col_cve], padding)
    return df


def cargar_csv(
    nombre_archivo: str,
    col_cve: Optional[str] = None,
    padding: int = 4,
    columns=None,
):
    """Lee un CSV de data/ (con column pruning opcional). Normaliza `col_cve` si existe."""
    try:
        return _cargar_csv_cache(nombre_archivo, col_cve, padding, _normalizar_tupla_cols(columns))
    except _OmitirCache:
        return None


cargar_csv.clear = _cargar_csv_cache.clear


@st.cache_data(show_spinner=False, max_entries=10, ttl=3600)
def _cargar_parquet_cache(
    nombre_archivo: str,
    col_cve: str = "CLV_ACUI",
    padding: int = 4,
    columns: Optional[tuple] = None,
):
    ruta = CARPETA_DATOS / nombre_archivo
    if not ruta.exists():
        logger.warning("No existe %s", ruta)
        raise _OmitirCache(nombre_archivo)
    try:
        if columns:
            schema_cols = pq.read_schema(ruta).names
            cols_leer = [c for c in columns if c in schema_cols]
            df = pd.read_parquet(ruta, columns=cols_leer) if cols_leer else pd.DataFrame(columns=list(columns))
        else:
            df = pd.read_parquet(ruta)
    except Exception as exc:
        logger.exception("No se pudo leer el parquet %s", nombre_archivo)
        raise _OmitirCache(nombre_archivo) from exc
    col = next((c for c in (col_cve, "CLAVE", "Clave") if c in df.columns), None)
    if col:
        df[col] = normalizar_serie_clave(df[col], padding)
    return df


def cargar_parquet(
    nombre_archivo: str,
    col_cve: str = "CLV_ACUI",
    padding: int = 4,
    columns=None,
):
    """Lee un parquet tabular de data/ (con column pruning opcional). Normaliza la clave."""
    try:
        return _cargar_parquet_cache(nombre_archivo, col_cve, padding, _normalizar_tupla_cols(columns))
    except _OmitirCache:
        return None


cargar_parquet.clear = _cargar_parquet_cache.clear


@st.cache_data(show_spinner="Cargando catálogo oficial...", max_entries=1, ttl=7200)
def _cargar_catalogo_cache(nombre_archivo: str = "Acuiferos_2026.csv") -> pd.DataFrame:
    ruta = CARPETA_DATOS / nombre_archivo
    if not ruta.exists():
        logger.warning("No existe el catálogo %s", ruta)
        raise _OmitirCache(nombre_archivo)
    try:
        df = _leer_csv_robusto(ruta, col_cve="CLAVE_SIGM")
    except Exception as exc:
        logger.exception("Error leyendo catálogo %s", nombre_archivo)
        raise _OmitirCache(nombre_archivo) from exc
    if "CLAVE_SIGM" in df.columns:
        df["CLAVE_SIGM"] = normalizar_serie_clave(df["CLAVE_SIGM"])
    return df


def cargar_catalogo(nombre_archivo: str = "Acuiferos_2026.csv") -> pd.DataFrame:
    """Catálogo oficial de acuíferos. DataFrame vacío si el archivo no existe o falla lectura."""
    try:
        return _cargar_catalogo_cache(nombre_archivo)
    except _OmitirCache:
        return pd.DataFrame()


cargar_catalogo.clear = _cargar_catalogo_cache.clear


@st.cache_data(show_spinner=False, max_entries=2, ttl=3600)
def _cargar_historico_excel_cache(nombre_archivo: str, anio: int) -> dict:
    ruta = CARPETA_DATOS / nombre_archivo
    if not ruta.exists():
        raise _OmitirCache(nombre_archivo)
    try:
        cols_orig = pd.read_excel(ruta, nrows=0).columns.tolist()
        mapa_upper = {str(c).upper().strip(): c for c in cols_orig}
        col_clave_u = next((c for c in ("CLAVE", "CLAVE_SIGM") if c in mapa_upper), None)
        if not col_clave_u:
            return {}
        col_dma_u, col_veas_u = f"DMA_{anio}", f"VEAS_{anio}"
        if col_dma_u not in mapa_upper or col_veas_u not in mapa_upper:
            return {"error_columnas": True, "dma": col_dma_u, "veas": col_veas_u}
        cols_usar = [mapa_upper[col_clave_u], mapa_upper[col_dma_u], mapa_upper[col_veas_u]]
        df = pd.read_excel(ruta, usecols=cols_usar)
    except Exception as exc:
        logger.exception("Error leyendo histórico %s", ruta)
        raise _OmitirCache(nombre_archivo) from exc
    df.columns = df.columns.str.upper().str.strip()
    claves = normalizar_serie_clave(df[col_clave_u])
    dma = pd.to_numeric(df[col_dma_u], errors="coerce")
    veas = pd.to_numeric(df[col_veas_u], errors="coerce")
    return {
        clave: {
            "DMA": float(d) if pd.notna(d) else "N/D",
            "VEAS": float(v) if pd.notna(v) else "N/D",
        }
        for clave, d, v in zip(claves, dma, veas)
        if clave
    }


def cargar_historico_excel(nombre_archivo: str, anio: int) -> dict:
    """{clave: {'DMA': x, 'VEAS': y}} para el año dado ('N/D' si no hay dato)."""
    try:
        return _cargar_historico_excel_cache(nombre_archivo, anio)
    except _OmitirCache:
        return {}


cargar_historico_excel.clear = _cargar_historico_excel_cache.clear
