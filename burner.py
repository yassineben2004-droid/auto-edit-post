"""Agente BURNER SCROLL — legge l'Esplora reel di un account Instagram loggato (pieno di prodotti)
e manda i più caldi all'Ufficio, come fa il radar. Gira UNA VOLTA AL GIORNO, dopo la pubblicazione.

Due strade (memoria di Yasso):
- A MANO (Android a casa): scrolli tu, condividi i reel all'Ufficio / incolli il link nel piano Ricerca →
  parte "Analizza un reel". Questa strada esiste già e NON serve questo file.
- CLOUD + PROXY (questo file): un account burner loggato legge l'Esplora in automatico via instagrapi,
  attraverso un proxy residenziale. Inerte finché non ci sono i secret.

⚠️ SICUREZZA: usa un ACCOUNT BURNER DEDICATO, NON l'account che pubblica i Reel col bot. Lo scraping
loggato viola i ToS di Instagram e può far bloccare l'account: se è quello che pubblica, fermi la macchina.
Tieni il burner separato dalle pagine vere (come da piano), con il suo proxy residenziale.

SECRET su GitHub (Settings → Secrets → Actions), tutti facoltativi — senza, l'agente si salta:
  BURNER_SESSIONID   = il cookie "sessionid" dell'account burner (lo copi dal browser loggato)
  BURNER_PROXY       = proxy residenziale, es. http://utente:password@host:porta
  BURNER_QUANTI      = quanti reel leggere per giro (default 30, tienilo basso)

Report: pagine/_ricerca/burner.json (+ RADAR.md lo mostra). A mano: python piattaforma.py burner
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone


def _cfg():
    seg = {}
    try:
        seg = json.loads(os.environ.get("SEGRETI", "{}") or "{}")
    except ValueError:
        seg = {}
    g = lambda k: os.environ.get(k) or seg.get(k)
    return g("BURNER_SESSIONID"), g("BURNER_PROXY"), int(g("BURNER_QUANTI") or 60)


def _assicura_instagrapi(timeout=240):
    try:
        import instagrapi  # noqa: F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "instagrapi"], check=True, timeout=timeout)


def _da_media(m):
    code = getattr(m, "code", None)
    if not code:
        return None
    u = getattr(m, "user", None)
    ts = getattr(m, "taken_at", None)
    return {
        "id": f"ig:{code}", "piattaforma": "Instagram", "fonte": "Burner Esplora",
        "link": f"https://www.instagram.com/reel/{code}/",
        "autore": getattr(u, "username", "") if u else "",
        "testo": " ".join((getattr(m, "caption_text", "") or "").split())[:300],
        "views": int(getattr(m, "play_count", 0) or getattr(m, "view_count", 0) or 0),
        "like": int(getattr(m, "like_count", 0) or 0),
        "commenti": int(getattr(m, "comment_count", 0) or 0),
        "condivisioni": 0,
        "ts": ts.timestamp() if hasattr(ts, "timestamp") else None,
        "follower": None, "x_profilo": None,
    }


def _da_raw(d):
    """Mappa un media 'grezzo' (dict) dell'Esplora generale nella stessa forma."""
    code = d.get("code")
    if not code:
        return None
    cap = d.get("caption")
    testo = (cap.get("text") if isinstance(cap, dict) else cap) or ""
    u = d.get("user") or {}
    return {
        "id": f"ig:{code}", "piattaforma": "Instagram", "fonte": "Burner Esplora",
        "link": f"https://www.instagram.com/reel/{code}/",
        "autore": u.get("username", "") if isinstance(u, dict) else "",
        "testo": " ".join(str(testo).split())[:300],
        "views": int(d.get("play_count") or d.get("view_count") or d.get("ig_play_count") or 0),
        "like": int(d.get("like_count") or 0), "commenti": int(d.get("comment_count") or 0),
        "condivisioni": 0, "ts": d.get("taken_at"), "follower": None, "x_profilo": None,
    }


def _scan_raw(obj, out, viste):
    """Cerca a fondo nel dict dell'Esplora generale tutti gli oggetti che sembrano un media."""
    if isinstance(obj, dict):
        if obj.get("code") and obj.get("pk") and ("caption" in obj or "like_count" in obj or "play_count" in obj):
            v = _da_raw(obj)
            if v and v["id"] not in viste:
                viste.add(v["id"])
                out.append(v)
        for x in obj.values():
            _scan_raw(x, out, viste)
    elif isinstance(obj, list):
        for x in obj:
            _scan_raw(x, out, viste)


def leggi_esplora(sessionid, proxy, quanti):
    """Legge l'Esplora dell'account loggato — SOLO lettura (non guarda né scrolla i video: l'algoritmo è già
    caldo, serve solo trovare prodotti): i reel dell'Esplora (più a fondo se 'quanti' è alto) + l'Esplora
    generale (non solo reel). Solleva se non raggiungibile."""
    _assicura_instagrapi()
    from instagrapi import Client
    cl = Client()
    if proxy:
        cl.set_proxy(proxy)
    cl.login_by_sessionid(sessionid)
    out, viste = [], set()
    for v in (_da_media(m) for m in (cl.explore_reels(amount=quanti) or [])):
        if v and v["id"] not in viste:
            viste.add(v["id"])
            out.append(v)
    try:   # Esplora generale (non solo reel): copertura più ampia, fail-soft
        _scan_raw(cl.explore_page(), out, viste)
    except Exception as e:  # noqa: BLE001
        print(f"   esplora generale non letta: {str(e)[:120]}")
    return out


def burner(P, invia=True, adesso=None):
    import radar  # riuso i filtri "è un prodotto?" e il punteggio "caldo" del radar
    sessionid, proxy, quanti = _cfg()
    cart = P.PAGINE / "_ricerca"
    cart.mkdir(exist_ok=True)
    adesso = adesso or datetime.now(timezone.utc)
    dati = {"aggiornato": adesso.isoformat(timespec="minutes")}
    if not sessionid:
        dati.update(ok=False, saltato="manca BURNER_SESSIONID (account burner): metti il secret su GitHub", caldi=[])
        (cart / "burner.json").write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
        print("Burner saltato:", dati["saltato"])
        return dati
    try:
        video = leggi_esplora(sessionid, proxy, quanti)
        for v in video:
            v["punti"], v["views_ora"] = radar.punteggio(v, adesso)
        prodotti = [v for v in video if radar.e_prodotto(v["testo"])]
        caldi = sorted(prodotti, key=lambda v: -v["punti"])
        dati.update(ok=True, letti=len(video), prodotti=len(prodotti), caldi=caldi[:25])
    except Exception as e:  # noqa: BLE001
        dati.update(ok=False, errore=str(e)[:300], caldi=[])
    (cart / "burner.json").write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Burner Esplora: {dati.get('letti', 0)} reel, {dati.get('prodotti', 0)} prodotti"
          + ("" if dati.get("ok") else f" — ERRORE: {dati.get('errore')}"))
    if invia and dati.get("ok"):
        import ufficio_client as U
        soglia = int(os.environ.get("BURNER_SOGLIA") or 70)
        storico = cart / "burner_visti.json"
        visti = set(json.loads(storico.read_text())) if storico.exists() else set()
        mandati = 0
        for v in [v for v in dati["caldi"] if v["punti"] >= soglia and v["id"] not in visti][:3]:
            try:
                U.proponi("prodotto", f"🔥 Prodotto caldo dall'Esplora ({v['punti']} pt): {v['testo'][:70] or v['autore']}",
                          f"Instagram · Esplora burner · @{v['autore']}\n{v['views']:,} views ({v['views_ora']:,}/ora), {v['like']:,} like\n"
                          f"{v['link']}\nSe approvi: scheda prodotto (domanda, passione, concorrenza, fornitore) e piano 2-2-2.",
                          dati=v, chiave_unica=f"burner:{v['id']}", agente="burner")
                visti.add(v["id"])
                mandati += 1
            except Exception as e:  # noqa: BLE001
                print(f"ufficio non raggiungibile: {str(e)[:160]}")
                break
        storico.write_text(json.dumps(sorted(visti)[-4000:]))
        print(f"{mandati} prodotti caldi mandati all'Ufficio")
    return dati


def una_volta_al_giorno(P):
    """Dal giro di pubblicazione: una volta al giorno, dopo le 07:00 (mai bloccante). Si salta senza secret."""
    if not os.environ.get("BURNER_SESSIONID") and "BURNER_SESSIONID" not in (os.environ.get("SEGRETI") or ""):
        return
    from zoneinfo import ZoneInfo
    ora = datetime.now(ZoneInfo(P.cfg_generale()["fuso_orario"]))
    f = P.PAGINE / "_ricerca" / "burner.json"
    if ora.hour < 7:
        return
    if f.exists():
        try:
            if json.loads(f.read_text())["aggiornato"][:10] == datetime.now(timezone.utc).strftime("%Y-%m-%d"):
                return
        except Exception:  # noqa: BLE001
            pass
    burner(P)
