# Arranque OTA para ESP32-S3 con MicroPython (placa Freenove de Javi).
# Se pega UNA sola vez en la placa como boot.py, poniendo tu Wi-Fi abajo.
# Despues, en cada arranque, descarga desde GitHub el ota.py y el main.py
# nuevos solo si han cambiado, verificando su huella SHA-256 antes de
# sustituir nada. Tu clave Wi-Fi se queda solo en la placa, no va a GitHub.
import network
import time
import gc

SSID = "PON_AQUI_TU_WIFI"
CLAVE = "PON_AQUI_TU_CLAVE"
BASE = "https://raw.githubusercontent.com/BugLnside/coco-esp32/main/"
API = "https://api.github.com/repos/BugLnside/coco-esp32/contents/"


def _credenciales():
    try:
        import json
        with open("wifi.json") as f:
            datos = json.load(f)
        return datos["ssid"], datos["clave"]
    except Exception:
        return SSID, CLAVE


def _guardar_credenciales(ssid, clave):
    # wifi.json vive solo en la placa: asi las actualizaciones OTA de
    # boot.py nunca pierden tu Wi-Fi.
    try:
        import json
        with open("wifi.json", "w") as f:
            json.dump({"ssid": ssid, "clave": clave}, f)
    except Exception:
        pass


def _esperar_wifi(wlan, intentos=40):
    interrupciones = 0
    for _ in range(intentos):
        if wlan.isconnected():
            return True
        try:
            time.sleep(0.5)
        except KeyboardInterrupt:
            interrupciones += 1
            if interrupciones > 2:
                raise
            print("OTA: interrupcion ignorada, sigo conectando el Wi-Fi")
    return wlan.isconnected()


def conectar_wifi():
    ssid, clave = _credenciales()
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if wlan.isconnected():
        print("OTA: Wi-Fi conectado, IP", wlan.ifconfig()[0])
        _guardar_credenciales(ssid, clave)
        return True
    for _intento in range(2):
        try:
            wlan.connect(ssid, clave)
        except OSError as e:
            # Tras un reinicio suave la radio puede seguir "conectando":
            # no es un fallo, solo hay que esperar a que termine.
            print("OTA: el Wi-Fi ya estaba conectando (%s), espero" % e)
        if _esperar_wifi(wlan):
            print("OTA: Wi-Fi conectado, IP", wlan.ifconfig()[0])
            _guardar_credenciales(ssid, clave)
            return True
        try:
            wlan.disconnect()
        except Exception:
            pass
        time.sleep(1)
    print("OTA: sin Wi-Fi, uso el codigo guardado")
    return False


def descargar(url):
    import urequests
    r = urequests.get(url)
    try:
        if r.status_code != 200:
            raise OSError("HTTP %s" % r.status_code)
        return r.content
    finally:
        r.close()


def descargar_archivo(nombre):
    # api.github.com sirve el archivo recien publicado, sin la cache de
    # 5 minutos de raw.githubusercontent.com; si falla, se usa raw.
    import random
    import urequests
    try:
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
    except Exception:
        return descargar(BASE + nombre + "?x=" + str(random.getrandbits(30)))


def sha256_hex(datos):
    import hashlib
    import binascii
    return binascii.hexlify(hashlib.sha256(datos).digest()).decode()


def guardar_seguro(nombre, datos, sha_esperado):
    import os
    if sha256_hex(datos) != sha_esperado:
        raise ValueError("huella no coincide en " + nombre)
    compile(datos.decode(), nombre, "exec")
    temporal = nombre + ".new"
    with open(temporal, "wb") as f:
        f.write(datos)
    with open(temporal, "rb") as f:
        if sha256_hex(f.read()) != sha_esperado:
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


def asegurar_ota(manifest):
    import random
    info = manifest["files"]["ota.py"]
    try:
        with open("ota.py", "rb") as f:
            if sha256_hex(f.read()) == info["sha256"]:
                return
    except OSError:
        pass
    datos = descargar_archivo("ota.py")
    guardar_seguro("ota.py", datos, info["sha256"])


def recuperar_main():
    import os
    try:
        os.stat("main.py")
        return
    except OSError:
        pass
    try:
        with open("main.py.bak", "rb") as f:
            datos = f.read()
        with open("main.py", "wb") as f:
            f.write(datos)
        print("OTA: main.py recuperado desde la copia de seguridad")
    except OSError:
        pass


try:
    if conectar_wifi():
        import json
        import random
        manifest = json.loads(descargar_archivo("manifest.json").decode())
        asegurar_ota(manifest)
        import ota
        ota.actualizar(manifest)
except KeyboardInterrupt:
    print("OTA: arranque interrumpido, sigo con el codigo guardado")
except Exception as e:
    print("OTA: sin actualizacion (%s), sigo con el codigo guardado" % e)
finally:
    recuperar_main()
    gc.collect()
