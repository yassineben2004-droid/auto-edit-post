"""Scout virale del mattino, GRATIS: legge i post recenti dei competitor con l'API ufficiale di Meta
(business discovery, stesso token del bot) e mette in classifica quelli che vanno molto sopra la media di quel profilo.

Competitor per pagina: scout.yaml. Report: pagine/_scout/REPORT.md (+ report.json per l'ufficio 3D).
Gira da solo una volta al giorno alla prima pubblicazione dopo le 06:30; a mano: python piattaforma.py scout
"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

import yaml

from lib_meta import Meta

CAMPI = "caption,like_count,comments_count,media_type,media_product_type,permalink,timestamp"


def punti(m):
    return (m.get("like_count") or 0) + 3 * (m.get("comments_count") or 0)


def media_di(meta, mio_id, utente):
    """Ultimi post di un profilo pubblico Business/Creator. Prova anche le views, se Meta le concede."""
    ultimo = None
    for campi in (CAMPI + ",view_count", CAMPI):
        try:
            r = meta.get(mio_id, fields=f"business_discovery.username({utente})"
                                        f"{{followers_count,media.limit(25){{{campi}}}}}")
            bd = r["business_discovery"]
            return bd.get("followers_count") or 0, (bd.get("media") or {}).get("data", [])
        except Exception as e:  # noqa: BLE001
            ultimo = e
    raise ultimo


def classifica_profilo(utente, follower, posts, adesso, giorni=7, soglia=1.5):
    """Post video recenti con punteggio >= soglia volte la mediana del profilo."""
    video = [p for p in posts if p.get("media_type") == "VIDEO"]
    if len(video) < 4:
        return []
    base = max(median(map(punti, video)), 1)
    out = []
    for p in video:
        quando = datetime.strptime(p["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        x = punti(p) / base
        if adesso - quando <= timedelta(days=giorni) and x >= soglia and punti(p) >= 50:
            out.append({"profilo": utente, "follower": follower, "x": round(x, 1), "like": p.get("like_count") or 0,
                        "commenti": p.get("comments_count") or 0, "views": p.get("view_count"),
                        "link": p.get("permalink", ""), "data": quando.strftime("%d/%m"),
                        "caption": " ".join((p.get("caption") or "").split())[:140].replace("|", "/")})
    return out


def errore_chiaro(e):
    """L'errore di Meta tradotto in cosa fare."""
    t = str(e)
    if "2207013" in t or "Invalid user id" in t:
        return "nome sbagliato, profilo chiuso oppure non Business/Creator: Meta non lo fa leggere (correggi in scout.yaml o usa tiktok:nome)"
    if '"code": 10' in t or '"code": 200' in t:
        return "al token manca un permesso"
    if '"code": 190' in t:
        return "token scaduto"
    return t[:150]


def tiktok_di(utente):
    """Ultimi video di un profilo TikTok pubblico con yt-dlp (gratis, senza token)."""
    r = subprocess.run([sys.executable, "-m", "yt_dlp", "--flat-playlist", "--playlist-end", "25", "-J",
                        f"https://www.tiktok.com/@{utente}"], capture_output=True, text=True, timeout=180)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-150:] or "yt-dlp non riuscito")
    return json.loads(r.stdout).get("entries") or []


def classifica_tiktok(utente, video, adesso, giorni=7, soglia=1.5):
    video = [v for v in video if v.get("view_count") is not None and v.get("timestamp")]
    if len(video) < 4:
        return []
    base = max(median(v["view_count"] for v in video), 1)
    out = []
    for v in video:
        quando = datetime.fromtimestamp(v["timestamp"], timezone.utc)
        x = v["view_count"] / base
        if adesso - quando <= timedelta(days=giorni) and x >= soglia and v["view_count"] >= 1000:
            out.append({"profilo": utente, "follower": 0, "x": round(x, 1), "like": v.get("like_count") or 0,
                        "commenti": v.get("comment_count") or 0, "views": v["view_count"],
                        "link": v.get("url") or v.get("webpage_url") or "", "data": quando.strftime("%d/%m"),
                        "caption": " ".join((v.get("title") or "").split())[:140].replace("|", "/")})
    return out


def scout(P, adesso=None):
    cfg = yaml.safe_load((P.BASE / "scout.yaml").read_text(encoding="utf-8"))
    g = P.cfg_generale()
    adesso = adesso or datetime.now(timezone.utc)
    locale = adesso.astimezone(ZoneInfo(g["fuso_orario"]))
    dati = {"aggiornato": locale.strftime("%Y-%m-%d %H:%M"), "pagine": {}}
    md = [f"# Scout virale — {locale:%d/%m/%Y %H:%M}",
          "Post video recenti (7 giorni, o 30/90 se la settimana è fiacca) che rendono molto più del solito per quel profilo "
          "(x = quante volte la mediana: like + 3 × commenti su Instagram, views su TikTok). Per farne varianti: dì a Claude «approva N»."]
    letti = {}      # stesso competitor su più pagine: si legge una volta sola

    def leggi(u):
        """(funzione classifica, dati) di un profilo; lancia l'errore più utile se nessuno riesce a leggerlo."""
        if u in letti:
            if isinstance(letti[u], Exception):
                raise letti[u]
            return letti[u]
        try:
            if u.startswith("tiktok:"):
                vv = tiktok_di(u[7:])
                r = lambda g, s: classifica_tiktok(u[7:], vv, adesso, g, s)
            else:
                ultimo = RuntimeError("nessun token Meta disponibile")
                for meta, mio in lettori[:2]:
                    try:
                        foll, posts = media_di(meta, mio, u)
                        break
                    except Exception as e:  # noqa: BLE001
                        ultimo = e
                else:
                    raise ultimo
                r = lambda g, s: classifica_profilo(u, foll, posts, adesso, g, s)
        except Exception as e:  # noqa: BLE001
            letti[u] = e
            raise
        letti[u] = r
        return r

    # profilo da cui interrogare Meta: basta un account Instagram valido con il suo token
    lettori = []
    for nome in P.elenco_pagine():
        pag = P.cfg_pagina(nome)
        tok = P.token_per(pag)
        if tok and str(pag.get("ig_user_id", "")).isdigit():
            lettori.append((Meta(tok, g["api_version"]), str(pag["ig_user_id"])))
    n = 0
    for nome, utenti in (cfg.get("pagine") or {}).items():
        trovati, errori, lettori_ok, finestra = [], [], [], 7
        for u in utenti or []:
            try:
                lettori_ok.append(leggi(u))
            except Exception as e:  # noqa: BLE001
                errori.append(f"{u if u.startswith('tiktok:') else '@' + u}: {errore_chiaro(e)}")
        # settimana fiacca? si allarga la finestra invece di consegnare un report vuoto
        for finestra, soglia in ((7, 1.5), (30, 2.0), (90, 3.0)):
            trovati = [r for f in lettori_ok for r in f(finestra, soglia)]
            if trovati:
                break
        trovati = sorted(trovati, key=lambda r: r["x"], reverse=True)[:6]
        for r in trovati:
            n += 1
            r["n"] = n
        dati["pagine"][nome] = {"trovati": trovati, "errori": errori, "profili": len(utenti or []), "giorni": finestra}
        md.append(f"\n## {nome} — {len(utenti or []) - len(errori)} profili letti su {len(utenti or [])}"
                  + (f" (ultimi {finestra} giorni: questa settimana niente di forte)" if trovati and finestra > 7 else ""))
        if trovati:
            md += ["| N | profilo | x | like | commenti | data | caption | link |", "|---|---|---|---|---|---|---|---|"]
            md += [f"| {r['n']} | @{r['profilo']} | {r['x']} | {r['like']} | {r['commenti']} | {r['data']} | "
                   f"{r['caption'][:90]} | {r['link']} |" for r in trovati]
        else:
            md.append("Niente sopra la media negli ultimi 90 giorni." if lettori_ok else "Nessun competitor leggibile.")
        if errori:
            md += ["", "Profili non letti:"] + [f"- {e}" for e in errori]
    out = P.PAGINE / "_scout"
    out.mkdir(exist_ok=True)
    (out / "REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (out / "report.json").write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(md))


def una_volta_al_giorno(P):
    tz = ZoneInfo(P.cfg_generale()["fuso_orario"])
    ora = datetime.now(tz)
    f = P.PAGINE / "_scout" / "report.json"
    if (ora.hour, ora.minute) < (6, 30):
        return
    if f.exists() and json.loads(f.read_text())["aggiornato"][:10] == ora.strftime("%Y-%m-%d"):
        return
    scout(P)


def profilo(P, utente, adesso=None):
    """Ordine 'Analizza un profilo' dall'Ufficio: un solo profilo (IG o tiktok:nome), video degli ultimi 30 giorni.
    Scrive pagine/_scout/profili/<nome>.md e lo aggiunge al registro dell'ufficio."""
    adesso = adesso or datetime.now(timezone.utc)
    utente = utente.strip().lstrip("@")
    righe, errore = [], ""
    try:
        if utente.startswith("tiktok:"):
            nome = utente[7:].lstrip("@")
            video = [v for v in tiktok_di(nome) if v.get("view_count") is not None and v.get("timestamp")]
            base = max(median(v["view_count"] for v in video), 1) if video else 1
            for v in sorted(video, key=lambda v: -v["view_count"])[:12]:
                righe.append(f"| {datetime.fromtimestamp(v['timestamp'], timezone.utc):%d/%m} | {v['view_count']:,} views | ×{v['view_count'] / base:.1f} | "
                             f"{' '.join((v.get('title') or '').split())[:80].replace('|', '/')} | {v.get('url') or v.get('webpage_url') or ''} |")
            testa = f"TikTok @{nome}: {len(video)} video letti, mediana {int(base):,} views"
        else:
            nome = utente
            g = P.cfg_generale()
            for n in P.elenco_pagine():
                pag = P.cfg_pagina(n); tok = P.token_per(pag)
                if tok and str(pag.get("ig_user_id", "")).isdigit():
                    foll, posts = media_di(Meta(tok, g["api_version"]), str(pag["ig_user_id"]), nome)
                    break
            else:
                raise RuntimeError("nessun token Meta disponibile")
            video = [p for p in posts if p.get("media_type") == "VIDEO"]
            base = max(median(map(punti, video)), 1) if video else 1
            for p in sorted(video, key=lambda p: -punti(p))[:12]:
                righe.append(f"| {p['timestamp'][8:10]}/{p['timestamp'][5:7]} | {p.get('like_count') or 0} like, {p.get('comments_count') or 0} comm. | "
                             f"×{punti(p) / base:.1f} | {' '.join((p.get('caption') or '').split())[:80].replace('|', '/')} | {p.get('permalink', '')} |")
            testa = f"Instagram @{nome}: {foll:,} follower, {len(video)} video letti"
    except Exception as e:  # noqa: BLE001
        nome, testa, errore = utente.replace("tiktok:", ""), f"Profilo {utente} non letto", str(e)[:300]
    out = P.PAGINE / "_scout" / "profili"
    out.mkdir(parents=True, exist_ok=True)
    md = [f"# {testa}", f"Analisi del {adesso:%d/%m/%Y %H:%M} UTC (ordine dall'Ufficio). ×N = quante volte la mediana del profilo.", ""]
    md += [f"Errore: {errore}"] if errore else ["| data | numeri | × | caption | link |", "|---|---|---|---|---|", *righe]
    (out / f"{nome}.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
