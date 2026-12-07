# -*- coding: utf-8 -*-
"""
Exportadores geográficos (Shapefile, GeoTIFF, KMZ) y renderizadores PNG/vectoriales
para la Red Piezométrica.
"""

import html
import io
import json
import math
import os
import tempfile
import zipfile

import numpy as np
import pandas as pd

try:
    import geopandas as gpd
    from shapely.geometry import LineString, Point
    GEOPANDAS_INSTALADO = True
except ImportError:
    GEOPANDAS_INSTALADO = False


def get_repda_uso_color(uso_str):
    u = str(uso_str).upper()
    if "AGR" in u:
        return "#16a34a"
    if "URB" in u or "PUBL" in u:
        return "#2563eb"
    if "IND" in u:
        return "#d97706"
    if "SERV" in u or "COMER" in u:
        return "#9333ea"
    if "DOM" in u:
        return "#06b6d4"
    if "DIF" in u or "MULT" in u:
        return "#ec4899"
    if "PEC" in u:
        return "#84cc16"
    return "#64748b"


def empaquetar_shapefile_zip(gdf, base_name):
    with tempfile.TemporaryDirectory() as tmpdir:
        shp_path = os.path.join(tmpdir, f"{base_name}.shp")
        if gdf.crs is None:
            gdf = gdf.set_crs(epsg=4326)
        else:
            gdf = gdf.to_crs(epsg=4326)

        gdf.to_file(shp_path, driver="ESRI Shapefile", encoding="utf-8")

        prj_path = os.path.join(tmpdir, f"{base_name}.prj")
        if not os.path.exists(prj_path):
            with open(prj_path, "w", encoding="utf-8") as f_prj:
                f_prj.write(
                    'GEOGCS["GCS_WGS_1984",DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
                    'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]]'
                )

        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for fname in os.listdir(tmpdir):
                zf.write(os.path.join(tmpdir, fname), arcname=fname)
        zip_buf.seek(0)
        return zip_buf.getvalue()


def generar_geotiff_bytes(Z_masked, bounds):
    try:
        from rasterio.io import MemoryFile
        from rasterio.transform import from_bounds
        RASTERIO_INSTALADO = True
    except ImportError:
        RASTERIO_INSTALADO = False

    min_y, min_x = bounds[0]
    max_y, max_x = bounds[1]
    height, width = Z_masked.shape
    Z_flipped = np.flipud(Z_masked).astype(np.float32)
    data_write = np.nan_to_num(Z_flipped, nan=-9999.0)

    if RASTERIO_INSTALADO:
        transform = from_bounds(min_x, min_y, max_x, max_y, width, height)
        with MemoryFile() as memfile:
            with memfile.open(
                driver="GTiff", height=height, width=width, count=1,
                dtype="float32", crs="EPSG:4326", transform=transform, nodata=-9999.0
            ) as dst:
                dst.write(data_write, 1)
            return memfile.read()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    buf = io.BytesIO()
    plt.imsave(buf, Z_flipped, cmap="Blues", format="tiff")
    return buf.getvalue()


def _hex_a_kml_color(hex_str, alpha="ff"):
    """Convierte un color hexadecimal '#RRGGBB' a formato KML 'aabbggrr'."""
    if not hex_str:
        return f"{alpha}ffffff"
    h = str(hex_str).lstrip("#").strip()
    if len(h) == 6:
        r, g, b = h[0:2], h[2:4], h[4:6]
        return f"{alpha}{b}{g}{r}".lower()
    if len(h) == 8:
        return h.lower()
    return f"{alpha}ffffff"


def _geom_a_kml(geom):
    """Convierte geometrías Shapely o diccionarios GeoJSON a KML válido."""
    if geom is None:
        return ""
    if isinstance(geom, dict):
        gtype = geom.get("type", "")
        coords = geom.get("coordinates", [])
        if gtype == "Point":
            return f"<Point><altitudeMode>clampToGround</altitudeMode><coordinates>{coords[0]},{coords[1]},0</coordinates></Point>"
        if gtype == "LineString":
            c_str = " ".join([f"{pt[0]},{pt[1]},0" for pt in coords if len(pt) >= 2])
            return f"<LineString><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><coordinates>{c_str}</coordinates></LineString>"
        if gtype == "MultiLineString":
            res = ["<MultiGeometry>"]
            for line in coords:
                c_str = " ".join([f"{pt[0]},{pt[1]},0" for pt in line if len(pt) >= 2])
                res.append(f"<LineString><tessellate>1</tessellate><coordinates>{c_str}</coordinates></LineString>")
            res.append("</MultiGeometry>")
            return "".join(res)
        if gtype == "Polygon":
            if not coords:
                return ""
            ext = " ".join([f"{pt[0]},{pt[1]},0" for pt in coords[0] if len(pt) >= 2])
            res = [f"<Polygon><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><outerBoundaryIs><LinearRing><coordinates>{ext}</coordinates></LinearRing></outerBoundaryIs>"]
            for ring in coords[1:]:
                inte = " ".join([f"{pt[0]},{pt[1]},0" for pt in ring if len(pt) >= 2])
                res.append(f"<innerBoundaryIs><LinearRing><coordinates>{inte}</coordinates></LinearRing></innerBoundaryIs>")
            res.append("</Polygon>")
            return "".join(res)
        if gtype == "MultiPolygon":
            res = ["<MultiGeometry>"]
            for poly in coords:
                if not poly:
                    continue
                ext = " ".join([f"{pt[0]},{pt[1]},0" for pt in poly[0] if len(pt) >= 2])
                res.append(f"<Polygon><tessellate>1</tessellate><outerBoundaryIs><LinearRing><coordinates>{ext}</coordinates></LinearRing></outerBoundaryIs>")
                for ring in poly[1:]:
                    inte = " ".join([f"{pt[0]},{pt[1]},0" for pt in ring if len(pt) >= 2])
                    res.append(f"<innerBoundaryIs><LinearRing><coordinates>{inte}</coordinates></LinearRing></innerBoundaryIs>")
                res.append("</Polygon>")
            res.append("</MultiGeometry>")
            return "".join(res)
        return ""
    if hasattr(geom, "is_empty") and geom.is_empty:
        return ""
    gt = getattr(geom, "geom_type", "")
    if gt == "Point":
        return f"<Point><altitudeMode>clampToGround</altitudeMode><coordinates>{geom.x},{geom.y},0</coordinates></Point>"
    if gt == "LineString":
        coords = " ".join([f"{x},{y},0" for x, y in geom.coords])
        return f"<LineString><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><coordinates>{coords}</coordinates></LineString>"
    if gt == "MultiLineString":
        res = ["<MultiGeometry>"]
        for line in geom.geoms:
            coords = " ".join([f"{x},{y},0" for x, y in line.coords])
            res.append(f"<LineString><tessellate>1</tessellate><coordinates>{coords}</coordinates></LineString>")
        res.append("</MultiGeometry>")
        return "".join(res)
    if gt == "Polygon":
        ext = " ".join([f"{x},{y},0" for x, y in geom.exterior.coords])
        res = [f"<Polygon><tessellate>1</tessellate><altitudeMode>clampToGround</altitudeMode><outerBoundaryIs><LinearRing><coordinates>{ext}</coordinates></LinearRing></outerBoundaryIs>"]
        for interior in geom.interiors:
            inte = " ".join([f"{x},{y},0" for x, y in interior.coords])
            res.append(f"<innerBoundaryIs><LinearRing><coordinates>{inte}</coordinates></LinearRing></innerBoundaryIs>")
        res.append("</Polygon>")
        return "".join(res)
    if gt == "MultiPolygon":
        res = ["<MultiGeometry>"]
        for p in geom.geoms:
            res.append(_geom_a_kml(p))
        res.append("</MultiGeometry>")
        return "".join(res)
    return ""


def _extraer_punto_medio(geom):
    """Extrae las coordenadas [lon, lat] del punto medio de una línea para rotular cotas en KML."""
    if geom is None:
        return None
    try:
        if isinstance(geom, dict):
            gtype = geom.get("type", "")
            coords = geom.get("coordinates", [])
            if gtype == "LineString" and coords:
                return coords[len(coords) // 2]
            if gtype == "MultiLineString" and coords:
                longest = max(coords, key=lambda linea: len(linea)) if coords else []
                return longest[len(longest) // 2] if longest else None
        elif hasattr(geom, "geom_type"):
            if geom.geom_type == "LineString" and not geom.is_empty:
                pt = geom.interpolate(0.5, normalized=True)
                return [pt.x, pt.y]
            if geom.geom_type == "MultiLineString" and not geom.is_empty:
                longest = max(geom.geoms, key=lambda g: g.length) if geom.geoms else None
                if longest:
                    pt = longest.interpolate(0.5, normalized=True)
                    return [pt.x, pt.y]
    except Exception:
        pass
    return None


def _parse_geojson_features(geojson_input):
    if not geojson_input:
        return []
    if isinstance(geojson_input, (bytes, bytearray)):
        geojson_input = geojson_input.decode("utf-8", errors="ignore")
    if isinstance(geojson_input, str):
        try:
            data = json.loads(geojson_input)
        except Exception:
            return []
    elif isinstance(geojson_input, dict):
        data = geojson_input
    elif hasattr(geojson_input, "iterfeatures"):
        try:
            return list(geojson_input.iterfeatures())
        except Exception:
            return []
    elif hasattr(geojson_input, "__geo_interface__"):
        gi = geojson_input.__geo_interface__
        return gi.get("features", [gi]) if gi.get("type") == "FeatureCollection" else [gi]
    else:
        return []

    if data.get("type") == "FeatureCollection":
        return data.get("features", [])
    if data.get("type") == "Feature":
        return [data]
    return []


def _kml_cdata(texto):
    """Envuelve HTML en CDATA evitando ruptura prematura por secuencias ']]>'."""
    return "<![CDATA[" + str(texto).replace("]]>", "]]]]><![CDATA[>") + "]]>"


def _construir_kml_geologia(geojson_geo):
    """Genera las etiquetas KML para la capa de Geología Oficial SGM con colores litológicos oficiales."""
    feat_geo = _parse_geojson_features(geojson_geo)
    if not feat_geo:
        return []
    lines = [f'  <Folder><name>Geología SGM ({len(feat_geo)} unidades litológicas)</name><open>0</open>']
    for idx, feat in enumerate(feat_geo):
        props = feat.get("properties", {})
        geom = feat.get("geometry", {})
        col_hex = str(props.get("COLOR_HEX", "#B0BEC5"))
        col_hex_safe = html.escape(col_hex)
        kml_color = _hex_a_kml_color(col_hex, alpha="99")
        kml_borde = _hex_a_kml_color("#444444", alpha="cc")

        clave_sgm = html.escape(str(props.get("CLAVE_SGM", props.get("CLAVE", props.get("LITOLOGIA", f"Geo-{idx + 1}")))))
        roca = html.escape(str(props.get("ROCA", props.get("LITOLOGIA", "N/D"))))
        formacion = html.escape(str(props.get("FORMACION", "N/D")))
        era = html.escape(str(props.get("ERA", "N/D")))

        geom_kml = _geom_a_kml(geom)
        if geom_kml:
            desc_geo_html = (
                '\n        <div style="font-family:Arial,sans-serif;font-size:11.5px;min-width:200px;">\n'
                f'          <div style="font-weight:700;color:#691C32;font-size:12px;margin-bottom:4px;border-bottom:1px solid #CBD5E1;padding-bottom:2px;">🏛️ Geología SGM: {clave_sgm}</div>\n'
                '          <table style="width:100%;border-collapse:collapse;font-size:10.5px;">\n'
                f'            <tr><td style="color:#64748b;">Roca / Litología:</td><td><b>{roca}</b></td></tr>\n'
            )
            if formacion != "N/D":
                desc_geo_html += f'            <tr><td style="color:#64748b;">Formación:</td><td>{formacion}</td></tr>\n'
            if era != "N/D":
                desc_geo_html += f'            <tr><td style="color:#64748b;">Era / Periodo:</td><td>{era}</td></tr>\n'
            desc_geo_html += (
                f'            <tr><td style="color:#64748b;">Color Oficial:</td><td><span style="display:inline-block;width:12px;height:12px;background-color:{col_hex_safe};border:1px solid #999;border-radius:2px;vertical-align:middle;"></span> {col_hex_safe}</td></tr>\n'
                '          </table>\n'
                '        </div>\n      '
            )
            lines.append("    <Placemark>")
            lines.append(f"      <name>{clave_sgm} ({roca})</name>")
            lines.append("      <Style>")
            lines.append(f"        <LineStyle><color>{kml_borde}</color><width>1.0</width></LineStyle>")
            lines.append(f"        <PolyStyle><color>{kml_color}</color><fill>1</fill><outline>1</outline></PolyStyle>")
            lines.append("        <LabelStyle><scale>0</scale></LabelStyle>")
            lines.append("      </Style>")
            lines.append(f"      <description>{_kml_cdata(desc_geo_html)}</description>")
            lines.append(f"      {geom_kml}")
            lines.append("    </Placemark>")
    lines.append("  </Folder>")
    return lines


def _kmz_float(val, default=0.0):
    """Convierte a float finito; ante None, vacío o NaN retorna default."""
    if val is None or val == "":
        return float(default)
    try:
        num = float(val)
        return num if np.isfinite(num) else float(default)
    except (TypeError, ValueError):
        return float(default)


def _construir_kml_repda(geojson_repda):
    """Genera las etiquetas KML para las Concesiones y Captaciones REPDA del acuífero con colores de uso."""
    feat_repda = _parse_geojson_features(geojson_repda)
    if not feat_repda:
        return []
    lines = [f'  <Folder><name>Concesiones REPDA ({len(feat_repda)} captaciones)</name><open>0</open>']
    for idx, feat in enumerate(feat_repda):
        props = feat.get("properties", {})
        coords = feat.get("geometry", {}).get("coordinates", [])
        if len(coords) < 2:
            continue
        folio = html.escape(str(props.get("folio", props.get("TITULO", props.get("titulo", f"REPDA-{idx + 1}")))))
        titular = html.escape(str(props.get("titular", props.get("TITULAR", "Sin Titular"))))
        uso = html.escape(str(props.get("uso", props.get("USO", "No Especificado"))))
        vol_m3 = _kmz_float(props.get("volumen_m3", props.get("VOL_TOTAL", props.get("volumen"))), 0.0)
        vol_hm3 = _kmz_float(props.get("volumen_hm3"), vol_m3 / 1e6)
        prof = _kmz_float(props.get("profundidad_m"), 0.0)
        color_uso = props.get("color") or get_repda_uso_color(uso)
        kml_color = _hex_a_kml_color(color_uso, alpha="ff")

        prof_row = f'            <tr><td style="color:#64748b;">Profundidad de Perforación:</td><td>{prof:.1f} m</td></tr>\n' if prof > 0 else ""
        desc_repda_html = (
            '\n        <div style="font-family:Arial,sans-serif;font-size:11.5px;min-width:220px;">\n'
            f'          <div style="font-weight:700;color:#166534;font-size:12px;margin-bottom:4px;border-bottom:1px solid #CBD5E1;padding-bottom:2px;">💧 Concesión REPDA: {folio}</div>\n'
            '          <table style="width:100%;border-collapse:collapse;font-size:10.5px;">\n'
            f'            <tr><td style="color:#64748b;">Titular:</td><td><b>{titular}</b></td></tr>\n'
            f'            <tr><td style="color:#64748b;">Uso Concesionado:</td><td><b>{uso}</b></td></tr>\n'
            f'            <tr><td style="color:#64748b;">Volumen Anual:</td><td><b>{vol_m3:,.1f} m³/año</b> ({vol_hm3:.4f} hm³)</td></tr>\n'
            f"{prof_row}"
            f'            <tr><td style="color:#64748b;">Coordenadas:</td><td>{coords[1]:.5f}, {coords[0]:.5f}</td></tr>\n'
            '          </table>\n'
            '        </div>\n      '
        )

        lines.append("    <Placemark>")
        lines.append(f"      <name>{folio} ({uso})</name>")
        lines.append("      <Style>")
        lines.append(f'        <IconStyle><scale>0.6</scale><color>{kml_color}</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>')
        lines.append("        <LabelStyle><scale>0</scale></LabelStyle>")
        lines.append("      </Style>")
        lines.append(f"      <description>{_kml_cdata(desc_repda_html)}</description>")
        lines.append(f"      <Point><altitudeMode>clampToGround</altitudeMode><coordinates>{coords[0]},{coords[1]},0</coordinates></Point>")
        lines.append("    </Placemark>")
    lines.append("  </Folder>")
    return lines


def _generar_png_flecha_flujo():
    """Genera una imagen PNG estilizada de flecha hidrológica con antialiasing para vectores KMZ."""
    try:
        from PIL import Image, ImageDraw
        size = 128
        scale = 4
        S = size * scale
        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        cx = S / 2.0
        top_y = 35.0 * scale
        bot_y = 100.0 * scale
        stem_w = 8.5 * scale
        head_w = 32.0 * scale
        head_h = 48.0 * scale

        poly = [
            (cx, top_y),
            (cx + head_w, top_y + head_h),
            (cx + stem_w, top_y + head_h - 8.0 * scale),
            (cx + stem_w, bot_y),
            (cx - stem_w, bot_y),
            (cx - stem_w, top_y + head_h - 8.0 * scale),
            (cx - head_w, top_y + head_h),
        ]

        draw.polygon(poly, fill=(2, 132, 199, 255), outline=(255, 255, 255, 255), width=int(5.5 * scale))
        draw.polygon(poly, fill=(2, 132, 199, 255))

        img_res = img.resize((size, size), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img_res.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def generar_kmz_dinamica_flujo(
    clave_actual, nombre_acuifero, anio_sel, var_real,
    bounds, img_kriging_png, geojson_iso, geojson_flujo,
    df_pozos, delim_geom=None, props_kriging=None, marcadores_adicionales=None,
    geojson_geo=None, geojson_repda=None,
):
    nombre_acuifero_safe = html.escape(str(nombre_acuifero))
    clave_safe = html.escape(str(clave_actual))
    var_label = "Elevación Piezométrica" if "elev" in str(var_real).lower() or "carga" in str(var_real).lower() else "Profundidad al Nivel Estático"
    unidad = "msnm" if "elev" in str(var_real).lower() or "carga" in str(var_real).lower() else "m"

    min_y, min_x = float(bounds[0][0]), float(bounds[0][1])
    max_y, max_x = float(bounds[1][0]), float(bounds[1][1])

    centro_lon = (min_x + max_x) / 2.0
    centro_lat = (min_y + max_y) / 2.0
    dx_m = (max_x - min_x) * 111320.0 * math.cos(math.radians(centro_lat))
    dy_m = (max_y - min_y) * 110574.0
    range_flujo_m = max(30000.0, max(dx_m, dy_m) * 1.5)

    desc_doc_flujo = (
        '\n    <div style="font-family:Arial,sans-serif;font-size:12px;color:#1e293b;max-width:320px;">\n'
        f'      <h3 style="color:#691C32;margin:0 0 6px 0;border-bottom:2px solid #691C32;padding-bottom:4px;">Acuífero {clave_safe} - {nombre_acuifero_safe}</h3>\n'
        f'      <p style="margin:4px 0;"><b>Variable Modelada:</b> {var_label} ({unidad})</p>\n'
        f'      <p style="margin:4px 0;"><b>Año de Análisis:</b> {anio_sel}</p>\n'
        f'      <p style="margin:4px 0;"><b>Pozos Activos:</b> {len(df_pozos) if df_pozos is not None else 0}</p>\n'
        '      <p style="font-size:10.5px;color:#64748b;margin-top:6px;">Generado por la Plataforma Oficial de Geohidrología y Balances de Aguas Subterráneas.</p>\n'
        '    </div>\n  '
    )

    kml = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document>",
        f"  <name>Piezometría y Dinámica de Flujo ({anio_sel}) - {clave_safe} {nombre_acuifero_safe}</name>",
        "  <open>1</open>",
        "  <LookAt>",
        f"    <longitude>{centro_lon:.6f}</longitude>",
        f"    <latitude>{centro_lat:.6f}</latitude>",
        "    <altitude>0</altitude>",
        "    <heading>0</heading>",
        "    <tilt>0</tilt>",
        f"    <range>{range_flujo_m:.0f}</range>",
        "    <altitudeMode>clampToGround</altitudeMode>",
        "  </LookAt>",
        f"  <description>{_kml_cdata(desc_doc_flujo)}</description>",
        '  <Style id="style-limite">',
        "    <LineStyle><color>ff321c69</color><width>2.5</width></LineStyle>",
        "    <PolyStyle><color>15321c69</color><fill>1</fill><outline>1</outline></PolyStyle>",
        "  </Style>",
        '  <Style id="style-iso">',
        "    <LineStyle><color>ffe0d000</color><width>2.2</width></LineStyle>",
        "    <IconStyle><scale>0</scale></IconStyle>",
        "    <LabelStyle><scale>0.85</scale><color>ffffffff</color></LabelStyle>",
        "  </Style>",
        '  <Style id="style-flujo-line">',
        "    <LineStyle><color>ffd07000</color><width>2.6</width></LineStyle>",
        "    <LabelStyle><scale>0</scale></LabelStyle>",
        "  </Style>",
        '  <Style id="style-pozo-extra-manual">',
        '    <IconStyle><scale>0.85</scale><color>ff0054d3</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>',
        "    <LabelStyle><scale>0.8</scale><color>ffffffff</color></LabelStyle>",
        "  </Style>",
        '  <Style id="style-pozo-extra-csv">',
        '    <IconStyle><scale>0.85</scale><color>ffb98029</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>',
        "    <LabelStyle><scale>0.8</scale><color>ffffffff</color></LabelStyle>",
        "  </Style>",
    ]

    if delim_geom is not None:
        geom_kml = _geom_a_kml(delim_geom)
        if geom_kml:
            kml.append("  <Folder><name>1. Límite del Acuífero</name>")
            kml.append("    <Placemark>")
            kml.append(f"      <name>Polígono Oficial ({clave_safe})</name>")
            kml.append("      <styleUrl>#style-limite</styleUrl>")
            kml.append(f"      {geom_kml}")
            kml.append("    </Placemark>")
            kml.append("  </Folder>")

    if img_kriging_png:
        r2_txt = html.escape(str(props_kriging.get("Determination (R²)", "N/D"))) if props_kriging else "N/D"
        rango_txt = html.escape(str(props_kriging.get("Fitting Range", "N/D"))) if props_kriging else "N/D"
        desc_krig = f"\n        <b>Modelo Geostadístico:</b> Kriging Ordinario<br><b>R²:</b> {r2_txt}<br><b>Rango de Ajuste:</b> {rango_txt}\n      "
        kml.append("  <Folder><name>2. Superficie Piezométrica (Ráster Kriging)</name>")
        kml.append("    <GroundOverlay>")
        kml.append(f"      <name>Malla Kriging {var_label} ({anio_sel})</name>")
        kml.append(f"      <description>{_kml_cdata(desc_krig)}</description>")
        kml.append("      <Icon><href>kriging_overlay.png</href></Icon>")
        kml.append("      <LatLonBox>")
        kml.append(f"        <north>{max_y:.6f}</north><south>{min_y:.6f}</south><east>{max_x:.6f}</east><west>{min_x:.6f}</west><rotation>0</rotation>")
        kml.append("      </LatLonBox>")
        kml.append("    </GroundOverlay>")
        kml.append("  </Folder>")

    feat_iso = _parse_geojson_features(geojson_iso)
    if feat_iso:
        kml.append(f"  <Folder><name>3. Isopiezas Piezométricas ({len(feat_iso)} curvas)</name>")
        for feat in feat_iso:
            geom = feat.get("geometry", {})
            props = feat.get("properties", {})
            cota = html.escape(str(props.get("COTA_M", "N/D")))
            geom_kml = _geom_a_kml(geom)
            mid_pt = _extraer_punto_medio(geom)
            if geom_kml:
                if mid_pt:
                    geom_final = f"<MultiGeometry>{geom_kml}<Point><altitudeMode>clampToGround</altitudeMode><coordinates>{mid_pt[0]},{mid_pt[1]},0</coordinates></Point></MultiGeometry>"
                else:
                    geom_final = geom_kml
                desc_iso = (
                    '\n        <div style="font-family:Arial,sans-serif;font-size:11px;">\n'
                    "          <b>Isopieza Piezométrica</b><br>\n"
                    f"          Cota: <b>{cota} {unidad}</b><br>\n"
                    f"          Variable: {var_label}\n"
                    "        </div>\n      "
                )
                kml.append("    <Placemark>")
                kml.append(f"      <name>{cota} {unidad}</name>")
                kml.append("      <styleUrl>#style-iso</styleUrl>")
                kml.append(f"      <description>{_kml_cdata(desc_iso)}</description>")
                kml.append(f"      {geom_final}")
                kml.append("    </Placemark>")
        kml.append("  </Folder>")

    feat_flujo = _parse_geojson_features(geojson_flujo)
    if feat_flujo:
        kml.append(f"  <Folder><name>4. Vectores de Flujo Subterráneo ({len(feat_flujo)} vectores)</name>")
        todos_grad = [float(f.get("properties", {}).get("GRAD_M_KM", 0.0)) for f in feat_flujo if f.get("properties")]
        max_grad = max(todos_grad) if todos_grad else 1.0

        for idx, feat in enumerate(feat_flujo):
            props = feat.get("properties", {})
            coords = feat.get("geometry", {}).get("coordinates", [])
            if len(coords) < 2:
                continue
            lo, la = float(coords[0]), float(coords[1])
            grad_m_km = float(props.get("GRAD_M_KM", 0.0))
            az = float(props.get("AZIMUT_DEG", 0.0))
            trans = props.get("TRANSMISIVIDAD_M2_DIA", None)
            caudal = props.get("CAUDAL_UNIT_M2_DIA", None)
            scale_v = round(0.72 + 0.38 * min(1.0, math.sqrt(max(0.0, grad_m_km) / max(max_grad, 1e-4))), 2) if max_grad > 0 else 0.85

            desc_flujo = f"""
            <div style="font-family:Arial,sans-serif;font-size:11px;min-width:215px;">
              <div style="font-weight:700;color:#0284c7;font-size:12px;margin-bottom:4px;border-bottom:1px solid #CBD5E1;padding-bottom:2px;">🧭 Vector Hidrodinámico #{idx + 1}</div>
              <table style="width:100%;border-collapse:collapse;margin-top:4px;font-size:10.5px;">
                <tr><td style="color:#64748b;">Dirección (Azimut):</td><td><b>{az:.1f}°</b></td></tr>
                <tr><td style="color:#64748b;">Gradiente (i):</td><td><b>{grad_m_km:.2f} m/km</b></td></tr>
                {"<tr><td style='color:#64748b;'>Transmisividad (T):</td><td><b>" + f"{trans:.2f} m²/d</b></td></tr>" if trans is not None else ""}
                {"<tr><td style='color:#64748b;'>Caudal Unitario (q):</td><td><b>" + f"{caudal:.3f} m²/d</b></td></tr>" if caudal is not None else ""}
                <tr><td style="color:#64748b;">Coordenadas:</td><td>{la:.5f}, {lo:.5f}</td></tr>
              </table>
            </div>
            """
            kml.append("    <Placemark>")
            kml.append(f"      <name>Flujo #{idx + 1} ({az:.0f}° | {grad_m_km:.1f} m/km)</name>")
            kml.append("      <Style>")
            kml.append("        <IconStyle>")
            kml.append(f"          <scale>{scale_v}</scale>")
            kml.append(f"          <heading>{az:.1f}</heading>")
            kml.append("          <Icon><href>arrow_flow.png</href></Icon>")
            kml.append('          <hotSpot x="0.5" y="0.5" xunits="fraction" yunits="fraction"/>')
            kml.append("        </IconStyle>")
            kml.append("        <LabelStyle><scale>0</scale></LabelStyle>")
            kml.append("      </Style>")
            kml.append(f"      <description>{_kml_cdata(desc_flujo)}</description>")
            kml.append(f"      <Point><altitudeMode>clampToGround</altitudeMode><coordinates>{lo:.6f},{la:.6f},0</coordinates></Point>")
            kml.append("    </Placemark>")
        kml.append("  </Folder>")

    if df_pozos is not None and not df_pozos.empty:
        kml.append(f"  <Folder><name>5. Red de Monitoreo Piezométrico ({len(df_pozos)} pozos)</name>")
        for _, r in df_pozos.iterrows():
            pz_nom = html.escape(str(r.get("Pozo", "Sin Nombre")))
            lat = _kmz_float(r.get("Latitud"), 0.0)
            lon = _kmz_float(r.get("Longitud"), 0.0)
            val = _kmz_float(r.get(var_real), 0.0)
            t_dato = html.escape(str(r.get("Tipo_Dato", "Medición Real")))
            _anio_raw = r.get("Año_Medido", r.get("Año", anio_sel))
            try:
                anio_m = int(float(_anio_raw)) if pd.notna(_anio_raw) else int(anio_sel)
            except (TypeError, ValueError):
                anio_m = int(anio_sel)
            col_p = r.get("Color")
            if not col_p or pd.isna(col_p):
                col_p = "#285c4d"
            tend_p = html.escape(str(r.get("Tendencia", "Monitoreo Oficial")))
            kml_col = _hex_a_kml_color(col_p, alpha="ff")

            desc_pz = f"""
            <div style="font-family:Arial,sans-serif;font-size:11px;min-width:215px;">
              <h4 style="color:#691C32;margin:0 0 4px 0;border-bottom:1px solid #CBD5E1;padding-bottom:2px;">📍 Pozo: {pz_nom}</h4>
              <table style="width:100%;border-collapse:collapse;font-size:10.5px;">
                <tr><td style="color:#64748b;">Nivel ({unidad}):</td><td><b>{val:.2f} {unidad}</b></td></tr>
                <tr><td style="color:#64748b;">Tendencia Piezométrica:</td><td><b>{tend_p}</b></td></tr>
                <tr><td style="color:#64748b;">Año Sincronizado:</td><td>{anio_sel} (Medido: {anio_m})</td></tr>
                <tr><td style="color:#64748b;">Tipo de Registro:</td><td>{t_dato}</td></tr>
                <tr><td style="color:#64748b;">Coordenadas:</td><td>{lat:.5f}, {lon:.5f}</td></tr>
              </table>
            </div>
            """
            kml.append("    <Placemark>")
            kml.append(f"      <name>{pz_nom} ({val:.1f} {unidad})</name>")
            kml.append("      <Style>")
            kml.append(f'        <IconStyle><scale>0.85</scale><color>{kml_col}</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>')
            kml.append("        <LabelStyle><scale>0.75</scale><color>ffffffff</color></LabelStyle>")
            kml.append("      </Style>")
            kml.append(f"      <description>{_kml_cdata(desc_pz)}</description>")
            kml.append(f"      <Point><altitudeMode>clampToGround</altitudeMode><coordinates>{lon},{lat},0</coordinates></Point>")
            kml.append("    </Placemark>")
        kml.append("  </Folder>")

    if marcadores_adicionales:
        kml.append(f"  <Folder><name>6. Puntos Adicionales ({len(marcadores_adicionales)} puntos)</name>")
        for idx, pt in enumerate(marcadores_adicionales):
            nom_pt = html.escape(str(pt.get("nombre", f"Punto {idx + 1}")))
            lat_pt = float(pt.get("lat", 0.0))
            lon_pt = float(pt.get("lon", 0.0))
            fuente_pt = str(pt.get("fuente", "manual"))
            fuente_pt_safe = html.escape(fuente_pt)
            tipo_pt_safe = html.escape(str(pt.get("tipo", "Marcador")))
            style_pt = "#style-pozo-extra-csv" if fuente_pt == "csv" else "#style-pozo-extra-manual"
            desc_pt = f"\n        <b>{nom_pt}</b><br>Fuente: {fuente_pt_safe}<br>Tipo: {tipo_pt_safe}<br>Coord: {lat_pt:.5f}, {lon_pt:.5f}\n      "
            kml.append("    <Placemark>")
            kml.append(f"      <name>{nom_pt}</name>")
            kml.append(f"      <styleUrl>{style_pt}</styleUrl>")
            kml.append(f"      <description>{_kml_cdata(desc_pt)}</description>")
            kml.append(f"      <Point><altitudeMode>clampToGround</altitudeMode><coordinates>{lon_pt},{lat_pt},0</coordinates></Point>")
            kml.append("    </Placemark>")
        kml.append("  </Folder>")

    if geojson_geo:
        kml.extend(_construir_kml_geologia(geojson_geo))
    if geojson_repda:
        kml.extend(_construir_kml_repda(geojson_repda))

    kml.append("</Document>")
    kml.append("</kml>")
    kml_str = chr(10).join(kml)

    buf_kmz = io.BytesIO()
    with zipfile.ZipFile(buf_kmz, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", kml_str.encode("utf-8"))
        if img_kriging_png:
            zf.writestr("kriging_overlay.png", img_kriging_png)
        img_arrow_png = _generar_png_flecha_flujo()
        if img_arrow_png:
            zf.writestr("arrow_flow.png", img_arrow_png)
    buf_kmz.seek(0)
    return buf_kmz.getvalue()


def generar_kmz_evolucion(
    clave_actual, nombre_acuifero, anio_t1, anio_t2,
    bounds, img_evo_png, geojson_iso_bytes,
    df_pz_evo, delim_geom=None, resumen_repda=None, geojson_repda_str=None,
    geojson_geo=None,
):
    nombre_acuifero_safe = html.escape(str(nombre_acuifero))
    clave_safe = html.escape(str(clave_actual))
    min_y, min_x = float(bounds[0][0]), float(bounds[0][1])
    max_y, max_x = float(bounds[1][0]), float(bounds[1][1])

    centro_lon = (min_x + max_x) / 2.0
    centro_lat = (min_y + max_y) / 2.0
    dx_m = (max_x - min_x) * 111320.0 * math.cos(math.radians(centro_lat))
    dy_m = (max_y - min_y) * 110574.0
    range_evo_m = max(30000.0, max(dx_m, dy_m) * 1.5)

    desc_doc_evo = (
        '\n    <div style="font-family:Arial,sans-serif;font-size:12px;color:#1e293b;max-width:320px;">\n'
        f'      <h3 style="color:#691C32;margin:0 0 6px 0;border-bottom:2px solid #691C32;padding-bottom:4px;">Acuífero {clave_safe} - {nombre_acuifero_safe}</h3>\n'
        f'      <p style="margin:4px 0;"><b>Periodo Multianual:</b> {anio_t1} → {anio_t2}</p>\n'
        f'      <p style="margin:4px 0;"><b>Pozos con Diagnóstico:</b> {len(df_pz_evo) if df_pz_evo is not None else 0}</p>\n'
        '      <p style="font-size:10.5px;color:#64748b;margin-top:6px;">Generado por la Plataforma Oficial de Geohidrología y Balances de Aguas Subterráneas.</p>\n'
        '    </div>\n  '
    )

    kml = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document>",
        f"  <name>Evolución Piezométrica Δh ({anio_t1} - {anio_t2}) - {clave_safe} {nombre_acuifero_safe}</name>",
        "  <open>1</open>",
        "  <LookAt>",
        f"    <longitude>{centro_lon:.6f}</longitude>",
        f"    <latitude>{centro_lat:.6f}</latitude>",
        "    <altitude>0</altitude>",
        "    <heading>0</heading>",
        "    <tilt>0</tilt>",
        f"    <range>{range_evo_m:.0f}</range>",
        "    <altitudeMode>clampToGround</altitudeMode>",
        "  </LookAt>",
        f"  <description>{_kml_cdata(desc_doc_evo)}</description>",
        '  <Style id="style-limite">',
        "    <LineStyle><color>ff321c69</color><width>2.5</width></LineStyle>",
        "    <PolyStyle><color>15321c69</color><fill>1</fill><outline>1</outline></PolyStyle>",
        "  </Style>",
        '  <Style id="style-iso-abat">',
        "    <LineStyle><color>ff0000b3</color><width>2.2</width></LineStyle>",
        "    <IconStyle><scale>0</scale></IconStyle>",
        "    <LabelStyle><scale>0.85</scale><color>ff8888ff</color></LabelStyle>",
        "  </Style>",
        '  <Style id="style-iso-recup">',
        "    <LineStyle><color>ffcc5500</color><width>2.2</width></LineStyle>",
        "    <IconStyle><scale>0</scale></IconStyle>",
        "    <LabelStyle><scale>0.85</scale><color>ffffff88</color></LabelStyle>",
        "  </Style>",
        '  <Style id="style-iso-equil">',
        "    <LineStyle><color>ff503e2c</color><width>2.2</width></LineStyle>",
        "    <IconStyle><scale>0</scale></IconStyle>",
        "    <LabelStyle><scale>0.85</scale><color>ffffffff</color></LabelStyle>",
        "  </Style>",
    ]

    if delim_geom is not None:
        geom_kml = _geom_a_kml(delim_geom)
        if geom_kml:
            kml.append("  <Folder><name>1. Límite del Acuífero</name>")
            kml.append("    <Placemark>")
            kml.append(f"      <name>Polígono Oficial ({clave_safe})</name>")
            kml.append("      <styleUrl>#style-limite</styleUrl>")
            kml.append(f"      {geom_kml}")
            kml.append("    </Placemark>")
            kml.append("  </Folder>")

    if img_evo_png:
        desc_evo_ov = (
            f"\n        <b>Cálculo Diferencial:</b> Δh = Carga({anio_t2}) - Carga({anio_t1})<br>"
            "Ráster con escala cromática divergente (Rojo: Abatimiento | Azul: Recuperación)\n      "
        )
        kml.append("  <Folder><name>2. Superficie de Abatimiento Δh (Ráster Divergente)</name>")
        kml.append("    <GroundOverlay>")
        kml.append(f"      <name>Variación Piezométrica Δh ({anio_t1} - {anio_t2})</name>")
        kml.append(f"      <description>{_kml_cdata(desc_evo_ov)}</description>")
        kml.append("      <Icon><href>evolucion_overlay.png</href></Icon>")
        kml.append("      <LatLonBox>")
        kml.append(f"        <north>{max_y:.6f}</north><south>{min_y:.6f}</south><east>{max_x:.6f}</east><west>{min_x:.6f}</west><rotation>0</rotation>")
        kml.append("      </LatLonBox>")
        kml.append("    </GroundOverlay>")
        kml.append("  </Folder>")

    feat_iso = _parse_geojson_features(geojson_iso_bytes)
    if feat_iso:
        kml.append(f"  <Folder><name>3. Isolíneas de Variación Δh ({len(feat_iso)} isolíneas)</name>")
        for feat in feat_iso:
            geom = feat.get("geometry", {})
            props = feat.get("properties", {})
            dh_val = float(props.get("DELTA_H_M", 0.0))
            tipo_iso_safe = html.escape(str(props.get("TIPO", "Abatimiento" if dh_val < 0 else "Recuperación")))
            style_iso = "#style-iso-abat" if dh_val < -1e-4 else ("#style-iso-recup" if dh_val > 1e-4 else "#style-iso-equil")

            geom_kml = _geom_a_kml(geom)
            mid_pt = _extraer_punto_medio(geom)
            if geom_kml:
                geom_final = (
                    f"<MultiGeometry>{geom_kml}<Point><altitudeMode>clampToGround</altitudeMode><coordinates>{mid_pt[0]},{mid_pt[1]},0</coordinates></Point></MultiGeometry>"
                    if mid_pt
                    else geom_kml
                )
                desc_iso_evo = f"\n        <b>Isolínea Diferencial Δh:</b> {dh_val:+.2f} m<br><b>Comportamiento:</b> {tipo_iso_safe}\n      "
                kml.append("    <Placemark>")
                kml.append(f"      <name>Δh = {dh_val:+.1f} m</name>")
                kml.append(f"      <styleUrl>{style_iso}</styleUrl>")
                kml.append(f"      <description>{_kml_cdata(desc_iso_evo)}</description>")
                kml.append(f"      {geom_final}")
                kml.append("    </Placemark>")
        kml.append("  </Folder>")

    df_pz_df = df_pz_evo if isinstance(df_pz_evo, pd.DataFrame) else pd.DataFrame(df_pz_evo if df_pz_evo else [])
    if df_pz_df is not None and not df_pz_df.empty:
        kml.append(f"  <Folder><name>4. Diagnóstico de Pozos ({len(df_pz_df)} pozos)</name>")
        for _, r in df_pz_df.iterrows():
            pz_nom = html.escape(str(r.get("Pozo", "Sin Nombre")))
            lat = _kmz_float(r.get("Latitud"), 0.0)
            lon = _kmz_float(r.get("Longitud"), 0.0)
            dh = _kmz_float(r.get("Delta_h_m"), 0.0)
            tasa = _kmz_float(r.get("Tasa_m_anio"), 0.0)
            cond = str(r.get("Condicion", "N/D"))
            cond_safe = html.escape(cond)

            col_p = r.get("Color")
            if not col_p or pd.isna(col_p):
                if "crítico" in cond.lower() or "severo" in cond.lower():
                    col_p = "#9f2241"
                elif "moderado" in cond.lower():
                    col_p = "#ea580c"
                elif "leve" in cond.lower():
                    col_p = "#f59e0b"
                elif "recuper" in cond.lower():
                    col_p = "#16a34a"
                else:
                    col_p = "#64748b"
            kml_col = _hex_a_kml_color(col_p, alpha="ff")

            c1_safe = html.escape(str(r.get(f"Carga_{anio_t1}_msnm", "N/D")))
            c2_safe = html.escape(str(r.get(f"Carga_{anio_t2}_msnm", "N/D")))

            desc_pz = f"""
            <div style="font-family:Arial,sans-serif;font-size:11px;min-width:220px;">
              <h4 style="color:#691C32;margin:0 0 4px 0;border-bottom:1px solid #CBD5E1;padding-bottom:2px;">📍 Pozo: {pz_nom}</h4>
              <table style="width:100%;border-collapse:collapse;font-size:10.5px;">
                <tr><td style="color:#64748b;">Condición:</td><td><b>{cond_safe}</b></td></tr>
                <tr><td style="color:#64748b;">Variación Neta (Δh):</td><td><b>{dh:+.2f} m</b></td></tr>
                <tr><td style="color:#64748b;">Tasa Promedio Anual:</td><td><b>{tasa:+.2f} m/año</b></td></tr>
                <tr><td style="color:#64748b;">Nivel en {anio_t1}:</td><td>{c1_safe} msnm</td></tr>
                <tr><td style="color:#64748b;">Nivel en {anio_t2}:</td><td>{c2_safe} msnm</td></tr>
                <tr><td style="color:#64748b;">Coordenadas:</td><td>{lat:.5f}, {lon:.5f}</td></tr>
              </table>
            </div>
            """
            kml.append("    <Placemark>")
            kml.append(f"      <name>{pz_nom} ({dh:+.1f} m | {tasa:+.2f} m/a)</name>")
            kml.append("      <Style>")
            kml.append(f'        <IconStyle><scale>0.85</scale><color>{kml_col}</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>')
            kml.append("        <LabelStyle><scale>0.75</scale><color>ffffffff</color></LabelStyle>")
            kml.append("      </Style>")
            kml.append(f"      <description>{_kml_cdata(desc_pz)}</description>")
            kml.append(f"      <Point><altitudeMode>clampToGround</altitudeMode><coordinates>{lon},{lat},0</coordinates></Point>")
            kml.append("    </Placemark>")
        kml.append("  </Folder>")

    if geojson_repda_str:
        kml.extend(_construir_kml_repda(geojson_repda_str))
    if geojson_geo:
        kml.extend(_construir_kml_geologia(geojson_geo))

    kml.append("</Document>")
    kml.append("</kml>")
    kml_str = chr(10).join(kml)

    buf_kmz = io.BytesIO()
    with zipfile.ZipFile(buf_kmz, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", kml_str.encode("utf-8"))
        if img_evo_png:
            zf.writestr("evolucion_overlay.png", img_evo_png)
    buf_kmz.seek(0)
    return buf_kmz.getvalue()


def generar_kmz_cobertura(
    clave_actual, nombre_acuifero, radio_km,
    geojson_ciega, geojson_cubierta,
    df_pozos, df_propuestas, delim_geom=None, res_metricas=None,
    geojson_geo=None, geojson_repda=None,
):
    nombre_acuifero_safe = html.escape(str(nombre_acuifero))
    clave_safe = html.escape(str(clave_actual))
    metricas = res_metricas or {}
    area_tot = metricas.get("area_total_km2", 0.0)
    area_cie = metricas.get("area_ciega_km2", 0.0)
    pct_cie = metricas.get("pct_ciega", 0.0)
    pct_cub = metricas.get("pct_cubierta", 0.0)
    km2_pz = metricas.get("km2_por_pozo", 0.0)

    lookat_lines = []
    if delim_geom is not None and not delim_geom.is_empty:
        c_lon = float(delim_geom.centroid.x)
        c_lat = float(delim_geom.centroid.y)
        minx_c, miny_c, maxx_c, maxy_c = delim_geom.bounds
        dx_c = (maxx_c - minx_c) * 111320.0 * math.cos(math.radians(c_lat))
        dy_c = (maxy_c - miny_c) * 110574.0
        range_cob_m = max(30000.0, max(dx_c, dy_c) * 1.5)
        lookat_lines = [
            "  <LookAt>",
            f"    <longitude>{c_lon:.6f}</longitude>",
            f"    <latitude>{c_lat:.6f}</latitude>",
            "    <altitude>0</altitude>",
            "    <heading>0</heading>",
            "    <tilt>0</tilt>",
            f"    <range>{range_cob_m:.0f}</range>",
            "    <altitudeMode>clampToGround</altitudeMode>",
            "  </LookAt>",
        ]

    desc_doc_cob = (
        '\n    <div style="font-family:Arial,sans-serif;font-size:12px;color:#1e293b;max-width:320px;">\n'
        f'      <h3 style="color:#691C32;margin:0 0 6px 0;border-bottom:2px solid #691C32;padding-bottom:4px;">Acuífero {clave_safe} - {nombre_acuifero_safe}</h3>\n'
        f'      <p style="margin:4px 0;"><b>Superficie Total:</b> {area_tot:,.1f} km²</p>\n'
        f'      <p style="margin:4px 0;"><b>Radio de Representatividad:</b> {radio_km:.1f} km</p>\n'
        f'      <p style="margin:4px 0;"><b>Cobertura de Monitoreo:</b> <span style="color:#16a34a;font-weight:700;">{pct_cub:.1f}%</span></p>\n'
        f'      <p style="margin:4px 0;"><b>Zonas Ciegas (Sin Datos):</b> <span style="color:#dc2626;font-weight:700;">{pct_cie:.1f}% ({area_cie:,.1f} km²)</span></p>\n'
        f'      <p style="margin:4px 0;"><b>Densidad Media:</b> 1 pozo c/{km2_pz:.1f} km²</p>\n'
        '      <p style="font-size:10.5px;color:#64748b;margin-top:6px;">Generado por la Plataforma Oficial de Geohidrología y Balances de Aguas Subterráneas.</p>\n'
        '    </div>\n  '
    )

    kml = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document>",
        f"  <name>Cobertura y Zonas Ciegas (R={radio_km:.1f} km) - {clave_safe} {nombre_acuifero_safe}</name>",
        "  <open>1</open>",
    ] + lookat_lines + [
        f"  <description>{_kml_cdata(desc_doc_cob)}</description>",
        '  <Style id="style-limite">',
        "    <LineStyle><color>ff321c69</color><width>2.5</width></LineStyle>",
        "    <PolyStyle><color>10321c69</color><fill>1</fill><outline>1</outline></PolyStyle>",
        "  </Style>",
        '  <Style id="style-ciega">',
        "    <LineStyle><color>ff1111cc</color><width>2.0</width></LineStyle>",
        "    <PolyStyle><color>731111cc</color><fill>1</fill><outline>1</outline></PolyStyle>",
        "  </Style>",
        '  <Style id="style-cubierta">',
        "    <LineStyle><color>ff228822</color><width>1.5</width></LineStyle>",
        "    <PolyStyle><color>4d22aa22</color><fill>1</fill><outline>1</outline></PolyStyle>",
        "  </Style>",
        '  <Style id="style-pozo-exist">',
        '    <IconStyle><scale>0.85</scale><color>ffd07000</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>',
        "    <LabelStyle><scale>0.75</scale><color>ffffffff</color></LabelStyle>",
        "  </Style>",
        '  <Style id="style-pozo-prop">',
        '    <IconStyle><scale>1.0</scale><color>ff0099ff</color><Icon><href>https://maps.google.com/mapfiles/kml/shapes/target.png</href></Icon></IconStyle>',
        "    <LabelStyle><scale>0.8</scale><color>ffffffff</color></LabelStyle>",
        "  </Style>",
    ]

    if delim_geom is not None:
        geom_kml = _geom_a_kml(delim_geom)
        if geom_kml:
            kml.append("  <Folder><name>1. Límite del Acuífero</name>")
            kml.append("    <Placemark>")
            kml.append(f"      <name>Polígono Oficial ({area_tot:,.1f} km²)</name>")
            kml.append("      <styleUrl>#style-limite</styleUrl>")
            kml.append(f"      {geom_kml}")
            kml.append("    </Placemark>")
            kml.append("  </Folder>")

    feat_cie = _parse_geojson_features(geojson_ciega)
    if feat_cie:
        kml.append(f"  <Folder><name>2. Zonas Ciegas de Monitoreo (Sin Cobertura: {pct_cie:.1f}%)</name>")
        for idx, feat in enumerate(feat_cie):
            geom = feat.get("geometry", {})
            geom_kml = _geom_a_kml(geom)
            if geom_kml:
                kml.append("    <Placemark>")
                kml.append(f"      <name>Zona Ciega #{idx + 1}</name>")
                kml.append("      <styleUrl>#style-ciega</styleUrl>")
                kml.append("      <description><![CDATA[")
                kml.append('        <div style="font-family:Arial,sans-serif;font-size:11px;">')
                kml.append('          <b style="color:#b91c1c;">⚠️ Vacío de Información Geohidrológica</b><br>')
                kml.append("          Esta región carece de pozos de observación activos en el radio especificado.<br>")
                kml.append("          Cualquier interpolación espacial en este sector incurre en alta incertidumbre.")
                kml.append("        </div>")
                kml.append("      ]]></description>")
                kml.append(f"      {geom_kml}")
                kml.append("    </Placemark>")
        kml.append("  </Folder>")

    feat_cub = _parse_geojson_features(geojson_cubierta)
    if feat_cub:
        kml.append(f"  <Folder><name>3. Cobertura Activa de Pozos (Radio R={radio_km:.1f} km: {pct_cub:.1f}%)</name>")
        for idx, feat in enumerate(feat_cub):
            geom = feat.get("geometry", {})
            geom_kml = _geom_a_kml(geom)
            if geom_kml:
                kml.append("    <Placemark>")
                kml.append(f"      <name>Polígono Cobertura #{idx + 1}</name>")
                kml.append("      <styleUrl>#style-cubierta</styleUrl>")
                kml.append("      <description><![CDATA[")
                kml.append('        <div style="font-family:Arial,sans-serif;font-size:11px;">')
                kml.append(f'          <b>Superficie Monitoreada</b><br>Radio de Influencia: <b>{radio_km:.1f} km</b>')
                kml.append("        </div>")
                kml.append("      ]]></description>")
                kml.append(f"      {geom_kml}")
                kml.append("    </Placemark>")
        kml.append("  </Folder>")

    df_pz_ex = df_pozos if isinstance(df_pozos, pd.DataFrame) else pd.DataFrame(df_pozos if df_pozos else [])
    if df_pz_ex is not None and not df_pz_ex.empty:
        kml.append(f"  <Folder><name>4. Pozos de Monitoreo Existentes ({len(df_pz_ex)} pozos)</name>")
        for _, r in df_pz_ex.iterrows():
            pz_nom = html.escape(str(r.get("Pozo", "Sin Nombre")))
            lat = _kmz_float(r.get("Latitud"), 0.0)
            lon = _kmz_float(r.get("Longitud"), 0.0)
            desc_pz_ex = f"\n        <b>Pozo de Monitoreo:</b> {pz_nom}<br>Radio de Cobertura: {radio_km:.1f} km<br>Coord: {lat:.5f}, {lon:.5f}\n      "
            kml.append("    <Placemark>")
            kml.append(f"      <name>{pz_nom}</name>")
            kml.append("      <styleUrl>#style-pozo-exist</styleUrl>")
            kml.append(f"      <description>{_kml_cdata(desc_pz_ex)}</description>")
            kml.append(f"      <Point><altitudeMode>clampToGround</altitudeMode><coordinates>{lon},{lat},0</coordinates></Point>")
            kml.append("    </Placemark>")
        kml.append("  </Folder>")

    df_pr = df_propuestas if isinstance(df_propuestas, pd.DataFrame) else pd.DataFrame(df_propuestas if df_propuestas else [])
    if df_pr is not None and not df_pr.empty:
        kml.append(f"  <Folder><name>5. Propuestas de Nuevos Pozos ({len(df_pr)} sitios prioritarios)</name>")
        for _, r in df_pr.iterrows():
            p_id = html.escape(str(r.get("ID", "Sitio")))
            lat = _kmz_float(r.get("Latitud"), 0.0)
            lon = _kmz_float(r.get("Longitud"), 0.0)
            area_v = _kmz_float(r.get("Area_Vacio_km2"), 0.0)
            dist_p = _kmz_float(r.get("Dist_Pozo_km"), 0.0)
            prio_safe = html.escape(str(r.get("Prioridad", "Media")))

            desc_prop = f"""
            <div style="font-family:Arial,sans-serif;font-size:11px;min-width:210px;">
              <h4 style="color:#ea580c;margin:0 0 4px 0;border-bottom:1px solid #CBD5E1;padding-bottom:2px;">🎯 Nuevo Sitio Propuesto: {p_id}</h4>
              <table style="width:100%;border-collapse:collapse;font-size:10.5px;">
                <tr><td style="color:#64748b;">Prioridad de Instalación:</td><td><b>{prio_safe}</b></td></tr>
                <tr><td style="color:#64748b;">Área de Vacío a Capturar:</td><td><b>{area_v:,.1f} km²</b></td></tr>
                <tr><td style="color:#64748b;">Distancia a Pozo Cercano:</td><td><b>{dist_p:.1f} km</b></td></tr>
                <tr><td style="color:#64748b;">Coordenadas:</td><td>{lat:.5f}, {lon:.5f}</td></tr>
              </table>
            </div>
            """
            kml.append("    <Placemark>")
            kml.append(f"      <name>Sitio Sugerido {p_id}</name>")
            kml.append("      <styleUrl>#style-pozo-prop</styleUrl>")
            kml.append(f"      <description>{_kml_cdata(desc_prop)}</description>")
            kml.append(f"      <Point><altitudeMode>clampToGround</altitudeMode><coordinates>{lon},{lat},0</coordinates></Point>")
            kml.append("    </Placemark>")
        kml.append("  </Folder>")

    if geojson_geo:
        kml.extend(_construir_kml_geologia(geojson_geo))
    if geojson_repda:
        kml.extend(_construir_kml_repda(geojson_repda))

    kml.append("</Document>")
    kml.append("</kml>")
    kml_str = chr(10).join(kml)

    buf_kmz = io.BytesIO()
    with zipfile.ZipFile(buf_kmz, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", kml_str.encode("utf-8"))
    buf_kmz.seek(0)
    return buf_kmz.getvalue()


def render_imagen_kriging(X, Y, Z_masked, bounds):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    buf = io.BytesIO()
    fig = plt.figure(figsize=(10, 10), frameon=False)
    try:
        ax = fig.add_axes([0, 0, 1, 1])
        ax.axis("off")
        ax.set_xlim(bounds[0][1], bounds[1][1])
        ax.set_ylim(bounds[0][0], bounds[1][0])

        ax.contourf(X, Y, Z_masked, levels=40, cmap="Blues")

        plt.savefig(buf, format="png", transparent=True, pad_inches=0)
    finally:
        plt.close(fig)

    vmin = float(np.nanmin(Z_masked)) if not np.isnan(np.nanmin(Z_masked)) else 0.0
    vmax = float(np.nanmax(Z_masked)) if not np.isnan(np.nanmax(Z_masked)) else 100.0
    return buf.getvalue(), vmin, vmax


def render_imagen_isolineas(X, Y, Z_masked, bounds, intervalo_iso, var_nombre, clave_actual="acuifero"):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    buf = io.BytesIO()
    contours = None
    fig = plt.figure(figsize=(10, 10), frameon=False)
    try:
        ax = fig.add_axes([0, 0, 1, 1])
        ax.axis("off")
        ax.set_xlim(bounds[0][1], bounds[1][1])
        ax.set_ylim(bounds[0][0], bounds[1][0])

        vmin = float(np.nanmin(Z_masked)) if not np.isnan(np.nanmin(Z_masked)) else 0.0
        vmax = float(np.nanmax(Z_masked)) if not np.isnan(np.nanmax(Z_masked)) else 100.0
        if intervalo_iso <= 0:
            intervalo_iso = 5.0

        niveles = np.arange(
            np.floor(vmin / intervalo_iso) * intervalo_iso,
            np.ceil(vmax / intervalo_iso) * intervalo_iso + intervalo_iso,
            intervalo_iso,
        )
        if len(niveles) < 2:
            niveles = np.linspace(vmin, vmax, 5)

        contours = ax.contour(X, Y, Z_masked, levels=niveles, colors="white", linestyles="dashed", linewidths=1.6, alpha=0.95)
        ax.clabel(contours, inline=True, fontsize=10.5, fmt="%1.1f", colors="#002B49")

        plt.savefig(buf, format="png", transparent=True, pad_inches=0)
    finally:
        plt.close(fig)

    features, line_geoms, cotas = [], [], []
    try:
        for level_val, segs in zip(contours.levels, contours.allsegs):
            for seg in segs:
                if len(seg) >= 2:
                    coords = [[round(float(pt[0]), 6), round(float(pt[1]), 6)] for pt in seg]
                    features.append({
                        "type": "Feature",
                        "geometry": {"type": "LineString", "coordinates": coords},
                        "properties": {"COTA_M": round(float(level_val), 2), "VARIABLE": var_nombre},
                    })
                    if GEOPANDAS_INSTALADO:
                        line_geoms.append(LineString(coords))
                        cotas.append(round(float(level_val), 2))
    except Exception:
        pass

    geojson_bytes = json.dumps({"type": "FeatureCollection", "features": features}, indent=2).encode("utf-8")
    shp_zip_bytes = None
    if GEOPANDAS_INSTALADO and line_geoms:
        df_iso = pd.DataFrame({"COTA_M": cotas, "VARIABLE": [var_nombre] * len(cotas)})
        gdf_iso = gpd.GeoDataFrame(df_iso, geometry=line_geoms, crs="EPSG:4326")
        shp_zip_bytes = empaquetar_shapefile_zip(gdf_iso, f"isopiezas_{clave_actual}")

    return buf.getvalue(), geojson_bytes, shp_zip_bytes


def render_imagen_vectores(X, Y, Z, grid_x, grid_y, bounds, variable, densidad_flujo, inside_mask, transmisividad=0.0, clave_actual="acuifero"):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    lat_media = float(np.mean(grid_y))
    m_por_deg_lat = 111132.954
    m_por_deg_lon = 111412.84 * np.cos(np.radians(lat_media))

    step_x_m = float(abs(grid_x[1] - grid_x[0])) * m_por_deg_lon if len(grid_x) > 1 else 100.0
    step_y_m = float(abs(grid_y[1] - grid_y[0])) * m_por_deg_lat if len(grid_y) > 1 else 100.0

    dy, dx = np.gradient(Z, step_y_m, step_x_m)
    Vx, Vy = (-dx, -dy) if variable == "Carga_Hidraulica" else (dx, dy)

    magnitude = np.sqrt(Vx**2 + Vy**2)
    campo_constante = not bool(np.any(~np.isnan(magnitude) & (magnitude > 1e-12)))
    magnitude_seg = np.where(magnitude > 1e-12, magnitude, 1e-10)
    Vx_norm, Vy_norm = np.where(magnitude > 1e-12, Vx / magnitude_seg, 0.0), np.where(magnitude > 1e-12, Vy / magnitude_seg, 0.0)

    resolucion = len(grid_x)
    paso = max(1, int(resolucion / max(4, densidad_flujo)))

    X_sub = X[::paso, ::paso]
    Y_sub = Y[::paso, ::paso]
    Vx_sub = Vx_norm[::paso, ::paso]
    Vy_sub = Vy_norm[::paso, ::paso]
    Mag_sub = magnitude[::paso, ::paso]
    inside_sub = inside_mask[::paso, ::paso]

    lon_span = max(1e-6, float(bounds[1][1] - bounds[0][1]))
    lat_span = max(1e-6, float(bounds[1][0] - bounds[0][0]))
    aspect_web = max(0.1, (lon_span * np.cos(np.radians(lat_media))) / lat_span)
    buf = io.BytesIO()
    validos = inside_sub & (~np.isnan(Mag_sub)) & (Mag_sub > 1e-12)
    fig = plt.figure(figsize=(10.0, max(2.5, min(20.0, 10.0 / aspect_web))), frameon=False)
    try:
        ax = fig.add_axes([0, 0, 1, 1])
        ax.axis("off")
        ax.set_xlim(bounds[0][1], bounds[1][1])
        ax.set_ylim(bounds[0][0], bounds[1][0])

        if not campo_constante and np.any(validos):
            ax.quiver(
                X_sub[validos], Y_sub[validos],
                Vx_sub[validos], Vy_sub[validos],
                Mag_sub[validos],
                cmap="Blues_r", alpha=0.85, angles="uv", scale=densidad_flujo * 1.8, width=0.0035, headwidth=3.5, headlength=4.5,
            )

        plt.savefig(buf, format="png", transparent=True, pad_inches=0)
    finally:
        plt.close(fig)

    if campo_constante or not np.any(validos):
        lons, lats, v_x, v_y, mags, azimut = [], [], [], [], [], []
    else:
        lons = X_sub[validos]
        lats = Y_sub[validos]
        v_x = Vx_sub[validos]
        v_y = Vy_sub[validos]
        mags = Mag_sub[validos]
        azimut = (np.degrees(np.arctan2(v_x, v_y)) + 360) % 360

    features_vec, points_geom, data_records = [], [], []
    for lo, la, vx, vy, mg, az in zip(lons, lats, v_x, v_y, mags, azimut):
        rec = {
            "LONGITUD": round(float(lo), 6), "LATITUD": round(float(la), 6),
            "GRADIENTE": round(float(mg), 6), "GRAD_M_KM": round(float(mg) * 1000.0, 3),
            "AZIMUT_DEG": round(float(az), 1),
            "VX": round(float(vx), 5), "VY": round(float(vy), 5),
        }
        if transmisividad > 0:
            rec["TRANSMISIVIDAD_M2_DIA"] = round(float(transmisividad), 2)
            rec["CAUDAL_UNIT_M2_DIA"] = round(float(transmisividad * float(mg)), 3)
        data_records.append(rec)
        features_vec.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [rec["LONGITUD"], rec["LATITUD"]]},
            "properties": rec,
        })
        if GEOPANDAS_INSTALADO:
            points_geom.append(Point(rec["LONGITUD"], rec["LATITUD"]))

    geojson_bytes = json.dumps({"type": "FeatureCollection", "features": features_vec}, indent=2).encode("utf-8")
    shp_zip_bytes = None
    if GEOPANDAS_INSTALADO and points_geom:
        gdf_vec = gpd.GeoDataFrame(pd.DataFrame(data_records), geometry=points_geom, crs="EPSG:4326")
        gdf_vec_shp = gdf_vec.rename(columns={"TRANSMISIVIDAD_M2_DIA": "TRANS_M2D", "CAUDAL_UNIT_M2_DIA": "Q_UNIT_M2D"})
        shp_zip_bytes = empaquetar_shapefile_zip(gdf_vec_shp, f"vectores_flujo_{clave_actual}")

    return buf.getvalue(), geojson_bytes, shp_zip_bytes


def render_imagen_evolucion_divergente(X, Y, delta_Z_masked, bounds):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import TwoSlopeNorm

    buf = io.BytesIO()
    fig = plt.figure(figsize=(10, 10), frameon=False)
    try:
        ax = fig.add_axes([0, 0, 1, 1])
        ax.axis("off")
        ax.set_xlim(bounds[0][1], bounds[1][1])
        ax.set_ylim(bounds[0][0], bounds[1][0])

        val_valid = delta_Z_masked[~np.isnan(delta_Z_masked)]
        if len(val_valid) == 0:
            vmin, vmax = -5.0, 5.0
        else:
            vmin = float(np.min(val_valid))
            vmax = float(np.max(val_valid))

        if vmin >= 0:
            vmin = -0.05
        if vmax <= 0:
            vmax = 0.05

        try:
            norm = TwoSlopeNorm(vcenter=0.0, vmin=vmin, vmax=vmax)
            ax.contourf(X, Y, delta_Z_masked, levels=50, cmap="RdBu", norm=norm, extend="both")
        except Exception:
            ax.contourf(X, Y, delta_Z_masked, levels=50, cmap="RdBu", extend="both")

        plt.savefig(buf, format="png", transparent=True, pad_inches=0)
    finally:
        plt.close(fig)

    return buf.getvalue(), vmin, vmax


def render_imagen_isolineas_evolucion(X, Y, delta_Z_masked, bounds, intervalo_iso, clave_actual):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    buf = io.BytesIO()
    contours_all = []
    fig = plt.figure(figsize=(10, 10), frameon=False)
    try:
        ax = fig.add_axes([0, 0, 1, 1])
        ax.axis("off")
        ax.set_xlim(bounds[0][1], bounds[1][1])
        ax.set_ylim(bounds[0][0], bounds[1][0])

        val_valid = delta_Z_masked[~np.isnan(delta_Z_masked)]
        if len(val_valid) == 0:
            vmin, vmax = -5.0, 5.0
        else:
            vmin = float(np.min(val_valid))
            vmax = float(np.max(val_valid))

        if intervalo_iso <= 0:
            intervalo_iso = 2.0

        min_cota = np.floor(vmin / intervalo_iso) * intervalo_iso
        max_cota = np.ceil(vmax / intervalo_iso) * intervalo_iso
        niveles = np.arange(min_cota, max_cota + intervalo_iso * 0.5, intervalo_iso)
        if len(niveles) < 2:
            niveles = np.linspace(vmin, vmax, 5)

        niveles_neg = [round(float(n), 2) for n in niveles if n < -1e-4]
        niveles_cero = [round(float(n), 2) for n in niveles if abs(n) <= 1e-4]
        niveles_pos = [round(float(n), 2) for n in niveles if n > 1e-4]

        if niveles_neg:
            c_neg = ax.contour(X, Y, delta_Z_masked, levels=niveles_neg, colors="#990000", linestyles="solid", linewidths=1.8, alpha=0.95)
            ax.clabel(c_neg, inline=True, fontsize=10, fmt="%.1f m", colors="#660000")
            contours_all.append(c_neg)
        if niveles_cero:
            c_cero = ax.contour(X, Y, delta_Z_masked, levels=niveles_cero, colors="#2C3E50", linestyles="solid", linewidths=2.2, alpha=0.95)
            ax.clabel(c_cero, inline=True, fontsize=10.5, fmt="0.0 m (Equilibrio)", colors="#1A252F")
            contours_all.append(c_cero)
        if niveles_pos:
            c_pos = ax.contour(X, Y, delta_Z_masked, levels=niveles_pos, colors="#0055AA", linestyles="dashed", linewidths=1.8, alpha=0.95)
            ax.clabel(c_pos, inline=True, fontsize=10, fmt="+%.1f m", colors="#003366")
            contours_all.append(c_pos)

        plt.savefig(buf, format="png", transparent=True, pad_inches=0)
    finally:
        plt.close(fig)

    features, line_geoms, cotas = [], [], []
    for cnt in contours_all:
        try:
            for level_val, segs in zip(cnt.levels, cnt.allsegs):
                for seg in segs:
                    if len(seg) >= 2:
                        coords = [[round(float(pt[0]), 6), round(float(pt[1]), 6)] for pt in seg]
                        tipo_cota = "Abatimiento" if level_val < -1e-4 else ("Equilibrio" if abs(level_val) <= 1e-4 else "Recuperación")
                        features.append({
                            "type": "Feature",
                            "geometry": {"type": "LineString", "coordinates": coords},
                            "properties": {"DELTA_H_M": round(float(level_val), 2), "TIPO": tipo_cota},
                        })
                        if GEOPANDAS_INSTALADO:
                            line_geoms.append(LineString(coords))
                            cotas.append(round(float(level_val), 2))
        except Exception:
            pass

    geojson_bytes = json.dumps({"type": "FeatureCollection", "features": features}, indent=2).encode("utf-8")
    shp_zip_bytes = None
    if GEOPANDAS_INSTALADO and line_geoms:
        df_iso = pd.DataFrame({"DELTA_H_M": cotas, "TIPO": ["Abatimiento" if c < -1e-4 else ("Equilibrio" if abs(c) <= 1e-4 else "Recuperación") for c in cotas]})
        gdf_iso = gpd.GeoDataFrame(df_iso, geometry=line_geoms, crs="EPSG:4326")
        shp_zip_bytes = empaquetar_shapefile_zip(gdf_iso, f"isolineas_delta_h_{clave_actual}")

    return buf.getvalue(), geojson_bytes, shp_zip_bytes
