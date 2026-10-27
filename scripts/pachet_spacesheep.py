#!/usr/bin/env python3
"""Face arhiva de instalare pentru laptopul SpaceSheep: dist/Allboard-SpaceSheep.zip.

Rulează:  python3 scripts/pachet_spacesheep.py
Arhiva conține folderul „Allboard SpaceSheep/” cu cele 4 fișiere din app/,
iar „Pornește Allboard.command” rămâne executabil pe Mac.
"""
import os
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ["CITEȘTE-MĂ.txt", "Allboard.html", "Pornește Allboard.command", "allboard_server.py"]
FOLDER = "Allboard SpaceSheep/"
OUT = os.path.join(ROOT, "dist", "Allboard-SpaceSheep.zip")

os.makedirs(os.path.dirname(OUT), exist_ok=True)
with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr(zipfile.ZipInfo(FOLDER), "")
    for name in FILES:
        src = os.path.join(ROOT, "app", name)
        info = zipfile.ZipInfo(FOLDER + name, time.localtime(os.path.getmtime(src))[:6])
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = ((0o100755 if name.endswith(".command") else 0o100644) << 16)
        with open(src, "rb") as f:
            z.writestr(info, f.read())
print("Arhiva e gata:", os.path.relpath(OUT, ROOT))
