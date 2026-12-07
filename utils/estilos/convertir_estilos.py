# -*- coding: utf-8 -*-
"""
Convertidor oficial de QGIS Style (.xml / .txt) a Diccionario JSON para el Modelo 3D.
"""
import json
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
ARCHIVO_ORIGEN = BASE_DIR / "estilos_unificados_COMPLETO.txt"


def main():
    diccionario_estilos = {}
    print(f"📖 Leyendo {ARCHIVO_ORIGEN}...")

    patron = re.compile(
        r'<symbol[^>]+name="([^"]+)"[\s\S]*?<Option[^>]+name="color"[^>]+value="(\d+),(\d+),(\d+)',
        re.MULTILINE,
    )

    contenido = Path(ARCHIVO_ORIGEN).read_text(encoding="utf-8", errors="ignore")
    for nombre_simbolo, r, g, b in patron.findall(contenido):
        hex_color = f"#{int(r):02X}{int(g):02X}{int(b):02X}"
        nombre_limpio = nombre_simbolo.strip().upper()
        diccionario_estilos[nombre_limpio] = hex_color

        match_compuesto = re.search(r"[\d\.]*([A-Za-z\(\)\-_/]+)(.*)", nombre_limpio)
        if match_compuesto:
            clave_aislada = match_compuesto.group(1).strip()
            descripcion = match_compuesto.group(2).strip()
            if clave_aislada:
                diccionario_estilos[clave_aislada] = hex_color
            if descripcion:
                diccionario_estilos[descripcion] = hex_color

    ruta_salida = BASE_DIR / "estilos_oficiales_sgm.json"
    ruta_salida.write_text(
        json.dumps(diccionario_estilos, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"\n🎉 ¡LISTO! Se extrajeron {len(diccionario_estilos)} reglas de color oficiales del SGM.")
    print(f"📁 Archivo generado: {ruta_salida.resolve()}")
    print("👉 Mueve 'estilos_oficiales_sgm.json' a tu carpeta: data/geologia/estilos_oficiales_sgm.json")


if __name__ == "__main__":
    main()
