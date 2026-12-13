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


def conectar_wifi():
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if wlan.isconnected():
        return True
    wlan.connect(SSID, CLAVE)
    for _ in range(30):
        if wlan.isconnected():
            print("OTA: Wi-Fi conectado, IP", wlan.ifconfig()[0])
            return True
        time.sleep(0.5)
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
    datos = descargar(BASE + "ota.py?x=" + str(random.getrandbits(30)))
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
        manifest = json.loads(
            descargar(BASE + "manifest.json?x=" + str(random.getrandbits(30))).decode()
        )
        asegurar_ota(manifest)
        import ota
        ota.actualizar(manifest)
except Exception as e:
    print("OTA: sin actualizacion (%s), sigo con el codigo guardado" % e)
finally:
    recuperar_main()
    gc.collect()
