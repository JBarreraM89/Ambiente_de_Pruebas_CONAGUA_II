# -*- coding: utf-8 -*-
import streamlit as st
import pandas as pd
import numpy as np   
import plotly.express as px
import duckdb
import os
import json
import logging
import re
import threading
import unicodedata
import zipfile
from core.data_loader import DIRECTORIO_RAIZ, cargar_excel
from core.ia_groq import crear_cliente_groq, obtener_modelo_activo_groq
from utils.styles import inyectar_css_oficial, banner_institucional

logger = logging.getLogger(__name__)

inyectar_css_oficial()
banner_institucional()

st.subheader("🤖 Analista Estadístico e Hidrogeológico Virtual")
st.caption("Consultas especializadas con rigor técnico (NOM-011-CONAGUA-2015), análisis SQL en memoria y visualización avanzada.")

# ==========================================
# 0. BOTÓN DE LIMPIEZA Y MEMORIA
# ==========================================
if "ui_history_groq" not in st.session_state:
    st.session_state.ui_history_groq = [{
        "role": "assistant", 
        "content": "¡Hola! Soy tu Analista Hidrogeológico y Estadístico Oficial. Puedo ejecutar **consultas analíticas nacionales en SQL**, generar **gráficos avanzados**, realizar **consultas normativas y conceptuales (NOM-011)** o **auditar expedientes técnicos** celda por celda. ¿Qué deseas analizar hoy?"
    }]

col_vacia, col_btn = st.columns([0.8, 0.2])
if col_btn.button("🧹 Limpiar Chat"):
    st.session_state.ui_history_groq = [{
        "role": "assistant", 
        "content": "¡Hola! Memoria limpiada. ¿Qué consulta o análisis deseas realizar hoy?"
    }]
    st.rerun()


def _agregar_historial_ia(msg_nuevo: dict):
    """Agrega un mensaje al historial acotándolo a 20 turnos y liberando objetos pesados."""
    st.session_state.ui_history_groq.append(msg_nuevo)
    if len(st.session_state.ui_history_groq) > 20:
        st.session_state.ui_history_groq = st.session_state.ui_history_groq[-20:]
    for _old_msg in st.session_state.ui_history_groq[:-6]:
        if isinstance(_old_msg, dict):
            _old_msg.pop("figura", None)
            _old_msg.pop("dataframe", None)

# ==========================================
# 1. CONFIGURACIÓN DE IA DE ALTA PRECISIÓN (GROQ)
# ==========================================
try:
    api_key = st.secrets.get("GROQ_API_KEY", None)
except Exception:
    api_key = os.getenv("GROQ_API_KEY")

if not api_key:
    api_key = os.getenv("GROQ_API_KEY")

if not api_key:
    st.error("❌ No se encontró la API Key de Groq en los secretos (.streamlit/secrets.toml).")
    st.stop()

cliente_ia = crear_cliente_groq(api_key, timeout=30.0)

@st.cache_resource(ttl=3600, show_spinner="Verificando servidor de IA de alta precisión...")
def obtener_modelo_activo():
    return obtener_modelo_activo_groq(api_key, preferencia="analista", cliente=cliente_ia)

MODELO = obtener_modelo_activo()
st.caption(f"🟢 **Motor analítico activo:** `{MODELO}`")

# ==========================================
# 2. CARGA DE DATOS MULTI-TABLA (En Memoria y Resiliente)
# ==========================================
@st.cache_data(show_spinner=False, max_entries=1, ttl=3600)
def _cargar_historico_veas():
    """Lee DMA_VEAS.xlsx vía core/data_loader una vez por hora y evita I/O en cada mensaje del chat."""
    try:
        df = cargar_excel("DMA_VEAS.xlsx")
        return df if df is not None else pd.DataFrame()
    except Exception:
        logger.warning("No se pudo leer DMA_VEAS.xlsx desde data_loader.", exc_info=True)
        return pd.DataFrame()


def cargar_datos_para_ia():
    df_actual = pd.DataFrame()
    
    # 1. Intentar desde st.session_state (en memoria)
    if "datos_reporte_nacional" in st.session_state:
        datos_crudos = st.session_state["datos_reporte_nacional"].get("datos_maestros", [])
        if datos_crudos:
            try:
                from core.data_loader import cargar_catalogo
                df_ram = pd.DataFrame(datos_crudos)
                df_cat = cargar_catalogo("Acuiferos_2026.csv")
                if not df_cat.empty:
                    if 'ESTADO' not in df_ram.columns or df_ram['ESTADO'].isna().all():
                        df_ram = df_ram.merge(df_cat[['CLAVE_SIGM', 'ESTADO']], left_on='Clave', right_on='CLAVE_SIGM', how='left')
                        df_ram['ESTADO'] = df_ram['ESTADO'].fillna('DESCONOCIDO')
                df_actual = df_ram
            except Exception:
                df_actual = pd.DataFrame(datos_crudos)

    # 2. Si está vacío, buscar únicamente en la carpeta de la sesión actual (evita fuga entre usuarios)
    sesion_id = str(st.session_state.get("sesion_id") or "").strip()
    carpeta_sesion = (DIRECTORIO_RAIZ / "temp_balances_oficial" / sesion_id) if sesion_id else None
    if df_actual.empty and carpeta_sesion and carpeta_sesion.is_dir():
        for root, _dirs, files in os.walk(carpeta_sesion):
            for file in files:
                if file.startswith("00_Resumen_Nacional") and file.endswith(".xlsx"):
                    try:
                        df_actual = pd.read_excel(os.path.join(root, file))
                        if not df_actual.empty:
                            break
                    except Exception:
                        pass
            if not df_actual.empty:
                break

    # 3. Si sigue vacío, buscar dentro de paquetes ZIP de la sesión actual
    if df_actual.empty and carpeta_sesion and carpeta_sesion.is_dir():
        for root, _dirs, files in os.walk(carpeta_sesion):
            for file in files:
                if file.endswith(".zip"):
                    try:
                        ruta_zip = os.path.join(root, file)
                        with zipfile.ZipFile(ruta_zip, 'r') as z:
                            resumenes = [f for f in z.namelist() if "00_Resumen_Nacional" in f and f.endswith(".xlsx")]
                            if resumenes:
                                with z.open(resumenes[0]) as arch_excel:
                                    df_actual = pd.read_excel(arch_excel)
                                    if not df_actual.empty:
                                        break
                    except Exception:
                        pass
            if not df_actual.empty:
                break

    if df_actual.empty:
        st.warning("⚠️ Base de datos no encontrada en memoria ni en temporales. Ve a 'Reportes' y da clic en 'Escanear Drive y Generar Reporte' primero.")
        st.stop()

    df_hist = _cargar_historico_veas()
    return df_actual, df_hist


def limpiar_columna(col):
    col = ''.join(c for c in unicodedata.normalize('NFD', str(col)) if unicodedata.category(c) != 'Mn')
    col = col.replace('Δ', 'Delta_').replace('∆', 'Delta_').replace(' ', '_')
    col = re.sub(r'[^a-zA-Z0-9_]', '', col)
    return re.sub(r'_+', '_', col).strip('_')


def limpiar_texto_extremo(texto):
    if pd.isna(texto): return texto
    t = str(texto).upper()
    t = ''.join(c for c in unicodedata.normalize('NFD', t) if unicodedata.category(c) != 'Mn')
    return t.strip()


@st.cache_data(show_spinner=False, max_entries=2, ttl=1800)
def _preparar_tablas_ia_cache(df_actual_in: pd.DataFrame, df_hist_in: pd.DataFrame):
    """Ejecuta el ETL de sanitización y tipado una sola vez por dataset."""
    df_m = df_actual_in.replace(["N/D", "nan", "NaN", "None", ""], np.nan).copy()
    df_m.columns = [limpiar_columna(c) for c in df_m.columns]

    for c in list(df_m.columns):
        if c.lower() in ['acuifero', 'acufero', 'nombre']:
            df_m.rename(columns={c: 'Acuifero'}, inplace=True)
            break

    for col_str in df_m.select_dtypes(include=['object', 'string']).columns:
        if col_str != 'ruta_fisica':
            df_m[col_str] = df_m[col_str].apply(limpiar_texto_extremo)

    for col in df_m.columns:
        if col not in ["Clave", "ESTADO", "Acuifero", "ruta_fisica"]:
            df_m[col] = pd.to_numeric(df_m[col], errors='coerce')

    if 'Clave' in df_m.columns:
        df_m['Clave'] = df_m['Clave'].astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(4)

    df_h = pd.DataFrame()
    if not df_hist_in.empty:
        df_h = df_hist_in.replace(["N/D", "nan", "NaN", "None", ""], np.nan).copy()
        df_h.columns = [limpiar_columna(c) for c in df_h.columns]
        if 'CLAVE' in df_h.columns:
            df_h['CLAVE'] = df_h['CLAVE'].astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(4)
        elif 'Clave' in df_h.columns:
            df_h['CLAVE'] = df_h['Clave'].astype(str).str.replace(r'\.0$', '', regex=True).str.zfill(4)

        for col in df_h.columns:
            if col not in ["CLAVE", "ESTADO", "ACUIFERO", "Acuifero"]:
                df_h[col] = pd.to_numeric(df_h[col], errors='coerce')

    return df_m, df_h


df_maestro_raw, df_historico_raw = cargar_datos_para_ia()
df_maestro, df_historico = _preparar_tablas_ia_cache(df_maestro_raw, df_historico_raw)
lista_columnas_reales = ", ".join(c for c in df_maestro.columns if c != "ruta_fisica")

if not df_historico.empty:
    lista_cols_historicas = ", ".join(df_historico.columns)
    instruccion_historica = "Para comparar el año actual con un año histórico, une ambas tablas usando: `m.Clave = h.CLAVE`."
else:
    lista_cols_historicas = "NO DISPONIBLE. EL USUARIO NO ACTIVÓ LA COMPARATIVA."
    instruccion_historica = "PROHIBIDO usar df_historico y PROHIBIDO usar JOINs. La tabla histórica no está cargada. Si piden comparativas históricas no disponibles, indícalo claramente."

# ==========================================
# 4. INSTRUCCIONES ESTRICTAS (PROMPT ENGINEERING TÉCNICO)
# ==========================================
instrucciones_sistema = f"""
Eres el Analista Hídrico y Estadístico Senior de la Comisión Nacional del Agua (CONAGUA), especialista en la NOM-011-CONAGUA-2015.
Tu función es proporcionar respuestas altamente certeras, concisas, directas y fundamentadas técnica y numéricamente. NO divagues, no uses rodeos innecesarios ni frases de relleno.

[1. ESQUEMAS DE BASE DE DATOS (DUCKDB EN MEMORIA)]
TABLA 1: `df_maestro` (Evaluación Actual Nacional).
Columnas disponibles: {lista_columnas_reales}

SEMÁNTICA OFICIAL DE COLUMNAS (NOM-011-CONAGUA-2015):
- Clave: Clave oficial de 4 dígitos del acuífero (ej: '0101').
- Acuifero: Nombre oficial del acuífero (MAYÚSCULAS sin acentos).
- ESTADO: Entidad federativa (MAYÚSCULAS sin acentos, ej: 'GUANAJUATO', 'SONORA').
- Disponibilidad_DMA: Disponibilidad Media Anual (hm³/año).
  * Si Disponibilidad_DMA < 0: Representa DÉFICIT.
  * Si Disponibilidad_DMA > 0: Representa DISPONIBILIDAD FAVORABLE (Superávit).
- Recarga_R: Recarga Total Media Anual (hm³/año). Ecuación: R = Rv + Rr + Eh + Ri.
- Rv: Recarga vertical natural (hm³/año).
- Ri: Recarga inducida por retornos de riego y pérdidas de red (hm³/año).
- Rr: Recarga por riego superficial (hm³/año).
- Eh: Entradas por flujo subterráneo horizontal (hm³/año).
- Eas: Entradas de agua salobre / marina (hm³/año).
- Bombeo_B: Extracción total por bombeo real (hm³/año).
- Sh: Salidas por flujo subterráneo horizontal (hm³/año).
- ETR: Evapotranspiración real del manto freático (hm³/año).
- Ssb: Salidas subterráneas hacia el mar / aguas salobres (hm³/año).
- DNC: Descarga Natural Comprometida para la conservación ecológica (hm³/año).
- VEAS: Volumen de Extracción de Aguas Subterráneas concesionado e inscrito en el REPDA (hm³/año).
- Delta_VS: Cambio de almacenamiento del acuífero (hm³/año).
- PME: Profundidad media del agua al nivel estático (metros).
- Usos concesionados (hm³/año): Uso_Agricola, Uso_Publico_Urbano, Uso_Industrial, Uso_Pecuario, Uso_Domestico, Uso_Servicios, Uso_Acuacultura, Uso_Agroindustrial, etc.

TABLA 2: `df_historico` (Datos Oficiales Históricos).
Columnas: {lista_cols_historicas}

[2. REGLAS CONCEPTUALES INQUEBRANTABLES]
- DÉFICIT: Se calcula EXCLUSIVAMENTE con `Disponibilidad_DMA < 0`. El déficit más grave o peor es el más negativo (usa `ORDER BY Disponibilidad_DMA ASC`).
- SUPERÁVIT / DISPONIBILIDAD: Se calcula con `Disponibilidad_DMA > 0` (`ORDER BY Disponibilidad_DMA DESC`).
- VOLUMEN CONCESIONADO (REPDA): Es `VEAS`.
- BOMBEO / EXTRACCIÓN REAL: Es `Bombeo_B`.
- COMPARATIVAS HISTÓRICAS: {instruccion_historica}

[3. REGIONES GEOGRÁFICAS DE MÉXICO]
- NOROESTE: ESTADO IN ('BAJA CALIFORNIA', 'BAJA CALIFORNIA SUR', 'SONORA', 'SINALOA')
- NORTE: ESTADO IN ('CHIHUAHUA', 'COAHUILA', 'DURANGO', 'ZACATECAS', 'SAN LUIS POTOSI')
- NORESTE: ESTADO IN ('NUEVO LEON', 'TAMAULIPAS')
- OCCIDENTE: ESTADO IN ('NAYARIT', 'JALISCO', 'COLIMA', 'MICHOACAN')
- BAJIO / CENTRO-NORTE: ESTADO IN ('GUANAJUATO', 'QUERETARO', 'AGUASCALIENTES', 'SAN LUIS POTOSI')
- CENTRO: ESTADO IN ('CIUDAD DE MEXICO', 'ESTADO DE MEXICO', 'HIDALGO', 'PUEBLA', 'TLAXCALA', 'MORELOS')
- SUR / SURESTE: ESTADO IN ('GUERRERO', 'OAXACA', 'CHIAPAS', 'VERACRUZ', 'TABASCO')
- PENINSULA DE YUCATAN: ESTADO IN ('CAMPECHE', 'YUCATAN', 'QUINTANA ROO')
- Si el usuario dice 'Norte', abarca NOROESTE, NORTE y NORESTE.
- Si el usuario dice 'Sur', abarca SUR / SURESTE y PENINSULA DE YUCATAN.
- Siempre busca texto con `LIKE '%TEXTO%'` en mayúsculas sin acentos.

[4. REGLAS SQL (DUCKDB)]
- Consultas de solo lectura (SELECT).
- Alias claros y sin espacios (ej: SUM(VEAS) AS Concesiones_Total).
- Respeta los límites que pida el usuario (Top 5, Top 10, Top 20). Si pide análisis por estado a nivel nacional, NO uses LIMIT 15, muestra los 32 estados.
- NUNCA uses comillas tipográficas en el SQL.

[5. ENRUTAMIENTO Y ACCIONES]
- "sql": Para cálculos, estadísticas, rankings, agrupaciones y gráficos de la base de datos.
- "leer_expediente": Cuando el usuario solicite abrir, revisar o auditar un acuífero específico por clave o nombre (ej: 'abre el expediente 0101', 'audita el acuífero de Aguascalientes').
- "conceptual": Cuando el usuario haga una pregunta conceptual, normativa (NOM-011), metodológica o teórica (ej: '¿Cómo se define el DMA?', '¿Qué es la DNC?').

[6. FORMATO DE RESPUESTA OBLIGATORIO (JSON PURO)]
Debes responder ÚNICAMENTE con un JSON válido con esta estructura exacta:
{{
  "accion": "sql" | "leer_expediente" | "conceptual",
  "clave_acuifero": "0101",
  "sql_query": "SELECT m.Acuifero, m.Disponibilidad_DMA AS DMA FROM df_maestro m WHERE m.Disponibilidad_DMA < 0 ORDER BY m.Disponibilidad_DMA ASC LIMIT 10",
  "mensaje_usuario": "Resumen directo y técnico del resultado (sin divagar).",
  "grafico": {{
    "necesita_grafico": true,
    "tipo": "barras" | "pastel" | "lineas" | "dispersion",
    "titulo": "Título formal del gráfico",
    "columna_x": "Acuifero",
    "columna_y": "DMA"
  }}
}}
Si no requiere gráfico o la acción es conceptual, coloca "necesita_grafico": false.
"""

# ==========================================
# 5. MOTOR DE INTERFAZ, SQL Y RENDERIZADO
# ==========================================
for msg in st.session_state.ui_history_groq:
    with st.chat_message(msg["role"], avatar="🤖" if msg["role"] == "assistant" else "👤"):
        if "content" in msg and msg["content"]:
            st.markdown(msg["content"])
        if "dataframe" in msg:
            st.dataframe(msg["dataframe"], width="stretch", hide_index=True)
        if "figura" in msg:
            st.plotly_chart(msg["figura"], width="stretch")

if prompt := st.chat_input("Ej: Top 10 acuíferos con peor déficit, Concesiones por Estado, o Abre el expediente 0101"):
    st.session_state.ui_history_groq.append({"role": "user", "content": prompt})
    with st.chat_message("user", avatar="👤"):
        st.markdown(prompt)

    with st.chat_message("assistant", avatar="🤖"):
        with st.spinner("Procesando consulta especializada..."):
            try:
                mensajes_ia = [{"role": "system", "content": instrucciones_sistema}]
                historial_reciente = st.session_state.ui_history_groq[-6:]
                
                for m in historial_reciente:
                    if "content" in m:
                        mensajes_ia.append({"role": "user" if m["role"] == "user" else "assistant", "content": m["content"]})
                
                # Ejecución con intento de JSON estructurado
                kwargs_ia = {
                    "model": MODELO,
                    "messages": mensajes_ia,
                    "temperature": 0.0
                }
                try:
                    response = cliente_ia.chat.completions.create(
                        **kwargs_ia,
                        response_format={"type": "json_object"}
                    )
                except Exception as exc_rf:
                    err_txt = str(exc_rf).lower()
                    if "response_format" in err_txt or "json_object" in err_txt or "json mode" in err_txt:
                        response = cliente_ia.chat.completions.create(**kwargs_ia)
                    else:
                        raise
                
                respuesta_texto = response.choices[0].message.content.strip()
                
                # Decodificación resiliente de JSON
                datos_ia = None
                try:
                    datos_ia = json.loads(respuesta_texto)
                except Exception:
                    match_md = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", respuesta_texto, re.DOTALL)
                    if match_md:
                        try: datos_ia = json.loads(match_md.group(1))
                        except Exception: pass
                    if not datos_ia:
                        inicio = respuesta_texto.find('{')
                        fin = respuesta_texto.rfind('}')
                        if inicio != -1 and fin != -1 and fin > inicio:
                            try: datos_ia = json.loads(respuesta_texto[inicio:fin + 1])
                            except Exception: pass

                if not datos_ia:
                    # Si no es JSON, se interpreta como respuesta conceptual directa
                    datos_ia = {
                        "accion": "conceptual",
                        "mensaje_usuario": respuesta_texto,
                        "grafico": {"necesita_grafico": False}
                    }
                    
                accion = datos_ia.get("accion", "sql")
                mensaje = datos_ia.get("mensaje_usuario", "Aquí tienes la información solicitada:")

                # ==========================================
                # ACCIÓN 1: RESPUESTA CONCEPTUAL / NORMATIVA
                # ==========================================
                if accion == "conceptual":
                    st.markdown(mensaje)
                    _agregar_historial_ia({"role": "assistant", "content": mensaje})

                # ==========================================
                # ACCIÓN 2: LEER EXPEDIENTE TÉCNICO
                # ==========================================
                elif accion == "leer_expediente":
                    clave_req = str(datos_ia.get("clave_acuifero", "")).strip().zfill(4)
                    st.info(f"📂 Consultando expediente técnico del Acuífero {clave_req}...")
                    
                    df_filtro = df_maestro[df_maestro['Clave'].astype(str) == clave_req]
                    if df_filtro.empty:
                        nom_busqueda = limpiar_texto_extremo(datos_ia.get("clave_acuifero", ""))
                        df_filtro = df_maestro[df_maestro['Acuifero'].str.contains(nom_busqueda, na=False, regex=False)]
                        if not df_filtro.empty:
                            clave_req = str(df_filtro.iloc[0]['Clave']).zfill(4)
                    
                    if not df_filtro.empty:
                        fila_info = df_filtro.iloc[0].to_dict()
                        ruta_fisica = fila_info.get('ruta_fisica', '')
                        archivo_crudo = None

                        # Búsqueda en ruta física
                        if ruta_fisica and os.path.exists(str(ruta_fisica)):
                            try:
                                with open(ruta_fisica, 'r', encoding='utf-8') as f:
                                    archivo_crudo = json.load(f)
                            except Exception:
                                archivo_crudo = None

                        # Búsqueda alternativa únicamente en temporales de la sesión actual
                        if not archivo_crudo:
                            sesion_id = str(st.session_state.get("sesion_id") or "").strip()
                            carpeta_sesion = (DIRECTORIO_RAIZ / "temp_balances_oficial" / sesion_id) if sesion_id else None
                            if carpeta_sesion and carpeta_sesion.is_dir():
                                for root, _dirs, files in os.walk(carpeta_sesion):
                                    for f in files:
                                        if f.startswith(f"{clave_req}_") and f.endswith(".json"):
                                            try:
                                                with open(os.path.join(root, f), 'r', encoding='utf-8') as jf:
                                                    archivo_crudo = json.load(jf)
                                                    break
                                            except Exception:
                                                pass
                                    if archivo_crudo:
                                        break

                        resumen_seguro = {
                            "Clave": clave_req,
                            "Acuífero": fila_info.get("Acuifero", "N/D"),
                            "Estado": fila_info.get("ESTADO", "N/D"),
                            "Balance_Oficial": {k: v for k, v in fila_info.items() if k not in ["ruta_fisica", "Clave", "Acuifero", "ESTADO"] and pd.notna(v)}
                        }
                        if archivo_crudo:
                            if "resultados" in archivo_crudo:
                                resumen_seguro["Resultados_Detallados"] = archivo_crudo["resultados"]
                            if "configuracion" in archivo_crudo:
                                resumen_seguro["Parametros_Configuracion"] = archivo_crudo["configuracion"]
                            if "tablas" in archivo_crudo and "usos" in archivo_crudo["tablas"]:
                                resumen_seguro["Detalle_Usos"] = archivo_crudo["tablas"]["usos"]

                        prompt_auditor = (
                            f"El usuario solicitó auditar o consultar el expediente del acuífero {clave_req} ('{fila_info.get('Acuifero', '')}').\n"
                            f"Pregunta original: '{prompt}'.\n"
                            f"Datos del expediente:\n{json.dumps(resumen_seguro, default=str, ensure_ascii=False)}\n\n"
                            "Instrucciones:\n"
                            "- Responde en lenguaje técnico hidrogeológico oficial (NOM-011-CONAGUA-2015).\n"
                            "- Sé directo, certero, numérico y analítico. NO divagues ni uses rodeos.\n"
                            "- No respondas en JSON, responde en markdown técnico bien formateado."
                        )

                        resp_auditor = cliente_ia.chat.completions.create(
                            model=MODELO,
                            messages=[
                                {"role": "system", "content": "Eres un auditor técnico senior de CONAGUA. Responde con lenguaje técnico claro y riguroso. NO uses formato JSON."},
                                {"role": "user", "content": prompt_auditor}
                            ],
                            temperature=0.1
                        )
                        texto_final = resp_auditor.choices[0].message.content
                        st.markdown(texto_final)
                        _agregar_historial_ia({"role": "assistant", "content": texto_final})
                    else:
                        st.error(f"No se encontró el acuífero {clave_req} en la base de datos nacional.")

                # ==========================================
                # ACCIÓN 3: CONSULTA SQL Y GRÁFICOS
                # ==========================================
                else:
                    st.markdown(mensaje)
                    msg_memoria = {"role": "assistant", "content": mensaje}

                    query_sql = str(datos_ia.get("sql_query") or "").strip()
                    
                    if not query_sql or query_sql.lower() == "null":
                        st.stop()

                    def _validar_sql_solo_lectura(sql_raw: str):
                        """Valida que la consulta sea un único SELECT/WITH en memoria sin acceso externo."""
                        s = (sql_raw or "").strip()
                        if not s:
                            return False, "", "Consulta SQL vacía."
                        fuera_literales = []
                        sin_comentarios = []
                        i, n = 0, len(s)
                        in_sq = in_dq = False
                        while i < n:
                            ch = s[i]
                            nxt = s[i + 1] if i + 1 < n else ""
                            if not in_sq and not in_dq:
                                if ch == "-" and nxt == "-":
                                    while i < n and s[i] != "\n":
                                        i += 1
                                    fuera_literales.append(" ")
                                    sin_comentarios.append(" ")
                                    continue
                                if ch == "/" and nxt == "*":
                                    end_c = s.find("*/", i + 2)
                                    if end_c == -1:
                                        return False, "", "Comentario SQL sin cerrar."
                                    i = end_c + 2
                                    fuera_literales.append(" ")
                                    sin_comentarios.append(" ")
                                    continue
                                if ch == "'":
                                    in_sq = True
                                    fuera_literales.append(" ")
                                    sin_comentarios.append(ch)
                                    i += 1
                                    continue
                                if ch == '"':
                                    in_dq = True
                                    fuera_literales.append(" ")
                                    sin_comentarios.append(ch)
                                    i += 1
                                    continue
                                fuera_literales.append(ch)
                                sin_comentarios.append(ch)
                            elif in_sq:
                                sin_comentarios.append(ch)
                                if ch == "'" and nxt == "'":
                                    sin_comentarios.append(nxt)
                                    i += 2
                                    continue
                                if ch == "'":
                                    in_sq = False
                            elif in_dq:
                                sin_comentarios.append(ch)
                                if ch == '"' and nxt == '"':
                                    sin_comentarios.append(nxt)
                                    fuera_literales.append(" ")
                                    i += 2
                                    continue
                                if ch == '"':
                                    in_dq = False
                                    fuera_literales.append(" ")
                                else:
                                    fuera_literales.append(ch)
                            i += 1
                        if in_sq or in_dq:
                            return False, "", "Literal SQL sin cerrar."

                        sin_lit = "".join(fuera_literales).strip()
                        sql_sin_com = "".join(sin_comentarios).strip()
                        if sin_lit.endswith(";"):
                            sin_lit = sin_lit[:-1].rstrip()
                        if sql_sin_com.endswith(";"):
                            sql_sin_com = sql_sin_com[:-1].rstrip()
                        if ";" in sin_lit:
                            return False, "", "No se permiten múltiples sentencias SQL."

                        tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", sin_lit.upper())
                        if not tokens or tokens[0] not in ("SELECT", "WITH"):
                            return False, "", "Solo se permiten consultas SELECT de solo lectura."

                        if re.search(r"\bCROSS\s+JOIN\b", sin_lit, re.IGNORECASE):
                            return False, "", "No se permiten productos cartesianos (CROSS JOIN)."
                        if re.search(
                            r"\bFROM\s+[A-Za-z_][A-Za-z0-9_.]*(?:\s+(?:AS\s+)?[A-Za-z_][A-Za-z0-9_]*)?\s*,",
                            sin_lit,
                            re.IGNORECASE,
                        ):
                            return False, "", "Usa JOIN ... ON explícito en lugar de múltiples tablas separadas por coma en FROM."

                        prohibidos = {
                            "DROP", "DELETE", "UPDATE", "INSERT", "ALTER", "CREATE", "REPLACE",
                            "TRUNCATE", "COPY", "ATTACH", "DETACH", "PRAGMA", "SET", "INSTALL",
                            "LOAD", "EXPORT", "IMPORT", "CALL", "VACUUM", "MERGE", "GRANT",
                            "REVOKE", "EXPLAIN", "DESCRIBE", "SHOW", "RECURSIVE",
                            "READ_TEXT", "READ_BLOB", "READ_CSV", "READ_CSV_AUTO", "READ_JSON",
                            "READ_JSON_AUTO", "READ_PARQUET", "READ_XLSX", "ST_READ", "EXCEL_SCAN",
                            "PARQUET_SCAN", "PARQUET_METADATA", "PARQUET_SCHEMA", "SNIFF_CSV",
                            "CSV_SCAN", "JSON_SCAN", "GLOB", "LS",
                            "GETENV", "ENV", "CURRENT_SETTING", "CURRENT_QUERY", "QUERY", "VERSION",
                            "INFORMATION_SCHEMA", "PG_CATALOG",
                            "DUCKDB_SECRETS", "DUCKDB_SETTINGS", "DUCKDB_EXTENSIONS",
                            "DUCKDB_TABLES", "DUCKDB_COLUMNS", "DUCKDB_VIEWS", "DUCKDB_DATABASES",
                            "DUCKDB_TYPES", "DUCKDB_FUNCTIONS", "DUCKDB_KEYWORDS", "DUCKDB_MEMORY",
                            "DUCKDB_TEMPORARY_FILES", "SQLITE_MASTER", "SQLITE_TEMP_MASTER",
                            "PRAGMA_TABLE_INFO", "HTTP_GET", "ICEBERG_SCAN", "DELTA_SCAN",
                            "PG_READ_FILE",
                        }
                        detectados = [
                            t for t in tokens
                            if t in prohibidos or t.startswith(("DUCKDB_", "PRAGMA_", "PG_"))
                        ]
                        if detectados:
                            return False, "", f"Operación o función SQL no permitida: {detectados[0]}."
                        # Validar que las llamadas tipo función pertenezcan a una lista blanca analítica
                        _funcs_permitidas = {
                            "COUNT", "SUM", "AVG", "MIN", "MAX", "ROUND", "ABS", "SIGN",
                            "POWER", "SQRT", "LOG", "LN", "EXP", "FLOOR", "CEIL",
                            "GREATEST", "LEAST", "COALESCE", "NULLIF", "IFNULL",
                            "CAST", "TRY_CAST", "LOWER", "UPPER", "TRIM", "LTRIM", "RTRIM",
                            "SUBSTR", "SUBSTRING", "LENGTH", "REPLACE", "CONCAT",
                            "SPLIT_PART", "STR_SPLIT", "STRING_AGG", "ANY_VALUE",
                            "REGEXP_MATCHES", "ISNAN", "ISINF",
                            "MEDIAN", "PERCENTILE_CONT", "STDDEV", "STDDEV_SAMP", "VARIANCE",
                            "ROW_NUMBER", "RANK", "DENSE_RANK",
                        }
                        _sql_kw_antes_paren = {
                            "SELECT", "FROM", "JOIN", "UNION", "INTERSECT", "EXCEPT",
                            "BY", "LIMIT", "OFFSET", "AS", "AND", "OR", "NOT", "ON",
                            "IN", "BETWEEN", "CASE", "WHEN", "THEN", "ELSE", "WHERE",
                            "HAVING", "OVER", "FILTER", "EXISTS", "DISTINCT", "ALL",
                            "ANY", "VALUES", "LIKE", "ILIKE", "USING",
                        }
                        for m_fn in re.finditer(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", sin_lit):
                            fn_u = m_fn.group(1).upper()
                            if fn_u not in _funcs_permitidas and fn_u not in _sql_kw_antes_paren:
                                return False, "", f"Función SQL no autorizada: {fn_u}."
                        return True, sql_sin_com, ""

                    sql_ok, sql_limpio, err_sql_val = _validar_sql_solo_lectura(query_sql)
                    if not sql_ok:
                        st.error(f"❌ Operación denegada. {err_sql_val}")
                        st.stop()

                    con = None
                    timer_abort = None
                    try:
                        con = duckdb.connect(database=':memory:')
                        con.execute("PRAGMA memory_limit='256MB'")
                        con.execute("PRAGMA threads=2")
                        con.register('df_maestro', df_maestro.drop(columns=['ruta_fisica'], errors='ignore'))
                        if not df_historico.empty:
                            con.register('df_historico', df_historico)
                        con.execute("SET enable_external_access = false")
                        timer_abort = threading.Timer(8.0, con.interrupt)
                        timer_abort.daemon = True
                        timer_abort.start()
                        sql_acotado = f"SELECT * FROM ({sql_limpio}) AS _conagua_q LIMIT 1000"
                        df_resultado = con.execute(sql_acotado).df()
                    except Exception as e_sql:
                        logger.warning("Error ejecutando consulta DuckDB: %s", e_sql)
                        st.error("❌ No fue posible ejecutar la consulta generada sobre los datos en memoria.")
                        st.stop()
                    finally:
                        if timer_abort is not None:
                            timer_abort.cancel()
                        if con is not None:
                            try:
                                con.close()
                            except Exception:
                                pass

                    info_grafico = datos_ia.get("grafico", {})
                    
                    if info_grafico.get("necesita_grafico") and not df_resultado.empty:
                        tipo = str(info_grafico.get("tipo", "barras")).lower()
                        cx = info_grafico.get("columna_x")
                        cy = info_grafico.get("columna_y")
                        tit = info_grafico.get("titulo", "Resultado de Consulta")
                        
                        try:
                            # Sanitización de columnas
                            if isinstance(cy, str):
                                if cy.startswith("[") and cy.endswith("]"):
                                    cy = cy.strip("[]").replace("'", "").replace('"', "")
                                    cy = [c.strip() for c in cy.split(",")]
                                elif "," in cy:
                                    cy = [c.strip() for c in cy.split(",")]
                            if isinstance(cy, list) and len(cy) == 1:
                                cy = cy[0]

                            cols_reales = list(df_resultado.columns)
                            if isinstance(cy, list):
                                cy = [c for c in cy if c in cols_reales]
                                if not cy: raise ValueError("Ninguna columna Y válida en el DataFrame")
                            else:
                                if cy not in cols_reales:
                                    num_cols = df_resultado.select_dtypes(include=np.number).columns.tolist()
                                    cy = num_cols[0] if num_cols else cols_reales[-1]
                            
                            if cx not in cols_reales:
                                cat_cols = df_resultado.select_dtypes(include=['object', 'string']).columns.tolist()
                                cx = cat_cols[0] if cat_cols else cols_reales[0]

                            # Renderizado
                            aviso_autocorreccion = None
                            if tipo in ["barras", "barra", "bar"]:
                                fig = px.bar(df_resultado, x=cx, y=cy, title=tit, barmode='group', color_discrete_sequence=px.colors.qualitative.Prism)
                            elif tipo in ["pastel", "pie"]:
                                if isinstance(cy, list) and len(cy) > 1:
                                    aviso_autocorreccion = "💡 **Auto-corrección:** Se adaptó a gráfico de barras (Pastel no soporta múltiples series)."
                                    fig = px.bar(df_resultado, x=cx, y=cy, title=tit, barmode='group', color_discrete_sequence=px.colors.qualitative.Prism)
                                elif (pd.to_numeric(df_resultado[cy], errors='coerce') < 0).any():
                                    aviso_autocorreccion = "💡 **Auto-corrección:** Se adaptó a gráfico de barras (Pastel no soporta valores negativos de déficit)."
                                    fig = px.bar(df_resultado, x=cx, y=cy, title=tit, barmode='group', color_discrete_sequence=px.colors.qualitative.Prism)
                                else:
                                    val_y = cy[0] if isinstance(cy, list) else cy
                                    fig = px.pie(df_resultado, names=cx, values=val_y, title=tit, hole=0.35)
                            elif tipo in ["lineas", "linea", "line"]:
                                fig = px.line(df_resultado, x=cx, y=cy, title=tit, markers=True, color_discrete_sequence=px.colors.qualitative.Prism)
                            else:
                                if isinstance(cy, list):
                                    fig = px.scatter(df_resultado, x=cx, y=cy, title=tit, color_discrete_sequence=px.colors.qualitative.Prism)
                                    fig.update_traces(mode='markers+lines')
                                else:
                                    fig = px.scatter(df_resultado, x=cx, y=cy, title=tit, color_discrete_sequence=["#e74c3c"])
                                
                            if aviso_autocorreccion:
                                st.info(aviso_autocorreccion)
                                msg_memoria["content"] += f"\n\n{aviso_autocorreccion}"

                            st.plotly_chart(fig, width="stretch")
                            msg_memoria["figura"] = fig
                            
                        except Exception:
                            st.warning("⚠️ No se pudo renderizar el gráfico, pero aquí tienes los datos exactos:")
                            st.dataframe(df_resultado, width="stretch", hide_index=True)
                            msg_memoria["dataframe"] = df_resultado
                    else:
                        st.dataframe(df_resultado, width="stretch", hide_index=True)
                        msg_memoria["dataframe"] = df_resultado

                    _agregar_historial_ia(msg_memoria)

            except Exception as e:
                logger.exception("Error procesando solicitud en Analista Virtual: %s", e)
                st.error("❌ Ocurrió un error al procesar la solicitud. Intenta reformular la consulta.")
