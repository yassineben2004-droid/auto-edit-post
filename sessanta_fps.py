#!/usr/bin/env python3
"""Porta le clip a 60 fps con RIFE (gratis, gira anche senza scheda video, ~2-3 minuti per clip da 3 s).

Uso:  python sessanta_fps.py lanella i1 i5     (clip il cui nome inizia così)
      python sessanta_fps.py lanella           (tutte quelle che non hanno ancora la versione 60 fps)

Crea clip_originali/<pagina>/<clip>_60fps.mp4, che monta.py usa da solo nelle ricette con `fps: 60`.
Si lancia dalla sessione Claude (Linux), non nei workflow. RIFE viene scaricato la prima volta in ~/.cache.
"""
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
URL = "https://github.com/nihui/rife-ncnn-vulkan/releases/download/20221029/rife-ncnn-vulkan-20221029-ubuntu.zip"
CACHE = Path.home() / ".cache" / "rife"


def rife():
    b = next(CACHE.glob("*/rife-ncnn-vulkan"), None)
    if b is None:
        CACHE.mkdir(parents=True, exist_ok=True)
        z = CACHE / "rife.zip"
        urllib.request.urlretrieve(URL, z)
        zipfile.ZipFile(z).extractall(CACHE)
        z.unlink()
        b = next(CACHE.glob("*/rife-ncnn-vulkan"))
    b.chmod(0o755)
    return b


def ff(*a):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, a)], check=True)


def converti(src):
    b = rife()
    o = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height,r_frame_rate", "-of", "csv=p=0", str(src)],
                       capture_output=True, text=True, check=True).stdout.strip().split(",")
    w, h = int(o[0]), int(o[1])
    n, d = map(int, o[2].split("/"))
    if n / d > 31:
        print(f"= {src.name} è già a {n / d:.0f} fps")
        return
    # RIFE rovina le righe se i lati non sono multipli di 32: si allarga col bordo e poi si ritaglia
    pw, ph = -w % 32, -h % 32
    x, y = pw // 2, ph // 2
    bordo = f"pad={w + pw}:{h + ph}:{x}:{y},fillborders={x}:{pw - x}:{y}:{ph - y}:smear"
    with tempfile.TemporaryDirectory() as t:
        i, u = Path(t) / "i", Path(t) / "u"
        i.mkdir(), u.mkdir()
        ff("-i", src, "-vf", bordo, "-q:v", 1, i / "%05d.jpg")
        nf = len(list(i.iterdir()))
        tot = round(nf * 60 * d / n)
        subprocess.run([str(b), "-i", str(i), "-o", str(u), "-m", str(b.parent / "rife-v4.6"), "-g", "-1",
                        "-n", str(tot), "-j", "1:2:2", "-f", "%05d.png"], capture_output=True)
        if len(list(u.iterdir())) != tot:
            sys.exit(f"{src.name}: RIFE ha creato {len(list(u.iterdir()))} fotogrammi su {tot}")
        dst = src.with_name(src.stem + "_60fps.mp4")
        ff("-framerate", 60, "-i", u / "%05d.png", "-vf", f"crop={w}:{h}:{x}:{y}", "-c:v", "libx264",
           "-crf", 16, "-pix_fmt", "yuv420p", dst)
    print(f"✓ {dst.name}  {nf} → {tot} fotogrammi", flush=True)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for f in sorted((BASE / "clip_originali" / sys.argv[1]).glob("*.mp4")):
        if f.stem.endswith("_60fps") or f.with_name(f.stem + "_60fps.mp4").exists():
            continue
        if len(sys.argv) == 2 or any(f.stem.startswith(p) for p in sys.argv[2:]):
            converti(f)
