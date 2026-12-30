#!/usr/bin/env python3
"""Suoni — evita che le pagine usino sempre gli stessi brani e tiene l'audio a tempo coi tagli.

    python suoni.py stato                      quante volte è uscito / è in coda ogni brano (tutte le pagine, 14 giorni)
    python suoni.py scegli <pagina> [quanti]   brani meno usati, da mettere nelle ricette nuove (`audio:`)
    python suoni.py cambia <pagina> [--prova] [--tieni 4] [id ...]
        cambia musica ai reel in coda SENZA rimontarli: cerca un brano il cui salto di energia cade sul primo
        taglio e le cui battute cadono sugli altri tagli (scarto max 50 ms, velocità max ±4%).
        --tieni 4 = un reel su 4 resta com'è. Salta i reel con voce o audio fatto apposta.
    python suoni.py verifica [pagina ...]      misura nei video in coda se audio e tagli sono a tempo

`cambia` e `verifica` usano librosa: si lanciano dalla sessione Claude, non nei workflow.
Brani nuovi: metti i link dei reel in clip_originali/_audio_nuovi/tiktok.txt (nome.mp4 link) e fai push: li scarica
il workflow "Scarica clip TikTok". Scarta quelli con parlato o rumori, poi metti gli .m4a in audio_comuni/.
"""
import collections
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

import tempo

BASE = Path(__file__).resolve().parent
PAGINE, COMUNI = BASE / "pagine", BASE / "audio_comuni"
GIORNI, SR, TOLL = 14, 22050, 0.05
DOPPI = {"DemuZChuX50": "De-DMbQPfLZ", "rif_fuochi_19M": "tt_fuochi_19M"}     # stesso brano con due nomi
CAMBI = BASE / "suoni_cambi.json"            # {id reel: {audio, inizio, velocita, tagli}}


def brano(nome):
    """Nome del brano senza varianti: DgQnkhVhiD2_pdm01.m4a, voce_fidanzato_X.m4a → stesso brano di X."""
    s = re.sub(r"\.(m4a|mp3|wav|aac|ogg)$", "", nome or "")
    s = re.sub(r"^(voce_it\+|voce_[a-z]+_)", "", s)
    s = re.sub(r"(_[a-z]{3}\d+|_voce_folla|_folla|_senzavoci)$", "", s)
    return DOPPI.get(s, s)


def etichette():
    f = COMUNI / "etichette.yaml"
    return (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}


def natalizio_ora(nome, oggi=None):
    """True se il brano è natalizio e siamo fuori stagione (dal 26 dicembre al 9 novembre)."""
    g = (oggi or dt.date.today()).strftime("%m-%d")
    return not "11-10" <= g <= "12-25" and brano(nome) in {brano(b) for b in etichette().get("natale", [])}


def adatto(nome):
    return not natalizio_ora(nome) and brano(nome) not in etichette().get("parlato", []) + etichette().get("scartati", [])


def _attive():
    for p in sorted(PAGINE.glob("*/pagina.yaml")):
        c = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        if c.get("attiva") and not c.get("audio_originale"):
            yield p.parent.name


def uso(giorni=GIORNI):
    """(usciti, in coda): Counter {(pagina, brano): volte}, pagine attive."""
    import piattaforma as P
    dal = (dt.date.today() - dt.timedelta(days=giorni)).isoformat()
    fuori, coda = collections.Counter(), collections.Counter()
    for n in _attive():
        st = P.leggi_stato(n)
        for k, v in st["turni"].items():
            if k >= dal and v.get("audio_file"):
                fuori[(n, brano(v["audio_file"]))] += 1
        for r in in_attesa(n):
            if r.get("audio_file"):
                coda[(n, brano(r["audio_file"]))] += 1
    return fuori, coda


def totale(cont):
    t = collections.Counter()
    for (_, b), q in cont.items():
        t[b] += q
    return t


def in_attesa(n):
    import piattaforma as P
    st, pag = P.leggi_stato(n), P.cfg_pagina(n)
    via = set(st["usati"]) | set(st.get("scartati", {}))
    return [r for r in P.leggi_coda(n) if r["id"] not in via and not P.sospeso(pag, r)
            and (PAGINE / n / "coda" / r["file"]).exists()]


def libreria(n):
    fs = [p for c in (PAGINE / n / "audio", COMUNI) if c.exists() for p in sorted(c.iterdir())
          if p.suffix in (".m4a", ".mp3") and brano(p.name) == p.stem and not p.name.startswith("stampa_voce")
          and adatto(p.name)]
    return {p.stem: p for p in fs}


# ------------------------------------------------------------ analisi (librosa)
def _pcm(f, sr=SR):
    import numpy as np
    return np.frombuffer(subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(f), "-map", "0:a:0", "-ac", "1",
                                         "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, check=True).stdout, np.float32)


def _griglia(f):
    """Battute del brano (agganciate ai colpi veri) e salto di energia (dB) su ognuna."""
    import librosa
    import numpy as np
    y = _pcm(f)
    o = librosa.onset.onset_strength(y=y, sr=SR, hop_length=256)
    b = librosa.beat.beat_track(onset_envelope=o, sr=SR, hop_length=256, units="time")[1]
    if len(b) < 4:
        return None
    on = librosa.onset.onset_detect(y=y, sr=SR, units="time", hop_length=128)
    per, D = float(np.median(np.diff(b))), len(y) / SR
    b = [float(x) for x in b]
    while b[-1] + per < D:
        b.append(b[-1] + per)
    while b[0] - per > 0:
        b.insert(0, b[0] - per)
    # solo le battute dove c'è davvero un colpo: quelle calcolate ma mute farebbero sembrare il taglio fuori tempo
    b = sorted({float(on[np.argmin(abs(on - x))]) for x in b if len(on) and min(abs(on - x)) < 0.06})
    if len(b) < 4:
        return None

    def e(a, c):
        return 20 * np.log10(np.sqrt(np.mean(y[int(max(a, 0) * SR):int(c * SR)] ** 2)) + 1e-4)
    salto = [e(x, min(x + 2 * per, D)) - e(max(x - 2 * per, 0), x) if x > 0.5 and x + per < D else -9 for x in b]
    return {"durata": D, "b": np.array(b), "salto": salto}


def _aggancia(g, tagli, durata):
    """Miglior (punteggio, inizio, velocità, scarto ms) del brano su questi tagli, oppure None."""
    import numpy as np
    out = []
    for v in np.arange(0.96, 1.041, 0.005):
        for x, j in zip(g["b"], g["salto"]):
            s = x - tagli[0] * v
            if j < 1.0 or s < 0 or s + durata * v > g["durata"] + 0.05:
                continue
            m = max([float(min(abs((g["b"] - s) / v - t))) for t in tagli[1:]] or [0.0])
            if m <= TOLL:
                out.append((min(float(j), 8) - 40 * m - 60 * abs(v - 1), round(float(s), 3), round(float(v), 3), round(m * 1000)))
    return max(out) if out else None


def _scarti(f, tagli):
    """Distanza (ms) fra ogni taglio e il colpo più vicino che si sente davvero nell'audio del file."""
    import librosa
    import numpy as np
    on = librosa.onset.onset_detect(y=_pcm(f), sr=SR, units="time", hop_length=128)
    return [round(1000 * float(on[np.argmin(abs(on - t))] - t)) for t in tagli] if len(on) else []


def volume(f, inizio=0.0, dur=None, lufs=-14.0, max_su=12.0):
    """Filtro ffmpeg che porta il pezzo di brano a -14 LUFS con un guadagno FISSO + limitatore di picchi.
    (loudnorm in una passata alzava e abbassava il volume durante il pezzo: l'intro e il drop uscivano schiacciati.)"""
    err = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-ss", f"{inizio:.3f}", *(["-t", f"{dur:.3f}"] if dur else []),
                          "-i", str(f), "-map", "0:a:0", "-af", "ebur128", "-f", "null", "-"], capture_output=True, text=True).stderr
    m = re.findall(r"I:\s+(-?[0-9.]+) LUFS", err)
    g = max(min(lufs - float(m[-1]), max_su), -20.0) if m and float(m[-1]) > -60 else 0.0
    return f"volume={g:.2f}dB,alimiter=limit=0.84:attack=3:release=80:level=false:latency=true"


CODIFICA = ["-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2"]       # uguale per tutto il bot


def _metti(vid, brano_file, s, v, dur, out):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(vid), "-i", str(brano_file), "-map", "0:v", "-map", "[a]",
                    "-filter_complex", f"[1:a:0]atrim=start={s},asetpts=PTS-STARTPTS,atempo={v},atrim=end={dur:.3f},"
                    f"{volume(brano_file, s, dur * v)},afade=t=in:d=0.05,afade=t=out:st={max(dur - 0.6, 0):.3f}:d=0.6[a]",
                    "-c:v", "copy", *CODIFICA, "-movflags", "+faststart",
                    str(out)], check=True)


def _durata_video(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration", "-of",
                        "csv=p=0", str(f)], capture_output=True, text=True, check=True).stdout
    return float(r.strip().split(",")[0])


def _stacchi(f, fps=30):
    """Istanti dei tagli letti dal video (per i reel vecchi, senza `battute` in ricetta)."""
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(f), "-an", "-vf", f"fps={fps},scale=36:64,format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    a = np.frombuffer(raw, np.uint8).reshape(-1, 36 * 64).astype(float)
    d = np.r_[0, abs(np.diff(a, axis=0)).mean(1)]
    return [i / fps for i in range(fps // 2, len(d) - fps // 2) if d[i] > 12 and d[i] == max(d[max(0, i - 9):i + 10])
            and d[i] > 4 * np.median(d[max(0, i - 8):i + 9]) + 2]


def _tagli(n, r):
    nome = Path(r.get("origine", "")).stem
    ric = {x["nome"]: x for x in (yaml.safe_load((PAGINE / n / "ricette.yaml").read_text(encoding="utf-8")) or {}).get("reel") or []}
    x = ric.get(nome) or {}
    return tempo.tagli(x)[1:-1] if x.get("a_tempo") else _stacchi(PAGINE / n / "coda" / r["file"])


def _cambi():
    return json.loads(CAMBI.read_text(encoding="utf-8")) if CAMBI.exists() else {}


# ------------------------------------------------------------ comandi
def stato():
    f, c = uso()
    tf, tc = totale(f), totale(c)
    print(f"{'brano':40s} usciti({GIORNI}g)  in coda  pagine")
    for b, _ in (tf + tc).most_common(40):
        print(f"{b:40s} {tf[b]:8d} {tc[b]:9d}  {', '.join(sorted({n for n, x in set(f) | set(c) if x == b}))}")


def scegli(n, quanti=8):
    f, c = uso()
    tot = totale(f) + totale(c)
    noti = json.loads(tempo.FILE.read_text(encoding="utf-8"))
    buoni = [b for b in libreria(n) if b in noti and 1.8 <= noti[b]["drop"] <= noti[b]["durata"] - 6]
    for b in sorted(buoni, key=lambda b: (f[(n, b)] + c[(n, b)], tot[b]))[:quanti]:
        d = noti[b]
        print(f"{b}.m4a  drop {d['drop']:.2f}s · {d['bpm']:.0f} bpm · {d['durata']:.1f}s · qui {f[(n, b)] + c[(n, b)]}, in tutto {tot[b]}")


def cambia(n, ids=(), prova=False, tieni=0):
    import piattaforma as P
    f, c = uso()
    qui = collections.Counter({b: q for (p, b), q in (f + c).items() if p == n})
    tot, lib = totale(f) + totale(c), libreria(n)
    griglie, cambi, coda, attesa = {}, _cambi(), P.leggi_coda(n), in_attesa(n)
    vicini = collections.deque(maxlen=3)
    for i, r in enumerate(attesa):
        vecchio = r.get("audio_file") or ""
        if (ids and r["id"] not in ids) or (tieni and not ids and i % tieni == tieni - 1
                                            and not natalizio_ora(vecchio)) or not vecchio \
                or brano(vecchio) != Path(vecchio).stem and Path(vecchio).stem not in DOPPI:
            if natalizio_ora(vecchio):
                print(f"⚠ {r['id']}: {vecchio} è natalizio ma ha la voce sopra: va rifatto a mano")
            vicini.append(brano(vecchio))
            continue
        vid = PAGINE / n / "coda" / r["file"]
        tagli, dur = _tagli(n, r), _durata_video(vid)
        scelte = []
        for b, p in lib.items():
            if b == brano(vecchio) or b in vicini or b in DOPPI:
                continue
            if b not in griglie:
                griglie[b] = _griglia(p)
            m = griglie[b] and tagli and _aggancia(griglie[b], tagli, dur)
            if m:
                scelte.append((m[0] - 3 * qui[b] - 0.7 * tot[b], b, m))
        tmp, fatto = vid.with_suffix(".tmp.mp4"), None
        for _, b, (_, s, v, _) in sorted(scelte, reverse=True):       # vale solo se il colpo si sente nel file finito
            _metti(vid, lib[b], s, v, dur, tmp)
            sc = _scarti(tmp, tagli)
            if sc and abs(sc[0]) <= 40 and max(map(abs, sc)) <= 60:
                fatto = (b, s, v, sc)
                break
        if not fatto:
            tmp.unlink(missing_ok=True)
            print(f"= {r['id']}: nessun brano a tempo, resta {vecchio}" + (" ⚠ NATALIZIO" if natalizio_ora(vecchio) else ""))
            vicini.append(brano(vecchio))
            continue
        b, s, v, sc = fatto
        print(f"♪ {r['id']}  {vecchio} → {b}  (da {s}s, velocità {v}, scarti {sc} ms)")
        for k in (qui, tot):
            k[b] += 1
            k[brano(vecchio)] -= 1
        vicini.append(b)
        if prova:
            tmp.unlink()
            continue
        tmp.replace(vid)
        next(x for x in coda if x["id"] == r["id"])["audio_file"] = lib[b].name
        cambi[r["id"]] = {"audio": lib[b].name, "inizio": s, "velocita": v, "tagli": [round(t, 3) for t in tagli]}
    if not prova:
        P.scrivi_coda(n, coda)
        CAMBI.write_text(json.dumps(cambi, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def verifica(pagine=()):
    for n in pagine or list(_attive()):
        for r in in_attesa(n):
            t = _tagli(n, r)
            d = _scarti(PAGINE / n / "coda" / r["file"], t) if t else []
            segno = "ok" if d and abs(d[0]) <= 40 and max(map(abs, d)) <= 70 else "⚠ "
            print(f"{segno} {r['id']}  {r['audio_file']}  scarti ms {d}" + ("  ⚠ natalizio" if natalizio_ora(r["audio_file"]) else ""))


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["stato"]:
        stato()
    elif a[:1] == ["scegli"] and len(a) > 1:
        scegli(a[1], int(a[2]) if len(a) > 2 else 8)
    elif a[:1] == ["cambia"] and len(a) > 1:
        t = int(a[a.index("--tieni") + 1]) if "--tieni" in a else 0
        cambia(a[1], [x for x in a[2:] if "-" in x and not x.startswith("--")], "--prova" in a, t)
    elif a[:1] == ["verifica"]:
        verifica(a[1:])
    else:
        sys.exit(__doc__)
