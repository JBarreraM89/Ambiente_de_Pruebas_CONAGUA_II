# -*- coding: utf-8 -*-
"""
Servicio local de Vector Tiles PMTiles (REPDA, Vulnerabilidad y futuras capas).
Sirve archivos .pmtiles exclusivamente desde static/ mediante HTTP Range Requests (HTTP 206)
y CORS habilitado para consumo directo por MapLibre GL JS y pmtiles.js.
"""

import http.client
import logging
import os
import posixpath
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

logger = logging.getLogger(__name__)

PMTILES_PORT = 8515
DEFAULT_PMTILES_FILENAME = "repda_nacional.pmtiles"

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SERVER_INSTANCE = None
_SERVER_LOCK = threading.Lock()


_RE_NOMBRE_PMTILES = re.compile(r"^[A-Za-z0-9_.-]+\.pmtiles$")
_RE_LOCAL_ORIGIN = re.compile(r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$", re.IGNORECASE)


def _sanear_nombre_pmtiles(nombre_archivo):
    """Devuelve únicamente el nombre base seguro .pmtiles sin rutas ni parámetros."""
    limpio = unquote((nombre_archivo or "").split("?", 1)[0]).strip().replace("\\", "/")
    limpio = posixpath.basename(limpio) or DEFAULT_PMTILES_FILENAME
    if not _RE_NOMBRE_PMTILES.match(limpio):
        return DEFAULT_PMTILES_FILENAME
    return limpio


def _resolver_ruta_pmtiles(request_path):
    """Busca estrictamente un archivo .pmtiles válido dentro de static/."""
    crudo = unquote((request_path or "").split("?", 1)[0]).strip().replace("\\", "/")
    if crudo in ("", "/"):
        nombre = DEFAULT_PMTILES_FILENAME
    else:
        if ".." in crudo.split("/"):
            return None
        nombre = posixpath.basename(crudo)
        if not _RE_NOMBRE_PMTILES.match(nombre):
            return None
    raiz_path = Path(_PROJECT_ROOT).resolve()
    carpeta_base = (raiz_path / "static").resolve()
    candidato = (carpeta_base / nombre).resolve()
    if candidato.is_relative_to(carpeta_base) and candidato.is_file():
        return str(candidato)
    return None


class PMTilesHandler(BaseHTTPRequestHandler):
    FILE_PATH = os.path.join(_PROJECT_ROOT, "static", DEFAULT_PMTILES_FILENAME)

    def setup(self):
        super().setup()
        try:
            self.connection.settimeout(15.0)
        except OSError:
            pass

    def log_message(self, format, *args):
        # Silenciar logs en consola para no interferir con la salida estándar de Streamlit
        pass

    def _enviar_cors(self):
        cors_config = _leer_config_url("PMTILES_CORS_ORIGIN")
        origin = (self.headers.get("Origin") or "").strip()
        if cors_config:
            allow_origin = cors_config
        elif origin and _RE_LOCAL_ORIGIN.match(origin):
            allow_origin = origin
        elif origin == "null":
            allow_origin = "null"
        else:
            allow_origin = "http://localhost:8501"
        self.send_header("Access-Control-Allow-Origin", allow_origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Range, Content-Type")
        self.send_header("Access-Control-Expose-Headers", "Content-Range, Content-Length, Accept-Ranges")

    def do_OPTIONS(self):
        self.send_response(200)
        self._enviar_cors()
        self.end_headers()

    def _preparar_respuesta(self):
        ruta = _resolver_ruta_pmtiles(self.path)
        if ruta is None and os.path.isfile(self.FILE_PATH):
            if self.path in ("", "/"):
                ruta = self.FILE_PATH
        if ruta is None:
            self.send_error(404, "Archivo de teselas no encontrado")
            return None

        file_size = os.path.getsize(ruta)
        range_header = self.headers.get("Range")

        start = 0
        end = max(0, file_size - 1)
        status_code = 200

        if range_header and range_header.strip().lower().startswith("bytes=") and file_size > 0:
            spec = range_header.strip()[6:].strip()
            if "," in spec or "-" not in spec:
                self.send_response(416)
                self._enviar_cors()
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return None
            parts = spec.split("-", 1)
            try:
                if parts[0].strip() and parts[1].strip():
                    start = int(parts[0].strip())
                    end = int(parts[1].strip())
                    if start < 0 or end < start or start >= file_size:
                        raise ValueError("Rango fuera de límites")
                    end = min(end, file_size - 1)
                elif parts[0].strip():
                    start = int(parts[0].strip())
                    if start < 0 or start >= file_size:
                        raise ValueError("Inicio fuera de límites")
                    end = file_size - 1
                elif parts[1].strip():
                    suffix = int(parts[1].strip())
                    if suffix <= 0:
                        raise ValueError("Sufijo inválido")
                    start = max(0, file_size - suffix)
                    end = file_size - 1
                else:
                    raise ValueError("Rango vacío")
                status_code = 206
            except (ValueError, TypeError):
                self.send_response(416)
                self._enviar_cors()
                self.send_header("Content-Range", f"bytes */{file_size}")
                self.end_headers()
                return None

        length = max(0, end - start + 1) if file_size > 0 else 0

        self.send_response(status_code)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "public, max-age=3600")
        self._enviar_cors()
        if status_code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        return ruta, start, length

    def do_HEAD(self):
        self._preparar_respuesta()

    def do_GET(self):
        info = self._preparar_respuesta()
        if info is None:
            return
        ruta, start, length = info
        try:
            with open(ruta, "rb") as f:
                f.seek(start)
                bytes_left = length
                block_size = 64 * 1024
                while bytes_left > 0:
                    chunk = f.read(min(bytes_left, block_size))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    bytes_left -= len(chunk)
        except (ConnectionError, OSError):
            pass


def _is_port_in_use(port, host="127.0.0.1"):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def _es_servidor_pmtiles_propio(port, host="127.0.0.1"):
    """Verifica mediante OPTIONS / que el proceso en el puerto corresponde a nuestro servidor PMTiles."""
    conn = None
    try:
        conn = http.client.HTTPConnection(host, int(port), timeout=0.4)
        conn.request("OPTIONS", "/")
        resp = conn.getresponse()
        resp.read()
        expose = resp.getheader("Access-Control-Expose-Headers", "")
        return resp.status == 200 and "Accept-Ranges" in expose
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _crear_servidor_pmtiles_singleton(p: int, h: str):
    srv = ThreadingHTTPServer((h, p), PMTilesHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True, name="PMTilesServerThread")
    t.start()
    return srv


try:
    import streamlit as _st_cache_mod
    _obtener_singleton_servidor_cache = _st_cache_mod.cache_resource(show_spinner=False)(
        _crear_servidor_pmtiles_singleton
    )
except Exception:
    _obtener_singleton_servidor_cache = None


def _obtener_cache_resource_servidor(port, host):
    """Mantiene el servidor PMTiles en @st.cache_resource para sobrevivir a recargas de Streamlit."""
    if _obtener_singleton_servidor_cache is None:
        return None
    try:
        return _obtener_singleton_servidor_cache(int(port), str(host))
    except Exception:
        return None


def asegurar_servidor_pmtiles(port=PMTILES_PORT, host="127.0.0.1"):
    """
    Inicia el servidor local de teselas vectoriales en un hilo demonio si no está activo.
    Retorna la URL base del servicio o './app/static' si no pudo abrirse ningún puerto local.
    """
    global _SERVER_INSTANCE
    host_bind = _leer_config_url("PMTILES_BIND_HOST") or host
    host_probe = "127.0.0.1" if host_bind == "0.0.0.0" else host_bind
    host_publico = _leer_config_url("PMTILES_PUBLIC_HOST") or host_probe
    with _SERVER_LOCK:
        for candidato in range(int(port), int(port) + 6):
            if _es_servidor_pmtiles_propio(candidato, host_probe):
                return f"http://{host_publico}:{candidato}"
            if _is_port_in_use(candidato, host_probe):
                logger.warning("Puerto %s ocupado por otro proceso; probando puerto alterno PMTiles.", candidato)
                continue

            if candidato == int(port):
                srv_cached = _obtener_cache_resource_servidor(candidato, host_bind)
                if srv_cached is not None and _es_servidor_pmtiles_propio(candidato, host_probe):
                    _SERVER_INSTANCE = srv_cached
                    return f"http://{host_publico}:{candidato}"

            try:
                server = ThreadingHTTPServer((host_bind, candidato), PMTilesHandler)
                t = threading.Thread(target=server.serve_forever, daemon=True, name="PMTilesServerThread")
                t.start()
                _SERVER_INSTANCE = server
                return f"http://{host_publico}:{candidato}"
            except OSError as exc:
                logger.warning("No se pudo iniciar el servidor PMTiles local en %s:%s (%s)", host_bind, candidato, exc)

        logger.error("No fue posible enlazar el servidor PMTiles en el rango %s-%s; usando ./app/static.", port, int(port) + 5)
        return "./app/static"


def _leer_config_url(clave):
    try:
        import streamlit as st
        if hasattr(st, "secrets"):
            if clave in st.secrets:
                val = str(st.secrets[clave]).strip()
                if val:
                    return val
            if "pmtiles" in st.secrets and clave in st.secrets["pmtiles"]:
                val = str(st.secrets["pmtiles"][clave]).strip()
                if val:
                    return val
    except Exception:
        pass
    return os.getenv(clave, "").strip()


def _es_entorno_cloud():
    """Detecta despliegue en Streamlit Cloud o contenedor remoto donde 127.0.0.1 no es accesible al navegador."""
    if _leer_config_url("PMTILES_FORCE_LOCAL").lower() == "true":
        return False
    return (
        os.getenv("STREAMLIT_SHARING_MODE") is not None
        or os.getenv("IS_STREAMLIT_CLOUD") == "true"
        or "STREAMLIT_SERVER_BASE_URL_PATH" in os.environ
        or os.path.exists("/mount/src")
        or (os.path.exists("/app") and os.name != "nt")
        or (os.getenv("HOME") == "/home/appuser")
    )


def obtener_url_pmtiles(port=PMTILES_PORT, nombre_archivo=DEFAULT_PMTILES_FILENAME):
    """
    Retorna la URL adecuada para consumir un archivo PMTiles específico:
    1. Permite override por st.secrets / env (PMTILES_URL_<ARCHIVO>, PMTILES_URL o PMTILES_CDN_BASE).
    2. En Streamlit Cloud / remoto usa ./app/static/<archivo> (HTTP 206 nativo vía enableStaticServing).
    3. En entorno local Windows inicia el servidor HTTP 206 + CORS en 127.0.0.1 respaldado por @st.cache_resource.
    """
    nombre_seguro = _sanear_nombre_pmtiles(nombre_archivo)
    clave_especifica = "PMTILES_URL_" + nombre_seguro.replace(".pmtiles", "").upper().replace("-", "_")
    url_esp = _leer_config_url(clave_especifica)
    if url_esp:
        return url_esp

    if nombre_seguro == DEFAULT_PMTILES_FILENAME:
        url_def = _leer_config_url("PMTILES_URL")
        if url_def:
            return url_def

    base_cdn = _leer_config_url("PMTILES_CDN_BASE")
    if base_cdn:
        return f"{base_cdn.rstrip('/')}/{nombre_seguro}"

    if _leer_config_url("PMTILES_USE_STATIC").lower() == "true":
        return f"./app/static/{nombre_seguro}"

    if _es_entorno_cloud():
        return f"./app/static/{nombre_seguro}"

    base_srv = asegurar_servidor_pmtiles(port=port)
    return f"{base_srv}/{nombre_seguro}"
