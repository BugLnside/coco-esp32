# coco-esp32

Codigo MicroPython para las placas ESP32-S3 de Javi, con actualizacion
automatica por OTA (Wi-Fi) desde este repositorio.

## Como funciona la OTA

- `boot.py` se pega una sola vez en la placa (con el Wi-Fi de casa puesto
  en sus dos primeras lineas utiles). En cada arranque se conecta al Wi-Fi,
  lee `manifest.json` y descarga `ota.py` y `main.py` solo si han cambiado.
- `ota.py` es el cliente OTA: verifica cada archivo con SHA-256, lo compila
  antes de sustituir el anterior y guarda el anterior como copia `.bak`.
  Si algo falla, la placa sigue con el codigo que ya funcionaba. Descarga
  por api.github.com (sin la cache de 5 minutos de raw.githubusercontent)
  y solo usa raw como reserva.
- `main.py` es el programa activo de la placa (ahora, version 6: captura
  una foto con la camara al arrancar y la sirve en http://<IP>/, con
  /nueva para capturar otra; prueba la configuracion Freenove del
  firmware y los pines FNK0085 a 20 y 10 MHz en QVGA y sube a VGA). Revisa si
  hay version nueva cada 120 segundos en segundo plano y aplica la
  actualizacion reiniciando la placa.
- La foto necesita el firmware MicroPython con modulo camera de
  cnadler86/micropython-camera-API (variante FREENOVE_ESP32S3_CAM); con el
  MicroPython oficial el programa avisa por consola y espera OTA.
- `proyectos/` guarda los programas anteriores sin tocarlos (el freno
  HC-SR04 del robot en `proyectos/freno-hcsr04.py` y el parpadeo del LED
  en `proyectos/parpadeo-led-5.py`).
- `manifest.json` anuncia la version actual y las huellas SHA-256.
  Se genera con `publicar.py` cada vez que Muse publica codigo nuevo.

## Publicar codigo nuevo (Muse)

1. Editar `main.py` (y `ota.py` solo si cambia el cliente OTA).
2. `python3 publicar.py --notas "que cambia"` (sube la version y las huellas).
3. Subir `main.py`, `ota.py` y `manifest.json` a la rama `main`.
4. La placa se actualiza sola: al arrancar, o en menos de 2 minutos si esta
   encendida y corriendo `main.py`.

La clave Wi-Fi nunca va en este repositorio: vive solo en el `boot.py`
guardado en la placa.
