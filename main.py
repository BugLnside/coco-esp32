# Proyecto: servidor MCP en la placa con las tools "haz_foto" y "enciende_led".
# Placa: Freenove ESP32-S3 CAM (FNK0085B), sensor OV3660.
# Necesita el firmware MicroPython con modulo camera (cnadler86
# micropython-camera-API, variante FREENOVE_ESP32S3_CAM).
#
# La placa ofrece tools MCP (JSON-RPC 2.0: initialize, tools/list,
# tools/call) por dos vias:
#  - Buzon GitHub privado: Muse escribe solicitud.json en el repo
#    privado, la placa lo revisa cada 5 s, ejecuta la tool y sube
#    respuesta.json (y foto.bmp si es haz_foto). El token de GitHub
#    vive solo en la placa (mcp.json), se pega en /config.
#  - Red local: POST /mcp con el JSON-RPC, para agentes del portatil.
# Tambien sirve la foto en http://<IP>/ como antes.
from machine import Pin
import time
import gc
import json
import binascii
import hashlib

PIN_LED = 2
led = Pin(PIN_LED, Pin.OUT)
led.value(0)

# LED RGB WS2812 integrado (1 pixel, GRB) en GPIO 48; el LED simple de
# GPIO 2 sigue usandose para los parpadeos de aviso.
PIN_LED_RGB = 48
_led_rgb_np = None
LED_ESTADO = {"color": "apagado", "rgb": [0, 0, 0], "brillo": 120}
_arcoiris_activo = False
_arcoiris_gen = 0
_arcoiris_hue = 0

cam = None
ota = None
DIAG = []

MCP_REPO_DEFECTO = "BugLnside/coco-mcp"
MCP_INTERVALO_BUZON = 5
_mcp_config = None
_mcp_ultima_revision = 0


def registrar(mensaje):
    print(mensaje)
    DIAG.append(str(mensaje))
    if len(DIAG) > 40:
        DIAG.pop(0)


def _intentos_previos():
    try:
        with open("intentos.json") as f:
            return json.load(f)["n"]
    except Exception:
        return 0


def _guardar_intentos(n):
    try:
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


COLORES_LED = {
    "rojo": (255, 0, 0), "red": (255, 0, 0),
    "verde": (0, 255, 0), "green": (0, 255, 0),
    "azul": (0, 0, 255), "blue": (0, 0, 255),
    "amarillo": (255, 255, 0), "yellow": (255, 255, 0),
    "cian": (0, 255, 255), "cyan": (0, 255, 255), "celeste": (0, 255, 255),
    "magenta": (255, 0, 255), "fucsia": (255, 0, 255),
    "blanco": (255, 255, 255), "white": (255, 255, 255),
    "naranja": (255, 128, 0), "orange": (255, 128, 0),
    "morado": (128, 0, 255), "violeta": (128, 0, 255), "purple": (128, 0, 255),
    "rosa": (255, 64, 128), "pink": (255, 64, 128),
    "apagado": (0, 0, 0), "off": (0, 0, 0), "negro": (0, 0, 0), "black": (0, 0, 0),
}


def _normalizar_texto(texto):
    texto = str(texto).strip().lower()
    for con, sin in (("á", "a"), ("é", "e"), ("í", "i"), ("ó", "o"), ("ú", "u"), ("ñ", "n")):
        texto = texto.replace(con, sin)
    return texto


def _parsear_color(argumentos):
    argumentos = argumentos or {}
    rgb = argumentos.get("rgb")
    if rgb is not None:
        if not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
            raise ValueError("rgb debe ser una lista de 3 numeros [r, g, b]")
        valores = tuple(max(0, min(255, int(v))) for v in rgb)
        return "personalizado", valores
    color = argumentos.get("color")
    if color is None:
        raise ValueError("falta el color: dime un nombre (rojo, verde, azul, amarillo, cian, magenta, blanco, naranja, morado, rosa, apagado), un #RRGGBB o rgb [r, g, b]")
    texto = _normalizar_texto(color)
    if texto in COLORES_LED:
        return texto, COLORES_LED[texto]
    hexcolor = texto[1:] if texto.startswith("#") else texto
    if len(hexcolor) == 6:
        try:
            return "#" + hexcolor, (int(hexcolor[0:2], 16), int(hexcolor[2:4], 16), int(hexcolor[4:6], 16))
        except ValueError:
            pass
    raise ValueError("color no reconocido: %s. Colores: rojo, verde, azul, amarillo, cian, magenta, blanco, naranja, morado, rosa, apagado; o #RRGGBB; o rgb [r, g, b]" % color)


def _aplicar_led_rgb(r, g, b):
    global _led_rgb_np
    if _led_rgb_np is None:
        from neopixel import NeoPixel
        _led_rgb_np = NeoPixel(Pin(PIN_LED_RGB), 1)
    _led_rgb_np[0] = (r, g, b)
    _led_rgb_np.write()


def _guardar_led_estado():
    try:
        with open("led.json", "w") as f:
            json.dump(LED_ESTADO, f)
    except Exception:
        pass


def _hsv_a_rgb(h, s=255, v=255):
    # h 0-359, s/v 0-255 -> (r, g, b) 0-255, solo enteros.
    h = h % 360
    c = v * s // 255
    x = c * (60 - abs(h % 120 - 60)) // 60
    m = v - c
    if h < 60:
        r, g, b = c, x, 0
    elif h < 120:
        r, g, b = x, c, 0
    elif h < 180:
        r, g, b = 0, c, x
    elif h < 240:
        r, g, b = 0, x, c
    elif h < 300:
        r, g, b = x, 0, c
    else:
        r, g, b = c, 0, x
    return (r + m, g + m, b + m)


def _detener_arcoiris():
    global _arcoiris_activo, _arcoiris_gen
    estaba_activo = _arcoiris_activo
    _arcoiris_activo = False
    _arcoiris_gen += 1
    if estaba_activo:
        # Da tiempo a que el hilo salga antes de escribir un color fijo.
        time.sleep_ms(60)


def _hilo_arcoiris(generacion):
    global _arcoiris_hue
    while _arcoiris_activo and generacion == _arcoiris_gen:
        _arcoiris_hue = (_arcoiris_hue + 3) % 360
        r, g, b = _hsv_a_rgb(_arcoiris_hue)
        brillo = LED_ESTADO.get("brillo", 120)
        if not _arcoiris_activo or generacion != _arcoiris_gen:
            break
        try:
            _aplicar_led_rgb(r * brillo // 255, g * brillo // 255, b * brillo // 255)
        except Exception as e:
            registrar("Arcoiris detenido por error: %s" % e)
            break
        LED_ESTADO["rgb"] = [r, g, b]
        time.sleep_ms(40)


def _iniciar_arcoiris(brillo):
    global _arcoiris_activo, _arcoiris_gen
    _detener_arcoiris()
    LED_ESTADO.update({"color": "arcoiris", "brillo": brillo})
    _guardar_led_estado()
    _arcoiris_activo = True
    _arcoiris_gen += 1
    generacion = _arcoiris_gen
    try:
        import _thread
        _thread.start_new_thread(_hilo_arcoiris, (generacion,))
    except Exception:
        # Sin hilos: secuencia bloqueante de unos 12 segundos.
        for _ in range(300):
            if not _arcoiris_activo or generacion != _arcoiris_gen:
                break
            _hilo_arcoiris_paso()
        _detener_arcoiris()
    registrar("LED RGB: secuencia arcoiris en marcha (brillo %d)" % brillo)


def _hilo_arcoiris_paso():
    global _arcoiris_hue
    _arcoiris_hue = (_arcoiris_hue + 3) % 360
    r, g, b = _hsv_a_rgb(_arcoiris_hue)
    brillo = LED_ESTADO.get("brillo", 120)
    _aplicar_led_rgb(r * brillo // 255, g * brillo // 255, b * brillo // 255)
    LED_ESTADO["rgb"] = [r, g, b]
    time.sleep_ms(40)


def _restaurar_led():
    try:
        with open("led.json") as f:
            datos = json.load(f)
        brillo = int(datos.get("brillo", 120))
        if datos.get("color") == "arcoiris":
            _iniciar_arcoiris(brillo)
            registrar("LED RGB restaurado: arcoiris")
            return
        rgb = datos.get("rgb") or [0, 0, 0]
        r, g, b = (max(0, min(255, int(v))) * brillo // 255 for v in rgb)
        _aplicar_led_rgb(r, g, b)
        LED_ESTADO.update({"color": datos.get("color", "apagado"),
                           "rgb": [int(v) for v in rgb], "brillo": brillo})
        registrar("LED RGB restaurado: %s" % LED_ESTADO["color"])
    except Exception:
        pass


def iniciar_ota():
    global ota
    try:
        import ota as modulo_ota
        ota = modulo_ota
        ota.iniciar_vigilancia(120)
    except Exception as e:
        ota = None
        print("OTA no disponible:", e)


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
        # reconfigure no acepta jpeg_quality (la calidad se fija en el constructor).
        cam.reconfigure(pixel_format=PixelFormat.JPEG, frame_size=FrameSize.VGA,
                        fb_count=2, grab_mode=GrabMode.LATEST)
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


def _rgb565_a_bmp(datos, ancho, alto):
    # BMP de 24 bits. El OV3660 entrega la imagen girada verticalmente,
    # y el BMP con altura positiva guarda las filas desde abajo, asi que
    # guardar las filas en orden deja la foto derecha.
    fila = ancho * 3
    relleno = (4 - fila % 4) % 4
    tam_datos = (fila + relleno) * alto
    cabecera = bytearray(54)
    cabecera[0:2] = b"BM"
    cabecera[2:6] = (54 + tam_datos).to_bytes(4, "little")
    cabecera[10:14] = (54).to_bytes(4, "little")
    cabecera[14:18] = (40).to_bytes(4, "little")
    cabecera[18:22] = ancho.to_bytes(4, "little")
    cabecera[22:26] = alto.to_bytes(4, "little")
    cabecera[26:28] = (1).to_bytes(2, "little")
    cabecera[28:30] = (24).to_bytes(2, "little")
    cabecera[34:38] = tam_datos.to_bytes(4, "little")
    salida = bytearray(54 + tam_datos)
    salida[0:54] = cabecera
    pos = 54
    for y in range(alto):
        base = y * ancho * 2
        for x in range(ancho):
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


def _ajustar_resolucion(ancho, alto):
    global ANCHO, ALTO
    if (ancho, alto) == (ANCHO, ALTO):
        return
    from camera import PixelFormat, FrameSize, GrabMode
    tamano = FrameSize.VGA if ancho == 640 else FrameSize.QVGA
    if MODO == "jpeg":
        cam.reconfigure(pixel_format=PixelFormat.JPEG, frame_size=tamano,
                        fb_count=2, grab_mode=GrabMode.LATEST)
    else:
        cam.reconfigure(pixel_format=PixelFormat.RGB565, frame_size=tamano,
                        fb_count=2, grab_mode=GrabMode.LATEST)
    ANCHO, ALTO = ancho, alto
    time.sleep_ms(200)


def capturar(resolucion="vga"):
    if cam is None:
        raise ValueError("la camara no esta iniciada")
    ancho, alto = (320, 240) if resolucion == "qvga" else (640, 480)
    _ajustar_resolucion(ancho, alto)
    # Los primeros frames salen con la exposicion sin ajustar (sobre todo
    # tras cambiar de resolucion): se descartan unos cuantos.
    for _ in range(10):
        bytes(cam.capture())
        cam.free_buffer()
        time.sleep_ms(80)
    img = bytes(cam.capture())
    cam.free_buffer()
    if MODO == "jpeg":
        if not img.startswith(b"\xff\xd8"):
            raise ValueError("la camara no devolvio un JPEG")
        return img
    if len(img) < ancho * alto * 2:
        raise ValueError("la camara no devolvio la imagen completa")
    return _rgb565_a_bmp(img, ancho, alto)


def nombre_foto():
    return "foto.jpg" if MODO == "jpeg" else "foto.bmp"


def capturar_y_guardar(resolucion="vga"):
    img = capturar(resolucion)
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


# ---------- MCP: tools de la placa ----------

TOOLS_MCP = [
    {
        "name": "haz_foto",
        "description": "Captura una foto con la camara de la placa ESP32-S3 y la devuelve. "
                       "Por el buzon GitHub la foto queda en foto.bmp (o foto.jpg) del repo privado.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "resolucion": {
                    "type": "string",
                    "enum": ["qvga", "vga"],
                    "description": "qvga = 320x240 (rapida), vga = 640x480 (detalle). Por defecto qvga.",
                }
            },
        },
    },
    {
        "name": "enciende_led",
        "description": "Enciende el LED RGB integrado (WS2812 en GPIO 48) en el color indicado, "
                       "inicia la secuencia arcoiris con color 'arcoiris', o lo apaga con color 'apagado'. "
                       "Acepta nombre de color en espanol o ingles, un hexadecimal #RRGGBB, o rgb [r, g, b]. "
                       "Un color fijo o 'apagado' detiene la secuencia arcoiris.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "color": {
                    "type": "string",
                    "description": "rojo, verde, azul, amarillo, cian, magenta, blanco, naranja, "
                                   "morado, rosa, arcoiris (secuencia de colores) o apagado; tambien #RRGGBB.",
                },
                "rgb": {
                    "type": "array",
                    "items": {"type": "integer", "minimum": 0, "maximum": 255},
                    "description": "Alternativa a color: [r, g, b] con valores 0-255.",
                },
                "brillo": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 255,
                    "description": "Brillo 0-255. Por defecto 120.",
                },
            },
        },
    },
    {
        "name": "estado",
        "description": "Devuelve el estado de la placa: version OTA, IP, sensor de camara, modo, LED RGB y memoria libre.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _sha256_hex(datos):
    return binascii.hexlify(hashlib.sha256(datos).digest()).decode()


def _tool_estado():
    version = 0
    try:
        with open("version.json") as f:
            version = int(json.load(f)["version"])
    except Exception:
        pass
    datos = {
        "version_ota": version,
        "ip": ip_local(),
        "camara": "lista" if cam is not None else "sin iniciar",
        "modo": MODO,
        "resolucion_actual": "%dx%d" % (ANCHO, ALTO),
        "led_rgb": dict(LED_ESTADO),
        "diagnostico": DIAG[-6:],
    }
    try:
        datos["memoria_libre"] = gc.mem_free()
    except AttributeError:
        pass
    return {"content": [{"type": "text", "text": json.dumps(datos)}], "isError": False}


def _tool_haz_foto(argumentos, via):
    resolucion = (argumentos or {}).get("resolucion", "qvga")
    if resolucion not in ("qvga", "vga"):
        resolucion = "qvga"
    try:
        img = capturar_y_guardar(resolucion)
    except Exception as e:
        return {"content": [{"type": "text", "text": "No pude capturar la foto: %s" % e}], "isError": True}
    ancho, alto = (320, 240) if resolucion == "qvga" else (640, 480)
    meta = {
        "foto": nombre_foto(),
        "bytes": len(img),
        "sha256": _sha256_hex(img),
        "ancho": ancho,
        "alto": alto,
        "formato": "jpeg" if MODO == "jpeg" else "bmp",
    }
    contenido = [{"type": "text", "text": "Foto capturada (%dx%d, %d bytes)." % (ancho, alto, len(img))}]
    if via == "lan":
        contenido.append({
            "type": "image",
            "data": binascii.b2a_base64(img).decode().strip(),
            "mimeType": "image/jpeg" if MODO == "jpeg" else "image/bmp",
        })
    else:
        contenido.append({"type": "text", "text": json.dumps(meta)})
    return {"content": contenido, "isError": False, "_foto_bytes": img, "_meta": meta}


def _tool_enciende_led(argumentos):
    try:
        brillo = int((argumentos or {}).get("brillo", 120))
    except Exception:
        brillo = 120
    brillo = max(0, min(255, brillo))
    color_crudo = (argumentos or {}).get("color")
    if color_crudo is not None and _normalizar_texto(color_crudo) in ("arcoiris", "rainbow"):
        try:
            _iniciar_arcoiris(brillo)
        except Exception as e:
            return {"content": [{"type": "text", "text": "No pude iniciar la secuencia arcoiris: %s" % e}], "isError": True}
        return {"content": [{"type": "text",
                             "text": "Secuencia arcoiris en marcha (brillo %d). Dime un color fijo o 'apagado' para pararla." % brillo},
                            {"type": "text", "text": json.dumps(dict(LED_ESTADO))}],
                "isError": False}
    try:
        nombre, (r, g, b) = _parsear_color(argumentos)
    except Exception as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    _detener_arcoiris()
    aplicado = (r * brillo // 255, g * brillo // 255, b * brillo // 255)
    try:
        _aplicar_led_rgb(*aplicado)
    except Exception as e:
        # Sin RGB disponible: el LED simple de GPIO 2 hace de aviso.
        led.value(0 if aplicado == (0, 0, 0) else 1)
        return {"content": [{"type": "text",
                             "text": "No pude encender el LED RGB de GPIO 48: %s. Deje el LED simple de GPIO 2 %s."
                                     % (e, "apagado" if aplicado == (0, 0, 0) else "encendido")}],
                "isError": True}
    LED_ESTADO.update({"color": nombre, "rgb": [r, g, b], "brillo": brillo})
    _guardar_led_estado()
    registrar("LED RGB: %s rgb%s brillo %d" % (nombre, aplicado, brillo))
    if aplicado == (0, 0, 0):
        texto = "LED RGB apagado."
    else:
        texto = "LED RGB encendido en %s (rgb %d, %d, %d; brillo %d)." % (nombre, aplicado[0], aplicado[1], aplicado[2], brillo)
    return {"content": [{"type": "text", "text": texto},
                        {"type": "text", "text": json.dumps(dict(LED_ESTADO))}],
            "isError": False}


def mcp_atender(peticion, via="buzon"):
    # JSON-RPC 2.0 minimo de MCP. Devuelve dict de respuesta o None
    # para notificaciones (sin id).
    if not isinstance(peticion, dict):
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "peticion invalida"}}
    id_peticion = peticion.get("id")
    metodo = peticion.get("method", "")
    if id_peticion is None:
        return None
    if metodo == "initialize":
        resultado = {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "coco-esp32s3", "version": "1.0"},
        }
    elif metodo == "ping":
        resultado = {}
    elif metodo == "tools/list":
        resultado = {"tools": TOOLS_MCP}
    elif metodo == "tools/call":
        params = peticion.get("params") or {}
        nombre = params.get("name", "")
        if nombre == "haz_foto":
            resultado = _tool_haz_foto(params.get("arguments"), via)
        elif nombre == "enciende_led":
            resultado = _tool_enciende_led(params.get("arguments"))
        elif nombre == "estado":
            resultado = _tool_estado()
        else:
            return {"jsonrpc": "2.0", "id": id_peticion,
                    "error": {"code": -32602, "message": "tool desconocida: %s" % nombre}}
    else:
        return {"jsonrpc": "2.0", "id": id_peticion,
                "error": {"code": -32601, "message": "metodo no soportado: %s" % metodo}}
    return {"jsonrpc": "2.0", "id": id_peticion, "result": resultado}


# ---------- Buzon GitHub privado ----------

def cargar_mcp_config():
    global _mcp_config
    try:
        with open("mcp.json") as f:
            datos = json.load(f)
        if datos.get("token"):
            _mcp_config = {"token": datos["token"], "repo": datos.get("repo") or MCP_REPO_DEFECTO}
            return _mcp_config
    except Exception:
        pass
    _mcp_config = None
    return None


def _gh_cabeceras(raw=False):
    return {
        "Authorization": "Bearer " + _mcp_config["token"],
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "User-Agent": "coco-esp32s3-mcp",
    }


def _gh_url(ruta):
    return "https://api.github.com/repos/%s/contents/%s" % (_mcp_config["repo"], ruta)


def _peticion_http(metodo, url, cabeceras, datos=None):
    # urequests con timeout si la version lo soporta; sin timeout una
    # subida grande puede quedarse colgada y bloquear el buzon.
    import urequests
    try:
        return urequests.request(metodo, url, headers=cabeceras, data=datos, timeout=30)
    except (TypeError, AttributeError):
        if metodo == "PUT":
            return urequests.put(url, headers=cabeceras, data=datos)
        return urequests.get(url, headers=cabeceras)


def _gh_leer(ruta, avisar_404=False):
    # Devuelve (bytes, sha) o (None, None) si no existe.
    r = _peticion_http("GET", _gh_url(ruta), _gh_cabeceras())
    try:
        if r.status_code == 404:
            if avisar_404:
                print("MCP buzon: GitHub 404 al leer %s (el token no ve el repo o el archivo no existe)" % ruta)
            return None, None
        if r.status_code != 200:
            raise OSError("GitHub HTTP %s al leer %s" % (r.status_code, ruta))
        datos = json.loads(r.content.decode())
        contenido = binascii.a2b_base64(datos["content"].replace("\n", ""))
        return contenido, datos["sha"]
    finally:
        r.close()


def _gh_escribir(ruta, datos_bytes, mensaje):
    _viejo, sha = _gh_leer(ruta)
    cuerpo = {"message": mensaje, "content": binascii.b2a_base64(datos_bytes).decode().strip()}
    if sha:
        cuerpo["sha"] = sha
    r = _peticion_http("PUT", _gh_url(ruta), _gh_cabeceras(), json.dumps(cuerpo))
    try:
        if r.status_code not in (200, 201):
            raise OSError("GitHub HTTP %s al escribir %s" % (r.status_code, ruta))
    finally:
        r.close()


def _ultimo_id():
    try:
        with open("mcp_estado.json") as f:
            return json.load(f)["ultimo_id"]
    except Exception:
        return None


def _guardar_ultimo_id(valor):
    try:
        with open("mcp_estado.json", "w") as f:
            json.dump({"ultimo_id": valor}, f)
    except Exception:
        pass


def buzon_revisar():
    if _mcp_config is None:
        return
    contenido, _sha = _gh_leer("solicitud.json", avisar_404=True)
    if contenido is None:
        return
    peticion = json.loads(contenido.decode())
    id_peticion = peticion.get("id")
    if id_peticion is None or id_peticion == _ultimo_id():
        return
    print("MCP buzon: solicitud", id_peticion, peticion.get("method"))
    respuesta = mcp_atender(peticion, via="buzon")
    if respuesta is None:
        _guardar_ultimo_id(id_peticion)
        return
    resultado = respuesta.get("result") or {}
    foto = resultado.pop("_foto_bytes", None)
    meta = resultado.pop("_meta", None)
    if foto is not None:
        try:
            _gh_escribir(meta["foto"], foto, "MCP haz_foto %s" % id_peticion)
        except Exception as e:
            # La subida fallo (p. ej. BMP VGA demasiado grande): se intenta
            # una foto qvga y, si tambien falla, la respuesta lo cuenta en
            # vez de dejar a Muse esperando sin respuesta.
            print("MCP buzon: fallo subiendo la foto:", e)
            foto = None
            try:
                img = capturar("qvga")
                meta = {"foto": nombre_foto(), "bytes": len(img),
                        "sha256": _sha256_hex(img), "ancho": ANCHO, "alto": ALTO,
                        "formato": "jpg" if MODO == "jpeg" else "bmp"}
                _gh_escribir(meta["foto"], img, "MCP haz_foto %s" % id_peticion)
                resultado["content"] = [
                    {"type": "text",
                     "text": "Foto capturada en qvga (%dx%d, %d bytes); la subida en vga fallo (%s)."
                             % (ANCHO, ALTO, len(img), e)},
                    {"type": "text", "text": json.dumps(meta)},
                ]
                resultado["isError"] = False
                foto = img
            except Exception as e2:
                resultado["content"] = [
                    {"type": "text",
                     "text": "La foto se capturo pero no se pudo subir al buzon: %s / %s" % (e, e2)}]
                resultado["isError"] = True
    _gh_escribir("respuesta.json", json.dumps(respuesta).encode(), "MCP respuesta %s" % id_peticion)
    _guardar_ultimo_id(id_peticion)
    print("MCP buzon: respuesta enviada para", id_peticion)
    gc.collect()


# ---------- Servidor HTTP ----------

def _enviar(conn, tipo, datos, codigo="200 OK"):
    cabecera = (
        "HTTP/1.1 %s\r\n"
        "Content-Type: %s\r\n"
        "Content-Length: %d\r\n"
        "Connection: close\r\n\r\n" % (codigo, tipo, len(datos))
    )
    conn.send(cabecera.encode())
    conn.send(datos)


def _leer_peticion(conn):
    datos = b""
    while b"\r\n\r\n" not in datos and len(datos) < 8192:
        trozo = conn.recv(1024)
        if not trozo:
            break
        datos += trozo
    cabecera, _, resto = datos.partition(b"\r\n\r\n")
    lineas = cabecera.decode().split("\r\n")
    metodo, ruta = "GET", "/"
    partes = lineas[0].split(" ")
    if len(partes) >= 2:
        metodo, ruta = partes[0], partes[1]
    longitud = 0
    for linea in lineas[1:]:
        if linea.lower().startswith("content-length:"):
            try:
                longitud = int(linea.split(":", 1)[1].strip())
            except Exception:
                longitud = 0
    cuerpo = resto
    while len(cuerpo) < longitud:
        trozo = conn.recv(min(4096, longitud - len(cuerpo)))
        if not trozo:
            break
        cuerpo += trozo
    return metodo, ruta, cuerpo


def _desescapar(texto):
    salida = ""
    i = 0
    while i < len(texto):
        c = texto[i]
        if c == "+":
            salida += " "
            i += 1
        elif c == "%" and i + 2 < len(texto):
            try:
                salida += chr(int(texto[i + 1:i + 3], 16))
                i += 3
            except Exception:
                salida += c
                i += 1
        else:
            salida += c
            i += 1
    return salida


def _pagina_config(mensaje=""):
    configurado = "Token guardado en la placa." if _mcp_config else "Aun no hay token guardado."
    cuerpo = (
        "<h1>Configuracion MCP</h1>"
        "<p>%s</p>"
        "<p>%s</p>"
        "<form method='post' action='/config'>"
        "<p>Token de GitHub (fine-grained, solo el repo privado, Contents lectura/escritura):<br>"
        "<input type='password' name='token' size='40' autocomplete='off'></p>"
        "<p>Repositorio buzon:<br>"
        "<input type='text' name='repo' size='40' value='%s'></p>"
        "<p><input type='submit' value='Guardar en la placa'></p>"
        "</form>"
        "<p>El token se guarda solo en esta placa (mcp.json) y no sale de tu red salvo hacia GitHub.</p>"
        % (configurado, mensaje, (_mcp_config or {}).get("repo", MCP_REPO_DEFECTO))
    )
    html = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<title>Configuracion MCP</title></head><body>"
        + cuerpo +
        "</body></html>"
    )
    return html.encode()


def atender(conn):
    metodo, ruta, cuerpo = _leer_peticion(conn)
    if metodo == "POST" and ruta == "/mcp":
        try:
            peticion = json.loads(cuerpo.decode())
            respuesta = mcp_atender(peticion, via="lan")
        except Exception as e:
            respuesta = {"jsonrpc": "2.0", "id": None,
                         "error": {"code": -32700, "message": "JSON invalido: %s" % e}}
        if respuesta is None:
            _enviar(conn, "application/json", b"{}", "202 Accepted")
        else:
            resultado = respuesta.get("result") or {}
            resultado.pop("_foto_bytes", None)
            resultado.pop("_meta", None)
            _enviar(conn, "application/json", json.dumps(respuesta).encode())
        return
    if ruta == "/config":
        if metodo == "POST":
            campos = {}
            for par in cuerpo.decode().split("&"):
                if "=" in par:
                    clave, valor = par.split("=", 1)
                    campos[clave] = _desescapar(valor)
            token = (campos.get("token") or "").strip()
            repo = (campos.get("repo") or MCP_REPO_DEFECTO).strip()
            if token:
                with open("mcp.json", "w") as f:
                    json.dump({"token": token, "repo": repo}, f)
                cargar_mcp_config()
                print("MCP: token guardado para el repo", repo)
                _enviar(conn, "text/html; charset=utf-8", _pagina_config("Guardado. El buzon ya esta activo."))
            else:
                _enviar(conn, "text/html; charset=utf-8", _pagina_config("Falta el token: pega el token y guarda."))
        else:
            _enviar(conn, "text/html; charset=utf-8", _pagina_config())
        return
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
            cuerpo_html = (
                "<h1>La camara no capturo todavia</h1>"
                "<p>Diagnostico del arranque:</p><pre>%s</pre>"
                "<p>Copia estas lineas en el chat o dime la de Sensores SCCB.</p>"
                % "\n".join(DIAG)
            )
        else:
            cuerpo_html = (
                "<h1>Foto de la placa</h1>"
                "<img src='/%s' style='max-width:100%%'>"
                "<p><a href='/nueva'>Capturar otra foto</a></p>"
                "<p>Servidor MCP activo: pide a Muse que haga una foto (tool haz_foto) o que encienda el LED RGB en un color (tool enciende_led).</p>"
                "<p><a href='/config'>Configuracion MCP (token del buzon)</a></p>"
                % nombre_foto()
            )
        html = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Foto de la placa</title></head><body>"
            + cuerpo_html +
            "</body></html>"
        )
        _enviar(conn, "text/html; charset=utf-8", html.encode())


def servir():
    global _mcp_ultima_revision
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
    if _mcp_config:
        print("MCP buzon activo en el repo", _mcp_config["repo"])
    else:
        print("MCP buzon sin token: abre http://%s/config y pega el token" % ip_local())
    while True:
        if ota is not None and ota.hay_actualizacion():
            servidor.close()
            ota.aplicar_y_reiniciar()
        ahora = time.time()
        if _mcp_config is not None and ahora - _mcp_ultima_revision >= MCP_INTERVALO_BUZON:
            _mcp_ultima_revision = ahora
            try:
                buzon_revisar()
            except Exception as e:
                print("MCP buzon: error revisando (%s)" % e)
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
    cargar_mcp_config()
    _restaurar_led()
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
