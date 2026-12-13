# OTA automática para tu ESP32-S3 (MicroPython)

Desde ahora, cuando Muse cree código para tu placa ESP32-S3 con MicroPython
(la Freenove), lo publica en tu GitHub `BugLnside/coco-esp32` y la placa se
lo descarga sola por Wi-Fi. Tú no pegas código nunca más: solo hay una
instalación inicial, una sola vez.

## Instalación inicial (una sola vez)

1. Conecta la Freenove con MicroPython al móvil por USB OTG y abre tu app
   de MicroPython, como cuando instalaste MicroPython.
2. Pega el contenido de `boot.py` como archivo `boot.py` de la placa.
   Antes de guardar, cambia solo estas dos líneas por tu Wi-Fi:
   `SSID = "PON_AQUI_TU_WIFI"` y `CLAVE = "PON_AQUI_TU_CLAVE"`.
   No me mandes tu clave por el chat: se queda solo en la placa.
3. Reinicia la placa (botón RST o desenchufa y enchufa).
4. En la consola deberías ver, en orden:
   - `OTA: Wi-Fi conectado, IP ...`
   - `OTA: version 6 - cambios: ['main.py']` (o la versión que anuncie el
     manifest en ese momento)
   - `OTA: revisare actualizaciones cada 120 segundos`
5. Dime qué líneas salieron (o mándame una foto de la consola) y seguimos
   desde ahí. Si sale `OTA: sin Wi-Fi`, revisamos el SSID y la clave en la
   placa; el código guardado sigue funcionando igual.

## Foto con la cámara

La foto necesita un firmware MicroPython con cámara (el oficial no la
trae). Es un cambio de una sola vez, como cuando instalaste MicroPython:

1. Graba `firmware-camara-freenove-esp32s3.bin` en la dirección `0x0` con
   ESPFlash, igual que hiciste con MicroPython.
2. Vuelve a pegar `boot.py` con tu Wi-Fi (grabar el firmware puede borrar
   los archivos de la placa) y reinicia.
3. La placa captura una foto al arrancar, parpadea una vez y en la consola
   imprime `Foto lista en http://<IP>/`.
4. Abre esa dirección en el móvil (misma Wi-Fi), guarda la foto y
   mándamela en el chat: te digo lo que veo. Con el enlace «Capturar otra
   foto» haces una nueva.

Usa la placa MicroPython marcada con cinta, no la del modelo FOMO.

## Cómo llega el código nuevo después

- Muse escribe el código, genera el `manifest.json` con la versión y las
  huellas SHA-256, y lo sube a GitHub.
- Si la placa está encendida, lo detecta en menos de 2 minutos, descarga,
  verifica y reinicia sola con el código nuevo. Si está apagada, se
  actualiza en el siguiente arranque.
- Cada archivo se verifica (huella y compilación) antes de sustituir el
  anterior, y el anterior queda como copia `.bak`. Si una descarga llega
  dañada, la placa sigue con el código que ya funcionaba.

## Qué placas cubre

Esta OTA es para placas ESP32-S3 con MicroPython (la Freenove del freno).
La placa con el modelo FOMO de Edge Impulse y Coco (DFRobot) usan firmware
Arduino/ESP-IDF compilado: su OTA sería otro sistema (binario `.bin`), que
montamos cuando lo pidas.
