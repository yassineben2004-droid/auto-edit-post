#!/usr/bin/env python3
"""Tempo — tagli a tempo di musica per monta.py e metti-audio.

1) Analizza una canzone (serve librosa: si fa dalla sessione Claude, non nei workflow) e salva drop + battute:
       python tempo.py analizza pagine/lanella/audio/DgQnkhVhiD2.m4a [--drop 3.44]
   → tempo_audio.json (un blocco per canzone, letto poi senza librosa).

2) Nella ricetta del reel:
       audio: DgQnkhVhiD2.m4a
       a_tempo: true
       battute: [4, 3, 6]          # durata in battute (anche mezze) di ogni pezzo DOPO l'hook
       pezzi:
         - hook 0 2.83             # l'hook tiene la sua durata; il suo ultimo fotogramma cade sul drop
         - clip2 0 0               # degli altri conta solo l'inizio: la fine la decidono le battute
   La canzone parte da `drop - durata hook`, così drop e primo taglio coincidono.
"""
import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
FILE = BASE / "tempo_audio.json"
VEL_MIN = 0.8                       # mai rallentare una clip sotto 0.8x


def dati(audio):
    d = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}
    k = Path(str(audio)).stem
    if k not in d:
        raise SystemExit(f"tempo: canzone {k} non analizzata → python tempo.py analizza <file>")
    return d[k]


def _battuta(d, x):
    """Istante (s, nella canzone) della battuta numero x dopo il drop; x può essere mezza."""
    b, i0 = d["battute"], d["battute"].index(d["drop"])
    i = i0 + int(x)
    if i + (1 if x % 1 else 0) >= len(b):
        raise SystemExit("tempo: il reel dura più della canzone, usa meno battute")
    return b[i] + (b[i + 1] - b[i]) * (x % 1) if x % 1 else b[i]


def durata_hook(r):
    p = str(r["pezzi"][0]).split()
    return (float(p[2]) - float(p[1])) / (float(p[3]) if len(p) > 3 else 1.0)


def inizio_canzone(r):
    """Secondo della canzone da cui far partire l'audio (0 se il reel non è a tempo)."""
    if not r.get("a_tempo"):
        return 0.0
    s = dati(r["audio"])["drop"] - durata_hook(r)
    if s < -0.001:
        raise SystemExit(f"{r['nome']}: hook più lungo dell'intro della canzone, accorcialo o cambia canzone")
    return max(s, 0.0)


def tagli(r):
    """Istanti dei tagli nel reel, compresi 0 e la fine."""
    d, s = dati(r["audio"]), inizio_canzone(r)
    if len(r["battute"]) != len(r["pezzi"]) - 1:
        raise SystemExit(f"{r['nome']}: servono {len(r['pezzi']) - 1} valori in battute")
    out, tot = [0.0, durata_hook(r)], 0.0
    for b in r["battute"]:
        tot += float(b)
        out.append(_battuta(d, tot) - s)
    if out[-1] + s > d["durata"]:
        raise SystemExit(f"{r['nome']}: il reel finisce dopo la canzone")
    return out


def analizza(path, drop=None):
    import librosa
    import numpy as np
    import subprocess
    sr = 44100
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sr),
                          "-f", "f32le", "-"], capture_output=True, check=True).stdout
    y = np.frombuffer(raw, dtype=np.float32)
    _, f = librosa.beat.beat_track(y=y, sr=sr)
    b = [float(x) for x in librosa.frames_to_time(f, sr=sr)]
    per = float(np.median(np.diff(b)))
    while b[-1] + per < len(y) / sr:            # se il tracker si ferma prima della fine
        b.append(b[-1] + per)
    # colpi veri vicino a ogni battuta (il tracker sbaglia di qualche centesimo)
    o = librosa.onset.onset_detect(y=y, sr=sr, units="time", hop_length=128)
    b = [float(o[np.argmin(abs(o - x))]) if len(o) and min(abs(o - x)) < 0.06 else x for x in b]
    if drop is None:                            # salto di energia più forte tra la battuta prima e quella dopo
        def e(t0, t1):
            return 20 * np.log10(np.sqrt(np.mean(y[int(t0 * sr):int(t1 * sr)] ** 2)) + 1e-6)
        drop = max((x for x in b if x >= 1.5 and x + per < len(y) / sr), key=lambda x: e(x, x + per) - e(x - per, x))
    drop = min(b, key=lambda x: abs(x - drop))
    d = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}
    b = [round(x, 3) for x in b]
    d[Path(path).stem] = {"durata": round(len(y) / sr, 3), "bpm": round(60 / per, 1), "drop": round(drop, 3), "battute": b}
    FILE.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{Path(path).stem}: drop {drop:.2f}s · {60 / per:.0f} bpm · {len(b)} battute")


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "analizza":
        sys.exit(__doc__)
    analizza(sys.argv[2], float(sys.argv[4]) if "--drop" in sys.argv else None)
