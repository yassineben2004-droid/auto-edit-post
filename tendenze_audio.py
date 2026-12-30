"""Tendenze audio — catalogo musicale ufficiale di Instagram (API ig_audio), gratis, dal token del bot.

Una volta al giorno, DOPO la pubblicazione (mai bloccante):
  pagine/_ricerca/audio_tendenza.json   musica e suoni originali di tendenza per i nostri account, in ordine
Brani da aggiungere alla libreria:
  scrivi i titoli in pagine/_audio_nuovi/cerca.txt, uno per riga:   nome_file | titolo da cercare | artista
  (oppure: nome_file | id:1234567890, o nome_file | titolo | originale per i remix/spezzoni virali) e fai push: al turno dopo il bot salva lì un ritaglio di ~30 s in alta
  qualità con il punto più forte (drop) a circa 8 s, più esito.json. Poi, dalla sessione Claude, si controllano
  e si spostano in audio_comuni/ig_<nome>.m4a e si lancia `python tempo.py analizza`.
"""
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
NUOVI = BASE / "pagine" / "_audio_nuovi"
LISTA = BASE / "pagine" / "_ricerca" / "audio_tendenza.json"
LUNGO, PRIMA = 30, 8
CAMPI = ("audio_id", "title", "display_artist", "ig_username", "duration_in_ms", "is_ads_eligible", "on_platform_audio_preview_link")


def _pulito(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _voce(x):
    return {k: x[k] for k in CAMPI if x.get(k) not in (None, "")} | {"ha_audio": bool(x.get("download_url"))}


def _meta(P):
    """Primo account Instagram attivo con token: (Meta, ig_user_id)."""
    g = P.cfg_generale()
    for n in P.elenco_pagine():
        pag = P.cfg_pagina(n)
        if pag.get("attiva") and str(pag.get("ig_user_id", "")).isdigit() and P.token_per(pag):
            return P.Meta(P.token_per(pag), g["api_version"]), pag["ig_user_id"]
    return None, None


def _ffmpeg():
    try:
        import imageio_ffmpeg
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "imageio-ffmpeg", "numpy"], check=True, timeout=300)
        import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def _ritaglia(ff, src, dst):
    """Ritaglio con il salto di energia più forte a PRIMA secondi dall'inizio."""
    import numpy as np
    sr, passo = 11025, 0.25
    y = np.frombuffer(subprocess.run([ff, "-nostdin", "-v", "error", "-i", str(src), "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                                     capture_output=True, check=True).stdout, np.float32)
    n = int(sr * passo)
    e = np.array([np.mean(y[i:i + n] ** 2) for i in range(0, len(y) - n, n)]) if len(y) > n else np.zeros(1)
    db = lambda a: 10 * np.log10(np.mean(a) + 1e-7)  # noqa: E731
    k, w = int(PRIMA / passo), int(6 / passo)
    if len(y) / sr <= LUNGO + 2:
        inizio = 0.0
    else:
        forte = db(e)
        # drop = sale tanto rispetto ai 6 s prima ED è più forte della media del brano
        voti = [(db(e[i:i + w]) - db(e[i - w:i]) + 1.5 * (db(e[i:i + w]) - forte), i) for i in range(k, len(e) - int((LUNGO - PRIMA) / passo))]
        inizio = max(max(voti)[1] * passo - PRIMA, 0.0) if voti else 0.0
    subprocess.run([ff, "-nostdin", "-v", "error", "-y", "-ss", f"{inizio:.2f}", "-t", str(LUNGO), "-i", str(src), "-vn",
                    "-c:a", "aac", "-b:a", "256k", "-ar", "44100", "-ac", "2", str(dst)], check=True)
    return round(inizio, 2), round(len(y) / sr, 1)


def _scegli(ris, titolo, artista):
    t, a = _pulito(titolo), _pulito(artista)
    def voto(x):
        xt, xa = _pulito(x.get("title")), _pulito(x.get("display_artist") or x.get("ig_username"))
        return (bool(a) and any(p in xa for p in a.split() if len(p) > 2)) * 4 + (xt == t) * 3 + (t in xt) * 2 + bool(x.get("download_url"))
    ris = [x for x in ris if t.split()[0] in _pulito(x.get("title"))] if t else ris
    if a:       # l'artista deve corrispondere: nel catalogo ci sono molti brani omonimi
        ris = [x for x in ris if any(w in _pulito(x.get("display_artist") or x.get("ig_username")) for w in a.split() if len(w) > 2)]
    return max(ris, key=voto, default=None)


def _originali(meta, uid, titolo):
    """Fino a 2 suoni originali (remix, spezzoni virali) col titolo cercato nel nome e un file scaricabile."""
    parole = [w for w in _pulito(titolo).split() if len(w) > 2]
    return [x for x in meta.cerca_audio(uid, "original_sound", titolo) if x.get("download_url")
            and sum(w in _pulito(x.get("title")) for w in parole) >= max(1, len(parole) * 0.6)][:2]


def _nuovi(meta, uid):
    f = NUOVI / "cerca.txt"
    if not f.exists():
        return
    es = NUOVI / "esito.json"
    esito = json.loads(es.read_text(encoding="utf-8")) if es.exists() else {}
    ff = None
    for riga in f.read_text(encoding="utf-8").splitlines():
        c = [x.strip() for x in riga.split("|")]
        if len(c) < 2 or riga.startswith("#") or c[0] in esito:
            continue
        nome, tit, art = c[0], c[1], c[2] if len(c) > 2 else ""
        if art == "originale":                       # nome | titolo | originale → nome_1, nome_2
            try:
                trovati = _originali(meta, uid, tit)
            except Exception as e:  # noqa: BLE001
                trovati = []
                print(f"suoni originali {nome}: {type(e).__name__}")
            esito[nome] = {"esito": f"suoni originali: {len(trovati)}"}
            coppie = [(f"{nome}_{i}", x) for i, x in enumerate(trovati, 1)]
        else:
            coppie = [(nome, None)]
        for nome, x in coppie:
            ff = _uno(meta, uid, nome, tit, art, x, esito, ff)
    es.write_text(json.dumps(esito, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"audio nuovi: {sum(v.get('esito') == 'ok' for v in esito.values())} pronti su {len(esito)}")


def _uno(meta, uid, nome, tit, art, x, esito, ff):
        try:
            if x is not None:
                pass
            elif tit.startswith("id:"):
                x = meta.get(tit[3:], user_id=uid)
            else:
                ris = meta.cerca_audio(uid, "music", f"{tit} {art}".strip()) or meta.cerca_audio(uid, "music", tit)
                x = _scegli(ris, tit, art)
                if x is None:
                    esito[nome] = {"esito": "non trovato", "proposte": [_voce(r) for r in ris[:4]]}
                    return ff
            esito[nome] = _voce(x)
            if not x.get("download_url"):
                esito[nome]["esito"] = "senza file"
                return ff
            ff = ff or _ffmpeg()
            with tempfile.TemporaryDirectory() as tmp:
                src = Path(tmp) / "a"
                r = meta.s.get(x["download_url"], timeout=120)
                r.raise_for_status()
                src.write_bytes(r.content)
                info = subprocess.run([ff, "-hide_banner", "-i", str(src)], capture_output=True, text=True).stderr
                da, dur = _ritaglia(ff, src, NUOVI / f"{nome}.m4a")
            esito[nome] |= {"esito": "ok", "da": da, "durata_file": dur, "sorgente": (re.findall(r"Audio: (.+)", info) or [""])[0][:120]}
        except Exception as e:  # noqa: BLE001
            esito[nome] = esito.get(nome, {}) | {"esito": f"errore: {type(e).__name__}"}      # mai il testo: potrebbe contenere il token
        return ff


def una_volta_al_giorno(P):
    oggi = datetime.now().strftime("%Y-%m-%d")
    vecchio = json.loads(LISTA.read_text(encoding="utf-8")) if LISTA.exists() else {}
    pendenti = (NUOVI / "cerca.txt").exists()
    if vecchio.get("giorno") == oggi and not pendenti:
        return
    meta, uid = _meta(P)
    if not meta:
        return
    if vecchio.get("giorno") != oggi:
        d = {"giorno": oggi}
        for tipo in ("music", "original_sound"):
            try:
                d[tipo] = [_voce(x) for x in meta.cerca_audio(uid, tipo)[:50]]
            except Exception as e:  # noqa: BLE001
                d[tipo] = []
                print(f"tendenze audio {tipo}: {type(e).__name__}")
        LISTA.write_text(json.dumps(d, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"tendenze audio: {len(d['music'])} brani, {len(d['original_sound'])} suoni originali")
    _nuovi(meta, uid)
