#!/usr/bin/env python3
"""Genera manifest.json para la OTA de la ESP32-S3 (uso de Muse).

Uso: python3 publicar.py [--version N] [--notas "texto"]
Sin --version, suma 1 a la version del manifest.json actual (o 1 si no hay).
Calcula SHA-256 y tamano de main.py y ota.py del mismo directorio.
"""
import argparse
import hashlib
import json
from pathlib import Path

ARCHIVOS = ["main.py", "ota.py", "boot.py"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", type=int, default=None)
    parser.add_argument("--notas", default="")
    args = parser.parse_args()

    base = Path(__file__).resolve().parent
    ruta_manifest = base / "manifest.json"
    version = args.version
    if version is None:
        version = 1
        if ruta_manifest.exists():
            version = int(json.loads(ruta_manifest.read_text())["version"]) + 1

    files = {}
    for nombre in ARCHIVOS:
        datos = (base / nombre).read_bytes()
        files[nombre] = {
            "sha256": hashlib.sha256(datos).hexdigest(),
            "size": len(datos),
        }

    manifest = {"version": version, "files": files, "notes": args.notas}
    ruta_manifest.write_text(json.dumps(manifest, indent=2) + "\n")
    print("manifest.json version", version)
    for nombre, info in files.items():
        print(" ", nombre, info["size"], "bytes", info["sha256"][:12] + "...")


if __name__ == "__main__":
    main()
