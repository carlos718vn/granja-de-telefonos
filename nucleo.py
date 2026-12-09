"""Núcleo del Panel Multi-Teléfono.

Controla varios teléfonos Android emulados (LDPlayer, Android Studio o
teléfonos reales por USB) usando ADB: encender/apagar instancias, instalar
APKs, abrir aplicaciones, tocar botones por su texto, escribir en campos,
deslizar, tomar capturas y ejecutar secuencias de acciones por teléfono,
cada uno con su propio usuario de prueba.

Sin dependencias externas: solo la librería estándar de Python y ADB.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

BASE = Path(__file__).resolve().parent
ARCHIVO_PERFILES = BASE / "perfiles.json"
ARCHIVO_CONFIG = BASE / "config.json"
DIR_SECUENCIAS = BASE / "secuencias"
DIR_CAPTURAS = BASE / "capturas"
DIR_SDK = BASE / "android-sdk"
DIR_AVDS = BASE / "avds"
RUTA_ADB_LOCAL = DIR_SDK / "platform-tools" / "adb.exe"
RUTA_EMULADOR = DIR_SDK / "emulator" / "emulator.exe"


# ----------------------------------------------------------------------------
# Utilidades de proceso
# ----------------------------------------------------------------------------

def _sin_ventana() -> dict:
    """Evita que en Windows parpadeen ventanas de consola por cada comando."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def ejecutar(cmd: list[str], timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout, **_sin_ventana()
    )


# ----------------------------------------------------------------------------
# Configuración
# ----------------------------------------------------------------------------

CONFIG_DEFECTO = {
    "ruta_adb": str(RUTA_ADB_LOCAL),
    "ruta_ldconsole": r"C:\LDPlayer\LDPlayer9\ldconsole.exe",
    "puertos_ldplayer": [5555, 5557, 5559, 5561, 5563, 5565, 5567, 5569],
    "asignaciones": {},  # serial -> nombre de perfil
    "telefonos": [],  # [{serial, nombre, correo, avd, puerto}]
}


def cargar_config() -> dict:
    if ARCHIVO_CONFIG.exists():
        try:
            datos = json.loads(ARCHIVO_CONFIG.read_text(encoding="utf-8"))
            return {**CONFIG_DEFECTO, **datos}
        except (json.JSONDecodeError, OSError):
            pass
    return dict(CONFIG_DEFECTO)


def guardar_config(config: dict) -> None:
    ARCHIVO_CONFIG.write_text(
        json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# ----------------------------------------------------------------------------
# ADB
# ----------------------------------------------------------------------------

class Adb:
    def __init__(self, ruta_adb: str = "adb"):
        self.ruta = ruta_adb
        if " " in ruta_adb and not Path(ruta_adb).exists():
            import shlex
            self._base = shlex.split(ruta_adb)
        else:
            self._base = [ruta_adb]

    def _cmd(self, serial: str | None, *args: str) -> list[str]:
        cmd = list(self._base)
        if serial:
            cmd += ["-s", serial]
        cmd += list(args)
        return cmd

    def disponible(self) -> bool:
        try:
            r = ejecutar([self.ruta, "version"], timeout=10)
            return r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def version(self) -> str:
        try:
            r = ejecutar([self.ruta, "version"], timeout=10)
            return (r.stdout or r.stderr).strip().splitlines()[0]
        except Exception:
            return "ADB no encontrado"

    def listar_dispositivos(self) -> list[dict]:
        """Devuelve [{serial, estado}] según `adb devices`."""
        try:
            r = ejecutar([self.ruta, "devices"], timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return []
        dispositivos = []
        for linea in r.stdout.splitlines()[1:]:
            linea = linea.strip()
            if not linea:
                continue
            partes = linea.split()
            if len(partes) >= 2:
                dispositivos.append({"serial": partes[0], "estado": partes[1]})
        return dispositivos

    def conectar(self, direccion: str) -> tuple[bool, str]:
        try:
            r = ejecutar([self.ruta, "connect", direccion], timeout=15)
            salida = (r.stdout + r.stderr).strip()
            ok = "connected" in salida.lower() and "cannot" not in salida.lower()
            return ok, salida
        except (OSError, subprocess.TimeoutExpired) as e:
            return False, str(e)

    def conectar_ldplayer(self, puertos: list[int]) -> list[str]:
        """Intenta conectar las instancias de LDPlayer y devuelve las vivas."""
        vivas = []
        for puerto in puertos:
            direccion = f"127.0.0.1:{puerto}"
            ok, _ = self.conectar(direccion)
            if ok:
                vivas.append(direccion)
        return vivas

    def shell(self, serial: str, *args: str, timeout: int = 60) -> str:
        r = ejecutar(self._cmd(serial, "shell", *args), timeout=timeout)
        return (r.stdout or "").strip()

    # -- Acciones básicas ----------------------------------------------------

    def instalar_apk(self, serial: str, ruta_apk: str) -> tuple[bool, str]:
        r = ejecutar(self._cmd(serial, "install", "-r", ruta_apk), timeout=300)
        salida = (r.stdout + r.stderr).strip()
        return ("Success" in salida), salida

    def abrir_app(self, serial: str, paquete: str) -> str:
        return self.shell(
            serial, "monkey", "-p", paquete,
            "-c", "android.intent.category.LAUNCHER", "1",
        )

    def cerrar_app(self, serial: str, paquete: str) -> str:
        return self.shell(serial, "am", "force-stop", paquete)

    def tocar(self, serial: str, x: int, y: int) -> str:
        return self.shell(serial, "input", "tap", str(int(x)), str(int(y)))

    def deslizar(self, serial: str, x1: int, y1: int, x2: int, y2: int,
                 duracion_ms: int = 300) -> str:
        return self.shell(
            serial, "input", "swipe", str(int(x1)), str(int(y1)),
            str(int(x2)), str(int(y2)), str(int(duracion_ms)),
        )

    def tecla(self, serial: str, codigo: str) -> str:
        return self.shell(serial, "input", "keyevent", str(codigo))

    def escribir(self, serial: str, texto: str) -> str:
        """Escribe texto en el campo enfocado (escapa espacios y símbolos)."""
        seguro = texto.replace("%", "%25").replace(" ", "%s")
        seguro = re.sub(r"([&|<>\(\)\"'`\\])", r"\\\1", seguro)
        return self.shell(serial, "input", "text", seguro)

    def tamano_pantalla(self, serial: str) -> tuple[int, int]:
        salida = self.shell(serial, "wm", "size")
        m = re.search(r"(\d+)x(\d+)", salida)
        if m:
            return int(m.group(1)), int(m.group(2))
        return 1080, 1920

    def captura_bytes(self, serial: str) -> bytes | None:
        """PNG de la pantalla en memoria (para mostrarla en vivo en el muro)."""
        try:
            r = subprocess.run(
                self._cmd(serial, "exec-out", "screencap", "-p"),
                capture_output=True, timeout=20, **_sin_ventana(),
            )
            if r.returncode == 0 and r.stdout:
                return r.stdout
        except (OSError, subprocess.TimeoutExpired):
            pass
        return None

    def captura(self, serial: str, destino: Path | None = None) -> Path | None:
        DIR_CAPTURAS.mkdir(exist_ok=True)
        if destino is None:
            marca = time.strftime("%Y%m%d-%H%M%S")
            limpio = re.sub(r"[^A-Za-z0-9]+", "_", serial)
            destino = DIR_CAPTURAS / f"{limpio}-{marca}.png"
        try:
            r = subprocess.run(
                self._cmd(serial, "exec-out", "screencap", "-p"),
                capture_output=True, timeout=30, **_sin_ventana(),
            )
            if r.returncode == 0 and r.stdout:
                destino.write_bytes(r.stdout)
                return destino
        except (OSError, subprocess.TimeoutExpired):
            pass
        return None

    # -- Interfaz: tocar por texto -------------------------------------------

    def volcar_ui(self, serial: str) -> str:
        """Descarga el árbol de la pantalla actual como XML (uiautomator)."""
        self.shell(serial, "uiautomator", "dump", "/sdcard/ventana.xml")
        r = ejecutar(self._cmd(serial, "exec-out", "cat", "/sdcard/ventana.xml"),
                     timeout=30)
        return r.stdout or ""

    @staticmethod
    def _centro(bounds: str) -> tuple[int, int] | None:
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
        if not m:
            return None
        x1, y1, x2, y2 = map(int, m.groups())
        return (x1 + x2) // 2, (y1 + y2) // 2

    def buscar_elemento(self, serial: str, texto: str = "",
                        descripcion: str = "", recurso: str = "") -> dict | None:
        """Busca un elemento visible por texto, descripción o id de recurso."""
        xml = self.volcar_ui(serial)
        if not xml.strip():
            return None
        try:
            raiz = ET.fromstring(xml)
        except ET.ParseError:
            return None
        buscado = texto.strip().lower()
        for nodo in raiz.iter("node"):
            t = (nodo.get("text") or "").strip()
            d = (nodo.get("content-desc") or "").strip()
            rid = nodo.get("resource-id") or ""
            coincide = (
                (buscado and buscado in t.lower())
                or (descripcion and descripcion.lower() in d.lower())
                or (recurso and recurso in rid)
            )
            if coincide:
                centro = self._centro(nodo.get("bounds") or "")
                if centro:
                    return {"texto": t, "descripcion": d, "recurso": rid,
                            "centro": centro}
        return None

    def tocar_texto(self, serial: str, texto: str,
                    intentos: int = 6, espera: float = 1.0) -> bool:
        """Espera a que aparezca un texto en pantalla y lo toca."""
        for _ in range(intentos):
            elemento = self.buscar_elemento(serial, texto=texto)
            if elemento:
                self.tocar(serial, *elemento["centro"])
                return True
            time.sleep(espera)
        return False

    def esperar_texto(self, serial: str, texto: str,
                      intentos: int = 10, espera: float = 1.0) -> bool:
        for _ in range(intentos):
            if self.buscar_elemento(serial, texto=texto):
                return True
            time.sleep(espera)
        return False


def mapear_toque(x_img: float, y_img: float, ancho_img: int, alto_img: int,
                 ancho_real: int, alto_real: int) -> tuple[int, int]:
    """Convierte un clic sobre la miniatura del muro a coordenadas del teléfono."""
    if ancho_img <= 0 or alto_img <= 0:
        return 0, 0
    x = int(x_img / ancho_img * ancho_real)
    y = int(y_img / alto_img * alto_real)
    return max(0, min(x, ancho_real - 1)), max(0, min(y, alto_real - 1))


def factor_miniatura(ancho_real: int, ancho_destino: int) -> int:
    """Factor entero de reducción para mostrar la pantalla en un cuadrito."""
    if ancho_real <= 0 or ancho_destino <= 0:
        return 1
    return max(1, round(ancho_real / ancho_destino))


# ----------------------------------------------------------------------------
# Emulador Android integrado (el motor que trae la aplicación)
# ----------------------------------------------------------------------------

PLANTILLA_CONFIG_AVD = """AvdId={nombre}
avd.ini.displayname={nombre}
avd.ini.encoding=UTF-8
abi.type=x86_64
disk.dataPartition.size=4G
fastboot.forceColdBoot=no
hw.cpu.ncore=2
hw.device.manufacturer=Google
hw.device.name=pixel_6
hw.gpu.enabled=yes
hw.gpu.mode=swiftshader_indirect
hw.keyboard=yes
hw.lcd.density=420
hw.lcd.height=2400
hw.lcd.width=1080
hw.ramSize={ram}
image.sysdir.1=system-images\\android-34\\google_apis\\x86_64\\
PlayStore.enabled=no
showDeviceFrame=no
skin.dynamic=yes
tag.display=Google APIs
tag.id=google_apis
vm.heapSize=256
"""


def motor_instalado() -> bool:
    """¿Ya se descargó el motor Android (emulador + imagen + ADB)?"""
    return (
        RUTA_EMULADOR.exists()
        and RUTA_ADB_LOCAL.exists()
        and (DIR_SDK / "system-images" / "android-34" / "google_apis"
             / "x86_64" / "system.img").exists()
    )


def ram_recomendada_mb(ram_total_gb: float | None) -> int:
    """Memoria por teléfono según la RAM de la PC: con 8 GB, tres teléfonos
    de 2 GB saturan la máquina y no arrancan; con 1,25 GB caben y trabajan."""
    if ram_total_gb is None:
        return 1280
    if ram_total_gb <= 8.5:
        return 1280
    if ram_total_gb <= 16.5:
        return 1536
    return 2048


def ajustar_ram_avd(nombre: str, ram_mb: int) -> bool:
    """Pone la memoria indicada en un teléfono ya creado (antes de encenderlo)."""
    config = DIR_AVDS / f"{nombre}.avd" / "config.ini"
    if not config.exists():
        return False
    texto = config.read_text(encoding="utf-8")
    nuevo = re.sub(r"(?m)^hw\.ramSize=.*$", f"hw.ramSize={ram_mb}", texto)
    if nuevo != texto:
        config.write_text(nuevo, encoding="utf-8")
    return True


def crear_avd(nombre: str, ram_mb: int = 1280) -> Path:
    """Crea un teléfono virtual (AVD) sin necesitar Java ni Android Studio."""
    DIR_AVDS.mkdir(exist_ok=True)
    carpeta = DIR_AVDS / f"{nombre}.avd"
    carpeta.mkdir(exist_ok=True)
    (carpeta / "config.ini").write_text(
        PLANTILLA_CONFIG_AVD.format(nombre=nombre, ram=ram_mb),
        encoding="utf-8")
    (DIR_AVDS / f"{nombre}.ini").write_text(
        "avd.ini.encoding=UTF-8\n"
        f"path={carpeta}\n"
        f"path.rel=avd\\{nombre}.avd\n"
        "target=android-34\n",
        encoding="utf-8")
    return carpeta


def avds_existentes() -> list[str]:
    if not DIR_AVDS.exists():
        return []
    return sorted(p.name[:-4] for p in DIR_AVDS.glob("*.avd"))


def lanzar_emulador(nombre: str, puerto: int, proxy: str = "") -> subprocess.Popen:
    """Enciende un teléfono virtual sin ventana propia (vive en la Granja).

    Con `proxy` (formato servidor:puerto o usuario:clave@servidor:puerto)
    el teléfono sale a internet por ese proxy: su IP pública es la del
    proxy, distinta a la de los demás teléfonos.
    """
    entorno = dict(os.environ)
    entorno["ANDROID_SDK_ROOT"] = str(DIR_SDK)
    entorno["ANDROID_AVD_HOME"] = str(DIR_AVDS)
    entorno["ANDROID_EMULATOR_HOME"] = str(BASE / "emulator-home")
    comando = [str(RUTA_EMULADOR), "-avd", nombre, "-port", str(puerto),
               "-no-window", "-gpu", "swiftshader_indirect", "-no-audio",
               "-no-boot-anim", "-netdelay", "none", "-netspeed", "full"]
    if proxy.strip():
        comando += ["-http-proxy", proxy.strip()]
    registro = ruta_registro_emulador(nombre)
    registro.parent.mkdir(exist_ok=True)
    salida = open(registro, "wb")
    return subprocess.Popen(
        comando,
        env=entorno, stdout=salida, stderr=subprocess.STDOUT,
        **_sin_ventana(),
    )


def ruta_registro_emulador(nombre: str) -> Path:
    return BASE / "registros" / f"{nombre}.log"


def ultimo_error_emulador(nombre: str) -> str:
    """Últimas líneas útiles del registro del emulador, para decirle al
    usuario por qué un teléfono no arrancó, en vez de dejarlo adivinando."""
    registro = ruta_registro_emulador(nombre)
    if not registro.exists():
        return ""
    try:
        lineas = registro.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    utiles = [l.strip() for l in lineas if l.strip()]
    claves = ("error", "fatal", "failed", "cannot", "unable", "denied",
              "not found", "no such", "exited")
    con_clave = [l for l in utiles if any(c in l.lower() for c in claves)]
    elegidas = (con_clave or utiles)[-2:]
    texto = " ".join(elegidas)
    return texto[:300]


# País por teléfono: ubicación GPS, zona horaria e idioma que acompañan
# al proxy de ese país, para que el teléfono parezca estar ahí de verdad.
PAISES = {
    "": None,
    "Republica Dominicana": {"lat": 18.4861, "lon": -69.9312,
                             "tz": "America/Santo_Domingo", "idioma": "es-DO"},
    "Estados Unidos": {"lat": 25.7617, "lon": -80.1918,
                       "tz": "America/New_York", "idioma": "es-US"},
    "Mexico": {"lat": 19.4326, "lon": -99.1332,
               "tz": "America/Mexico_City", "idioma": "es-MX"},
    "Colombia": {"lat": 4.7109, "lon": -74.0721,
                 "tz": "America/Bogota", "idioma": "es-CO"},
    "Panama": {"lat": 8.9824, "lon": -79.5199,
               "tz": "America/Panama", "idioma": "es-PA"},
    "Guatemala": {"lat": 14.6349, "lon": -90.5069,
                  "tz": "America/Guatemala", "idioma": "es-GT"},
    "Espana": {"lat": 40.4168, "lon": -3.7038,
               "tz": "Europe/Madrid", "idioma": "es-ES"},
}


def aplicar_pais(adb: "Adb", serial: str, pais: str) -> None:
    """Pone el GPS, la zona horaria y el idioma del país elegido."""
    datos = PAISES.get(pais)
    if not datos:
        return
    try:
        ejecutar(adb._cmd(serial, "emu", "geo", "fix",
                          str(datos["lon"]), str(datos["lat"])), timeout=15)
    except Exception:
        pass
    for args in (
        ("settings", "put", "global", "time_zone", datos["tz"]),
        ("setprop", "persist.sys.timezone", datos["tz"]),
        ("setprop", "persist.sys.locale", datos["idioma"]),
        ("settings", "put", "system", "system_locales", datos["idioma"]),
    ):
        try:
            adb.shell(serial, *args)
        except Exception:
            pass


def aplicar_proxy(adb: "Adb", serial: str, proxy: str) -> None:
    """Pone también el proxy dentro de Android (para las apps que lo leen)."""
    proxy = proxy.strip()
    if not proxy:
        try:
            adb.shell(serial, "settings", "put", "global", "http_proxy", ":0")
        except Exception:
            pass
        return
    destino = proxy.rsplit("@", 1)[-1]  # servidor:puerto
    try:
        adb.shell(serial, "settings", "put", "global", "http_proxy", destino)
    except Exception:
        pass


def esperar_arranque(adb: "Adb", serial: str, timeout: int = 900,
                     progreso=None) -> bool:
    """Espera a que el teléfono termine de encender (boot completado).

    `progreso` recibe avisos para la pantalla: «respondiendo» cuando
    Android ya contesta (va por buen camino) aunque aún no termine."""
    limite = time.time() + timeout
    avisado = False
    while time.time() < limite:
        try:
            valor = adb.shell(serial, "getprop", "sys.boot_completed")
            if valor.strip() == "1":
                return True
            if not avisado and progreso is not None:
                avisado = True
                progreso("respondiendo")
        except Exception:
            pass
        time.sleep(3)
    return False


def interpretar_aceleracion(texto: str) -> tuple[bool | None, str]:
    """Lee la salida de `emulator -accel-check`: sin aceleración (WHPX o
    AEHD) los teléfonos tardan una eternidad o no arrancan."""
    bajo = texto.lower()
    lineas = [l.strip() for l in texto.splitlines() if l.strip()]
    codigo = lineas[1] if len(lineas) > 1 and lineas[0].lower().startswith("accel") else ""
    if codigo == "0":
        return True, "aceleración activa"
    if codigo and codigo != "0":
        return False, "sin aceleración"
    if "is installed and usable" in bajo or "whpx" in bajo and "usable" in bajo:
        return True, "aceleración activa"
    if "aehd" in bajo and ("usable" in bajo or "installed" in bajo):
        return True, "aceleración activa (AEHD)"
    if "not installed" in bajo or "not usable" in bajo or "no accelerator" in bajo:
        return False, "sin aceleración"
    if not texto.strip():
        return None, "no se pudo comprobar"
    return None, texto.strip().splitlines()[-1][:120]


NOMBRES_PROGRAMAS = {
    "chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox",
    "whatsapp": "WhatsApp", "telegram": "Telegram", "spotify": "Spotify",
    "discord": "Discord", "code": "VS Code", "winword": "Word",
    "excel": "Excel", "powerpnt": "PowerPoint", "outlook": "Outlook",
    "teams": "Teams", "ms-teams": "Teams", "zoom": "Zoom",
    "obs64": "OBS", "capcut": "CapCut", "vlc": "VLC", "steam": "Steam",
    "brave": "Brave", "opera": "Opera", "photoshop": "Photoshop",
    "premiere pro": "Premiere", "adobe premiere pro": "Premiere",
}

# Programas que nunca se le pide cerrar al usuario: son de Windows o de la
# propia Granja (cerrar el emulador o Python apagaría los teléfonos).
PROGRAMAS_NO_CERRAR = {
    "svchost", "dwm", "explorer", "system", "registry", "csrss",
    "winlogon", "lsass", "services", "fontdrvhost", "sihost",
    "taskhostw", "idle", "python", "pythonw", "powershell", "pwsh",
    "adb", "emulator", "qemu-system-x86_64", "conhost", "ctfmon",
    "spoolsv", "searchindexer", "wmiprvse", "audiodg", "smss",
    "wininit", "lsaiso", "vmmem", "memory compression",
}


def interpretar_programas(valor: str) -> list[dict]:
    """Lee la línea `programas=chrome:1820,msedge:640` (MB por programa)
    y devuelve los que sí se pueden cerrar, con nombre legible, de mayor
    a menor. Así el veredicto dice exactamente qué cerrar, sin adivinar."""
    programas = []
    for parte in valor.split(","):
        if ":" not in parte:
            continue
        nombre, mb = parte.rsplit(":", 1)
        nombre = nombre.strip().lower()
        try:
            mb = int(mb)
        except ValueError:
            continue
        if not nombre or nombre in PROGRAMAS_NO_CERRAR or mb < 150:
            continue
        programas.append({"nombre": NOMBRES_PROGRAMAS.get(nombre, nombre),
                          "mb": mb})
    programas.sort(key=lambda p: p["mb"], reverse=True)
    return programas[:3]


def _gb_texto(mb: int) -> str:
    return f"{mb / 1024:.1f}".replace(".", ",") + " GB"


def interpretar_revision(texto: str, aceleracion: str = "") -> dict:
    """Convierte la salida de PowerShell (clave=valor) en un diagnóstico claro."""
    datos = {}
    for linea in texto.splitlines():
        if "=" in linea:
            clave, valor = linea.split("=", 1)
            datos[clave.strip().lower()] = valor.strip()
    programas = interpretar_programas(datos.get("programas", ""))
    virt = datos.get("virtualizacion", "").lower()
    virtualizacion = True if virt == "true" else (False if virt == "false" else None)
    def _gb(clave):
        try:
            return round(int(datos[clave]) / 1024 / 1024, 1)
        except (KeyError, ValueError):
            return None
    ram_total = _gb("ram_total_kb")
    ram_libre = _gb("ram_libre_kb")
    if virtualizacion is False:
        veredicto = ("La virtualización está DESHABILITADA: por eso los teléfonos "
                     "tardan tanto o no encienden. Hay que activarla una sola vez "
                     "en la BIOS/UEFI de la PC (opción VT-x, AMD-V o SVM).")
    elif virtualizacion is True:
        veredicto = ("La virtualización está HABILITADA: tu PC sí puede con los "
                     "teléfonos. La primera vez cada uno tarda varios minutos "
                     "creando su disco; después encienden más rápido.")
    else:
        veredicto = ("No pude leer la virtualización automáticamente. Revísala "
                     "a mano: Ctrl+Shift+Esc → Rendimiento → CPU → Virtualización.")
    if ram_libre is not None and ram_libre < 3:
        veredicto += (" Ojo: te queda poca memoria libre "
                      f"({ram_libre} GB); enciende los teléfonos de uno en "
                      "uno.")
        if programas:
            mayor = programas[0]
            veredicto += (f" El programa que más memoria te está quitando "
                          f"es {mayor['nombre']} ({_gb_texto(mayor['mb'])}): "
                          "ciérralo y esa memoria queda libre para los "
                          "teléfonos.")
            if len(programas) > 1 and programas[1]["mb"] >= 400:
                segundo = programas[1]
                veredicto += (f" El segundo es {segundo['nombre']} "
                              f"({_gb_texto(segundo['mb'])}); ciérralo "
                              "también si puedes.")
        else:
            veredicto += " Cierra los programas pesados que tengas abiertos."
    ram_tel = ram_recomendada_mb(ram_total)
    if ram_total is not None and ram_total <= 8.5:
        gb_tel = f"{ram_tel / 1024:.2f}".rstrip("0").rstrip(".").replace(".", ",")
        veredicto += (f" Tu PC tiene {ram_total} GB de memoria: cada teléfono "
                      f"ahora usa {gb_tel} GB "
                      "para que quepan los tres sin saturarla.")
    acel_ok, acel_texto = interpretar_aceleracion(aceleracion)
    if acel_ok is False:
        veredicto += (" Falta la aceleración de Windows (WHPX): sin ella los "
                      "teléfonos tardan muchísimo o no arrancan. Se activa una "
                      "sola vez: busca «Activar o desactivar las "
                      "características de Windows», marca «Plataforma de "
                      "hipervisor de Windows», acepta y reinicia la PC.")
    elif acel_ok:
        veredicto += " La aceleración de los teléfonos está activa."
    else:
        veredicto += f" Aceleración: {acel_texto}."
    return {"virtualizacion": virtualizacion, "ram_total_gb": ram_total,
            "ram_libre_gb": ram_libre, "ram_por_telefono_mb": ram_tel,
            "aceleracion": acel_texto, "aceleracion_ok": acel_ok,
            "veredicto": veredicto, "programas_pesados": programas}


def revisar_pc() -> dict:
    """Revisa virtualización y memoria de la PC (Windows) sin que el usuario
    tenga que buscar nada: un clic y la Granja le dice qué pasa."""
    guion = (
        "$p = Get-CimInstance Win32_Processor | Select-Object -First 1; "
        "$os = Get-CimInstance Win32_OperatingSystem; "
        "\"virtualizacion=$($p.VirtualizationFirmwareEnabled)\"; "
        "\"ram_total_kb=$($os.TotalVisibleMemorySize)\"; "
        "\"ram_libre_kb=$($os.FreePhysicalMemory)\"; "
        # Los programas que más memoria usan (sumados por nombre), para
        # que el veredicto diga exactamente cuál cerrar.
        "$top = Get-Process | Group-Object ProcessName | ForEach-Object { "
        "[PSCustomObject]@{ n = $_.Name; mb = [math]::Round("
        "($_.Group | Measure-Object WorkingSet64 -Sum).Sum / 1MB) } } | "
        "Sort-Object mb -Descending | Select-Object -First 6 | "
        "ForEach-Object { \"$($_.n):$($_.mb)\" }; "
        "\"programas=\" + ($top -join ',')"
    )
    aceleracion = ""
    if motor_instalado():
        try:
            ra = ejecutar([str(RUTA_EMULADOR), "-accel-check"], timeout=60)
            aceleracion = (ra.stdout or "") + (ra.stderr or "")
        except (OSError, subprocess.TimeoutExpired):
            aceleracion = ""
    try:
        r = ejecutar(["powershell", "-NoProfile", "-Command", guion], timeout=30)
        return interpretar_revision(r.stdout, aceleracion)
    except (OSError, subprocess.TimeoutExpired):
        return interpretar_revision("", aceleracion)


def activar_aceleracion() -> dict:
    """Activa la Plataforma de hipervisor de Windows (WHPX), la aceleración
    que los teléfonos necesitan para arrancar rápido. Pide permiso de
    administrador (Windows muestra su aviso) y requiere reiniciar la PC."""
    if os.name != "nt":
        return {"ok": False, "mensaje": "Esto solo aplica en Windows."}
    resultado = BASE / "registros" / "aceleracion.txt"
    resultado.parent.mkdir(exist_ok=True)
    try:
        resultado.unlink(missing_ok=True)
    except OSError:
        pass
    guion = (
        "try { "
        "Enable-WindowsOptionalFeature -Online -FeatureName HypervisorPlatform "
        "-All -NoRestart | Out-Null; "
        "Enable-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform "
        "-All -NoRestart | Out-Null; "
        f"'ok' | Out-File -FilePath '{resultado}' -Encoding utf8 "
        "} catch { "
        f"(\"error: \" + $_.Exception.Message) | Out-File -FilePath '{resultado}' -Encoding utf8 "
        "}"
    )
    try:
        ejecutar(
            ["powershell", "-NoProfile", "-Command",
             "Start-Process powershell -Verb RunAs -Wait -ArgumentList "
             f"'-NoProfile','-Command','{guion}'"],
            timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return {"ok": False,
                "mensaje": "No se pudo completar. Si Windows pidió permiso y "
                           "pulsaste «No», inténtalo otra vez y pulsa «Sí»."}
    texto = ""
    if resultado.exists():
        texto = resultado.read_text(encoding="utf-8", errors="replace").strip()
    if texto.startswith("ok"):
        return {"ok": True,
                "mensaje": "Aceleración activada. Ahora REINICIA la PC y "
                           "vuelve a abrir la Granja: los teléfonos van a "
                           "encender en 1 o 2 minutos."}
    return {"ok": False,
            "mensaje": "Windows no dejó activarla automáticamente"
                       + (f" ({texto[:160]})" if texto else "")
                       + ". Actívala a mano: busca «Activar o desactivar las "
                         "características de Windows», marca «Plataforma de "
                         "hipervisor de Windows», acepta y reinicia la PC."}


def apagar_emulador(adb: "Adb", serial: str) -> None:
    try:
        ejecutar(adb._cmd(serial, "emu", "kill"), timeout=15)
    except Exception:
        pass


# ----------------------------------------------------------------------------
# LDPlayer (opcional, si el usuario ya lo tiene)
# ----------------------------------------------------------------------------

class LdPlayer:
    def __init__(self, ruta_ldconsole: str):
        self.ruta = ruta_ldconsole

    def disponible(self) -> bool:
        return bool(self.ruta) and Path(self.ruta).exists()

    def listar(self) -> list[dict]:
        """ldconsole list2 -> indice,nombre,topHandle,bindHandle,android,estado,pid"""
        if not self.disponible():
            return []
        try:
            r = ejecutar([self.ruta, "list2"], timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return []
        instancias = []
        for linea in r.stdout.splitlines():
            partes = linea.strip().split(",")
            if len(partes) >= 6 and partes[0].isdigit():
                instancias.append({
                    "indice": int(partes[0]),
                    "nombre": partes[1],
                    "encendida": partes[5] == "1",
                })
        return instancias

    def crear(self, nombre: str) -> str:
        """ldconsole add --name X -> crea una instancia nueva (telefono nuevo)."""
        r = ejecutar([self.ruta, "add", "--name", nombre], timeout=120)
        return (r.stdout + r.stderr).strip()

    def encender(self, indice: int) -> str:
        r = ejecutar([self.ruta, "launch", "--index", str(indice)], timeout=60)
        return (r.stdout + r.stderr).strip()

    def apagar(self, indice: int) -> str:
        r = ejecutar([self.ruta, "quit", "--index", str(indice)], timeout=60)
        return (r.stdout + r.stderr).strip()


# ----------------------------------------------------------------------------
# Perfiles de usuario de prueba
# ----------------------------------------------------------------------------

@dataclass
class Perfil:
    nombre: str
    usuario: str = ""
    clave: str = ""
    datos: dict = field(default_factory=dict)

    def valor(self, campo: str) -> str:
        if campo == "usuario":
            return self.usuario
        if campo == "clave":
            return self.clave
        if campo == "nombre":
            return self.nombre
        return str(self.datos.get(campo, ""))


def cargar_perfiles() -> list[Perfil]:
    if ARCHIVO_PERFILES.exists():
        try:
            datos = json.loads(ARCHIVO_PERFILES.read_text(encoding="utf-8"))
            return [Perfil(**p) for p in datos]
        except (json.JSONDecodeError, OSError, TypeError):
            pass
    return []


def guardar_perfiles(perfiles: list[Perfil]) -> None:
    ARCHIVO_PERFILES.write_text(
        json.dumps([vars(p) for p in perfiles], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def sustituir(texto: str, perfil: Perfil | None) -> str:
    """Reemplaza {usuario}, {clave}, {nombre} y {campo} con datos del perfil."""
    if perfil is None:
        return texto
    def reemplazo(m: re.Match) -> str:
        return perfil.valor(m.group(1))
    return re.sub(r"\{([a-zA-Z0-9_]+)\}", reemplazo, texto)


# ----------------------------------------------------------------------------
# Secuencias de acciones
# ----------------------------------------------------------------------------

TIPOS_PASO = {
    "abrir_app": "Abrir aplicación (paquete)",
    "cerrar_app": "Cerrar aplicación (paquete)",
    "esperar": "Esperar segundos",
    "esperar_texto": "Esperar a que aparezca un texto",
    "tocar_texto": "Tocar el botón/texto indicado",
    "tocar_xy": "Tocar coordenadas x,y",
    "escribir": "Escribir texto (acepta {usuario}, {clave}…)",
    "deslizar": "Deslizar x1,y1 -> x2,y2",
    "tecla": "Tecla (4=atrás, 3=inicio, 66=enter)",
    "captura": "Tomar captura de pantalla",
}


def cargar_secuencias() -> dict[str, list[dict]]:
    DIR_SECUENCIAS.mkdir(exist_ok=True)
    secuencias = {}
    for archivo in sorted(DIR_SECUENCIAS.glob("*.json")):
        try:
            datos = json.loads(archivo.read_text(encoding="utf-8"))
            if isinstance(datos, dict) and "pasos" in datos:
                secuencias[datos.get("nombre", archivo.stem)] = datos["pasos"]
            elif isinstance(datos, list):
                secuencias[archivo.stem] = datos
        except (json.JSONDecodeError, OSError):
            continue
    return secuencias


def guardar_secuencia(nombre: str, pasos: list[dict]) -> Path:
    DIR_SECUENCIAS.mkdir(exist_ok=True)
    limpio = re.sub(r"[^A-Za-z0-9_-]+", "-", nombre).strip("-") or "secuencia"
    destino = DIR_SECUENCIAS / f"{limpio}.json"
    destino.write_text(
        json.dumps({"nombre": nombre, "pasos": pasos},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return destino


class EjecutorSecuencia:
    """Ejecuta una secuencia en un teléfono, paso a paso, con registro."""

    def __init__(self, adb: Adb, registrar=lambda texto: None):
        self.adb = adb
        self.registrar = registrar
        self.detener = False

    def ejecutar(self, serial: str, pasos: list[dict],
                 perfil: Perfil | None = None) -> bool:
        self.detener = False
        etiqueta = f"[{serial}]"
        for i, paso in enumerate(pasos, 1):
            if self.detener:
                self.registrar(f"{etiqueta} Secuencia detenida por el usuario.")
                return False
            tipo = paso.get("tipo", "")
            valor = sustituir(str(paso.get("valor", "")), perfil)
            self.registrar(f"{etiqueta} Paso {i}/{len(pasos)}: "
                           f"{TIPOS_PASO.get(tipo, tipo)} -> {valor}")
            ok = self._paso(serial, tipo, valor, paso)
            if not ok:
                self.registrar(f"{etiqueta} El paso {i} no se pudo completar.")
                if paso.get("critico", True):
                    return False
            time.sleep(float(paso.get("pausa", 0.6)))
        self.registrar(f"{etiqueta} Secuencia completada.")
        return True

    def _paso(self, serial: str, tipo: str, valor: str, paso: dict) -> bool:
        adb = self.adb
        if tipo == "abrir_app":
            adb.abrir_app(serial, valor)
            return True
        if tipo == "cerrar_app":
            adb.cerrar_app(serial, valor)
            return True
        if tipo == "esperar":
            time.sleep(float(valor or 1))
            return True
        if tipo == "esperar_texto":
            return adb.esperar_texto(serial, valor)
        if tipo == "tocar_texto":
            return adb.tocar_texto(serial, valor)
        if tipo == "tocar_xy":
            m = re.match(r"\s*(\d+)\s*,\s*(\d+)", valor)
            if not m:
                return False
            adb.tocar(serial, int(m.group(1)), int(m.group(2)))
            return True
        if tipo == "escribir":
            adb.escribir(serial, valor)
            return True
        if tipo == "deslizar":
            nums = re.findall(r"\d+", valor)
            if len(nums) < 4:
                return False
            adb.deslizar(serial, *map(int, nums[:4]))
            return True
        if tipo == "tecla":
            adb.tecla(serial, valor or "4")
            return True
        if tipo == "captura":
            return adb.captura(serial) is not None
        self.registrar(f"Tipo de paso desconocido: {tipo}")
        return False
