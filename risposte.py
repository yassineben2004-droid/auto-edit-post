"""Risposta automatica ai commenti con la parola chiave ("Commenta PIEDI…").

Chi commenta la parola riceve SOLO una risposta pubblica sotto il suo commento (niente DM, dal 03/12/2026),
che gli dice di trovare il sito nella descrizione del profilo o cercando il dominio sul web.
Funziona su Instagram e sui Reel delle Pagine Facebook. Gira alla fine di ogni `esegui`
e a mano con:  python piattaforma.py rispondi [pagina ...] [--prova]

Configurazione in pagine/<pagina>/pagina.yaml:

  risposte:
    attivo: true
    sito: "soleostore.eu"       # senza sito la pagina viene saltata
    testi: ["... {sito} ..."]   # facoltativo, se manca usa TESTI

Le parole chiave si prendono da caption_cta, più eventuali risposte.parole_extra: [TURNO].

PERMESSI DEL TOKEN: instagram_manage_comments (Instagram); pages_read_user_content e pages_manage_engagement (Facebook).
"""
import json, random, re
from datetime import datetime, timedelta, timezone

from lib_meta import ErroreAPI, Meta

GIORNI_MAX = 7          # rispondo solo ai commenti degli ultimi 7 giorni
MAX_PER_GIRO = 30       # risposte per pagina a ogni giro, per non sembrare spam
MAX_TENTATIVI = 3       # errori non di permesso sullo stesso commento → poi lo lascio stare
ERRORI_PERMESSO = (3, 10, 200, 230, 190)  # permessi mancanti: inutile insistere in questo giro
TESTI = [
    "Trovi il sito nella descrizione del profilo, oppure cerca sul web \"{sito}\" 😊",
    "Il sito è nella descrizione del nostro profilo ✨ oppure cerca \"{sito}\" sul web",
    "Cerca \"{sito}\" sul web, o apri il link nella descrizione del profilo 🎁",
]


def _parole_prodotti(pag):
    """{PAROLA: prefisso} dalle caption_cta della pagina."""
    c = pag.get("caption_cta") or {}
    voci = {"altro": c} if isinstance(c, str) else dict(c)
    out = {}
    for pref, testo in voci.items():
        for p in re.findall(r"[Cc]ommenta\s+[\"“«]?([A-ZÀ-Ü]{3,})", str(testo)):
            out.setdefault(p.upper(), str(pref))
    return out


def _trova_parola(testo, parole):
    t = (testo or "").upper()
    for p in sorted(parole, key=len, reverse=True):
        if re.search(rf"(?<![A-ZÀ-Ü]){re.escape(p)}(?![A-ZÀ-Ü])", t):
            return p
    return None


def _pagina_fb_di(m, pag):
    """ID della Pagina Facebook che regge l'account (le risposte private passano sempre dalla Pagina)."""
    fb = pag.get("facebook") or {}
    if pag.get("fb_page_id"):
        return str(pag["fb_page_id"])
    if fb.get("fb_page_id") and not str(fb["fb_page_id"]).startswith("DA_"):
        return str(fb["fb_page_id"])
    ig = str(pag.get("ig_user_id") or "")
    try:
        for p in m.get("me/accounts", fields="id,instagram_business_account", limit=100).get("data", []):
            if str((p.get("instagram_business_account") or {}).get("id")) == ig:
                return str(p["id"])
    except ErroreAPI:
        pass
    return ""


def _recenti(st, limite):
    """(piattaforma, id) dei reel pubblicati negli ultimi GIORNI_MAX giorni: IG e/o Facebook."""
    out = []
    for k, t in st.get("turni", {}).items():
        if not isinstance(t, dict) or t.get("esito") != "pubblicato" or not t.get("media_id"):
            continue
        try:
            if datetime.fromisoformat(k[:16].replace(" ", "T")) < limite:
                continue
        except ValueError:
            continue
        if t.get("piattaforma") == "facebook":
            out.append(("fb", str(t["media_id"])))
        else:
            out.append(("ig", str(t["media_id"])))
            vid = re.search(r"/reel/(\d+)|facebook\.com/(\d+_\d+)", str(t.get("fb_link") or ""))
            if vid:
                out.append(("fb", vid.group(1) or vid.group(2)))
    return out


def _quando(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00").replace("+0000", "+00:00"))
    except ValueError:
        return None


def _commenti(m, mp, piatt, mid):
    """Commenti di un reel come dict uniformi: id, testo, nome, autore, quando."""
    out = []
    if piatt == "ig":
        r = m.get(f"{mid}/comments", fields="id,text,username,timestamp", limit=100)
        for c in r.get("data", []):
            out.append({"id": c["id"], "testo": c.get("text", ""), "nome": c.get("username", ""),
                        "autore": c.get("username", ""), "quando": _quando(c.get("timestamp"))})
    else:
        r = mp.get(f"{mid}/comments", fields="id,message,from,created_time", limit=100, filter="stream")
        for c in r.get("data", []):
            fr = c.get("from") or {}
            out.append({"id": c["id"], "testo": c.get("message", ""), "nome": (fr.get("name") or "").split(" ")[0],
                        "autore": str(fr.get("id", "")), "quando": _quando(c.get("created_time"))})
    return out


def _codice(e):
    m = re.search(r'"code":\s*(\d+)', str(e))
    return int(m.group(1)) if m else None


def rispondi_pagina(P, nome, prova=False, rng=random):
    pag = P.cfg_pagina(nome)
    cfg = pag.get("risposte") or {}
    if not pag.get("attiva") or not cfg.get("attivo"):
        return
    sito = str(cfg.get("sito") or "").strip()
    parole = _parole_prodotti(pag)
    for p in cfg.get("parole_extra") or []:
        parole[str(p).upper()] = "altro"
    if not sito or not parole:
        print(f"[{nome}] risposte: manca risposte.sito o la parola chiave → salto")
        return
    g = P.cfg_generale()
    token = P.token_per(pag)
    if not token:
        print(f"[{nome}] risposte: manca il token {pag['token_env']}")
        return
    m = Meta(token, g["api_version"])
    page_id = _pagina_fb_di(m, pag)
    mp = None
    if page_id:
        try:
            mp = Meta(m.token_pagina(page_id), g["api_version"])
        except ErroreAPI as e:
            print(f"[{nome}] risposte: niente accesso alla Pagina Facebook — {str(e)[:120]}")
    io = {page_id} if page_id else set()
    if pag.get("ig_user_id"):
        try:
            io.add(m.get(str(pag["ig_user_id"]), fields="username").get("username", ""))
        except ErroreAPI:
            pass

    st = P.leggi_stato(nome)
    fatti = st.setdefault("risposte", {})      # comment_id → {esito, quando, ...}
    adesso = datetime.now(timezone.utc)
    limite_reel = datetime.now() - timedelta(days=GIORNI_MAX + 1)
    testi = cfg.get("testi") or TESTI
    inviati = attesa = 0
    bloccate = {}                              # piattaforma → errore di permesso
    for piatt, mid in _recenti(st, limite_reel):
        if inviati >= MAX_PER_GIRO:
            break
        if piatt in bloccate or (piatt == "fb" and not mp):
            continue
        try:
            commenti = _commenti(m, mp, piatt, mid)
        except ErroreAPI as e:
            print(f"[{nome}] risposte: non leggo i commenti di {piatt}:{mid} — {str(e)[:160]}")
            if _codice(e) in ERRORI_PERMESSO:
                bloccate[piatt] = str(e)[:200]
            continue
        for c in commenti:
            if inviati >= MAX_PER_GIRO:
                break
            prec = fatti.get(c["id"], {})
            if prec.get("esito") in ("inviato", "ignorato", "fallito", "scaduto"):
                continue
            if c["autore"] in io:
                fatti[c["id"]] = {"esito": "ignorato", "motivo": "commento della pagina"}
                continue
            p = _trova_parola(c["testo"], parole)
            if not p:
                fatti[c["id"]] = {"esito": "ignorato"}
                continue
            if c["quando"] and adesso - c["quando"] > timedelta(days=GIORNI_MAX):
                fatti[c["id"]] = {"esito": "scaduto"}
                continue
            testo = rng.choice(testi).format(sito=sito)
            print(f"[{nome}] {piatt} commento {c['id']}: «{c['testo'][:40]}» → {p}")
            if prova:
                print(f"   (prova) risposta: {testo}")
                continue
            try:
                if piatt == "ig":
                    m.post(f"{c['id']}/replies", message=testo)
                else:
                    mp.post(f"{c['id']}/comments", message=testo)
            except ErroreAPI as e:
                if _codice(e) in ERRORI_PERMESSO:
                    fatti[c["id"]] = {"esito": "in_attesa", "errore": str(e)[:200]}
                    bloccate[piatt] = str(e)[:200]
                    attesa += 1
                    break
                n = int(prec.get("tentativi", 0)) + 1
                fatti[c["id"]] = {"esito": "fallito" if n >= MAX_TENTATIVI else "errore", "tentativi": n,
                                  "errore": str(e)[:200]}
                print(f"   ❌ {str(e)[:160]}")
                continue
            fatti[c["id"]] = {"esito": "inviato", "parola": p, "quando": adesso.isoformat(timespec="minutes"),
                              "piattaforma": piatt}
            inviati += 1
            print("   ✅ risposto")
    if bloccate:
        errore = " | ".join(f"{k}: {v}" for k, v in bloccate.items())
        print(f"[{nome}] risposte: permesso mancante → {errore}")
        st["risposte_avviso"] = {"quando": adesso.isoformat(timespec="minutes"), "errore": errore}
    else:
        st.pop("risposte_avviso", None)
    # tengo solo gli ultimi 3000 commenti visti
    if len(fatti) > 3000:
        st["risposte"] = dict(list(fatti.items())[-3000:])
    if not prova:
        P.scrivi_stato(nome, st)
    print(f"[{nome}] risposte: {inviati} commenti risposti" + (f", {attesa} in attesa di permesso" if attesa else ""))


def rispondi(P, pagine=None, prova=False):
    for nome in (pagine or P.elenco_pagine()):
        try:
            rispondi_pagina(P, nome, prova)
        except Exception as e:  # noqa: BLE001 — le risposte non devono mai fermare la pubblicazione
            print(f"[{nome}] risposte: errore {str(e)[:200]}")
