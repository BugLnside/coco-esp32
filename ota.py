# Cliente OTA para ESP32-S3 con MicroPython.
# Descarga main.py (y este mismo ota.py) desde GitHub solo cuando el
# manifest.json anuncia una version nueva. Cada archivo se verifica con
# SHA-256 y se compila antes de sustituir el anterior, que queda guardado
# como copia .bak. Si algo falla, se sigue con el codigo que ya funcionaba.
import time
import gc
import os
import json
import hashlib
import binascii
import random

BASE = "https://raw.githubusercontent.com/BugLnside/coco-esp32/main/"
API = "https://api.github.com/repos/BugLnside/coco-esp32/contents/"

_pendiente = None
_vigilando = False
_intervalo = 120


def _sha256_hex(datos):
    return binascii.hexlify(hashlib.sha256(datos).digest()).decode()


def _sha256_archivo(nombre):
    try:
        with open(nombre, "rb") as f:
            return _sha256_hex(f.read())
    except OSError:
        return None


def _descargar(url):
    import urequests
    r = urequests.get(url)
    try:
        if r.status_code != 200:
            raise OSError("HTTP %s" % r.status_code)
        return r.content
    finally:
        r.close()


def _descargar_api(nombre):
    # api.github.com sirve el archivo recien publicado, sin la cache de
    # 5 minutos de raw.githubusercontent.com.
    import urequests
    r = urequests.get(API + nombre, headers={
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "coco-esp32-ota",
    })
    try:
        if r.status_code != 200:
            raise OSError("HTTP %s" % r.status_code)
        return r.content
    finally:
        r.close()


def _descargar_archivo(nombre):
    try:
        return _descargar_api(nombre)
    except Exception:
        return _descargar(BASE + nombre + "?x=" + str(random.getrandbits(30)))


def _credenciales_guardadas():
    try:
        with open("wifi.json") as f:
            datos = json.load(f)
        return datos["ssid"], datos["clave"]
    except Exception:
        pass
    # Rescate: si aun no hay wifi.json, lee las credenciales del boot.py
    # actual antes de que una actualizacion lo sustituya.
    try:
        ssid = None
        clave = None
        with open("boot.py") as f:
            for linea in f:
                linea = linea.strip()
                if linea.startswith("SSID"):
                    ssid = linea.split('"')[1]
                elif linea.startswith("CLAVE"):
                    clave = linea.split('"')[1]
        if ssid and clave and "PON_AQUI" not in ssid:
            with open("wifi.json", "w") as f:
                json.dump({"ssid": ssid, "clave": clave}, f)
            return ssid, clave
    except Exception:
        pass
    return None, None


def _asegurar_wifi():
    try:
        import network
        wlan = network.WLAN(network.STA_IF)
        wlan.active(True)
        if wlan.isconnected():
            return True
        ssid, clave = _credenciales_guardadas()
        if not ssid:
            return False
        for _intento in range(2):
            try:
                wlan.connect(ssid, clave)
            except OSError:
                pass
            for _ in range(30):
                if wlan.isconnected():
                    return True
                time.sleep(0.5)
            try:
                wlan.disconnect()
            except Exception:
                pass
            time.sleep(1)
        return wlan.isconnected()
    except Exception as e:
        print("OTA: no pude reconectar el Wi-Fi (%s)" % e)
        return False


def descargar_manifest():
    _asegurar_wifi()
    return json.loads(_descargar_archivo("manifest.json").decode())


def version_local():
    try:
        with open("version.json") as f:
            return int(json.load(f)["version"])
    except Exception:
        return 0


def _guardar_version(version):
    with open("version.json", "w") as f:
        json.dump({"version": version}, f)


def _guardar_seguro(nombre, datos, sha_esperado):
    if _sha256_hex(datos) != sha_esperado:
        raise ValueError("huella no coincide en " + nombre)
    compile(datos.decode(), nombre, "exec")
    temporal = nombre + ".new"
    with open(temporal, "wb") as f:
        f.write(datos)
    if _sha256_archivo(temporal) != sha_esperado:
        raise ValueError("copia danada en " + nombre)
    try:
        with open(nombre, "rb") as f:
            anterior = f.read()
        with open(nombre + ".bak", "wb") as f:
            f.write(anterior)
    except OSError:
        pass
    try:
        os.rename(temporal, nombre)
    except OSError:
        os.remove(nombre)
        os.rename(temporal, nombre)


def actualizar(manifest=None):
    try:
        fresco = descargar_manifest()
        if manifest is None or fresco["version"] >= manifest["version"]:
            manifest = fresco
    except Exception:
        if manifest is None:
            raise
    cambios = []
    for nombre, info in manifest["files"].items():
        if _sha256_archivo(nombre) != info["sha256"]:
            datos = _descargar_archivo(nombre)
            _guardar_seguro(nombre, datos, info["sha256"])
            cambios.append(nombre)
    _guardar_version(manifest["version"])
    print("OTA: version", manifest["version"], "- cambios:", cambios or "ninguno")
    gc.collect()
    return cambios


def hay_actualizacion():
    return _pendiente is not None


def aplicar_y_reiniciar():
    global _pendiente
    try:
        actualizar(_pendiente)
    except Exception as e:
        print("OTA: actualizacion rechazada (%s), sigo con el codigo anterior" % e)
        _pendiente = None
        iniciar_vigilancia(_intervalo)
        return False
    print("OTA: actualizacion aplicada, reinicio la placa")
    import machine
    machine.reset()
    return True


def _vigilar(intervalo):
    global _pendiente, _vigilando
    while True:
        time.sleep(intervalo)
        try:
            manifest = descargar_manifest()
            if manifest["version"] > version_local():
                _pendiente = manifest
                _vigilando = False
                print("OTA: hay una version nueva,", manifest["version"])
                return
        except Exception as e:
            print("OTA: no pude revisar actualizaciones (%s)" % e)


def iniciar_vigilancia(intervalo=120):
    global _vigilando, _intervalo
    _intervalo = intervalo
    if _vigilando:
        return
    try:
        import _thread
        _thread.start_new_thread(_vigilar, (intervalo,))
        _vigilando = True
        print("OTA: revisare actualizaciones cada", intervalo, "segundos")
    except Exception as e:
        print("OTA: sin vigilancia en segundo plano (%s)" % e)
