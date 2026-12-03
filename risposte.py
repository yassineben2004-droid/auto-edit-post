"""Risposte automatiche ai commenti con la parola chiave ("Commenta PIEDI…").

Chi commenta la parola riceve in DM (risposta privata di Meta) il link del prodotto giusto,
e sotto al commento compare una risposta pubblica tipo "Ti ho scritto in DM 📩".
Funziona su Instagram e sui Reel delle Pagine Facebook. Gira da solo alla fine di ogni `esegui`
(cioè a ogni turno di Pubblica Reel) e a mano con:  python piattaforma.py rispondi [pagina ...] [--prova]

Configurazione in pagine/<pagina>/pagina.yaml:

  risposte:
    attivo: true
    link:                       # una stringa per tutta la pagina, oppure {prefisso clip: link} come caption_cta
      ms: "https://.../massaggiatore"
      altro: "https://..."
    messaggio: "Ciao {nome}! 🦶 Ecco il link per l'offerta: {link}"
    risposta_pubblica: ["Ti ho scritto in DM 📩", "Controlla i messaggi 😉"]   # [] = niente risposta pubblica

La parola chiave di ogni prodotto si prende da caption_cta ("… Commenta CALDE …" → CALDE = prefisso cr).
Parole in più (es. reel spostati da un'altra pagina): risposte.parole_extra: {TURNO: caviglia} + link.caviglia.

LIMITI DI META:
- la risposta privata si può mandare una sola volta per commento ed entro 7 giorni dal commento;
- servono i permessi instagram_manage_messages, instagram_manage_comments, pages_messaging e pages_read_engagement;
- finché l'app Meta ha solo l'accesso "Standard", Meta lascia scrivere solo a chi ha un ruolo sull'app (es. Yasso):
  per scrivere a tutti serve l'accesso "Avanzato" (App Review). Fino ad allora i commenti degli altri restano
  in attesa e vengono ripresi da soli appena l'accesso arriva (se hanno meno di 7 giorni).
"""
import json, random, re
from datetime import datetime, timedelta, timezone

from lib_meta import ErroreAPI, Meta

GIORNI_MAX = 7          # Meta: risposta privata entro 7 giorni dal commento
MAX_DM_PER_GIRO = 30    # per pagina, per non sembrare spam
MAX_TENTATIVI = 3       # errori non di permesso sullo stesso commento → poi lo lascio stare
ERRORI_PERMESSO = (3, 10, 200, 230, 190, 551, 2018001, 2534022)  # accesso/permessi mancanti: inutile insistere ora


def _parole_prodotti(pag):
    """{PAROLA: prefisso} dalle caption_cta della pagina."""
    c = pag.get("caption_cta") or {}
    voci = {"altro": c} if isinstance(c, str) else dict(c)
    out = {}
    for pref, testo in voci.items():
        for p in re.findall(r"[Cc]ommenta\s+[\"“«]?([A-ZÀ-Ü]{3,})", str(testo)):
            out.setdefault(p.upper(), str(pref))
    return out


def _link_per(cfg, pref):
    link = cfg.get("link")
    if isinstance(link, dict):
        link = link.get(pref) or link.get("altro")
    link = str(link or "").strip()
    return link if link.startswith("http") else ""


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
            vid = re.search(r"/reel/(\d+)", str(t.get("fb_link") or ""))
            if vid:
                out.append(("fb", vid.group(1)))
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
    parole = _parole_prodotti(pag)
    for p, pref in (cfg.get("parole_extra") or {}).items():
        parole[str(p).upper()] = str(pref)
    collegati = {p: _link_per(cfg, pref) for p, pref in parole.items()}
    collegati = {p: l for p, l in collegati.items() if l}
    if not collegati:
        print(f"[{nome}] risposte: nessun link impostato in risposte.link → salto")
        return
    g = P.cfg_generale()
    token = P.token_per(pag)
    if not token:
        print(f"[{nome}] risposte: manca il token {pag['token_env']}")
        return
    m = Meta(token, g["api_version"])
    page_id = _pagina_fb_di(m, pag)
    if not page_id:
        print(f"[{nome}] risposte: non trovo la Pagina Facebook collegata (serve per le risposte private)")
        return
    mp = Meta(m.token_pagina(page_id), g["api_version"])
    io = set()
    if pag.get("ig_user_id"):
        try:
            io.add(m.get(str(pag["ig_user_id"]), fields="username").get("username", ""))
        except ErroreAPI:
            pass
    io.add(page_id)

    st = P.leggi_stato(nome)
    fatti = st.setdefault("risposte", {})      # comment_id → {esito, quando, ...}
    adesso = datetime.now(timezone.utc)
    limite_reel = datetime.now() - timedelta(days=GIORNI_MAX + 1)
    testo_dm = cfg.get("messaggio") or "Ciao {nome}! 😊 Ecco il link per l'offerta: {link}"
    pubbliche = cfg.get("risposta_pubblica", ["Ti ho scritto in DM 📩", "Controlla i messaggi 😉", "Ti ho mandato il link in DM ✨"])
    inviati = attesa = 0
    stop = ""
    for piatt, mid in _recenti(st, limite_reel):
        if stop or inviati >= MAX_DM_PER_GIRO:
            break
        try:
            commenti = _commenti(m, mp, piatt, mid)
        except ErroreAPI as e:
            print(f"[{nome}] risposte: non leggo i commenti di {piatt}:{mid} — {str(e)[:160]}")
            continue
        for c in commenti:
            if inviati >= MAX_DM_PER_GIRO:
                break
            prec = fatti.get(c["id"], {})
            if prec.get("esito") in ("inviato", "ignorato", "fallito", "scaduto"):
                continue
            if c["autore"] in io:
                fatti[c["id"]] = {"esito": "ignorato", "motivo": "commento della pagina"}
                continue
            p = _trova_parola(c["testo"], collegati)
            if not p:
                fatti[c["id"]] = {"esito": "ignorato"}
                continue
            if c["quando"] and adesso - c["quando"] > timedelta(days=GIORNI_MAX):
                fatti[c["id"]] = {"esito": "scaduto"}
                continue
            nome_utente = c["nome"] or ""
            msg = testo_dm.format(nome=nome_utente, link=collegati[p], parola=p).replace("Ciao !", "Ciao!")
            print(f"[{nome}] {piatt} commento {c['id']} di {nome_utente or '?'}: «{c['testo'][:40]}» → {p}")
            if prova:
                print(f"   (prova) DM: {msg}")
                continue
            try:
                mp.post(f"{page_id}/messages", recipient=json.dumps({"comment_id": c["id"]}),
                        message=json.dumps({"text": msg}))
            except ErroreAPI as e:
                cod = _codice(e)
                if cod in ERRORI_PERMESSO:
                    # accesso Standard / permesso mancante: resta in attesa, lo riprovo ai giri dopo
                    fatti[c["id"]] = {"esito": "in_attesa", "errore": str(e)[:200]}
                    attesa += 1
                    stop = str(e)[:200]
                    break
                n = int(prec.get("tentativi", 0)) + 1
                fatti[c["id"]] = {"esito": "fallito" if n >= MAX_TENTATIVI else "errore", "tentativi": n,
                                  "errore": str(e)[:200]}
                print(f"   ❌ {str(e)[:160]}")
                continue
            fatti[c["id"]] = {"esito": "inviato", "parola": p, "quando": adesso.isoformat(timespec="minutes"),
                              "piattaforma": piatt}
            inviati += 1
            print("   ✅ DM inviato")
            if pubbliche:
                try:
                    testo_pub = rng.choice(pubbliche)
                    if piatt == "ig":
                        m.post(f"{c['id']}/replies", message=testo_pub)
                    else:
                        mp.post(f"{c['id']}/comments", message=testo_pub)
                except ErroreAPI as e:
                    print(f"   ⚠ risposta pubblica non riuscita: {str(e)[:120]}")
    if stop:
        print(f"[{nome}] risposte in pausa: Meta non dà ancora il permesso di scrivere a tutti → {stop}")
        st["risposte_avviso"] = {"quando": adesso.isoformat(timespec="minutes"), "errore": stop}
    elif inviati:
        st.pop("risposte_avviso", None)
    # tengo solo gli ultimi 3000 commenti visti
    if len(fatti) > 3000:
        st["risposte"] = dict(list(fatti.items())[-3000:])
    if not prova:
        P.scrivi_stato(nome, st)
    print(f"[{nome}] risposte: {inviati} DM inviati" + (f", {attesa} in attesa di permesso" if attesa else ""))


def rispondi(P, pagine=None, prova=False):
    for nome in (pagine or P.elenco_pagine()):
        try:
            rispondi_pagina(P, nome, prova)
        except Exception as e:  # noqa: BLE001 — le risposte non devono mai fermare la pubblicazione
            print(f"[{nome}] risposte: errore {str(e)[:200]}")
