# -*- coding: utf-8 -*-
"""
Exportador KMZ puro para el Visor SIG de Acuíferos (`pages/3`).
Desacoplado de la UI de Streamlit y reutilizando `utils.formatters.reparar_mojibake`.
"""

import io
import re
import zipfile
from xml.sax.saxutils import escape

import pandas as pd

from utils.formatters import reparar_mojibake as _reparar_mojibake_utf8


def _limpiar_xml_mojibake(texto) -> str:
    if texto is None:
        return ""
    s = _reparar_mojibake_utf8(str(texto).strip())
    return escape(str(s))


def _kml_cdata(html_fragment: str) -> str:
    """Envuelve HTML en CDATA neutralizando secuencias ']]>' que rompen el XML."""
    seguro = str(html_fragment or "").replace("]]>", "]]]]><![CDATA[>")
    return f"<![CDATA[{seguro}]]>"


def _hex_a_kml_color(hex_str, opacidad_hex="ff") -> str:
    hex_clean = str(hex_str or "").lstrip("#")
    if len(hex_clean) == 6:
        r, g, b = hex_clean[0:2], hex_clean[2:4], hex_clean[4:6]
        return f"{opacidad_hex}{b}{g}{r}".lower()
    return f"{opacidad_hex}ffffff"


def _generar_html_atributos(row, cols_ignorar=None) -> str:
    if cols_ignorar is None:
        cols_ignorar = {"geometry", "CLV_TEMP", "CLV_ACUI"}
    filas = []
    for col in row.index:
        if col in cols_ignorar:
            continue
        val = row[col]
        if pd.isna(val) or str(val).strip() in ("", "None", "nan", "NaT", "-"):
            continue
        nom_col = escape(str(col).replace("_", " ").strip().title())
        val_limpio = _limpiar_xml_mojibake(val)
        filas.append(f"""
        <tr style="border-bottom: 1px solid #e2e8f0;">
            <td style="font-weight: 600; color: #4a5568; padding: 4px 8px; background-color: #f7fafc; width: 40%;">{nom_col}</td>
            <td style="color: #1a202c; padding: 4px 8px;">{val_limpio}</td>
        </tr>
        """)
    if not filas:
        return ""
    return f"""
    <div style="font-family: 'Segoe UI', Arial, sans-serif; font-size: 11px; max-width: 380px;">
        <table style="width: 100%; border-collapse: collapse; border: 1px solid #cbd5e0; margin-top: 4px;">
            {"".join(filas)}
        </table>
    </div>
    """


def _coords_a_kml(geom) -> str:
    if geom is None or geom.is_empty:
        return ""
    gt = geom.geom_type
    if gt == "Point":
        return f"<Point><coordinates>{geom.x},{geom.y},0</coordinates></Point>"
    if gt == "MultiPoint":
        return "<MultiGeometry>" + "".join(_coords_a_kml(pt) for pt in geom.geoms) + "</MultiGeometry>"
    if gt == "Polygon":
        ext = " ".join(f"{c[0]},{c[1]},0" for c in geom.exterior.coords)
        res = [
            f"<Polygon><tessellate>1</tessellate><outerBoundaryIs><LinearRing><coordinates>{ext}</coordinates></LinearRing></outerBoundaryIs>"
        ]
        for interior in geom.interiors:
            inte = " ".join(f"{c[0]},{c[1]},0" for c in interior.coords)
            res.append(f"<innerBoundaryIs><LinearRing><coordinates>{inte}</coordinates></LinearRing></innerBoundaryIs>")
        res.append("</Polygon>")
        return "".join(res)
    if gt == "MultiPolygon":
        return "<MultiGeometry>" + "".join(_coords_a_kml(poly) for poly in geom.geoms) + "</MultiGeometry>"
    if gt in ("LineString", "LinearRing"):
        pts = " ".join(f"{c[0]},{c[1]},0" for c in geom.coords)
        return f"<LineString><tessellate>1</tessellate><coordinates>{pts}</coordinates></LineString>"
    if gt == "MultiLineString":
        return "<MultiGeometry>" + "".join(_coords_a_kml(ls) for ls in geom.geoms) + "</MultiGeometry>"
    if gt == "GeometryCollection":
        partes = [_coords_a_kml(sub) for sub in geom.geoms]
        return "<MultiGeometry>" + "".join(p for p in partes if p) + "</MultiGeometry>"
    return ""


def _kml_icon_href(tipo_canon: str) -> str:
    if tipo_canon.startswith("Tanque"):
        return "http://maps.google.com/mapfiles/kml/shapes/placemark_square.png"
    if tipo_canon.startswith("PTAR"):
        return "http://maps.google.com/mapfiles/kml/shapes/triangle.png"
    return "http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png"


def exportar_acuifero_a_kmz(
    clave_ac,
    nom_ac,
    datos_ac,
    capas_seleccionadas,
    diccionario_capas,
    marcadores,
    colores_infra=None,
    capas_usuario=None,
    *,
    tipos_infra=None,
    resolver_color_fn=None,
    clasificar_tipo_fn=None,
    obtener_capa_fn=None,
) -> bytes:
    """Construye el paquete KMZ con límite oficial, marcadores, capas seleccionadas y capas de usuario."""
    tipos_lista = list(tipos_infra or ("Pozo existente", "Pozo requerido", "PTAR existente", "PTAR requerido", "Tanque existente", "Tanque requerido"))
    resolver_color = resolver_color_fn or (lambda _t, _c=None, _o=None: _o or "#9f2241")
    clasificar_tipo = clasificar_tipo_fn or (lambda t: t if t in tipos_lista else tipos_lista[0])

    cve_limpia = _limpiar_xml_mojibake(clave_ac)
    nom_limpio = _limpiar_xml_mojibake(nom_ac)

    kml = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document>",
        f"<name>{cve_limpia} - {nom_limpio}</name>",
        """
    <Style id="estilo_acuifero">
        <LineStyle><color>ff76521a</color><width>3.5</width></LineStyle>
        <PolyStyle><color>22cc8631</color></PolyStyle>
    </Style>
    <Style id="estilo_localidades">
        <LineStyle><color>ff321c69</color><width>1.2</width></LineStyle>
        <PolyStyle><color>665c95bc</color></PolyStyle>
    </Style>
    """,
    ]

    colores_base_kml = {}
    for tipo_canon in tipos_lista:
        slug = re.sub(r"[^a-z0-9]+", "_", tipo_canon.lower()).strip("_")
        hex_c = resolver_color(tipo_canon, colores_infra)
        colores_base_kml[tipo_canon] = (f"pto_{slug}", hex_c)
        kml.append(f"""
        <Style id="pto_{slug}">
            <IconStyle><color>{_hex_a_kml_color(hex_c)}</color><scale>1.1</scale><Icon><href>{_kml_icon_href(tipo_canon)}</href></Icon></IconStyle>
            <LabelStyle><scale>0.85</scale></LabelStyle>
        </Style>
        """)

    for nombre_capa in capas_seleccionadas:
        id_arc, col_hex, _ = diccionario_capas[nombre_capa]
        if id_arc != "localidades":
            line_kml = _hex_a_kml_color(col_hex, opacidad_hex="ff")
            poly_kml = _hex_a_kml_color(col_hex, opacidad_hex="4d")
            kml.append(f"""
            <Style id="estilo_{id_arc}">
                <LineStyle><color>{line_kml}</color><width>2</width></LineStyle>
                <PolyStyle><color>{poly_kml}</color></PolyStyle>
            </Style>
            """)

    kml.append("<Folder><name>Límite Oficial</name>")
    tabla_acuifero = _generar_html_atributos(datos_ac, cols_ignorar={"geometry", "label_busqueda"})
    desc_ac = _kml_cdata(f'<h4 style="margin: 0 0 6px 0; color: #691C32;">Polígono Oficial del Acuífero</h4>{tabla_acuifero}')
    kml.append(f"""
    <Placemark>
        <name>{cve_limpia} - {nom_limpio}</name>
        <styleUrl>#estilo_acuifero</styleUrl>
        <description>{desc_ac}</description>
        {_coords_a_kml(datos_ac.geometry)}
    </Placemark>
    """)
    kml.append("</Folder>")

    if marcadores:
        kml.append("<Folder><name>Puntos de Referencia y Pozos</name>")
        for pt in marcadores:
            n_pt = _limpiar_xml_mojibake(str(pt.get("nombre", "Punto")))
            t_pt = str(pt.get("tipo", "Pozo existente"))
            tipo_canon = clasificar_tipo(t_pt)
            style_id, base_hex = colores_base_kml[tipo_canon]
            color_eff = resolver_color(t_pt, colores_infra, pt.get("color_hex"))
            if color_eff.lower() != base_hex.lower():
                estilo_kml = (
                    f'<Style><IconStyle><color>{_hex_a_kml_color(color_eff)}</color><scale>1.1</scale>'
                    f'<Icon><href>{_kml_icon_href(tipo_canon)}</href></Icon></IconStyle><LabelStyle><scale>0.85</scale></LabelStyle></Style>'
                )
            else:
                estilo_kml = f"<styleUrl>#{style_id}</styleUrl>"
            lat, lon = pt.get("lat"), pt.get("lon")
            desc_pt = _kml_cdata(f"""
                <h4 style="margin: 0 0 6px 0; color: #691C32;">{n_pt}</h4>
                <table style="width: 100%; border-collapse: collapse; font-family: 'Segoe UI', sans-serif; font-size: 11px;">
                    <tr style="border-bottom: 1px solid #e2e8f0;"><td style="font-weight: bold; padding: 3px;">Tipo:</td><td>{_limpiar_xml_mojibake(t_pt)}</td></tr>
                    <tr style="border-bottom: 1px solid #e2e8f0;"><td style="font-weight: bold; padding: 3px;">Latitud:</td><td>{lat:.5f}</td></tr>
                    <tr><td style="font-weight: bold; padding: 3px;">Longitud:</td><td>{lon:.5f}</td></tr>
                </table>
            """)
            kml.append(f"""
            <Placemark>
                <name>{n_pt}</name>
                {estilo_kml}
                <description>{desc_pt}</description>
                <Point><coordinates>{lon},{lat},0</coordinates></Point>
            </Placemark>
            """)
        kml.append("</Folder>")

    if obtener_capa_fn is not None:
        for nombre_capa in capas_seleccionadas:
            id_archivo, _color_hex, campo_nombre = diccionario_capas[nombre_capa]
            frac_local = obtener_capa_fn(id_archivo, clave_ac)

            if frac_local is not None and not frac_local.empty:
                nombre_carpeta = _limpiar_xml_mojibake(nombre_capa)
                kml.append(f"<Folder><name>{nombre_carpeta}</name>")

                col_nombre = campo_nombre if campo_nombre in frac_local.columns else frac_local.columns[0]
                estilo_url = "#estilo_localidades" if id_archivo == "localidades" else f"#estilo_{id_archivo}"

                for _, row in frac_local.iterrows():
                    nom_elem = _limpiar_xml_mojibake(row.get(col_nombre, nombre_capa))
                    geom_kml = _coords_a_kml(row.geometry)
                    tabla_html = _generar_html_atributos(row)
                    if geom_kml:
                        desc_el = _kml_cdata(f"""
                            <h4 style="margin: 0 0 6px 0; color: #691C32;">{nom_elem}</h4>
                            <span style="font-size: 10px; color: #718096; font-style: italic;">Capa: {nombre_carpeta}</span>
                            {tabla_html}
                        """)
                        kml.append(f"""
                        <Placemark>
                            <name>{nom_elem}</name>
                            <styleUrl>{estilo_url}</styleUrl>
                            <description>{desc_el}</description>
                            {geom_kml}
                        </Placemark>
                        """)
                kml.append("</Folder>")

    if capas_usuario:
        from shapely.geometry import shape as _shapely_shape
        for idx_cu, cu in enumerate(capas_usuario):
            c_nom = _limpiar_xml_mojibake(cu.get("nombre", f"Capa {idx_cu + 1}"))
            c_hex = str(cu.get("color", "#9f2241"))
            c_op = max(0, min(255, int(round(float(cu.get("opacidad", 0.25)) * 255))))
            op_hex = f"{c_op:02x}"
            sid = f"estilo_usr_{idx_cu}"
            kml.append(f"""
            <Style id="{sid}">
                <LineStyle><color>{_hex_a_kml_color(c_hex, 'ff')}</color><width>3</width></LineStyle>
                <PolyStyle><color>{_hex_a_kml_color(c_hex, op_hex)}</color></PolyStyle>
                <IconStyle><color>{_hex_a_kml_color(c_hex, 'ff')}</color><scale>1.0</scale><Icon><href>http://maps.google.com/mapfiles/kml/shapes/placemark_circle.png</href></Icon></IconStyle>
            </Style>
            """)
            feats_cu = (cu.get("geojson") or {}).get("features") or []
            if feats_cu:
                kml.append(f"<Folder><name>{c_nom}</name>")
                for f_i, feat in enumerate(feats_cu):
                    geom_raw = feat.get("geometry")
                    if not geom_raw:
                        continue
                    try:
                        g_obj = _shapely_shape(geom_raw)
                        g_kml = _coords_a_kml(g_obj)
                    except Exception:
                        g_kml = ""
                    if g_kml:
                        props_f = feat.get("properties") or {}
                        nom_f = _limpiar_xml_mojibake(
                            next((props_f[k] for k in ("Name", "name", "nombre", "NOMBRE", "NOMGEO") if props_f.get(k)), f"{cu.get('nombre', 'Elemento')} #{f_i + 1}")
                        )
                        kml.append(f"<Placemark><name>{nom_f}</name><styleUrl>#{sid}</styleUrl>{g_kml}</Placemark>")
                kml.append("</Folder>")

    kml.append("</Document></kml>")
    kmz_buffer = io.BytesIO()
    with zipfile.ZipFile(kmz_buffer, "w", compression=zipfile.ZIP_DEFLATED) as kmz:
        kmz.writestr("doc.kml", "\n".join(kml).encode("utf-8"))
    return kmz_buffer.getvalue()
