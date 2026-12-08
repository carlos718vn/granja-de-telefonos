"""Instalación automática del motor Android (solo la primera vez).

Descarga de los servidores oficiales de Google:
- ADB (platform-tools)
- El emulador Android para Windows
- La imagen de Android 14 (API 34)

Y crea los primeros 3 teléfonos. No necesitas instalar nada a mano:
sin Python del sistema, sin Java, sin LDPlayer.
"""
from __future__ import annotations

import sys
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import nucleo

BASE = Path(__file__).resolve().parent
SDK = nucleo.DIR_SDK
DESCARGAS = BASE / "descargas"

URL_PLATFORM_TOOLS = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
URL_REPO = "https://dl.google.com/android/repository/repository2-3.xml"
URL_SYSIMG = "https://dl.google.com/android/repository/sys-img/google_apis/sys-img2-3.xml"
BASE_DL = "https://dl.google.com/android/repository/"


def descargar(url: str, destino: Path, etiqueta: str) -> Path:
    destino.parent.mkdir(parents=True, exist_ok=True)
    print(f"Descargando {etiqueta}...")
    with urllib.request.urlopen(url, timeout=120) as respuesta:
        total = int(respuesta.headers.get("Content-Length") or 0)
        bajado = 0
        ultimo = -1
        with open(destino, "wb") as archivo:
            while True:
                bloque = respuesta.read(1024 * 256)
                if not bloque:
                    break
                archivo.write(bloque)
                bajado += len(bloque)
                if total:
                    pct = bajado * 100 // total
                    if pct != ultimo and pct % 5 == 0:
                        print(f"  {etiqueta}: {pct}%")
                        ultimo = pct
    print(f"  {etiqueta}: listo ({destino.stat().st_size // (1024*1024)} MB)")
    return destino


def descomprimir(zip_path: Path, destino: Path, etiqueta: str) -> None:
    print(f"Instalando {etiqueta}...")
    destino.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(destino)


def buscar_url(xml_url: str, paquete: str, host_os: str = "") -> str:
    """Busca la URL de descarga de un paquete en el índice oficial de Google."""
    with urllib.request.urlopen(xml_url, timeout=60) as respuesta:
        raiz = ET.fromstring(respuesta.read())
    candidatas = []
    for nodo in raiz.iter():
        if nodo.tag.endswith("remotePackage") and nodo.get("path") == paquete:
            for archivo in nodo.iter():
                if archivo.tag.endswith("archive"):
                    url = ""
                    sistema = ""
                    for hijo in archivo.iter():
                        if hijo.tag.endswith("url"):
                            url = hijo.text or ""
                        if hijo.tag.endswith("host-os"):
                            sistema = hijo.text or ""
                    if url and (not host_os or sistema == host_os):
                        candidatas.append(url)
    if not candidatas:
        raise RuntimeError(f"No se encontró el paquete {paquete} en {xml_url}")
    url = candidatas[0]
    if url.startswith("http"):
        return url
    # Las URLs del índice son relativas a la carpeta del índice
    carpeta = xml_url.rsplit("/", 1)[0] + "/"
    return carpeta + url


def main() -> int:
    print("=" * 56)
    print("  GRANJA DE TELEFONOS - Instalando el motor Android")
    print("  Esto pasa una sola vez. Puede tardar varios minutos")
    print("  (se descargan unos 1.2 GB de Google).")
    print("=" * 56)
    DESCARGAS.mkdir(exist_ok=True)
    SDK.mkdir(parents=True, exist_ok=True)

    if not nucleo.RUTA_ADB_LOCAL.exists():
        z = descargar(URL_PLATFORM_TOOLS, DESCARGAS / "platform-tools.zip",
                      "herramientas ADB")
        descomprimir(z, SDK, "herramientas ADB")

    if not nucleo.RUTA_EMULADOR.exists():
        url = buscar_url(URL_REPO, "emulator", host_os="windows")
        z = descargar(url, DESCARGAS / "emulator.zip", "emulador Android")
        descomprimir(z, SDK, "emulador Android")

    imagen = (SDK / "system-images" / "android-34" / "google_apis"
              / "x86_64" / "system.img")
    if not imagen.exists():
        url = buscar_url(URL_SYSIMG, "system-images;android-34;google_apis;x86_64")
        z = descargar(url, DESCARGAS / "android14.zip", "Android 14")
        destino = SDK / "system-images" / "android-34" / "google_apis"
        descomprimir(z, destino, "Android 14")
        # El zip trae la carpeta x86_64; si vino con otro nombre, se ajusta
        if not imagen.exists():
            for carpeta in destino.iterdir():
                if carpeta.is_dir() and (carpeta / "system.img").exists():
                    carpeta.rename(destino / "x86_64")
                    break

    print("Creando tus primeros teléfonos...")
    for i in (1, 2, 3):
        nombre = f"Telefono{i}"
        if nombre not in nucleo.avds_existentes():
            nucleo.crear_avd(nombre)
            print(f"  {nombre} creado")

    if not nucleo.motor_instalado():
        print("Algo no quedó bien instalado. Revisa tu internet y "
              "vuelve a abrir la Granja.")
        return 1

    (BASE / "instalado.ok").write_text("ok", encoding="utf-8")
    print()
    print("LISTO. El motor Android quedó instalado.")
    print("Abriendo la Granja...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
