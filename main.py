# Proyecto: capturar una foto con la camara y servirla por Wi-Fi.
# Placa: Freenove ESP32-S3 CAM (FNK0085), camara OV2640.
# Necesita el firmware MicroPython con modulo camera (cnadler86
# micropython-camera-API, variante FREENOVE_ESP32S3_CAM). Con el
# MicroPython oficial no hay camara: el programa lo detecta, avisa por
# consola y sigue esperando actualizaciones OTA.
# Al arrancar captura una foto, la guarda como foto.jpg y la sirve en
# http://<IP de la placa>/ ; en /nueva captura otra. El LED parpadea una
# vez en cada captura.
from machine import Pin
import time
import gc

PIN_LED = 2
led = Pin(PIN_LED, Pin.OUT)
led.value(0)

cam = None
ota = None


def parpadear(veces, ms=150):
    for _ in range(veces):
        led.value(1)
        time.sleep_ms(ms)
        led.value(0)
        time.sleep_ms(ms)


def iniciar_ota():
    global ota
    try:
        import ota as modulo_ota
        ota = modulo_ota
        ota.iniciar_vigilancia(120)
    except Exception as e:
        ota = None
        print("OTA no disponible:", e)


def _probar_camara(nombre, kwargs):
    global cam
    from camera import Camera
    print("Probando camara:", nombre)
    intento = Camera(**kwargs)
    try:
        img = bytes(intento.capture())
        intento.free_buffer()
        if not img.startswith(b"\xff\xd8"):
            raise ValueError("no devolvio un JPEG")
    except Exception:
        try:
            intento.deinit()
        except Exception:
            pass
        raise
    cam = intento
    print("Camara lista con:", nombre)
    return cam


def _subir_a_vga():
    # La captura inicial se prueba en QVGA (mas facil para el sensor) y
    # despues se intenta subir a VGA; si no va, nos quedamos en QVGA.
    from camera import PixelFormat, FrameSize, GrabMode
    try:
        cam.reconfigure(
            pixel_format=PixelFormat.JPEG,
            frame_size=FrameSize.VGA,
            grab_mode=GrabMode.LATEST,
            fb_count=2,
        )
        img = bytes(cam.capture())
        cam.free_buffer()
        if not img.startswith(b"\xff\xd8"):
            raise ValueError("no devolvio un JPEG en VGA")
        print("Camara en VGA (640x480)")
    except Exception as e:
        print("No pude subir a VGA (%s), me quedo en QVGA" % e)
        try:
            cam.reconfigure(
                pixel_format=PixelFormat.JPEG,
                frame_size=FrameSize.QVGA,
                grab_mode=GrabMode.LATEST,
                fb_count=2,
            )
        except Exception:
            pass


def iniciar_camara():
    from camera import PixelFormat, FrameSize, GrabMode
    base = {
        "pixel_format": PixelFormat.JPEG,
        "frame_size": FrameSize.QVGA,
        "jpeg_quality": 85,
        "fb_count": 2,
        "grab_mode": GrabMode.LATEST,
    }
    pines = {
        "data_pins": [11, 9, 8, 10, 12, 18, 17, 16],
        "vsync_pin": 6,
        "href_pin": 7,
        "sda_pin": 4,
        "scl_pin": 5,
        "pclk_pin": 13,
        "xclk_pin": 15,
        "powerdown_pin": -1,
        "reset_pin": -1,
    }
    con_20 = dict(pines)
    con_20["xclk_freq"] = 20000000
    con_20.update(base)
    con_10 = dict(pines)
    con_10["xclk_freq"] = 10000000
    con_10.update(base)
    intentos = [
        ("configuracion de la placa Freenove", dict(base)),
        ("pines FNK0085 a 20 MHz", con_20),
        ("pines FNK0085 a 10 MHz", con_10),
    ]
    ultimo_error = None
    for nombre, kwargs in intentos:
        try:
            _probar_camara(nombre, kwargs)
            _subir_a_vga()
            return cam
        except Exception as e:
            ultimo_error = e
            print("No funciono", nombre, ":", e)
            gc.collect()
            time.sleep_ms(300)
    raise ultimo_error


def capturar():
    # Los primeros frames salen con la exposicion sin ajustar: se descartan.
    for _ in range(3):
        bytes(cam.capture())
        cam.free_buffer()
        time.sleep_ms(100)
    img = bytes(cam.capture())
    cam.free_buffer()
    if not img.startswith(b"\xff\xd8"):
        raise ValueError("la camara no devolvio un JPEG")
    return img


def capturar_y_guardar():
    img = capturar()
    with open("foto.jpg", "wb") as f:
        f.write(img)
    parpadear(1)
    print("Foto capturada:", len(img), "bytes")
    gc.collect()
    return img


def ip_local():
    import network
    wlan = network.WLAN(network.STA_IF)
    return wlan.ifconfig()[0] if wlan.isconnected() else "sin Wi-Fi"


def _enviar(conn, tipo, datos):
    cabecera = (
        "HTTP/1.1 200 OK\r\n"
        "Content-Type: %s\r\n"
        "Content-Length: %d\r\n"
        "Connection: close\r\n\r\n" % (tipo, len(datos))
    )
    conn.send(cabecera.encode())
    conn.send(datos)


def atender(conn):
    peticion = conn.recv(1024).decode()
    linea = peticion.split("\r\n")[0]
    ruta = linea.split(" ")[1] if len(linea.split(" ")) > 1 else "/"
    if ruta == "/foto.jpg":
        try:
            with open("foto.jpg", "rb") as f:
                img = f.read()
        except OSError:
            img = capturar_y_guardar()
        _enviar(conn, "image/jpeg", img)
    elif ruta == "/nueva":
        capturar_y_guardar()
        conn.send(b"HTTP/1.1 302 Found\r\nLocation: /\r\nConnection: close\r\n\r\n")
    else:
        html = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Foto de la placa</title></head><body>"
            "<h1>Foto de la placa</h1>"
            "<img src='/foto.jpg' style='max-width:100%'>"
            "<p><a href='/nueva'>Capturar otra foto</a></p>"
            "<p>Guarda la foto y mandamela en el chat para que te diga lo que veo.</p>"
            "</body></html>"
        )
        _enviar(conn, "text/html; charset=utf-8", html.encode())


def esperar_ota():
    while True:
        if ota is not None and ota.hay_actualizacion():
            ota.aplicar_y_reiniciar()
        time.sleep_ms(200)


def servir():
    import socket
    servidor = socket.socket()
    servidor.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    servidor.bind(("0.0.0.0", 80))
    servidor.listen(1)
    servidor.settimeout(0.5)
    print("Foto lista en http://%s/" % ip_local())
    while True:
        if ota is not None and ota.hay_actualizacion():
            servidor.close()
            ota.aplicar_y_reiniciar()
        try:
            conn, _addr = servidor.accept()
        except OSError:
            continue
        try:
            atender(conn)
        except Exception as e:
            print("Error atendiendo la peticion:", e)
        finally:
            conn.close()


def main():
    iniciar_ota()
    try:
        iniciar_camara()
    except ImportError:
        print("Falta el firmware con camara: graba el firmware de camara y reinicia.")
        parpadear(3, 300)
        esperar_ota()
        return
    except Exception as e:
        print("No pude iniciar la camara:", e)
        parpadear(3, 300)
        esperar_ota()
        return
    try:
        capturar_y_guardar()
    except Exception as e:
        print("No pude capturar la primera foto:", e)
    servir()


if __name__ == "__main__":
    main()
