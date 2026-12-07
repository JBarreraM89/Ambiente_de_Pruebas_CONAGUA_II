# -*- coding: utf-8 -*-
"""
Generación del Dictamen Geohidrológico y Auditoría de la Red Piezométrica (.docx).
"""

import datetime
import io
import pandas as pd

try:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor
    from core.word_utils import activar_ortografia_y_gramatica_es_mx

    DOCX_DISPONIBLE = True
except ImportError:
    DOCX_DISPONIBLE = False


def _formatear_celda_dictamen(celda, texto, fondo_hex=None, negrita=False, tamano_pt=9, alineacion=None, color_hex="1E293B", cursiva=False):
    if alineacion is None and DOCX_DISPONIBLE:
        alineacion = WD_ALIGN_PARAGRAPH.LEFT
    tcPr = celda._tc.get_or_add_tcPr()
    tcVAlign = tcPr.find(qn("w:vAlign"))
    if tcVAlign is None:
        tcVAlign = OxmlElement("w:vAlign")
        tcPr.append(tcVAlign)
    tcVAlign.set(qn("w:val"), "center")

    if fondo_hex:
        shd = tcPr.find(qn("w:shd"))
        if shd is not None:
            tcPr.remove(shd)
        tcShd = OxmlElement("w:shd")
        tcShd.set(qn("w:val"), "clear")
        tcShd.set(qn("w:color"), "auto")
        tcShd.set(qn("w:fill"), fondo_hex)
        tcPr.append(tcShd)

    celda.text = ""
    p = celda.paragraphs[0]
    p.alignment = alineacion
    p.paragraph_format.space_before = Pt(2.5)
    p.paragraph_format.space_after = Pt(2.5)

    run = p.add_run(str(texto))
    run.font.name = "Calibri"
    run.font.size = Pt(tamano_pt)
    run.font.bold = negrita
    run.font.italic = cursiva
    if color_hex:
        run.font.color.rgb = RGBColor.from_string(color_hex)


def _estilizar_tabla_dictamen(tabla, color_borde="CBD5E1"):
    tabla.alignment = WD_TABLE_ALIGNMENT.CENTER
    tblPr = tabla._tbl.tblPr
    tblBorders = tblPr.find(qn("w:tblBorders"))
    if tblBorders is not None:
        tblPr.remove(tblBorders)
    tblBorders = OxmlElement("w:tblBorders")
    for borde in ["top", "left", "bottom", "right", "insideH", "insideV"]:
        el = OxmlElement(f"w:{borde}")
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), "4")
        el.set(qn("w:color"), color_borde)
        tblBorders.append(el)
    tblPr.append(tblBorders)


def _agregar_seccion_dictamen(doc, num, titulo):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(12)
    p.paragraph_format.space_after = Pt(4)
    run = p.add_run(f"{num}. {titulo.upper()}")
    run.bold = True
    run.font.size = Pt(11)
    run.font.color.rgb = RGBColor(0x69, 0x1C, 0x32)


def generar_docx_dictamen_piezometrico(
    clave_acuifero,
    nombre_acuifero,
    estado_acuifero,
    area_km2,
    df_piezo,
    poligono_geom=None,
    t_darcy=0.0,
    resumen_repda=None,
    resumen_cobertura=None,
    resumen_delta_v=None,
):
    """Construye el documento Word oficial de dictamen piezométrico y auditoría territorial."""
    if not DOCX_DISPONIBLE:
        return b""

    doc = Document()
    for s in doc.sections:
        s.top_margin = Cm(2.0)
        s.bottom_margin = Cm(2.0)
        s.left_margin = Cm(2.5)
        s.right_margin = Cm(2.5)

    p_header = doc.add_paragraph()
    p_header.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_header.paragraph_format.space_after = Pt(2)

    r1 = p_header.add_run("COMISIÓN NACIONAL DEL AGUA\n")
    r1.bold = True
    r1.font.size = Pt(13)
    r1.font.color.rgb = RGBColor(0x69, 0x1C, 0x32)

    r2 = p_header.add_run("SUBDIRECCIÓN GENERAL TÉCNICA | GERENCIA DE AGUAS SUBTERRÁNEAS\n")
    r2.bold = True
    r2.font.size = Pt(9.5)
    r2.font.color.rgb = RGBColor(0x24, 0x40, 0x62)

    r3 = p_header.add_run("DICTAMEN GEOHIDROLÓGICO Y AUDITORÍA DE LA RED PIEZOMÉTRICA\n")
    r3.bold = True
    r3.font.size = Pt(12)
    r3.font.color.rgb = RGBColor(0x11, 0x18, 0x27)

    p_meta = doc.add_paragraph()
    p_meta.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p_meta.paragraph_format.space_after = Pt(8)
    fecha_hoy = datetime.date.today().strftime("%d/%m/%Y")
    r_meta = p_meta.add_run(f"Fecha de emisión: {fecha_hoy} | Folio Oficial: SGT-GAS-PIEZO-{clave_acuifero}-{datetime.date.today().year}")
    r_meta.font.size = Pt(8.5)
    r_meta.font.italic = True
    r_meta.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    _agregar_seccion_dictamen(doc, "1", "Identificación Oficial del Acuífero")
    t1 = doc.add_table(rows=3, cols=4)
    _estilizar_tabla_dictamen(t1)
    filas_t1 = [
        [("Clave Oficial:", True, "C0D7EE", "244062"), (str(clave_acuifero), False, None, "111827"), ("Nombre Oficial:", True, "C0D7EE", "244062"), (str(nombre_acuifero), True, None, "111827")],
        [("Entidad Federativa:", True, "C0D7EE", "244062"), (str(estado_acuifero or "N/D"), False, None, "111827"), ("Superficie Oficial:", True, "C0D7EE", "244062"), (f"{float(area_km2):,.2f} km²", False, None, "111827")],
        [("Estatus Operativo:", True, "C0D7EE", "244062"), ("Red Piezométrica Activa", False, None, "059669"), ("Marco Normativo:", True, "C0D7EE", "244062"), ("NOM-011-CONAGUA-2015", False, None, "111827")],
    ]
    for r_i, fila in enumerate(filas_t1):
        for c_i, (txt, neg, bg, col) in enumerate(fila):
            _formatear_celda_dictamen(t1.cell(r_i, c_i), txt, fondo_hex=bg, negrita=neg, tamano_pt=9, color_hex=col)

    _agregar_seccion_dictamen(doc, "2", "Diagnóstico de Salud y Operatividad de la Red Piezométrica")
    total_pozos = 0
    pozos_activos = 0
    pct_activos = 0.0
    densidad_str = "N/D"
    media_prof_str = "N/D"
    media_elev_str = "N/D"
    periodo_str = "N/D"

    if df_piezo is not None and not df_piezo.empty:
        total_pozos = df_piezo["Pozo"].nunique() if "Pozo" in df_piezo.columns else len(df_piezo)
        if "Año" in df_piezo.columns:
            anios_num = pd.to_numeric(df_piezo["Año"], errors="coerce").dropna()
            if not anios_num.empty:
                a_min = int(anios_num.min())
                a_max = int(anios_num.max())
                periodo_str = f"{a_min} – {a_max}"
                anios_series = pd.to_numeric(df_piezo["Año"], errors="coerce")
                pozos_activos = df_piezo[anios_series >= (a_max - 3)]["Pozo"].nunique() if "Pozo" in df_piezo.columns else 0
                pct_activos = (pozos_activos / total_pozos * 100.0) if total_pozos > 0 else 0.0
        if area_km2 > 0 and pozos_activos > 0:
            densidad_val = area_km2 / pozos_activos
            densidad_str = f"1 pozo / {densidad_val:.1f} km²"
        col_prof_doc = "Profundidad_NE" if "Profundidad_NE" in df_piezo.columns else ("Prof_NE_m" if "Prof_NE_m" in df_piezo.columns else None)
        if col_prof_doc:
            m_p = pd.to_numeric(df_piezo[col_prof_doc], errors="coerce").dropna().mean()
            if pd.notna(m_p):
                media_prof_str = f"{float(m_p):.2f} m.b.n.s."
        col_elev_doc = "Carga_Hidraulica" if "Carga_Hidraulica" in df_piezo.columns else ("Elev_NE_msnm" if "Elev_NE_msnm" in df_piezo.columns else None)
        if col_elev_doc:
            m_e = pd.to_numeric(df_piezo[col_elev_doc], errors="coerce").dropna().mean()
            if pd.notna(m_e):
                media_elev_str = f"{float(m_e):.2f} m.s.n.m."

    t2 = doc.add_table(rows=4, cols=4)
    _estilizar_tabla_dictamen(t2)
    filas_t2 = [
        [("Pozos Registrados (Censo):", True, "C0D7EE", "244062"), (f"{total_pozos} aprovechamientos", False, None, "111827"), ("Pozos Activos (≤ 3 años):", True, "C0D7EE", "244062"), (f"{pozos_activos} ({pct_activos:.0f}% operatividad)", True, None, "059669" if pct_activos >= 70 else "B91C1C")],
        [("Pozos Desatendidos:", True, "C0D7EE", "244062"), (f"{total_pozos - pozos_activos} pozos", False, None, "B91C1C" if (total_pozos - pozos_activos) > 0 else "111827"), ("Densidad de Observación:", True, "C0D7EE", "244062"), (densidad_str, False, None, "111827")],
        [("Nivel Estático Promedio:", True, "C0D7EE", "244062"), (media_prof_str, False, None, "111827"), ("Elevación Piezométrica Media:", True, "C0D7EE", "244062"), (media_elev_str, False, None, "111827")],
        [("Período de Registro:", True, "C0D7EE", "244062"), (periodo_str, False, None, "111827"), ("Estándar Normativo Requerido:", True, "C0D7EE", "244062"), ("1 pozo / 50–100 km²", False, None, "64748B")],
    ]
    for r_i, fila in enumerate(filas_t2):
        for c_i, (txt, neg, bg, col) in enumerate(fila):
            _formatear_celda_dictamen(t2.cell(r_i, c_i), txt, fondo_hex=bg, negrita=neg, tamano_pt=9, color_hex=col)

    _agregar_seccion_dictamen(doc, "3", "Derechos de Extracción de Aguas Subterráneas (REPDA Oficial)")
    if resumen_repda and (resumen_repda.get("volumen_total_hm3", 0.0) > 0 or resumen_repda.get("total_aprovechamientos", 0) > 0):
        vol_tot = resumen_repda.get("volumen_total_hm3", 0.0)
        vol_m3 = resumen_repda.get("volumen_total_m3", vol_tot * 1e6)
        total_aprov = resumen_repda.get("total_aprovechamientos", 0)
        uso_pred = resumen_repda.get("uso_predominante", "N/D")
        pct_pred = resumen_repda.get("pct_predominante", 0.0)

        t3_res = doc.add_table(rows=2, cols=4)
        _estilizar_tabla_dictamen(t3_res)
        filas_t3_res = [
            [("Volumen Total Concesionado:", True, "C0D7EE", "244062"), (f"{vol_tot:,.3f} hm³/año", True, None, "111827"), ("Equivalente en m³/año:", True, "C0D7EE", "244062"), (f"{vol_m3:,.0f} m³/año", False, None, "111827")],
            [("Aprovechamientos Georreferenciados:", True, "C0D7EE", "244062"), (f"{total_aprov:,} pozos", False, None, "111827"), ("Uso Predominante:", True, "C0D7EE", "244062"), (f"{uso_pred} ({pct_pred:.1f}%)", True, None, "2563EB")],
        ]
        for r_i, fila in enumerate(filas_t3_res):
            for c_i, (txt, neg, bg, col) in enumerate(fila):
                _formatear_celda_dictamen(t3_res.cell(r_i, c_i), txt, fondo_hex=bg, negrita=neg, tamano_pt=9, color_hex=col)

        df_usos = resumen_repda.get("df_usos", pd.DataFrame())
        if not df_usos.empty:
            p_sub = doc.add_paragraph()
            p_sub.paragraph_format.space_before = Pt(6)
            p_sub.paragraph_format.space_after = Pt(2)
            r_sub = p_sub.add_run("Distribución de la Extracción por Tipo de Uso Consuntivo:")
            r_sub.font.size = Pt(9.5)
            r_sub.font.bold = True
            r_sub.font.color.rgb = RGBColor(0x33, 0x41, 0x55)

            t3_tab = doc.add_table(rows=len(df_usos) + 2, cols=4)
            _estilizar_tabla_dictamen(t3_tab)
            headers = ["Uso Consuntivo", "Volumen (hm³/año)", "Volumen (m³/año)", "Participación (%)"]
            for c_i, h in enumerate(headers):
                _formatear_celda_dictamen(t3_tab.cell(0, c_i), h, fondo_hex="244062", negrita=True, tamano_pt=9, color_hex="FFFFFF", alineacion=WD_ALIGN_PARAGRAPH.CENTER)

            for r_idx, (_, row_u) in enumerate(df_usos.iterrows(), start=1):
                u_nom = str(row_u["Uso"])
                v_h = float(row_u["Volumen_hm3"])
                v_m = float(row_u["Volumen_m3"])
                p_v = float(row_u["Pct_Volumen"])
                bg_row = "F8FAFC" if (r_idx % 2 == 1) else None
                _formatear_celda_dictamen(t3_tab.cell(r_idx, 0), u_nom, fondo_hex=bg_row, negrita=False, tamano_pt=9, color_hex="1E293B")
                _formatear_celda_dictamen(t3_tab.cell(r_idx, 1), f"{v_h:,.3f}", fondo_hex=bg_row, negrita=False, tamano_pt=9, color_hex="1E293B", alineacion=WD_ALIGN_PARAGRAPH.RIGHT)
                _formatear_celda_dictamen(t3_tab.cell(r_idx, 2), f"{v_m:,.0f}", fondo_hex=bg_row, negrita=False, tamano_pt=9, color_hex="1E293B", alineacion=WD_ALIGN_PARAGRAPH.RIGHT)
                _formatear_celda_dictamen(t3_tab.cell(r_idx, 3), f"{p_v:.1f}%", fondo_hex=bg_row, negrita=False, tamano_pt=9, color_hex="1E293B", alineacion=WD_ALIGN_PARAGRAPH.RIGHT)

            tot_idx = len(df_usos) + 1
            _formatear_celda_dictamen(t3_tab.cell(tot_idx, 0), "TOTAL ACUÍFERO", fondo_hex="C0D7EE", negrita=True, tamano_pt=9, color_hex="244062")
            _formatear_celda_dictamen(t3_tab.cell(tot_idx, 1), f"{vol_tot:,.3f}", fondo_hex="C0D7EE", negrita=True, tamano_pt=9, color_hex="244062", alineacion=WD_ALIGN_PARAGRAPH.RIGHT)
            _formatear_celda_dictamen(t3_tab.cell(tot_idx, 2), f"{vol_m3:,.0f}", fondo_hex="C0D7EE", negrita=True, tamano_pt=9, color_hex="244062", alineacion=WD_ALIGN_PARAGRAPH.RIGHT)
            _formatear_celda_dictamen(t3_tab.cell(tot_idx, 3), "100.0%", fondo_hex="C0D7EE", negrita=True, tamano_pt=9, color_hex="244062", alineacion=WD_ALIGN_PARAGRAPH.RIGHT)
    else:
        p_no_repda = doc.add_paragraph()
        p_no_repda.paragraph_format.space_before = Pt(4)
        p_no_repda.add_run("No se localizaron títulos de concesión en el Registro Público de Derechos de Agua (REPDA) para esta demarcación geohidrológica.").italic = True

    _agregar_seccion_dictamen(doc, "4", "Auditoría Territorial y Detección de Zonas Ciegas")
    if resumen_cobertura:
        t4 = doc.add_table(rows=3, cols=4)
        _estilizar_tabla_dictamen(t4)
        a_cub = resumen_cobertura.get("area_cubierta_km2", 0.0)
        p_cub = resumen_cobertura.get("pct_cubierta", 0.0)
        a_cie = resumen_cobertura.get("area_ciega_km2", 0.0)
        p_cie = resumen_cobertura.get("pct_ciega", 0.0)
        n_prop = len(resumen_cobertura.get("df_propuestas", [])) if isinstance(resumen_cobertura.get("df_propuestas"), pd.DataFrame) else resumen_cobertura.get("n_propuestos", 0)
        calif = resumen_cobertura.get("diagnostico", resumen_cobertura.get("calificacion", "En Evaluación"))

        radio_doc = float(resumen_cobertura.get("radio_km", 5.0))
        filas_t4 = [
            [("Radio de Cobertura Representativo:", True, "C0D7EE", "244062"), (f"{radio_doc:.1f} km", False, None, "111827"), ("Calificación Territorial:", True, "C0D7EE", "244062"), (str(calif), True, None, "059669" if p_cub >= 70 else "B91C1C")],
            [("Superficie con Cobertura Activa:", True, "C0D7EE", "244062"), (f"{a_cub:,.1f} km² ({p_cub:.1f}%)", True, None, "059669"), ("Superficie en Zona Ciega (Sin Monitoreo):", True, "C0D7EE", "244062"), (f"{a_cie:,.1f} km² ({p_cie:.1f}%)", True, None, "B91C1C")],
            [("Pozos Estratégicos Propuestos:", True, "C0D7EE", "244062"), (f"{n_prop} piezómetros sugeridos", True, None, "2563EB"), ("Impacto Geostadístico:", True, "C0D7EE", "244062"), ("Alta incertidumbre en zonas ciegas", False, None, "64748B")],
        ]
        for r_i, fila in enumerate(filas_t4):
            for c_i, (txt, neg, bg, col) in enumerate(fila):
                _formatear_celda_dictamen(t4.cell(r_i, c_i), txt, fondo_hex=bg, negrita=neg, tamano_pt=9, color_hex=col)
    else:
        p_cob_nd = doc.add_paragraph()
        p_cob_nd.paragraph_format.space_before = Pt(4)
        p_cob_nd.add_run("Auditoría territorial ejecutada a partir de los puntos piezométricos georreferenciados disponibles en el modelo geostadístico.").italic = True

    _agregar_seccion_dictamen(doc, "5", "Dinámica Hidráulica y Balance de Almacenamiento (NOM-011-CONAGUA-2015)")
    if resumen_delta_v:
        dV_hm3 = resumen_delta_v.get("delta_V_hm3", 0.0)
        tasa_hm3 = resumen_delta_v.get("tasa_V_anual_hm3", 0.0)
        sy_val = resumen_delta_v.get("sy", 0.10)
        per_str = resumen_delta_v.get("periodo", "Período Evaluado")

        t5 = doc.add_table(rows=2, cols=4)
        _estilizar_tabla_dictamen(t5)
        color_v = "059669" if dV_hm3 >= 0 else "B91C1C"
        filas_t5 = [
            [("Cambio de Almacenamiento (ΔV):", True, "C0D7EE", "244062"), (f"{dV_hm3:+,.2f} hm³", True, None, color_v), ("Tasa Anual de Variación:", True, "C0D7EE", "244062"), (f"{tasa_hm3:+,.2f} hm³/año", True, None, color_v)],
            [("Coeficiente de Almacenamiento (Sy):", True, "C0D7EE", "244062"), (f"{sy_val:.3f}", False, None, "111827"), ("Período de Análisis:", True, "C0D7EE", "244062"), (str(per_str), False, None, "111827")],
        ]
        for r_i, fila in enumerate(filas_t5):
            for c_i, (txt, neg, bg, col) in enumerate(fila):
                _formatear_celda_dictamen(t5.cell(r_i, c_i), txt, fondo_hex=bg, negrita=neg, tamano_pt=9, color_hex=col)

    p_darcy = doc.add_paragraph()
    p_darcy.paragraph_format.space_before = Pt(6)
    p_darcy.paragraph_format.space_after = Pt(2)
    if t_darcy > 0:
        r_d = p_darcy.add_run(f"• Hidráulica de Darcy Parametrizada: Se incorporó una Transmisividad representativa de T = {t_darcy:,.1f} m²/día. El caudal unitario subterráneo estimado (q = T · i) se calcula a lo largo de las trayectorias preferenciales y transectos de flujo.")
    else:
        r_d = p_darcy.add_run("• Criterio Hidráulico en Ausencia de Transmisividad (T): Al no disponerse de pruebas de bombeo calibradas en toda la malla, el análisis físico se fundó en el tensor de gradientes hidráulicos equipotenciales (i = -∇h). Este método identifica de forma rigurosa la dirección ortogonal de las líneas de corriente, las divisorias piezométricas y los conos de abatimiento inducidos por concentración de bombeo.")
    r_d.font.size = Pt(9)
    r_d.font.italic = True

    _agregar_seccion_dictamen(doc, "6", "Conclusiones y Recomendaciones Geohidrológicas")
    recs = [
        "1. Priorizar la perforación e instrumentación de pozos de observación en las zonas ciegas territoriales identificadas, a fin de mitigar la incertidumbre en la interpolación geostadística por Kriging Ordinario.",
        "2. Reactivar el programa de medición piezométrica en los pozos desatendidos con más de 3 años de inactividad, restaurando la representatividad histórica de la serie de tiempo.",
        "3. Establecer monitoreo telemétrico continuo automatizado con transductores piezoresistivos en los sectores con mayor abatimiento piezométrico y mayor densidad de concesiones REPDA.",
        "4. Realizar pruebas de bombeo escalonadas y de gasto constante para calibrar localmente la transmisividad y el coeficiente de almacenamiento (Sy).",
        "5. Integrar los resultados del presente dictamen a los estudios técnicos oficiales de actualización de disponibilidad media anual bajo la NOM-011-CONAGUA-2015.",
    ]
    for rec in recs:
        p_item = doc.add_paragraph()
        p_item.paragraph_format.space_before = Pt(2)
        p_item.paragraph_format.space_after = Pt(2)
        r_item = p_item.add_run(rec)
        r_item.font.size = Pt(9)
        r_item.font.color.rgb = RGBColor(0x33, 0x41, 0x55)

    p_cert = doc.add_paragraph()
    p_cert.paragraph_format.space_before = Pt(16)
    p_cert.paragraph_format.space_after = Pt(2)
    p_cert.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_cert = p_cert.add_run("_____________________________________________________\nDIRECCIÓN DE EVALUACIÓN Y MONITOREO GEOHIDROLÓGICO\nCOMISIÓN NACIONAL DEL AGUA")
    r_cert.font.size = Pt(8.5)
    r_cert.font.bold = True
    r_cert.font.color.rgb = RGBColor(0x69, 0x1C, 0x32)

    try:
        activar_ortografia_y_gramatica_es_mx(doc)
    except Exception:
        pass

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
