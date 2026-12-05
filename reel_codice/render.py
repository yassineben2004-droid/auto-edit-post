"""Reel animato fatto solo in codice (0 crediti). Uso: python reel_codice/render.py [--audio file] [--fotogrammi 2,6,10]
Scrive reel_codice/out/<scena>_clean.mp4 e _testo.mp4 (720x1280, 24 fps)."""
import argparse, base64, subprocess, tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright

QUI = Path(__file__).resolve().parent
a = argparse.ArgumentParser()
a.add_argument("scena", nargs="?", default="scena"); a.add_argument("--audio"); a.add_argument("--fotogrammi")
x = a.parse_args()
out = QUI / "out"; out.mkdir(exist_ok=True)
with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
    br = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--allow-file-access-from-files"])
    pg = br.new_page(viewport={"width": 720, "height": 1280})
    pg.on("pageerror", lambda e: print("ERRORE pagina:", e))
    pg.goto((QUI / f"{x.scena}.html").as_uri()); pg.wait_for_function("!!window.render"); pg.evaluate("document.fonts.ready")
    if x.fotogrammi:
        for t in x.fotogrammi.split(","):
            pg.evaluate(f"render({t},true)"); pg.screenshot(path=str(out / f"f{t}.jpg"), quality=80, type="jpeg")
    else:
        dur = pg.evaluate("DURATA")
        for testo, nome in ((False, "clean"), (True, "testo")):
            d = Path(tmp) / nome; d.mkdir()
            for i in range(int(dur * 24)):
                pg.evaluate(f"render({i / 24},{str(testo).lower()})")
                pg.screenshot(path=str(d / f"{i:04d}.jpg"), quality=90, type="jpeg")
            cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-framerate", "24", "-i", str(d / "%04d.jpg")]
            if x.audio:
                cmd += ["-stream_loop", "-1", "-i", x.audio, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-shortest"]
            cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-t", str(dur), str(out / f"{x.scena}_{nome}.mp4")]
            subprocess.run(cmd, check=True)
            print("ok", out / f"{x.scena}_{nome}.mp4")
    br.close()
