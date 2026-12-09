"""Servidor del Granja de Teléfonos.

Sirve la ventana de la Granja en tu navegador (http://127.0.0.1:8765) y controla
los teléfonos: pantallas en vivo, clics, deslizamientos, texto, abrir apps,
instalar APKs y secuencias. Todo corre en tu PC; nada sale a internet.
"""
from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import nucleo
from nucleo import Adb, EjecutorSecuencia, Perfil

BASE = Path(__file__).resolve().parent
PUERTO_WEB = 8765
PUERTO_BASE_EMULADOR = 5554

config = nucleo.cargar_config()
adb = Adb(os.environ.get("MURO_ADB", config.get("ruta_adb", str(nucleo.RUTA_ADB_LOCAL))))
perfiles = {p.nombre: p for p in nucleo.cargar_perfiles()}
secuencias = nucleo.cargar_secuencias()
ejecutor = EjecutorSecuencia(adb)

# serial -> {"nombre", "correo", "avd", "puerto", "encendido", "creando"}
telefonos: dict[str, dict] = {}
candado = threading.Lock()
cache_pantalla: dict[str, tuple[float, bytes]] = {}


def registrar(texto: str) -> None:
    print(texto, flush=True)


ejecutor.registrar = registrar


def guardar_estado() -> None:
    config["telefonos"] = [
        {"serial": s, "nombre": t["nombre"], "correo": t["correo"],
         "avd": t["avd"], "puerto": t["puerto"], "proxy": t.get("proxy", ""),
         "pais": t.get("pais", "")}
        for s, t in telefonos.items()
    ]
    nucleo.guardar_config(config)


_ram_telefono_mb: int | None = None


def ram_telefono_mb() -> int:
    """Memoria por teléfono según la RAM de esta PC (se calcula una vez)."""
    global _ram_telefono_mb
    if _ram_telefono_mb is None:
        try:
            _ram_telefono_mb = nucleo.revisar_pc()["ram_por_telefono_mb"]
        except Exception:
            _ram_telefono_mb = 1280
    return _ram_telefono_mb


def encender_telefono(avd: str, puerto: int, nombre: str = "",
                      correo: str = "", proxy: str = "", pais: str = "") -> str:
    serial = f"emulator-{puerto}"
    nucleo.ajustar_ram_avd(avd, ram_telefono_mb())
    with candado:
        telefonos[serial] = {
            "nombre": nombre or avd, "correo": correo, "avd": avd,
            "puerto": puerto, "proxy": proxy, "pais": pais,
            "encendido": False, "creando": True, "inicio": time.time(),
        }
    def trabajo():
        try:
            nucleo.lanzar_emulador(avd, puerto, proxy)
        except Exception as e:
            registrar(f"No se pudo encender {avd}: {e}")
            with candado:
                if serial in telefonos:
                    telefonos[serial]["creando"] = False
            return
        def progreso(estado):
            with candado:
                if serial in telefonos:
                    telefonos[serial]["progreso"] = estado
        ok = nucleo.esperar_arranque(adb, serial, progreso=progreso)
        if ok:
            nucleo.aplicar_proxy(adb, serial, proxy)
            nucleo.aplicar_pais(adb, serial, pais)
        with candado:
            if serial in telefonos:
                telefonos[serial]["encendido"] = ok
                telefonos[serial]["creando"] = False
                telefonos[serial]["error"] = (
                    "" if ok else nucleo.ultimo_error_emulador(avd))
        registrar(f"{avd} ({serial}): {'encendido' if ok else 'no arrancó'}")
        guardar_estado()
    threading.Thread(target=trabajo, daemon=True).start()
    return serial


def arrancar_guardados() -> None:
    """Enciende los teléfonos uno por uno: el siguiente arranca cuando el
    anterior ya encendió. Encenderlos todos a la vez satura la PC y la
    primera vez (creando el disco de cada teléfono) puede tardar minutos."""
    guardados = config.get("telefonos", [])
    cola: list[tuple[str, int, str, str, str, str]] = []
    if guardados:
        for t in guardados:
            if t.get("avd") in nucleo.avds_existentes():
                cola.append((t["avd"], int(t.get("puerto", PUERTO_BASE_EMULADOR)),
                             t.get("nombre", ""), t.get("correo", ""),
                             t.get("proxy", ""), t.get("pais", "")))
    else:
        for i, avd in enumerate(nucleo.avds_existentes()[:3]):
            cola.append((avd, PUERTO_BASE_EMULADOR + 2 * i,
                         f"Teléfono {i + 1}", "", "", ""))

    def trabajo():
        # Con poca memoria libre, solo enciende el primero: los demás
        # esperan su turno con su botón, en vez de ahogar la PC entre todos.
        solo_primero = False
        try:
            libre = nucleo.revisar_pc().get("ram_libre_gb")
            solo_primero = libre is not None and libre < 3
        except Exception:
            solo_primero = False
        for indice, (avd, puerto, nombre, correo, proxy, pais) in enumerate(cola):
            if solo_primero and indice > 0:
                registrar_apagado(avd, puerto, nombre, correo, proxy, pais)
                continue
            serial = encender_telefono(avd, puerto, nombre, correo, proxy, pais)
            limite = time.time() + 900
            while time.time() < limite:
                with candado:
                    estado = telefonos.get(serial, {})
                if estado.get("encendido") or not estado.get("creando", True):
                    break
                time.sleep(3)
    threading.Thread(target=trabajo, daemon=True).start()


def registrar_apagado(avd: str, puerto: int, nombre: str = "",
                      correo: str = "", proxy: str = "", pais: str = "") -> str:
    """Deja el teléfono en el Muro sin encenderlo (espera su turno)."""
    serial = f"emulator-{puerto}"
    with candado:
        telefonos[serial] = {
            "nombre": nombre or avd, "correo": correo, "avd": avd,
            "puerto": puerto, "proxy": proxy, "pais": pais,
            "encendido": False, "creando": False, "en_espera": True,
            "inicio": time.time(),
        }
    return serial


def siguiente_puerto() -> int:
    usados = {t["puerto"] for t in telefonos.values()}
    puerto = PUERTO_BASE_EMULADOR
    while puerto in usados:
        puerto += 2
    return puerto


def agregar_telefono() -> dict:
    existentes = nucleo.avds_existentes()
    numero = 1
    while f"Telefono{numero}" in existentes:
        numero += 1
    avd = f"Telefono{numero}"
    nucleo.crear_avd(avd)
    serial = encender_telefono(avd, siguiente_puerto(),
                               nombre=f"Teléfono {numero}")
    guardar_estado()
    return {"serial": serial, "avd": avd}


def destinos(datos: dict) -> list[str]:
    pedidos = datos.get("seriales") or []
    if pedidos == "todos" or datos.get("todos"):
        return [s for s, t in telefonos.items() if t["encendido"]]
    return [s for s in pedidos if s in telefonos]


class Manejador(BaseHTTPRequestHandler):
    def log_message(self, *args):  # silencio en consola
        pass

    # -------------------------------------------------------------- helpers
    def _json(self, datos: dict, codigo: int = 200) -> None:
        cuerpo = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def _leer_json(self) -> dict:
        largo = int(self.headers.get("Content-Length") or 0)
        if not largo:
            return {}
        try:
            return json.loads(self.rfile.read(largo).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    # ------------------------------------------------------------------ GET
    def do_GET(self):
        ruta = urlparse(self.path)
        if ruta.path == "/":
            html = (BASE / "muro.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return
        if ruta.path == "/api/estado":
            self._json({
                "telefonos": [
                    {"serial": s, **t} for s, t in telefonos.items()
                ],
                "secuencias": list(secuencias.keys()),
                "paises": list(nucleo.PAISES.keys()),
                "motor": nucleo.motor_instalado(),
            })
            return
        if ruta.path == "/api/pantalla":
            serial = parse_qs(ruta.query).get("serial", [""])[0]
            ahora = time.time()
            cache = cache_pantalla.get(serial)
            if cache and ahora - cache[0] < 0.5:
                datos = cache[1]
            else:
                datos = adb.captura_bytes(serial) or b""
                if datos:
                    cache_pantalla[serial] = (ahora, datos)
            if not datos:
                self.send_response(204)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(datos)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(datos)
            return
        self.send_response(404)
        self.end_headers()

    # ----------------------------------------------------------------- POST
    def do_POST(self):
        ruta = urlparse(self.path).path
        if ruta == "/api/instalar":
            self._instalar_apk()
            return
        datos = self._leer_json()
        seriales = destinos(datos)

        if ruta == "/api/agregar":
            self._json(agregar_telefono())
        elif ruta == "/api/tocar":
            x, y = int(datos.get("x", 0)), int(datos.get("y", 0))
            for s in seriales:
                threading.Thread(target=adb.tocar, args=(s, x, y),
                                 daemon=True).start()
            self._json({"ok": True, "telefonos": len(seriales)})
        elif ruta == "/api/deslizar":
            args = [int(datos.get(k, 0)) for k in ("x1", "y1", "x2", "y2")]
            for s in seriales:
                threading.Thread(target=adb.deslizar, args=(s, *args),
                                 daemon=True).start()
            self._json({"ok": True, "telefonos": len(seriales)})
        elif ruta == "/api/tecla":
            for s in seriales:
                threading.Thread(target=adb.tecla,
                                 args=(s, str(datos.get("codigo", "4"))),
                                 daemon=True).start()
            self._json({"ok": True})
        elif ruta == "/api/texto":
            for s in seriales:
                threading.Thread(target=adb.escribir,
                                 args=(s, str(datos.get("texto", ""))),
                                 daemon=True).start()
            self._json({"ok": True, "telefonos": len(seriales)})
        elif ruta == "/api/tocar-texto":
            texto = str(datos.get("texto", ""))
            def trabajo():
                for s in seriales:
                    adb.tocar_texto(s, texto)
            threading.Thread(target=trabajo, daemon=True).start()
            self._json({"ok": True, "telefonos": len(seriales)})
        elif ruta == "/api/abrir":
            paquete = str(datos.get("paquete", ""))
            for s in seriales:
                threading.Thread(target=adb.abrir_app, args=(s, paquete),
                                 daemon=True).start()
            self._json({"ok": True, "telefonos": len(seriales)})
        elif ruta == "/api/cerrar":
            paquete = str(datos.get("paquete", ""))
            for s in seriales:
                threading.Thread(target=adb.cerrar_app, args=(s, paquete),
                                 daemon=True).start()
            self._json({"ok": True})
        elif ruta == "/api/captura":
            resultados = {}
            for s in seriales:
                ruta_cap = adb.captura(s)
                resultados[s] = str(ruta_cap) if ruta_cap else ""
            self._json({"ok": True, "capturas": resultados})
        elif ruta == "/api/guardar":
            serial = str(datos.get("serial", ""))
            reiniciar = False
            with candado:
                if serial in telefonos:
                    t = telefonos[serial]
                    t["nombre"] = str(datos.get("nombre", ""))
                    t["correo"] = str(datos.get("correo", ""))
                    proxy_nuevo = str(datos.get("proxy", "")).strip()
                    if proxy_nuevo != t.get("proxy", ""):
                        t["proxy"] = proxy_nuevo
                        reiniciar = True
                    t["pais"] = str(datos.get("pais", ""))
            guardar_estado()
            if reiniciar:
                # El proxy se aplica al encender: se reinicia ese teléfono
                t = telefonos.get(serial, {})
                def reinicio():
                    nucleo.apagar_emulador(adb, serial)
                    time.sleep(3)
                    encender_telefono(t.get("avd", ""), int(t.get("puerto", 5554)),
                                      t.get("nombre", ""), t.get("correo", ""),
                                      t.get("proxy", ""), t.get("pais", ""))
                threading.Thread(target=reinicio, daemon=True).start()
            else:
                # El país (GPS, hora, idioma) se aplica sin reiniciar
                threading.Thread(
                    target=nucleo.aplicar_pais,
                    args=(adb, serial, str(datos.get("pais", ""))),
                    daemon=True).start()
            self._json({"ok": True, "reiniciando": reiniciar})
        elif ruta == "/api/quitar":
            serial = str(datos.get("serial", ""))
            nucleo.apagar_emulador(adb, serial)
            with candado:
                telefonos.pop(serial, None)
            guardar_estado()
            self._json({"ok": True})
        elif ruta == "/api/secuencia":
            pasos = secuencias.get(str(datos.get("nombre", "")), [])
            def trabajo():
                for s in seriales:
                    t = telefonos.get(s, {})
                    perfil = perfiles.get(t.get("nombre", "")) or Perfil(
                        nombre=t.get("nombre", s), usuario=t.get("correo", ""),
                        clave=str(datos.get("clave", "")))
                    ejecutor.ejecutar(s, pasos, perfil)
            threading.Thread(target=trabajo, daemon=True).start()
            self._json({"ok": True, "telefonos": len(seriales)})
        elif ruta == "/api/detener-secuencia":
            ejecutor.detener = True
            self._json({"ok": True})
        elif ruta == "/api/apagar-todo":
            self._json({"ok": True})
            def apagado():
                for s in list(telefonos.keys()):
                    nucleo.apagar_emulador(adb, s)
                time.sleep(1)
                os._exit(0)
            threading.Thread(target=apagado, daemon=True).start()
        elif ruta == "/api/reencender":
            serial = datos.get("serial", "")
            with candado:
                t = dict(telefonos.get(serial, {}))
            if t:
                nucleo.apagar_emulador(adb, serial)
                encender_telefono(t["avd"], int(t["puerto"]), t.get("nombre", ""),
                                  t.get("correo", ""), t.get("proxy", ""),
                                  t.get("pais", ""))
                self._json({"ok": True})
            else:
                self._json({"ok": False})
        elif ruta == "/api/activar-aceleracion":
            self._json(nucleo.activar_aceleracion())
        elif ruta == "/api/revisar-pc":
            self._json({"ok": True, **nucleo.revisar_pc()})
        elif ruta == "/api/actualizar":
            import actualizador
            hay, remota = actualizador.hay_actualizacion()
            if not hay:
                self._json({"ok": True, "actualizado": False,
                            "version": actualizador.version_local()})
                return
            self._json({"ok": True, "actualizado": True, "version": remota})
            def reinicio():
                time.sleep(1)
                if actualizador.revisar_y_actualizar():
                    os.execv(os.sys.executable,
                             [os.sys.executable, str(BASE / "arranque.py")])
            threading.Thread(target=reinicio, daemon=True).start()
        else:
            self._json({"ok": False, "error": "ruta no encontrada"}, 404)

    def _instalar_apk(self):
        largo = int(self.headers.get("Content-Length") or 0)
        nombre = self.headers.get("X-Nombre-Archivo", "app.apk")
        destino = BASE / "descargas" / Path(nombre).name
        destino.parent.mkdir(exist_ok=True)
        destino.write_bytes(self.rfile.read(largo))
        resultados = {}
        for s, t in list(telefonos.items()):
            if t["encendido"]:
                ok, salida = adb.instalar_apk(s, str(destino))
                resultados[s] = "Instalado" if ok else salida[-120:]
        self._json({"ok": True, "resultados": resultados})


def abrir_ventana_app(url: str) -> bool:
    """Abre la Granja en su propia ventana de aplicación (sin barra de
    direcciones ni pestañas), como un programa normal de Windows."""
    if os.name != "nt":
        return False
    import subprocess
    candidatos = [
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft" / "Edge"
        / "Application" / "msedge.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Microsoft" / "Edge"
        / "Application" / "msedge.exe",
        Path(os.environ.get("ProgramFiles", "")) / "Google" / "Chrome"
        / "Application" / "chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", "")) / "Google" / "Chrome"
        / "Application" / "chrome.exe",
    ]
    for navegador in candidatos:
        if navegador.exists():
            subprocess.Popen(
                [str(navegador), f"--app={url}", "--window-size=1450,920"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    return False


def crear_acceso_directo() -> bool:
    """Deja el ícono «Granja de Teléfonos» en el Escritorio (una sola vez)."""
    if os.name != "nt":
        return False
    import subprocess
    escritorio = Path(os.environ.get("USERPROFILE", "")) / "Desktop"
    acceso = escritorio / "Granja de Teléfonos.lnk"
    if acceso.exists() or not escritorio.exists():
        return False
    lanzador = BASE.parent / "Granja de Telefonos.bat"
    guion = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut("
        f"'{acceso}'); $s.TargetPath='{lanzador}'; "
        f"$s.WorkingDirectory='{BASE.parent}'; "
        "$s.IconLocation='imageres.dll,89'; $s.Save()")
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-Command", guion], timeout=30,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return acceso.exists()
    except Exception:
        return False


def main() -> None:
    if not nucleo.motor_instalado():
        registrar("El motor Android aún no está instalado. "
                  "Corre primero la instalación (arranque.py lo hace solo).")
    crear_acceso_directo()
    arrancar_guardados()
    servidor = ThreadingHTTPServer(("127.0.0.1", PUERTO_WEB), Manejador)
    url = f"http://127.0.0.1:{PUERTO_WEB}"
    registrar(f"Granja abierta en {url}")
    def abrir():
        if not abrir_ventana_app(url):
            webbrowser.open(url)
    threading.Timer(1.2, abrir).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
