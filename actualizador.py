"""Actualización automática de la Granja.

Al abrir la aplicación, revisa si hay una versión nueva publicada.
Si la hay, la descarga y la aplica sola: tus teléfonos, correos,
proxys y países guardados no se tocan. Nunca tienes que descargar
ni instalar nada a mano otra vez.
"""
from __future__ import annotations

import json
import os
import shutil
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
ARCHIVO_VERSION = BASE / "version.json"

URL_VERSION = os.environ.get(
    "MURO_URL_VERSION",
    "https://raw.githubusercontent.com/carlos718vn/granja-de-telefonos/main/version.json")
URL_ZIP = os.environ.get(
    "MURO_URL_ZIP",
    "https://codeload.github.com/carlos718vn/granja-de-telefonos/zip/refs/heads/main")

ARCHIVOS_CODIGO = ["nucleo.py", "servidor.py", "muro.html", "setup.py",
                   "arranque.py", "actualizador.py", "version.json"]


def version_local() -> str:
    try:
        return json.loads(ARCHIVO_VERSION.read_text(encoding="utf-8"))["version"]
    except Exception:
        return "0.0.0"


def _tupla(version: str) -> tuple[int, ...]:
    partes = []
    for pedazo in version.strip().split("."):
        numero = "".join(c for c in pedazo if c.isdigit())
        partes.append(int(numero) if numero else 0)
    return tuple(partes)


def hay_actualizacion() -> tuple[bool, str]:
    """(¿hay nueva?, versión remota). Sin internet devuelve (False, '')."""
    try:
        with urllib.request.urlopen(URL_VERSION, timeout=15) as respuesta:
            remota = json.loads(respuesta.read().decode("utf-8"))["version"]
    except Exception:
        return False, ""
    return _tupla(remota) > _tupla(version_local()), remota


def aplicar_actualizacion() -> bool:
    """Descarga la versión nueva y reemplaza solo los archivos de código."""
    hay, remota = hay_actualizacion()
    if not hay:
        return False
    print(f"Actualizando la Granja a la versión {remota}...")
    carpeta = BASE / "descargas"
    carpeta.mkdir(exist_ok=True)
    zip_path = carpeta / "actualizacion.zip"
    with urllib.request.urlopen(URL_ZIP, timeout=120) as respuesta:
        zip_path.write_bytes(respuesta.read())
    destino = carpeta / "actualizacion"
    if destino.exists():
        shutil.rmtree(destino)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(destino)
    # El zip de GitHub trae una carpeta raíz (repo-main/); se busca dentro
    raiz = next((p for p in destino.iterdir() if p.is_dir()), destino)
    for nombre in ARCHIVOS_CODIGO:
        origen = raiz / nombre
        if origen.exists():
            respaldo = BASE / (nombre + ".bak")
            actual = BASE / nombre
            if actual.exists():
                shutil.copy2(actual, respaldo)
            shutil.copy2(origen, actual)
    # Secuencias nuevas: se agregan sin borrar las del usuario
    dir_sec = raiz / "secuencias"
    if dir_sec.exists():
        (BASE / "secuencias").mkdir(exist_ok=True)
        for archivo in dir_sec.glob("*.json"):
            if not (BASE / "secuencias" / archivo.name).exists():
                shutil.copy2(archivo, BASE / "secuencias" / archivo.name)
    print(f"Granja actualizada a la versión {remota}.")
    return True


def revisar_y_actualizar() -> bool:
    """Punto de entrada: True si se actualizó (hay que reiniciar)."""
    try:
        return aplicar_actualizacion()
    except Exception as e:
        print(f"No se pudo revisar la actualización ({e}). "
              "La Granja sigue con la versión actual.")
        return False
