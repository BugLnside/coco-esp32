# Freno del robot en MicroPython (ESP32-S3)
# Lee el HC-SR04 y emite telemetria JSON por el puerto serie (USB).
# Placa: Freenove ESP32-S3 CAM (FNK0085). La camara usa los GPIO 4-18;
# pines libres seguros: 1, 2, 14, 21, 41, 42, 47.
# IMPORTANTE: el Echo del HC-SR04 saca 5 V y el ESP32-S3 no los tolera.
# Pon un divisor resistivo en Echo (p. ej. 1k en serie y 2k a GND)
# o usa un HC-SR04P alimentado a 3.3 V.
from machine import Pin, time_pulse_us
import time, json

PIN_TRIG = 14
PIN_ECHO = 21
DISTANCIA_FRENO_CM = 10.0

trig = Pin(PIN_TRIG, Pin.OUT)
echo = Pin(PIN_ECHO, Pin.IN)

# Vigilancia OTA en segundo plano: revisa GitHub cada 120 s sin parar el
# freno. Si hay version nueva, el bucle emite stop y aplica la actualizacion.
try:
    import ota
    ota.iniciar_vigilancia(120)
except Exception as e:
    ota = None
    print("OTA no disponible:", e)

def medir_cm():
    trig.value(0)
    time.sleep_us(2)
    trig.value(1)
    time.sleep_us(10)
    trig.value(0)
    duracion = time_pulse_us(echo, 1, 30000)
    if duracion < 0:
        return -1
    return duracion * 0.0343 / 2

while True:
    if ota is not None and ota.hay_actualizacion():
        # Antes de actualizar, el robot queda parado.
        print(json.dumps({
            "distancia_cm": -1,
            "lectura_valida": False,
            "command": "stop",
            "speed": 0,
        }))
        ota.aplicar_y_reiniciar()
    d = medir_cm()
    # Seguridad: sin lectura valida (d < 0, sin eco) tambien se para.
    # Nunca avanzar a ciegas.
    parar = d < 0 or d < DISTANCIA_FRENO_CM
    print(json.dumps({
        "distancia_cm": round(d, 1),
        "lectura_valida": d >= 0,
        "command": "stop" if parar else "forward",
        "speed": 0 if parar else 160,
    }))
    time.sleep_ms(200)
