# -*- coding: utf-8 -*-
"""
Reempaqueta GeoParquets nacionales SGM (litología y estructuras) ordenados espacialmente
con código Morton (Z-order), múltiples row groups y columnas estadísticas _bbox_* para
habilitar poda de lectura (predicate pushdown / row-group pruning) en PyArrow.
"""

from pathlib import Path
import os
import sys

import geopandas as gpd
import numpy as np
import pyarrow.parquet as pq


def _codigo_morton_2d(xs: np.ndarray, ys: np.ndarray, bits: int = 10) -> np.ndarray:
    """Calcula clave Z-order entera de 20 bits sobre centroides normalizados [0, 2^bits - 1]."""
    max_val = (1 << bits) - 1
    x_min, x_max = float(np.nanmin(xs)), float(np.nanmax(xs))
    y_min, y_max = float(np.nanmin(ys)), float(np.nanmax(ys))
    span_x = max(x_max - x_min, 1e-9)
    span_y = max(y_max - y_min, 1e-9)

    ix = np.clip(np.round(((xs - x_min) / span_x) * max_val), 0, max_val).astype(np.uint32)
    iy = np.clip(np.round(((ys - y_min) / span_y) * max_val), 0, max_val).astype(np.uint32)

    z = np.zeros(len(xs), dtype=np.uint32)
    for b in range(bits):
        z |= ((ix >> b) & 1) << (2 * b)
        z |= ((iy >> b) & 1) << (2 * b + 1)
    return z


def reempaquetar_geoparquet_espacial(ruta_pq: Path, row_group_size: int = 1024) -> dict:
    """Ordena espacialmente `ruta_pq`, añade columnas _bbox_* y reescribe en múltiples row groups."""
    ruta_pq = Path(ruta_pq)
    if not ruta_pq.exists():
        raise FileNotFoundError(f"No existe {ruta_pq}")

    gdf = gpd.read_parquet(ruta_pq)
    n_orig = len(gdf)
    if n_orig == 0:
        return {"archivo": ruta_pq.name, "filas": 0, "row_groups": 0}

    # Conservar únicamente columnas de negocio + geometry antes de recalcular _bbox_*
    cols_negocio = [c for c in gdf.columns if c not in ("_bbox_xmin", "_bbox_ymin", "_bbox_xmax", "_bbox_ymax")]
    gdf = gdf[cols_negocio].copy()

    bounds = gdf.geometry.bounds
    eps = 1e-4  # holgura conservadora contra redondeo float32
    gdf["_bbox_xmin"] = (bounds["minx"].to_numpy(dtype=np.float64) - eps).astype(np.float32)
    gdf["_bbox_ymin"] = (bounds["miny"].to_numpy(dtype=np.float64) - eps).astype(np.float32)
    gdf["_bbox_xmax"] = (bounds["maxx"].to_numpy(dtype=np.float64) + eps).astype(np.float32)
    gdf["_bbox_ymax"] = (bounds["maxy"].to_numpy(dtype=np.float64) + eps).astype(np.float32)

    cx = 0.5 * (bounds["minx"].to_numpy(dtype=np.float64) + bounds["maxx"].to_numpy(dtype=np.float64))
    cy = 0.5 * (bounds["miny"].to_numpy(dtype=np.float64) + bounds["maxy"].to_numpy(dtype=np.float64))
    cx = np.where(np.isfinite(cx), cx, 0.0)
    cy = np.where(np.isfinite(cy), cy, 0.0)
    morton = _codigo_morton_2d(cx, cy)

    orden = np.argsort(morton, kind="mergesort")
    gdf_ord = gdf.iloc[orden].reset_index(drop=True)

    ruta_tmp = ruta_pq.with_suffix(".tmp_repack.parquet")
    gdf_ord.to_parquet(
        ruta_tmp,
        index=False,
        compression="zstd",
        row_group_size=row_group_size,
    )

    pf_new = pq.ParquetFile(ruta_tmp)
    if pf_new.metadata.num_rows != n_orig:
        ruta_tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Conteo inconsistente al reempaquetar {ruta_pq.name}: {pf_new.metadata.num_rows} != {n_orig}")

    del pf_new
    os.replace(ruta_tmp, ruta_pq)
    pf_final = pq.ParquetFile(ruta_pq)
    return {
        "archivo": ruta_pq.name,
        "filas": pf_final.metadata.num_rows,
        "row_groups": pf_final.num_row_groups,
        "size_mb": round(ruta_pq.stat().st_size / 1e6, 2),
    }


def main():
    carpeta_geo = Path(__file__).resolve().parent.parent / "data" / "geologia"
    objetivos = [
        carpeta_geo / "Litologia_Nacional_SGM.parquet",
        carpeta_geo / "Estructuras_Nacional_SGM.parquet",
    ]
    for ruta in objetivos:
        if ruta.exists():
            info = reempaquetar_geoparquet_espacial(ruta, row_group_size=1024)
            print(info)


if __name__ == "__main__":
    sys.exit(main() or 0)
