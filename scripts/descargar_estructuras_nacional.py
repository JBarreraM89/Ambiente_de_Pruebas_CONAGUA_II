# -*- coding: utf-8 -*-
"""
Script CLI de Descarga Masiva del Continuo Nacional de Estructuras 1:50,000 del SGM.
Conserva el 100% de los campos y atributos oficiales del SGM en el GeoParquet.
"""

import os
import sys
import time
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
from shapely.geometry import LineString, MultiLineString

DIRECTORIO_RAIZ = Path(__file__).resolve().parent.parent
CARPETA_SALIDA = DIRECTORIO_RAIZ / "data" / "geologia"
CARPETA_SALIDA.mkdir(parents=True, exist_ok=True)
RUTA_PARQUET_FINAL = CARPETA_SALIDA / "Estructuras_Nacional_SGM.parquet"

URL_SERVICIO_SGM = "https://portal.sgm.gob.mx/arcgis/rest/services/SGM/SUNGeologiaContinuoMineDatosEs/MapServer/5/query"
URL_META_SGM = "https://portal.sgm.gob.mx/arcgis/rest/services/SGM/SUNGeologiaContinuoMineDatosEs/MapServer/5"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://www.sgm.gob.mx/GeoInfoMexGobMx/",
}


def esri_geom_a_shapely(geom_dict):
    """Convierte geometrías nativas de ESRI (paths) a geometrías Shapely válidas."""
    if not geom_dict:
        return None
    paths = [p for p in (geom_dict.get("paths") or []) if len(p) >= 2]
    if len(paths) == 1:
        return LineString(paths[0])
    if len(paths) > 1:
        return MultiLineString([LineString(p) for p in paths])
    return None


def _parse_features(data):
    """Convierte respuesta ArcGIS REST validando que no exista bloque `error`."""
    if not isinstance(data, dict) or data.get("error"):
        return None
    feats = data.get("features") or []
    if not feats:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    if "geometry" in feats[0] and isinstance(feats[0].get("geometry"), dict) and "paths" in feats[0]["geometry"]:
        records, geoms = [], []
        for f in feats:
            g = esri_geom_a_shapely(f.get("geometry"))
            if g is not None:
                records.append(f.get("attributes", {}))
                geoms.append(g)
        return gpd.GeoDataFrame(records, geometry=geoms, crs="EPSG:4326") if geoms else gpd.GeoDataFrame(geometry=[], crs="EPSG:4326")
    return gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326")


def descargar_capa_nacional_sgm():
    """Descarga paginada determinista del SGM con sesión persistente y verificación íntegra."""
    print("=" * 75)
    print("INICIANDO EXTRACCIÓN DEL CONTINUO NACIONAL DE ESTRUCTURAS 1:50,000 (SGM)")
    print(f"Endpoint oficial: {URL_SERVICIO_SGM}")
    print("=" * 75)

    with requests.Session() as session:
        session.headers.update(HEADERS)

        max_record_count = 1000
        oid_field = "OBJECTID"
        try:
            r_m = session.get(URL_META_SGM, params={"f": "json"}, timeout=25)
            if r_m.status_code == 200:
                meta = r_m.json()
                if not meta.get("error"):
                    max_record_count = max(100, min(2000, int(meta.get("maxRecordCount") or 1000)))
                    oid_field = str(meta.get("objectIdField") or "OBJECTID")
        except Exception:
            pass

        try:
            r_c = session.get(
                URL_SERVICIO_SGM,
                params={"where": "1=1", "returnCountOnly": "true", "f": "json"},
                timeout=25,
            )
            r_c.raise_for_status()
            meta_cnt = r_c.json()
            if meta_cnt.get("error"):
                raise RuntimeError(str(meta_cnt["error"]))
            total = int(meta_cnt.get("count", 0))
        except Exception as e:
            print(f"Error consultando el total: {e}")
            sys.exit(1)

        if total <= 0:
            print("No se pudo obtener el conteo total desde el servidor del SGM.")
            sys.exit(1)

        print(f"Total de fallas registradas: {total:,} elementos (lote={max_record_count}, orden={oid_field}).")
        lotes_gdf = []
        lotes_fallidos = []
        t0 = time.time()

        for offset in range(0, total, max_record_count):
            fin = min(offset + max_record_count, total)
            print(f"Descargando registros {offset:,} a {fin:,} de {total:,}...", end="\r")

            params_query = {
                "where": "1=1",
                "outFields": "*",
                "orderByFields": oid_field,
                "outSR": "4326",
                "f": "geojson",
                "resultOffset": offset,
                "resultRecordCount": max_record_count,
                "returnGeometry": "true",
            }

            descargado = False
            for intento in range(3):
                try:
                    res = session.get(URL_SERVICIO_SGM, params=params_query, timeout=40)
                    if res.status_code == 200:
                        gdf_chunk = _parse_features(res.json())
                        if gdf_chunk is not None:
                            if not gdf_chunk.empty:
                                lotes_gdf.append(gdf_chunk)
                            descargado = True
                            break
                except Exception:
                    pass
                time.sleep(1 + intento)

            if not descargado:
                params_query["f"] = "json"
                try:
                    res = session.get(URL_SERVICIO_SGM, params=params_query, timeout=40)
                    if res.status_code == 200:
                        gdf_chunk = _parse_features(res.json())
                        if gdf_chunk is not None:
                            if not gdf_chunk.empty:
                                lotes_gdf.append(gdf_chunk)
                            descargado = True
                except Exception:
                    pass

            if not descargado:
                lotes_fallidos.append((offset, fin))

    print("\n" + "=" * 75)
    if lotes_fallidos:
        print(f"ERROR: {len(lotes_fallidos)} lote(s) fallaron ({lotes_fallidos[:10]}). No se sobrescribirá {RUTA_PARQUET_FINAL.name}.")
        sys.exit(1)

    if not lotes_gdf:
        print("No se pudieron descargar registros.")
        sys.exit(1)

    gdf_nacional = gpd.GeoDataFrame(pd.concat(lotes_gdf, ignore_index=True), crs="EPSG:4326")
    ruta_tmp = RUTA_PARQUET_FINAL.with_suffix(".tmp.parquet")
    gdf_nacional.to_parquet(ruta_tmp, compression="snappy")
    os.replace(ruta_tmp, RUTA_PARQUET_FINAL)

    peso_mb = RUTA_PARQUET_FINAL.stat().st_size / (1024 * 1024)
    print(f"Guardado en: {RUTA_PARQUET_FINAL.resolve()} ({len(gdf_nacional):,} registros, {peso_mb:.2f} MB en {time.time() - t0:.1f} s)")


if __name__ == "__main__":
    descargar_capa_nacional_sgm()
