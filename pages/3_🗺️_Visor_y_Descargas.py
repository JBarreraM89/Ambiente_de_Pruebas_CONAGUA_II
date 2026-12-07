# -*- coding: utf-8 -*-
from branca.element import MacroElement
from streamlit_folium import st_folium
from shapely.geometry import Point
from jinja2 import Template
from folium import plugins
import geopandas as gpd
import streamlit as st
import pandas as pd
import unicodedata
import requests
import tempfile
import zipfile
import hashlib
import folium
import json
import math
import io
import re
import ast
import html as _html
import logging
import os
import threading
from pathlib import Path
from types import MappingProxyType

logger = logging.getLogger(__name__)

# --- IMPORTACIONES CORE (ARQUITECTURA ENTERPRISE) ---
import pyarrow.parquet as pq
import shapely
from core.data_loader import (obtener_datos_maestros_compartidos, cargar_fraccion, cargar_excel,
                              cargar_csv, cargar_parquet, normalizar_clave,
                              normalizar_serie_clave, DIRECTORIO_RAIZ, _valores_filtro)
from core.puntos import detectar_columnas_puntos
from utils.formatters import limpiar_texto, formatear_fecha, procesar_link_drive
from utils.styles import inyectar_css_oficial, banner_institucional
from core.drive_api import descargar_imagen_drive_bytes
from core.ia_groq import crear_cliente_groq, obtener_modelo_activo_groq
from core.visor_export import exportar_acuifero_a_kmz as _exportar_kmz_core

# =======================================================
# 🚀 1. CARGA DE DATOS MAESTROS Y ACCESO BAJO DEMANDA (LAZY)
# =======================================================
gdf_maestro = obtener_datos_maestros_compartidos()
if gdf_maestro is None:
    st.stop()

# Wrappers hacia core/data_loader (ya cacheados internamente; evita doble caché en RAM y caché de None)
def get_df_repda(): return cargar_excel("REPDA.xlsx", "Clave de acuífero")
@st.cache_data(show_spinner=False, max_entries=1, ttl=3600)
def get_resumen_aprov():
    """Pre-agrega conteos de aprovechamientos por acuífero y uso desde Parquet (respaldo Excel)."""
    df = cargar_parquet("Aprovechamientos.parquet", col_cve="Cve_Acuif", columns=("Cve_Acuif", "Uso"))
    if df is None:
        df = cargar_excel("Aprovechamientos.xlsx", "Cve_Acuif", columns=("Cve_Acuif", "Uso"))
    if df is None or df.empty or "Cve_Acuif" not in df.columns or "Uso" not in df.columns:
        return pd.DataFrame(columns=["Cve_Acuif", "Tipo de Uso", "Cantidad"])

    df_loc = df[["Cve_Acuif", "Uso"]].copy()
    df_loc["Cve_Acuif"] = normalizar_serie_clave(df_loc["Cve_Acuif"])
    df_loc["Uso"] = df_loc["Uso"].astype(str).str.strip()
    df_loc = df_loc[
        (df_loc["Cve_Acuif"] != "")
        & (~df_loc["Uso"].str.lower().isin(["", "nan", "none", "<na>", "null"]))
    ]
    if df_loc.empty:
        return pd.DataFrame(columns=["Cve_Acuif", "Tipo de Uso", "Cantidad"])
    return (
        df_loc.groupby(["Cve_Acuif", "Uso"], as_index=False)
        .size()
        .rename(columns={"Uso": "Tipo de Uso", "size": "Cantidad"})
    )
def get_df_zonas(): return cargar_excel("ZONAS_DE_DISPONIBILIDAD.xlsx", "CLAVE DEL ACUÍFERO", columns=("CLAVE DEL ACUÍFERO", "ZONA DE DISPONIBILIDAD"))
def get_df_vertices(): return cargar_excel("Vertices.xlsx", "ID_ACUIFERO")
def get_df_enlaces(): return cargar_csv("Reporte de Enlaces Acuíferos - 5_8_2026 - Hoja 1.csv", "CLAVE_ACUIFERO", columns=("CLAVE_ACUIFERO", "ENLACE_DRIVE"))
def get_df_links(): return cargar_csv("Links.csv", "clave", columns=("clave", "link"))
def get_df_flujo_ent(): return cargar_parquet("Flujo_Horizontal_Entradas.parquet")
def get_df_flujo_sal(): return cargar_parquet("Flujo_Horizontal_Salidas.parquet")
def get_df_almacenamiento(): return cargar_parquet("Cambio_Almacenamiento.parquet")
def get_df_etr(): return cargar_parquet("Evapotranspiracion.parquet")
def get_df_bal_ent(): return cargar_parquet("Balance_Hidro_Entradas.parquet")
def get_df_bal_sal(): return cargar_parquet("Balance_Hidro_Salidas.parquet")
def get_df_bal_alm(): return cargar_parquet("Balance_Hidro_Almacenamiento.parquet")
def get_df_veas(): return cargar_parquet("VEAS_Administrativo.parquet")

# --- CONSTANTES Y UTILIDADES DE SIMBOLOGÍA DE INFRAESTRUCTURA ---
TIPOS_INFRAESTRUCTURA = [
    "Pozo existente",
    "Pozo requerido",
    "PTAR existente",
    "PTAR requerido",
    "Tanque existente",
    "Tanque requerido",
]
COLORES_INFRA_DEFAULT = {
    "Pozo existente": "#008a3b",
    "Pozo requerido": "#9f2241",
    "PTAR existente": "#008a3b",
    "PTAR requerido": "#9f2241",
    "Tanque existente": "#008a3b",
    "Tanque requerido": "#9f2241",
}
_RE_HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def color_hex_valido(val) -> bool:
    """Valida si `val` es un color hexadecimal `#RRGGBB`."""
    return isinstance(val, str) and bool(_RE_HEX_COLOR.match(val.strip()))


def clasificar_tipo_infraestructura(tipo_str) -> str:
    """Normaliza cualquier descripción de infraestructura a una de las 6 claves canónicas."""
    texto = str(tipo_str or "").strip().lower()
    es_req = any(k in texto for k in ("requerid", "nuevo", "propuest"))
    sufijo = "requerido" if es_req else "existente"
    if "tanque" in texto:
        prefijo = "Tanque"
    elif "ptar" in texto or "tratamiento" in texto:
        prefijo = "PTAR"
    else:
        prefijo = "Pozo"
    return f"{prefijo} {sufijo}"


def resolver_color_infra(tipo_str, colores_infra=None, color_csv=None) -> str:
    """Resuelve el color de relleno efectivo respetando personalización y respaldo CSV/default."""
    tipo_canon = clasificar_tipo_infraestructura(tipo_str)
    default_hex = COLORES_INFRA_DEFAULT[tipo_canon]
    color_usuario = None
    if isinstance(colores_infra, dict):
        cand = str(colores_infra.get(tipo_canon, "")).strip()
        if color_hex_valido(cand):
            color_usuario = cand
    if color_usuario and color_usuario.lower() != default_hex.lower():
        return color_usuario
    if color_csv is not None:
        cand_csv = str(color_csv).strip()
        if color_hex_valido(cand_csv):
            return cand_csv
    return color_usuario or default_hex


def cargar_capa_vectorial_usuario(archivo_subido, nombre_custom="", color="#9f2241", opacidad=0.25):
    """Lee un archivo vectorial (GeoJSON/KML/KMZ/GPX/Shapefile .zip) y devuelve dict serializable en EPSG:4326 2D."""
    import shapely
    import pyogrio

    nombre_orig = Path(str(getattr(archivo_subido, "name", "capa_usuario"))).stem
    ext = Path(str(getattr(archivo_subido, "name", ""))).suffix.lower()
    max_raw_upload_bytes = 50 * 1024 * 1024  # 50 MB tope por archivo subido
    file_size_attr = getattr(archivo_subido, "size", None)
    if file_size_attr is not None and int(file_size_attr) > max_raw_upload_bytes:
        raise ValueError("El archivo supera el límite máximo permitido para capas de usuario (50 MB).")
    raw_bytes = archivo_subido.getvalue()
    if not raw_bytes:
        raise ValueError("El archivo está vacío.")

    def _leer_kml_completo(ruta_kml):
        partes = []
        try:
            capas_info = pyogrio.list_layers(ruta_kml)
            for lyr_row in capas_info:
                lyr_nom = str(lyr_row[0])
                try:
                    sub = gpd.read_file(ruta_kml, layer=lyr_nom)
                    if sub is not None and not sub.empty:
                        partes.append(sub)
                except Exception:
                    continue
        except Exception:
            pass
        if partes:
            crs_base = partes[0].crs or "EPSG:4326"
            norm_partes = []
            for p_gdf in partes:
                if p_gdf.crs is None:
                    p_gdf = p_gdf.set_crs(crs_base)
                elif crs_base is not None and p_gdf.crs != crs_base:
                    p_gdf = p_gdf.to_crs(crs_base)
                norm_partes.append(p_gdf)
            return gpd.GeoDataFrame(pd.concat(norm_partes, ignore_index=True), geometry="geometry", crs=crs_base)
        return gpd.read_file(ruta_kml)

    max_raw_upload_bytes = 50 * 1024 * 1024  # 50 MB tope por archivo subido
    if len(raw_bytes) > max_raw_upload_bytes:
        raise ValueError("El archivo supera el límite máximo permitido para capas de usuario (50 MB).")

    gdf = None
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        ruta_archivo = tmp_path / f"input{ext or '.geojson'}"
        ruta_archivo.write_bytes(raw_bytes)

        if ext == ".zip":
            max_uncompressed_bytes = 120 * 1024 * 1024  # 120 MB tope acumulado anti Zip Bomb
            total_bytes_leidos = 0
            tmp_root = tmp_path.resolve()
            with zipfile.ZipFile(ruta_archivo, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    raw_name = str(info.filename or "").replace("\\", "/")
                    p_rel = Path(raw_name)
                    if p_rel.is_absolute() or raw_name.startswith("/"):
                        raise ValueError("El archivo .zip contiene rutas absolutas no permitidas.")
                    partes_ruta = p_rel.parts
                    if "__MACOSX" in partes_ruta or any(p in ("..", "") for p in partes_ruta):
                        continue
                    dest = (tmp_root / p_rel).resolve()
                    if not dest.is_relative_to(tmp_root):
                        raise ValueError("El archivo .zip contiene rutas fuera del directorio permitido.")
                    if total_bytes_leidos + int(info.file_size or 0) > max_uncompressed_bytes:
                        raise ValueError("El archivo .zip excede el límite máximo permitido al descomprimirse (120 MB).")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src_f, open(dest, "wb") as dst_f:
                        while True:
                            chunk = src_f.read(65536)
                            if not chunk:
                                break
                            total_bytes_leidos += len(chunk)
                            if total_bytes_leidos > max_uncompressed_bytes:
                                raise ValueError("El contenido descomprimido del .zip excede el límite permitido (120 MB).")
                            dst_f.write(chunk)
            shps = sorted([p for p in tmp_path.rglob("*") if p.is_file() and p.suffix.lower() == ".shp"])
            if not shps:
                raise ValueError("El archivo .zip no contiene ningún archivo Shapefile (.shp).")
            gdf = gpd.read_file(shps[0])
        elif ext == ".kmz":
            kmls_ext = []
            max_kml_bytes = 80 * 1024 * 1024
            total_kml_leidos = 0
            with zipfile.ZipFile(ruta_archivo, "r") as zf:
                for info in zf.infolist():
                    raw_name = str(info.filename or "").replace("\\", "/")
                    if not info.is_dir() and raw_name.lower().endswith(".kml"):
                        base_kml = Path(raw_name).name
                        if not base_kml or base_kml in (".", ".."):
                            continue
                        if total_kml_leidos + int(info.file_size or 0) > max_kml_bytes:
                            raise ValueError("El archivo .kmz excede el límite permitido (80 MB).")
                        k_dest = tmp_path / f"{len(kmls_ext):03d}_{base_kml}"
                        with zf.open(info, "r") as src_f, open(k_dest, "wb") as dst_f:
                            while True:
                                chunk = src_f.read(65536)
                                if not chunk:
                                    break
                                total_kml_leidos += len(chunk)
                                if total_kml_leidos > max_kml_bytes:
                                    raise ValueError("El contenido KML del .kmz excede el límite permitido (80 MB).")
                                dst_f.write(chunk)
                        kmls_ext.append(k_dest)
            if not kmls_ext:
                raise ValueError("El archivo .kmz no contiene ningún .kml válido.")
            partes_kmz = [_leer_kml_completo(kp) for kp in kmls_ext]
            partes_kmz = [p for p in partes_kmz if p is not None and not p.empty]
            if not partes_kmz:
                raise ValueError("No se encontraron geometrías válidas dentro del KMZ.")
            crs_k = partes_kmz[0].crs or "EPSG:4326"
            gdf = gpd.GeoDataFrame(pd.concat(partes_kmz, ignore_index=True), geometry="geometry", crs=crs_k)
        elif ext == ".kml":
            gdf = _leer_kml_completo(ruta_archivo)
        elif ext == ".gpx":
            partes_gpx = []
            for lyr_gpx in ("tracks", "routes", "waypoints"):
                try:
                    sub = gpd.read_file(ruta_archivo, layer=lyr_gpx)
                    if sub is not None and not sub.empty:
                        partes_gpx.append(sub)
                except Exception:
                    continue
            gdf = (
                gpd.GeoDataFrame(pd.concat(partes_gpx, ignore_index=True), geometry="geometry", crs=partes_gpx[0].crs or "EPSG:4326")
                if partes_gpx
                else gpd.read_file(ruta_archivo)
            )
        else:
            gdf = gpd.read_file(ruta_archivo)

    if gdf is None or gdf.empty:
        raise ValueError("La capa cargada no contiene geometrías.")

    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    if gdf.empty:
        raise ValueError("Todas las geometrías de la capa están vacías.")
    if len(gdf) > 25000:
        raise ValueError("La capa excede el máximo de 25,000 entidades vectoriales por rendimiento.")

    if gdf.crs is None:
        gdf = gdf.set_crs(epsg=4326)
    elif gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(epsg=4326)

    gdf["geometry"] = shapely.force_2d(gdf.geometry)

    # Sanitizar columnas de atributos a texto legible para tooltip/GeoJSON
    cols_attr = [c for c in gdf.columns if c != "geometry"]
    gdf_clean = gpd.GeoDataFrame({"geometry": gdf.geometry}, crs="EPSG:4326")
    for col in cols_attr[:8]:
        gdf_clean[str(col)] = gdf[col].apply(
            lambda v: "" if (v is None or (isinstance(v, float) and math.isnan(v))) else str(v).strip()
        )

    tipos = set(gdf_clean.geometry.geom_type.dropna().astype(str).tolist())
    if tipos and tipos.issubset({"LineString", "MultiLineString"}):
        tipo_geom = "line"
    elif tipos and tipos.issubset({"Polygon", "MultiPolygon"}):
        tipo_geom = "polygon"
    elif tipos and tipos.issubset({"Point", "MultiPoint"}):
        tipo_geom = "point"
    else:
        tipo_geom = "mixed"

    nom_final = str(nombre_custom or "").strip() or nombre_orig
    color_hex = str(color).strip().lower() if color_hex_valido(str(color)) else "#9f2241"
    op_val = max(0.0, min(1.0, float(opacidad)))
    b = gdf_clean.total_bounds
    geojson_dict = json.loads(gdf_clean.to_json())
    uid = hashlib.md5(f"{nom_final}_{color_hex}_{len(gdf_clean)}_{raw_bytes[:64]!r}".encode("utf-8")).hexdigest()[:10]
    return {
        "id": uid,
        "nombre": nom_final,
        "color": color_hex,
        "opacidad": round(op_val, 2),
        "tipo_geom": tipo_geom,
        "geojson": geojson_dict,
        "bounds": [float(b[0]), float(b[1]), float(b[2]), float(b[3])],
        "num_geoms": int(len(gdf_clean)),
    }

# =======================================================
# 🎨 2. ENCABEZADO NATIVO E INSTITUCIONAL
# =======================================================
inyectar_css_oficial()
banner_institucional()

# =======================================================
# ⚙️ 3. FUNCIONES AUXILIARES Y CACHÉ ESPACIAL OPTIMIZADO
# =======================================================
def nombres_coinciden(nombre1, nombre2):
    """Compara nombres de municipios ignorando acentos, mayúsculas y caracteres especiales."""
    if not nombre1 or not nombre2: return False
    def norm(txt):
        t = unicodedata.normalize('NFKD', str(txt)).encode('ASCII', 'ignore').decode('utf-8')
        return re.sub(r'[^a-z0-9]', '', t.lower())
    c1, c2 = norm(nombre1), norm(nombre2)
    return c1 == c2 or (len(c1) >= 4 and len(c2) >= 4 and (c1 in c2 or c2 in c1))

def normalizar_nombre_municipio(nombre_crudo):
    if not nombre_crudo: return ""
    s = str(nombre_crudo).strip()
    s = re.sub(r"^[\[\(\'\"\s]+|[\]\)\'\"\s]+$", "", s)
    return s.title().strip()

@st.cache_resource(show_spinner=False, max_entries=1, ttl=3600)
def obtener_catalogo_municipios_maestro(_gdf_m):
    """Construye un índice ultrarrápido de Municipios -> Acuífero y Estado."""
    mapa = {}
    for _, row in _gdf_m.iterrows():
        cve_acui = normalizar_clave(row.get('CLV_ACUI'))
        if not cve_acui:
            continue

        nom_acui = limpiar_texto(row.get('NOM_ACUI', ''))
        nom_edo = limpiar_texto(row.get('NOM_EDO', ''))
        if not nom_acui or not nom_edo: continue
            
        label_acui = f"{cve_acui} - {nom_acui}"
        
        lista_cruda = []
        for col in ['municipios_TOTAL', 'municipios_PARCIAL']:
            val_col = row.get(col)
            if pd.notna(val_col) and str(val_col).strip() not in ['', 'nan', 'None', '[]']:
                s = str(val_col).strip()
                if (s.startswith('[') and s.endswith(']')) or (s.startswith('(') and s.endswith(')')):
                    try:
                        res = ast.literal_eval(s)
                        if isinstance(res, (list, tuple, set)):
                            lista_cruda.extend([str(x) for x in res if x])
                            continue
                    except Exception: pass
                partes = re.split(r'\s*\|\s*|\s*;\s*|\n+|\s*,\s*', s)
                lista_cruda.extend(partes)
        
        muns_vistos = set()
        for m_raw in lista_cruda:
            m_limpio = normalizar_nombre_municipio(m_raw)
            if len(m_limpio) >= 2 and m_limpio.lower() not in ['nan', 'none', 'sin informacion', 'null']:
                if m_limpio not in muns_vistos:
                    muns_vistos.add(m_limpio)
                    etiqueta = f"{m_limpio} ({nom_edo}) — Acuífero: {cve_acui} - {nom_acui}"
                    mapa[etiqueta] = {
                        "municipio": m_limpio,
                        "estado": nom_edo,
                        "clave_acui": cve_acui,
                        "nombre_acui": nom_acui,
                        "label_busqueda": label_acui
                    }
                    
    lista_opciones = tuple(sorted(mapa.keys()))
    return lista_opciones, MappingProxyType(mapa)


def _ruta_localidades_parquet():
    rutas = [
        DIRECTORIO_RAIZ / "localidades_2025.parquet",
        DIRECTORIO_RAIZ / "data" / "localidades_2025.parquet",
        Path("localidades_2025.parquet"),
    ]
    for r in rutas:
        p = Path(r)
        if p.exists():
            return p
    return None


def _streaming_localidades_por_ac(ruta_pq: Path, geom_acuifero, batch_size: int = 8192):
    """Recorta localidades_2025.parquet en streaming por lotes sin cargar todo el archivo a RAM."""
    pf = pq.ParquetFile(ruta_pq)
    crs_pq = "EPSG:4326"
    try:
        geo_meta_raw = pf.schema_arrow.metadata.get(b"geo") if pf.schema_arrow.metadata else None
        if geo_meta_raw:
            geo_meta = json.loads(geo_meta_raw.decode("utf-8"))
            primary = geo_meta.get("primary_column", "geometry")
            crs_info = geo_meta.get("columns", {}).get(primary, {}).get("crs")
            if crs_info:
                crs_pq = crs_info
    except Exception:
        pass

    shapely.prepare(geom_acuifero)
    partes = []
    for batch in pf.iter_batches(batch_size=batch_size):
        b_df = batch.to_pandas()
        if "geometry" not in b_df.columns or b_df.empty:
            continue
        geoms = shapely.from_wkb(b_df["geometry"].to_numpy())
        mask = shapely.intersects(geom_acuifero, geoms)
        if mask.any():
            sub = b_df.loc[mask].copy()
            sub["geometry"] = geoms[mask]
            partes.append(sub)
    if not partes:
        return gpd.GeoDataFrame()
    return gpd.GeoDataFrame(pd.concat(partes, ignore_index=True), geometry="geometry", crs=crs_pq)


@st.cache_resource(show_spinner=False, max_entries=1, ttl=3600)
def obtener_catalogo_localidades_maestro(_gdf_m):
    """Construye catálogo compacto de Localidades -> Acuífero por streaming (sin unpicklear por rerun)."""
    ruta_loc = _ruta_localidades_parquet()
    if ruta_loc is None:
        return (), MappingProxyType({})

    stat_loc = ruta_loc.stat()
    firma_src = f"{stat_loc.st_size}:{int(stat_loc.st_mtime)}"
    carpeta_cache = DIRECTORIO_RAIZ / "data" / "cache_geologia"
    ruta_idx_cache = carpeta_cache / "localidades_catalogo_v1.json"
    if ruta_idx_cache.exists():
        try:
            cached = json.loads(ruta_idx_cache.read_text(encoding="utf-8"))
            if cached.get("firma") == firma_src and isinstance(cached.get("mapa"), dict):
                mapa_c = cached["mapa"]
                return tuple(sorted(mapa_c.keys())), MappingProxyType(mapa_c)
        except Exception:
            pass

    pf = pq.ParquetFile(ruta_loc)
    esquema_cols = pf.schema_arrow.names
    col_nom = next((c for c in ['NOMGEO', 'NOM_LOC', 'NOMBRE', 'LOC'] if c in esquema_cols), esquema_cols[0])
    tiene_clv = 'CLV_ACUI' in esquema_cols
    cols_leer = [c for c in ([col_nom, 'CLV_ACUI'] if tiene_clv else [col_nom, 'geometry']) if c in esquema_cols]

    gdf_m_norm = _gdf_m[['CLV_ACUI', 'NOM_ACUI', 'NOM_EDO', 'geometry']].copy()
    gdf_m_norm['CLV_ACUI'] = normalizar_serie_clave(gdf_m_norm['CLV_ACUI'])
    mapeo_m = gdf_m_norm.drop_duplicates(subset=['CLV_ACUI']).set_index('CLV_ACUI')

    mapa = {}
    for batch in pf.iter_batches(batch_size=16384, columns=cols_leer):
        b_df = batch.to_pandas()
        if b_df.empty:
            continue
        if not tiene_clv:
            if 'geometry' not in b_df.columns:
                continue
            b_df['geometry'] = shapely.from_wkb(b_df['geometry'].to_numpy())
            gdf_b = gpd.GeoDataFrame(b_df, geometry='geometry', crs='EPSG:4326')
            if gdf_m_norm.crs and gdf_b.crs != gdf_m_norm.crs:
                gdf_b = gdf_b.to_crs(gdf_m_norm.crs)
            df_cand = gpd.sjoin(gdf_b[[col_nom, 'geometry']], gdf_m_norm, how='inner', predicate='intersects')
            df_cand = pd.DataFrame(df_cand.drop(columns=['geometry'], errors='ignore'))
        else:
            df_cand = b_df.copy()
            df_cand['CLV_ACUI'] = normalizar_serie_clave(df_cand['CLV_ACUI'])
            df_cand['NOM_ACUI'] = df_cand['CLV_ACUI'].map(mapeo_m['NOM_ACUI'])
            df_cand['NOM_EDO'] = df_cand['CLV_ACUI'].map(mapeo_m['NOM_EDO'])

        df_val = df_cand.dropna(subset=[col_nom, 'CLV_ACUI', 'NOM_ACUI', 'NOM_EDO'])
        if df_val.empty:
            continue
        nom_s = df_val[col_nom].astype(str).str.strip()
        df_val = df_val[~nom_s.str.lower().isin(['nan', 'none', 'null', '', 'sin nombre'])]
        if df_val.empty:
            continue

        nom_locs = df_val[col_nom].astype(str).str.strip().str.title().tolist()
        nom_edos = df_val['NOM_EDO'].astype(str).str.strip().tolist()
        cve_acs = normalizar_serie_clave(df_val['CLV_ACUI']).tolist()
        nom_acs = df_val['NOM_ACUI'].astype(str).str.strip().tolist()
        for n_loc, n_edo, c_ac, n_ac in zip(nom_locs, nom_edos, cve_acs, nom_acs):
            if not c_ac:
                continue
            etiqueta = f"{n_loc} ({n_edo}) — Acuífero: {c_ac} - {n_ac}"
            if etiqueta not in mapa:
                mapa[etiqueta] = {
                    "localidad": n_loc,
                    "estado": n_edo,
                    "clave_acui": c_ac,
                    "nombre_acui": n_ac,
                    "label_busqueda": f"{c_ac} - {n_ac}",
                }

    try:
        carpeta_cache.mkdir(parents=True, exist_ok=True)
        ruta_tmp = ruta_idx_cache.with_suffix(f".tmp_{os.getpid()}_{threading.get_ident()}")
        ruta_tmp.write_text(json.dumps({"firma": firma_src, "mapa": mapa}, ensure_ascii=False), encoding="utf-8")
        os.replace(ruta_tmp, ruta_idx_cache)
    except Exception:
        pass

    return tuple(sorted(mapa.keys())), MappingProxyType(mapa)


def cargar_localidades_parquet():
    """Lectura bajo demanda sin fijar 23 MB completos en @st.cache_data."""
    ruta_loc = _ruta_localidades_parquet()
    if ruta_loc is None:
        return None
    try:
        return gpd.read_parquet(ruta_loc)
    except Exception as e:
        st.error(f"Error al leer localidades_2025.parquet: {e}")
        return None


@st.cache_data(show_spinner=False, max_entries=16, ttl=3600)
def obtener_capa_exacta_cache(id_archivo, clave_ac):
    cve_norm = normalizar_clave(clave_ac)
    if id_archivo == "localidades":
        ruta_loc = _ruta_localidades_parquet()
        if ruta_loc is None:
            return None
        try:
            esquema_loc = pq.read_schema(ruta_loc)
            if 'CLV_ACUI' in esquema_loc.names:
                valores_loc = _valores_filtro(esquema_loc.field('CLV_ACUI').type, cve_norm)
                if valores_loc:
                    gdf_f = gpd.read_parquet(ruta_loc, filters=[('CLV_ACUI', 'in', valores_loc)])
                    if not gdf_f.empty:
                        return gdf_f
        except Exception:
            pass
        gdf_m = obtener_datos_maestros_compartidos()
        sub_m = gdf_m[normalizar_serie_clave(gdf_m['CLV_ACUI']) == cve_norm]
        if sub_m.empty:
            return None
        geom_acuifero = sub_m.iloc[0].geometry
        res = _streaming_localidades_por_ac(ruta_loc, geom_acuifero)
        return res if not res.empty else None
    else:
        gdf_frac = cargar_fraccion(id_archivo, cve_norm)
        return gdf_frac if gdf_frac is not None and not gdf_frac.empty else None

def exportar_acuifero_a_kmz(clave_ac, nom_ac, datos_ac, capas_seleccionadas, diccionario_capas, marcadores, colores_infra=None, capas_usuario=None):
    return _exportar_kmz_core(
        clave_ac,
        nom_ac,
        datos_ac,
        capas_seleccionadas,
        diccionario_capas,
        marcadores,
        colores_infra=colores_infra,
        capas_usuario=capas_usuario,
        tipos_infra=TIPOS_INFRAESTRUCTURA,
        resolver_color_fn=resolver_color_infra,
        clasificar_tipo_fn=clasificar_tipo_infraestructura,
        obtener_capa_fn=obtener_capa_exacta_cache,
    )

@st.cache_data(show_spinner="Empaquetando KMZ con geometrías exactas...", max_entries=4, ttl=1800)
def obtener_kmz_cacheado(clave_ac, nom_ac, _datos_ac, capas_seleccionadas_tuple, marcadores_json, colores_infra_json, _diccionario_capas, capas_usuario_json="[]"):
    try:
        marcadores_lista = json.loads(marcadores_json) if marcadores_json else []
    except (ValueError, TypeError):
        marcadores_lista = []
    try:
        colores_dict = json.loads(colores_infra_json) if colores_infra_json else dict(COLORES_INFRA_DEFAULT)
    except (ValueError, TypeError):
        colores_dict = dict(COLORES_INFRA_DEFAULT)
    try:
        capas_usr_lista = json.loads(capas_usuario_json) if capas_usuario_json else []
    except (ValueError, TypeError):
        capas_usr_lista = []
    return exportar_acuifero_a_kmz(clave_ac, nom_ac, _datos_ac, list(capas_seleccionadas_tuple), _diccionario_capas, marcadores_lista, colores_dict, capas_usr_lista)

def mostrar_dato(titulo, valor):
    val_limpio = limpiar_texto(valor)
    if val_limpio is None: st.write(f"**{titulo}:** Sin información")
    else: st.write(f"**{titulo}:** {val_limpio}")

def mostrar_pares_vertical(titulo_seccion, nombres, fechas, prefijo_fecha="DOF: "):
    nom_limpio = limpiar_texto(nombres)
    fec_limpia = limpiar_texto(fechas)
    if nom_limpio is None:
        st.write(f"**{titulo_seccion}:** Sin información")
        return
    st.write(f"**{titulo_seccion}:**")
    lista_nombres = nom_limpio.split(' | ')
    if fec_limpia:
        fec_limpia = fec_limpia.replace('[', '').replace(']', '').replace("'", "").replace('"', '')
        if ' | ' in fec_limpia: lista_fechas = [x.strip() for x in fec_limpia.split(' | ')]
        elif ',' in fec_limpia: lista_fechas = [x.strip() for x in fec_limpia.split(',')]
        else: lista_fechas = [fec_limpia.strip()]
    else: lista_fechas = []

    for i, nombre in enumerate(lista_nombres):
        fecha_raw = lista_fechas[i] if i < len(lista_fechas) else "S/F"
        st.markdown(f"*({prefijo_fecha}{formatear_fecha(fecha_raw)})* {nombre}")

def mostrar_pares_en_parrafo(titulo_seccion, nombres, extras, prefijo_extra="", es_fecha=False):
    nom_limpio = limpiar_texto(nombres)
    ext_limpio = limpiar_texto(extras)
    if nom_limpio is None: st.write(f"**{titulo_seccion}:** Sin información")
    else:
        lista_n = nom_limpio.split(' | ')
        if ext_limpio:
            ext_limpio = ext_limpio.replace('[', '').replace(']', '').replace("'", "").replace('"', '')
            if ' | ' in ext_limpio: lista_e = [x.strip() for x in ext_limpio.split(' | ')]
            elif ',' in ext_limpio: lista_e = [x.strip() for x in ext_limpio.split(',')]
            else: lista_e = [ext_limpio.strip()]
        else: lista_e = []

        formateados = []
        for i, nombre in enumerate(lista_n):
            extra_raw = lista_e[i] if i < len(lista_e) else "S/D"
            extra_final = formatear_fecha(extra_raw) if es_fecha else extra_raw
            formateados.append(f"({prefijo_extra}{extra_final}) {nombre}")
        st.write(f"**{titulo_seccion}:** {', '.join(formateados)}")

def mostrar_desde_fraccion_vertical(titulo_seccion, clave_ac, id_capa, campo_nombre, campo_fecha, prefijo_fecha="DOF: ", formato_titulo=False):
    fraccion = cargar_fraccion(id_capa, clave_ac)
    if fraccion is not None and not fraccion.empty:
        unicos = fraccion.drop_duplicates(subset=[campo_nombre])
        pares = []
        for _, row in unicos.iterrows():
            nom = limpiar_texto(row.get(campo_nombre))
            if formato_titulo and nom: nom = nom.title()
            fec = row.get(campo_fecha)
            if nom:
                f_limpia = formatear_fecha(fec)
                try:
                    dt_obj = pd.to_datetime(f_limpia, format='%d/%m/%Y')
                    sk = (0, dt_obj.year, dt_obj.month, dt_obj.day)
                except (ValueError, TypeError):
                    sk = (1, 0, 0, 0)
                pares.append({"nombre": nom, "fecha": f_limpia, "sk": sk})
        if pares:
            st.write(f"**{titulo_seccion}:**")
            pares = sorted(pares, key=lambda x: (x['sk'], x['nombre']))
            for p in pares: st.markdown(f"*({prefijo_fecha}{p['fecha']})* {p['nombre']}")
            return
    st.write(f"**{titulo_seccion}:** Sin información")

def mostrar_desde_fraccion_en_linea(titulo_seccion, clave_ac, id_capa, campo_nombre, campo_fecha, prefijo_fecha="DOF: ", formato_titulo=False):
    fraccion = cargar_fraccion(id_capa, clave_ac)
    if fraccion is not None and not fraccion.empty:
        unicos = fraccion.drop_duplicates(subset=[campo_nombre])
        pares = []
        for _, row in unicos.iterrows():
            nom = limpiar_texto(row.get(campo_nombre))
            if formato_titulo and nom: nom = nom.title()
            fec = row.get(campo_fecha)
            if nom:
                f_limpia = formatear_fecha(fec)
                pares.append(f"({prefijo_fecha}{f_limpia}) {nom}")
        if pares:
            st.write(f"**{titulo_seccion}:** {', '.join(pares)}")
            return
    st.write(f"**{titulo_seccion}:** Sin información")

def mostrar_municipios_agrupados_y_condicion(clave_ac, str_total, str_parcial):
    from core.config import DICCIONARIO_ESTADOS
    def limpiar_acentos(texto):
        if not isinstance(texto, str): return ""
        reemplazos = {"Á": "A", "É": "E", "Í": "I", "Ó": "O", "Ú": "U"}
        for a, b in reemplazos.items(): texto = texto.replace(a, b)
        return texto

    def normalizar_lista(texto_crudo):
        if pd.isna(texto_crudo) or str(texto_crudo).strip() == "": return []
        t = str(texto_crudo).upper()
        for char in ['[', ']', "'", '"']: t = t.replace(char, '')
        for sep in [' | ', '|', ';', '\n']: t = t.replace(sep, ',')
        return [limpiar_acentos(x.strip()) for x in t.split(',') if x.strip()]

    fraccion = cargar_fraccion("municipios", clave_ac)
    if fraccion is not None and not fraccion.empty and 'CVE_ENT' in fraccion.columns and 'NOMGEO' in fraccion.columns:
        lista_totales = normalizar_lista(str_total)
        lista_parciales = normalizar_lista(str_parcial)
        st.write("**Municipios del Acuífero:**")
        agrupados = fraccion.groupby('CVE_ENT')
        
        for cve_ent, group in agrupados:
            try: cve_str = str(int(float(cve_ent))).zfill(2)
            except (ValueError, TypeError): cve_str = str(cve_ent).zfill(2)
            nombre_estado = DICCIONARIO_ESTADOS.get(cve_str, f"Estado Desconocido ({cve_str})")
            totales, parciales = [], []
            
            for m in group['NOMGEO'].dropna().unique().tolist():
                m_safe = limpiar_acentos(str(m).upper().strip())
                if m_safe in lista_totales: totales.append(str(m).title())
                elif m_safe in lista_parciales: parciales.append(str(m).title())
                else: parciales.append(str(m).title()) 
                    
            st.markdown(f"**{nombre_estado} (Clave {cve_str})**")
            if totales: st.markdown(f"  * *Totalmente contenidos:* {', '.join(totales)}")
            if parciales: st.markdown(f"  * *Parcialmente dentro:* {', '.join(parciales)}")
        return
            
    mostrar_dato("Municipios (Totalmente contenidos)", str_total)
    mostrar_dato("Municipios (Parcialmente dentro)", str_parcial)

def buscar_valor(df, palabra_clave, columna='VOLUMEN_hm3', es_total=False):
    if df is None or df.empty or columna not in df.columns or 'CONCEPTO' not in df.columns:
        return 0.0
    conceptos = df['CONCEPTO'].astype(str)
    if es_total:
        match = df[conceptos.str.contains("TOTAL", case=False, regex=False, na=False)]
        if not match.empty:
            vals = pd.to_numeric(match[columna], errors='coerce').dropna()
            if not vals.empty:
                return float(vals.iloc[-1])
    palabra_escapada = re.escape(palabra_clave)
    match = df[conceptos.str.contains(rf'\b{palabra_escapada}\b', case=True, regex=True, na=False)]
    if match.empty:
        match = df[conceptos.str.contains(palabra_clave, case=False, regex=False, na=False)]
    if not match.empty:
        match = match[~match['CONCEPTO'].astype(str).str.contains("TOTAL", case=False, regex=False, na=False)]
        if not match.empty:
            vals = pd.to_numeric(match[columna], errors='coerce').dropna()
            if not vals.empty:
                return float(vals.iloc[-1])
    return 0.0

def calcular_resumen_dma(clave_ac, bal_ent, bal_sal, df_veas_global) -> dict:
    """Calcula R, DNC, VEAS y DMA oficial (NOM-011-CONAGUA-2015) manejando casos borde."""
    ent_ok = bal_ent is not None and not bal_ent.empty
    sal_ok = bal_sal is not None and not bal_sal.empty
    if not ent_ok or not sal_ok:
        return {
            "tiene_balance": False,
            "v_r_total": 0.0,
            "v_dnc_total": 0.0,
            "v_veas": 0.0,
            "val_dma": 0.0,
        }

    conceptos_ent = bal_ent["CONCEPTO"].astype(str).str.strip()
    vols_ent = pd.to_numeric(bal_ent.get("VOLUMEN_hm3"), errors="coerce")
    mask_ent_total = conceptos_ent.str.contains("TOTAL", case=False, regex=False, na=False)
    mask_ent_r = conceptos_ent.str.upper() == "R"

    v_r_total = None
    for mask_cand in (mask_ent_total, mask_ent_r):
        vals_validos = vols_ent[mask_cand].dropna()
        if not vals_validos.empty:
            v_r_total = float(vals_validos.iloc[-1])
            break
    if v_r_total is None:
        v_r_total = float(vols_ent.fillna(0.0).sum())

    v_dnc_total = 0.0
    if "DNC_hm3" in bal_sal.columns:
        conceptos_sal = bal_sal["CONCEPTO"].astype(str).str.strip()
        dnc_sal = pd.to_numeric(bal_sal["DNC_hm3"], errors="coerce")
        mask_sal_total = (
            conceptos_sal.str.contains("TOTAL", case=False, regex=False, na=False)
            | (conceptos_sal.str.upper() == "S")
        )
        vals_dnc_tot = dnc_sal[mask_sal_total].dropna() if mask_sal_total.any() else pd.Series(dtype=float)
        if not vals_dnc_tot.empty:
            v_dnc_total = float(vals_dnc_tot.iloc[-1])
        else:
            v_dnc_total = float(dnc_sal[~mask_sal_total].fillna(0.0).sum())

    v_veas = 0.0
    if df_veas_global is not None and not df_veas_global.empty and "CLAVE" in df_veas_global.columns:
        veas_filt = df_veas_global[df_veas_global["CLAVE"] == clave_ac]
        if not veas_filt.empty and "VEAS_hm3" in veas_filt.columns:
            val_veas = pd.to_numeric(veas_filt.iloc[0]["VEAS_hm3"], errors="coerce")
            v_veas = float(val_veas) if pd.notna(val_veas) else 0.0

    val_dma = round(round(v_r_total, 1) - round(v_dnc_total, 1) - v_veas, 6)
    return {
        "tiene_balance": True,
        "v_r_total": v_r_total,
        "v_dnc_total": v_dnc_total,
        "v_veas": v_veas,
        "val_dma": val_dma,
    }

# =======================================================
# 💬 MODAL DE CHAT EN LA NUBE
# =======================================================
@st.cache_resource(show_spinner=False, ttl=3600)
def obtener_modelo_activo_visor(api_key):
    return obtener_modelo_activo_groq(api_key, preferencia="rapido")

@st.dialog("⚙️ Asistente Técnico CONAGUA", width="large")
def modal_chat_local(clave_ac, nombre_ac, contexto_global_str):
    chat_key = f"chat_history_{clave_ac}"
    if chat_key not in st.session_state:
        st.session_state[chat_key] = [{"role": "assistant", "content": f"Hola. Soy el asistente de IA. Tengo el expediente técnico del acuífero **{clave_ac} - {nombre_ac}** cargado en mi memoria temporal. ¿Qué dato necesitas?"}]
        
    for msg in st.session_state[chat_key]:
        with st.chat_message(msg["role"], avatar="👤" if msg["role"] == "user" else "⚙️"): 
            st.markdown(msg["content"])
            
    if prompt := st.chat_input(f"Ej: ¿Cuáles son los decretos de veda de {nombre_ac}?"):
        st.session_state[chat_key].append({"role": "user", "content": prompt})
        with st.chat_message("user", avatar="👤"): 
            st.markdown(prompt)
            
        with st.chat_message("assistant", avatar="⚙️"):
            with st.spinner("Analizando expediente..."):
                try:
                    api_key = st.secrets.get("GROQ_API_KEY")
                    if not api_key:
                        st.error("❌ Falta la GROQ_API_KEY en los secretos.")
                        return
                        
                    cliente_ia = crear_cliente_groq(api_key)
                    modelo_activo = obtener_modelo_activo_visor(api_key)
                    
                    instrucciones = (
                        f"Eres un ingeniero experto de CONAGUA respondiendo dudas sobre el acuífero {clave_ac} - {nombre_ac}. "
                        f"Responde ÚNICAMENTE basándote en este contexto técnico oficial:\n\n{contexto_global_str}\n\n"
                        f"Si la respuesta no está en el contexto, di cordialmente que no tienes esa información."
                    )
                    
                    mensajes_ia = [{"role": "system", "content": instrucciones}]
                    for m in st.session_state[chat_key][-4:]: 
                        mensajes_ia.append({"role": m["role"], "content": m["content"]})
                    
                    response = cliente_ia.chat.completions.create(
                        model=modelo_activo,
                        messages=mensajes_ia,
                        temperature=0.2 
                    )
                    
                    respuesta = response.choices[0].message.content
                    st.markdown(respuesta)
                    st.session_state[chat_key].append({"role": "assistant", "content": respuesta})
                    
                except Exception:
                    logger.exception("Error de conexión con IA en SIG")
                    st.error("❌ No fue posible obtener respuesta del asistente de IA en este momento.")

# =======================================================
# 🧠 CONSTRUCTOR DE CONTEXTO GLOBAL HÍDRICO (RAG ENTERPRISE)
# =======================================================
def obtener_resumen_fraccion(id_capa, clave_ac, campo_nombre, campo_fecha=None, prefijo_fecha="DOF: "):
    fraccion = cargar_fraccion(id_capa, clave_ac)
    if fraccion is None or fraccion.empty: return "Sin registros aplicables."
        
    unicos = fraccion.drop_duplicates(subset=[campo_nombre])
    elementos = []
    for _, row in unicos.iterrows():
        nom = limpiar_texto(row.get(campo_nombre))
        if nom:
            nom = nom.title()
            if campo_fecha and pd.notna(row.get(campo_fecha)):
                f_limpia = formatear_fecha(row.get(campo_fecha))
                elementos.append(f"{nom} ({prefijo_fecha}{f_limpia})")
            else: elementos.append(nom)
    return ", ".join(elementos) if elementos else "Sin registros aplicables."

def obtener_texto_municipios_ia(clave_ac):
    from core.config import DICCIONARIO_ESTADOS
    fraccion = cargar_fraccion("municipios", clave_ac)
    if fraccion is None or fraccion.empty or 'CVE_ENT' not in fraccion.columns or 'NOMGEO' not in fraccion.columns:
        return "Sin municipios registrados."
    
    resumen_mun = []
    agrupados = fraccion.groupby('CVE_ENT')
    for cve_ent, group in agrupados:
        try: cve_str = str(int(float(cve_ent))).zfill(2)
        except (ValueError, TypeError): cve_str = str(cve_ent).zfill(2)
        edo = DICCIONARIO_ESTADOS.get(cve_str, f"Estado {cve_str}")
        muns = sorted(group['NOMGEO'].dropna().astype(str).unique().tolist())
        if muns: resumen_mun.append(f"  * {edo}: {', '.join([m.title() for m in muns])}")
            
    return "\n".join(resumen_mun) if resumen_mun else "Sin información detallada."

def construir_contexto_completo(clave_ac, nombre_ac, estado, datos_ac, 
                                 parrafo_vol, parrafo_aprov, parrafo_dma,
                                 df_resumen, conteo_usos, 
                                 df_bal_ent, df_bal_sal, df_bal_alm,
                                 df_verts, df_flujo_ent, df_flujo_sal, df_etr, df_alm, dato_zona_disp):
    ctx = []
    ctx.append(f"Acuífero Oficial: {clave_ac} - {nombre_ac} | Estado Principal: {estado}")
    org_cuenca = limpiar_texto(datos_ac.get('REGION_ADM'))
    ctx.append(f"Región Administrativa y Organismo de Cuenca del acuífero {clave_ac}:\n- {org_cuenca if org_cuenca else 'Sin información.'}")
    dir_local = limpiar_texto(datos_ac.get('UNIDAD_ADM'))
    ctx.append(f"Dirección Local y Unidad Administrativa del acuífero {clave_ac}:\n- {dir_local if dir_local else 'Sin información.'}")
    if dato_zona_disp and str(dato_zona_disp).lower() != 'nan': ctx.append(f"Zona de Disponibilidad Oficial: Zona {dato_zona_disp}")

    lim_nom, lim_fec = limpiar_texto(datos_ac.get('excel_LIM_NOM')), limpiar_texto(datos_ac.get('excel_LIM_FECHA'))
    if lim_nom:
        fec_str = f" (Publicado en DOF: {formatear_fecha(lim_fec)})" if lim_fec else ""
        ctx.append(f"Acuerdo de Límites Oficiales:\n- {lim_nom}{fec_str}")

    vedas_nom, vedas_fec = limpiar_texto(datos_ac.get('vedas_NOM_OFI')), limpiar_texto(datos_ac.get('vedas_FECHA_DOF'))
    if vedas_nom and str(vedas_nom).lower() != 'nan':
        fec_str = f" (DOF: {formatear_fecha(vedas_fec)})" if vedas_fec else ""
        ctx.append(f"Decretos de Veda Aplicables:\n- {vedas_nom}{fec_str}")

    acuerdos_nom, acuerdos_fec = limpiar_texto(datos_ac.get('acuerdos_generales_NOM_OFI')), limpiar_texto(datos_ac.get('acuerdos_generales_FECHA_DOF'))
    if acuerdos_nom and str(acuerdos_nom).lower() != 'nan':
        fec_str = f" (DOF: {formatear_fecha(acuerdos_fec)})" if acuerdos_fec else ""
        ctx.append(f"Acuerdos Generales:\n- {acuerdos_nom}{fec_str}")

    cotas_nom = limpiar_texto(datos_ac.get('cotas_nom_cotas'))
    if cotas_nom and str(cotas_nom).lower() != 'nan': ctx.append(f"COTAS: {cotas_nom}")

    ctx.append(f"Municipios Ubicados Dentro:\n{obtener_texto_municipios_ia(clave_ac)}")
    ctx.append(f"Consejo de Cuenca: {obtener_resumen_fraccion('consejos_cuenca', clave_ac, 'NOMCONSEJC', 'FECHA_INST', 'Instalado: ')}")
    ctx.append(f"ANP Federales: {obtener_resumen_fraccion('anp_federal', clave_ac, 'NOMBRE', 'PRIM_DEC', 'DOF: ')}")
    ctx.append(f"ANP Estatales: {obtener_resumen_fraccion('anp_estatal', clave_ac, 'NOMBRE', 'ULT_DEC', 'Últ. Dec: ')}")
    ctx.append(f"Sitios RAMSAR: {obtener_resumen_fraccion('ramsar', clave_ac, 'RAMSAR', 'FECHA', 'Fecha: ')}")

    if parrafo_vol and "No hay información" not in parrafo_vol: ctx.append(f"Volúmenes de Extracción (REPDA):\n{parrafo_vol}")
    if not df_resumen.empty: ctx.append("Tabla de Usos REPDA:\n\n" + df_resumen.to_markdown(index=False))
    if parrafo_aprov and "No hay información" not in parrafo_aprov: ctx.append(f"Censo de Aprovechamientos:\n{parrafo_aprov}")
    if not conteo_usos.empty: ctx.append("Conteo de Aprovechamientos:\n\n" + conteo_usos.to_markdown(index=False))
    if parrafo_dma: ctx.append(f"Disponibilidad Media Anual (DMA):\n{parrafo_dma}")

    if df_bal_ent is not None and not df_bal_ent[df_bal_ent['CLV_ACUI'] == clave_ac].empty:
        ctx.append("Tabla Entradas Balance (hm³/año):\n\n" + df_bal_ent[df_bal_ent['CLV_ACUI'] == clave_ac][['CONCEPTO', 'VOLUMEN_hm3']].to_markdown(index=False))
    if df_bal_sal is not None and not df_bal_sal[df_bal_sal['CLV_ACUI'] == clave_ac].empty:
        cols_sal = [c for c in ['CONCEPTO', 'VOLUMEN_hm3', 'DNC_hm3'] if c in df_bal_sal.columns]
        ctx.append("Tabla Salidas Balance (hm³/año):\n\n" + df_bal_sal[df_bal_sal['CLV_ACUI'] == clave_ac][cols_sal].to_markdown(index=False))
    if df_bal_alm is not None and not df_bal_alm[df_bal_alm['CLV_ACUI'] == clave_ac].empty:
        ctx.append("Tabla ΔV(S) (hm³/año):\n\n" + df_bal_alm[df_bal_alm['CLV_ACUI'] == clave_ac][['CONCEPTO', 'VOLUMEN_hm3']].to_markdown(index=False))
    if df_flujo_ent is not None and not df_flujo_ent[df_flujo_ent['CLV_ACUI'] == clave_ac].empty:
        ctx.append("Memoria Eh:\n\n" + df_flujo_ent[df_flujo_ent['CLV_ACUI'] == clave_ac].drop(columns=['CLV_ACUI'], errors='ignore').to_markdown(index=False))
    if df_flujo_sal is not None and not df_flujo_sal[df_flujo_sal['CLV_ACUI'] == clave_ac].empty:
        ctx.append("Memoria Sh:\n\n" + df_flujo_sal[df_flujo_sal['CLV_ACUI'] == clave_ac].drop(columns=['CLV_ACUI'], errors='ignore').to_markdown(index=False))
    if df_etr is not None and not df_etr[df_etr['CLV_ACUI'] == clave_ac].empty:
        ctx.append("Memoria ETR:\n\n" + df_etr[df_etr['CLV_ACUI'] == clave_ac].drop(columns=['CLV_ACUI'], errors='ignore').to_markdown(index=False))
    if df_alm is not None and not df_alm[df_alm['CLV_ACUI'] == clave_ac].empty:
        ctx.append("Memoria ΔV(S):\n\n" + df_alm[df_alm['CLV_ACUI'] == clave_ac].drop(columns=['CLV_ACUI'], errors='ignore').to_markdown(index=False))
    if df_verts is not None and not df_verts[df_verts['ID_ACUIFERO'] == clave_ac].empty:
        ctx.append(f"Catálogo Vértices ({len(df_verts[df_verts['ID_ACUIFERO'] == clave_ac])} totales):\n\n" + df_verts[df_verts['ID_ACUIFERO'] == clave_ac].head(6)[['VERTICE', 'LONG_G', 'LONG_M', 'LONG_S', 'LAT_G', 'LAT_M', 'LAT_S']].to_markdown(index=False))

    return "\n\n".join(ctx)

@st.dialog("📐 Catálogo de Vértices (Poligonal Oficial)", width="large")
def modal_vertices(clave_ac):
    df_vertices_global = get_df_vertices()
    if df_vertices_global is not None:
        # Preservar el orden secuencial oficial publicado en el DOF (crítico en acuíferos multipolígono)
        df_verts_filtrado = df_vertices_global[df_vertices_global['ID_ACUIFERO'] == clave_ac].copy()

        if not df_verts_filtrado.empty:
            if 'OBSERVACIONES' in df_verts_filtrado.columns:
                df_verts_filtrado['OBSERVACIONES'] = df_verts_filtrado['OBSERVACIONES'].fillna('')
            else:
                df_verts_filtrado['OBSERVACIONES'] = ''

            st.write("Listado de coordenadas topográficas publicadas en el Diario Oficial de la Federación:")

            html = """
            <style>
                .tabla-oficial { width: 100%; border-collapse: collapse; font-family: 'Noto Sans', sans-serif; font-size: 13px; text-align: center; }
                .tabla-oficial th { background-color: #f8f9fa; border: 1px solid #dee2e6; padding: 8px; vertical-align: middle; font-weight: bold; }
                .tabla-oficial td { border: 1px solid #dee2e6; padding: 6px; }
            </style>
            <table class="tabla-oficial">
                <thead>
                    <tr>
                        <th rowspan="2">VÉRTICE</th>
                        <th colspan="3">LONGITUD OESTE</th>
                        <th colspan="3">LATITUD NORTE</th>
                        <th rowspan="2">OBSERVACIONES</th>
                    </tr>
                    <tr>
                        <th>GRADOS</th><th>MINUTOS</th><th>SEGUNDOS</th>
                        <th>GRADOS</th><th>MINUTOS</th><th>SEGUNDOS</th>
                    </tr>
                </thead>
                <tbody>
            """
            def a_float(val):
                try:
                    if val is None or pd.isna(val): return 0.0
                    f = abs(float(val))
                    return 0.0 if math.isnan(f) else f
                except (ValueError, TypeError):
                    return 0.0

            for _, row in df_verts_filtrado.iterrows():
                seg_long = f"{a_float(row.get('LONG_S', 0)):.1f}".replace("-0.0", "0.0")
                seg_lat  = f"{a_float(row.get('LAT_S', 0)):.1f}".replace("-0.0", "0.0")
                html += f"<tr><td>{_html.escape(str(row.get('VERTICE','')))}</td><td>{_html.escape(str(row.get('LONG_G','')))}</td><td>{_html.escape(str(row.get('LONG_M','')))}</td><td>{seg_long}</td><td>{_html.escape(str(row.get('LAT_G','')))}</td><td>{_html.escape(str(row.get('LAT_M','')))}</td><td>{seg_lat}</td><td>{_html.escape(str(row.get('OBSERVACIONES','')))}</td></tr>"
            
            html += "</tbody></table>"
            st.markdown("\n".join([line.strip() for line in html.split('\n')]), unsafe_allow_html=True)
            
            buffer = io.BytesIO()
            with pd.ExcelWriter(buffer, engine='xlsxwriter') as writer:
                workbook = writer.book
                worksheet = workbook.add_worksheet('Poligonal_Oficial')
                fmt_header = workbook.add_format({'font_name': 'Noto Sans Condensed', 'font_size': 10, 'bold': True, 'bg_color': '#C0D7EE', 'align': 'center', 'valign': 'vcenter', 'border': 1})
                fmt_data = workbook.add_format({'font_name': 'Noto Sans', 'font_size': 9, 'align': 'center', 'valign': 'vcenter', 'border': 1})
                fmt_segundos = workbook.add_format({'font_name': 'Noto Sans', 'font_size': 9, 'align': 'center', 'valign': 'vcenter', 'border': 1, 'num_format': '0.0'})
                
                worksheet.merge_range('A1:A2', 'VÉRTICE', fmt_header)
                worksheet.merge_range('B1:D1', 'LONGITUD OESTE', fmt_header)
                worksheet.merge_range('E1:G1', 'LATITUD NORTE', fmt_header)
                worksheet.merge_range('H1:H2', 'OBSERVACIONES', fmt_header)
                
                sub_headers = ['GRADOS', 'MINUTOS', 'SEGUNDOS', 'GRADOS', 'MINUTOS', 'SEGUNDOS']
                for i, text in enumerate(sub_headers): worksheet.write(1, i + 1, text, fmt_header)
                
                for r_idx, (_, row) in enumerate(df_verts_filtrado.iterrows()):
                    fila_excel = r_idx + 2
                    worksheet.write(fila_excel, 0, row.get('VERTICE'), fmt_data)
                    worksheet.write(fila_excel, 1, row.get('LONG_G'), fmt_data)
                    worksheet.write(fila_excel, 2, row.get('LONG_M'), fmt_data)
                    worksheet.write_number(fila_excel, 3, a_float(row.get('LONG_S')), fmt_segundos) 
                    worksheet.write(fila_excel, 4, row.get('LAT_G'), fmt_data)
                    worksheet.write(fila_excel, 5, row.get('LAT_M'), fmt_data)
                    worksheet.write_number(fila_excel, 6, a_float(row.get('LAT_S')), fmt_segundos)
                    worksheet.write(fila_excel, 7, row.get('OBSERVACIONES'), fmt_data)
                
                worksheet.set_column('A:A', 10)
                worksheet.set_column('B:G', 12)
                worksheet.set_column('H:H', 30)

            st.download_button(
                label="⬇️ Descargar Listado de Vértices (Excel)",
                data=buffer.getvalue(),
                file_name=f"Vertices_Acuifero_{clave_ac}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                width="stretch"
            )
        else:
            st.warning("Aún no se ha digitalizado el catálogo de vértices para este acuífero.")
    else:
        st.error("Archivo 'Vertices.xlsx' no encontrado.")

@st.dialog("📊 Memoria de Cálculo Detallada", width="large")
def modal_tablas_calculo(clave_ac, tabla_tipo):
    mapeo_config = {
        "Eh": {
            "archivo": "Flujo_Horizontal_Entradas.parquet", 
            "titulo": "Entrada horizontal subterránea (Eh)",
            "cols": {"LONG_B_m": "LONGITUD B (m)", "ANCHO_a_m": "ANCHO a (m)", 
                     "h2_h1_m": "h₂-h₁ (m)", "GRADIENTE_i": "GRADIENTE i", "T_m2_s": "T (m²/s)", 
                     "CAUDAL_Q_m3_s": "CAUDAL Q (m³/s)", "VOLUMEN_hm3": "VOLUMEN (hm³/año)"}
        },
        "Sh": {
            "archivo": "Flujo_Horizontal_Salidas.parquet", 
            "titulo": "Salida horizontal subterránea (Sh)",
            "cols": {"LONG_B_m": "LONGITUD B (m)", "ANCHO_a_m": "ANCHO a (m)", 
                     "h2_h1_m": "h₂-h₁ (m)", "GRADIENTE_i": "GRADIENTE i", "T_m2_s": "T (m²/s)", 
                     "CAUDAL_Q_m3_s": "CAUDAL Q (m³/s)", "VOLUMEN_hm3": "VOLUMEN (hm³/año)"}
        },
        "ETR": {
            "archivo": "Evapotranspiracion.parquet", 
            "titulo": "Evapotranspiración Real (ETR)",
            "cols": {"RANGOS_DE_PROFUNDIDAD_m": "RANGOS DE PROFUNDIDAD (m)", "PROFUNDIDAD_MEDIA_m": "PROFUNDIDAD MEDIA (m)", "AREA_km2": "ÁREA (km²)", 
                     "LAMINA_ETR_m": "LÁMINA ETR (m)", "PROF_MAX_EXTINCION_ETR": "PROFUNDIDAD MÁXIMA DE EXTINCIÓN DE LA ETR",
                     "PORCENTAJE_ETR": "% ETR", "VOLUMEN_ETR_hm3_ano": "VOLUMEN ETR (hm³/año)"}
        },
        "ΔV(S)": {
            "archivo": "Cambio_Almacenamiento.parquet", 
            "titulo": "Cambio de Almacenamiento ΔV(S)",
            "cols": {"EVOLUCION_m": "EVOLUCIÓN (m)", "EVOLUCION_MEDIA_m": "EVOLUCIÓN MEDIA (m)",
                     "AREA_km2": "ÁREA (km²)", "Sy": "Sy", "VOLUMEN_hm3": "ΔV(S) (hm³/año)"}
        }
    }
    
    config = mapeo_config.get(tabla_tipo)
    if config:
        df_fuente = cargar_parquet(config["archivo"])
        if df_fuente is not None:
            df_base = df_fuente[df_fuente['CLV_ACUI'] == clave_ac].copy()
            if not df_base.empty:
                df_mostrar = df_base.drop(columns=['CLV_ACUI'])
                col_texto = df_mostrar.columns[0]
                df_mostrar = df_mostrar[df_mostrar[col_texto].notna()]
                df_mostrar = df_mostrar[~df_mostrar[col_texto].astype(str).str.upper().isin(['CONCEPTO', 'NAN', ''])]
                df_mostrar = df_mostrar.rename(columns=config["cols"])
                
                if tabla_tipo in ["Eh", "Sh", "ETR"]:
                    col_vol = next((c for c in df_mostrar.columns if "VOLUMEN" in c.upper()), None)
                    if col_vol:
                        total_val = pd.to_numeric(df_mostrar[col_vol], errors='coerce').sum()
                        fila_total = pd.DataFrame({df_mostrar.columns[0]: ["TOTAL"], col_vol: [total_val]})
                        df_mostrar = pd.concat([df_mostrar, fila_total], ignore_index=True)
                
                if tabla_tipo == "ΔV(S)":
                    for idx, row in df_mostrar.iterrows():
                        if "PROMEDIO" in str(row[df_mostrar.columns[0]]).upper():
                            for col in df_mostrar.columns[1:-1]:
                                df_mostrar.at[idx, col] = float('nan')
                
                df_final = df_mostrar.copy().astype(str)
                for col in df_mostrar.columns:
                    if col != df_mostrar.columns[0]:
                        for idx in df_mostrar.index:
                            val_raw = df_mostrar.at[idx, col]
                            val = pd.to_numeric(val_raw, errors='coerce')
                            if pd.isna(val):
                                df_final.at[idx, col] = ""
                            else:
                                if "EVOLUCIÓN (m)" in col: df_final.at[idx, col] = str(val_raw)
                                elif any(x in col.upper() for x in ["VOLUMEN", "ΔV(S)", "EVOLUCIÓN MEDIA", "PROFUNDIDAD MEDIA", "% ETR", "SY", "ÁREA (KM²)"]):
                                    df_final.at[idx, col] = "{:.1f}".format(float(val))
                                elif any(x in col.upper() for x in ["LONGITUD B", "ANCHO A", "H₂-H₁", "PROFUNDIDAD MÁXIMA"]):
                                    df_final.at[idx, col] = "{:.0f}".format(float(val))
                                else: df_final.at[idx, col] = "{:.4f}".format(float(val))
                
                def aplicar_estilos(df):
                    styler = df.style
                    styler.set_table_styles([{
                        'selector': 'th',
                        'props': [('background-color', '#BDD7EE'), ('color', '#244062'), 
                                  ('font-family', 'Noto Sans'), ('text-align', 'center'),
                                  ('font-weight', 'bold'), ('border', '1px solid #dee2e6')]
                    }])
                    col0 = df.iloc[:, 0].astype(str).str.upper()
                    mask = col0.str.contains("TOTAL|PROMEDIO", na=False)
                    if mask.any():
                        styler.map(lambda x: 'background-color: #BDD7EE', subset=pd.IndexSlice[mask, :])
                    return styler
                
                st.write(f"**{config['titulo']}**")
                st.dataframe(aplicar_estilos(df_final), width="stretch", hide_index=True)
            else:
                st.warning("No hay registros.")
        else:
            st.error("Archivo Parquet no cargado.")
    else:
        st.error("Configuración de tabla no válida.")

# =======================================================
# 🎛️ 4. INTERFAZ PRINCIPAL Y PANEL DE CONTROL
# =======================================================
# Variables de estado
if "filtro_estado_sel" not in st.session_state: st.session_state["filtro_estado_sel"] = None
if "filtro_acuifero_sel" not in st.session_state: st.session_state["filtro_acuifero_sel"] = None
if "sb_municipio" not in st.session_state: st.session_state["sb_municipio"] = None
if "municipio_buscado_activo" not in st.session_state: st.session_state["municipio_buscado_activo"] = None
if "sb_localidad" not in st.session_state: st.session_state["sb_localidad"] = None
if "localidad_buscada_activa" not in st.session_state: st.session_state["localidad_buscada_activa"] = None
if "origen_seleccion" not in st.session_state: st.session_state["origen_seleccion"] = None

# Catálogos globales en memoria
lista_opciones_municipios, mapa_municipios = obtener_catalogo_municipios_maestro(gdf_maestro)
lista_opciones_localidades, mapa_localidades = obtener_catalogo_localidades_maestro(gdf_maestro)

# --- CALLBACKS SINCRONIZADOS ---
def on_municipio_change():
    sel_mun = st.session_state.get("sb_municipio")
    if not sel_mun:
        st.session_state["municipio_buscado_activo"] = None
        return
    info = mapa_municipios.get(sel_mun)
    if info:
        st.session_state["filtro_estado_sel"] = info["estado"]
        st.session_state["sb_estado"] = info["estado"]
        st.session_state["filtro_acuifero_sel"] = info["label_busqueda"]
        st.session_state["sb_acuifero"] = info["label_busqueda"]
        st.session_state["municipio_buscado_activo"] = info["municipio"]
        # Limpiamos búsqueda por localidad para evitar conflicto
        st.session_state["sb_localidad"] = None
        st.session_state["localidad_buscada_activa"] = None
        st.session_state["origen_seleccion"] = "municipio"
        st.session_state["selector_capas_visuales"] = ["Municipios"]

def on_localidad_change():
    sel_loc = st.session_state.get("sb_localidad")
    if not sel_loc:
        st.session_state["localidad_buscada_activa"] = None
        return
    info = mapa_localidades.get(sel_loc)
    if info:
        st.session_state["filtro_estado_sel"] = info["estado"]
        st.session_state["sb_estado"] = info["estado"]
        st.session_state["filtro_acuifero_sel"] = info["label_busqueda"]
        st.session_state["sb_acuifero"] = info["label_busqueda"]
        st.session_state["localidad_buscada_activa"] = info["localidad"]
        # Limpiamos búsqueda por municipio para evitar conflicto
        st.session_state["sb_municipio"] = None
        st.session_state["municipio_buscado_activo"] = None
        st.session_state["origen_seleccion"] = "localidad"
        st.session_state["selector_capas_visuales"] = ["Localidades"]

def on_estado_change():
    nuevo_edo = st.session_state.get("sb_estado")
    st.session_state["filtro_estado_sel"] = nuevo_edo
    st.session_state["filtro_acuifero_sel"] = None
    st.session_state["sb_acuifero"] = None
    # Limpieza total de buscadores y capas
    st.session_state["sb_municipio"] = None
    st.session_state["municipio_buscado_activo"] = None
    st.session_state["sb_localidad"] = None
    st.session_state["localidad_buscada_activa"] = None
    st.session_state["selector_capas_visuales"] = []
    st.session_state["origen_seleccion"] = "manual"

def on_acuifero_change():
    nuevo_ac = st.session_state.get("sb_acuifero")
    st.session_state["filtro_acuifero_sel"] = nuevo_ac
    # Limpieza inmediata al seleccionar acuífero manualmente
    st.session_state["sb_municipio"] = None
    st.session_state["municipio_buscado_activo"] = None
    st.session_state["sb_localidad"] = None
    st.session_state["localidad_buscada_activa"] = None
    st.session_state["selector_capas_visuales"] = []
    st.session_state["origen_seleccion"] = "manual"

st.sidebar.header("🔍 Panel de Control")

# 🏛️ BUSCADOR POR MUNICIPIO
st.sidebar.selectbox(
    "🏛️ Buscar por Municipio:",
    lista_opciones_municipios,
    index=None,  # 👈 Al dejar None fijo, Streamlit muestra el círculo con la 'x' para borrar
    key="sb_municipio",
    placeholder="Teclea o elige un municipio...",
    on_change=on_municipio_change
)


# 🏘️ BUSCADOR POR LOCALIDAD
st.sidebar.selectbox(
    "🏘️ Buscar por Localidad:",
    lista_opciones_localidades,
    index=None,  # 👈 Muestra el círculo con la 'x' para borrar
    key="sb_localidad",
    placeholder="Teclea o elige una localidad...",
    on_change=on_localidad_change
)
st.sidebar.markdown("""
    <div style="font-size: 11px; color: #666; margin-top: -4px; margin-bottom: 12px;">
        O filtra manualmente por Estado y Acuífero:
    </div>
""", unsafe_allow_html=True)

# 🗺️ 2. SELECTOR DE ESTADO
lista_estados = sorted(gdf_maestro['NOM_EDO'].dropna().astype(str).apply(limpiar_texto).unique())

idx_edo = None
if st.session_state.get("filtro_estado_sel") in lista_estados:
    idx_edo = lista_estados.index(st.session_state["filtro_estado_sel"])

estado_seleccionado = st.sidebar.selectbox(
    "1. Estado:", 
    lista_estados, 
    index=idx_edo,
    key="sb_estado",
    placeholder="Elige un estado...",
    on_change=on_estado_change
)
st.session_state["filtro_estado_sel"] = estado_seleccionado

# 🗺️ 3. SELECTOR DE ACUÍFERO
seleccion_final, file_id_geo = None, None
if estado_seleccionado:
    gdf_filtrado_estado = gdf_maestro[gdf_maestro['NOM_EDO'].astype(str).apply(limpiar_texto) == estado_seleccionado].copy()
    gdf_filtrado_estado['label_busqueda'] = (
        gdf_filtrado_estado['CLV_ACUI'].astype(str).apply(limpiar_texto) + " - " + 
        gdf_filtrado_estado['NOM_ACUI'].astype(str).apply(limpiar_texto)
    )
    opciones_acuiferos = sorted(gdf_filtrado_estado['label_busqueda'].unique())
    
    idx_ac = None
    if st.session_state.get("filtro_acuifero_sel") in opciones_acuiferos:
        idx_ac = opciones_acuiferos.index(st.session_state["filtro_acuifero_sel"])
        
    seleccion_final = st.sidebar.selectbox(
        "2. Clave o Nombre del Acuífero:", 
        opciones_acuiferos, 
        index=idx_ac,
        key="sb_acuifero",
        placeholder="Teclea la clave o nombre...",
        on_change=on_acuifero_change
    )
    st.session_state["filtro_acuifero_sel"] = seleccion_final
    if seleccion_final:
        clave_actual = normalizar_clave(seleccion_final.split(" - ")[0])
        if st.session_state.get("acuifero_en_pantalla_sig") != clave_actual:
            if not st.session_state.get("puntos_recien_cargados", False):
                st.session_state["lista_marcadores"] = []
            st.session_state["puntos_recien_cargados"] = False
            
            if st.session_state.get("municipio_buscado_activo"):
                st.session_state["selector_capas_visuales"] = ["Municipios"]
            elif st.session_state.get("localidad_buscada_activa"):
                st.session_state["selector_capas_visuales"] = ["Localidades"]
            else:
                st.session_state["selector_capas_visuales"] = []
                
            st.session_state["acuifero_en_pantalla_sig"] = clave_actual
    
    datos_ac, clave_sel, nombre_ac = None, None, None
    if seleccion_final:
        clave_sel = normalizar_clave(seleccion_final.split(" - ")[0])
        coinc_ac = gdf_filtrado_estado[normalizar_serie_clave(gdf_filtrado_estado['CLV_ACUI']) == clave_sel]
        if coinc_ac.empty:
            coinc_ac = gdf_filtrado_estado[gdf_filtrado_estado['CLV_ACUI'].astype(str).apply(limpiar_texto) == seleccion_final.split(" - ")[0]]
        datos_ac = coinc_ac.iloc[0]
        nombre_ac = limpiar_texto(datos_ac['NOM_ACUI'])

    # =======================================================
    # 🗺️ CAPAS VISUALES Y COORDENADAS
    # =======================================================
    st.sidebar.markdown("---")
    st.sidebar.subheader("🗺️ Capas Visuales (Mapa)")
    diccionario_capas = {
        "Acuerdos Generales": ("acuerdos_generales", "#34495e", "NOM_OFI"),
        "Áreas Naturales Protegidas Estatales": ("anp_estatal", "#27ae60", "NOMBRE"),
        "Áreas Naturales Protegidas Federales": ("anp_federal", "#2ecc71", "NOMBRE"),
        "Consejos de Cuenca": ("consejos_cuenca", "#2980b9", "NOMCONSEJC"),
        "COTAS": ("cotas", "#16a085", "nom_cotas"),
        "Cultivos": ("cultivos", "#d35400", "dr"),
        "Distritos de Riego": ("distritos_riego", "#e67e22", "FIRST_NOMB"),
        "Localidades": ("localidades", "#d35400", "NOMGEO"),
        "Municipios": ("municipios", "#95a5a6", "NOMGEO"),
        "Organismos de Cuenca": ("organismos_cuenca", "#3498db", "NOMBRE"),
        "Reglamentos": ("reglamentos", "#c0392b", "NOM_OFI"),
        "Sitios RAMSAR": ("ramsar", "#00bcd4", "RAMSAR"),
        "Unidades de Riego": ("unidades_riego", "#f1c40f", "rha"),
        "Vedas": ("vedas", "#8e44ad", "NOM_OFI"),
        "Zonas de Reserva": ("zonas_reserva", "#e74c3c", "NOM_OFI"),
        "Zonas Reglamentadas": ("zonas_reglamentadas", "#9b59b6", "NOM_OFI")
    }

    capas_seleccionadas = st.sidebar.multiselect(
        "Selecciona qué fracciones ver en el mapa:", 
        list(diccionario_capas.keys()),
        key="selector_capas_visuales",
        placeholder="Elige una o más capas..."
    )

if "lista_marcadores" not in st.session_state:
    st.session_state["lista_marcadores"] = []
if "selector_capas_visuales" not in st.session_state:
    st.session_state["selector_capas_visuales"] = []
if "csv_uploader_key" not in st.session_state:
    st.session_state["csv_uploader_key"] = 0
if "sig_colores_infra" not in st.session_state:
    st.session_state["sig_colores_infra"] = dict(COLORES_INFRA_DEFAULT)
if "sig_color_ver" not in st.session_state:
    st.session_state["sig_color_ver"] = 0
if "sig_capas_usuario" not in st.session_state:
    st.session_state["sig_capas_usuario"] = []
if "sig_capa_ver" not in st.session_state:
    st.session_state["sig_capa_ver"] = 0

st.sidebar.markdown("---")
st.sidebar.subheader("📍 Puntos de Referencia / Pozos")
st.sidebar.markdown("""
    <div style="font-size: 11px; color: #666; margin-top: -14px; margin-bottom: 8px;">
        Ingresa coordenadas manuales o carga masiva vía CSV
    </div>
""", unsafe_allow_html=True)
st.sidebar.markdown("""
    <style>
        section[data-testid="stSidebar"] button[kind="secondary"],
        section[data-testid="stSidebar"] button[data-baseweb="button"]:not([kind="primary"]),
        section[data-testid="stSidebar"] div[data-testid="stDownloadButton"] button,
        section[data-testid="stSidebar"] div[data-testid="stLinkButton"] a {
            background-color: #e9ecef !important;
            border: 1px solid #ced4da !important;
            border-radius: 6px !important;
            color: #333333 !important;
            font-weight: 600 !important;
            width: 100% !important;
            min-height: 38px !important;
            box-shadow: 0 1px 2px rgba(0,0,0,0.05) !important;
            display: flex !important;
            align-items: center !important;
            justify-content: center !important;
            text-decoration: none !important;
            transition: all 0.2s ease !important;
            margin-top: 4px !important;
        }

        section[data-testid="stSidebar"] button[kind="secondary"]:hover,
        section[data-testid="stSidebar"] button[data-baseweb="button"]:not([kind="primary"]):hover,
        section[data-testid="stSidebar"] div[data-testid="stDownloadButton"] button:hover,
        section[data-testid="stSidebar"] div[data-testid="stLinkButton"] a:hover {
            background-color: #dde2e6 !important;
            border-color: #adb5bd !important;
            color: #000000 !important;
            box-shadow: 0 2px 4px rgba(0,0,0,0.1) !important;
        }

        section[data-testid="stSidebar"] button[kind="primary"] {
            border-radius: 6px !important;
            min-height: 38px !important;
            font-weight: 600 !important;
            margin-top: 4px !important;
        }
    </style>
""", unsafe_allow_html=True)

def obtener_icono_infraestructura(tipo_str, color_personalizado=None, colores_infra=None):
    tipo_canon = clasificar_tipo_infraestructura(tipo_str)
    color_final = resolver_color_infra(tipo_str, colores_infra, color_personalizado)

    if tipo_canon.startswith("Tanque"):
        return folium.DivIcon(html=f'<div style="width: 16px; height: 20px; background-color: {color_final}; border: 0.5px solid #ffffff; border-radius: 3px; box-shadow: 0 2px 5px rgba(0,0,0,0.5); box-sizing: border-box;"></div>', icon_size=(16, 20), icon_anchor=(8, 10))
    elif tipo_canon.startswith("PTAR"):
        return folium.DivIcon(html=f'<svg width="22" height="22" viewBox="0 0 22 22" style="filter: drop-shadow(0px 2px 4px rgba(0,0,0,0.5));"><polygon points="11,2 20,19 2,19" fill="{color_final}" stroke="#ffffff" stroke-width="0.5" stroke-linejoin="round"/></svg>', icon_size=(22, 22), icon_anchor=(11, 11))
    else:
        return folium.DivIcon(html=f'<div style="width: 17px; height: 17px; background-color: {color_final}; border: 0.5px solid #ffffff; border-radius: 50%; box-shadow: 0 2px 5px rgba(0,0,0,0.5); box-sizing: border-box;"></div>', icon_size=(17, 17), icon_anchor=(8, 8))

def auto_identificar_acuifero(lat, lon):
    try:
        val_lat = float(lat)
        val_lon = -abs(float(lon))
        pt_geom = Point(val_lon, val_lat)
        
        gdf_consulta = gdf_maestro
        if gdf_consulta.crs is None: gdf_consulta = gdf_consulta.set_crs(epsg=4326)
        posibles = gdf_consulta.iloc[list(gdf_consulta.sindex.intersection(pt_geom.bounds))]
        if posibles.empty: 
            posibles = gdf_consulta.iloc[list(gdf_consulta.sindex.intersection(pt_geom.buffer(0.0001).bounds))]

        coincidencias = posibles[posibles.geometry.contains(pt_geom)]
        if coincidencias.empty: 
            coincidencias = posibles[posibles.geometry.intersects(pt_geom.buffer(0.0001))]
        
        if not coincidencias.empty:
            fila = coincidencias.iloc[0]
            edo = limpiar_texto(fila['NOM_EDO'])
            label = f"{limpiar_texto(fila['CLV_ACUI'])} - {limpiar_texto(fila['NOM_ACUI'])}"
            if st.session_state.get("sb_acuifero") != label:
                st.session_state["sb_estado"] = edo
                st.session_state["sb_acuifero"] = label
                st.session_state["filtro_estado_sel"] = edo
                st.session_state["filtro_acuifero_sel"] = label
                st.session_state["sb_municipio"] = None
                st.session_state["municipio_buscado_activo"] = None
                st.session_state["puntos_recien_cargados"] = True
            return True
    except Exception: pass
    return False

def coordenadas_wgs84_validas(lat, lon) -> bool:
    """Valida que latitud esté en [-90, 90], longitud en [-180, 180] y no sea (0, 0)."""
    try:
        f_lat = float(lat)
        f_lon = float(lon)
    except (ValueError, TypeError):
        return False
    if not (math.isfinite(f_lat) and math.isfinite(f_lon)):
        return False
    if f_lat == 0.0 and f_lon == 0.0:
        return False
    if f_lat == 0.0 or f_lon == 0.0:
        return False
    return -90.0 <= f_lat <= 90.0 and -180.0 <= f_lon <= 180.0

if "form_pts_version" not in st.session_state:
    st.session_state["form_pts_version"] = 0

@st.fragment
def renderizar_controles_puntos():
    v = st.session_state.get("form_pts_version", 0)
    tab_manual, tab_csv = st.tabs(["✍️ Manual", "📁 Carga CSV"])
    
    with tab_manual:
        # Los inputs usan la versión dinámica para limpiarse sin colisionar en session_state
        nom_val = st.text_input("Identificador:", key=f"visor_nombre_punto_{v}", placeholder="Ej. Pozo San Bernardo")
        tipo_infra = st.selectbox(
            "Tipo de Infraestructura:", 
            TIPOS_INFRAESTRUCTURA, 
            key=f"visor_tipo_punto_{v}"
        )
        col_lat, col_lon = st.columns(2)
        lat_val = col_lat.number_input("Latitud (N):", value=0.0, format="%.5f", key=f"visor_lat_punto_{v}")
        lon_val = col_lon.number_input("Longitud (W):", value=0.0, format="%.5f", key=f"visor_lon_punto_{v}")
        c_btn1, c_btn2 = st.columns(2)
        
        # ➕ BOTÓN AGREGAR
        if c_btn1.button("➕ Agregar", width="stretch", type="primary", key="btn_agregar_manual"):
            if coordenadas_wgs84_validas(lat_val, lon_val):
                lon_final = -abs(float(lon_val))
                nuevo_pto = {
                    "lat": float(lat_val), 
                    "lon": lon_final, 
                    "nombre": nom_val.strip() if nom_val.strip() else f"Punto {len(st.session_state['lista_marcadores'])+1}", 
                    "tipo": tipo_infra
                }
                st.session_state["puntos_recien_cargados"] = True
                st.session_state["lista_marcadores"].append(nuevo_pto)
                
                # Autoidentificar si cae en otro acuífero
                if not auto_identificar_acuifero(lat_val, lon_final):
                    st.toast("📍 Punto agregado (fuera de los límites de acuíferos registrados).", icon="ℹ️")
                
                # Incrementamos versión para resetear los inputs sin tocar claves bloqueadas
                st.session_state["form_pts_version"] = v + 1
                
                # Avisamos a la app completa que actualice el mapa
                try:
                    st.rerun(scope="app")
                except TypeError:
                    st.rerun()
            else:
                st.warning("⚠️ Ingresa coordenadas WGS 84 válidas (Lat: -90 a 90, Lon: -180 a 180, distintas de 0).")

        # 🧹 BOTÓN LIMPIAR
        if c_btn2.button("🧹 Limpiar", width="stretch", type="secondary", key="btn_limpiar_manual"):
            st.session_state["lista_marcadores"] = []
            st.session_state["puntos_recien_cargados"] = False
            st.session_state["form_pts_version"] = v + 1
            try:
                st.rerun(scope="app")
            except TypeError:
                st.rerun()

    with tab_csv:
        st.markdown("""<div style="background-color: #f8f9fa; border: 1px dashed #ced4da; border-radius: 4px; padding: 6px 10px; font-size: 10px; color: #495057; margin-bottom: 8px;">Requisitos por archivo: columnas <b>Latitud</b> y <b>Longitud</b>. <i>(Puedes seleccionar varios CSV)</i></div>""", unsafe_allow_html=True)
        
        uploader_key = f"file_uploader_{st.session_state.get('csv_uploader_key', 0)}"
        
        # ⚡ accept_multiple_files=True permite arrastrar o seleccionar 2 o más CSVs a la vez
        archivos_csv = st.file_uploader(
            "Seleccionar archivos CSV", 
            type=['csv'], 
            accept_multiple_files=True, 
            label_visibility="collapsed", 
            key=uploader_key
        )
        
        c_csv1, c_csv2 = st.columns(2)
        
        # 🧹 Botón Limpiar
        if c_csv2.button("🧹 Limpiar", width="stretch", type="secondary", key="btn_limpiar_csv"):
            st.session_state["lista_marcadores"] = []
            st.session_state["puntos_recien_cargados"] = False
            st.session_state["csv_uploader_key"] = st.session_state.get("csv_uploader_key", 0) + 1
            st.session_state["form_pts_version"] = v + 1
            try:
                st.rerun(scope="app")
            except TypeError:
                st.rerun()
        
        # 🚀 Botón Cargar Múltiples Archivos
        if archivos_csv:
            if c_csv1.button(f"🚀 Cargar ({len(archivos_csv)})", width="stretch", type="primary", key="btn_cargar_csv"):
                total_nuevos_puntos = []
                archivos_exitosos = 0
                avisos_errores = []
                descartados_rango = 0

                for archivo in archivos_csv:
                    try:
                        archivo.seek(0)
                        try:
                            df_puntos = pd.read_csv(archivo, sep=None, engine='python', encoding='utf-8-sig')
                        except Exception:
                            archivo.seek(0)
                            df_puntos = pd.read_csv(archivo, sep=';', encoding='latin1')
                            
                        df_puntos.columns = df_puntos.columns.astype(str).str.strip()
                        cols_det = detectar_columnas_puntos(df_puntos.columns)
                        col_lat_csv = cols_det.get("lat")
                        col_lon_csv = cols_det.get("lon")
                        col_infra_csv = cols_det.get("tipo")
                        col_nom_csv = cols_det.get("nombre")
                        col_color_csv = cols_det.get("color")

                        if col_lat_csv and col_lon_csv:
                            pts_archivo = 0
                            for _, row in df_puntos.iterrows():
                                lat_raw = pd.to_numeric(str(row[col_lat_csv]).replace(',', '.').strip(), errors='coerce')
                                lon_raw = pd.to_numeric(str(row[col_lon_csv]).replace(',', '.').strip(), errors='coerce')
                                
                                if pd.notna(lat_raw) and pd.notna(lon_raw):
                                    if not coordenadas_wgs84_validas(lat_raw, lon_raw):
                                        descartados_rango += 1
                                        continue
                                    infra_val = str(row[col_infra_csv]).strip() if col_infra_csv and pd.notna(row[col_infra_csv]) else "Pozo existente"
                                    nom_item = str(row[col_nom_csv]).strip() if col_nom_csv and pd.notna(row[col_nom_csv]) else infra_val
                                    color_val = str(row[col_color_csv]).strip() if col_color_csv and pd.notna(row[col_color_csv]) else None
                                    total_nuevos_puntos.append({
                                        "lat": float(lat_raw), 
                                        "lon": -abs(float(lon_raw)), 
                                        "nombre": nom_item, 
                                        "tipo": infra_val, 
                                        "color_hex": color_val if color_hex_valido(color_val) else None
                                    })
                                    pts_archivo += 1
                            
                            if pts_archivo > 0:
                                archivos_exitosos += 1
                            else:
                                avisos_errores.append(f"'{archivo.name}': sin coordenadas numéricas válidas.")
                        else:
                            avisos_errores.append(f"'{archivo.name}': faltan columnas de Latitud/Longitud.")
                    except Exception as e:
                        avisos_errores.append(f"'{archivo.name}': error al procesar ({e})")

                if descartados_rango > 0:
                    avisos_errores.append(f"Se omitieron {descartados_rango} fila(s) con coordenadas fuera de rango WGS 84.")

                if total_nuevos_puntos:
                    st.session_state["puntos_recien_cargados"] = True
                    st.session_state["lista_marcadores"].extend(total_nuevos_puntos)
                    
                    # Autoidentificar acuífero con el primer punto válido si aplica
                    identificado = False
                    for pt in total_nuevos_puntos:
                        if auto_identificar_acuifero(pt["lat"], pt["lon"]):
                            identificado = True
                            break
                    
                    st.toast(f"✅ Se cargaron {len(total_nuevos_puntos)} punto(s) desde {archivos_exitosos} archivo(s).", icon="✅")
                    if not identificado:
                        st.toast("📍 Ningún punto coincidió con un acuífero registrado; se muestran en su ubicación WGS 84.", icon="ℹ️")
                    if avisos_errores:
                        for aviso in avisos_errores:
                            st.warning(f"⚠️ {aviso}")
                    
                    try:
                        st.rerun(scope="app")
                    except TypeError:
                        st.rerun()
                else:
                    st.error("❌ No se encontraron coordenadas válidas en los archivos seleccionados.")
                    if avisos_errores:
                        for aviso in avisos_errores:
                            st.warning(f"⚠️ {aviso}")
        else:
            c_csv1.button("🚀 Cargar", width="stretch", type="primary", disabled=True, key="btn_cargar_csv_dis")

    # 🎨 Selector de color de relleno por tipo de infraestructura (en formulario: 0 reruns al elegir)
    with st.expander("🎨 Color de Simbología", expanded=False):
        st.caption("Elige los colores de relleno y pulsa Aplicar:")
        c_ver = st.session_state.get("sig_color_ver", 0)
        colores_actuales = {
            k: str(st.session_state.get("sig_colores_infra", COLORES_INFRA_DEFAULT).get(k, v)).strip().lower()
            for k, v in COLORES_INFRA_DEFAULT.items()
        }
        nuevos_colores = {}
        with st.form(key=f"form_colores_sig_{c_ver}", border=False):
            c_ex, c_req = st.columns(2)
            pares_col = [
                ("Pozo existente", "Pozo requerido"),
                ("PTAR existente", "PTAR requerido"),
                ("Tanque existente", "Tanque requerido"),
            ]
            for idx_p, (t_ex, t_req) in enumerate(pares_col):
                with c_ex:
                    nuevos_colores[t_ex] = str(
                        st.color_picker(
                            t_ex,
                            value=colores_actuales[t_ex],
                            key=f"cp_sig_ex_{idx_p}_{c_ver}",
                        )
                    ).strip().lower()
                with c_req:
                    nuevos_colores[t_req] = str(
                        st.color_picker(
                            t_req,
                            value=colores_actuales[t_req],
                            key=f"cp_sig_req_{idx_p}_{c_ver}",
                        )
                    ).strip().lower()

            c_f1, c_f2 = st.columns(2)
            aplicar_col = c_f1.form_submit_button("✅ Aplicar", type="primary", width="stretch")
            reset_col = c_f2.form_submit_button("↺ Restablecer", type="secondary", width="stretch")

        if reset_col:
            st.session_state["sig_colores_infra"] = dict(COLORES_INFRA_DEFAULT)
            st.session_state["sig_color_ver"] = c_ver + 1
            try:
                st.rerun(scope="app")
            except TypeError:
                st.rerun()
        elif aplicar_col:
            if nuevos_colores != colores_actuales:
                st.session_state["sig_colores_infra"] = nuevos_colores
                try:
                    st.rerun(scope="app")
                except TypeError:
                    st.rerun()

    num_marc = len(st.session_state["lista_marcadores"])
    if num_marc > 0:
        with st.expander(f"📋 Puntos en mapa ({num_marc})", expanded=False):
            limite = min(num_marc, 50)
            for idx_pt in range(limite):
                pt = st.session_state["lista_marcadores"][idx_pt]
                c_txt, c_del = st.columns([0.78, 0.22], vertical_alignment="center")
                c_txt.caption(f"• **{pt.get('nombre', 'Punto')}** ({pt.get('tipo', '')})")
                if c_del.button("🗑️", key=f"btn_del_pt_{idx_pt}_{num_marc}", help="Eliminar este punto"):
                    st.session_state["lista_marcadores"].pop(idx_pt)
                    try:
                        st.rerun(scope="app")
                    except TypeError:
                        st.rerun()
            if num_marc > 50:
                st.caption(f"Mostrando 50 de {num_marc} puntos.")

        st.markdown("<div style='margin-top: 8px;'></div>", unsafe_allow_html=True)
        from utils.formatters import sanear_df_excel
        df_descarga = pd.DataFrame(st.session_state["lista_marcadores"]).rename(columns={"tipo": "Infraestructura", "nombre": "Nombre", "lat": "Latitud", "lon": "Longitud"})
        cols_exp_pts = [c for c in ["Infraestructura", "Nombre", "Latitud", "Longitud"] if c in df_descarga.columns]
        csv_data = sanear_df_excel(df_descarga[cols_exp_pts]).to_csv(index=False).encode('utf-8-sig')
        st.download_button(label="⬇️ Descargar Puntos (CSV)", data=csv_data, file_name="puntos_guardados.csv", mime="text/csv", width="stretch")

with st.sidebar:
    renderizar_controles_puntos()

@st.fragment
def renderizar_capas_usuario():
    c_ver = st.session_state.get("sig_capa_ver", 0)
    capas_usr = st.session_state.get("sig_capas_usuario", [])
    with st.expander("📂 Cargar Capa (Polígono / Camino)", expanded=False):
        st.caption("Sube GeoJSON, KML, KMZ, GPX o Shapefile (.zip):")
        with st.form(key=f"form_capa_usuario_{c_ver}", border=False):
            archivo_vec = st.file_uploader(
                "Archivo vectorial",
                type=["geojson", "json", "kml", "kmz", "gpx", "zip"],
                label_visibility="collapsed",
                key=f"up_capa_usr_{c_ver}",
            )
            nom_capa_inp = st.text_input(
                "Nombre en simbología (opcional):",
                placeholder="Ej. Línea de conducción",
                key=f"nom_capa_usr_{c_ver}",
            )
            c_u1, c_u2 = st.columns([0.42, 0.58])
            with c_u1:
                col_capa_inp = st.color_picker("Color", value="#9f2241", key=f"col_capa_usr_{c_ver}")
            with c_u2:
                op_capa_pct = st.slider("Relleno (%)", 0, 100, 25, step=5, key=f"op_capa_usr_{c_ver}")
            enviar_capa = st.form_submit_button("➕ Cargar capa al mapa", type="primary", width="stretch")

        if enviar_capa:
            if archivo_vec is None:
                st.warning("⚠️ Selecciona un archivo GeoJSON, KML, KMZ, GPX o .zip primero.")
            else:
                try:
                    capa_obj = cargar_capa_vectorial_usuario(
                        archivo_vec,
                        nombre_custom=nom_capa_inp,
                        color=col_capa_inp,
                        opacidad=op_capa_pct / 100.0,
                    )
                    st.session_state["sig_capas_usuario"].append(capa_obj)
                    st.session_state["sig_capa_ver"] = c_ver + 1
                    st.toast(f"✅ Capa '{capa_obj['nombre']}' cargada ({capa_obj['num_geoms']} geometrías).", icon="✅")
                    try:
                        st.rerun(scope="app")
                    except TypeError:
                        st.rerun()
                except Exception as exc_capa:
                    st.error(f"❌ No se pudo cargar la capa: {exc_capa}")

    if capas_usr:
        with st.expander(f"🗂️ Capas cargadas ({len(capas_usr)})", expanded=False):
            for idx_cu, cu in enumerate(capas_usr):
                c_txt, c_del = st.columns([0.78, 0.22], vertical_alignment="center")
                c_txt.markdown(
                    f"<span style='display:inline-block;width:10px;height:10px;border-radius:2px;background:{cu['color']};margin-right:6px;'></span>"
                    f"<b>{_html.escape(cu['nombre'])}</b> ({cu['num_geoms']})",
                    unsafe_allow_html=True,
                )
                if c_del.button("🗑️", key=f"btn_del_capa_usr_{idx_cu}_{len(capas_usr)}", help="Quitar capa"):
                    st.session_state["sig_capas_usuario"].pop(idx_cu)
                    try:
                        st.rerun(scope="app")
                    except TypeError:
                        st.rerun()
            if st.button("🧹 Quitar todas las capas", type="secondary", width="stretch", key="btn_clear_capas_usr"):
                st.session_state["sig_capas_usuario"] = []
                try:
                    st.rerun(scope="app")
                except TypeError:
                    st.rerun()

with st.sidebar:
    renderizar_capas_usuario()

# =======================================================
# 🌍 MÓDULO KMZ AISLADO (SIN REINICIOS DE MAPA NI PÁGINA)
# =======================================================
@st.fragment
def renderizar_modulo_kmz(clave_sel, nombre_ac, datos_ac, capas_seleccionadas, diccionario_capas):
    marcadores_json = json.dumps(st.session_state.get("lista_marcadores", []), sort_keys=True, ensure_ascii=False)
    colores_infra_json = json.dumps(st.session_state.get("sig_colores_infra", COLORES_INFRA_DEFAULT), sort_keys=True)
    capas_usr_json = json.dumps(st.session_state.get("sig_capas_usuario", []), sort_keys=True, ensure_ascii=False)
    _firma_kmz = (clave_sel, tuple(capas_seleccionadas), marcadores_json, colores_infra_json, capas_usr_json)
    
    # Si cambian capas, puntos, colores o acuífero, se invalida el archivo previo
    if st.session_state.get("kmz_firma") != _firma_kmz:
        st.session_state.pop("kmz_bytes", None)
        st.session_state["kmz_firma"] = None
        
    if st.session_state.get("kmz_bytes") is None:
        if st.button("🌍 Preparar KMZ (Acuífero y Capas)", width="stretch", key="btn_preparar_kmz"):
            with st.spinner("Empaquetando KMZ..."):
                st.session_state["kmz_bytes"] = obtener_kmz_cacheado(
                    clave_sel, nombre_ac, datos_ac, tuple(capas_seleccionadas),
                    marcadores_json, colores_infra_json, diccionario_capas, capas_usr_json
                )
                st.session_state["kmz_firma"] = _firma_kmz
                # ⚡ Solo refresca este botón para cambiar a descarga (no recarga el mapa)
                try:
                    st.rerun(scope="fragment")
                except TypeError:
                    st.rerun()
    else:
        # ⚡ Al estar en el fragmento, el clic de descarga no reinicia la página
        st.download_button(
            label="⬇️ Descargar KMZ (Acuífero y Capas)",
            data=st.session_state["kmz_bytes"],
            file_name=f"{clave_sel}_{(nombre_ac or clave_sel).replace(' ', '_')}.kmz",
            mime="application/vnd.google-earth.kmz",
            width="stretch",
            key="btn_descargar_kmz"
        )

# Ejecutamos el módulo dentro de la barra lateral
if seleccion_final and datos_ac is not None:
    with st.sidebar:
        renderizar_modulo_kmz(clave_sel, nombre_ac, datos_ac, capas_seleccionadas, diccionario_capas)

@st.fragment
def renderizar_descarga_mapa_geo(clave_sel, file_id_geo):
    geo_key = f"geo_bytes_{file_id_geo}"
    geo_err_key = f"geo_err_{file_id_geo}"
    bytes_guardados = st.session_state.get(geo_key)
    if bytes_guardados:
        st.download_button(
            label="⬇️ Descargar Mapa (PNG)",
            data=bytes_guardados,
            file_name=f"Mapa_Geologico_{clave_sel}.png",
            mime="image/png",
            type="secondary",
            width="stretch",
            key=f"btn_dl_geo_sb_{clave_sel}",
        )
    elif st.session_state.get(geo_err_key):
        st.warning("⚠️ No se pudo descargar directo de Drive.")
        st.link_button("🔗 Abrir en Google Drive", url=f"https://drive.google.com/file/d/{file_id_geo}/view", width="stretch")
    else:
        if st.button("⛰️ Preparar Mapa Geológico (PNG)", width="stretch", type="secondary", key=f"btn_prep_geo_sb_{clave_sel}"):
            with st.spinner("Descargando mapa geológico..."):
                datos_img = descargar_imagen_drive_bytes(file_id_geo)
            if datos_img:
                st.session_state[geo_key] = datos_img
            else:
                st.session_state[geo_err_key] = True
            try:
                st.rerun(scope="fragment")
            except TypeError:
                st.rerun()

# =======================================================
# 🟢 SINCRONIZACIÓN Y PROCESAMIENTO BAJO DEMANDA (LAZY)
# =======================================================
if seleccion_final:
    clave_sel = normalizar_clave(seleccion_final.split(" - ")[0])
    st.session_state["clave_sig"] = clave_sel
    st.session_state["nombre_sig"] = nombre_ac
    if 'AREA_KM2' in datos_ac:
        st.session_state["area_total_sig"] = round(float(datos_ac['AREA_KM2']), 1)
    
    clave_acuifero = st.session_state["clave_sig"]
    nombre_acuifero = st.session_state["nombre_sig"]

    st.sidebar.markdown("---")
    st.sidebar.subheader("⛰️ Mapa Geológico")
    
    df_links_global = get_df_links()
    if df_links_global is not None:
        link_row = df_links_global[df_links_global['clave'] == clave_sel]
        if not link_row.empty:
            file_id_geo = procesar_link_drive(link_row.iloc[0].get('link'))
            if file_id_geo:
                with st.sidebar:
                    renderizar_descarga_mapa_geo(clave_sel, file_id_geo)
            else:
                st.sidebar.info("📂 Mapa geológico próximamente disponible.")
        else:
            st.sidebar.info("📂 Mapa geológico próximamente disponible.")
    
    parrafo_vol_ia, vol_total, df_resumen = "No hay información de volúmenes REPDA disponible.", 0.0, pd.DataFrame()
    repda_encontrado = False
    df_repda_global = get_df_repda()
    if df_repda_global is not None:
        r_filtrado = df_repda_global[df_repda_global['Clave de acuífero'] == clave_acuifero]
        if not r_filtrado.empty:
            repda_encontrado = True
            d_repda = r_filtrado.iloc[0]
            _vol_tot_num = pd.to_numeric(d_repda.get('Volumen total (hm3/año)'), errors='coerce')
            vol_total = float(_vol_tot_num) if pd.notna(_vol_tot_num) else 0.0
            registros = []
            for c in df_repda_global.columns:
                if c in ['Clave de acuífero', 'Acuífero', 'Volumen total (hm3/año)', 'Porcentaje Total']:
                    continue
                val_num = pd.to_numeric(d_repda.get(c), errors='coerce')
                if pd.notna(val_num) and float(val_num) > 0:
                    v_f = float(val_num)
                    registros.append({
                        "Tipo de Uso": c.replace(" (hm3/año)", "").strip(),
                        "Volumen (hm³/año)": v_f,
                        "Porcentaje (%)": ((v_f / vol_total) * 100) if vol_total > 0 else 0.0,
                    })
            if registros:
                df_resumen = pd.DataFrame(registros).sort_values(by="Volumen (hm³/año)", ascending=False).reset_index(drop=True)
                df_texto = df_resumen[df_resumen['Volumen (hm³/año)'] >= 0.1].copy().reset_index(drop=True)
                if not df_texto.empty:
                    dic_usos = {"Agrícola": "uso agrícola", "Público Urbano": "uso público-urbano", "Industrial": "uso industrial", "Pecuario": "uso pecuario", "Doméstico": "uso doméstico", "Acuacultura": "uso de acuacultura", "Diferentes usos": "diferentes usos", "Servicios": "servicios", "Comercio": "comercio", "Otros": "otros usos"}
                    frags = [f"{r['Volumen (hm³/año)']:.1f} hm³/año ({r['Porcentaje (%)']:.1f} %) " + ("corresponde a " if i == 0 else "a ") + dic_usos.get(r['Tipo de Uso'].strip(), r['Tipo de Uso'].strip().lower()) for i, r in df_texto.iterrows()]
                    parrafo_vol_ia = f"El volumen total de extracción para esa fecha asciende a {vol_total:.1f} hm³/año del cual {', '.join(frags[:-1]) + f', y {frags[-1]}' if len(frags)>1 else frags[0]}."

    parrafo_aprov_ia, total_aprov, conteo_usos = "No hay información de conteo de aprovechamientos disponible.", 0, pd.DataFrame()
    df_aprov_resumen = get_resumen_aprov()
    if df_aprov_resumen is not None and not df_aprov_resumen.empty:
        a_filtrado = df_aprov_resumen[df_aprov_resumen['Cve_Acuif'] == clave_acuifero].copy()
        if not a_filtrado.empty:
            conteo_usos = (
                a_filtrado[['Tipo de Uso', 'Cantidad']]
                .sort_values(by='Cantidad', ascending=False)
                .reset_index(drop=True)
            )
            total_aprov = int(conteo_usos['Cantidad'].sum())
            conteo_usos['Porcentaje (%)'] = ((conteo_usos['Cantidad'] / total_aprov) * 100) if total_aprov > 0 else 0.0
            dic_usos_aprov = {
                "AGRÍCOLA": "uso agrícola",
                "AGRICOLA": "uso agrícola",
                "PÚBLICO URBANO": "uso público-urbano",
                "PUBLICO URBANO": "uso público-urbano",
                "PÚBLICO-URBANO": "uso público-urbano",
                "INDUSTRIAL": "uso industrial",
                "PECUARIO": "uso pecuario",
                "DOMÉSTICO": "uso doméstico",
                "DOMESTICO": "uso doméstico",
                "ACUACULTURA": "acuacultura",
                "DIFERENTES USOS": "diferentes usos",
                "SERVICIOS": "servicios",
                "AGROINDUSTRIAL": "uso agroindustrial",
                "COMERCIO": "comercio",
                "GENERACIÓN DE ENERGÍA ELÉCTRICA": "generación de energía eléctrica",
                "OTROS": "otros usos",
            }
            f_aprov = []
            for i, r in conteo_usos.iterrows():
                uso_raw = str(r['Tipo de Uso']).strip()
                uso = dic_usos_aprov.get(uso_raw.upper(), uso_raw.lower())
                pct = f" ({r['Porcentaje (%)']:.1f} %)" if r['Cantidad'] > 1 and r['Porcentaje (%)'] >= 0.1 else ""
                frag = f"{int(r['Cantidad']):,}{pct} " + ("se destinan a " if i == 0 else "a ") + uso
                if i == 0: frag = frag.replace("a uso", "al uso")
                f_aprov.append(frag)
            parrafo_aprov_ia = f"De acuerdo con el Registro Público Nacional del Agua (REPNA) con fecha de corte al 30 de septiembre del 2025, se reportan un total de {total_aprov:,} aprovechamientos de agua subterránea, de los cuales {', '.join(f_aprov[:-1]) + f' y {f_aprov[-1]}' if len(f_aprov)>1 else f_aprov[0]}."

    dato_zona_disp = "Sin información"
    df_zonas_global = get_df_zonas()
    if df_zonas_global is not None:
        z_filt = df_zonas_global[df_zonas_global['CLAVE DEL ACUÍFERO'] == clave_acuifero]
        if not z_filt.empty and pd.notna(z_filt.iloc[0].get('ZONA DE DISPONIBILIDAD')):
            dato_zona_disp = str(z_filt.iloc[0].get('ZONA DE DISPONIBILIDAD')).strip()
    
    parrafo_dma_ia = "No hay información de balance disponible."
    resumen_dma = {"tiene_balance": False, "v_r_total": 0.0, "v_dnc_total": 0.0, "v_veas": 0.0, "val_dma": 0.0}
    df_bal_ent_global = get_df_bal_ent()
    df_bal_sal_global = get_df_bal_sal()
    df_veas_global = get_df_veas()
    
    if df_bal_ent_global is not None and df_bal_sal_global is not None:
        bal_ent = df_bal_ent_global[df_bal_ent_global['CLV_ACUI'] == clave_acuifero]
        bal_sal = df_bal_sal_global[df_bal_sal_global['CLV_ACUI'] == clave_acuifero]
        resumen_dma = calcular_resumen_dma(clave_acuifero, bal_ent, bal_sal, df_veas_global)
        if resumen_dma["tiene_balance"]:
            parrafo_dma_ia = f"La Disponibilidad Media Anual (DMA) calculada para este acuífero es de {resumen_dma['val_dma']:,.6f} hm³."

    file_id_objetivo = None
    df_enlaces_docs = get_df_enlaces()
    if df_enlaces_docs is not None:
        enlace_row = df_enlaces_docs[df_enlaces_docs['CLAVE_ACUIFERO'] == clave_acuifero]
        if not enlace_row.empty:
            file_id_objetivo = procesar_link_drive(enlace_row.iloc[0]['ENLACE_DRIVE'])
    st.session_state[f"file_id_{clave_acuifero}"] = file_id_objetivo

    if st.session_state.get("last_purged_clave") != clave_acuifero:
        st.session_state["last_purged_clave"] = clave_acuifero
        for k in list(st.session_state.keys()):
            if k.startswith("doc_listo_") and k != f"doc_listo_{clave_acuifero}": del st.session_state[k]

    st.session_state[f"p_aprov_{clave_acuifero}"] = parrafo_aprov_ia
    st.session_state[f"p_vol_{clave_acuifero}"] = parrafo_vol_ia

    col_tit, col_btn = st.columns([0.50, 0.50], vertical_alignment="center")

    with col_tit:
        st.markdown(f"<h3 style='font-size: 35px; color: #691C32; margin: 0;'>📋 RESUMEN: {clave_acuifero} - {nombre_acuifero}</h3>", unsafe_allow_html=True)
        st.caption(f"Estado: {estado_seleccionado}")

    st.markdown("""<style>div[data-testid="stVerticalBlock"]:has(#alerta-card-doc)[data-stale="true"] { opacity: 1 !important; }</style>""", unsafe_allow_html=True)

    @st.fragment
    def procesador_fluido_estandarizacion():
        from core.estandarizador_acuiferos import ejecutar_estandarizacion_v31
        from core.generador_word import inyectar_todo_en_word
        clave_ac = st.session_state["clave_sig"]
        f_id = st.session_state.get(f"file_id_{clave_ac}")
        p_a = st.session_state.get(f"p_aprov_{clave_ac}", "")
        p_v = st.session_state.get(f"p_vol_{clave_ac}", "")
        doc_key = f"doc_listo_{clave_ac}"

        with st.container(border=True):
            st.markdown('<span id="alerta-card-doc"></span>', unsafe_allow_html=True)
            c_text, c_btn = st.columns([0.65, 0.35], vertical_alignment="center")
        
            with c_text:
                st.markdown("""<div style="display: flex; align-items: center; gap: 10px; margin: 0px;"><div style="font-size: 18px; line-height: 1;">📄</div><div><p style="margin: 0px; font-weight: 600; color: #691C32; font-size: 11px; line-height: 1.2;">Documento de Actualización-BAS</p><p style="margin: 2px 0px 0px 0px; font-size: 9px; color: #666; line-height: 1.2;">Genera un nuevo documento con el formato actualizado a partir de la versión anterior almacenada en la base de datos.</p></div></div>""", unsafe_allow_html=True)
        
            with c_btn:
                if not f_id:
                    st.markdown("""<div style="background-color: #eef6fb; border: 1px solid #b8daff; padding: 4px 8px; border-radius: 4px; display: flex; align-items: center; gap: 6px; margin-top: 5px;"><span style="font-size: 12px; line-height: 1;">ℹ️</span><span style="color: #004085; font-size: 9px; font-weight: normal; line-height: 1.1;">Sin archivo Drive vinculado a este acuífero en la base de datos.</span></div>""", unsafe_allow_html=True)
                    return
        
                espacio_interactivo = st.empty()
                if doc_key in st.session_state:
                    espacio_interactivo.download_button(label="⬇️ Descargar Documento", data=st.session_state[doc_key], file_name=f"{clave_ac}_ESTANDARIZADO_V3.1.docx", mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document", type="primary", width="stretch", key=f"btn_dl_{clave_ac}")
                else:
                    if espacio_interactivo.button("⚙️ Procesar", type="primary", width="stretch", key=f"btn_proc_{clave_ac}"):
                        espacio_interactivo.empty()
                        with espacio_interactivo.container():
                            marcador = st.empty()
                            barra = st.progress(0)
                            exito = False
                            ruta_origen = ruta_salida = None
        
                            try:
                                def alerta_mini(icono, texto, tipo="info"):
                                    colores = {"info": ("#eef6fb", "#b8daff", "#004085"), "success": ("#e6f4ea", "#c3e6cb", "#155724"), "error": ("#f8d7da", "#f5c6cb", "#721c24")}
                                    bg, borde, txt = colores[tipo]
                                    return f'''<div style="background-color: {bg}; border: 1px solid {borde}; padding: 4px 8px; border-radius: 4px; display: flex; align-items: center; gap: 6px; margin-bottom: 5px;"><span style="font-size: 12px; line-height: 1;">{icono}</span><span style="color: {txt}; font-size: 9px; font-weight: normal; line-height: 1.1;">{texto}</span></div>'''

                                marcador.markdown(alerta_mini("⏳", "Descargando archivo base de Google Drive..."), unsafe_allow_html=True)
                                barra.progress(25)
                                respuesta = requests.get(f"https://docs.google.com/document/d/{f_id}/export?format=docx", timeout=30, stream=True)
                                if respuesta.status_code != 200:
                                    raise Exception(f"Drive rechazó la descarga (HTTP {respuesta.status_code}).")
                                chunks_docx = []
                                bytes_docx = 0
                                max_docx_bytes = 50 * 1024 * 1024
                                for ch in respuesta.iter_content(chunk_size=65536):
                                    if ch:
                                        bytes_docx += len(ch)
                                        if bytes_docx > max_docx_bytes:
                                            raise RuntimeError("El documento descargado excede el tamaño máximo permitido (50 MB).")
                                        chunks_docx.append(ch)
                                docx_bytes = b"".join(chunks_docx)
                                if not docx_bytes.startswith(b"PK"):
                                    raise RuntimeError("La respuesta de Drive no corresponde a un archivo .docx válido (posible bloqueo de permisos o redirección HTML).")

                                with tempfile.NamedTemporaryFile(delete=False, suffix=".docx") as tmp_origen:
                                    tmp_origen.write(docx_bytes)
                                    ruta_origen = tmp_origen.name

                                with tempfile.NamedTemporaryFile(delete=False, suffix=".docx") as tmp_salida:
                                    ruta_salida = tmp_salida.name

                                marcador.markdown(alerta_mini("📐", "Estandarizando y consolidando formatos..."), unsafe_allow_html=True)
                                barra.progress(50)
                                ejecutar_estandarizacion_v31(str(DIRECTORIO_RAIZ / "assets" / "PLANTILLA_V3.1.docx"), ruta_origen, ruta_salida)

                                marcador.markdown(alerta_mini("📊", "Inyectando tablas de balance y poligonales..."), unsafe_allow_html=True)
                                barra.progress(75)
                                veas_doc = None
                                df_veas_doc = get_df_veas()
                                if df_veas_doc is not None and not df_veas_doc.empty and "CLAVE" in df_veas_doc.columns:
                                    v_row = df_veas_doc[df_veas_doc["CLAVE"] == clave_ac]
                                    if not v_row.empty and "VEAS_hm3" in v_row.columns:
                                        v_num = pd.to_numeric(v_row.iloc[0]["VEAS_hm3"], errors="coerce")
                                        if pd.notna(v_num):
                                            veas_doc = float(v_num)
                                msgs_word = inyectar_todo_en_word(
                                    ruta_salida,
                                    clave_ac,
                                    df_vertices=get_df_vertices(),
                                    df_flujo_ent=get_df_flujo_ent(),
                                    df_flujo_sal=get_df_flujo_sal(),
                                    p_aprov=p_a,
                                    p_vol=p_v,
                                    veas_val=veas_doc,
                                    df_almacenamiento=get_df_almacenamiento(),
                                    df_etr=get_df_etr(),
                                )
                                errores_word = [m for m in msgs_word if isinstance(m, str) and m.startswith("❌")]
                                if errores_word:
                                    raise RuntimeError("; ".join(errores_word))

                                marcador.markdown(alerta_mini("✅", "¡Documento generado con éxito!", "success"), unsafe_allow_html=True)
                                barra.progress(100)
                                with open(ruta_salida, "rb") as f: st.session_state[doc_key] = f.read()
                                exito = True
                            except Exception as e:
                                logger.exception("Error técnico generando documento Word")
                                marcador.markdown(alerta_mini("❌", f"Error técnico: {_html.escape(str(e))}", "error"), unsafe_allow_html=True)
                            finally:
                                for _ruta_tmp in (ruta_origen, ruta_salida):
                                    if _ruta_tmp:
                                        try: os.unlink(_ruta_tmp)
                                        except OSError: pass
        
                        if exito:
                            espacio_interactivo.empty()
                            espacio_interactivo.download_button(label="⬇️ Descargar", data=st.session_state[doc_key], file_name=f"{clave_ac}_ESTANDARIZADO_V3.1.docx", mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document", type="primary", width="stretch", key=f"btn_dl_post_{clave_ac}")

    with col_btn:
        procesador_fluido_estandarizacion()
    
    st.divider()

    # =======================================================
    # 🗺️ VISOR GEOGRÁFICO INTERACTIVO (SIG)
    # =======================================================
    st.subheader("🗺️ Visores Espaciales")
    
    def calcular_zoom_optimo(bounds):
        """Calcula el zoom inicial perfecto según el tamaño del acuífero para evitar brincos visuales."""
        try:
            minx, miny, maxx, maxy = bounds
            dx, dy = abs(maxx - minx), abs(maxy - miny)
            max_dim = max(dx, dy)
            if max_dim <= 0.08: return 13
            elif max_dim <= 0.18: return 12
            elif max_dim <= 0.38: return 11
            elif max_dim <= 0.75: return 10
            elif max_dim <= 1.50: return 9
            elif max_dim <= 3.00: return 8
            else: return 7
        except Exception:
            return 10
    
    class AutoCentrarMapa(MacroElement):
        def __init__(self, bounds=None, centro=None, zoom=None):
            super().__init__()
            self.bounds = bounds
            self.centro = centro
            self.zoom = zoom
            self._template = Template("""
                {% macro script(this, kwargs) %}
                (function() {
                    var map = {{this._parent.get_name()}};
                    var bounds = {{this.bounds if this.bounds else 'null'}};
                    var centro = {{this.centro if this.centro else 'null'}};
                    var zoom = {{this.zoom if this.zoom else 'null'}};
    
                    if (!map) return;
    
                    var timerAjuste = null;
    
                    function aplicarEncuadreEstable() {
                        var container = map.getContainer();
                        if (!container) return false;
    
                        var w = container.clientWidth || container.offsetWidth;
                        var h = container.clientHeight || container.offsetHeight;
    
                        if (w < 320 || h < 200) {
                            return false;
                        }
    
                        map.invalidateSize({animate: false});
    
                        if (bounds && bounds.length === 2) {
                            map.fitBounds(bounds, {
                                padding: [20, 20],
                                maxZoom: 13,
                                animate: false
                            });
                        } else if (centro && centro.length === 2 && zoom) {
                            map.setView(centro, zoom, {animate: false});
                        }
                        return true;
                    }
    
                    function programarAjuste() {
                        clearTimeout(timerAjuste);
                        timerAjuste = setTimeout(function() {
                            aplicarEncuadreEstable();
                        }, 80);
                    }
    
                    var aplicadoAlInstante = aplicarEncuadreEstable();
                    if (!aplicadoAlInstante) {
                        programarAjuste();
                    }
    
                    if (window.ResizeObserver) {
                        var ro = new ResizeObserver(function(entries) {
                            for (var i = 0; i < entries.length; i++) {
                                var wActual = entries[i].contentRect.width;
                                var hActual = entries[i].contentRect.height;
                                if (wActual >= 320 && hActual >= 200) {
                                    programarAjuste();
                                }
                            }
                        });
                        var el = map.getContainer();
                        if (el) ro.observe(el);
                    }
    
                    window.addEventListener('resize', programarAjuste);
                })();
                {% endmacro %}
            """)

    class LocalizacionDrawES(MacroElement):
        """Localiza todos los textos y tooltips de Leaflet.draw al español."""
        def __init__(self):
            super().__init__()
            self._template = Template("""
                {% macro script(this, kwargs) %}
                (function() {
                    if (typeof L !== 'undefined' && L.drawLocal) {
                        L.drawLocal.draw.toolbar.actions = { title: 'Cancelar dibujo', text: 'Cancelar' };
                        L.drawLocal.draw.toolbar.finish = { title: 'Finalizar dibujo', text: 'Finalizar' };
                        L.drawLocal.draw.toolbar.undo = { title: 'Eliminar último vértice', text: 'Deshacer vértice' };
                        L.drawLocal.draw.toolbar.buttons = {
                            polyline: 'Dibujar línea o ruta',
                            polygon: 'Dibujar polígono',
                            rectangle: 'Dibujar rectángulo',
                            circle: 'Dibujar círculo',
                            marker: 'Colocar marcador',
                            circlemarker: 'Colocar marcador circular'
                        };
                        L.drawLocal.draw.handlers.circle.tooltip = { start: 'Haz clic y arrastra para dibujar un círculo.' };
                        L.drawLocal.draw.handlers.circle.radius = 'Radio';
                        L.drawLocal.draw.handlers.marker.tooltip = { start: 'Haz clic en el mapa para colocar el marcador.' };
                        L.drawLocal.draw.handlers.polygon.tooltip = {
                            start: 'Haz clic para comenzar el polígono.',
                            cont: 'Haz clic para continuar el polígono.',
                            end: 'Haz clic en el primer vértice para cerrar.'
                        };
                        L.drawLocal.draw.handlers.polyline.error = '<strong>Error:</strong> los segmentos no deben cruzarse.';
                        L.drawLocal.draw.handlers.polyline.tooltip = {
                            start: 'Haz clic para comenzar la línea.',
                            cont: 'Haz clic para continuar la línea.',
                            end: 'Haz clic en el último vértice para finalizar.'
                        };
                        L.drawLocal.draw.handlers.rectangle.tooltip = { start: 'Haz clic y arrastra para dibujar un rectángulo.' };
                        L.drawLocal.draw.handlers.simpleshape.tooltip = { end: 'Suelta el botón para finalizar.' };
                        L.drawLocal.edit.toolbar.actions = {
                            save: { title: 'Guardar cambios', text: 'Guardar' },
                            cancel: { title: 'Cancelar edición', text: 'Cancelar' },
                            clearAll: { title: 'Borrar todos los dibujos', text: 'Borrar todo' }
                        };
                        L.drawLocal.edit.toolbar.buttons = {
                            edit: 'Editar dibujos',
                            editDisabled: 'Sin dibujos para editar',
                            remove: 'Eliminar dibujos',
                            removeDisabled: 'Sin dibujos para eliminar'
                        };
                        L.drawLocal.edit.handlers.edit.tooltip = {
                            text: 'Arrastra los nodos o marcadores para editar.',
                            subtext: 'Pulsa Cancelar para deshacer los cambios.'
                        };
                        L.drawLocal.edit.handlers.remove.tooltip = {
                            text: 'Haz clic sobre una figura para eliminarla.'
                        };
                    }
                })();
                {% endmacro %}
            """)

    class ControlHerramientasSIG(MacroElement):
        """Barra flotante de transparencia, escala de grises, dibujos con simbología viva auto-ajustable y capturas HD."""
        def __init__(self, draw_ctrl_name, fg_draw_name, limites_acuifero, meta_cfg):
            super().__init__()
            tpl = r"""
                {% macro script(this, kwargs) %}
                (function() {
                    var map = {{this._parent.get_name()}};
                    var drawCtrl = (typeof __DRAW_NAME__ !== 'undefined') ? __DRAW_NAME__ : null;
                    var fgDraw = (typeof __FG_NAME__ !== 'undefined') ? __FG_NAME__ : null;
                    var aquiferBounds = __AQUIFER_BOUNDS__;
                    var cfg = __CFG_JSON__;
                    if (!map) return;

                    var container = map.getContainer();
                    if (!container) return;

                    // Evita duplicados si el fragmento rehidrata el DOM
                    var prevToolbar = container.querySelector('.sig-pro-toolbar');
                    if (prevToolbar) prevToolbar.remove();
                    var prevLeg = container.querySelector('.legend-infraestructura');
                    if (prevLeg) prevLeg.remove();

                    var currentOpacity = 1.0;
                    var userTouchedOpacity = false;
                    var isGray = false;
                    var userTouchedGray = false;
                    var autoGoogleMode = false;
                    var activeBaseName = 'Neutral (defecto)';
                    var activeBaseLayer = null;
                    var activeDrawColor = '#9f2241';

                    // Estado persistente de simbología viva (se preserva al dibujar/borrar figuras)
                    var hiddenLegendKeys = {};
                    var customLegendLabels = {};
                    var hiddenSectionKeys = {};
                    var customSectionLabels = {};

                    function nombreBasemapDeCapa(lyr, fallbackName) {
                        var url = (lyr && lyr._url) ? String(lyr._url).toLowerCase() : '';
                        if (url.indexOf('world_light_gray_base') !== -1) return 'Neutral (ESRI)';
                        if (url.indexOf('openstreetmap') !== -1) return 'OpenStreetMap';
                        if (url.indexOf('world_street_map') !== -1) return 'Estándar (ESRI)';
                        if (url.indexOf('world_imagery') !== -1) return 'Satélite (ESRI)';
                        if (url.indexOf('world_topo_map') !== -1) return 'Topográfico (ESRI)';
                        if (url.indexOf('world_terrain_base') !== -1) return 'Terreno (ESRI)';
                        if (url.indexOf('world_ocean_base') !== -1) return 'Océanos (ESRI)';
                        if (url.indexOf('world_dark_gray_base') !== -1) return 'Gris Oscuro (ESRI)';
                        if (url.indexOf('mt1.google.com') !== -1 || url.indexOf('lyrs=s') !== -1) return 'Google Satelital';
                        var cand = (lyr && lyr.options && lyr.options.name) ? String(lyr.options.name) : String(fallbackName || '');
                        if (cand && !/^\d+$/.test(cand.trim())) return cand;
                        return 'Mapa base';
                    }

                    function detectarCapaBaseInicial() {
                        map.eachLayer(function(lyr) {
                            if (lyr instanceof L.TileLayer) {
                                activeBaseLayer = lyr;
                                activeBaseName = nombreBasemapDeCapa(lyr, activeBaseName);
                            }
                        });
                    }
                    detectarCapaBaseInicial();

                    function aplicarOpacidadEnTiles(op) {
                        currentOpacity = Math.max(0, Math.min(1, op));
                        map.eachLayer(function(lyr) {
                            if (lyr instanceof L.TileLayer && typeof lyr.setOpacity === 'function') {
                                lyr.setOpacity(currentOpacity);
                            }
                        });
                        var tilePane = map.getPane('tilePane');
                        if (tilePane) {
                            var layersDom = tilePane.querySelectorAll('.leaflet-layer');
                            layersDom.forEach(function(el) {
                                el.style.opacity = String(currentOpacity);
                            });
                        }
                    }

                    function aplicarEscalaGrises(habilitar) {
                        isGray = Boolean(habilitar);
                        var tilePane = map.getPane('tilePane');
                        if (tilePane) {
                            if (isGray) tilePane.classList.add('sig-tiles-gray');
                            else tilePane.classList.remove('sig-tiles-gray');
                        }
                    }

                    map.on('baselayerchange', function(e) {
                        var nombreCapa = nombreBasemapDeCapa(e ? e.layer : null, e ? e.name : '');
                        activeBaseName = nombreCapa;
                        if (e && e.layer) activeBaseLayer = e.layer;

                        var esGoogleGris = nombreCapa.toLowerCase().indexOf('google') !== -1 || nombreCapa.toLowerCase().indexOf('35%') !== -1;
                        if (esGoogleGris) {
                            autoGoogleMode = true;
                            if (!userTouchedOpacity) {
                                currentOpacity = 0.35;
                                slider.value = '35';
                                lblOp.textContent = '35%';
                            }
                            if (!userTouchedGray) {
                                isGray = true;
                                chkGray.checked = true;
                            }
                        } else if (autoGoogleMode) {
                            autoGoogleMode = false;
                            if (!userTouchedOpacity) {
                                currentOpacity = 1.0;
                                slider.value = '100';
                                lblOp.textContent = '100%';
                            }
                            if (!userTouchedGray) {
                                isGray = false;
                                chkGray.checked = false;
                            }
                        }
                        aplicarOpacidadEnTiles(currentOpacity);
                        aplicarEscalaGrises(isGray);
                    });

                    map.on('layeradd', function(e) {
                        if (e && e.layer && (e.layer instanceof L.TileLayer)) {
                            activeBaseLayer = e.layer;
                            activeBaseName = nombreBasemapDeCapa(e.layer, activeBaseName);
                            if (typeof e.layer.setOpacity === 'function') {
                                e.layer.setOpacity(currentOpacity);
                            }
                            var tilePane = map.getPane('tilePane');
                            if (tilePane) {
                                if (isGray) tilePane.classList.add('sig-tiles-gray');
                                else tilePane.classList.remove('sig-tiles-gray');
                            }
                        }
                    });

                    // --- CÁLCULO GEODÉSICO WGS 84 ---
                    function haversineMeters(a, b) {
                        var R = 6371008.8;
                        var rad = Math.PI / 180;
                        var dLat = (b.lat - a.lat) * rad;
                        var dLon = (b.lng - a.lng) * rad;
                        var s1 = Math.sin(dLat / 2);
                        var s2 = Math.sin(dLon / 2);
                        var aa = s1 * s1 + Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * s2 * s2;
                        return 2 * R * Math.atan2(Math.sqrt(Math.min(1, aa)), Math.sqrt(Math.max(0, 1 - aa)));
                    }

                    function ringAreaM2(latLngs) {
                        var R = 6371007.18;
                        var rad = Math.PI / 180;
                        var n = latLngs ? latLngs.length : 0;
                        if (n < 3) return 0;
                        var area = 0;
                        for (var i = 0; i < n; i++) {
                            var p1 = latLngs[i];
                            var p2 = latLngs[(i + 1) % n];
                            area += ((p2.lng - p1.lng) * rad) * (2 + Math.sin(p1.lat * rad) + Math.sin(p2.lat * rad));
                        }
                        return Math.abs(area * R * R / 2.0);
                    }

                    function ringPerimeterM(latLngs, closed) {
                        var total = 0;
                        var n = latLngs ? latLngs.length : 0;
                        if (n < 2) return 0;
                        for (var i = 0; i < n - 1; i++) {
                            total += haversineMeters(latLngs[i], latLngs[i + 1]);
                        }
                        if (closed && n >= 3) {
                            total += haversineMeters(latLngs[n - 1], latLngs[0]);
                        }
                        return total;
                    }

                    function polygonStatsM(ringsOrMulti) {
                        if (!ringsOrMulti || !ringsOrMulti.length) return { areaM2: 0, perimM: 0 };
                        if (ringsOrMulti[0] && typeof ringsOrMulti[0].lat === 'number') {
                            return { areaM2: ringAreaM2(ringsOrMulti), perimM: ringPerimeterM(ringsOrMulti, true) };
                        }
                        if (Array.isArray(ringsOrMulti[0]) && ringsOrMulti[0][0] && typeof ringsOrMulti[0][0].lat === 'number') {
                            var area = ringAreaM2(ringsOrMulti[0]);
                            var perim = ringPerimeterM(ringsOrMulti[0], true);
                            for (var h = 1; h < ringsOrMulti.length; h++) {
                                area -= ringAreaM2(ringsOrMulti[h]);
                                perim += ringPerimeterM(ringsOrMulti[h], true);
                            }
                            return { areaM2: Math.max(0, area), perimM: perim };
                        }
                        var totA = 0, totP = 0;
                        for (var k = 0; k < ringsOrMulti.length; k++) {
                            var sub = polygonStatsM(ringsOrMulti[k]);
                            totA += sub.areaM2;
                            totP += sub.perimM;
                        }
                        return { areaM2: totA, perimM: totP };
                    }

                    function fmtNum(v, dec) {
                        return Number(v).toLocaleString('es-MX', { minimumFractionDigits: dec, maximumFractionDigits: dec });
                    }

                    function fmtLen(m) {
                        if (m >= 1000) return fmtNum(m / 1000, 2) + ' km';
                        return fmtNum(m, 1) + ' m';
                    }

                    function fmtArea(m2) {
                        var ha = m2 / 10000.0;
                        var km2 = m2 / 1000000.0;
                        if (km2 >= 1.0) return fmtNum(km2, 3) + ' km² (' + fmtNum(ha, 1) + ' ha)';
                        return fmtNum(ha, 2) + ' ha (' + fmtNum(m2, 0) + ' m²)';
                    }

                    function calcularMetaFigura(layer, forcedType) {
                        var colorLyr = layer._sigColor || (layer.options && layer.options.color) || activeDrawColor || '#9f2241';
                        var meta = { tipo: 'Figura', legForma: 'polygon', legLabel: 'Figura dibujada', color: colorLyr, etiquetaCort: '', popupHtml: '', resumenLinea: '' };
                        if (layer instanceof L.Circle) {
                            var r = layer.getRadius();
                            var area = Math.PI * r * r;
                            var circum = 2 * Math.PI * r;
                            meta.tipo = 'Círculo';
                            meta.legForma = 'circle';
                            meta.legLabel = 'Área circular';
                            meta.radioM = r;
                            meta.areaHa = area / 10000.0;
                            meta.areaKm2 = area / 1000000.0;
                            meta.perimetroKm = circum / 1000.0;
                            meta.etiquetaCort = 'R: ' + fmtLen(r) + ' · ' + (meta.areaKm2 >= 1 ? fmtNum(meta.areaKm2, 2) + ' km²' : fmtNum(meta.areaHa, 2) + ' ha');
                            meta.resumenLinea = 'Círculo · R=' + fmtLen(r) + ' · A=' + (meta.areaKm2 >= 1 ? fmtNum(meta.areaKm2, 2) + ' km²' : fmtNum(meta.areaHa, 2) + ' ha');
                            meta.popupHtml = '<div style="font-family:Segoe UI,sans-serif;font-size:12px;"><b style="color:#691C32;">Círculo SIG</b><br><b>Radio:</b> ' + fmtLen(r) + '<br><b>Área:</b> ' + fmtArea(area) + '<br><b>Perímetro:</b> ' + fmtLen(circum) + '</div>';
                        } else if (layer instanceof L.Rectangle || forcedType === 'rectangle') {
                            var statsR = polygonStatsM(layer.getLatLngs());
                            meta.tipo = 'Rectángulo';
                            meta.legForma = 'polygon';
                            meta.legLabel = 'Rectángulo dibujado';
                            meta.areaHa = statsR.areaM2 / 10000.0;
                            meta.areaKm2 = statsR.areaM2 / 1000000.0;
                            meta.perimetroKm = statsR.perimM / 1000.0;
                            meta.etiquetaCort = (meta.areaKm2 >= 1 ? fmtNum(meta.areaKm2, 2) + ' km²' : fmtNum(meta.areaHa, 2) + ' ha') + ' · P: ' + fmtLen(statsR.perimM);
                            meta.resumenLinea = 'Rectángulo · A=' + (meta.areaKm2 >= 1 ? fmtNum(meta.areaKm2, 2) + ' km²' : fmtNum(meta.areaHa, 2) + ' ha');
                            meta.popupHtml = '<div style="font-family:Segoe UI,sans-serif;font-size:12px;"><b style="color:#691C32;">Rectángulo SIG</b><br><b>Área:</b> ' + fmtArea(statsR.areaM2) + '<br><b>Perímetro:</b> ' + fmtLen(statsR.perimM) + '</div>';
                        } else if (layer instanceof L.Polygon) {
                            var statsP = polygonStatsM(layer.getLatLngs());
                            meta.tipo = 'Polígono';
                            meta.legForma = 'polygon';
                            meta.legLabel = 'Polígono dibujado';
                            meta.areaHa = statsP.areaM2 / 10000.0;
                            meta.areaKm2 = statsP.areaM2 / 1000000.0;
                            meta.perimetroKm = statsP.perimM / 1000.0;
                            meta.etiquetaCort = (meta.areaKm2 >= 1 ? fmtNum(meta.areaKm2, 2) + ' km²' : fmtNum(meta.areaHa, 2) + ' ha') + ' · P: ' + fmtLen(statsP.perimM);
                            meta.resumenLinea = 'Polígono · A=' + (meta.areaKm2 >= 1 ? fmtNum(meta.areaKm2, 2) + ' km²' : fmtNum(meta.areaHa, 2) + ' ha');
                            meta.popupHtml = '<div style="font-family:Segoe UI,sans-serif;font-size:12px;"><b style="color:#691C32;">Polígono SIG</b><br><b>Área:</b> ' + fmtArea(statsP.areaM2) + '<br><b>Perímetro:</b> ' + fmtLen(statsP.perimM) + '</div>';
                        } else if (layer instanceof L.Polyline) {
                            var pts = layer.getLatLngs();
                            var flat = (Array.isArray(pts[0])) ? pts[0] : pts;
                            var lenM = ringPerimeterM(flat, false);
                            meta.tipo = 'Línea';
                            meta.legForma = 'line';
                            meta.legLabel = 'Línea / Camino';
                            meta.longitudKm = lenM / 1000.0;
                            meta.etiquetaCort = 'L: ' + fmtLen(lenM);
                            meta.resumenLinea = 'Polilínea · L=' + fmtLen(lenM);
                            meta.popupHtml = '<div style="font-family:Segoe UI,sans-serif;font-size:12px;"><b style="color:#691C32;">Polilínea SIG</b><br><b>Longitud:</b> ' + fmtLen(lenM) + '</div>';
                        } else if (layer instanceof L.Marker) {
                            var ll = layer.getLatLng();
                            meta.tipo = 'Marcador';
                            meta.legForma = 'marker';
                            meta.legLabel = 'Punto dibujado';
                            meta.lat = ll.lat;
                            meta.lon = ll.lng;
                            meta.etiquetaCort = ll.lat.toFixed(4) + ', ' + ll.lng.toFixed(4);
                            meta.resumenLinea = 'Marcador · ' + ll.lat.toFixed(4) + ', ' + ll.lng.toFixed(4);
                            meta.popupHtml = '<div style="font-family:Segoe UI,sans-serif;font-size:12px;"><b style="color:#691C32;">Marcador Dibujado</b><br><b>Lat:</b> ' + ll.lat.toFixed(5) + '<br><b>Lon:</b> ' + ll.lng.toFixed(5) + '</div>';
                        }
                        layer._sigMeta = meta;
                        if (typeof layer.unbindTooltip === 'function') layer.unbindTooltip();
                        if (typeof layer.bindTooltip === 'function' && meta.etiquetaCort) {
                            layer.bindTooltip(meta.etiquetaCort, { sticky: true, className: 'sig-draw-tooltip', direction: 'top' });
                        }
                        if (typeof layer.unbindPopup === 'function') layer.unbindPopup();
                        if (typeof layer.bindPopup === 'function' && meta.popupHtml) {
                            layer.bindPopup(meta.popupHtml, { maxWidth: 280 });
                        }
                        return meta;
                    }

                    // --- SIMBOLOGÍA VIVA AUTO-AJUSTABLE (INFRAESTRUCTURA + CAPAS CARGADAS + DIBUJOS) ---
                    var legendDiv = null;
                    function crearSwatchHTML(shape, color, fillOp) {
                        var opVal = (typeof fillOp === 'number') ? fillOp : 0.28;
                        if (shape === 'Tanque') {
                            return '<div style="width:14px;height:16px;background-color:' + color + ';border:0.5px solid #fff;box-shadow:0 1px 3px rgba(0,0,0,0.4);border-radius:2px;flex-shrink:0;"></div>';
                        }
                        if (shape === 'PTAR') {
                            return '<svg width="16" height="16" viewBox="0 0 20 20" style="filter:drop-shadow(0 1px 2px rgba(0,0,0,0.4));flex-shrink:0;"><polygon points="10,2 18,18 2,18" fill="' + color + '" stroke="#ffffff" stroke-width="0.6" stroke-linejoin="round"/></svg>';
                        }
                        if (shape === 'Pozo' || shape === 'point') {
                            return '<div style="width:14px;height:14px;background-color:' + color + ';border-radius:50%;border:0.5px solid #fff;box-shadow:0 1px 3px rgba(0,0,0,0.4);flex-shrink:0;"></div>';
                        }
                        if (shape === 'line') {
                            return '<svg width="20" height="14" viewBox="0 0 20 14" style="flex-shrink:0;"><line x1="1" y1="7" x2="19" y2="7" stroke="' + color + '" stroke-width="3.4" stroke-linecap="round"/></svg>';
                        }
                        if (shape === 'circle') {
                            return '<svg width="16" height="16" viewBox="0 0 20 20" style="flex-shrink:0;"><circle cx="10" cy="10" r="7.5" fill="' + color + '" fill-opacity="' + opVal + '" stroke="' + color + '" stroke-width="2"/></svg>';
                        }
                        if (shape === 'marker') {
                            return '<svg width="16" height="18" viewBox="0 0 20 22" style="flex-shrink:0;"><path d="M10 2C6.1 2 3 5.1 3 9c0 5.2 7 11 7 11s7-5.8 7-11c0-3.9-3.1-7-7-7z" fill="' + color + '" stroke="#fff" stroke-width="1.2"/><circle cx="10" cy="9" r="2.6" fill="#fff"/></svg>';
                        }
                        // polygon / mixed
                        return '<div style="width:16px;height:12px;background-color:' + color + ';opacity:1;position:relative;border:2px solid ' + color + ';border-radius:2px;flex-shrink:0;background:linear-gradient(0deg,rgba(255,255,255,' + (1 - opVal).toFixed(2) + '),rgba(255,255,255,' + (1 - opVal).toFixed(2) + ')),' + color + ';"></div>';
                    }

                    function recolectarSeccionesSimbologia() {
                        var secs = [];
                        var ordenEx = ['Tanque existente', 'Pozo existente', 'PTAR existente'];
                        var ordenReq = ['Tanque requerido', 'Pozo requerido', 'PTAR requerido'];
                        var infraPorTipo = {};
                        (cfg.marcadores || []).forEach(function(pt) {
                            var tc = pt.tipo_canon || 'Pozo existente';
                            if (!infraPorTipo[tc]) infraPorTipo[tc] = { forma: pt.forma, color: pt.color };
                        });

                        var rowsEx = [];
                        ordenEx.forEach(function(t) {
                            if (infraPorTipo[t]) {
                                rowsEx.push({ key: 'infra:' + t, shape: infraPorTipo[t].forma, color: infraPorTipo[t].color, fillOp: 1.0, defLabel: t });
                            }
                        });
                        if (rowsEx.length) secs.push({ key: 'sec:ex', defTitle: 'Infraestructura Existente', rows: rowsEx });

                        var rowsReq = [];
                        ordenReq.forEach(function(t) {
                            if (infraPorTipo[t]) {
                                rowsReq.push({ key: 'infra:' + t, shape: infraPorTipo[t].forma, color: infraPorTipo[t].color, fillOp: 1.0, defLabel: t });
                            }
                        });
                        if (rowsReq.length) secs.push({ key: 'sec:req', defTitle: 'Infraestructura Requerida', rows: rowsReq });

                        var rowsExtra = [];
                        (cfg.capasUsuario || []).forEach(function(cu) {
                            rowsExtra.push({
                                key: 'usr:' + cu.id,
                                shape: cu.tipo_geom === 'line' ? 'line' : (cu.tipo_geom === 'point' ? 'point' : 'polygon'),
                                color: cu.color || '#9f2241',
                                fillOp: (typeof cu.opacidad === 'number') ? cu.opacidad : 0.25,
                                defLabel: cu.nombre || 'Capa cargada'
                            });
                        });

                        var drawVistos = {};
                        if (fgDraw && typeof fgDraw.getLayers === 'function') {
                            fgDraw.getLayers().forEach(function(lyr) {
                                var mta = lyr._sigMeta || calcularMetaFigura(lyr);
                                var col = String(lyr._sigColor || mta.color || '#9f2241').toLowerCase();
                                var dk = 'draw:' + mta.legForma + ':' + col;
                                if (!drawVistos[dk]) {
                                    drawVistos[dk] = true;
                                    rowsExtra.push({
                                        key: dk,
                                        shape: mta.legForma,
                                        color: col,
                                        fillOp: 0.25,
                                        defLabel: mta.legLabel
                                    });
                                }
                            });
                        }
                        if (rowsExtra.length) secs.push({ key: 'sec:draw_usr', defTitle: 'Capas y Dibujos SIG', rows: rowsExtra });
                        return secs;
                    }

                    function rebuildLegend() {
                        if (!legendDiv) return;
                        var secs = recolectarSeccionesSimbologia();
                        var box = legendDiv.querySelector('.sig-legend-card');
                        if (!box) return;

                        var bodyHtml = [];
                        var visibleSecCount = 0;
                        var anyHidden = Object.keys(hiddenLegendKeys).some(function(k) { return hiddenLegendKeys[k]; })
                            || Object.keys(hiddenSectionKeys).some(function(k) { return hiddenSectionKeys[k]; });

                        secs.forEach(function(sec) {
                            var visibleRows = sec.rows.filter(function(r) { return !hiddenLegendKeys[r.key]; });
                            if (!visibleRows.length) return;
                            var secHtml = [];
                            if (!hiddenSectionKeys[sec.key]) {
                                var secTxt = (customSectionLabels[sec.key] !== undefined) ? customSectionLabels[sec.key] : sec.defTitle;
                                if (secTxt.trim() !== '') {
                                    secHtml.push(
                                        '<div class="sig-leg-sec" data-leg-sec-key="' + sec.key + '" style="margin-top:' + (visibleSecCount > 0 ? '8px' : '0') + ';">' +
                                            '<span contenteditable="true" spellcheck="false" title="Haz clic para editar o vacía para ocultar" class="txt-leyenda-editable sig-leg-sec-txt">' + xmlEsc(secTxt) + '</span>' +
                                            '<button type="button" class="sig-leg-del" data-del-sec="' + sec.key + '" title="Ocultar título">×</button>' +
                                        '</div>'
                                    );
                                }
                            } else if (visibleSecCount > 0) {
                                secHtml.push('<div style="height:4px;"></div>');
                            }
                            visibleRows.forEach(function(r) {
                                var rTxt = (customLegendLabels[r.key] !== undefined) ? customLegendLabels[r.key] : r.defLabel;
                                if (rTxt.trim() === '') return;
                                secHtml.push(
                                    '<div class="sig-leg-row" data-leg-key="' + xmlEsc(r.key) + '" data-leg-shape="' + xmlEsc(r.shape) + '" data-leg-color="' + xmlEsc(r.color) + '" data-leg-fillop="' + xmlEsc(r.fillOp) + '">' +
                                        crearSwatchHTML(r.shape, r.color, r.fillOp) +
                                        '<span contenteditable="true" spellcheck="false" title="Haz clic para editar o vacía para ocultar" class="txt-leyenda-editable sig-leg-row-txt">' + xmlEsc(rTxt) + '</span>' +
                                        '<button type="button" class="sig-leg-del" data-del-row="' + xmlEsc(r.key) + '" title="Quitar de simbología">×</button>' +
                                    '</div>'
                                );
                            });
                            if (secHtml.length) {
                                bodyHtml.push(secHtml.join(''));
                                visibleSecCount++;
                            }
                        });

                        if (!visibleSecCount) {
                            if (anyHidden) {
                                legendDiv.style.display = 'block';
                                box.innerHTML = '<div style="display:flex;align-items:center;gap:6px;font-size:11px;color:#64748b;"><span>Simbología oculta</span><button type="button" class="sig-leg-restore-inline">↺ Mostrar</button></div>';
                            } else {
                                legendDiv.style.display = 'none';
                                box.innerHTML = '';
                            }
                        } else {
                            legendDiv.style.display = 'block';
                            var restoreBtn = anyHidden ? '<button type="button" class="sig-leg-restore" title="Restaurar elementos ocultos">↺</button>' : '';
                            box.innerHTML = restoreBtn + bodyHtml.join('');
                        }

                        // Conectar eventos sin rebotes
                        box.querySelectorAll('.sig-leg-del').forEach(function(btn) {
                            btn.addEventListener('click', function(ev) {
                                ev.stopPropagation();
                                var rk = btn.getAttribute('data-del-row');
                                var sk = btn.getAttribute('data-del-sec');
                                if (rk) hiddenLegendKeys[rk] = true;
                                if (sk) hiddenSectionKeys[sk] = true;
                                rebuildLegend();
                            });
                        });
                        box.querySelectorAll('.sig-leg-restore, .sig-leg-restore-inline').forEach(function(btnR) {
                            btnR.addEventListener('click', function(ev) {
                                ev.stopPropagation();
                                hiddenLegendKeys = {};
                                hiddenSectionKeys = {};
                                rebuildLegend();
                            });
                        });
                        box.querySelectorAll('.sig-leg-row-txt').forEach(function(sp) {
                            var rowEl = sp.closest('.sig-leg-row');
                            var rk = rowEl ? rowEl.getAttribute('data-leg-key') : null;
                            sp.addEventListener('input', function() {
                                if (rk) customLegendLabels[rk] = sp.textContent;
                            });
                            sp.addEventListener('blur', function() {
                                if (rk && sp.textContent.trim() === '') {
                                    hiddenLegendKeys[rk] = true;
                                    delete customLegendLabels[rk];
                                    rebuildLegend();
                                }
                            });
                        });
                        box.querySelectorAll('.sig-leg-sec-txt').forEach(function(sp) {
                            var secEl = sp.closest('.sig-leg-sec');
                            var sk = secEl ? secEl.getAttribute('data-leg-sec-key') : null;
                            sp.addEventListener('input', function() {
                                if (sk) customSectionLabels[sk] = sp.textContent;
                            });
                            sp.addEventListener('blur', function() {
                                if (sk && sp.textContent.trim() === '') {
                                    hiddenSectionKeys[sk] = true;
                                    delete customSectionLabels[sk];
                                    rebuildLegend();
                                }
                            });
                        });
                    }

                    function leerSimbologiaVivaDelDOM() {
                        var entries = [];
                        if (!legendDiv || legendDiv.style.display === 'none') return entries;
                        var box = legendDiv.querySelector('.sig-legend-card');
                        if (!box) return entries;
                        Array.prototype.slice.call(box.children).forEach(function(el) {
                            if (el.classList && el.classList.contains('sig-leg-sec')) {
                                var stx = el.querySelector('.sig-leg-sec-txt');
                                var txt = stx ? stx.textContent.trim() : '';
                                if (txt) entries.push({ kind: 'section', label: txt });
                            } else if (el.classList && el.classList.contains('sig-leg-row')) {
                                var rtx = el.querySelector('.sig-leg-row-txt');
                                var rlbl = rtx ? rtx.textContent.trim() : '';
                                if (rlbl) {
                                    entries.push({
                                        kind: 'row',
                                        shape: el.getAttribute('data-leg-shape') || 'Pozo',
                                        color: el.getAttribute('data-leg-color') || '#008a3b',
                                        fillOp: parseFloat(el.getAttribute('data-leg-fillop') || '0.28'),
                                        label: rlbl
                                    });
                                }
                            }
                        });
                        return entries;
                    }

                    var legendCtrl = L.control({ position: 'bottomright' });
                    legendCtrl.onAdd = function() {
                        var div = L.DomUtil.create('div', 'info legend-infraestructura');
                        L.DomEvent.disableClickPropagation(div);
                        L.DomEvent.disableScrollPropagation(div);
                        div.addEventListener('keydown', function(e) { e.stopPropagation(); });
                        div.addEventListener('keyup', function(e) { e.stopPropagation(); });
                        div.addEventListener('keypress', function(e) { e.stopPropagation(); });
                        div.innerHTML = '<div class="sig-legend-card"></div>';
                        legendDiv = div;
                        rebuildLegend();
                        return div;
                    };
                    legendCtrl.addTo(map);

                    function contarDibujos() {
                        if (!fgDraw || typeof fgDraw.getLayers !== 'function') return 0;
                        return fgDraw.getLayers().length;
                    }

                    function actualizarContadorDibujos() {
                        var n = contarDibujos();
                        btnExportDraw.textContent = '📐 Dibujos (' + n + ')';
                        btnExportDraw.classList.toggle('has-items', n > 0);
                    }

                    function setDrawColor(hexCol) {
                        activeDrawColor = String(hexCol || '#9f2241').toLowerCase();
                        if (drawCtrl && typeof drawCtrl.setDrawingOptions === 'function') {
                            drawCtrl.setDrawingOptions({
                                polyline: { shapeOptions: { color: activeDrawColor, weight: 3, opacity: 0.95 } },
                                polygon: { allowIntersection: false, showArea: false, shapeOptions: { color: activeDrawColor, fillColor: activeDrawColor, weight: 2.5, fillOpacity: 0.25 } },
                                rectangle: { shapeOptions: { color: activeDrawColor, fillColor: activeDrawColor, weight: 2.5, fillOpacity: 0.25 } },
                                circle: { shapeOptions: { color: activeDrawColor, fillColor: activeDrawColor, weight: 2.5, fillOpacity: 0.25 } }
                            });
                        }
                    }

                    map.on('draw:created', function(e) {
                        if (e && e.layer) {
                            e.layer._sigColor = activeDrawColor;
                            if (typeof e.layer.setStyle === 'function' && !(e.layer instanceof L.Marker)) {
                                e.layer.setStyle({ color: activeDrawColor, fillColor: activeDrawColor });
                            }
                            calcularMetaFigura(e.layer, e.layerType);
                        }
                        setTimeout(function() { actualizarContadorDibujos(); rebuildLegend(); }, 25);
                    });
                    map.on('draw:edited', function(e) {
                        if (e && e.layers && typeof e.layers.eachLayer === 'function') {
                            e.layers.eachLayer(function(lyr) { calcularMetaFigura(lyr); });
                        }
                        setTimeout(function() { actualizarContadorDibujos(); rebuildLegend(); }, 25);
                    });
                    map.on('draw:deleted', function() {
                        setTimeout(function() { actualizarContadorDibujos(); rebuildLegend(); }, 25);
                    });

                    // --- CONSTRUIR BARRA FLOTANTE ---
                    var bar = document.createElement('div');
                    bar.className = 'sig-pro-toolbar';
                    L.DomEvent.disableClickPropagation(bar);
                    L.DomEvent.disableScrollPropagation(bar);

                    bar.innerHTML = [
                        '<div class="sig-tb-group" title="Transparencia del mapa base">',
                            '<span class="sig-tb-lbl">Opacidad:</span>',
                            '<input id="sig-basemap-opacity" type="range" min="0" max="100" step="5" value="100" />',
                            '<span id="sig-basemap-opacity-val" class="sig-tb-val">100%</span>',
                        '</div>',
                        '<label class="sig-tb-chk" title="Aplicar filtro en escala de grises al mapa base">',
                            '<input id="sig-basemap-gray" type="checkbox" /> Gris',
                        '</label>',
                        '<button type="button" id="sig-btn-center" class="sig-tb-btn" title="Centrar en el polígono del acuífero">🎯 Centrar</button>',
                        '<div class="sig-tb-dropwrap">',
                            '<button type="button" id="sig-btn-export-draw" class="sig-tb-btn" title="Herramientas, color e importación/exportación de dibujos">📐 Dibujos (0)</button>',
                            '<div id="sig-draw-menu" class="sig-tb-menu" style="display:none;">',
                                '<label class="sig-tb-color-row"><span>Color trazo:</span><input type="color" id="sig-draw-color" value="#9f2241" /></label>',
                                '<button type="button" id="sig-import-draw">📂 Importar GeoJSON/KML</button>',
                                '<button type="button" id="sig-dl-geojson">⬇️ Exportar GeoJSON</button>',
                                '<button type="button" id="sig-dl-kml">🌍 Exportar KML</button>',
                                '<button type="button" id="sig-clear-draw" class="danger">🗑️ Borrar dibujos</button>',
                            '</div>',
                        '</div>',
                        '<div class="sig-tb-dropwrap">',
                            '<button type="button" id="sig-btn-cap-menu" class="sig-tb-btn primary" title="Opciones de captura PNG en alta definición">📸 Captura ▾</button>',
                            '<div id="sig-cap-menu" class="sig-tb-menu" style="display:none;min-width:255px;">',
                                '<label class="sig-tb-select-row"><span>Formato:</span>' +
                                    '<select id="sig-cap-ratio">' +
                                        '<option value="16:9" selected>16:9 Panorámico (2560×1440)</option>' +
                                        '<option value="viewport">Pantalla exacta (2×)</option>' +
                                        '<option value="4:3">4:3 Informe (2400×1800)</option>' +
                                    '</select>' +
                                '</label>',
                                '<button type="button" id="sig-cap-clean-leg">🖼️ Mapa limpio HD (con simbología)</button>',
                                '<button type="button" id="sig-cap-clean-raw">🧼 Solo mapa HD (sin simbología)</button>',
                                '<button type="button" id="sig-cap-plate">📄 Lámina CONAGUA (2400×1500)</button>',
                            '</div>',
                        '</div>',
                        '<input type="file" id="sig-file-draw-input" accept=".geojson,.json,.kml,.gpx" style="display:none;" />'
                    ].join('');

                    container.appendChild(bar);

                    var slider = bar.querySelector('#sig-basemap-opacity');
                    var lblOp = bar.querySelector('#sig-basemap-opacity-val');
                    var chkGray = bar.querySelector('#sig-basemap-gray');
                    var btnCenter = bar.querySelector('#sig-btn-center');
                    var btnExportDraw = bar.querySelector('#sig-btn-export-draw');
                    var drawMenu = bar.querySelector('#sig-draw-menu');
                    var inpDrawColor = bar.querySelector('#sig-draw-color');
                    var btnImportDraw = bar.querySelector('#sig-import-draw');
                    var fileDrawInput = bar.querySelector('#sig-file-draw-input');
                    var btnDlGeoJson = bar.querySelector('#sig-dl-geojson');
                    var btnDlKml = bar.querySelector('#sig-dl-kml');
                    var btnClearDraw = bar.querySelector('#sig-clear-draw');
                    var btnCapMenu = bar.querySelector('#sig-btn-cap-menu');
                    var capMenu = bar.querySelector('#sig-cap-menu');
                    var selCapRatio = bar.querySelector('#sig-cap-ratio');
                    if (selCapRatio) {
                        selCapRatio.addEventListener('click', function(ev) { ev.stopPropagation(); });
                        selCapRatio.addEventListener('change', function(ev) { ev.stopPropagation(); });
                    }
                    var btnCapCleanLeg = bar.querySelector('#sig-cap-clean-leg');
                    var btnCapCleanRaw = bar.querySelector('#sig-cap-clean-raw');
                    var btnCapPlate = bar.querySelector('#sig-cap-plate');

                    slider.addEventListener('input', function() {
                        userTouchedOpacity = true;
                        var val = Number(slider.value);
                        lblOp.textContent = val + '%';
                        aplicarOpacidadEnTiles(val / 100.0);
                    });

                    chkGray.addEventListener('change', function() {
                        userTouchedGray = true;
                        aplicarEscalaGrises(chkGray.checked);
                    });

                    btnCenter.addEventListener('click', function() {
                        if (aquiferBounds && aquiferBounds.length === 2) {
                            map.fitBounds(aquiferBounds, { padding: [20, 20], maxZoom: 13, animate: true });
                        }
                    });

                    btnExportDraw.addEventListener('click', function(ev) {
                        ev.stopPropagation();
                        capMenu.style.display = 'none';
                        drawMenu.style.display = (drawMenu.style.display === 'none') ? 'flex' : 'none';
                    });

                    btnCapMenu.addEventListener('click', function(ev) {
                        ev.stopPropagation();
                        drawMenu.style.display = 'none';
                        capMenu.style.display = (capMenu.style.display === 'none') ? 'flex' : 'none';
                    });

                    document.addEventListener('click', function(ev) {
                        if (!bar.contains(ev.target)) {
                            drawMenu.style.display = 'none';
                            capMenu.style.display = 'none';
                        }
                    });

                    inpDrawColor.addEventListener('input', function() {
                        setDrawColor(inpDrawColor.value);
                    });
                    inpDrawColor.addEventListener('change', function() {
                        setDrawColor(inpDrawColor.value);
                    });

                    // --- IMPORTADOR CLIENTE GEOJSON / KML / GPX PARA DIBUJAR/EDITAR ---
                    function agregarGeoJsonAlGrupoDraw(fc, colorHex) {
                        if (!fgDraw) return 0;
                        var agregados = 0;
                        L.geoJSON(fc, {
                            style: function() {
                                return { color: colorHex, fillColor: colorHex, weight: 3, opacity: 0.95, fillOpacity: 0.25 };
                            },
                            pointToLayer: function(feature, latlng) {
                                return L.marker(latlng);
                            },
                            onEachFeature: function(feature, lyr) {
                                lyr._sigColor = colorHex;
                                fgDraw.addLayer(lyr);
                                calcularMetaFigura(lyr);
                                agregados++;
                            }
                        });
                        return agregados;
                    }

                    function parseCoordListKml(txt) {
                        var coords = [];
                        String(txt || '').trim().split(/\s+/).forEach(function(tok) {
                            var p = tok.split(',');
                            if (p.length >= 2) {
                                var lon = parseFloat(p[0]), lat = parseFloat(p[1]);
                                if (isFinite(lon) && isFinite(lat)) coords.push([lon, lat]);
                            }
                        });
                        return coords;
                    }

                    function xmlKmlOGpxAGeoJson(xmlTxt, ext) {
                        var parser = new DOMParser();
                        var doc = parser.parseFromString(xmlTxt, 'text/xml');
                        var feats = [];
                        if (ext === 'gpx') {
                            ['trk', 'rte'].forEach(function(tag) {
                                var els = doc.getElementsByTagName(tag);
                                for (var i = 0; i < els.length; i++) {
                                    var pts = els[i].getElementsByTagName(tag === 'trk' ? 'trkpt' : 'rtept');
                                    var line = [];
                                    for (var j = 0; j < pts.length; j++) {
                                        var la = parseFloat(pts[j].getAttribute('lat'));
                                        var lo = parseFloat(pts[j].getAttribute('lon'));
                                        if (isFinite(la) && isFinite(lo)) line.push([lo, la]);
                                    }
                                    if (line.length >= 2) feats.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: line } });
                                }
                            });
                            var wpts = doc.getElementsByTagName('wpt');
                            for (var w = 0; w < wpts.length; w++) {
                                var laW = parseFloat(wpts[w].getAttribute('lat')), loW = parseFloat(wpts[w].getAttribute('lon'));
                                if (isFinite(laW) && isFinite(loW)) feats.push({ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: [loW, laW] } });
                            }
                        } else {
                            var pms = doc.getElementsByTagName('Placemark');
                            var scopes = pms.length ? Array.prototype.slice.call(pms) : [doc];
                            scopes.forEach(function(sc) {
                                Array.prototype.slice.call(sc.getElementsByTagName('Polygon')).forEach(function(pg) {
                                    var outEl = pg.getElementsByTagName('outerBoundaryIs')[0];
                                    var cEl = (outEl || pg).getElementsByTagName('coordinates')[0];
                                    var ring = cEl ? parseCoordListKml(cEl.textContent) : [];
                                    if (ring.length >= 3) feats.push({ type: 'Feature', properties: {}, geometry: { type: 'Polygon', coordinates: [ring] } });
                                });
                                Array.prototype.slice.call(sc.getElementsByTagName('LineString')).forEach(function(ls) {
                                    var cEl = ls.getElementsByTagName('coordinates')[0];
                                    var pts = cEl ? parseCoordListKml(cEl.textContent) : [];
                                    if (pts.length >= 2) feats.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: pts } });
                                });
                                Array.prototype.slice.call(sc.getElementsByTagName('Point')).forEach(function(pt) {
                                    var cEl = pt.getElementsByTagName('coordinates')[0];
                                    var pts = cEl ? parseCoordListKml(cEl.textContent) : [];
                                    if (pts.length >= 1) feats.push({ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: pts[0] } });
                                });
                            });
                        }
                        return { type: 'FeatureCollection', features: feats };
                    }

                    btnImportDraw.addEventListener('click', function() {
                        drawMenu.style.display = 'none';
                        fileDrawInput.value = '';
                        fileDrawInput.click();
                    });

                    fileDrawInput.addEventListener('change', function() {
                        var file = fileDrawInput.files && fileDrawInput.files[0];
                        if (!file) return;
                        var reader = new FileReader();
                        reader.onload = function(ev) {
                            try {
                                var raw = String(ev.target.result || '');
                                var ext = (file.name.split('.').pop() || '').toLowerCase();
                                var gj = (ext === 'kml' || ext === 'gpx') ? xmlKmlOGpxAGeoJson(raw, ext) : JSON.parse(raw);
                                var nAdd = agregarGeoJsonAlGrupoDraw(gj, activeDrawColor);
                                if (nAdd > 0) {
                                    actualizarContadorDibujos();
                                    rebuildLegend();
                                    if (typeof fgDraw.getBounds === 'function' && fgDraw.getBounds().isValid()) {
                                        map.fitBounds(fgDraw.getBounds(), { padding: [30, 30], maxZoom: 14, animate: true });
                                    }
                                } else {
                                    alert('No se encontraron geometrías válidas en el archivo seleccionado.');
                                }
                            } catch (errImp) {
                                alert('No se pudo leer el archivo: ' + errImp.message);
                            }
                        };
                        reader.readAsText(file, 'utf-8');
                    });

                    function descargarArchivoTexto(nombre, contenido, mime) {
                        var blob = new Blob([contenido], { type: mime });
                        var url = URL.createObjectURL(blob);
                        var a = document.createElement('a');
                        a.href = url;
                        a.download = nombre;
                        document.body.appendChild(a);
                        a.click();
                        a.remove();
                        setTimeout(function() { URL.revokeObjectURL(url); }, 1500);
                    }

                    function circleToPolygonRing(center, radiusM, steps) {
                        var coords = [];
                        var R = 6371008.8;
                        var lat1 = center.lat * Math.PI / 180;
                        var lon1 = center.lng * Math.PI / 180;
                        var angDist = radiusM / R;
                        for (var i = 0; i <= steps; i++) {
                            var brng = (2 * Math.PI * i) / steps;
                            var lat2 = Math.asin(Math.sin(lat1) * Math.cos(angDist) + Math.cos(lat1) * Math.sin(angDist) * Math.cos(brng));
                            var lon2 = lon1 + Math.atan2(Math.sin(brng) * Math.sin(angDist) * Math.cos(lat1), Math.cos(angDist) - Math.sin(lat1) * Math.sin(lat2));
                            coords.push([lon2 * 180 / Math.PI, lat2 * 180 / Math.PI]);
                        }
                        return coords;
                    }

                    function recolectarFeaturesDraw(convertirCirculosAPoligono) {
                        var features = [];
                        if (!fgDraw || typeof fgDraw.getLayers !== 'function') return features;
                        fgDraw.getLayers().forEach(function(lyr, idx) {
                            var meta = lyr._sigMeta || calcularMetaFigura(lyr);
                            var gj = lyr.toGeoJSON();
                            if (lyr instanceof L.Circle && convertirCirculosAPoligono) {
                                gj = {
                                    type: 'Feature',
                                    properties: {},
                                    geometry: {
                                        type: 'Polygon',
                                        coordinates: [circleToPolygonRing(lyr.getLatLng(), lyr.getRadius(), 64)]
                                    }
                                };
                            }
                            gj.properties = Object.assign({}, gj.properties || {}, {
                                id: idx + 1,
                                tipo: meta.tipo,
                                color: lyr._sigColor || meta.color || activeDrawColor,
                                area_ha: meta.areaHa !== undefined ? Number(meta.areaHa.toFixed(4)) : null,
                                area_km2: meta.areaKm2 !== undefined ? Number(meta.areaKm2.toFixed(6)) : null,
                                perimetro_km: meta.perimetroKm !== undefined ? Number(meta.perimetroKm.toFixed(4)) : null,
                                longitud_km: meta.longitudKm !== undefined ? Number(meta.longitudKm.toFixed(4)) : null,
                                radio_m: meta.radioM !== undefined ? Number(meta.radioM.toFixed(2)) : null
                            });
                            features.push(gj);
                        });
                        return features;
                    }

                    btnDlGeoJson.addEventListener('click', function() {
                        drawMenu.style.display = 'none';
                        var feats = recolectarFeaturesDraw(false);
                        if (!feats.length) {
                            alert('Dibuja al menos una figura en el mapa antes de exportar.');
                            return;
                        }
                        var fc = {
                            type: 'FeatureCollection',
                            acuifero: cfg.clave + ' - ' + cfg.nombre,
                            features: feats
                        };
                        descargarArchivoTexto('Dibujos_SIG_' + cfg.clave + '.geojson', JSON.stringify(fc, null, 2), 'application/geo+json;charset=utf-8');
                    });

                    function xmlEsc(s) {
                        return String(s || '')
                            .replace(/&/g, '&amp;')
                            .replace(/</g, '&lt;')
                            .replace(/>/g, '&gt;')
                            .replace(/"/g, '&quot;')
                            .replace(/'/g, '&#39;');
                    }

                    function hexToKml(hexStr, opHex) {
                        var h = String(hexStr || '#9f2241').replace('#', '');
                        if (h.length !== 6) return (opHex || 'ff') + '41229f';
                        return (opHex || 'ff') + h.slice(4, 6) + h.slice(2, 4) + h.slice(0, 2);
                    }

                    function kmlGeomDeFeature(geom) {
                        if (!geom) return '';
                        if (geom.type === 'Point') {
                            return '<Point><coordinates>' + geom.coordinates[0] + ',' + geom.coordinates[1] + ',0</coordinates></Point>';
                        }
                        if (geom.type === 'LineString') {
                            var pts = geom.coordinates.map(function(c) { return c[0] + ',' + c[1] + ',0'; }).join(' ');
                            return '<LineString><tessellate>1</tessellate><coordinates>' + pts + '</coordinates></LineString>';
                        }
                        if (geom.type === 'Polygon') {
                            var ext = geom.coordinates[0].map(function(c) { return c[0] + ',' + c[1] + ',0'; }).join(' ');
                            return '<Polygon><tessellate>1</tessellate><outerBoundaryIs><LinearRing><coordinates>' + ext + '</coordinates></LinearRing></outerBoundaryIs></Polygon>';
                        }
                        return '';
                    }

                    btnDlKml.addEventListener('click', function() {
                        drawMenu.style.display = 'none';
                        var feats = recolectarFeaturesDraw(true);
                        if (!feats.length) {
                            alert('Dibuja al menos una figura en el mapa antes de exportar.');
                            return;
                        }
                        var kmlParts = [
                            '<?xml version="1.0" encoding="UTF-8"?>',
                            '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
                            '<name>Dibujos SIG ' + xmlEsc(cfg.clave + ' - ' + cfg.nombre) + '</name>'
                        ];
                        feats.forEach(function(ft, i) {
                            var p = ft.properties || {};
                            var colHex = p.color || '#9f2241';
                            var stInline = '<Style><LineStyle><color>' + hexToKml(colHex, 'ff') + '</color><width>3</width></LineStyle><PolyStyle><color>' + hexToKml(colHex, '44') + '</color></PolyStyle></Style>';
                            var desc = 'Tipo: ' + (p.tipo || 'Figura');
                            if (p.area_ha !== null && p.area_ha !== undefined) desc += ' | Área: ' + p.area_ha + ' ha (' + p.area_km2 + ' km²)';
                            if (p.longitud_km !== null && p.longitud_km !== undefined) desc += ' | Longitud: ' + p.longitud_km + ' km';
                            if (p.radio_m !== null && p.radio_m !== undefined) desc += ' | Radio: ' + p.radio_m + ' m';
                            kmlParts.push('<Placemark><name>' + xmlEsc((p.tipo || 'Figura') + ' #' + (i + 1)) + '</name>' + stInline + '<description>' + xmlEsc(desc) + '</description>' + kmlGeomDeFeature(ft.geometry) + '</Placemark>');
                        });
                        kmlParts.push('</Document></kml>');
                        descargarArchivoTexto('Dibujos_SIG_' + cfg.clave + '.kml', kmlParts.join('\n'), 'application/vnd.google-earth.kml+xml;charset=utf-8');
                    });

                    btnClearDraw.addEventListener('click', function() {
                        drawMenu.style.display = 'none';
                        if (fgDraw && typeof fgDraw.clearLayers === 'function') {
                            fgDraw.clearLayers();
                            actualizarContadorDibujos();
                            rebuildLegend();
                        }
                    });

                    // --- FUNCIONES AUXILIARES DE DIBUJO VECTORIAL PARA CAPTURAS ---
                    function wrapTextLines(ctx, text, maxWidth) {
                        var words = String(text || '').split(/\s+/);
                        var lines = [];
                        var line = '';
                        for (var i = 0; i < words.length; i++) {
                            var test = line ? (line + ' ' + words[i]) : words[i];
                            if (ctx.measureText(test).width > maxWidth && line) {
                                lines.push(line);
                                line = words[i];
                            } else {
                                line = test;
                            }
                        }
                        if (line) lines.push(line);
                        return lines;
                    }

                    function roundRectPath(ctx, x, y, w, h, r) {
                        ctx.beginPath();
                        ctx.moveTo(x + r, y);
                        ctx.lineTo(x + w - r, y);
                        ctx.quadraticCurveTo(x + w, y, x + w, y + r);
                        ctx.lineTo(x + w, y + h - r);
                        ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
                        ctx.lineTo(x + r, y + h);
                        ctx.quadraticCurveTo(x, y + h, x, y + h - r);
                        ctx.lineTo(x, y + r);
                        ctx.quadraticCurveTo(x, y, x + r, y);
                        ctx.closePath();
                    }

                    function hexToRgba(hex, alpha) {
                        var h = String(hex || '#9f2241').replace('#', '');
                        if (h.length !== 6) return 'rgba(159, 34, 65, ' + alpha + ')';
                        var r = parseInt(h.slice(0, 2), 16), g = parseInt(h.slice(2, 4), 16), b = parseInt(h.slice(4, 6), 16);
                        return 'rgba(' + r + ',' + g + ',' + b + ',' + alpha + ')';
                    }

                    function drawLegendSwatchCanvas(ctx, shape, colorHex, fillOp, cx, cy, scale) {
                        ctx.save();
                        var sc = scale || 1.0;
                        if (shape === 'Tanque') {
                            var rw = 14 * sc, rh = 16 * sc;
                            ctx.fillStyle = colorHex;
                            ctx.strokeStyle = '#FFFFFF';
                            ctx.lineWidth = 1.2 * sc;
                            roundRectPath(ctx, cx - rw / 2, cy - rh / 2, rw, rh, 2.5 * sc);
                            ctx.fill();
                            ctx.stroke();
                        } else if (shape === 'PTAR') {
                            var rt = 8.5 * sc;
                            ctx.fillStyle = colorHex;
                            ctx.strokeStyle = '#FFFFFF';
                            ctx.lineWidth = 1.2 * sc;
                            ctx.beginPath();
                            ctx.moveTo(cx, cy - rt);
                            ctx.lineTo(cx + rt * 0.92, cy + rt * 0.8);
                            ctx.lineTo(cx - rt * 0.92, cy + rt * 0.8);
                            ctx.closePath();
                            ctx.fill();
                            ctx.stroke();
                        } else if (shape === 'Pozo' || shape === 'point') {
                            ctx.fillStyle = colorHex;
                            ctx.strokeStyle = '#FFFFFF';
                            ctx.lineWidth = 1.2 * sc;
                            ctx.beginPath();
                            ctx.arc(cx, cy, 7 * sc, 0, Math.PI * 2);
                            ctx.fill();
                            ctx.stroke();
                        } else if (shape === 'line') {
                            ctx.strokeStyle = colorHex;
                            ctx.lineWidth = 3.4 * sc;
                            ctx.lineCap = 'round';
                            ctx.beginPath();
                            ctx.moveTo(cx - 9 * sc, cy);
                            ctx.lineTo(cx + 9 * sc, cy);
                            ctx.stroke();
                        } else if (shape === 'circle') {
                            ctx.fillStyle = hexToRgba(colorHex, fillOp || 0.25);
                            ctx.strokeStyle = colorHex;
                            ctx.lineWidth = 2 * sc;
                            ctx.beginPath();
                            ctx.arc(cx, cy, 7 * sc, 0, Math.PI * 2);
                            ctx.fill();
                            ctx.stroke();
                        } else if (shape === 'marker') {
                            ctx.fillStyle = colorHex;
                            ctx.strokeStyle = '#FFFFFF';
                            ctx.lineWidth = 1.2 * sc;
                            ctx.beginPath();
                            ctx.arc(cx, cy - 2 * sc, 5 * sc, 0, Math.PI * 2);
                            ctx.fill();
                            ctx.stroke();
                            ctx.beginPath();
                            ctx.moveTo(cx - 3.5 * sc, cy + 1.5 * sc);
                            ctx.lineTo(cx + 3.5 * sc, cy + 1.5 * sc);
                            ctx.lineTo(cx, cy + 7.5 * sc);
                            ctx.closePath();
                            ctx.fill();
                        } else {
                            var pw = 16 * sc, ph = 11 * sc;
                            ctx.fillStyle = hexToRgba(colorHex, fillOp || 0.25);
                            ctx.strokeStyle = colorHex;
                            ctx.lineWidth = 2 * sc;
                            ctx.fillRect(cx - pw / 2, cy - ph / 2, pw, ph);
                            ctx.strokeRect(cx - pw / 2, cy - ph / 2, pw, ph);
                        }
                        ctx.restore();
                    }

                    function drawInfraSymbol(ctx, shape, colorHex, cx, cy, size) {
                        ctx.save();
                        ctx.fillStyle = colorHex;
                        ctx.strokeStyle = '#FFFFFF';
                        ctx.lineWidth = 2.2;
                        ctx.shadowColor = 'rgba(15, 23, 42, 0.35)';
                        ctx.shadowBlur = 4;
                        ctx.shadowOffsetY = 1.5;
                        if (shape === 'Tanque') {
                            var rw = size * 1.15, rh = size * 1.45;
                            roundRectPath(ctx, cx - rw / 2, cy - rh / 2, rw, rh, 3);
                            ctx.fill();
                            ctx.shadowColor = 'transparent';
                            ctx.stroke();
                        } else if (shape === 'PTAR') {
                            var r = size * 0.92;
                            ctx.beginPath();
                            ctx.moveTo(cx, cy - r);
                            ctx.lineTo(cx + r * 0.92, cy + r * 0.78);
                            ctx.lineTo(cx - r * 0.92, cy + r * 0.78);
                            ctx.closePath();
                            ctx.fill();
                            ctx.shadowColor = 'transparent';
                            ctx.stroke();
                        } else {
                            ctx.beginPath();
                            ctx.arc(cx, cy, size * 0.68, 0, Math.PI * 2);
                            ctx.fill();
                            ctx.shadowColor = 'transparent';
                            ctx.stroke();
                        }
                        ctx.restore();
                    }

                    function drawNorthArrow(ctx, cx, cy) {
                        ctx.save();
                        ctx.fillStyle = 'rgba(255, 255, 255, 0.93)';
                        ctx.strokeStyle = '#CBD5E1';
                        ctx.lineWidth = 1.5;
                        roundRectPath(ctx, cx - 34, cy - 48, 68, 96, 10);
                        ctx.fill();
                        ctx.stroke();

                        ctx.fillStyle = '#691C32';
                        ctx.font = 'bold 22px "Segoe UI", Arial, sans-serif';
                        ctx.textAlign = 'center';
                        ctx.textBaseline = 'middle';
                        ctx.fillText('N', cx, cy - 30);

                        ctx.beginPath();
                        ctx.moveTo(cx, cy - 14);
                        ctx.lineTo(cx - 14, cy + 32);
                        ctx.lineTo(cx, cy + 22);
                        ctx.closePath();
                        ctx.fillStyle = '#691C32';
                        ctx.fill();

                        ctx.beginPath();
                        ctx.moveTo(cx, cy - 14);
                        ctx.lineTo(cx + 14, cy + 32);
                        ctx.lineTo(cx, cy + 22);
                        ctx.closePath();
                        ctx.fillStyle = '#BC955C';
                        ctx.fill();
                        ctx.restore();
                    }

                    function drawDrawingsInHD(ctx, vx, vy, k, mostrarEtiquetasDibujo) {
                        if (!fgDraw || typeof fgDraw.getLayers !== 'function') return [];
                        var lista = [];
                        fgDraw.getLayers().forEach(function(lyr, idx) {
                            var meta = lyr._sigMeta || calcularMetaFigura(lyr);
                            var colHex = lyr._sigColor || meta.color || '#9f2241';
                            lista.push(meta);
                            ctx.save();
                            if (lyr instanceof L.Circle) {
                                var cLatLng = lyr.getLatLng();
                                var cp = map.latLngToContainerPoint(cLatLng);
                                var edgeLat = cLatLng.lat;
                                var dLon = (lyr.getRadius() / (111320 * Math.max(0.15, Math.cos(edgeLat * Math.PI / 180))));
                                var ep = map.latLngToContainerPoint([edgeLat, cLatLng.lng + dLon]);
                                var radPx = Math.abs(ep.x - cp.x) * k;
                                var cx = vx + cp.x * k, cy = vy + cp.y * k;
                                ctx.beginPath();
                                ctx.arc(cx, cy, Math.max(2, radPx), 0, Math.PI * 2);
                                ctx.fillStyle = hexToRgba(colHex, 0.25);
                                ctx.fill();
                                ctx.strokeStyle = colHex;
                                ctx.lineWidth = 3;
                                ctx.stroke();
                            } else if (lyr instanceof L.Polygon) {
                                var rings = lyr.getLatLngs();
                                var rArr = (Array.isArray(rings[0]) && typeof rings[0][0].lat !== 'number') ? rings : (Array.isArray(rings[0]) ? rings : [rings]);
                                ctx.beginPath();
                                rArr.forEach(function(ring) {
                                    if (Array.isArray(ring) && ring.length) {
                                        ring.forEach(function(pt, pIdx) {
                                            var p = map.latLngToContainerPoint(pt);
                                            if (pIdx === 0) ctx.moveTo(vx + p.x * k, vy + p.y * k);
                                            else ctx.lineTo(vx + p.x * k, vy + p.y * k);
                                        });
                                        ctx.closePath();
                                    }
                                });
                                ctx.fillStyle = hexToRgba(colHex, 0.26);
                                ctx.fill('evenodd');
                                ctx.strokeStyle = colHex;
                                ctx.lineWidth = 3.2;
                                ctx.stroke();
                            } else if (lyr instanceof L.Polyline) {
                                var lPts = lyr.getLatLngs();
                                var flat = Array.isArray(lPts[0]) ? lPts[0] : lPts;
                                ctx.beginPath();
                                flat.forEach(function(pt, pIdx) {
                                    var p = map.latLngToContainerPoint(pt);
                                    if (pIdx === 0) ctx.moveTo(vx + p.x * k, vy + p.y * k);
                                    else ctx.lineTo(vx + p.x * k, vy + p.y * k);
                                });
                                ctx.strokeStyle = colHex;
                                ctx.lineWidth = 3.6;
                                ctx.lineCap = 'round';
                                ctx.lineJoin = 'round';
                                ctx.stroke();
                            } else if (lyr instanceof L.Marker) {
                                var mp = map.latLngToContainerPoint(lyr.getLatLng());
                                var mx = vx + mp.x * k, my = vy + mp.y * k;
                                ctx.fillStyle = colHex;
                                ctx.strokeStyle = '#FFFFFF';
                                ctx.lineWidth = 2.5;
                                ctx.beginPath();
                                ctx.arc(mx, my - 12, 10, 0, Math.PI * 2);
                                ctx.fill();
                                ctx.stroke();
                                ctx.beginPath();
                                ctx.moveTo(mx - 6, my - 5);
                                ctx.lineTo(mx + 6, my - 5);
                                ctx.lineTo(mx, my + 2);
                                ctx.closePath();
                                ctx.fill();
                            }
                            if (mostrarEtiquetasDibujo && meta.etiquetaCort && typeof lyr.getBounds === 'function') {
                                var cB = map.latLngToContainerPoint(lyr.getBounds().getCenter());
                                ctx.font = 'bold 14px "Segoe UI", Arial, sans-serif';
                                ctx.textAlign = 'center';
                                ctx.textBaseline = 'middle';
                                ctx.lineWidth = 4;
                                ctx.strokeStyle = 'rgba(255,255,255,0.95)';
                                ctx.strokeText('#' + (idx + 1) + ' ' + meta.etiquetaCort, vx + cB.x * k, vy + cB.y * k);
                                ctx.fillStyle = '#691C32';
                                ctx.fillText('#' + (idx + 1) + ' ' + meta.etiquetaCort, vx + cB.x * k, vy + cB.y * k);
                            }
                            ctx.restore();
                        });
                        return lista;
                    }

                    function componerCapasEnContexto(ctx, contRect, vx, vy, k, includeTiles, mostrarEtiquetasDibujo) {
                        var tileSkipped = false;
                        if (includeTiles) {
                            var tilePane = map.getPane('tilePane');
                            if (tilePane) {
                                var imgs = tilePane.querySelectorAll('img.leaflet-tile');
                                imgs.forEach(function(img) {
                                    if (!img.complete || img.naturalWidth <= 0) return;
                                    var tStyle = window.getComputedStyle(img);
                                    var lyrEl = img.closest('.leaflet-layer');
                                    var lStyle = lyrEl ? window.getComputedStyle(lyrEl) : null;
                                    if (tStyle.display === 'none' || tStyle.visibility === 'hidden' || (lStyle && lStyle.display === 'none')) return;
                                    var effOp = parseFloat(tStyle.opacity || '1') * parseFloat(lStyle ? (lStyle.opacity || '1') : '1');
                                    if (effOp <= 0.005) return;
                                    var r = img.getBoundingClientRect();
                                    if (r.width <= 0 || r.height <= 0) return;
                                    try {
                                        ctx.globalAlpha = Math.max(0, Math.min(1, effOp));
                                        ctx.filter = isGray ? 'grayscale(100%)' : 'none';
                                        var tx1 = Math.round(vx + (r.left - contRect.left) * k);
                                        var ty1 = Math.round(vy + (r.top - contRect.top) * k);
                                        var tx2 = Math.round(vx + (r.right - contRect.left) * k);
                                        var ty2 = Math.round(vy + (r.bottom - contRect.top) * k);
                                        ctx.drawImage(img, tx1, ty1, Math.max(1, tx2 - tx1), Math.max(1, ty2 - ty1));
                                    } catch (eTile) {
                                        tileSkipped = true;
                                    }
                                });
                            }
                        } else {
                            tileSkipped = true;
                        }
                        ctx.filter = 'none';
                        ctx.globalAlpha = 1.0;

                        // Lienzos vectoriales de Leaflet (GeoJSON acuífero + capas oficiales + capas cargadas)
                        var ovPane = map.getPane('overlayPane');
                        if (ovPane) {
                            var canvases = ovPane.querySelectorAll('canvas');
                            canvases.forEach(function(ovc) {
                                var os = window.getComputedStyle(ovc);
                                if (os.display === 'none' || ovc.width <= 0 || ovc.height <= 0) return;
                                var cr = ovc.getBoundingClientRect();
                                if (cr.width <= 0 || cr.height <= 0) return;
                                ctx.drawImage(
                                    ovc,
                                    vx + (cr.left - contRect.left) * k,
                                    vy + (cr.top - contRect.top) * k,
                                    cr.width * k,
                                    cr.height * k
                                );
                            });
                        }

                        // Dibujos SIG vectoriales de alta nitidez
                        var dibujosLista = drawDrawingsInHD(ctx, vx, vy, k, mostrarEtiquetasDibujo);

                        // Marcadores de Infraestructura en vector HD
                        (cfg.marcadores || []).forEach(function(pt) {
                            var cp = map.latLngToContainerPoint([pt.lat, pt.lon]);
                            var mx = vx + cp.x * k;
                            var my = vy + cp.y * k;
                            drawInfraSymbol(ctx, pt.forma, pt.color, mx, my, Math.max(13, Math.min(26, 12.5 * k)));
                            if (cfg.mostrarNombres && pt.nombre) {
                                ctx.save();
                                var fs = Math.round(13 * Math.max(1.0, k * 0.8));
                                ctx.font = 'bold ' + fs + 'px "Segoe UI", Arial, sans-serif';
                                ctx.textAlign = 'center';
                                ctx.textBaseline = 'bottom';
                                ctx.lineWidth = 4;
                                ctx.strokeStyle = 'rgba(255,255,255,0.95)';
                                ctx.strokeText(pt.nombre, mx, my - 14);
                                ctx.fillStyle = '#111827';
                                ctx.fillText(pt.nombre, mx, my - 14);
                                ctx.restore();
                            }
                        });

                        return { tileSkipped: tileSkipped, dibujosLista: dibujosLista };
                    }

                    // --- CAPTURA 1 Y 2: MAPA LIMPIO HD (PANORÁMICO 16:9 POR DEFECTO, SIN CONTROLES LEAFLET) ---
                    function renderCleanMapToCanvas(includeTiles, incluirSimbologia) {
                        var contRect = container.getBoundingClientRect();
                        var mapW = contRect.width || map.getSize().x || 900;
                        var mapH = contRect.height || map.getSize().y || 600;
                        var fmt = selCapRatio ? selCapRatio.value : '16:9';
                        var W, H;
                        if (fmt === '16:9') {
                            W = 2560; H = 1440;
                        } else if (fmt === '4:3') {
                            W = 2400; H = 1800;
                        } else {
                            W = Math.round(mapW * 2.0);
                            H = Math.round(mapH * 2.0);
                        }
                        var canvas = document.createElement('canvas');
                        canvas.width = W;
                        canvas.height = H;
                        var ctx = canvas.getContext('2d');

                        var k = Math.max(W / mapW, H / mapH);
                        var offX = (W - mapW * k) / 2.0;
                        var offY = (H - mapH * k) / 2.0;

                        ctx.fillStyle = '#FFFFFF';
                        ctx.fillRect(0, 0, W, H);
                        componerCapasEnContexto(ctx, contRect, offX, offY, k, includeTiles, false);

                        if (incluirSimbologia) {
                            var entries = leerSimbologiaVivaDelDOM();
                            if (entries.length > 0) {
                                var sc = Math.max(1.5, Math.min(2.6, W / 1180.0));
                                var padX = 14 * sc, padY = 11 * sc;
                                var lineSecH = 20 * sc, lineRowH = 22 * sc;
                                var maxW = 0, totalH = padY * 2;
                                var lastKind = null;

                                entries.forEach(function(ent) {
                                    ctx.font = (ent.kind === 'section')
                                        ? ('bold italic ' + (12.5 * sc) + 'px "Segoe UI", Arial, sans-serif')
                                        : ((12 * sc) + 'px "Segoe UI", Arial, sans-serif');
                                    var tw = ctx.measureText(ent.label).width;
                                    var extraW = (ent.kind === 'section') ? 0 : (24 * sc);
                                    if (tw + extraW > maxW) maxW = tw + extraW;
                                    if (ent.kind === 'section' && lastKind !== null) totalH += 6 * sc;
                                    totalH += (ent.kind === 'section') ? lineSecH : lineRowH;
                                    lastKind = ent.kind;
                                });

                                var boxW = Math.min(W - 32, maxW + padX * 2);
                                var boxH = totalH;
                                var bx = W - boxW - 18 * sc;
                                var by = H - boxH - 18 * sc;

                                ctx.save();
                                ctx.shadowColor = 'rgba(15, 23, 42, 0.22)';
                                ctx.shadowBlur = 12;
                                ctx.shadowOffsetY = 3;
                                ctx.fillStyle = 'rgba(255, 255, 255, 0.96)';
                                roundRectPath(ctx, bx, by, boxW, boxH, 7 * sc);
                                ctx.fill();
                                ctx.shadowColor = 'transparent';
                                ctx.strokeStyle = '#CBD5E1';
                                ctx.lineWidth = 1.3 * sc;
                                ctx.stroke();

                                var cy = by + padY;
                                lastKind = null;
                                entries.forEach(function(ent) {
                                    if (ent.kind === 'section') {
                                        if (lastKind !== null) cy += 6 * sc;
                                        ctx.fillStyle = '#111827';
                                        ctx.font = 'bold italic ' + (12.5 * sc) + 'px "Segoe UI", Arial, sans-serif';
                                        ctx.textAlign = 'left';
                                        ctx.textBaseline = 'middle';
                                        ctx.fillText(ent.label, bx + padX, cy + lineSecH / 2);
                                        cy += lineSecH;
                                    } else {
                                        drawLegendSwatchCanvas(ctx, ent.shape, ent.color, ent.fillOp, bx + padX + 9 * sc, cy + lineRowH / 2, sc * 0.92);
                                        ctx.fillStyle = '#1E293B';
                                        ctx.font = (12 * sc) + 'px "Segoe UI", Arial, sans-serif';
                                        ctx.textAlign = 'left';
                                        ctx.textBaseline = 'middle';
                                        ctx.fillText(ent.label, bx + padX + 24 * sc, cy + lineRowH / 2, boxW - padX * 2 - 24 * sc);
                                        cy += lineRowH;
                                    }
                                    lastKind = ent.kind;
                                });
                                ctx.restore();
                            }
                        }
                        return canvas;
                    }

                    // --- CAPTURA 3: LÁMINA CARTOGRÁFICA INSTITUCIONAL CONAGUA (2400 × 1500 PNG) ---
                    function renderPlateToCanvas(includeTiles) {
                        var W = 2400, H = 1500;
                        var canvas = document.createElement('canvas');
                        canvas.width = W;
                        canvas.height = H;
                        var ctx = canvas.getContext('2d');

                        ctx.fillStyle = '#F8FAFC';
                        ctx.fillRect(0, 0, W, H);

                        ctx.fillStyle = '#691C32';
                        ctx.fillRect(0, 0, W, 106);
                        ctx.fillStyle = '#BC955C';
                        ctx.fillRect(0, 106, W, 5);

                        ctx.fillStyle = '#F3E8D2';
                        ctx.font = 'bold 16px "Segoe UI", Arial, sans-serif';
                        ctx.fillText('CONAGUA  ·  SUBDIRECCIÓN GENERAL TÉCNICA  ·  VISOR CARTOGRÁFICO SIG', 40, 30);

                        ctx.fillStyle = '#FFFFFF';
                        ctx.font = 'bold 31px "Segoe UI", Arial, sans-serif';
                        ctx.fillText(cfg.clave + ' — ' + cfg.nombre, 40, 66, 1500);

                        ctx.fillStyle = '#E2E8F0';
                        ctx.font = '16px "Segoe UI", Arial, sans-serif';
                        ctx.fillText('Entidad: ' + cfg.estado + '   |   Sistema de Referencia: WGS 84 (EPSG:4326)', 40, 92, 1500);

                        var chips = [
                            { lbl: 'SUPERFICIE', val: cfg.areaTxt },
                            { lbl: 'ZONA DISP.', val: cfg.zonaDisp },
                            { lbl: 'DMA OFICIAL', val: cfg.dmaTxt }
                        ];
                        var chipX = 2360;
                        for (var cIdx = chips.length - 1; cIdx >= 0; cIdx--) {
                            var ch = chips[cIdx];
                            ctx.font = 'bold 18px "Segoe UI", Arial, sans-serif';
                            var vwTxt = ctx.measureText(ch.val).width;
                            ctx.font = 'bold 11px "Segoe UI", Arial, sans-serif';
                            var lwTxt = ctx.measureText(ch.lbl).width;
                            var cw = Math.max(150, Math.max(vwTxt, lwTxt) + 32);
                            chipX -= cw;
                            ctx.fillStyle = 'rgba(255, 255, 255, 0.13)';
                            ctx.strokeStyle = 'rgba(188, 149, 92, 0.65)';
                            ctx.lineWidth = 1.2;
                            roundRectPath(ctx, chipX, 20, cw, 66, 8);
                            ctx.fill();
                            ctx.stroke();
                            ctx.fillStyle = '#F3E8D2';
                            ctx.font = 'bold 11px "Segoe UI", Arial, sans-serif';
                            ctx.fillText(ch.lbl, chipX + 16, 40);
                            ctx.fillStyle = '#FFFFFF';
                            ctx.font = 'bold 18px "Segoe UI", Arial, sans-serif';
                            ctx.fillText(ch.val, chipX + 16, 69);
                            chipX -= 14;
                        }

                        var boxX = 36, boxY = 132, boxW = 1780, boxH = 1280;
                        ctx.fillStyle = '#FFFFFF';
                        ctx.strokeStyle = '#CBD5E1';
                        ctx.lineWidth = 2;
                        roundRectPath(ctx, boxX, boxY, boxW, boxH, 10);
                        ctx.fill();
                        ctx.stroke();

                        var padL = 78, padR = 26, padT = 36, padB = 38;
                        var availW = boxW - padL - padR;
                        var availH = boxH - padT - padB;

                        var contRect = container.getBoundingClientRect();
                        var mapW = contRect.width || map.getSize().x || 900;
                        var mapH = contRect.height || map.getSize().y || 600;
                        var vx = boxX + padL;
                        var vy = boxY + padT;
                        var vw = availW;
                        var vh = availH;
                        var k = Math.max(vw / mapW, vh / mapH);
                        var offX = vx + (vw - mapW * k) / 2.0;
                        var offY = vy + (vh - mapH * k) / 2.0;

                        ctx.save();
                        ctx.font = '13px "Segoe UI", Arial, sans-serif';
                        ctx.fillStyle = '#475569';
                        ctx.strokeStyle = '#94A3B8';
                        ctx.lineWidth = 1;
                        var fracs = [0.14, 0.38, 0.62, 0.86];
                        fracs.forEach(function(f) {
                            var cx = vx + vw * f;
                            var llTop = map.containerPointToLatLng([(cx - offX) / k, (vy - offY) / k]);
                            ctx.beginPath(); ctx.moveTo(cx, vy - 6); ctx.lineTo(cx, vy); ctx.stroke();
                            ctx.beginPath(); ctx.moveTo(cx, vy + vh); ctx.lineTo(cx, vy + vh + 6); ctx.stroke();
                            ctx.textAlign = 'center';
                            ctx.textBaseline = 'bottom';
                            ctx.fillText(llTop.lng.toFixed(2) + '°', cx, vy - 8);
                            ctx.textBaseline = 'top';
                            ctx.fillText(llTop.lng.toFixed(2) + '°', cx, vy + vh + 9);

                            var cy = vy + vh * f;
                            var llLeft = map.containerPointToLatLng([(vx - offX) / k, (cy - offY) / k]);
                            ctx.beginPath(); ctx.moveTo(vx - 6, cy); ctx.lineTo(vx, cy); ctx.stroke();
                            ctx.beginPath(); ctx.moveTo(vx + vw, cy); ctx.lineTo(vx + vw + 6, cy); ctx.stroke();
                            ctx.textAlign = 'right';
                            ctx.textBaseline = 'middle';
                            ctx.fillText(llLeft.lat.toFixed(2) + '°', vx - 9, cy);
                        });
                        ctx.restore();

                        ctx.save();
                        ctx.beginPath();
                        ctx.rect(vx, vy, vw, vh);
                        ctx.clip();
                        ctx.fillStyle = '#FFFFFF';
                        ctx.fillRect(vx, vy, vw, vh);

                        var compRes = componerCapasEnContexto(ctx, contRect, offX, offY, k, includeTiles, true);
                        var tileSkipped = compRes.tileSkipped;
                        var dibujosLista = compRes.dibujosLista;

                        ctx.strokeStyle = 'rgba(15, 23, 42, 0.06)';
                        ctx.lineWidth = 1;
                        fracs.forEach(function(f) {
                            ctx.beginPath(); ctx.moveTo(vx + vw * f, vy); ctx.lineTo(vx + vw * f, vy + vh); ctx.stroke();
                            ctx.beginPath(); ctx.moveTo(vx, vy + vh * f); ctx.lineTo(vx + vw, vy + vh * f); ctx.stroke();
                        });

                        drawNorthArrow(ctx, vx + vw - 52, vy + 66);

                        var pCentro = map.containerPointToLatLng([mapW / 2.0, mapH / 2.0]);
                        var pDer = map.containerPointToLatLng([mapW / 2.0 + 160.0, mapH / 2.0]);
                        var dist160 = Math.max(1, map.distance(pCentro, pDer));
                        var mPerHdPx = dist160 / (160.0 * k);
                        var rawTargetM = 230.0 * mPerHdPx;
                        var pasos = [50, 100, 200, 250, 500, 1000, 2000, 5000, 10000, 20000, 25000, 50000, 100000, 200000, 500000];
                        var pasoM = pasos[pasos.length - 1];
                        for (var si = 0; si < pasos.length; si++) {
                            if (pasos[si] >= rawTargetM * 0.65) { pasoM = pasos[si]; break; }
                        }
                        var barW = pasoM / mPerHdPx;
                        var sbX = vx + 22, sbY = vy + vh - 68;
                        ctx.save();
                        ctx.fillStyle = 'rgba(255, 255, 255, 0.92)';
                        ctx.strokeStyle = '#CBD5E1';
                        ctx.lineWidth = 1.5;
                        roundRectPath(ctx, sbX - 10, sbY - 12, Math.max(180, barW + 64), 56, 8);
                        ctx.fill();
                        ctx.stroke();

                        ctx.fillStyle = '#691C32';
                        ctx.fillRect(sbX, sbY + 8, barW / 2, 10);
                        ctx.fillStyle = '#FFFFFF';
                        ctx.fillRect(sbX + barW / 2, sbY + 8, barW / 2, 10);
                        ctx.strokeStyle = '#1E293B';
                        ctx.lineWidth = 1.5;
                        ctx.strokeRect(sbX, sbY + 8, barW, 10);

                        var lblMax = (pasoM >= 1000) ? ((pasoM / 1000) + ' km') : (pasoM + ' m');
                        var lblMid = (pasoM >= 2000) ? ((pasoM / 2000) + ' km') : ((pasoM / 2) + ' m');
                        ctx.fillStyle = '#1E293B';
                        ctx.font = 'bold 13px "Segoe UI", Arial, sans-serif';
                        ctx.textAlign = 'left';
                        ctx.fillText('0', sbX, sbY + 4);
                        ctx.textAlign = 'center';
                        ctx.fillText(lblMid, sbX + barW / 2, sbY + 4);
                        ctx.fillText(lblMax, sbX + barW, sbY + 4);
                        var escalaAprox = Math.round(mPerHdPx / 0.000264583);
                        ctx.font = '12px "Segoe UI", Arial, sans-serif';
                        ctx.fillStyle = '#475569';
                        ctx.textAlign = 'left';
                        ctx.fillText('Escala gráfica · aprox. 1 : ' + escalaAprox.toLocaleString('es-MX'), sbX, sbY + 34);
                        ctx.restore();

                        ctx.restore(); // fin clip

                        ctx.strokeStyle = '#94A3B8';
                        ctx.lineWidth = 2;
                        ctx.strokeRect(vx, vy, vw, vh);

                        var panX = 1836, panY = 132, panW = 528, panH = 1280;
                        ctx.fillStyle = '#FFFFFF';
                        ctx.strokeStyle = '#CBD5E1';
                        ctx.lineWidth = 2;
                        roundRectPath(ctx, panX, panY, panW, panH, 10);
                        ctx.fill();
                        ctx.stroke();

                        var curY = panY + 26;
                        function seccionHeader(titulo) {
                            ctx.fillStyle = '#691C32';
                            ctx.fillRect(panX + 20, curY, 6, 24);
                            ctx.fillStyle = '#1E293B';
                            ctx.font = 'bold 19px "Segoe UI", Arial, sans-serif';
                            ctx.fillText(titulo, panX + 34, curY + 19);
                            curY += 34;
                            ctx.strokeStyle = '#E2E8F0';
                            ctx.lineWidth = 1.5;
                            ctx.beginPath(); ctx.moveTo(panX + 20, curY); ctx.lineTo(panX + panW - 20, curY); ctx.stroke();
                            curY += 18;
                        }

                        seccionHeader('FICHA CARTOGRÁFICA');
                        var filasMeta = [
                            ['Acuífero:', cfg.clave + ' — ' + cfg.nombre],
                            ['Entidad:', cfg.estado],
                            ['Superficie:', cfg.areaTxt],
                            ['Zona Disp.:', cfg.zonaDisp],
                            ['DMA:', cfg.dmaTxt],
                            ['Mapa Base:', activeBaseName + ' (' + Math.round(currentOpacity * 100) + '%' + (isGray ? ', gris' : '') + ')'],
                            ['Escala:', '1 : ' + escalaAprox.toLocaleString('es-MX') + ' (aprox.)'],
                            ['Proyección:', 'WGS 84 / Pseudo-Mercator']
                        ];
                        filasMeta.forEach(function(item) {
                            ctx.font = 'bold 14px "Segoe UI", Arial, sans-serif';
                            ctx.fillStyle = '#475569';
                            ctx.fillText(item[0], panX + 22, curY);
                            ctx.font = '14px "Segoe UI", Arial, sans-serif';
                            ctx.fillStyle = '#0F172A';
                            var wrapped = wrapTextLines(ctx, item[1], panW - 154);
                            wrapped.slice(0, 2).forEach(function(ln, wi) {
                                ctx.fillText(ln, panX + 130, curY + wi * 18);
                            });
                            curY += Math.max(24, wrapped.slice(0, 2).length * 18 + 8);
                        });
                        if (tileSkipped) {
                            ctx.fillStyle = '#B45309';
                            ctx.font = 'italic 12px "Segoe UI", Arial, sans-serif';
                            ctx.fillText('* Fondo de mapa omitido por restricción CORS.', panX + 22, curY);
                            curY += 20;
                        }
                        curY += 12;

                        // Simbología viva (infraestructura + capas cargadas + dibujos)
                        var simViva = leerSimbologiaVivaDelDOM().filter(function(e) { return e.kind === 'row'; });
                        if (simViva.length > 0) {
                            seccionHeader('SIMBOLOGÍA');
                            simViva.slice(0, 10).forEach(function(ent) {
                                if (curY > panY + panH - 220) return;
                                drawLegendSwatchCanvas(ctx, ent.shape, ent.color, ent.fillOp, panX + 34, curY - 4, 1.1);
                                ctx.fillStyle = '#1E293B';
                                ctx.font = '15px "Segoe UI", Arial, sans-serif';
                                ctx.fillText(ent.label, panX + 58, curY + 1, panW - 80);
                                curY += 26;
                            });
                            curY += 8;
                        }

                        seccionHeader('CAPAS VECTORIALES');
                        var capasVec = [{ label: 'Límite del Acuífero', color: '#3186cc', stroke: '#1a5276' }].concat(cfg.capas || []);
                        (cfg.capasUsuario || []).forEach(function(cu) {
                            capasVec.push({ label: cu.nombre, color: cu.color, stroke: cu.color });
                        });
                        if (dibujosLista.length > 0) {
                            capasVec.push({ label: 'Dibujos SIG (' + dibujosLista.length + ')', color: activeDrawColor, stroke: activeDrawColor });
                        }
                        capasVec.slice(0, 12).forEach(function(cv) {
                            if (curY > panY + panH - 160) return;
                            ctx.fillStyle = cv.color;
                            ctx.globalAlpha = 0.45;
                            ctx.fillRect(panX + 24, curY - 12, 20, 14);
                            ctx.globalAlpha = 1.0;
                            ctx.strokeStyle = cv.stroke || cv.color;
                            ctx.lineWidth = 2;
                            ctx.strokeRect(panX + 24, curY - 12, 20, 14);
                            ctx.fillStyle = '#1E293B';
                            ctx.font = '15px "Segoe UI", Arial, sans-serif';
                            ctx.fillText(cv.label, panX + 56, curY, panW - 76);
                            curY += 25;
                        });
                        if (capasVec.length > 12) {
                            ctx.fillStyle = '#64748B';
                            ctx.font = 'italic 13px "Segoe UI", Arial, sans-serif';
                            ctx.fillText('+ ' + (capasVec.length - 12) + ' capa(s) adicionales...', panX + 56, curY);
                            curY += 22;
                        }

                        if (dibujosLista.length > 0 && curY < panY + panH - 60) {
                            curY += 10;
                            seccionHeader('MEDICIONES Y DIBUJOS SIG');
                            dibujosLista.slice(0, 6).forEach(function(dl, di) {
                                if (curY > panY + panH - 24) return;
                                ctx.fillStyle = '#691C32';
                                ctx.font = 'bold 14px "Segoe UI", Arial, sans-serif';
                                ctx.fillText('#' + (di + 1), panX + 22, curY);
                                ctx.fillStyle = '#1E293B';
                                ctx.font = '14px "Segoe UI", Arial, sans-serif';
                                ctx.fillText(dl.resumenLinea || dl.tipo, panX + 52, curY, panW - 74);
                                curY += 23;
                            });
                        }

                        ctx.fillStyle = '#1E293B';
                        ctx.font = 'bold 14px "Segoe UI", Arial, sans-serif';
                        ctx.fillText('Fuente: Sistema Integral de Información Geográfica CONAGUA (SIG) · Acuerdo DOF vigente y REPNA/REPDA.', 40, 1456);
                        ctx.fillStyle = '#64748B';
                        ctx.font = '13px "Segoe UI", Arial, sans-serif';
                        var ahora = new Date();
                        ctx.fillText('Generado el ' + ahora.toLocaleDateString('es-MX') + ' a las ' + ahora.toLocaleTimeString('es-MX'), 40, 1478);

                        ctx.textAlign = 'right';
                        ctx.fillText('Lámina Cartográfica HD 2400×1500 px', W - 40, 1468);
                        ctx.textAlign = 'left';

                        return canvas;
                    }

                    function ejecutarDescargaPNG(renderFn, prefijoArchivo) {
                        capMenu.style.display = 'none';
                        var txtOriginal = btnCapMenu.textContent;
                        btnCapMenu.disabled = true;
                        btnCapMenu.textContent = '⏳ Generando...';
                        setTimeout(function() {
                            try {
                                var canvas = renderFn(true);
                                function exportar(cnv) {
                                    cnv.toBlob(function(blob) {
                                        if (!blob) {
                                            btnCapMenu.textContent = txtOriginal;
                                            btnCapMenu.disabled = false;
                                            return;
                                        }
                                        var url = URL.createObjectURL(blob);
                                        var a = document.createElement('a');
                                        a.href = url;
                                        var nomSafe = String(cfg.nombre || cfg.clave).replace(/[^a-zA-Z0-9_-]+/g, '_');
                                        a.download = prefijoArchivo + '_' + cfg.clave + '_' + nomSafe + '.png';
                                        document.body.appendChild(a);
                                        a.click();
                                        a.remove();
                                        setTimeout(function() { URL.revokeObjectURL(url); }, 2000);
                                        btnCapMenu.textContent = '✅ Listo';
                                        setTimeout(function() { btnCapMenu.textContent = txtOriginal; btnCapMenu.disabled = false; }, 1400);
                                    }, 'image/png');
                                }
                                try {
                                    exportar(canvas);
                                } catch (secErr) {
                                    var fallbackCanvas = renderFn(false);
                                    exportar(fallbackCanvas);
                                }
                            } catch (err) {
                                console.error('Error al generar captura PNG:', err);
                                btnCapMenu.textContent = '⚠️ Reintentar';
                                setTimeout(function() { btnCapMenu.textContent = txtOriginal; btnCapMenu.disabled = false; }, 1600);
                            }
                        }, 40);
                    }

                    btnCapCleanLeg.addEventListener('click', function() {
                        ejecutarDescargaPNG(function(tiles) { return renderCleanMapToCanvas(tiles, true); }, 'SIG_Mapa_Limpio');
                    });
                    btnCapCleanRaw.addEventListener('click', function() {
                        ejecutarDescargaPNG(function(tiles) { return renderCleanMapToCanvas(tiles, false); }, 'SIG_Solo_Mapa');
                    });
                    btnCapPlate.addEventListener('click', function() {
                        ejecutarDescargaPNG(function(tiles) { return renderPlateToCanvas(tiles); }, 'SIG_CONAGUA');
                    });
                })();
                {% endmacro %}
            """
            def _json_script_seguro(obj):
                return (
                    json.dumps(obj, ensure_ascii=False)
                    .replace("<", "\\u003c")
                    .replace(">", "\\u003e")
                    .replace("&", "\\u0026")
                    .replace("\u2028", "\\u2028")
                    .replace("\u2029", "\\u2029")
                )

            tpl = (
                tpl.replace("__DRAW_NAME__", str(draw_ctrl_name))
                .replace("__FG_NAME__", str(fg_draw_name))
                .replace("__AQUIFER_BOUNDS__", _json_script_seguro(limites_acuifero))
                .replace("__CFG_JSON__", _json_script_seguro(meta_cfg))
            )
            self._template = Template(tpl)

    @st.fragment
    def renderizar_modulo_mapa(datos_ac, nombre_acuifero, estado_sel, capas_seleccionadas, diccionario_capas, file_id_geo, marcadores, colores_infra, dato_zona_disp, resumen_dma):
        clave_sel_norm = normalizar_clave(datos_ac['CLV_ACUI'])
        municipio_buscado = st.session_state.get("municipio_buscado_activo")
        localidad_buscada = st.session_state.get("localidad_buscada_activa")

        if file_id_geo: 
            tab_visor, tab_geo = st.tabs(["🗺️ Visor Interactivo (SIG)", "⛰️ Mapa Geológico Estático"])
        else: 
            tab_visor, tab_geo = st.tabs(["🗺️ Visor Interactivo (SIG)", "⛰️ Mapa Geológico (No Disponible)"])

        with tab_visor:
            try:
                centroide = datos_ac.geometry.centroid
                b = datos_ac.geometry.bounds
                limites_acuifero = [[float(b[1]), float(b[0])], [float(b[3]), float(b[2])]]
                
                if marcadores:
                    ultimo_pt = marcadores[-1]
                    map_center, map_zoom = [ultimo_pt["lat"], ultimo_pt["lon"]], 13
                else:
                    map_center = [centroide.y, centroide.x]
                    map_zoom = calcular_zoom_optimo(b)
                    
                m = folium.Map(
                    location=map_center,
                    zoom_start=map_zoom,
                    min_zoom=5,
                    tiles=None,
                    control_scale=True,
                    prefer_canvas=True,
                    zoom_snap=0.25,
                    zoom_delta=0.25,
                    wheel_px_per_zoom_level=140,
                    wheel_debounce_time=40,
                )
                
                if not marcadores:
                    m.add_child(AutoCentrarMapa(bounds=limites_acuifero))
                else:
                    m.add_child(AutoCentrarMapa(centro=map_center, zoom=map_zoom))
                
                estilos_arbol = """
                <style>
                    .leaflet-container { background-color: #ffffff !important; }
                    .leaflet-tile-pane.sig-tiles-gray {
                        filter: grayscale(100%);
                        -webkit-filter: grayscale(100%);
                    }
                    .leaflet-top.leaflet-right { z-index: 1005 !important; }
                    .leaflet-control-layers, .leaflet-control-layers-expanded { z-index: 1006 !important; overflow: hidden !important; }
                    .leaflet-control-layers-list { max-height: 65vh !important; overflow-y: auto !important; overflow-x: hidden !important; padding-right: 6px !important; }
                    .leaflet-control-layers-list::-webkit-scrollbar { width: 6px !important; }
                    .leaflet-control-layers-list::-webkit-scrollbar-track { background: #f1f1f1 !important; border-radius: 4px !important; }
                    .leaflet-control-layers-list::-webkit-scrollbar-thumb { background: #c1c1c1 !important; border-radius: 4px !important; }
                    .leaflet-control-layers { font-size: 15px !important; font-family: Roboto, sans-serif; }
                    .leaflet-layerstree-children span { font-size: 15px !important; }
                    input.leaflet-control-layers-selector { margin-right: 8px !important; cursor: pointer; vertical-align: middle !important; }
                    .leaflet-layerstree-children { padding-left: 15px !important; margin-left: 8px !important; border-left: 1px solid #dcdde1; margin-top: 4px !important; }
                    .leaflet-layerstree-node { margin-bottom: 0.5px !important; }
                    .leaflet-layerstree-node label { padding: 4px 6px; border-radius: 4px; transition: background-color 0.2s ease; display: block; }
                    .leaflet-layerstree-node label:hover { background-color: #f1f3f6; }
                    .etiqueta-sin-fondo {background: transparent !important; border: none !important; box-shadow: none !important; padding: 0 !important;}
                    .etiqueta-sin-fondo::before { display: none !important; }
                    .leaflet-bottom.leaflet-left { display: flex !important; flex-direction: column !important; align-items: flex-start !important; }
                    .leaflet-control-scale { order: 1 !important; margin: 0 0 4px 10px !important; }
                    .leaflet-control-mouseposition { order: 2 !important; position: static !important; transform: none !important; margin: 0 0 10px 10px !important; background-color: rgba(255, 255, 255, 0.85) !important; padding: 2px 8px !important; border: 1px solid #bbb !important; border-radius: 4px !important; font-family: 'Segoe UI', sans-serif !important; font-size: 11px !important; font-weight: 600 !important; color: #333333 !important; box-shadow: 0 1px 4px rgba(0,0,0,0.15) !important; pointer-events: auto !important; }
                    .leaflet-tooltip {
                        background: transparent !important;
                        border: none !important;
                        box-shadow: none !important;
                        padding: 0 !important;
                    }
                    .leaflet-tooltip::before { display: none !important; }
                    .leaflet-tooltip.sig-draw-tooltip {
                        background: rgba(255, 255, 255, 0.96) !important;
                        border: 1.5px solid #9F2241 !important;
                        border-radius: 6px !important;
                        padding: 4px 8px !important;
                        box-shadow: 0 3px 10px rgba(0,0,0,0.22) !important;
                        color: #1e293b !important;
                        font-family: 'Segoe UI', sans-serif !important;
                        font-size: 11px !important;
                        font-weight: 600 !important;
                    }
                    .sig-pro-toolbar {
                        position: absolute;
                        top: 10px;
                        left: 50%;
                        transform: translateX(-50%);
                        z-index: 1004;
                        display: flex;
                        flex-wrap: wrap;
                        align-items: center;
                        justify-content: center;
                        gap: 6px;
                        max-width: calc(100% - 104px);
                        background: rgba(255, 255, 255, 0.94);
                        backdrop-filter: blur(6px);
                        border: 1px solid #cbd5e1;
                        border-top: 3px solid #691C32;
                        border-radius: 8px;
                        padding: 4px 8px;
                        box-shadow: 0 3px 12px rgba(15, 23, 42, 0.16);
                        font-family: 'Segoe UI', Arial, sans-serif;
                        font-size: 11px;
                        color: #1e293b;
                    }
                    .sig-tb-group { display: flex; align-items: center; gap: 5px; }
                    .sig-tb-lbl { font-weight: 600; color: #334155; white-space: nowrap; }
                    .sig-tb-val { min-width: 32px; text-align: right; font-weight: 700; color: #691C32; font-variant-numeric: tabular-nums; }
                    #sig-basemap-opacity { width: 68px; accent-color: #9F2241; cursor: pointer; margin: 0; }
                    .sig-tb-chk { display: flex; align-items: center; gap: 4px; font-weight: 600; cursor: pointer; padding: 2px 6px; border-radius: 5px; border: 1px solid #e2e8f0; background: #f8fafc; white-space: nowrap; }
                    .sig-tb-chk input { accent-color: #9F2241; margin: 0; cursor: pointer; }
                    .sig-tb-btn {
                        background: #f8fafc;
                        color: #1e293b;
                        border: 1px solid #cbd5e1;
                        border-radius: 6px;
                        padding: 3px 7px;
                        font-size: 11px;
                        font-weight: 600;
                        cursor: pointer;
                        white-space: nowrap;
                        transition: all 0.15s ease;
                    }
                    .sig-tb-btn:hover { background: #e2e8f0; border-color: #94a3b8; }
                    .sig-tb-btn.has-items { border-color: #BC955C; background: #fef9c3; color: #691C32; }
                    .sig-tb-btn.primary { background: #9F2241; color: #ffffff; border-color: #691C32; }
                    .sig-tb-btn.primary:hover { background: #691C32; }
                    .sig-tb-btn:disabled { opacity: 0.65; cursor: wait; }
                    .sig-tb-dropwrap { position: relative; }
                    .sig-tb-menu {
                        position: absolute;
                        top: calc(100% + 6px);
                        right: 0;
                        background: #ffffff;
                        border: 1px solid #cbd5e1;
                        border-radius: 7px;
                        box-shadow: 0 6px 18px rgba(15, 23, 42, 0.18);
                        padding: 4px;
                        display: flex;
                        flex-direction: column;
                        gap: 2px;
                        min-width: 158px;
                        z-index: 1010;
                    }
                    .sig-tb-menu button {
                        text-align: left;
                        background: transparent;
                        border: none;
                        padding: 6px 9px;
                        border-radius: 5px;
                        font-size: 12px;
                        font-weight: 600;
                        color: #1e293b;
                        cursor: pointer;
                    }
                    .sig-tb-menu button:hover { background: #f1f5f9; }
                    .sig-tb-menu button.danger { color: #9F2241; }
                    .sig-tb-menu button.danger:hover { background: #fef2f2; }
                    .sig-legend-card { background: rgba(255, 255, 255, 0.96); min-width: 140px; max-width: 290px; padding: 10px 14px; border-radius: 8px; box-shadow: 0 2px 8px rgba(0, 0, 0, 0.22); border: 1px solid #cbd5e1; font-family: Arial, sans-serif; font-size: 12px; color: #1e293b; margin-bottom: 22px !important; margin-right: 5px !important; position: relative; }
                    .sig-leg-sec { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-weight: bold; font-style: italic; font-size: 13px; margin-bottom: 5px; color: #111; }
                    .sig-leg-row { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
                    .sig-leg-row:last-child { margin-bottom: 0; }
                    .sig-leg-row-txt, .sig-leg-sec-txt { flex: 1; min-width: 24px; line-height: 1.25; }
                    .txt-leyenda-editable { cursor: text; padding: 1px 4px; border-radius: 3px; outline: none; border-bottom: 1px dashed transparent; transition: background 0.12s, border-color 0.12s; }
                    .txt-leyenda-editable:hover, .txt-leyenda-editable:focus { background: #f1f5f9; border-bottom-color: #94a3b8; }
                    .sig-leg-del { opacity: 0; border: none; background: transparent; color: #9F2241; font-weight: bold; font-size: 14px; line-height: 1; cursor: pointer; padding: 0 3px; border-radius: 3px; flex-shrink: 0; }
                    .sig-leg-row:hover .sig-leg-del, .sig-leg-sec:hover .sig-leg-del { opacity: 0.75; }
                    .sig-leg-del:hover { opacity: 1 !important; background: #fef2f2; }
                    .sig-leg-restore { position: absolute; top: -11px; right: 8px; z-index: 5; opacity: 0; pointer-events: none; border: 1px solid #cbd5e1; background: rgba(255, 255, 255, 0.98); color: #691C32; border-radius: 4px; font-size: 11px; line-height: 1; padding: 2px 6px; cursor: pointer; font-weight: 700; box-shadow: 0 1px 4px rgba(15, 23, 42, 0.16); transition: opacity 0.12s ease; }
                    .sig-legend-card:hover .sig-leg-restore, .sig-leg-restore:hover { opacity: 0.98; pointer-events: auto; }
                    .sig-leg-restore:hover { background: #f8fafc; }
                    .sig-leg-restore-inline { border: 1px solid #cbd5e1; background: #f8fafc; color: #691C32; border-radius: 4px; padding: 2px 6px; font-size: 11px; font-weight: 600; cursor: pointer; }
                    .sig-leg-restore-inline:hover { background: #f1f5f9; }
                    .sig-tb-color-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 4px 8px; font-size: 12px; font-weight: 600; color: #1e293b; border-bottom: 1px solid #e2e8f0; margin-bottom: 2px; }
                    .sig-tb-color-row input[type="color"] { width: 28px; height: 22px; border: 1px solid #cbd5e1; border-radius: 4px; padding: 0; cursor: pointer; background: none; }
                    .sig-tb-select-row { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 5px 8px; font-size: 11px; font-weight: 600; color: #1e293b; border-bottom: 1px solid #e2e8f0; margin-bottom: 2px; }
                    .sig-tb-select-row select { font-size: 11px; padding: 2px 5px; border: 1px solid #cbd5e1; border-radius: 4px; background: #fff; color: #1e293b; cursor: pointer; max-width: 170px; }
                </style>
                """
                m.get_root().header.add_child(folium.Element(estilos_arbol))
                
                mapa_neutral = folium.TileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}', attr='Esri', name='Neutral (defecto)', overlay=False, control=False, show=True, cross_origin="anonymous").add_to(m)
                mapa_osm = folium.TileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', attr='OpenStreetMap', name='OpenStreetMap', overlay=False, control=False, show=False, cross_origin="anonymous").add_to(m)
                mapa_estandar = folium.TileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}', attr='Esri', name='Estándar (ESRI)', overlay=False, control=False, show=False, cross_origin="anonymous").add_to(m)
                mapa_satelite = folium.TileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}', attr='Esri', name='Satélite (ESRI)', overlay=False, control=False, show=False, cross_origin="anonymous").add_to(m)
                mapa_topo = folium.TileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}', attr='Esri', name='Topográfico (ESRI)', overlay=False, control=False, show=False, cross_origin="anonymous").add_to(m)
                mapa_terreno = folium.TileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/World_Terrain_Base/MapServer/tile/{z}/{y}/{x}', attr='Esri', name='Terreno (ESRI)', overlay=False, control=False, show=False, cross_origin="anonymous").add_to(m)
                mapa_oceanos = folium.TileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Ocean/World_Ocean_Base/MapServer/tile/{z}/{y}/{x}', attr='Esri', name='Océanos (ESRI)', overlay=False, control=False, show=False, cross_origin="anonymous").add_to(m)
                mapa_oscuro = folium.TileLayer('https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}', attr='Esri', name='Gris Oscuro (ESRI)', overlay=False, control=False, show=False, cross_origin="anonymous").add_to(m)
                mapa_topo_gris = folium.TileLayer('https://mt1.google.com/vt/lyrs=s&x={x}&y={y}&z={z}', attr='Google Satellite', name='Google Satelital Transparencia 35%', className="tile-satelital-qgis", overlay=False, control=False, show=False, cross_origin="anonymous").add_to(m)

                # Localización al español de Leaflet.draw antes de instanciar Draw
                m.add_child(LocalizacionDrawES())
                fg_dibujos = folium.FeatureGroup(name="Dibujos SIG", show=True).add_to(m)
                draw_ctrl = plugins.Draw(
                    export=False,
                    feature_group=fg_dibujos,
                    position='topleft',
                    draw_options={
                        'polyline': {'shapeOptions': {'color': '#9F2241', 'weight': 3, 'opacity': 0.95}},
                        'polygon': {'allowIntersection': False, 'showArea': False, 'shapeOptions': {'color': '#9F2241', 'fillColor': '#BC955C', 'weight': 2.5, 'fillOpacity': 0.25}},
                        'rectangle': {'shapeOptions': {'color': '#9F2241', 'fillColor': '#BC955C', 'weight': 2.5, 'fillOpacity': 0.25}},
                        'circle': {'shapeOptions': {'color': '#9F2241', 'fillColor': '#BC955C', 'weight': 2.5, 'fillOpacity': 0.25}},
                        'marker': True,
                        'circlemarker': False,
                    },
                    edit_options={'edit': True, 'remove': True},
                ).add_to(m)

                plugins.Fullscreen(position='topright', title='Pantalla completa', force_separate_button=True).add_to(m)
                plugins.MeasureControl(position='topleft', primary_length_unit='kilometers', primary_area_unit='sqmeters').add_to(m)
                plugins.MousePosition(position='bottomleft', separator=' | ', empty_string='Fuera del mapa', lng_first=False, num_digits=5, prefix='Coordenadas:').add_to(m)
                
                estilo_acuifero = "background-color: #ffffff; color: #691C32; font-family: 'Segoe UI', sans-serif; font-size: 14px; font-weight: bold; padding: 10px; border-radius: 8px; box-shadow: 0 4px 12px rgba(0,0,0,0.15); border-left: 4px solid #691C32;"
                
                gdf_acuifero_ligero = gpd.GeoDataFrame(geometry=[datos_ac.geometry], crs="EPSG:4326")
                
                capa_acuifero = folium.GeoJson(
                    gdf_acuifero_ligero, name="Límite del Acuífero",
                    style_function=lambda x: {'fillColor': '#3186cc', 'color': '#1a5276', 'weight': 3, 'fillOpacity': 0.10},
                    tooltip=folium.Tooltip(f"Acuífero: {_html.escape(str(nombre_acuifero))}", style=estilo_acuifero, sticky=True, class_name="tooltip-limpio")
                ).add_to(m)

                nodos_capas = []
                geom_acuifero = datos_ac.geometry.buffer(0) if not datos_ac.geometry.is_valid else datos_ac.geometry
                nucleo_acuifero = geom_acuifero.buffer(-0.001)

                with st.spinner("Procesando información espacial..."):
                    for capa_visual in capas_seleccionadas:
                        id_archivo, color_hex, campo_nombre = diccionario_capas[capa_visual]
                        frac_local = obtener_capa_exacta_cache(id_archivo, clave_sel_norm)
                        
                        if frac_local is not None and not frac_local.empty:
                            frac_segura = frac_local.copy()
                            toca_normal = frac_segura.geometry.intersects(geom_acuifero)

                            # ⚡ EXCEPCIÓN: Municipios y Localidades NO se descartan por desfase
                            if capa_visual in ["Municipios", "Localidades"]:
                                mascara_valida = toca_normal
                            else:
                                # ⚡ Se mantiene la regla estricta anti-desfase para el resto de capas
                                es_punto_linea = frac_segura.geometry.geom_type.isin(['Point', 'MultiPoint', 'LineString', 'MultiLineString'])
                                toca_nucleo = frac_segura.geometry.intersects(nucleo_acuifero)
                                mascara_valida = (es_punto_linea & toca_normal) | (~es_punto_linea & toca_nucleo)

                            frac_segura = frac_segura[mascara_valida].copy()
                            if frac_segura.empty:
                                continue 

                            col_nombre_final = campo_nombre
                            if col_nombre_final not in frac_segura.columns:
                                cols_upper = [c.upper() for c in frac_segura.columns]
                                for candidato in ['NOMGEO', 'NOM_LOC', 'NOMBRE', 'LOC']:
                                    if candidato in cols_upper:
                                        col_nombre_final = frac_segura.columns[cols_upper.index(candidato)]
                                        break

                            cols = [c for c in frac_segura.columns if c not in ['geometry', 'CLV_TEMP', 'CLV_ACUI']]
                            for c in cols: frac_segura[c] = frac_segura[c].apply(lambda x: limpiar_texto(x) if pd.notna(x) else "")
                            frac_segura[cols] = frac_segura[cols].astype(str)
                            
                            estilo_tooltip = f"background-color: #ffffff; border: 1px solid #e0e0e0; border-left: 4px solid {color_hex}; border-radius: 6px; color: #2c3e50; font-family: 'Segoe UI', sans-serif; font-size: 13px; max-width: 85vw; padding: 10px; box-shadow: 0 4px 8px rgba(0,0,0,0.1);"
                            
                            hijos_de_esta_capa = []
                            agrupado = frac_segura.groupby(col_nombre_final)
                            
                            for nombre_unico, gdf_individual in agrupado:
                                nom_mostrar = str(nombre_unico).strip()
                                
                                # ⚡ 1. Nombre en el árbol de capas: FECHA COMPLETA (DOF) para decretos y acuerdos
                                if capa_visual in ["Vedas", "Acuerdos Generales", "Zonas Reglamentadas", "Zonas de Reserva", "Reglamentos"]:
                                    fecha_dof = ""
                                    if 'FECHA_DOF' in gdf_individual.columns:
                                        val = gdf_individual.iloc[0]['FECHA_DOF']
                                        if pd.notna(val) and str(val).strip() != "":
                                            try: fecha_dof = pd.to_datetime(val).strftime('%d-%m-%Y')
                                            except (ValueError, TypeError): fecha_dof = str(val).strip()[:10] 
                                    nom_mostrar = f"{fecha_dof}" if fecha_dof else "Sin Fecha"
                                else:
                                    if len(nom_mostrar) > 30: nom_mostrar = nom_mostrar[:27] + "..."

                                # ⚡ 2. Texto limpio para el cursor al pasar por el polígono
                                nom_mostrar_esc = _html.escape(str(nom_mostrar))
                                capa_visual_esc = _html.escape(str(capa_visual.upper()))
                                if capa_visual in ["Vedas", "Acuerdos Generales", "Zonas Reglamentadas", "Zonas de Reserva", "Reglamentos"]:
                                    texto_hover = f"<b>{capa_visual_esc}</b><br>Fecha DOF: {nom_mostrar_esc}"
                                else:
                                    texto_hover = f"<b>{capa_visual_esc}</b><br>{nom_mostrar_esc}"

                                # ⚡ 3. Activación selectiva y estilos de capas
                                if capa_visual == "Municipios" and municipio_buscado:
                                    coincide_mun = nombres_coinciden(str(nombre_unico), municipio_buscado)
                                    mostrar_inicial = coincide_mun
                                    if coincide_mun:
                                        estilo_actual = {'fillColor': '#e67e22', 'color': '#d35400', 'weight': 3, 'fillOpacity': 0.50}
                                        resaltado_actual = {'fillColor': '#f39c12', 'color': '#c0392b', 'weight': 4, 'fillOpacity': 0.80}
                                    else:
                                        estilo_actual = {'fillColor': color_hex, 'color': color_hex, 'weight': 2, 'fillOpacity': 0.25}
                                        resaltado_actual = {'fillColor': color_hex, 'color': '#FFD700', 'weight': 3, 'fillOpacity': 0.85}

                                elif capa_visual == "Localidades" and localidad_buscada:
                                    coincide_loc = nombres_coinciden(str(nombre_unico), localidad_buscada)
                                    mostrar_inicial = coincide_loc
                                    if coincide_loc:
                                        estilo_actual = {'fill': True, 'fillColor': '#e67e22', 'fillOpacity': 0.55, 'color': '#9F2241', 'weight': 3.5, 'opacity': 1.0}
                                        resaltado_actual = {'fill': True, 'fillColor': '#f39c12', 'fillOpacity': 0.80, 'color': '#691C32', 'weight': 4.5}
                                    else:
                                        estilo_actual = {'fill': False, 'fillOpacity': 0.0, 'color': '#666666', 'weight': 1.8, 'dashArray': '6, 6', 'opacity': 0.6}
                                        resaltado_actual = {'color': '#2980b9', 'weight': 3.0, 'dashArray': '6, 6', 'fillOpacity': 0.0}

                                else:
                                    mostrar_inicial = True
                                    if capa_visual == "Localidades":
                                        estilo_actual = {'fill': False, 'fillOpacity': 0.0, 'color': '#000000', 'weight': 2.5, 'dashArray': '8, 6', 'opacity': 1.0}
                                        resaltado_actual = {'color': '#2980b9', 'weight': 3.5, 'dashArray': '8, 6', 'fillOpacity': 0.0}
                                    else:
                                        estilo_actual = {'fillColor': color_hex, 'color': color_hex, 'weight': 2, 'fillOpacity': 0.35}
                                        resaltado_actual = {'fillColor': color_hex, 'color': '#FFD700', 'weight': 3, 'fillOpacity': 0.85}

                                capa_individual = folium.GeoJson(
                                    data=gdf_individual.__geo_interface__, 
                                    name=nom_mostrar,
                                    show=mostrar_inicial,
                                    style_function=lambda feature, est=estilo_actual: est,
                                    highlight_function=lambda x, res=resaltado_actual: res,
                                    tooltip=folium.Tooltip(texto_hover, style=estilo_tooltip, sticky=True, class_name="tooltip-limpio")
                                ).add_to(m)
                                
                                hijos_de_esta_capa.append({"label": f"{nom_mostrar_esc}", "layer": capa_individual})
                                
                            if hijos_de_esta_capa:
                                hijos_de_esta_capa = sorted(hijos_de_esta_capa, key=lambda x: x["label"])
                                colapsar_nodo = False if (
                                    (capa_visual == "Municipios" and municipio_buscado) or 
                                    (capa_visual == "Localidades" and localidad_buscada)
                                ) else True
                                
                                nodos_capas.append({
                                    "label": f"<span style='color: #691C32; font-weight: bold;'>{capa_visual.upper()}</span>",
                                    "select_all_checkbox": "<span style='font-size: 0.9em; color: #2980b9;'>Seleccionar todo</span>", 
                                    "collapsed": colapsar_nodo,
                                    "children": hijos_de_esta_capa
                                })

                arbol_base = {
                    "label": "<b>MAPAS DE FONDO</b>",
                    "children": [
                        {"label": "Neutral (defecto)", "layer": mapa_neutral},
                        {"label": "OpenStreetMap", "layer": mapa_osm},
                        {"label": "Estándar (ESRI)", "layer": mapa_estandar},
                        {"label": "Satélite (ESRI)", "layer": mapa_satelite},
                        {"label": "Topográfico (ESRI)", "layer": mapa_topo},
                        {"label": "Terreno (ESRI)", "layer": mapa_terreno},
                        {"label": "Océanos (ESRI)", "layer": mapa_oceanos},
                        {"label": "Gris Oscuro (ESRI)", "layer": mapa_oscuro},
                        {"label": "Google Satelital gris 35%", "layer": mapa_topo_gris}
                    ]
                }
                capas_usuario = st.session_state.get("sig_capas_usuario", [])
                nodos_usuario = []
                capas_usuario_hd = []
                for cu in capas_usuario:
                    cu_nom = str(cu.get("nombre", "Capa cargada"))
                    cu_col = str(cu.get("color", "#9f2241"))
                    cu_op = float(cu.get("opacidad", 0.25))
                    cu_tipo = str(cu.get("tipo_geom", "mixed"))
                    cu_gjson = cu.get("geojson") or {}
                    peso_linea = 3.2 if cu_tipo == "line" else 2.2
                    capa_usr = folium.GeoJson(
                        cu_gjson,
                        name=cu_nom,
                        show=True,
                        style_function=lambda _feat, c=cu_col, op=cu_op, w=peso_linea: {
                            "color": c,
                            "fillColor": c,
                            "weight": w,
                            "opacity": 0.95,
                            "fillOpacity": op,
                        },
                        marker=folium.CircleMarker(
                            radius=6,
                            weight=2,
                            color=cu_col,
                            fill=True,
                            fill_color=cu_col,
                            fill_opacity=max(0.55, cu_op),
                        ),
                        tooltip=_html.escape(cu_nom),
                    ).add_to(m)
                    nodos_usuario.append(
                        {"label": f"<span style='color: {_html.escape(cu_col)}; font-weight: bold;'>{_html.escape(cu_nom)}</span>", "layer": capa_usr}
                    )
                    capas_usuario_hd.append(
                        {
                            "id": cu.get("id", cu_nom),
                            "nombre": cu_nom,
                            "color": cu_col,
                            "opacidad": cu_op,
                            "tipo_geom": cu_tipo,
                        }
                    )

                extra_arbol_usr = [{"label": "<b>CAPAS CARGADAS (USUARIO)</b>", "children": nodos_usuario}] if nodos_usuario else []
                arbol_overlays = {
                    "label": "<b>INFORMACIÓN VECTORIAL</b>",
                    "children": [
                        {"label": "<span style='color: #691C32; font-weight: bold;'>LÍMITE DEL ACUÍFERO</span>", "layer": capa_acuifero},
                        {"label": "<span style='color: #9F2241; font-weight: bold;'>DIBUJOS SIG</span>", "layer": fg_dibujos},
                    ] + extra_arbol_usr + nodos_capas
                }

                plugins.TreeLayerControl(base_tree=arbol_base, overlay_tree=arbol_overlays, closed_symbol='▶', opened_symbol='▼').add_to(m)
                
                slot_switch = st.empty()
                mostrar_todos_los_nombres = False
                marcadores_hd = []
                if marcadores:
                    with slot_switch.container():
                        c_switch, _ = st.columns([0.45, 0.55])
                        with c_switch:
                            mostrar_todos_los_nombres = st.toggle("🏷️ Mostrar todos los nombres", value=False, key=f"toggle_pts_{clave_sel_norm}")

                    for pt in marcadores:
                        nom_pt = pt.get('nombre', 'Punto')
                        tipo_pt = pt.get('tipo', nom_pt)
                        nom_pt_h, tipo_pt_h = _html.escape(str(nom_pt)), _html.escape(str(tipo_pt))
                        html_texto = f"""<div style="font-family: 'Segoe UI', sans-serif; min-width: 140px;"><h4 style="margin: 0 0 4px 0; color: #691C32; font-size: 13px; border-bottom: 1px solid #ccc; padding-bottom: 2px;">{nom_pt_h}</h4><div style="font-size: 11px; color: #333; line-height: 1.4;"><b>Tipo:</b> {tipo_pt_h}<br><b>Lat:</b> {pt['lat']:.5f}<br><b>Lon:</b> {pt['lon']:.5f}</div></div>"""
                        marcador = folium.Marker([pt['lat'], pt['lon']], icon=obtener_icono_infraestructura(tipo_pt, pt.get('color_hex'), colores_infra))
                        marcador.add_child(folium.Popup(html_texto, max_width=300, auto_close=False, close_on_click=False))
                        if mostrar_todos_los_nombres:
                            marcador.add_child(folium.Tooltip(f"<span style='font-family: Arial, sans-serif; font-size: 13px; font-weight: bold; color: #000000;'>{nom_pt_h}</span>", permanent=True, direction="top", offset=(0, -10), class_name="etiqueta-sin-fondo", style="background: transparent; border: none; box-shadow: none;"))
                        marcador.add_to(m)

                        tipo_canon_hd = clasificar_tipo_infraestructura(tipo_pt)
                        forma_hd = "Tanque" if tipo_canon_hd.startswith("Tanque") else ("PTAR" if tipo_canon_hd.startswith("PTAR") else "Pozo")
                        marcadores_hd.append({
                            "lat": float(pt['lat']),
                            "lon": float(pt['lon']),
                            "nombre": str(nom_pt),
                            "tipo_canon": tipo_canon_hd,
                            "forma": forma_hd,
                            "color": resolver_color_infra(tipo_pt, colores_infra, pt.get('color_hex')),
                        })

                area_km2_val = st.session_state.get("area_total_sig")
                area_txt = f"{float(area_km2_val):,.1f} km²" if area_km2_val is not None else "S/D"
                dma_txt = f"{resumen_dma['val_dma']:,.2f} hm³" if resumen_dma.get("tiene_balance") else "S/D"
                capas_hd = [
                    {
                        "label": c_nom,
                        "color": diccionario_capas[c_nom][1],
                        "stroke": "#000000" if c_nom == "Localidades" else diccionario_capas[c_nom][1],
                    }
                    for c_nom in capas_seleccionadas
                    if c_nom in diccionario_capas
                ]
                meta_hd_cfg = {
                    "clave": clave_sel_norm,
                    "nombre": str(nombre_acuifero),
                    "estado": str(estado_sel or ""),
                    "areaTxt": area_txt,
                    "zonaDisp": f"Zona {dato_zona_disp}" if str(dato_zona_disp).lower() not in ["sin información", "nan", ""] else "Sin información",
                    "dmaTxt": dma_txt,
                    "mostrarNombres": bool(mostrar_todos_los_nombres),
                    "marcadores": marcadores_hd,
                    "capas": capas_hd,
                    "capasUsuario": capas_usuario_hd,
                }
                m.add_child(ControlHerramientasSIG(draw_ctrl.get_name(), fg_dibujos.get_name(), limites_acuifero, meta_hd_cfg))

                estado_mapa_hash = hashlib.md5(
                    json.dumps(
                        {
                            "clave": clave_sel_norm,
                            "marcadores": marcadores,
                            "nombres": bool(mostrar_todos_los_nombres),
                            "colores": colores_infra,
                            "capas": list(capas_seleccionadas),
                            "capas_usr": [
                                {"id": c.get("id"), "c": c.get("color"), "o": c.get("opacidad"), "n": c.get("nombre")}
                                for c in capas_usuario
                            ],
                            "mun": municipio_buscado,
                            "loc": localidad_buscada,
                        },
                        sort_keys=True,
                        ensure_ascii=False,
                    ).encode("utf-8")
                ).hexdigest()[:12]
                llave_dinamica = f"visor_mapa_{clave_sel_norm}_{estado_mapa_hash}"

                st_folium(
                    m, 
                    width="stretch", 
                    height=600, 
                    returned_objects=[], 
                    key=llave_dinamica
                )

            except Exception as e_mapa:
                logger.exception("Error renderizando mapa en Visor y Descargas")
                st.error(f"🚨 Ocurrió un error al renderizar el mapa: {_html.escape(str(e_mapa))}")

        with tab_geo:
            if file_id_geo:
                geo_key = f"geo_bytes_{file_id_geo}"
                geo_err_key = f"geo_err_{file_id_geo}"
                bytes_img = st.session_state.get(geo_key)
                url_vista = f"https://drive.google.com/file/d/{file_id_geo}/view"
                if bytes_img:
                    st.image(
                        bytes_img,
                        caption=f"Mapa Geológico Oficial - Acuífero {clave_sel} ({nombre_acuifero})",
                        width="stretch",
                    )
                elif st.session_state.get(geo_err_key):
                    st.warning("No fue posible renderizar la previsualización directa debido a las directivas de seguridad de Google Drive.")
                    st.link_button("🔗 Abrir Mapa en Google Drive", url=url_vista, width="stretch")
                else:
                    st.info("ℹ️ El mapa geológico oficial se descarga bajo demanda desde el repositorio de CONAGUA.")
                    c_g1, c_g2 = st.columns(2)
                    if c_g1.button("🖼️ Cargar Mapa Geológico Oficial", type="primary", width="stretch", key=f"btn_cargar_geo_tab_{clave_sel_norm}"):
                        with st.spinner("Descargando mapa geológico oficial..."):
                            datos_dl = descargar_imagen_drive_bytes(file_id_geo)
                        if datos_dl:
                            st.session_state[geo_key] = datos_dl
                        else:
                            st.session_state[geo_err_key] = True
                        try:
                            st.rerun(scope="fragment")
                        except TypeError:
                            st.rerun()
                    c_g2.link_button("🔗 Abrir Mapa en Google Drive", url=url_vista, width="stretch")
            else:
                st.info("📂 Mapa geológico estático próximamente disponible para este acuífero.")

    renderizar_modulo_mapa(
        datos_ac=datos_ac,
        nombre_acuifero=nombre_acuifero,
        estado_sel=estado_seleccionado,
        capas_seleccionadas=capas_seleccionadas,
        diccionario_capas=diccionario_capas,
        file_id_geo=file_id_geo,
        marcadores=st.session_state.get("lista_marcadores", []),
        colores_infra=st.session_state.get("sig_colores_infra", COLORES_INFRA_DEFAULT),
        dato_zona_disp=dato_zona_disp,
        resumen_dma=resumen_dma,
    )

    st.divider()

    # =======================================================
    # 🗂️ PESTAÑAS DE DATOS
    # =======================================================
    @st.fragment
    def renderizar_pestanas_datos(clave_acuifero, datos_ac, dato_zona_disp, df_resumen, vol_total, repda_encontrado, parrafo_vol_ia, conteo_usos, total_aprov, parrafo_aprov_ia, resumen_dma, parrafo_dma_ia):
        st.header("📊 Información Técnica y Documental")
    
        tab_legal, tab_entorno, tab_usos, tab_dma = st.tabs([
            "🏛️ Ficha Administrativa", "🌍 Entorno Socioambiental", "💧 Usos y Extracciones", "⚖️ Balance (DMA)"
        ])
    
        with tab_legal:
            with st.expander("📍 Límites Oficiales del Acuífero", expanded=True):
                nombres_limites, fechas_limites = datos_ac.get('excel_LIM_NOM'), datos_ac.get('excel_LIM_FECHA')
                if pd.notna(nombres_limites) and str(nombres_limites).strip() != "":
                    mostrar_pares_en_parrafo("Acuerdo de Límites", nombres_limites, fechas_limites, prefijo_extra="DOF: ", es_fecha=True)
                else: st.info("Información de límites en proceso de validación o no disponible.")
                if st.button(" Ver Catálogo de Vértices de la Poligonal", type="secondary", key="btn_vert"): modal_vertices(clave_acuifero)
    
            with st.expander("⚖️ Decretos de Veda", expanded=True):
                nombres_vedas, fechas_vedas = datos_ac.get('vedas_NOM_OFI'), datos_ac.get('vedas_FECHA_DOF')
                if pd.notna(nombres_vedas) and str(nombres_vedas).strip() != "" and str(nombres_vedas) != "nan":
                    mostrar_pares_vertical("Decretos Registrados", nombres_vedas, fechas_vedas)
                else: st.info("No se encontraron Decretos de Veda registrados para este acuífero.")
    
            with st.expander("📜 Acuerdos Generales y Regulaciones", expanded=True):
                nombres_acuerdos = datos_ac.get('acuerdos_generales_NOM_OFI')
                if pd.notna(nombres_acuerdos) and str(nombres_acuerdos).strip() != "" and str(nombres_acuerdos) != "nan":
                    mostrar_pares_vertical("Acuerdos Generales (Capa SIG)", nombres_acuerdos, datos_ac.get('acuerdos_generales_FECHA_DOF'))
                else: st.write("**Acuerdos Generales:** Sin información")
                st.divider()
                mostrar_pares_en_parrafo("Zonas Reglamentadas", datos_ac.get('zonas_reglamentadas_NOM_OFI'), datos_ac.get('zonas_reglamentadas_FECHA_DOF'), "DOF: ", True)
                mostrar_pares_en_parrafo("Zonas de Reserva", datos_ac.get('zonas_reserva_NOM_OFI'), datos_ac.get('zonas_reserva_FECHA_DOF'), "DOF: ", True)
                mostrar_pares_en_parrafo("Reglamentos", datos_ac.get('reglamentos_NOM_OFI'), datos_ac.get('reglamentos_FECHA_DOF'), "DOF: ", True)
    
            with st.expander("🏛️ Administración y Organismos", expanded=True):
                def formato_nombres(valor, proteger_primera=False):
                    texto_limpio = limpiar_texto(valor)
                    if texto_limpio is None: return None
                    if proteger_primera:
                        partes = texto_limpio.split(" ", 1)
                        return f"{partes[0].upper()} {partes[1].title()}" if len(partes) > 1 else texto_limpio.upper()
                    return texto_limpio.title()
    
                mostrar_dato("Organismo de Cuenca (Región Adm.)", formato_nombres(datos_ac.get('REGION_ADM'), proteger_primera=True))
                unidad_adm = str(datos_ac.get('UNIDAD_ADM')).strip()
                mostrar_dato("Dirección Local", formato_nombres(unidad_adm, proteger_primera=True) if unidad_adm.upper().startswith("DL") else None)
                mostrar_desde_fraccion_en_linea("Consejo de Cuenca", clave_acuifero, "consejos_cuenca", "NOMCONSEJC", "FECHA_INST", "Instalado: ", True)
                mostrar_pares_en_parrafo("COTAS", datos_ac.get('cotas_nom_cotas'), datos_ac.get('cotas_fecha_inst'), "Fecha: ", True)
                st.write(f"**Zona de Disponibilidad:** {dato_zona_disp}")
    
        with tab_entorno:
            with st.expander("📍 División Municipal", expanded=True):
                mostrar_municipios_agrupados_y_condicion(clave_acuifero, datos_ac.get('municipios_TOTAL'), datos_ac.get('municipios_PARCIAL'))
            with st.expander("🌿 Medio Ambiente", expanded=True):
                mostrar_desde_fraccion_vertical("Áreas Naturales Protegidas Federales", clave_acuifero, "anp_federal", "NOMBRE", "PRIM_DEC", "DOF: ")
                mostrar_desde_fraccion_vertical("Áreas Naturales Protegidas Estatales", clave_acuifero, "anp_estatal", "NOMBRE", "ULT_DEC", "Últ. Dec: ")
                mostrar_desde_fraccion_vertical("Sitios RAMSAR", clave_acuifero, "ramsar", "RAMSAR", "FECHA", "Fecha: ")
            with st.expander("🌾 Uso Agrícola", expanded=True):
                mostrar_pares_en_parrafo("Distritos de Riego", datos_ac.get('distritos_riego_FIRST_NOMB'), datos_ac.get('distritos_riego_DISTID'))
                mostrar_dato("Unidades de Riego", datos_ac.get('unidades_riego_rha'))
    
        with tab_usos:
            st.subheader("📊 Resumen de Bombeo (REPDA)")
            if not df_resumen.empty:
                st.dataframe(df_resumen.style.format({"Volumen (hm³/año)": "{:.1f}", "Porcentaje (%)": "{:.1f}%"}), width="stretch", hide_index=True)
                st.metric("Volumen Total Concesionado (hm³/año)", f"{vol_total:.1f}")
                st.info(parrafo_vol_ia)
            elif repda_encontrado:
                st.metric("Volumen Total Concesionado (hm³/año)", f"{vol_total:.1f}")
                st.info(f"Acuífero registrado en el archivo REPDA con {vol_total:.1f} hm³/año de volumen concesionado.")
            else:
                st.warning(f"No se encontró la clave {clave_acuifero} en el archivo REPDA.")
            st.divider()
            st.subheader("💧 Conteo de Aprovechamientos")
            if not conteo_usos.empty:
                st.dataframe(conteo_usos.style.format({"Porcentaje (%)": "{:.1f}%"}), width="stretch", hide_index=True)
                st.metric("Total de Aprovechamientos Registrados", f"{total_aprov:,}")
                st.info(parrafo_aprov_ia)
            else: st.warning("No se encontraron registros de aprovechamientos.")
    
        with tab_dma:
            st.subheader("Balance de Aguas Subterráneas y Cálculo de la DMA")
            st.caption("Valores de flujo y almacenamiento extraídos directamente de los Parquet")
    
            df_bal_ent_global = get_df_bal_ent()
            df_bal_sal_global = get_df_bal_sal()
            df_bal_alm_data = get_df_bal_alm()
    
            bal_ent = df_bal_ent_global[df_bal_ent_global['CLV_ACUI'] == clave_acuifero] if df_bal_ent_global is not None else pd.DataFrame()
            bal_sal = df_bal_sal_global[df_bal_sal_global['CLV_ACUI'] == clave_acuifero] if df_bal_sal_global is not None else pd.DataFrame()
            bal_alm = df_bal_alm_data[df_bal_alm_data['CLV_ACUI'] == clave_acuifero] if df_bal_alm_data is not None else pd.DataFrame()
    
            st.markdown("#### 📥 Entradas")
            filas_ent = [
                {"Concepto": "Recarga vertical (Rv)", "Volumen (hm³)": buscar_valor(bal_ent, "Rv")},
                {"Concepto": "Retornos por riego (Rr)", "Volumen (hm³)": buscar_valor(bal_ent, "Rr")},
                {"Concepto": "Entrada horizontal subterránea (Eh)", "Volumen (hm³)": buscar_valor(bal_ent, "Eh")},
                {"Concepto": "Entrada horizontal salobre (Ehs)", "Volumen (hm³)": buscar_valor(bal_ent, "Ehs")},
                {"Concepto": "Recarga inducida (Ri)", "Volumen (hm³)": buscar_valor(bal_ent, "Ri")},
            ]
            if not bal_ent.empty and "CONCEPTO" in bal_ent.columns:
                etiquetas_extra_ent = {
                    "RC": "Recarga por canales / cauces (Rc)",
                    "RAP": "Recarga por almacenamiento / presas (Rap)",
                    "RA": "Recarga artificial (Ra)",
                    "RI (RE)": "Recarga inducida / excedentes (Ri / Re)",
                    "EHD": "Entrada horizontal profunda (Ehd)",
                }
                base_ent = {"RV", "RR", "EH", "EHS", "RI", "R", "TOTAL"}
                for _, row_e in bal_ent.iterrows():
                    c_raw = str(row_e.get("CONCEPTO", "")).strip()
                    c_up = c_raw.upper()
                    if not c_up or c_up in base_ent or "TOTAL" in c_up:
                        continue
                    val_num = pd.to_numeric(row_e.get("VOLUMEN_hm3"), errors="coerce")
                    if pd.notna(val_num) and float(val_num) != 0.0:
                        filas_ent.append({
                            "Concepto": etiquetas_extra_ent.get(c_up, f"Otro concepto ({c_raw})"),
                            "Volumen (hm³)": float(val_num),
                        })
            st.dataframe(pd.DataFrame(filas_ent).style.format({"Volumen (hm³)": "{:,.1f}"}), width="stretch", hide_index=True)
            if st.button("🔎 Ver tabla de cálculo: Entrada horizontal subterránea (Eh)", type="secondary", key="btn_eh"): modal_tablas_calculo(clave_acuifero, "Eh")
    
            st.markdown("#### 📤 Salidas")
            filas_sal = [
                {"Concepto": "Bombeo (B)", "Volumen (hm³)": buscar_valor(bal_sal, "B")},
                {"Concepto": "Salida horizontal subterránea (Sh)", "Volumen (hm³)": buscar_valor(bal_sal, "Sh")},
                {"Concepto": "Salida horizontal por bombeo (Ssb)", "Volumen (hm³)": buscar_valor(bal_sal, "Ssb")},
                {"Concepto": "Evapotranspiración Real (ETR)", "Volumen (hm³)": buscar_valor(bal_sal, "ETR")},
                {"Concepto": "Flujo base (Dfb)", "Volumen (hm³)": buscar_valor(bal_sal, "Dfb") or buscar_valor(bal_sal, "Fb")},
                {"Concepto": "Descarga de manantiales (Dm)", "Volumen (hm³)": buscar_valor(bal_sal, "Dm")},
            ]
            if not bal_sal.empty and "CONCEPTO" in bal_sal.columns:
                etiquetas_extra_sal = {
                    "DC": "Descarga de drenes / canales (Dc)",
                }
                base_sal = {"B", "SH", "SSB", "ETR", "DFB", "FB", "DM", "S", "TOTAL"}
                for _, row_s in bal_sal.iterrows():
                    c_raw = str(row_s.get("CONCEPTO", "")).strip()
                    c_up = c_raw.upper()
                    if not c_up or c_up in base_sal or "TOTAL" in c_up:
                        continue
                    val_num = pd.to_numeric(row_s.get("VOLUMEN_hm3"), errors="coerce")
                    if pd.notna(val_num) and float(val_num) != 0.0:
                        filas_sal.append({
                            "Concepto": etiquetas_extra_sal.get(c_up, f"Otro concepto ({c_raw})"),
                            "Volumen (hm³)": float(val_num),
                        })
            st.dataframe(pd.DataFrame(filas_sal).style.format({"Volumen (hm³)": "{:,.1f}"}), width="stretch", hide_index=True)
            
            col_s1, col_s2 = st.columns(2)
            with col_s1:
                if st.button("🔎 Ver tabla de cálculo: Salida horizontal subterránea (Sh)", type="secondary", key="btn_sh"): modal_tablas_calculo(clave_acuifero, "Sh")
            with col_s2:
                if st.button("🔎 Ver tabla de cálculo: Evapotranspiración Real (ETR)", type="secondary", key="btn_etr"): modal_tablas_calculo(clave_acuifero, "ETR")
    
            st.markdown("#### 🧊 Cambio de almacenamiento ΔV(S)")
            st.dataframe(pd.DataFrame([{"Concepto": "ΔV(S)", "Volumen (hm³)": buscar_valor(bal_alm, "ΔV") or buscar_valor(bal_alm, "V(S)")}]).style.format({"Volumen (hm³)": "{:,.1f}"}), width="stretch", hide_index=True)
            if st.button("🔎 Ver tabla de cálculo: Cambio de Almacenamiento ΔV(S)", type="secondary", key="btn_dvs"): modal_tablas_calculo(clave_acuifero, "ΔV(S)")
    
            v_r_total = resumen_dma["v_r_total"]
            v_dnc_total = resumen_dma["v_dnc_total"]
            v_veas = resumen_dma["v_veas"]
            val_dma = resumen_dma["val_dma"]
    
            st.markdown("#### 🧮 Cálculo de la DMA")
            st.dataframe(pd.DataFrame([
                {"Concepto": "Recarga total (R)", "Volumen (hm³)": f"{round(v_r_total, 1):,.1f}"},
                {"Concepto": "Descarga natural comprometida (DNC)", "Volumen (hm³)": f"{round(v_dnc_total, 1):,.1f}"},
                {"Concepto": "Volumen de extracción (VEAS)", "Volumen (hm³)": f"{v_veas:,.6f}"}
            ]), width="stretch", hide_index=True)
            st.divider()
            st.metric(label="Disponibilidad Media Anual (DMA)", value=f"{val_dma:,.6f} hm³")
            st.info(parrafo_dma_ia)

    renderizar_pestanas_datos(
        clave_acuifero=clave_acuifero,
        datos_ac=datos_ac,
        dato_zona_disp=dato_zona_disp,
        df_resumen=df_resumen,
        vol_total=vol_total,
        repda_encontrado=repda_encontrado,
        parrafo_vol_ia=parrafo_vol_ia,
        conteo_usos=conteo_usos,
        total_aprov=total_aprov,
        parrafo_aprov_ia=parrafo_aprov_ia,
        resumen_dma=resumen_dma,
        parrafo_dma_ia=parrafo_dma_ia
    )
    
    def renderizar_boton_ia_flotante(c_ac, n_ac, edo_sel, d_ac, p_vol, p_aprov, p_dma, df_res, c_usos, d_zona):
        col_vacia, col_flotante = st.columns([0.99, 0.01])
        with col_flotante:
            st.markdown('<span id="marcador-ia-flotante"></span>', unsafe_allow_html=True)
            if st.button("✨", type="primary", key=f"btn_ia_{c_ac}"):
                contexto_global_str = construir_contexto_completo(
                    clave_ac=c_ac, nombre_ac=n_ac, estado=edo_sel,
                    datos_ac=d_ac, parrafo_vol=p_vol, parrafo_aprov=p_aprov,
                    parrafo_dma=p_dma, df_resumen=df_res, conteo_usos=c_usos,
                    df_bal_ent=get_df_bal_ent(), df_bal_sal=get_df_bal_sal(), df_bal_alm=get_df_bal_alm(),
                    df_verts=get_df_vertices(), df_flujo_ent=get_df_flujo_ent(), df_flujo_sal=get_df_flujo_sal(),
                    df_etr=get_df_etr(), df_alm=get_df_almacenamiento(), dato_zona_disp=d_zona
                )
                modal_chat_local(c_ac, n_ac, contexto_global_str)

        st.markdown(
            """
            <style>
            div[data-testid="stColumn"]:has(#marcador-ia-flotante) {
                position: fixed !important;
                bottom: 70px !important;
                right: 30px !important;
                width: 60px !important;
                height: 60px !important;
                z-index: 999999 !important;
            }
            div[data-testid="stColumn"]:has(#marcador-ia-flotante) button {
                width: 60px !important;
                height: 60px !important;
                min-width: 60px !important;
                min-height: 60px !important;
                border-radius: 50% !important;
                background-color: #9F2241 !important;
                color: white !important;
                padding: 0 !important;
                margin: 0 !important;
                border: none !important;
                box-shadow: 0px 6px 15px rgba(0,0,0,0.3) !important;
                display: flex !important;
                align-items: center !important;
                justify-content: center !important;
                transition: transform 0.2s ease, background-color 0.2s ease !important;
            }
            div[data-testid="stColumn"]:has(#marcador-ia-flotante) button:hover {
                transform: scale(1.15) !important;
                background-color: #691C32 !important;
            }
            div[data-testid="stColumn"]:has(#marcador-ia-flotante) button p {
                font-size: 28px !important;
                line-height: 1 !important;
                margin: 0 !important;
                padding: 0 !important;
            }
            </style>
            """,
            unsafe_allow_html=True
        )

    renderizar_boton_ia_flotante(
        clave_acuifero, nombre_acuifero, estado_seleccionado, datos_ac,
        parrafo_vol_ia, parrafo_aprov_ia, parrafo_dma_ia, df_resumen, conteo_usos, dato_zona_disp
    )
