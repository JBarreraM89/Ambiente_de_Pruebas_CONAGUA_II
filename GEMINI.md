# Sistema Integral CONAGUA — Contexto del Proyecto (`GEMINI.md`)

Plataforma multipágina en **Streamlit** para la Gerencia de Aguas Subterráneas (CONAGUA): visor geoespacial, calculadora oficial de balances (NOM-011-CONAGUA-2015), cierre anual con Google Drive, analista SQL/IA, vulnerabilidad en vector tiles, piezometría (Kriging), modelo geológico conceptual 3D y auditoría hidrogeoquímica (NOM-127-SSA1-2021).

---

## 1. Entorno Local y Comandos Clave

- **Python / Entorno**: Anaconda (`C:\ProgramData\anaconda3\python.exe`, Python 3.14). En PowerShell, `python` sin ruta apunta al alias de WindowsApps y falla; usar ruta completa o *Anaconda Prompt*.
- **Ejecutar la app localmente**:
  ```powershell
  & "C:\ProgramData\anaconda3\python.exe" -m streamlit run app.py
  ```
- **Dependencias**: Definidas en `requirements.txt` (`streamlit==1.58.0` fijado por selectores CSS en `utils/styles.py`).
- **Git / Git LFS**: Instalado MinGit + `git-lfs` en `%LOCALAPPDATA%\Microsoft\WinGet\Packages\Git.MinGit_Microsoft.Winget.Source_8wekyb3d8bbwe\cmd`.
- **Secretos locales**: `.streamlit/secrets.toml` (contiene `GEMINI_API_KEY`, `GROQ_API_KEY`, `[drive]` y `[textkey]`). **Nunca subir ni exponer en Git.**

---

## 2. Mapa del Proyecto

### Entrada y configuración
- `app.py`: Configuración maestra (`st.set_page_config`), logo optimizado con Pillow, contador de visitas con candado atómico, enrutamiento `st.navigation` y watchdog de memoria al cambiar de página.
- `.streamlit/config.toml`: Tema institucional (`#9F2241`), `maxUploadSize = 100`, `enableStaticServing = true`.

### Páginas (`pages/`)
| Título en Nav | Archivo | Función principal |
| :--- | :--- | :--- |
| **SIG** | `pages/3_🗺️_Visor_y_Descargas.py` | Visor Folium/Leaflet, capas GeoParquet fraccionadas, puntos/capas de usuario, simbología editable, captura HD y exportación KMZ/Excel/Word. |
| **Generador BAS** | `pages/1_🧮_Balance_de_Aguas_Subtarraneas.py` | Calculadora NOM-011-CONAGUA-2015, historial JSON en Google Drive y tablero Excel (`xlsxwriter`). |
| **Reportes** | `pages/2_📊_Reporte_Anual.py` | Cierre anual multi-año, descarga concurrente de balances JSON de Drive, empaquetado ZIP y Excel consolidado. |
| **Analista Estadístico** | `pages/4_🤖_Analista_Virtual.py` | Consultas analíticas SQL en memoria (`duckdb`) y asistente vía cliente `openai` apuntando a Groq API. |
| **Vulnerabilidad** | `pages/5_🗺️_Geovisor_Vulnerabilidad.py` | Geovisor MapLibre GL JS sobre `static/vulnerabilidad_nacional.pmtiles` e índice `data/web/vulnerabilidad_index.json`. |
| **Red Piezométrica** | `pages/6_📉_Red_Piezometrica.py` | Kriging Ordinario (`pykrige`), variogramas, isopiezas, vectores de flujo (`scipy`, `rasterio`) y reportes Word. |
| **Modelo Conceptual** | `pages/7_🧊_Modelo_Conceptual.py` | Bloque 3D aislado (Three.js) y entorno MapLibre 3D, DEM SRTM/Terrarium, litología/estructuras SGM en streaming (`pyarrow` + `shapely`) y exportación GeoTIFF/SHP/KMZ. |
| **Hidrogeoquímica** | `pages/8_🧪_Hidrogeoquimica.py` | Balance iónico (% CBE), diagramas D3 (Piper, Stiff, Schöeller, Wilcox, Riverside, Gibbs), NOM-127-SSA1-2021 y exportación KMZ/SHP/Excel/GeoJSON. |

*(Scripts auxiliares en `scripts/`: `descargar_estructuras_nacional.py`, `reempaquetar_geologia_espacial.py`.)*

### Núcleo y utilidades (`core/` y `utils/`)
- `core/data_loader.py`: Lectura optimizada de GeoParquet/Parquet/Excel/CSV con predicate pushdown (`pyarrow`) y normalización de claves (`normalizar_clave`, `normalizar_serie_clave`).
- `core/drive_api.py`: Servicio Drive v3 por hilo, lectura/descarga concurrente y escritura vía Apps Script usando `st.secrets["drive"]` y `st.secrets["textkey"]`.
- `core/config.py`: Diccionario de estados, mapa ADN/correcciones de títulos, unidades científicas y textos normativos base. **No modificar textos oficiales de NOM-011 sin solicitud explícita.**
- `core/balance_nom011.py`: Cálculos vectorizados y homologación oficial de balance hídrico (NOM-011-CONAGUA-2015).
- `core/generador_excel.py`: Generación del libro Excel oficial de balance (`Balance_Oficial`).
- `core/generador_word.py`, `core/estandarizador_acuiferos.py`, `core/word_utils.py`: Inyección de tablas y estandarización sobre `assets/PLANTILLA_V3.1.docx`.
- `core/maplibre_builder.py`: Activos, estilos, escape XSS (`json_seguro`/`dumps_seguro`), `renderizar_html_iframe`, resolución PMTiles local/Cloud y mapas base compartidos para MapLibre GL JS.
- `core/ia_groq.py`, `core/visor_export.py`: Cliente Groq compartido con timeouts explícitos y exportador KMZ reutilizable para el SIG.
- `core/pmtiles_server.py`: Servidor HTTP local con Range Requests (HTTP 206) y CORS en puerto `8515` para `.pmtiles` exclusivamente en `static/`.
- `core/hidrogeoquimica.py`, `core/hidro_d3_diagrams.py`: Motor fisicoquímico, normativa NOM-127 y generación de diagramas D3.
- `core/piezo_kriging.py`, `core/piezo_kmz.py`, `core/piezo_word.py`: Interpolación Kriging/LOOCV, exportación KMZ/Shapefile y dictámenes Word de piezometría.
- `core/puntos.py`: Detección exacta por palabra completa de columnas de coordenadas/pozos en CSV.
- `utils/styles.py`, `utils/formatters.py`: CSS institucional y utilidades de texto/fechas/enlaces Drive.

### Datos y estáticos (`data/`, `static/`, `assets/`)
- `data/Acuiferos_Dashboard_V4.parquet` (653 acuíferos en WGS 84) y `data/Acuiferos_2026.csv`.
- `data/Fracciones_*.parquet`: Capas temáticas nacionales filtradas por acuífero.
- `data/geologia/`: `Litologia_Nacional_SGM.parquet`, `Estructuras_Nacional_SGM.parquet`, `estilos_oficiales_sgm.json`.
- `static/repda_nacional.pmtiles`, `static/vulnerabilidad_nacional.pmtiles` y `data/web/vulnerabilidad_index.json`.

---

## 3. Reglas y Convenciones de Desarrollo

1. **Identidad visual CONAGUA**: Guinda `#9F2241`, Guinda oscuro `#691C32`, Dorado `#DDC9A3` / `#BC955C`.
2. **Rendimiento en Streamlit**:
   - Usar `@st.cache_data` / `@st.cache_resource` y `st.fragment` para evitar recargas de mapas o lecturas repetidas de archivos grandes.
   - Usar `obtener_datos_maestros_compartidos()` en solo-lectura (sin mutar el GeoDataFrame en sitio).
   - No romper compatibilidad con **Streamlit Cloud** (rutas relativas con `Path`/`DIRECTORIO_RAIZ`, sin rutas absolutas de Windows en código productivo).
   - Evitar mutar textos normativos de `core/config.py` salvo indicación expresa.
3. **Flujo Git**:
   - Commits en español estilo Conventional Commits (`feat(...): ...`, `fix(...): ...`, `chore(...): ...`).
   - **Nunca usar `git add .` a ciegas**: `.gitattributes` aplica `filter=lfs` a `*.parquet`, pero `data/localidades_2025.parquet` y `data/vulnerabilidad/Vulnerabilidad_Nacional.parquet` están en `HEAD` como blobs normales (aparecen con falso diff a `133 bytes` si se revisan sin cuidado). Agregar archivos explícitamente.

---

## 4. Estado Actual y Pendientes (2026-12-07)

- **Hardening y pruebas completadas (Fases 1–18)**:
  - Seguridad XSS/SQL/Zip-Slip/Drive, soporte Streamlit Cloud sin localhost hardcoded (`./app/static/`), optimización RAM de GeoParquet/DEM, unificación de iframes (`st.iframe`), extracción de `core/ia_groq.py` y `core/visor_export.py`, rigor LOOCV/WGS84/ΔV/DBF en Piezometría y CBE/NOM-127/KMZ/DBF en Hidrogeoquímica.
  - Suite automatizada en `tests/` (`pytest`) cubriendo módulos `core/`, `AppTest` de arranque y flujos post-carga.
- **Mantenimiento futuro / opcional**:
  - Evaluar la limpieza manual de duplicados locales en `data/` (~98–130 MB: `data/repda_nacional.pmtiles`, `data/Vulnerabilidad_Nacional.parquet`, `data/web/Vulnerabilidad_Nacional_web.geojson`) si ya no se usan en scripts auxiliares.
