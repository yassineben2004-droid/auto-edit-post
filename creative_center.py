"""Agente RADAR CREATIVE CENTER — hashtag di tendenza da TikTok Creative Center (ufficiale, no login).

TikTok blocca la lettura gratis degli hashtag dal sito normale: il Creative Center però è pubblico.
L'endpoint dei trend vuole una firma generata dal browser, impossibile da ricostruire a mano in modo
affidabile. Allora si fa come gli scraper seri: si APRE la pagina pubblica con Playwright e si INTERCETTA
la risposta JSON che la pagina stessa chiede. Niente firma da reverse-engineerare.

Gira UNA VOLTA AL GIORNO dentro il bot, DOPO la pubblicazione (non ritarda i post). Playwright si installa
al volo solo quando serve (non è nei requirements della pubblicazione). Tutto fail-soft: se qualcosa non va,
scrive l'errore in creative_center.json e non blocca MAI il bot.

Report: pagine/_ricerca/creative_center.json   (radar.py lo mostra in RADAR.md)
A mano:  python piattaforma.py creative_center
"""
import json
import re
import subprocess
import sys
from datetime import datetime, timezone

API_RE = re.compile(r"creative_radar_api/.*hashtag", re.I)
SPIA_RE = re.compile(r"creative_radar_api|/api/.*(trend|hashtag|popular)", re.I)


def _assicura_playwright(timeout=300):
    """Installa Playwright + Chromium al volo (idempotente). Solleva se non riesce."""
    try:
        import playwright  # noqa: F401
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "playwright"], check=True, timeout=timeout)
    subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True, timeout=timeout)


def _estrai(j):
    """Tira fuori gli hashtag dal JSON del Creative Center, qualunque sia la forma esatta."""
    out = []
    data = j.get("data") if isinstance(j, dict) else None
    lst = (data or {}).get("list") if isinstance(data, dict) else None
    if not isinstance(lst, list):
        lst = j.get("list") if isinstance(j, dict) else None
    for h in lst or []:
        if not isinstance(h, dict):
            continue
        name = h.get("hashtag_name") or h.get("hashtag") or h.get("name") or h.get("title")
        if not name:
            continue
        out.append({
            "hashtag": str(name).lstrip("#").strip()[:60],
            "posts": h.get("publish_cnt") or h.get("post_cnt") or h.get("video_cnt"),
            "views": h.get("video_views") or h.get("views") or h.get("view_cnt"),
            "rank": h.get("rank"),
        })
    return out


def trending_hashtag(region="IT", period=7, limit=50, timeout_ms=60000):
    """Hashtag di tendenza su TikTok Creative Center per <region>. Ritorna (lista, debug).
    debug aiuta a capire, se la lista è vuota, quale chiamata JSON fa davvero la pagina."""
    _assicura_playwright()
    from playwright.sync_api import sync_playwright
    url = (f"https://ads.tiktok.com/business/creativecenter/inspiration/popular/hashtag/pc/en"
           f"?region={region}&period={period}")
    catturati, viste = [], []
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        pg = b.new_page(locale="it-IT")

        def on_resp(resp):
            try:
                u = resp.url
                if SPIA_RE.search(u):
                    viste.append({"url": u[:200], "status": resp.status})
                if API_RE.search(u):
                    catturati.append(resp.json())
            except Exception:  # noqa: BLE001
                pass
        pg.on("response", on_resp)
        try:
            pg.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            # banner cookie: prova ad accettarlo (la lista a volte carica solo dopo)
            for sel in ("button:has-text('Accept all')", "button:has-text('Accetta tutti')",
                        "button:has-text('Accept')", "[data-testid='cookie-banner-accept']"):
                try:
                    pg.click(sel, timeout=2500)
                    break
                except Exception:  # noqa: BLE001
                    pass
            try:
                pg.wait_for_load_state("networkidle", timeout=20000)
            except Exception:  # noqa: BLE001
                pass
            pg.mouse.wheel(0, 2000)
            pg.wait_for_timeout(5000)
        except Exception:  # noqa: BLE001
            pass  # anche col timeout, potremmo aver già catturato il JSON
        b.close()
    hs = []
    debug = {"urls_viste": viste[:20], "match_api": len(catturati), "chiavi_json": []}
    for j in catturati:
        if isinstance(j, dict):
            debug["chiavi_json"].append(list(j.keys())[:12])
        hs += _estrai(j)
    seen, uniq = set(), []
    for h in hs:
        k = h["hashtag"].lower()
        if not k or k in seen:
            continue
        seen.add(k)
        uniq.append(h)
    return uniq[:limit], debug


def creative_center(P, region="IT"):
    cart = P.PAGINE / "_ricerca"
    cart.mkdir(exist_ok=True)
    adesso = datetime.now(timezone.utc)
    dati = {"aggiornato": adesso.isoformat(timespec="minutes"), "region": region}
    try:
        hs, debug = trending_hashtag(region)
        dati["hashtag"] = hs
        dati["ok"] = True
        if not hs:   # ha girato ma non ha trovato nulla: salva la diagnostica per capire l'endpoint vero
            dati["debug"] = debug
    except Exception as e:  # noqa: BLE001
        dati["ok"] = False
        dati["errore"] = str(e)[:300]
        dati["hashtag"] = []
    (cart / "creative_center.json").write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
    n = len(dati.get("hashtag", []))
    print(f"Creative Center {region}: {n} hashtag" + ("" if dati.get("ok") else f" — ERRORE: {dati.get('errore')}"))
    return dati


def una_volta_al_giorno(P):
    """Dal giro di pubblicazione: una volta al giorno, dopo le 07:00 (mai bloccante)."""
    from zoneinfo import ZoneInfo
    ora = datetime.now(ZoneInfo(P.cfg_generale()["fuso_orario"]))
    f = P.PAGINE / "_ricerca" / "creative_center.json"
    if ora.hour < 7:
        return
    if f.exists():
        try:
            if json.loads(f.read_text())["aggiornato"][:10] == datetime.now(timezone.utc).strftime("%Y-%m-%d"):
                return
        except Exception:  # noqa: BLE001
            pass
    creative_center(P)
