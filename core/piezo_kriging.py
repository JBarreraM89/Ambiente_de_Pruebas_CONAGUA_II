# -*- coding: utf-8 -*-
"""
Motor geoestadístico puro (Kriging Ordinario + LOOCV en UTM) para la Red Piezométrica.
"""

import numpy as np
import pandas as pd
import shapely


def _resolver_variograma_pykrige(modelo_param: str):
    """Mapea el nombre de variograma en UI a modelos matemáticamente válidos de OrdinaryKriging."""
    m = str(modelo_param or "")
    if "Lineal" in m:
        return "linear", {}
    if "Esférico" in m:
        return "spherical", {}
    if "Exponencial" in m:
        return "exponential", {}
    if "Gaussiano" in m:
        return "gaussian", {}
    if "Hueco" in m or "hole" in m.lower():
        return "hole-effect", {}
    if "Square root" in m or "Raíz Cuadrada" in m or "Logarítmico" in m:
        return "power", {"exponent": 0.5}
    if "Stable" in m or "Potencial" in m:
        return "power", {"exponent": 1.5}
    return "spherical", {}


def _mascara_puntos_en_geometria(geom, X, Y):
    """Evaluación vectorial exacta de puntos dentro de Polygon/MultiPolygon respetando huecos interiores."""
    shapely.prepare(geom)
    flat_mask = shapely.contains_xy(geom, X.ravel(), Y.ravel())
    return flat_mask.reshape(X.shape)


def resolver_malla_kriging(df_puntos, variable, modelo_param, bounds_limite=None, resolucion=150):
    """Calcula la malla de Kriging Ordinario en coordenadas métricas UTM y devuelve malla WGS84 + variograma."""
    try:
        from pykrige.ok import OrdinaryKriging
        from pyproj import Transformer as _PyprojTr
    except ImportError:
        return None, "Falta instalar 'pykrige' (pip install pykrige)", None, None, None, None, None, None, None, None, None

    if df_puntos is None or df_puntos.empty or variable not in df_puntos.columns:
        return None, "Sin datos válidos de entrada para interpolación.", None, None, None, None, None, None, None, None, None

    df_v = df_puntos[["Longitud", "Latitud", variable]].copy()
    df_v["Longitud"] = pd.to_numeric(df_v["Longitud"], errors="coerce")
    df_v["Latitud"] = pd.to_numeric(df_v["Latitud"], errors="coerce")
    df_v[variable] = pd.to_numeric(df_v[variable], errors="coerce")
    df_v = df_v[
        np.isfinite(df_v["Longitud"])
        & np.isfinite(df_v["Latitud"])
        & np.isfinite(df_v[variable])
        & (df_v["Latitud"] >= -90.0)
        & (df_v["Latitud"] <= 90.0)
        & (df_v["Longitud"] >= -180.0)
        & (df_v["Longitud"] <= 180.0)
    ].copy()
    if df_v.empty:
        return None, "Sin mediciones WGS84 válidas para interpolación.", None, None, None, None, None, None, None, None, None

    # Deduplicar pozos coincidentes promediando su valor para evitar matrices singulares
    df_v["_lon_r"] = df_v["Longitud"].round(6)
    df_v["_lat_r"] = df_v["Latitud"].round(6)
    df_v = df_v.groupby(["_lon_r", "_lat_r"], as_index=False)[variable].mean()
    if len(df_v) < 3:
        return None, "Se requieren al menos 3 pozos con coordenadas distintas para interpolar.", None, None, None, None, None, None, None, None, None

    x_lon = np.asarray(df_v["_lon_r"].values, dtype=np.float64)
    y_lat = np.asarray(df_v["_lat_r"].values, dtype=np.float64)
    z = np.asarray(df_v[variable].values, dtype=np.float64)

    if bounds_limite is not None:
        min_x, min_y, max_x, max_y = bounds_limite
        margen_x = (max_x - min_x) * 0.03
        margen_y = (max_y - min_y) * 0.03
        min_x, max_x = min_x - margen_x, max_x + margen_x
        min_y, max_y = min_y - margen_y, max_y + margen_y
    else:
        margen_x = max(0.01, (x_lon.max() - x_lon.min()) * 0.15)
        margen_y = max(0.01, (y_lat.max() - y_lat.min()) * 0.15)
        min_x, max_x = x_lon.min() - margen_x, x_lon.max() + margen_x
        min_y, max_y = y_lat.min() - margen_y, y_lat.max() + margen_y

    grid_x = np.linspace(min_x, max_x, resolucion, dtype=np.float64)
    grid_y = np.linspace(min_y, max_y, resolucion, dtype=np.float64)
    X, Y = np.meshgrid(grid_x, grid_y)

    # Proyectar a UTM métrico local para variograma isotrópico real en metros
    try:
        centro_lon = float(np.mean(x_lon))
        centro_lat = float(np.mean(y_lat))
        utm_zone = max(1, min(60, int((centro_lon + 180.0) / 6.0) + 1))
        epsg_utm = 32600 + utm_zone if centro_lat >= 0 else 32700 + utm_zone
        tr_utm = _PyprojTr.from_crs("EPSG:4326", f"EPSG:{epsg_utm}", always_xy=True)
        ux, uy = tr_utm.transform(x_lon, y_lat)
        ux = np.asarray(ux, dtype=np.float64)
        uy = np.asarray(uy, dtype=np.float64)
    except Exception as exc_crs:
        return None, f"Error proyectando coordenadas WGS84 a UTM: {exc_crs}", None, None, None, None, None, None, None, None, None

    var_z = float(np.var(z))
    if var_z < 1e-12:
        Z = np.full(X.shape, float(np.mean(z)), dtype=np.float64)
        exp_lags = np.array([0.0, 1000.0])
        exp_semi = np.array([0.0, 0.0])
        smooth_lags = np.linspace(0.0, 1000.0, 50)
        theo_semi_smooth = np.zeros_like(smooth_lags)
        props_kriging = {
            "Determination (R²)": "1.0000",
            "Fitting Range": "N/A (Campo Constante)",
            "Samples": str(len(x_lon)),
            "Lag Distance": "N/A",
            "Max Distance": "N/A",
        }
        bounds = [[min_y, min_x], [max_y, max_x]]
        return X, Y, Z, grid_x, grid_y, bounds, props_kriging, exp_lags, exp_semi, smooth_lags, theo_semi_smooth

    props_kriging = {}
    try:
        v_model, power_cfg = _resolver_variograma_pykrige(modelo_param)
        v_kwargs = {}
        if v_model == "power":
            # Calibrar escala física en metros (escala = var_z / rango_medio^exponent) para evitar explosión numérica UTM
            rango_m = max(1.0, float(np.hypot(ux.max() - ux.min(), uy.max() - uy.min())) * 0.5)
            escala_cal = var_z / (rango_m ** power_cfg["exponent"])
            v_kwargs["variogram_parameters"] = {"scale": escala_cal, "exponent": power_cfg["exponent"], "nugget": 0.0}

        ok = OrdinaryKriging(ux, uy, z, variogram_model=v_model, verbose=False, enable_plotting=False, **v_kwargs)
        UX, UY = tr_utm.transform(X, Y)
        ux_flat = np.asarray(UX, dtype=np.float64).ravel()
        uy_flat = np.asarray(UY, dtype=np.float64).ravel()
        if len(x_lon) > 60:
            z_flat, _ = ok.execute("points", ux_flat, uy_flat, backend="loop", n_closest_points=24)
        else:
            z_flat, _ = ok.execute("points", ux_flat, uy_flat)
        Z = np.asarray(z_flat, dtype=np.float64).reshape(X.shape)

        exp_lags = ok.lags
        exp_semi = ok.semivariance
        smooth_lags = np.linspace(0, np.max(exp_lags) * 1.1, 100)
        theo_semi_smooth = ok.variogram_function(ok.variogram_model_parameters, smooth_lags)
        theo_semi = ok.variogram_function(ok.variogram_model_parameters, exp_lags)

        ss_res = np.sum((exp_semi - theo_semi) ** 2)
        ss_tot = np.sum((exp_semi - np.mean(exp_semi)) ** 2)
        r_squared = 1 - (ss_res / ss_tot) if ss_tot > 0 else 0

        fit_range = "N/A"
        if v_model not in ["linear", "power"] and hasattr(ok, "variogram_model_parameters"):
            try:
                fit_range = float(ok.variogram_model_parameters[1])
            except Exception:
                fit_range = "N/A"

        props_kriging = {
            "Determination (R²)": f"{r_squared:.4f}",
            "Fitting Range": f"{fit_range / 1000.0:.2f} km" if isinstance(fit_range, (int, float)) else "N/A",
            "Samples": str(len(x_lon)),
            "Lag Distance": f"{np.mean(np.diff(exp_lags)) / 1000.0:.2f} km",
            "Max Distance": f"{np.max(exp_lags) / 1000.0:.2f} km",
        }
    except Exception as e:
        return None, f"Error ajustando variograma {modelo_param}: {e}.", None, None, None, None, None, None, None, None, None

    bounds = [[min_y, min_x], [max_y, max_x]]
    return X, Y, Z, grid_x, grid_y, bounds, props_kriging, exp_lags, exp_semi, smooth_lags, theo_semi_smooth


def evaluar_validacion_cruzada_loocv_core(df_puntos, var_nombre):
    """Validación Cruzada Leave-One-Out (LOOCV) en coordenadas métricas UTM sobre modelos de Kriging."""
    try:
        from pykrige.ok import OrdinaryKriging
        from pyproj import Transformer as _PyprojTr
    except ImportError:
        return None, None, None

    if df_puntos is None or len(df_puntos) < 4 or var_nombre not in df_puntos.columns:
        return None, None, None

    df_valid = df_puntos.dropna(subset=["Longitud", "Latitud", var_nombre]).copy()
    df_valid["Longitud"] = pd.to_numeric(df_valid["Longitud"], errors="coerce")
    df_valid["Latitud"] = pd.to_numeric(df_valid["Latitud"], errors="coerce")
    df_valid[var_nombre] = pd.to_numeric(df_valid[var_nombre], errors="coerce")
    df_valid = df_valid[
        np.isfinite(df_valid["Longitud"])
        & np.isfinite(df_valid["Latitud"])
        & np.isfinite(df_valid[var_nombre])
        & (df_valid["Latitud"] >= -90.0)
        & (df_valid["Latitud"] <= 90.0)
        & (df_valid["Longitud"] >= -180.0)
        & (df_valid["Longitud"] <= 180.0)
    ].copy()
    if df_valid.empty:
        return None, None, None
    df_valid["_lon_r"] = df_valid["Longitud"].round(6)
    df_valid["_lat_r"] = df_valid["Latitud"].round(6)
    if "Pozo" not in df_valid.columns:
        df_valid["Pozo"] = [f"Pozo_{i + 1}" for i in range(len(df_valid))]
    df_valid = df_valid.groupby(["_lon_r", "_lat_r"], as_index=False).agg({"Pozo": "first", var_nombre: "mean"})
    if len(df_valid) < 4:
        return None, None, None

    try:
        centro_lon = float(df_valid["_lon_r"].mean())
        centro_lat = float(df_valid["_lat_r"].mean())
        utm_zone = max(1, min(60, int((centro_lon + 180.0) / 6.0) + 1))
        epsg_utm = 32600 + utm_zone if centro_lat >= 0 else 32700 + utm_zone
        tr_utm = _PyprojTr.from_crs("EPSG:4326", f"EPSG:{epsg_utm}", always_xy=True)
        ux, uy = tr_utm.transform(df_valid["_lon_r"].values, df_valid["_lat_r"].values)
    except Exception:
        return None, None, None
    x = np.asarray(ux, dtype=np.float64)
    y = np.asarray(uy, dtype=np.float64)
    z = np.asarray(df_valid[var_nombre].values, dtype=np.float64)
    pozos = df_valid["Pozo"].values
    n = len(x)

    modelos_disponibles = [
        "Esférico (spherical)",
        "Exponencial (exponential)",
        "Gaussiano (gaussian)",
        "Lineal (no nugget)",
        "Efecto Hueco (hole-effect)",
        "Raíz Cuadrada (square root)",
        "Stable (0 < k < 2)",
    ]

    pred_por_modelo = {}
    umbral_min = max(3, int(n * 0.7))

    for m_label in modelos_disponibles:
        preds_idx = {}
        v_model, power_cfg = _resolver_variograma_pykrige(m_label)

        for i in range(n):
            train_mask = np.ones(n, dtype=bool)
            train_mask[i] = False

            sub_x = x[train_mask]
            sub_y = y[train_mask]
            sub_z = z[train_mask]

            if len(sub_x) > 44:
                # Vecindad local UTM (k=24) en redes densas para reducir O(N^4) -> O(N*k^3)
                dists_i = np.hypot(sub_x - x[i], sub_y - y[i])
                idx_knn = np.argpartition(dists_i, 24)[:24]
                sub_x = sub_x[idx_knn]
                sub_y = sub_y[idx_knn]
                sub_z = sub_z[idx_knn]

            var_z = float(np.var(sub_z))
            if var_z < 1e-12:
                preds_idx[i] = float(np.mean(sub_z))
                continue

            v_kwargs = {}
            if v_model == "power":
                rango_sub = max(1.0, float(np.hypot(sub_x.max() - sub_x.min(), sub_y.max() - sub_y.min())) * 0.5)
                escala_sub = var_z / (rango_sub ** power_cfg["exponent"])
                v_kwargs["variogram_parameters"] = {"scale": escala_sub, "exponent": power_cfg["exponent"], "nugget": 0.0}

            try:
                ok = OrdinaryKriging(sub_x, sub_y, sub_z, variogram_model=v_model, verbose=False, enable_plotting=False, **v_kwargs)
                pred, _ = ok.execute("points", [x[i]], [y[i]])
                val_pred = float(pred[0])
                if not np.isnan(val_pred):
                    preds_idx[i] = val_pred
            except Exception:
                pass

        if len(preds_idx) >= umbral_min:
            pred_por_modelo[m_label] = preds_idx

    if not pred_por_modelo:
        return None, None, None

    # Evaluar todos los modelos sobre el mismo subconjunto común de pozos válidos para comparación justa
    indices_comunes = sorted(set.intersection(*(set(p.keys()) for p in pred_por_modelo.values())))
    usar_comun = len(indices_comunes) >= umbral_min

    resultados_lista = []
    detalles_dict = {}
    for m_label, preds_idx in pred_por_modelo.items():
        idxs = indices_comunes if usar_comun else sorted(preds_idx.keys())
        arr_obs = np.array([float(z[i]) for i in idxs])
        arr_pred = np.array([float(preds_idx[i]) for i in idxs])
        pozos_list = [pozos[i] for i in idxs]
        residuos = arr_obs - arr_pred

        rmse = float(np.sqrt(np.mean(residuos ** 2)))
        mae = float(np.mean(np.abs(residuos)))
        me_sesgo = float(np.mean(residuos))

        ss_res = np.sum(residuos ** 2)
        ss_tot = np.sum((arr_obs - np.mean(arr_obs)) ** 2)
        r2 = float(1.0 - (ss_res / ss_tot)) if ss_tot > 0 else 0.0

        df_det = pd.DataFrame({
            "Pozo": pozos_list,
            "Observado": np.round(arr_obs, 2),
            "Predicho_LOOCV": np.round(arr_pred, 2),
            "Residual_m": np.round(residuos, 2),
            "Abs_Residual_m": np.round(np.abs(residuos), 2),
        }).sort_values(by="Abs_Residual_m", ascending=False)

        detalles_dict[m_label] = df_det
        resultados_lista.append({
            "Modelo": m_label,
            "RMSE (m)": round(rmse, 3),
            "MAE (m)": round(mae, 3),
            "Sesgo ME (m)": round(me_sesgo, 3),
            "R²": round(r2, 4),
            "Muestras": len(idxs),
        })

    df_ranking = pd.DataFrame(resultados_lista).sort_values(by="RMSE (m)", ascending=True).reset_index(drop=True)
    df_ranking.insert(0, "Rank", [f"{'🥇' if i == 0 else ('🥈' if i == 1 else ('🥉' if i == 2 else f'{i + 1}º'))}" for i in range(len(df_ranking))])
    modelo_optimo = df_ranking.iloc[0]["Modelo"]

    return df_ranking, modelo_optimo, detalles_dict
