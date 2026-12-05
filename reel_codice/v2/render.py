"""MOTORE REEL v2 — clip vere + montaggio a tempo di musica + testo animato, renderizzato in codice (0 crediti).
Uso (dalla cartella del repo):
  python reel_codice/v2/render.py reel_codice/v2/scena_embermist.json                → out/<nome>_clean.mp4 e _testo.mp4
  python reel_codice/v2/render.py <scena.json> --anteprima 0.5,6.6,11.5             → fotogrammi di prova
La scena dice: pagina (clip da clip_originali/<pagina>/), segmenti (clip, t0, t1, da_clip, entrata punch|whip|drop),
testi (*parola* = evidenziata in giallo), fine (cartello col brand e la CTA), audio.
Serve: pip install playwright && python -m playwright install chromium, più ffmpeg."""
import argparse, json, subprocess, tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright

QUI = Path(__file__).resolve().parent
REPO = QUI.parent.parent
a = argparse.ArgumentParser(); a.add_argument("scena"); a.add_argument("--anteprima"); a.add_argument("--solo")
x = a.parse_args()
S = json.loads(Path(x.scena).read_text(encoding="utf-8"))
F = QUI / "fotogrammi"
for s in S["segmenti"]:
    d = F / s["clip"]
    if not d.exists():   # estrae una volta i fotogrammi della clip, già in formato 720x1280
        d.mkdir(parents=True)
        src = REPO / "clip_originali" / S["pagina"] / f"{s['clip']}.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(src), "-vf",
                        "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280", "-q:v", "3",
                        str(d / "%04d.jpg")], check=True)
    s["n_fotogrammi"] = len(list(d.glob("*.jpg")))
out = QUI / "out"; out.mkdir(exist_ok=True)
with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
    br = p.chromium.launch(args=["--allow-file-access-from-files"])
    pg = br.new_page(viewport={"width": 720, "height": 1280})
    pg.on("pageerror", lambda e: print("ERRORE pagina:", e))
    pg.add_init_script(f"window.SCENA = {json.dumps(S)};")
    pg.goto((QUI / "motore.html").as_uri()); pg.wait_for_function("window.pronto === true"); pg.evaluate("document.fonts.ready")
    if x.anteprima:
        for t in x.anteprima.split(","):
            pg.evaluate(f"vai({t}, true)"); pg.screenshot(path=str(out / f"ant_{t}.jpg"), type="jpeg", quality=85)
    else:
        fps, n = S.get("fps", 30), int(S["durata"] * S.get("fps", 30))
        for testo, nome in ((False, "clean"), (True, "testo")):
            if x.solo and x.solo != nome:
                continue
            d = Path(tmp) / nome; d.mkdir()
            for i in range(n):
                pg.evaluate(f"vai({i / fps}, {str(testo).lower()})")
                pg.screenshot(path=str(d / f"{i:05d}.jpg"), type="jpeg", quality=92)
            dst = out / f"{S['nome']}_{nome}.mp4"
            cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-framerate", str(fps), "-i", str(d / "%05d.jpg")]
            if S.get("audio"):
                cmd += ["-i", str(REPO / S["audio"]), "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-crf", "18", "-movflags", "+faststart", str(dst)]
            subprocess.run(cmd, check=True); print("ok", dst)
    br.close()
