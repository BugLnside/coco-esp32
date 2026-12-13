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
DIAG = []


def registrar(mensaje):
    print(mensaje)
    DIAG.append(str(mensaje))
    if len(DIAG) > 40:
        DIAG.pop(0)


def _intentos_previos():
    try:
        import json
        with open("intentos.json") as f:
            return json.load(f)["n"]
    except Exception:
        return 0


def _guardar_intentos(n):
    try:
        import json
        with open("intentos.json", "w") as f:
            json.dump({"n": n}, f)
    except Exception:
        pass


def escanear_sensor():
    # Arranca el reloj del sensor y busca quien responde en el bus SCCB
    # (GPIO 4/5). OV2640 responde en 0x30; OV3660/OV5640 en 0x3c.
    registrar("Escaneando el bus del sensor (SCCB en GPIO 4 y 5)...")
    try:
        from machine import I2C, Pin, PWM
        pwm = PWM(Pin(15), freq=10000000, duty_u16=32768)
        time.sleep_ms(150)
        i2c = I2C(0, sda=Pin(4), scl=Pin(5), freq=100000)
        encontrados = i2c.scan()
        registrar("Sensores SCCB: %s" % [hex(x) for x in encontrados])
        if 0x3C in encontrados:
            # OV3660 y OV5640 comparten direccion 0x3C; su ID esta en los
            # registros 0x300A/0x300B: OV5640 = 0x56 0x40, OV3660 = 0x36 0x60.
            try:
                i2c.writeto(0x3C, bytes([0x30, 0x0A]))
                id1 = i2c.readfrom(0x3C, 1)[0]
                i2c.writeto(0x3C, bytes([0x30, 0x0B]))
                id2 = i2c.readfrom(0x3C, 1)[0]
                nombre = {(0x56, 0x40): "OV5640", (0x36, 0x60): "OV3660"}.get((id1, id2), "desconocido")
                registrar("ID del sensor: %s %s (%s)" % (hex(id1), hex(id2), nombre))
            except Exception as e:
                registrar("No pude leer el ID del sensor: %s" % e)
        try:
            i2c.deinit()
        except Exception:
            pass
        pwm.deinit()
        time.sleep_ms(100)
        return encontrados
    except Exception as e:
        registrar("No pude escanear el bus del sensor: %s" % e)
        return []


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
    registrar("Probando camara: %s" % nombre)
    intento = Camera(**kwargs)
    try:
        img = b""
        for _reintento in range(5):
            try:
                img = bytes(intento.capture())
                intento.free_buffer()
                if img.startswith(b"\xff\xd8"):
                    break
            except Exception:
                pass
            time.sleep_ms(300)
        if not img.startswith(b"\xff\xd8"):
            raise ValueError("no devolvio un JPEG")
    except Exception:
        try:
            intento.deinit()
        except Exception:
            pass
        raise
    cam = intento
    registrar("Camara lista con: %s" % nombre)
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


def _con_pines(pines, xclk, **extra):
    kwargs = dict(pines)
    kwargs["xclk_freq"] = xclk
    kwargs.update(extra)
    return kwargs


MODO = "jpeg"
ANCHO = 640
ALTO = 480


def _captura_valida(formato):
    for _reintento in range(5):
        try:
            img = bytes(cam.capture())
            cam.free_buffer()
            if formato == "jpeg" and img.startswith(b"\xff\xd8"):
                return img
            if formato == "rgb565" and len(img) >= ANCHO * ALTO * 2:
                return img
        except Exception:
            pass
        time.sleep_ms(300)
    return None


def iniciar_camara():
    global cam, MODO, ANCHO, ALTO
    from camera import Camera, PixelFormat, FrameSize, GrabMode
    try:
        registrar("Memoria libre: %d bytes" % gc.mem_free())
    except AttributeError:
        pass
    escanear_sensor()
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
    # El OV3660 de esta placa no completa la captura inicial en JPEG,
    # pero si entrega imagen en bruto RGB565. Se arranca en bruto, se
    # intenta pasar a JPEG ya en marcha y, si no va, la foto se sirve
    # en BMP convertido desde el bruto.
    registrar("Probando camara: imagen en bruto RGB565 a 10 MHz")
    ANCHO, ALTO = 320, 240
    cam = Camera(**_con_pines(pines, 10000000,
        pixel_format=PixelFormat.RGB565, frame_size=FrameSize.QVGA,
        fb_count=2, grab_mode=GrabMode.LATEST))
    if _captura_valida("rgb565") is None:
        raise ValueError("el sensor no entrega imagen en bruto")
    registrar("El sensor entrega imagen en bruto")
    try:
        registrar("Intentando pasar a JPEG en VGA")
        cam.reconfigure(pixel_format=PixelFormat.JPEG, frame_size=FrameSize.VGA,
                        jpeg_quality=85, fb_count=2, grab_mode=GrabMode.LATEST)
        ANCHO, ALTO = 640, 480
        if _captura_valida("jpeg") is not None:
            MODO = "jpeg"
            registrar("Camara lista en JPEG")
            _guardar_intentos(0)
            return cam
        raise ValueError("JPEG no captura")
    except Exception as e:
        registrar("JPEG no va (%s); la foto se servira en BMP" % e)
    cam.reconfigure(pixel_format=PixelFormat.RGB565, frame_size=FrameSize.VGA,
                    fb_count=2, grab_mode=GrabMode.LATEST)
    ANCHO, ALTO = 640, 480
    if _captura_valida("rgb565") is None:
        cam.reconfigure(pixel_format=PixelFormat.RGB565, frame_size=FrameSize.QVGA,
                        fb_count=2, grab_mode=GrabMode.LATEST)
        ANCHO, ALTO = 320, 240
        if _captura_valida("rgb565") is None:
            raise ValueError("el sensor dejo de entregar imagen")
    MODO = "rgb565"
    registrar("Camara lista en bruto %dx%d; foto en BMP" % (ANCHO, ALTO))
    _guardar_intentos(0)
    return cam


def _rgb565_a_bmp(datos):
    # BMP de 24 bits. El OV3660 entrega la imagen girada verticalmente,
    # y el BMP con altura positiva guarda las filas desde abajo, asi que
    # guardar las filas en orden deja la foto derecha.
    fila = ANCHO * 3
    relleno = (4 - fila % 4) % 4
    tam_datos = (fila + relleno) * ALTO
    cabecera = bytearray(54)
    cabecera[0:2] = b"BM"
    cabecera[2:6] = (54 + tam_datos).to_bytes(4, "little")
    cabecera[10:14] = (54).to_bytes(4, "little")
    cabecera[14:18] = (40).to_bytes(4, "little")
    cabecera[18:22] = ANCHO.to_bytes(4, "little")
    cabecera[22:26] = ALTO.to_bytes(4, "little")
    cabecera[26:28] = (1).to_bytes(2, "little")
    cabecera[28:30] = (24).to_bytes(2, "little")
    cabecera[34:38] = tam_datos.to_bytes(4, "little")
    salida = bytearray(54 + tam_datos)
    salida[0:54] = cabecera
    pos = 54
    for y in range(ALTO):
        base = y * ANCHO * 2
        for x in range(ANCHO):
            i = base + x * 2
            px = (datos[i] << 8) | datos[i + 1]
            r = (px >> 11) & 0x1F
            g = (px >> 5) & 0x3F
            b = px & 0x1F
            salida[pos] = (b << 3) | (b >> 2)
            salida[pos + 1] = (g << 2) | (g >> 4)
            salida[pos + 2] = (r << 3) | (r >> 2)
            pos += 3
        pos += relleno
    return bytes(salida)


def capturar():
    # Los primeros frames salen con la exposicion sin ajustar: se descartan.
    for _ in range(3):
        bytes(cam.capture())
        cam.free_buffer()
        time.sleep_ms(100)
    img = bytes(cam.capture())
    cam.free_buffer()
    if MODO == "jpeg":
        if not img.startswith(b"\xff\xd8"):
            raise ValueError("la camara no devolvio un JPEG")
        return img
    if len(img) < ANCHO * ALTO * 2:
        raise ValueError("la camara no devolvio la imagen completa")
    return _rgb565_a_bmp(img)


def nombre_foto():
    return "foto.jpg" if MODO == "jpeg" else "foto.bmp"


def capturar_y_guardar():
    img = capturar()
    with open(nombre_foto(), "wb") as f:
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
    if ruta in ("/foto.jpg", "/foto.bmp"):
        try:
            with open(nombre_foto(), "rb") as f:
                img = f.read()
        except OSError:
            img = capturar_y_guardar()
        _enviar(conn, "image/jpeg" if MODO == "jpeg" else "image/bmp", img)
    elif ruta == "/nueva":
        capturar_y_guardar()
        conn.send(b"HTTP/1.1 302 Found\r\nLocation: /\r\nConnection: close\r\n\r\n")
    else:
        if cam is None:
            cuerpo = (
                "<h1>La camara no capturo todavia</h1>"
                "<p>Diagnostico del arranque:</p><pre>%s</pre>"
                "<p>Copia estas lineas en el chat o dime la de Sensores SCCB.</p>"
                % "\n".join(DIAG)
            )
        else:
            cuerpo = (
                "<h1>Foto de la placa</h1>"
                "<img src='/%s' style='max-width:100%%'>"
                "<p><a href='/nueva'>Capturar otra foto</a></p>"
                "<p>Guarda la foto y mandamela en el chat para que te diga lo que veo.</p>"
                % nombre_foto()
            )
        html = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Foto de la placa</title></head><body>"
            + cuerpo +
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
    if cam is None:
        print("Diagnostico en http://%s/" % ip_local())
    else:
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
        registrar("Falta el firmware con camara: graba el firmware de camara y reinicia.")
        parpadear(3, 300)
        servir()
        return
    except Exception as e:
        registrar("No pude iniciar la camara: %s" % e)
        parpadear(3, 300)
        previos = _intentos_previos()
        if previos < 2:
            _guardar_intentos(previos + 1)
            registrar("Reinicio para reintentar con la camara limpia (%d de 2)" % (previos + 1))
            time.sleep(1)
            import machine
            machine.reset()
        servir()
        return
    try:
        capturar_y_guardar()
    except Exception as e:
        registrar("No pude capturar la primera foto: %s" % e)
    servir()


if __name__ == "__main__":
    main()
