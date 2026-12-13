# Proyecto nuevo: parpadear el LED integrado el numero de veces pedido.
# Placa: Freenove ESP32-S3 CAM (FNK0085). Su LED integrado es el GPIO 2,
# activo en alto (LED_BUILT_IN en los ejemplos de Freenove).
# Al arrancar parpadea NUMERO veces y despues queda en espera, revisando
# actualizaciones OTA cada 120 s para recibir el siguiente numero.
from machine import Pin
import time

NUMERO = 5
PIN_LED = 2
ENCENDIDO_MS = 300
APAGADO_MS = 300

led = Pin(PIN_LED, Pin.OUT)
led.value(0)

try:
    import ota
    ota.iniciar_vigilancia(120)
except Exception as e:
    ota = None
    print("OTA no disponible:", e)

print("Parpadeo el LED integrado", NUMERO, "veces")
for i in range(1, NUMERO + 1):
    led.value(1)
    print("Parpadeo", i, "de", NUMERO)
    time.sleep_ms(ENCENDIDO_MS)
    led.value(0)
    time.sleep_ms(APAGADO_MS)

print("Listo: el LED ha parpadeado", NUMERO, "veces. Espero actualizaciones OTA.")

while True:
    if ota is not None and ota.hay_actualizacion():
        ota.aplicar_y_reiniciar()
    time.sleep_ms(200)
