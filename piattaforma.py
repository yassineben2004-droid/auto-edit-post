#!/usr/bin/env python3
"""
Auto Edit & Post — piattaforma di pubblicazione multi-pagina (Instagram Reels + audio di tendenza).

Struttura:
  piattaforma.yaml                 impostazioni generali
  pagine/<pagina>/pagina.yaml      account, ORARI FISSI, hashtag, regole audio
  pagine/<pagina>/coda/            video in attesa + coda.csv (ordine di uscita, caption)
  pagine/<pagina>/stato.json       storico: turni pubblicati / mancati / coda vuota, audio usati, errori
  PANNELLO.md                      riepilogo di tutte le pagine (si aggiorna a ogni esecuzione)

A ogni orario di una pagina ("turno") esce il PRIMO video della sua coda.

Comandi:
  python piattaforma.py esegui [--prova]       pubblica i turni arrivati (lo lancia GitHub o il server)
  python piattaforma.py pannello               stato di tutte le pagine
  python piattaforma.py subito <pagina>        pubblica ADESSO il prossimo video della coda
  python piattaforma.py nuova <pagina> "Nome"  crea una nuova pagina
  python piattaforma.py aggiungi <pagina> <cartella video>... [--testi testi.txt] [--ricerca-audio natale]
  python piattaforma.py cron                   rigenera gli orari di GitHub Actions dagli orari delle pagine
  python piattaforma.py prossimo               secondi al prossimo turno (lo usa la sveglia .github/workflows/sveglia.yml)
  python piattaforma.py verifica               controlla token, account e quota di ogni pagina
  python piattaforma.py audio <pagina> [parole...]   elenca gli audio disponibili
  python piattaforma.py rispondi [pagina...] [--prova]   DM col link a chi commenta la parola chiave (gira anche dentro esegui)
  python piattaforma.py metti-audio <pagina> --rinnova   rifà i video in coda dai reel rimontati (stesso audio)
"""
import argparse, csv, json, os, random, re, shutil, subprocess, sys, time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

import lib_meta
import tempo
from lib_meta import ErroreAPI, Meta, descrivi_audio, scegli_audio

BASE = Path(__file__).parent
PAGINE = BASE / "pagine"
GIORNI = ["lunedi", "martedi", "mercoledi", "giovedi", "venerdi", "sabato", "domenica"]
CAMPI_CODA = ["id", "file", "durata", "caption", "ricerca_audio", "audio_id", "origine", "aggiunto", "audio_file"]


# ================================================================ config / file
def cfg_generale():
    p = BASE / "piattaforma.yaml"
    c = yaml.safe_load(p.read_text(encoding="utf-8")) if p.exists() else {}
    c.setdefault("api_version", "v22.0")
    c.setdefault("fuso_orario", "Europe/Rome")
    c.setdefault("finestra_minuti", 90)   # un turno si può ancora pubblicare fino a N minuti dopo l'orario
    c.setdefault("max_per_esecuzione", 1)  # post al massimo per pagina a ogni esecuzione (mai due Reel attaccati)
    return c


def elenco_pagine():
    return sorted(p.name for p in PAGINE.iterdir() if (p / "pagina.yaml").exists()) if PAGINE.exists() else []


def cfg_pagina(nome):
    c = yaml.safe_load((PAGINE / nome / "pagina.yaml").read_text(encoding="utf-8"))
    c.setdefault("nome", nome)
    c["_slug"] = nome
    c.setdefault("attiva", True)
    c.setdefault("token_env", "TOKEN_META")
    c.setdefault("orari", {})
    c.setdefault("audio", {})
    return c


def leggi_coda(nome):
    p = PAGINE / nome / "coda" / "coda.csv"
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def scrivi_coda(nome, righe):
    p = PAGINE / nome / "coda" / "coda.csv"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CAMPI_CODA, extrasaction="ignore")
        w.writeheader()
        w.writerows(righe)


def togli_montato(r, st_pagina=None):
    """Dopo la pubblicazione toglie dal repo anche il reel montato da cui è nato (clip_montate/…),
    così il repo non torna a pesare GB. Non lo tocca se è ancora in coda (non pubblicato) in un'altra pagina.
    La cancellazione viene messa in stage con git: lo "Salva stato" del workflow la salva insieme allo stato."""
    orig = str(r.get("origine") or "").strip()
    if not orig.startswith("clip_montate/"):
        return
    f = BASE / orig
    for d in PAGINE.iterdir():
        if not d.is_dir() or d.name.startswith("_") or not (d / "coda" / "coda.csv").exists():
            continue
        usati = set()
        try:
            usati = set(json.loads((d / "stato.json").read_text(encoding="utf-8")).get("usati", []))
        except Exception:  # noqa: BLE001
            pass
        if st_pagina is not None and (d / "stato.json").exists() and r["id"].startswith(d.name + "-"):
            usati |= set(st_pagina.get("usati", []))
        for x in leggi_coda(d.name):
            if x.get("origine") == orig and x.get("id") not in usati and x.get("id") != r.get("id"):
                return   # ancora da pubblicare altrove: lo teniamo
    try:
        subprocess.run(["git", "rm", "-q", "--ignore-unmatch", "--cached", "--", orig], cwd=BASE, check=False, capture_output=True)
        f.unlink(missing_ok=True)
        print(f"   🧹 tolto dal repo il montato già pubblicato: {orig}")
    except Exception as e:  # noqa: BLE001
        print(f"   (non riesco a togliere {orig}: {e})")


def leggi_stato(nome):
    p = PAGINE / nome / "stato.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"dal": None, "turni": {}, "usati": [], "scartati": {}, "errori": {}, "audio_usati": []}


def scrivi_stato(nome, st):
    (PAGINE / nome / "stato.json").write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def su_facebook(pag):
    """True se la pagina pubblica i Reel sulla Pagina Facebook (piattaforma: facebook) invece che su Instagram."""
    return str(pag.get("piattaforma", "instagram")).lower() in ("facebook", "fb")


def token_per(pag):
    """Token dalla variabile indicata, oppure dal pacchetto di secret di GitHub (SEGRETI)."""
    t = os.environ.get(pag["token_env"])
    if t:
        return t
    try:
        return json.loads(os.environ.get("SEGRETI", "{}")).get(pag["token_env"], "")
    except ValueError:
        return ""


# ================================================================ orari / turni
def orari_del_giorno(pag, giorno: date):
    o = pag.get("orari") or {}
    nome = GIORNI[giorno.weekday()]
    # priorità: data precisa ("2026-10-27") > giorno della settimana > ogni_giorno
    lista = o.get(giorno.isoformat(), o.get(nome, o.get("ogni_giorno", [])))
    return sorted({str(x) for x in lista})


def turni_tra(pag, da: datetime, a: datetime, tz):
    out, g = [], (da - timedelta(days=1)).date()
    while g <= a.date():
        for hhmm in orari_del_giorno(pag, g):
            h, m = map(int, hhmm.split(":"))
            t = datetime(g.year, g.month, g.day, h, m, tzinfo=tz)
            if da <= t <= a:
                out.append(t)
        g += timedelta(days=1)
    return sorted(out)


def chiave(t):
    return t.strftime("%Y-%m-%d %H:%M")


def sospeso(pag, r):
    """True se il video viene da un reel montato il cui nome inizia con un prefisso in `sospesi` (pagina.yaml):
    resta in coda ma non si pubblica finché il prefisso non viene tolto (es. prodotto in attesa del fornitore)."""
    pref = [str(x) for x in (pag.get("sospesi") or [])]
    stem = Path(r.get("origine", "")).stem
    return any(stem.startswith(x) for x in pref)


def prossimo_video(nome, coda, st):
    usati = set(st["usati"]) | set(st.get("scartati", {}))
    pag = cfg_pagina(nome)
    for r in coda:
        if r["id"] not in usati and not sospeso(pag, r) and (PAGINE / nome / "coda" / r["file"]).exists():
            return r
    return None


def reel_di_prova(pag, k):
    """Strategia del trial reel per il turno k (es. "2026-12-05 09:45"), oppure None = reel normale.
    In pagina.yaml:  trial: {attivo: true, orari: ["09:45", "14:45"], graduazione: SS_PERFORMANCE}
    graduazione: SS_PERFORMANCE (Instagram lo passa ai follower se va bene) | MANUAL (lo decidi tu dall'app)."""
    t = pag.get("trial") or {}
    if not t.get("attivo") or not k:
        return None
    orari = t.get("orari", "tutti")
    if orari != "tutti" and k[-5:] not in {str(x) for x in orari}:
        return None
    g = str(t.get("graduazione", "SS_PERFORMANCE")).upper()
    if g not in ("SS_PERFORMANCE", "MANUAL"):
        raise ValueError(f"trial.graduazione non valida: {g}")
    return g


def scegli_luogo(pag, st):
    """Luogo del Reel Instagram, a rotazione fra le città di `luoghi:` in pagina.yaml ([{nome, id}, ...]).
    `luoghi_ogni: 2` = un reel sì e uno no, così le statistiche dicono se il luogo serve. Senza `luoghi` non fa nulla."""
    citta = pag.get("luoghi") or []
    if not citta:
        return None
    n, ogni = int(st.get("luoghi_n", 0)), max(1, int(pag.get("luoghi_ogni", 1)))
    return citta[(n // ogni) % len(citta)] if n % ogni == 0 else None


# ================================================================ esecuzione
def pubblica_video(meta, pag, nome, r, st, prova, k=None):
    video = PAGINE / nome / "coda" / r["file"]
    if video.is_dir():
        return pubblica_carosello(meta, pag, nome, r, prova)
    if su_facebook(pag):
        return pubblica_video_fb(meta, pag, r, video, prova)
    durata = float(r.get("durata") or 0)
    audio, info, aid = None, "audio disattivato", r.get("audio_id") or None
    a = pag.get("audio") or {}
    if a.get("attivo", True) and not aid:
        audio, info = scegli_audio(meta, pag, durata, st, r.get("ricerca_audio") or None)
        if audio is None and not a.get("pubblica_senza_audio", False):
            raise ErroreAPI(f"nessun audio adatto ({info})", temporaneo=True)
        aid = audio and str(audio.get("audio_id") or audio.get("id"))
    cfg_audio = {"audio_id": str(aid), "audio_volume": int(a.get("volume_audio", 100)),
                 "video_volume": int(a.get("volume_video", 1))} if aid else None
    descr = descrivi_audio(audio) if audio else (aid or (f"inserito: {r['audio_file']}" if r.get("audio_file") else "-"))
    grad = reel_di_prova(pag, k)
    luogo = scegli_luogo(pag, st)
    print(f"   {r['id']} ({r['file']}) | audio: {descr} [{info}]" + (f" | TRIAL {grad}" if grad else "")
          + (f" | luogo: {luogo['nome']}" if luogo else ""))
    if prova:
        return {"esito": "prova", "id": r["id"], "audio": descr}
    opz = dict(share_to_feed=pag.get("anche_nel_feed", True), prova_grad=grad, ai=bool(pag.get("contenuto_ai")))
    try:
        cid = meta.crea_container(pag["ig_user_id"], r.get("caption", ""), cfg_audio,
                                  **opz, **({"location_id": luogo["id"]} if luogo else {}))
    except ErroreAPI as e:
        if not luogo or e.temporaneo:
            raise
        print(f"   ⚠ luogo {luogo['nome']} rifiutato, pubblico senza: {e}")
        luogo = None
        cid = meta.crea_container(pag["ig_user_id"], r.get("caption", ""), cfg_audio, **opz)
    # "ProcessingFailedError" al caricamento è un rifiuto casuale di Instagram (stessi video, stesso formato, altre volte
    # passano): si riprova subito con un contenitore nuovo. Il 30/12/2026 aveva bruciato 13 reel di Ricciolina.
    for tentativo in range(3):
        try:
            meta.carica_file(cid, str(video))
            break
        except ErroreAPI as e:
            if "ProcessingFailedError" not in str(e) or tentativo == 2:
                raise
            print(f"   ↻ caricamento rifiutato da Instagram, riprovo ({tentativo + 2}/3)")
            time.sleep(20 * (tentativo + 1))
            cid = meta.crea_container(pag["ig_user_id"], r.get("caption", ""), cfg_audio,
                                      **opz, **({"location_id": luogo["id"]} if luogo else {}))
    meta.aspetta_pronto(cid)
    media_id = meta.pubblica(pag["ig_user_id"], cid)
    link = ""
    try:
        link = meta.get(media_id, fields="permalink").get("permalink", "")
    except ErroreAPI:
        pass
    if aid:
        st["audio_usati"] = (st["audio_usati"] + [str(aid)])[-200:]
    if pag.get("luoghi"):
        st["luoghi_n"] = int(st.get("luoghi_n", 0)) + 1
    return {"esito": "pubblicato", "id": r["id"], "file": r["file"], "media_id": media_id,
            "link": link, "audio": descr, "audio_id": aid, "audio_file": r.get("audio_file", ""), **({"trial": grad} if grad else {}),
            **({"luogo": luogo["nome"]} if luogo else {})}


# ---------------------------------------------------------------- caroselli
# Un carosello in coda è una CARTELLA di .jpg (01.jpg, 02.jpg, ...) al posto del file .mp4.
def foto_carosello(nome, r):
    return sorted((PAGINE / nome / "coda" / r["file"]).glob("*.jpg"))


def url_pubblico(p):
    """Per le foto Instagram vuole un indirizzo pubblico: uso il file già salvato su main (il repo è pubblico)."""
    repo = os.environ.get("GITHUB_REPOSITORY", "yassineben2004-droid/auto-edit-post")
    return f"https://raw.githubusercontent.com/{repo}/main/{Path(p).resolve().relative_to(BASE.resolve()).as_posix()}"


def pubblica_carosello(meta, pag, nome, r, prova):
    foto = foto_carosello(nome, r)
    print(f"   {r['id']} | carosello di {len(foto)} foto" + (" | Facebook" if su_facebook(pag) else ""))
    if not 2 <= len(foto) <= 10:
        raise ErroreAPI(f"un carosello vuole da 2 a 10 foto .jpg, qui sono {len(foto)}")
    if prova:
        return {"esito": "prova", "id": r["id"], "audio": "-"}
    base = {"esito": "pubblicato", "id": r["id"], "file": r["file"], "tipo": "carosello", "audio": "-",
            "audio_id": None, "audio_file": ""}
    if su_facebook(pag):
        pid = meta.pubblica_foto_fb(pag["fb_page_id"], foto, r.get("caption", ""))
        return {**base, "media_id": pid, "link": f"https://www.facebook.com/{pid}", "piattaforma": "facebook"}
    media_id = meta.pubblica_carosello(pag["ig_user_id"], [url_pubblico(p) for p in foto], r.get("caption", ""))
    link = ""
    try:
        link = meta.get(media_id, fields="permalink").get("permalink", "")
    except ErroreAPI:
        pass
    return {**base, "media_id": media_id, "link": link}


def _elimina(p):
    """Toglie dalla coda un file video o la cartella di un carosello."""
    if p.is_dir():
        shutil.rmtree(p, ignore_errors=True)
    else:
        p.unlink(missing_ok=True)


def aggiungi_carosello(nome, cartella, caption_file, dopo=None):
    """Mette in coda un carosello: foto (.jpg/.png) in ordine di nome e caption da un file di testo.
    dopo = id della riga dopo cui inserirlo (senza: in fondo; "inizio": per primo)."""
    pag, coda = cfg_pagina(nome), leggi_coda(nome)
    foto = sorted((p for p in Path(cartella).iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png")),
                  key=lambda p: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", p.name)])   # 2 prima di 10
    if not 2 <= len(foto) <= 10:
        sys.exit(f"un carosello vuole da 2 a 10 foto, qui sono {len(foto)}")
    ids = [r["id"] for r in coda]
    if dopo and dopo != "inizio" and dopo not in ids:
        sys.exit(f"id {dopo} non presente nella coda di {nome}")
    pid = f"{nome}-{max([int(i.rsplit('-', 1)[-1]) for i in ids] or [0]) + 1:05d}"
    dst = PAGINE / nome / "coda" / pid
    dst.mkdir(parents=True, exist_ok=False)
    for i, p in enumerate(foto, 1):
        # massimo 1080 px di larghezza; Instagram accetta da 4:5 a 1.91:1, il resto si completa con un bordo bianco
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(p), "-frames:v", "1", "-vf",
                        "scale='min(1080,iw)':-2,pad='max(iw,ceil(ih*4/5/2)*2)':'max(ih,ceil(iw/1.91/2)*2)':(ow-iw)/2:(oh-ih)/2:white",
                        "-pix_fmt", "yuvj420p", "-q:v", "2", str(dst / f"{i:02d}.jpg")], check=True)
    riga = {"id": pid, "file": pid, "durata": "0", "caption": Path(caption_file).read_text(encoding="utf-8").strip(),
            "ricerca_audio": "", "audio_id": "", "origine": str(cartella), "aggiunto": date.today().isoformat()}
    pos = 0 if dopo == "inizio" else ids.index(dopo) + 1 if dopo else len(coda)
    coda.insert(pos, riga)
    scrivi_coda(nome, coda)
    print(f"+ {pid}: carosello di {len(foto)} foto in coda di {pag['nome']}, posizione {pos + 1}")
    pannello(stampa=False)


def controlla_carosello(nome, cartella):
    """Fa scaricare a Instagram le foto di un carosello già salvate su main, SENZA pubblicare nulla."""
    pag = cfg_pagina(nome)
    meta = Meta(token_per(pag), cfg_generale()["api_version"])
    foto = sorted((BASE / cartella).glob("*.jpg"))[:10]
    meta.prepara_carosello(pag["ig_user_id"], [url_pubblico(p) for p in foto], "prova")
    print(f"✅ Instagram accetta il carosello di {len(foto)} foto (non pubblicato)")


def pubblica_video_fb(meta, pag, r, video, prova):
    """Reel sulla Pagina Facebook. L'audio è quello già inserito nel video (metti-audio):
    da API Facebook non si può agganciare la musica di tendenza."""
    descr = f"inserito: {r['audio_file']}" if r.get("audio_file") else "audio originale del video"
    print(f"   {r['id']} ({r['file']}) | Facebook Reel | audio: {descr}")
    if prova:
        meta.token_pagina(pag["fb_page_id"])   # in prova controllo almeno che il token della Pagina si ottenga
        return {"esito": "prova", "id": r["id"], "audio": descr}
    vid, stato_fb = meta.pubblica_reel_fb(pag["fb_page_id"], str(video), r.get("caption", ""), ai=bool(pag.get("contenuto_ai")))
    return {"esito": "pubblicato", "id": r["id"], "file": r["file"], "media_id": vid,
            "link": f"https://www.facebook.com/reel/{vid}", "audio": descr, "audio_id": None,
            "audio_file": r.get("audio_file", ""), "piattaforma": "facebook", "stato_fb": stato_fb}


def anche_su_facebook(meta, pag, r, k, ris):
    """Pagine Instagram con `facebook:` in pagina.yaml: lo stesso reel esce anche sulla Pagina Facebook collegata,
    ma solo agli orari in facebook.orari (es. 4 su 10). Un errore Facebook non tocca il post Instagram."""
    fb = pag.get("facebook") or {}
    if ris.get("trial"):  # un trial reel resta una prova: non va anche su Facebook
        return
    if su_facebook(pag) or not fb.get("attivo") or str(fb.get("fb_page_id", "DA_")).startswith("DA_"):
        return
    orari = fb.get("orari", "tutti")
    if orari != "tutti" and k[-5:] not in {str(x) for x in orari}:
        return
    video = PAGINE / pag["_slug"] / "coda" / r["file"]
    if video.is_dir():
        try:
            pid = meta.pubblica_foto_fb(str(fb["fb_page_id"]), foto_carosello(pag["_slug"], r), r.get("caption", ""))
            ris["fb_link"], ris["fb_stato"] = f"https://www.facebook.com/{pid}", "pubblicato"
            print(f"   ✅ anche su Facebook: {ris['fb_link']}")
        except Exception as e:  # noqa: BLE001
            ris["fb_errore"] = str(e)[:300]
            print(f"   ⚠ Facebook non riuscito (Instagram ok): {e}")
        return
    try:
        vid, stato_fb = meta.pubblica_reel_fb(str(fb["fb_page_id"]), str(video), r.get("caption", ""), ai=bool(pag.get("contenuto_ai")))
        ris["fb_link"] = f"https://www.facebook.com/reel/{vid}"
        ris["fb_stato"] = stato_fb
        print(f"   ✅ anche su Facebook: {ris['fb_link']} ({stato_fb})")
    except Exception as e:  # noqa: BLE001
        ris["fb_errore"] = str(e)[:300]
        print(f"   ⚠ Facebook non riuscito (Instagram ok): {e}")


def _git(*a):
    return subprocess.run(["git", *a], cwd=BASE, capture_output=True, text=True)


def salva_pubblicazioni(tentativi=10):
    """Dentro GitHub Actions salva subito stato e video tolti, ripartendo ogni volta dall'ultima main.
    Il passo "Salva stato" del workflow fa un git pull --rebase lento: se intanto qualcun altro caricava sul repo
    il push veniva rifiutato, lo stato andava perso e il bot ripubblicava gli stessi reel (28/12/2026)."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    try:
        righe = _git("status", "--porcelain", "-z", "--untracked-files=all", "--", "pagine", "clip_montate", "PANNELLO.md").stdout.split("\0")
        # coda.csv la cambiano solo le sessioni: mai riscriverla da qui, si perderebbero i reel appena aggiunti
        file = [r[3:] for r in righe if r and not r.endswith("coda.csv")]
        if not file:
            return
        _git("config", "user.name", "auto-edit-post")
        _git("config", "user.email", "auto-edit-post@users.noreply.github.com")
        for i in range(tentativi):
            if _git("fetch", "-q", "--depth=1", "origin", "main").returncode:
                time.sleep(3)
                continue
            _git("reset", "-q", "--mixed", "FETCH_HEAD")      # i file cambiati qui restano su disco
            tracciati = set(_git("ls-files", "-z").stdout.split("\0"))
            vivi = [f for f in file if f in tracciati or (BASE / f).exists()]
            _git("add", "-A", "-f", "--", *vivi)
            if _git("diff", "--cached", "--quiet").returncode == 0:
                return
            _git("commit", "-q", "-m", f"pubblicazioni {datetime.now(ZoneInfo('UTC')):%Y-%m-%d %H:%M}")
            p = _git("push", "-q", "origin", "HEAD:main")
            if p.returncode == 0:
                _git("reset", "-q", "--hard", "HEAD")         # il passo "Salva stato" non trova altro da fare
                print("💾 stato salvato su GitHub")
                return
            print(f"   push rifiutato, riprovo ({i + 1}): {p.stderr.strip()[:120]}")
            time.sleep(1 + i)
        # file cambiati da altri nel frattempo: si riportano su disco, così il passo dopo non li annulla
        altri = [f for f in _git("diff", "--name-only", "-z").stdout.split("\0") if f and f not in file]
        for i in range(0, len(altri), 200):
            _git("checkout", "--", *altri[i:i + 200])
        print("⚠ salvataggio diretto non riuscito: ci pensa il passo Salva stato del workflow")
    except Exception as e:  # noqa: BLE001 — il salvataggio non deve mai fermare il bot
        print(f"⚠ salvataggio diretto non riuscito: {str(e)[:200]}")


def esegui(prova=False, adesso=None):
    g = cfg_generale()
    tz = ZoneInfo(g["fuso_orario"])
    adesso = adesso or datetime.now(tz)
    for nome in elenco_pagine():
        pag = cfg_pagina(nome)
        if not pag["attiva"]:
            continue
        st = leggi_stato(nome)
        if not st.get("dal"):
            st["dal"] = adesso.isoformat(timespec="minutes")   # i turni prima dell'attivazione non contano
        inizio = max(datetime.fromisoformat(st["dal"]), adesso - timedelta(days=2))
        if pag.get("inizia_dal"):  # turni automatici solo da questa data (es. per partire "da domani")
            inizio = max(inizio, datetime.fromisoformat(str(pag["inizia_dal"])).replace(tzinfo=tz))
        finestra = timedelta(minutes=int(pag.get("finestra_minuti", g["finestra_minuti"])))
        turni = [t for t in turni_tra(pag, inizio, adesso, tz) if chiave(t) not in st["turni"]]
        # turni troppo vecchi → mancati
        for t in [t for t in turni if adesso - t > finestra]:
            st["turni"][chiave(t)] = {"esito": "mancato",
                                      "motivo": "; ".join(e["errore"][:120] for e in st["errori"].get(chiave(t), [])[-1:])
                                      or "nessuna esecuzione in tempo"}
            print(f"[{nome}] turno {chiave(t)} mancato")
        validi = [t for t in turni if adesso - t <= finestra]
        n_max = max(1, int(g["max_per_esecuzione"]))
        # più turni arretrati insieme: esce solo il più recente, gli altri sono mancati (niente Reel attaccati)
        for t in validi[:-n_max]:
            st["turni"][chiave(t)] = {"esito": "mancato", "motivo": "più turni arretrati: pubblicato solo il più recente"}
            print(f"[{nome}] turno {chiave(t)} mancato (accorpato al successivo)")
        da_fare = validi[-n_max:]
        if not da_fare:
            scrivi_stato(nome, st)
            continue
        coda = leggi_coda(nome)
        token = token_per(pag)
        meta = Meta(token, g["api_version"]) if token else None
        for t in da_fare:
            k = chiave(t)
            r = prossimo_video(nome, coda, st)
            print(f"[{nome}] turno {k}")
            if r is None:
                st["turni"][k] = {"esito": "coda_vuota"}
                print("   ⚠ coda vuota: nessun video da pubblicare")
                continue
            if meta is None:
                st["errori"].setdefault(k, []).append({"errore": f"manca il token {pag['token_env']}", "temporaneo": True})
                print(f"   ❌ manca il token ({pag['token_env']})")
                continue
            try:
                ris = pubblica_video(meta, pag, nome, r, st, prova, k)
                if prova:
                    continue
                ris["ora"] = datetime.now(tz).isoformat(timespec="minutes")
                print(f"   ✅ pubblicato: {ris['link'] or ris['media_id']}")
                anche_su_facebook(meta, pag, r, k, ris)
                st["turni"][k] = ris
                st["usati"].append(r["id"])
                st["errori"].pop(k, None)
                if pag.get("elimina_dopo", True):
                    _elimina(PAGINE / nome / "coda" / r["file"])
                    togli_montato(r, st)
            except Exception as e:  # noqa: BLE001 — qualsiasi errore va registrato, non deve fermare le altre pagine
                temp = getattr(e, "temporaneo", False) or e.__class__.__module__.startswith("requests")
                # permessi/token/limiti di Meta NON sono colpa del video: non lo scarto (prima bruciava la coda)
                temp = temp or bool(re.search(r'"code": (4|10|17|32|190|200|613|80004)\b', str(e)))
                # caricamento rifiutato: il video si scarta solo dopo 3 esecuzioni diverse andate male
                if "ProcessingFailedError" in str(e):
                    temp = sum(x.get("video") == r["id"] and "ProcessingFailedError" in x.get("errore", "")
                               for l in st["errori"].values() for x in l) < 2
                st["errori"].setdefault(k, []).append({"quando": datetime.now(tz).isoformat(timespec="minutes"),
                                                       "video": r["id"], "errore": str(e)[:500], "temporaneo": temp})
                st["errori"][k] = st["errori"][k][-10:]
                print(f"   ❌ {'(riprovo al prossimo controllo) ' if temp else ''}{e}")
                if not temp:
                    # problema del VIDEO (es. elaborazione fallita): lo scarto, il turno userà il successivo
                    st.setdefault("scartati", {})[r["id"]] = str(e)[:300]
        scrivi_stato(nome, st)
    if not prova:
        salva_pubblicazioni()          # prima dei lavori lenti: i reel usciti non devono mai andare persi
        # risposte automatiche ai commenti con la parola chiave (DM col link): mai bloccanti
        try:
            import risposte
            risposte.rispondi(sys.modules[__name__])
        except Exception as e:  # noqa: BLE001
            print(f"risposte automatiche non riuscite: {str(e)[:200]}")
        # scout virale dei competitor, una volta al giorno: mai bloccante
        try:
            import scout
            scout.una_volta_al_giorno(sys.modules[__name__])
        except Exception as e:  # noqa: BLE001
            print(f"scout non riuscito: {str(e)[:200]}")
        # audio di tendenza dal catalogo ufficiale di Instagram, una volta al giorno: mai bloccante
        try:
            import tendenze_audio
            tendenze_audio.una_volta_al_giorno(sys.modules[__name__])
        except Exception as e:  # noqa: BLE001
            print(f"tendenze audio non riuscite: {type(e).__name__}")
        # agente ricerca prodotto (Meta Ad Library), una volta al giorno: mai bloccante
        try:
            import ricerca
            ricerca.una_volta_al_giorno(sys.modules[__name__])
        except Exception as e:  # noqa: BLE001
            print(f"ricerca non riuscita: {str(e)[:200]}")
        # agente validazione (kill / store / scala), una volta al giorno: mai bloccante
        try:
            import validazione
            validazione.una_volta_al_giorno(sys.modules[__name__])
        except Exception as e:  # noqa: BLE001
            print(f"validazione non riuscita: {str(e)[:200]}")
        # radar prodotti (squadra della Ricerca), un giro ogni 3 ore: mai bloccante
        try:
            import radar
            radar.forse(sys.modules[__name__])
        except Exception as e:  # noqa: BLE001
            print(f"radar non riuscito: {str(e)[:200]}")
        # radar Creative Center (hashtag di tendenza TikTok ufficiali), una volta al giorno: mai bloccante
        try:
            import creative_center
            creative_center.una_volta_al_giorno(sys.modules[__name__])
        except Exception as e:  # noqa: BLE001
            print(f"creative_center non riuscito: {str(e)[:200]}")
        # burner scroll (Esplora di un account burner loggato), una volta al giorno: mai bloccante, si salta senza secret
        try:
            import burner
            burner.una_volta_al_giorno(sys.modules[__name__])
        except Exception as e:  # noqa: BLE001
            print(f"burner non riuscito: {str(e)[:200]}")
        # dati dell'app Ufficio (pijamamania.it/ufficio): veloce, scrive solo se è cambiato qualcosa
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("ufficio_dati", BASE / "ufficio" / "dati.py")
            mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
            mod.scrivi()
        except Exception as e:  # noqa: BLE001
            print(f"dati ufficio non riusciti: {str(e)[:200]}")
    pannello(stampa=False)
    if not prova:
        salva_pubblicazioni()


def subito(nome, prova=False):
    """Pubblica ADESSO il prossimo video della coda (fuori dagli orari)."""
    g = cfg_generale()
    tz = ZoneInfo(g["fuso_orario"])
    pag, st, coda = cfg_pagina(nome), leggi_stato(nome), leggi_coda(nome)
    adesso = datetime.now(tz)
    st["dal"] = st.get("dal") or adesso.isoformat(timespec="minutes")
    r = prossimo_video(nome, coda, st)
    if r is None:
        print(f"[{nome}] coda vuota: niente da pubblicare")
        return 1
    token = token_per(pag)
    if not token:
        print(f"[{nome}] manca il token ({pag['token_env']})")
        return 1
    k = f"{adesso:%Y-%m-%d %H:%M} (subito)"
    print(f"[{nome}] pubblicazione immediata")
    meta = Meta(token, g["api_version"])
    if str(pag.get("ig_user_id")) == "DA_INSERIRE":   # pagina nuova: prendo l'Instagram collegato alla Pagina Facebook
        fb = str((pag.get("facebook") or {}).get("fb_page_id") or "")
        ig = (meta.get(fb, fields="instagram_business_account{id,username}").get("instagram_business_account") or {}) if fb.isdigit() else {}
        if not ig.get("id"):
            print(f"[{nome}] nessun Instagram collegato alla Pagina Facebook {fb}: non pubblico niente")
            return 1
        pag["ig_user_id"] = str(ig["id"])
        print(f"[{nome}] Instagram trovato: @{ig.get('username')} ({ig['id']})")
    try:
        ris = pubblica_video(meta, pag, nome, r, st, prova)
        if prova:
            return 0
        ris["ora"] = datetime.now(tz).isoformat(timespec="minutes")
        anche_su_facebook(meta, pag, r, k, ris)   # anche "subito" esce sulla Pagina Facebook (come i turni normali)
        st["turni"][k] = ris
        st["usati"].append(r["id"])
        print(f"   ✅ pubblicato: {ris['link'] or ris['media_id']}")
        if pag.get("elimina_dopo", True):
            _elimina(PAGINE / nome / "coda" / r["file"])
            togli_montato(r, st)
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"   ❌ {e}")
        st["errori"].setdefault(k, []).append({"quando": adesso.isoformat(timespec="minutes"), "video": r["id"],
                                               "errore": str(e)[:500], "temporaneo": getattr(e, "temporaneo", False)})
        if not getattr(e, "temporaneo", False) and "elaborazione" in str(e):
            st.setdefault("scartati", {})[r["id"]] = str(e)[:300]
        return 1
    finally:
        scrivi_stato(nome, st)
        pannello(stampa=False)


# ================================================================ pannello
def pannello(stampa=True):
    g = cfg_generale()
    tz = ZoneInfo(g["fuso_orario"])
    adesso = datetime.now(tz)
    righe, avvisi = [], []
    for nome in elenco_pagine():
        pag, st, coda = cfg_pagina(nome), leggi_stato(nome), leggi_coda(nome)
        usati = set(st["usati"]) | set(st.get("scartati", {}))
        in_coda = [r for r in coda if r["id"] not in usati and not sospeso(pag, r)
                   and (PAGINE / nome / "coda" / r["file"]).exists()]
        oggi = orari_del_giorno(pag, adesso.date())
        al_giorno = len(oggi) or 1
        da = adesso
        if pag.get("inizia_dal"):
            da = max(da, datetime.fromisoformat(str(pag["inizia_dal"])).replace(tzinfo=tz))
        prossimi = [t for t in turni_tra(pag, da, da + timedelta(days=7), tz)]
        ultimi = [(k, v) for k, v in sorted(st["turni"].items())][-1:]
        settimana = [v for k, v in st["turni"].items() if k >= chiave(adesso - timedelta(days=7))]
        pubbl = sum(1 for v in settimana if v.get("esito") == "pubblicato")
        problemi = sum(1 for v in settimana if v.get("esito") in ("mancato", "coda_vuota"))
        giorni = len(in_coda) / al_giorno
        stato_txt = ("✅ attiva" if pag["attiva"] else "⏸ in pausa") + (" · FB" if su_facebook(pag) else " · IG")
        if pag["attiva"] and giorni < 2:
            avvisi.append(f"**{pag['nome']}**: coda quasi finita ({len(in_coda)} video ≈ {giorni:.1f} giorni)")
        if pag["attiva"] and su_facebook(pag) and str(pag.get("fb_page_id", "DA_")).startswith("DA_"):
            avvisi.append(f"**{pag['nome']}**: manca l'ID della Pagina Facebook (fb_page_id) in pagina.yaml")
        elif pag["attiva"] and not su_facebook(pag) and str(pag.get("ig_user_id", "")).startswith("DA_"):
            avvisi.append(f"**{pag['nome']}**: manca l'ID dell'account Instagram in pagina.yaml")
        for k, v in st["turni"].items():
            if v.get("fb_errore") and k >= chiave(adesso - timedelta(days=1)):
                avvisi.append(f"**{pag['nome']}** turno {k}: Instagram ok, Facebook NO → {v['fb_errore'][:140]}")
        for k, v in st["errori"].items():
            if v and k >= chiave(adesso - timedelta(days=1)) and k not in st["turni"]:
                avvisi.append(f"**{pag['nome']}** turno {k}: {v[-1]['errore'][:140]}")
        righe.append({
            "Pagina": pag["nome"], "Stato": stato_txt,
            "Orari oggi": ", ".join(oggi) or "-",
            "Post/giorno": len(oggi),
            "In coda": len(in_coda), "Copertura": f"{giorni:.1f} gg",
            "Prossimo": (f"{GIORNI[prossimi[0].weekday()][:3]} {prossimi[0]:%H:%M}") if prossimi and pag["attiva"] else "-",
            "Ultimo": (f"{ultimi[0][0][5:]} {'✅' if ultimi[0][1].get('esito') == 'pubblicato' else '⚠ ' + ultimi[0][1].get('esito', '')}"
                       if ultimi else "-"),
            "Ultimi 7gg": f"{pubbl} pubblicati" + (f", {problemi} saltati" if problemi else ""),
        })
    cols = list(righe[0].keys()) if righe else ["Pagina"]
    md = [f"# Pannello Auto Edit & Post\n", f"Aggiornato: {adesso:%d/%m/%Y %H:%M}\n",
          "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    md += ["| " + " | ".join(str(r[c]) for c in cols) + " |" for r in righe]
    if avvisi:
        md += ["\n## ⚠ Da guardare"] + [f"- {a}" for a in avvisi]
    else:
        md += ["\n✅ Nessun problema."]
    # ultimi post pubblicati (tutte le pagine)
    tutti = []
    for nome in elenco_pagine():
        for k, v in leggi_stato(nome)["turni"].items():
            if v.get("esito") == "pubblicato":
                tutti.append((k, cfg_pagina(nome)["nome"], v))
    if tutti:
        md += ["\n## Ultimi post", "| Quando | Pagina | Audio | Link |", "|---|---|---|---|"]
        md += [f"| {k} | {p} | {v.get('audio', '-')} | {v.get('link') or v.get('media_id')}"
               + (f" · FB: {v['fb_link']}" if v.get("fb_link") else "") + " |"
               for k, p, v in sorted(tutti, reverse=True)[:20]]
    testo = "\n".join(md) + "\n"
    (BASE / "PANNELLO.md").write_text(testo, encoding="utf-8")
    if stampa:
        print(testo)


# ================================================================ gestione pagine e coda
MODELLO_PAGINA = """# Pagina: {nome}
nome: "{nome}"
attiva: false                     # metti true quando ID e token sono pronti
ig_user_id: "DA_INSERIRE"         # ID numerico dell'account Instagram
token_env: TOKEN_META_STORE       # secret del token: TOKEN_META_STORE per gli store del profilo personale, TOKEN_META solo per PijamaMania
anche_nel_feed: true
elimina_dopo: true                # cancella il video dopo averlo pubblicato

# ORARI FISSI (ora italiana). A ogni orario esce il prossimo video della coda.
orari:
  ogni_giorno: ["08:15", "12:45", "18:30", "21:00"]
  # per giorni diversi basta aggiungere il giorno (sostituisce ogni_giorno quel giorno):
  # sabato: ["10:00", "13:00", "18:00", "21:30"]
  # domenica: ["11:00", "20:30"]

hashtag: ""                       # aggiunti in fondo a ogni caption
caption: []                       # caption a rotazione (se il video non ne ha una sua)

audio:
  attivo: true
  tipo: music                     # music | original_sound
  ricerca: []                     # vuoto = TENDENZA; es. ["natale", "christmas"]
  tra_i_primi: 5
  no_ripetere_ultimi: 10
  volume_audio: 100
  volume_video: 1
  vietati: []
  pubblica_senza_audio: false
"""


def nuova(nome, titolo):
    d = PAGINE / nome
    if (d / "pagina.yaml").exists():
        sys.exit(f"la pagina {nome} esiste già")
    (d / "coda").mkdir(parents=True, exist_ok=True)
    (d / "pagina.yaml").write_text(MODELLO_PAGINA.format(nome=titolo or nome), encoding="utf-8")
    scrivi_coda(nome, [])
    print(f"Creata pagine/{nome}/ — compila pagina.yaml (ID, orari, hashtag) e metti attiva: true")


def _durata(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True)
    return float(r.stdout.strip())


def _fps(src):
    o = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate",
                        "-of", "csv=p=0", str(src)], capture_output=True, text=True).stdout.strip().strip(",")
    n, _, d = o.partition("/")
    try:
        return float(n) / float(d or 1)
    except (ValueError, ZeroDivisionError):
        return 30.0


def _comprimi(src, dst, audio_originale=False):
    """Ricomprime per Instagram. Di norma toglie l'audio (lo inserisce poi metti-audio);
    con audio_originale=True (pagine con dialoghi/voce, es. Insegnia) tiene l'audio del video."""
    sorgente_audio = ["-map", "0:v", "-map", "0:a"] if audio_originale else \
        ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100", "-map", "0:v", "-map", "1:a", "-shortest"]
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src),
                    *sorgente_audio,
                    "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-maxrate", "8M", "-bufsize", "16M",
                    "-pix_fmt", "yuv420p", "-r", "60" if _fps(src) > 31 else "30", "-c:a", "aac", "-b:a", "192k",
                    "-movflags", "+faststart", "-map_metadata", "-1", str(dst)], check=True)


def _captions_da_testi(path):
    caps, tags, sez = [], "", None
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if re.match(r"^\[.+\]$", s):
            sez = s
        elif sez == "[post]" and s.startswith("caption:"):
            caps.append(s.split(":", 1)[1].strip())
        elif sez == "[post]" and s.startswith("hashtag:"):
            tags = s.split(":", 1)[1].strip()
    return caps, tags


def caption_cta(pag, origine):
    """Caption = CTA diretta ("Commenta SQUALO per ricevere l'offerta 🦈"), da `caption_cta` in pagina.yaml:
    una stringa per tutta la pagina, oppure {prefisso del nome clip: cta} per le pagine multi-prodotto.
    None se la pagina non ha caption_cta (si usa la rotazione di `caption`)."""
    c = pag.get("caption_cta")
    if not c:
        return None
    if isinstance(c, str):
        return c
    nome_clip = Path(str(origine)).name.lower()
    for pref in sorted(c, key=len, reverse=True):
        if pref != "altro" and nome_clip.startswith(str(pref).lower()):
            return c[pref]
    return c.get("altro")


def applica_caption_cta(nome):
    """Riscrive con la CTA la caption di tutti i video ancora in coda (gli hashtag restano)."""
    pag = cfg_pagina(nome)
    coda, n = leggi_coda(nome), 0
    for r in coda:
        cta = caption_cta(pag, r.get("origine", ""))
        if cta:
            tags = pag.get("hashtag") or ""
            vecchi = [l for l in r.get("caption", "").split("\n") if l.strip().startswith("#")]
            tags = vecchi[-1].strip() if vecchi else tags
            r["caption"] = (cta + ("\n\n" + tags if tags else "")).strip()
            n += 1
    scrivi_coda(nome, coda)
    print(f"{pag['nome']}: caption CTA su {n} video in coda")


def aggiungi(nome, cartelle, testi=None, ricerca_audio="", seed=None, quanti=None):
    if not (PAGINE / nome / "pagina.yaml").exists():
        sys.exit(f"pagina {nome} inesistente (crea con: nuova {nome})")
    pag, rng = cfg_pagina(nome), random.Random(seed)
    coda = leggi_coda(nome)
    gia = {r.get("origine") for r in coda}
    gia_nomi = {Path(str(r.get("origine") or "")).name for r in coda}
    caps, tags = list(pag.get("caption") or []), pag.get("hashtag") or ""
    for t in testi or []:
        c, h = _captions_da_testi(t)
        caps += c
        tags = tags or h
    caps = caps or [""]
    # alterna i video tra le cartelle (prodotti diversi non escono mai tutti di fila)
    pool = []
    for d in cartelle:
        v = sorted(str(p.resolve()) for p in ([Path(d)] if Path(d).is_file() else Path(d).glob("*.mp4"))
                   if str(p.resolve()) not in gia and p.name not in gia_nomi)
        if not pag.get("ordine_fisso"):      # ordine_fisso: true → escono in ordine di nome file
            rng.shuffle(v)
        else:
            v.reverse()
        pool.append(v)
    ordine = []
    while any(pool):
        for v in pool:
            if v:
                ordine.append(v.pop())
    if quanti:
        ordine = ordine[:quanti]
    n0 = max([int(r["id"].rsplit("-", 1)[-1]) for r in coda] or [0])
    for i, src in enumerate(ordine, 1):
        pid = f"{nome}-{n0 + i:05d}"
        dst = PAGINE / nome / "coda" / f"{pid}.mp4"
        _comprimi(src, dst, audio_originale=bool(pag.get("audio_originale")))
        coda.append({"id": pid, "file": dst.name, "durata": f"{_durata(dst):.2f}",
                     "caption": ((caption_cta(pag, src) or caps[(len(coda)) % len(caps)])
                                 + ("\n\n" + tags if tags else "")).strip(),
                     "ricerca_audio": ricerca_audio, "audio_id": "", "origine": src,
                     "aggiunto": date.today().isoformat()})
        print(f"+ {pid}  {Path(src).name}  ({dst.stat().st_size / 1e6:.1f} MB)")
    scrivi_coda(nome, coda)
    print(f"\n{len(ordine)} video aggiunti alla coda di {pag['nome']}")
    pannello(stampa=False)


COMUNI = BASE / "audio_comuni"
ESTENSIONI_AUDIO = (".mp3", ".m4a", ".aac", ".wav", ".ogg", ".mp4", ".mov")


def metti_audio(nome, rifai=False, rinnova=False):
    """Inserisce un audio vero DENTRO ogni video in coda (a rotazione da pagine/<pagina>/audio/).
    Così il reel non esce mai muto, anche se Meta ignora la musica di tendenza.
    rinnova=True: i video in coda vengono rifatti dal reel montato aggiornato (clip_montate/<pagina>/, es. dopo
    aver rimontato per coprire le parti sgranate), tenendo lo stesso audio e lo stesso posto in coda."""
    if cfg_pagina(nome).get("audio_originale"):
        print(f"{nome}: audio_originale attivo, i video tengono il loro audio (niente metti-audio)")
        return
    cart = PAGINE / nome / "audio"
    tracce = sorted(p for p in cart.glob("*") if p.suffix.lower() in ESTENSIONI_AUDIO) if cart.exists() else []
    # libreria comune (audio_comuni/): valida per tutte le pagine italiane; in pagina.yaml
    # audio_inseriti: {comuni: false} per non usarla (es. pagine in inglese)
    # i brani ig_* (tendenze Instagram, non dei competitor) valgono sempre, anche con comuni: false
    if COMUNI.exists():
        comuni = (cfg_pagina(nome).get("audio_inseriti") or {}).get("comuni", True)
        propri = {t.name for t in tracce}
        tracce += sorted(p for p in COMUNI.glob("*") if p.suffix.lower() in ESTENSIONI_AUDIO and p.name not in propri
                         and (comuni or p.name.startswith("ig_")))
    if not tracce:
        sys.exit(f"nessun audio in pagine/{nome}/audio/ né in audio_comuni/ (mp3, m4a, wav o video mp4)")
    # brani natalizi fuori stagione e audio con parlato: non entrano nella rotazione (audio_comuni/etichette.yaml);
    # se una ricetta li chiede per nome restano utilizzabili
    import suoni
    tutte = tracce
    tracce = [t for t in tracce if suoni.adatto(t.name)] or tracce
    durate = {t.name: _durata(t) for t in tutte}
    # quante volte ogni brano è già uscito o è in coda su TUTTE le pagine negli ultimi 14 giorni
    rete = suoni.totale(sum(suoni.uso(), suoni.collections.Counter()))
    # pesi da pagina.yaml (audio_inseriti.pesi: {"nomefile": 3}) — peso 3 = usato 3 volte più spesso
    pesi_cfg = ((cfg_pagina(nome).get("audio_inseriti") or {}).get("pesi") or {})
    peso = {t.name: float(pesi_cfg.get(t.name, pesi_cfg.get(t.stem, 1)) or 1) for t in tutte}
    # audio fissato nella ricetta (ricette.yaml: `audio: "DfxwXrQpgSh.m4a"`) → vince sulla rotazione,
    # così ogni variante montaggio + testo + audio è decisa a mano
    audio_ricetta, a_tempo = {}, {}
    pr = PAGINE / nome / "ricette.yaml"
    if pr.exists():
        for ric in (yaml.safe_load(pr.read_text(encoding="utf-8")) or {}).get("reel", []) or []:
            if ric.get("audio"):
                audio_ricetta[ric["nome"]] = ric["audio"]
            if ric.get("a_tempo"):
                a_tempo[ric["nome"]] = tempo.inizio_canzone(ric)      # il drop cade sul primo taglio
    per_nome = {t.name: t for t in tutte} | {t.stem: t for t in tutte}
    coda = leggi_coda(nome)
    uso = {t.name: 0 for t in tutte}
    if not rifai:
        for r in coda:
            if r.get("audio_file") in uso:
                uso[r["audio_file"]] += 1
    rifatti = {}
    if rinnova:
        for r in coda:
            vid = PAGINE / nome / "coda" / r["file"]
            montato = BASE / "clip_montate" / nome / f"{Path(r.get('origine', '')).stem}.mp4"
            if vid.exists() and montato.exists():
                _comprimi(montato, vid)
                rifatti[r["id"]] = r.get("audio_file") or ""
                print(f"↻ {r['id']}  ←  {montato.name}")
    prec, fatti = None, 0
    for r in coda:
        if r.get("audio_file") and not rifai and r["id"] not in rifatti:
            prec = r["audio_file"]
            continue
        vid = PAGINE / nome / "coda" / r["file"]
        if not vid.exists():
            continue
        d = _durata(vid)
        # meno usata, mai uguale alla precedente; preferisce tracce lunghe almeno quanto il video
        cand = sorted(tracce, key=lambda t: (t.name == prec, durate[t.name] + 0.2 < d, (uso[t.name] + rete[suoni.brano(t.name)] + 1) / peso[t.name], random.random()))
        t = cand[0]
        scelto = rifatti.get(r["id"]) or audio_ricetta.get(Path(r.get("origine", "")).stem)
        if scelto:
            if scelto in per_nome:
                t = per_nome[scelto]
            else:
                print(f"⚠ {r['id']}: audio della ricetta {scelto} non trovato, uso la rotazione")
        tmp = vid.with_suffix(".tmp.mp4")
        loop = ["-stream_loop", "-1"] if durate[t.name] + 0.2 < d else []
        fade = max(d - 0.6, 0)
        nome_reel = Path(r.get("origine", "")).stem
        ss = []
        if nome_reel in a_tempo and t is per_nome.get(audio_ricetta.get(nome_reel)):
            ss = ["-ss", f"{a_tempo[nome_reel]:.3f}"]
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(vid), *loop, *ss, "-i", str(t),
                        "-map", "0:v", "-map", "1:a:0", "-t", f"{d:.3f}",
                        "-af", f"{suoni.volume(t, float(ss[1]) if ss else 0.0, d)},afade=t=in:d=0.05,afade=t=out:st={fade:.3f}:d=0.6",
                        "-c:v", "copy", *suoni.CODIFICA,
                        "-movflags", "+faststart", str(tmp)], check=True)
        tmp.replace(vid)
        r["audio_file"] = t.name
        uso[t.name] += 1
        prec = t.name
        fatti += 1
        print(f"♪ {r['id']}  ←  {t.name}")
    scrivi_coda(nome, coda)
    print(f"\n{fatti} video con audio inserito ({len(tracce)} tracce a rotazione)")


# ================================================================ sveglia (avvio puntuale ai turni)
def prossimo():
    """Stampa i secondi che mancano al prossimo turno di una pagina attiva (+1 minuto di margine).
    La sveglia (.github/workflows/sveglia.yml) dorme questo tempo e poi avvia "Pubblica Reel",
    perché gli orari di GitHub (schedule) arrivano in ritardo o vengono saltati."""
    g = cfg_generale()
    tz = ZoneInfo(g["fuso_orario"])
    adesso = datetime.now(tz)
    turni = []
    for nome in elenco_pagine():
        pag = cfg_pagina(nome)
        if not pag["attiva"]:
            continue
        turni += turni_tra(pag, adesso + timedelta(seconds=30), adesso + timedelta(days=2), tz)
    if not turni:
        print(-1)
        return
    t = min(turni)
    print(int((t - adesso).total_seconds()) + 60)
    print(f"prossimo turno: {chiave(t)}", file=sys.stderr)


# ================================================================ orari GitHub Actions
def cron():
    """Workflow GitHub che parte solo agli orari delle pagine (valido con ora solare E legale)."""
    g = cfg_generale()
    tz = ZoneInfo(g["fuso_orario"])
    orari = set()
    for nome in elenco_pagine():
        pag = cfg_pagina(nome)
        if not pag["attiva"]:
            continue
        for k, lista in (pag.get("orari") or {}).items():
            orari |= {str(x) for x in lista}
    # offset UTC dell'ora solare e legale del fuso (es. +1 e +2 per l'Italia)
    anno = date.today().year
    offsets = {int(datetime(anno, m, 15, 12, tzinfo=tz).utcoffset().total_seconds() // 60) for m in (1, 7)}
    per_minuto = {}
    for hhmm in sorted(orari):
        h, m = map(int, hhmm.split(":"))
        for off in offsets:
            tot = (h * 60 + m - off + 5) % (24 * 60)          # +5 minuti di margine dopo l'orario
            per_minuto.setdefault(tot % 60, set()).add(tot // 60)
    righe = [f'    - cron: "{mi} {",".join(map(str, sorted(hs)))} * * *"' for mi, hs in sorted(per_minuto.items())]
    wf = f"""name: Pubblica Reel
# GENERATO da `python piattaforma.py cron` — non modificare a mano: cambia gli orari in pagine/*/pagina.yaml
on:
  schedule:
{chr(10).join(righe) if righe else '    - cron: "0 3 * * *"'}
  workflow_dispatch:
    inputs:
      comando:
        description: "esegui | subito <pagina> | esegui --prova | pannello | verifica | audio <pagina> <parole>"
        required: false
        default: "esegui"

concurrency:
  group: pubblica
  cancel-in-progress: false

permissions:
  contents: write

jobs:
  pubblica:
    runs-on: ubuntu-latest
    timeout-minutes: 45
    steps:
      - uses: actions/checkout@v4
        with:
          ref: main   # SEMPRE l'ultima versione: un run in coda deve vedere lo stato salvato dal run precedente
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install -r requirements.txt
      - name: ffmpeg (solo per metti-audio / aggiungi)
        if: startsWith(github.event.inputs.comando, 'metti-audio') || startsWith(github.event.inputs.comando, 'aggiungi')
        run: sudo apt-get update -qq && sudo apt-get install -y -qq ffmpeg
      - name: Esegui
        env:
          TOKEN_META_STORE: ${{{{ secrets.TOKEN_META_STORE }}}}
          UFFICIO_CHIAVE: ${{{{ secrets.UFFICIO_CHIAVE }}}}
          APIFY_TOKEN: ${{{{ secrets.APIFY_TOKEN }}}}
          COMANDO: ${{{{ github.event.inputs.comando || 'esegui' }}}}
        run: python piattaforma.py $COMANDO
      - name: Salva stato
        if: always()
        run: |
          git config user.name "auto-edit-post"
          git config user.email "auto-edit-post@users.noreply.github.com"
          git add -A pagine PANNELLO.md
          git diff --cached --quiet || (git commit -m "pubblicazioni $(date -u +%F' '%H:%M)" && git pull --rebase && git push)
"""
    p = BASE / ".github" / "workflows" / "pubblica.yml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(wf, encoding="utf-8")
    print(f"Orari GitHub aggiornati: {len(orari)} orari distinti → {sum(len(h) for h in per_minuto.values())} avvii al giorno")
    print("\n".join(righe))


# ================================================================ servizio
def verifica():
    import builtins, io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _verifica()
    out = buf.getvalue()
    print(out)
    (PAGINE / "_verifica.txt").write_text(f"# verifica — {datetime.now().isoformat(timespec='seconds')}\n" + out, encoding="utf-8")


def _verifica():
    g = cfg_generale()
    for nome in elenco_pagine():
        pag = cfg_pagina(nome)
        tok = token_per(pag)
        if not tok:
            print(f"[{nome}] manca il token ({pag['token_env']})")
            continue
        m = Meta(tok, g["api_version"])
        if su_facebook(pag):
            try:
                info = m.get(pag["fb_page_id"], fields="name,followers_count")
                m.token_pagina(pag["fb_page_id"])
                dbg = m.get("debug_token", input_token=tok).get("data", {})
                scopes = dbg.get("scopes", [])
                manca = [p for p in ("pages_manage_posts", "pages_read_engagement", "pages_show_list") if p not in scopes]
                print(f"[{nome}] Pagina Facebook OK: {info.get('name')} ({info.get('followers_count')} follower), "
                      f"token della Pagina ottenuto")
                print(f"[{nome}] permessi: {', '.join(scopes)}"
                      + (f"  ❌ MANCANO: {', '.join(manca)}" if manca else "  ✅ pronti per i Reel Facebook"))
            except Exception as e:  # noqa: BLE001
                print(f"[{nome}] ERRORE Facebook: {e}")
            continue
        try:
            info = m.get(pag["ig_user_id"], fields="username,followers_count")
            q = m.get(f"{pag['ig_user_id']}/content_publishing_limit", fields="config,quota_usage")
            print(f"[{nome}] account OK: @{info.get('username')} ({info.get('followers_count')} follower)")
            print(f"[{nome}] quota pubblicazioni: {q}")
            try:
                dbg = m.get("debug_token", input_token=tok).get("data", {})
                scade = dbg.get("expires_at") or 0
                scade_txt = "mai" if not scade else datetime.fromtimestamp(scade).strftime("%Y-%m-%d")
                print(f"[{nome}] token {'valido' if dbg.get('is_valid') else 'NON valido'}, scade: {scade_txt}, "
                      f"permessi: {', '.join(dbg.get('scopes', []))}")
            except ErroreAPI as e:
                print(f"[{nome}] (dettagli token non disponibili: {e})")
        except Exception as e:  # noqa: BLE001
            print(f"[{nome}] ERRORE: {e}")
    luoghi()


def luoghi():
    """Convalida gli ID in `luoghi:` di ogni pagina.yaml: per ognuno crea una bozza di Reel con quel luogo, SENZA
    pubblicarla (Meta la elimina da sola dopo 24 ore). Gli ID delle città vengono da Wikidata (proprietà P1997):
    la ricerca luoghi di Meta (pages/search) è riservata alle app approvate."""
    g, visti = cfg_generale(), set()
    for nome in elenco_pagine():
        pag = cfg_pagina(nome)
        tok = token_per(pag)
        for x in (pag.get("luoghi") or []) if tok else []:
            if x["id"] in visti:
                continue
            visti.add(x["id"])
            try:
                Meta(tok, g["api_version"]).crea_container(pag["ig_user_id"], "prova luogo", None, location_id=x["id"])
                print(f"[luoghi] {x['nome']} ({x['id']}): accettato")
            except Exception as e:  # noqa: BLE001
                print(f"[luoghi] {x['nome']} ({x['id']}): RIFIUTATO {e}")


def account():
    """Elenca, per ogni token, le Pagine Facebook e gli account Instagram che può usare (per trovare ig_user_id)."""
    g = cfg_generale()
    nomi = sorted({"TOKEN_META"} | {cfg_pagina(n).get("token_env", "TOKEN_META") for n in elenco_pagine()})
    righe = [f"# account per token — {datetime.now().isoformat(timespec='seconds')}"]
    for nome_tok in nomi:
        righe.append(f"\n[{nome_tok}]")
        tok = token_per({"token_env": nome_tok})
        if not tok:
            righe.append("  secret mancante su GitHub")
            continue
        try:
            r = Meta(tok, g["api_version"]).get("me/accounts", fields="id,name,instagram_business_account{id,username}",
                                                limit=100)
        except Exception as e:  # noqa: BLE001
            righe.append(f"  ERRORE {e}")
            continue
        for p in r.get("data", []) or []:
            ig = p.get("instagram_business_account") or {}
            righe.append(f"  Pagina: {p.get('name')}  fb_page_id: {p.get('id')}  →  Instagram: @{ig.get('username', '-')}  "
                         f"ig_user_id: {ig.get('id', 'NON COLLEGATO')}")
        if not r.get("data"):
            righe.append("  nessuna Pagina assegnata a questo token")
        try:
            m = Meta(tok, g["api_version"])
            chi = m.get("me", fields="id,name")
            righe.append(f"  utente del token: {chi.get('name')} ({chi.get('id')})")
            dbg = m.get("debug_token", input_token=tok).get("data", {})
            righe.append(f"  valido: {dbg.get('is_valid')}  app: {dbg.get('application')}  tipo: {dbg.get('type')}")
            righe.append(f"  permessi: {', '.join(dbg.get('scopes', []))}")
            for gs in dbg.get("granular_scopes", []):
                righe.append(f"  {gs.get('scope')}: {gs.get('target_ids', 'tutti')}")
        except Exception as e:  # noqa: BLE001
            righe.append(f"  (dettagli token non disponibili: {e})")
    print("\n".join(righe))
    (PAGINE / "_account.txt").write_text("\n".join(righe) + "\n", encoding="utf-8")


def audio(nome, parole):
    g = cfg_generale()
    pag = cfg_pagina(nome)
    m = Meta(token_per(pag), g["api_version"])
    if "--grezzo" in parole:
        # risposta completa di Meta, per capire formato/permessi
        parole = [p for p in parole if p != "--grezzo"]
        for tipo in ("music", "original_sound"):
            for q in (parole or [None]):
                params = {"audio_type": tipo, "user_id": pag["ig_user_id"]}
                if q:
                    params["search_query"] = q
                try:
                    r = m.s.get(f"{lib_meta.GRAPH}/{m.v}/ig_audio",
                                params={**params, "access_token": m.token}, timeout=60)
                    print(f"\n== GREZZO {tipo} «{q or 'tendenza'}» → HTTP {r.status_code}")
                    print(r.text[:3000])
                except Exception as e:  # noqa: BLE001
                    print(f"== GREZZO {tipo}: errore di rete {e}")
        return
    for tipo in ("music", "original_sound"):
        for q in (parole or [None]):
            try:
                res = m.cerca_audio(pag["ig_user_id"], tipo, q)
            except Exception as e:  # noqa: BLE001
                print(f"{tipo} «{q or 'tendenza'}»: ERRORE {e}")
                continue
            print(f"\n== {tipo} — {'ricerca: ' + q if q else 'di tendenza'} ({len(res)} risultati)")
            for x in res[:25]:
                print(f"  {x.get('audio_id') or x.get('id')}  {(x.get('duration_in_ms') or 0) / 1000:5.0f}s  {descrivi_audio(x)}")


def info(nome, media_id):
    """Diagnostica di un post pubblicato: risposta grezza di Meta, salvata anche in pagine/_diagnostica.txt."""
    g = cfg_generale()
    pag = cfg_pagina(nome)
    m = Meta(token_per(pag), g["api_version"])
    righe = [f"# info {nome} {media_id} — {datetime.now().isoformat(timespec='seconds')}"]
    for campi in ("id,media_type,media_product_type,media_audio_type,permalink,timestamp,caption",
                  "id,media_type,media_product_type,permalink,timestamp",
                  "audio,music_metadata,copyright_check_information"):
        r = m.s.get(f"{lib_meta.GRAPH}/{m.v}/{media_id}",
                    params={"fields": campi, "access_token": m.token}, timeout=60)
        righe.append(f"\n== fields={campi} → HTTP {r.status_code}\n{r.text[:3000]}")
    testo = "\n".join(righe)
    print(testo)
    (BASE / "pagine" / "_diagnostica.txt").write_text(testo + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="Auto Edit & Post")
    sub = ap.add_subparsers(dest="cmd")
    e = sub.add_parser("esegui"); e.add_argument("--prova", action="store_true")
    sub.add_parser("pannello")
    sc = sub.add_parser("scout"); sc.add_argument("--profilo", help="analizza un solo profilo (username IG o tiktok:username)")
    va = sub.add_parser("validazione"); va.add_argument("--senza-invio", action="store_true"); va.add_argument("--senza-statistiche", action="store_true")
    ra = sub.add_parser("radar"); ra.add_argument("--senza-invio", action="store_true")
    rc = sub.add_parser("ricerca"); rc.add_argument("--senza-invio", action="store_true")
    n = sub.add_parser("nuova"); n.add_argument("pagina"); n.add_argument("titolo", nargs="?", default="")
    a = sub.add_parser("aggiungi"); a.add_argument("pagina"); a.add_argument("cartelle", nargs="+")
    a.add_argument("--testi", nargs="*", default=[]); a.add_argument("--ricerca-audio", default="")
    a.add_argument("--quanti", type=int); a.add_argument("--seed", type=int)
    a.add_argument("--ricarica", action="store_true", help="dopo l'aggiunta mette subito l'audio (ordine 'Ricarica la coda' dall'Ufficio)")
    ac = sub.add_parser("aggiungi-carosello"); ac.add_argument("pagina"); ac.add_argument("cartella"); ac.add_argument("caption_file")
    ac.add_argument("--dopo", help='id della riga dopo cui inserirlo, oppure "inizio" (senza: in fondo)')
    pc = sub.add_parser("prova-carosello"); pc.add_argument("pagina"); pc.add_argument("cartella")
    sub.add_parser("cron")
    sub.add_parser("prossimo")
    su = sub.add_parser("subito"); su.add_argument("pagina"); su.add_argument("--prova", action="store_true")
    sub.add_parser("verifica")
    sub.add_parser("creative_center")
    sub.add_parser("burner")
    sub.add_parser("account")
    au = sub.add_parser("audio"); au.add_argument("pagina"); au.add_argument("parole", nargs="*")
    au.add_argument("--grezzo", action="store_true", help="mostra la risposta completa di Meta")
    ma = sub.add_parser("metti-audio"); ma.add_argument("pagina"); ma.add_argument("--rifai", action="store_true")
    ma.add_argument("--rinnova", action="store_true", help="rifà i video in coda dal reel montato aggiornato")
    inf = sub.add_parser("info"); inf.add_argument("pagina"); inf.add_argument("media_id")
    ri = sub.add_parser("rispondi"); ri.add_argument("pagine", nargs="*"); ri.add_argument("--prova", action="store_true")
    sta = sub.add_parser("statistiche"); sta.add_argument("pagine", nargs="*"); sta.add_argument("--giorni", type=int, default=7)
    x = ap.parse_args()
    if x.cmd == "esegui":
        esegui(prova=x.prova)
    elif x.cmd == "pannello":
        pannello()
    elif x.cmd == "scout":
        import scout
        scout.profilo(sys.modules[__name__], x.profilo) if x.profilo else scout.scout(sys.modules[__name__])
    elif x.cmd == "validazione":
        import validazione
        validazione.validazione(sys.modules[__name__], invia=not x.senza_invio, aggiorna_statistiche=not x.senza_statistiche)
    elif x.cmd == "radar":
        import radar
        radar.radar(sys.modules[__name__], invia=not x.senza_invio)
    elif x.cmd == "creative_center":
        import creative_center
        creative_center.creative_center(sys.modules[__name__])
    elif x.cmd == "burner":
        import burner
        burner.burner(sys.modules[__name__])
    elif x.cmd == "ricerca":
        import ricerca
        ricerca.ricerca(sys.modules[__name__], invia=not x.senza_invio)
    elif x.cmd == "nuova":
        nuova(x.pagina, x.titolo)
    elif x.cmd == "aggiungi":
        aggiungi(x.pagina, x.cartelle, x.testi, x.ricerca_audio, x.seed, x.quanti)
        if x.ricarica:
            metti_audio(x.pagina)
    elif x.cmd == "aggiungi-carosello":
        aggiungi_carosello(x.pagina, x.cartella, x.caption_file, x.dopo)
    elif x.cmd == "prova-carosello":
        controlla_carosello(x.pagina, x.cartella)
    elif x.cmd == "subito":
        sys.exit(subito(x.pagina, x.prova))
    elif x.cmd == "cron":
        cron()
    elif x.cmd == "prossimo":
        prossimo()
    elif x.cmd == "account":
        account()
    elif x.cmd == "verifica":
        verifica()
    elif x.cmd == "metti-audio":
        metti_audio(x.pagina, x.rifai, x.rinnova)
    elif x.cmd == "info":
        info(x.pagina, x.media_id)
    elif x.cmd == "statistiche":
        import statistiche as S
        S.statistiche(sys.modules[__name__], x.pagine or None, x.giorni)
    elif x.cmd == "rispondi":
        import risposte
        risposte.rispondi(sys.modules[__name__], x.pagine or None, x.prova)
    elif x.cmd == "audio":
        audio(x.pagina, x.parole + (["--grezzo"] if x.grezzo else []))
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
