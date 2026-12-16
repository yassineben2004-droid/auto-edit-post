"""RADAR PRODOTTI — la squadra della Ricerca prodotto che gira tutto il giorno (ogni 3 ore, dentro il bot, gratis).

Agenti (ognuno è una fonte):
  - Radar TikTok hashtag: video recenti degli hashtag "prodotto" (es. #tiktokmademebuyit, #amazonfinds, nicchie) con yt-dlp, gratis
  - Radar TikTok profili: account competitor e "finds" (da scout.yaml + radar.yaml) con yt-dlp, gratis
  - Radar Apify (facoltativo): TikTok + Instagram hashtag via Apify, solo se c'è il secret APIFY_TOKEN.
    Tetto mensile di risultati in radar.yaml (il piano gratis di Apify dà 5 $ al mese: restiamo dentro).
  - Trend: confronta giorno per giorno quanto spingono gli hashtag → trend in crescita, di nicchia o broad.

Per ogni video calcola un punteggio "caldo" 0-100: velocità delle views (views/ora), engagement, quanto batte la media
del suo profilo, segnali da negozio (link in bio, "dove l'hai preso", #tiktokmademebuyit…), freschezza.
I più caldi (mai visti prima) vanno all'Ufficio come proposta "prodotto caldo" con notifica sul telefono.

Report: pagine/_ricerca/RADAR.md + radar.json; storico in pagine/_ricerca/radar_storico.json.
A mano: python piattaforma.py radar [--senza-invio]
"""
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from statistics import median

import requests
import yaml

SEGNALI_NEGOZIO = re.compile(r"(tiktokmademebuyit|amazonfinds|founditonamazon|link in bio|linkinbio|shop|dove l.?hai pres|dove si compra|"
                             r"must ?have|gadget|viral product|prodotto virale|regalo|gift|ordinato|appena arrivat|unboxing)", re.I)


# il video deve mostrare un PRODOTTO: senza almeno un segnale di prodotto non può diventare "caldo"
SEGNALI_PRODOTTO = re.compile(r"(tiktokmademebuyit|made me buy|amazon|founditon|tiktokshop|tiktok shop|gadget|must ?have|need (this|it)|"
                              r"you need|didn.?t know you needed|non sapevi|link in bio|linkinbio|link nel|product|prodott|review|recension|"
                              r"unboxing|haul|changed my|game ?changer|where to buy|dove l.?ho pres|dove l.?hai pres|dove si compra|comprat|ordinat|"
                              r"acquist|gift idea|idea regalo|ideeregalo|regalo perfetto|shop now|in offerta|sconto|discount|finds)", re.I)
# contenuti che NON sono prodotti anche se virali
NON_PRODOTTO = re.compile(r"(minecraft|roblox|fortnite|gameplay|scherzo|prank|house ?tour|room ?tour|casa de|recipe|ricetta|matrimonio|wedding|"
                          r"funny|meme|dance|ballo|lip ?sync|outfit of|ootd|vlog|storytime)", re.I)


def e_prodotto(testo):
    t = testo or ""
    return bool(SEGNALI_PRODOTTO.search(t)) and not NON_PRODOTTO.search(t)


def _ytdlp(url, n=30):
    r = subprocess.run([sys.executable, "-m", "yt_dlp", "--flat-playlist", "--playlist-end", str(n), "-J", url],
                       capture_output=True, text=True, timeout=120)
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["yt-dlp non riuscito"])[-1][-160:])
    return json.loads(r.stdout).get("entries") or []


def _da_ytdlp(e, fonte):
    if e.get("view_count") is None:
        return None
    return {"id": f"tt:{e.get('id')}", "piattaforma": "TikTok", "fonte": fonte, "link": e.get("url") or e.get("webpage_url") or "",
            "autore": e.get("uploader") or e.get("channel") or "", "testo": " ".join((e.get("title") or e.get("description") or "").split())[:300],
            "views": int(e.get("view_count") or 0), "like": int(e.get("like_count") or 0), "commenti": int(e.get("comment_count") or 0),
            "condivisioni": int(e.get("repost_count") or 0), "ts": e.get("timestamp"), "follower": None}


def tiktok_tag(tag):
    return [v for v in (_da_ytdlp(e, f"#{tag}") for e in _ytdlp(f"https://www.tiktok.com/tag/{tag}")) if v]


def tiktok_profilo(nome):
    vv = [v for v in (_da_ytdlp(e, f"@{nome}") for e in _ytdlp(f"https://www.tiktok.com/@{nome}", 25)) if v]
    med = median([v["views"] for v in vv]) if len(vv) >= 4 else None
    for v in vv:
        v["x_profilo"] = round(v["views"] / max(med, 1), 1) if med else None
    return vv


def apify(attore, input_, token):
    r = requests.post(f"https://api.apify.com/v2/acts/{attore}/run-sync-get-dataset-items", params={"token": token, "timeout": 240},
                      json=input_, timeout=300)
    if r.status_code >= 400:
        raise RuntimeError(f"Apify {r.status_code}: {r.text[:160]}")
    return r.json()


def apify_tiktok(tags, n, token):
    out = []
    for x in apify("clockworks~free-tiktok-scraper", {"hashtags": tags, "resultsPerPage": n, "shouldDownloadVideos": False,
                                                       "shouldDownloadCovers": False}, token):
        ts = x.get("createTime") or (datetime.fromisoformat(x["createTimeISO"].replace("Z", "+00:00")).timestamp() if x.get("createTimeISO") else None)
        out.append({"id": f"tt:{x.get('id')}", "piattaforma": "TikTok", "fonte": "Apify TikTok", "link": x.get("webVideoUrl", ""),
                    "autore": (x.get("authorMeta") or {}).get("name", ""), "testo": " ".join((x.get("text") or "").split())[:300],
                    "views": int(x.get("playCount") or 0), "like": int(x.get("diggCount") or 0), "commenti": int(x.get("commentCount") or 0),
                    "condivisioni": int(x.get("shareCount") or 0), "ts": ts, "follower": (x.get("authorMeta") or {}).get("fans")})
    return out


def apify_instagram(tags, n, token):
    out = []
    for x in apify("apify~instagram-hashtag-scraper", {"hashtags": tags, "resultsLimit": n, "resultsType": "reels"}, token):
        if x.get("type") not in ("Video", None) and not x.get("videoViewCount"):
            continue
        ts = datetime.fromisoformat(x["timestamp"].replace("Z", "+00:00")).timestamp() if x.get("timestamp") else None
        out.append({"id": f"ig:{x.get('shortCode') or x.get('id')}", "piattaforma": "Instagram", "fonte": "Apify Instagram", "link": x.get("url", ""),
                    "autore": x.get("ownerUsername", ""), "testo": " ".join((x.get("caption") or "").split())[:300],
                    "views": int(x.get("videoPlayCount") or x.get("videoViewCount") or 0), "like": int(x.get("likesCount") or 0),
                    "commenti": int(x.get("commentsCount") or 0), "condivisioni": 0, "ts": ts, "follower": None})
    return out


def punteggio(v, adesso):
    """0-100: velocità (40) + engagement (20) + batte il suo profilo (20) + segnali da negozio (10) + freschezza (10)."""
    ore = max(1.0, (adesso.timestamp() - v["ts"]) / 3600) if v.get("ts") else 24 * 7
    vel = v["views"] / ore ** .85
    p_vel = min(40, max(0, (math.log10(max(vel, 1)) - 2) * 13))          # 100/h → 0, ~1.2k/h → 14, ~120k/h → 40
    eng = (v["like"] + 3 * v["commenti"] + 4 * v.get("condivisioni", 0)) / max(v["views"], 1)
    p_eng = min(20, eng * 200)                                           # 10% → 20
    x = v.get("x_profilo") or (v["views"] / v["follower"] if v.get("follower") else None)
    p_x = min(20, (x - 1) * 4) if x and x > 1 else 0
    p_neg = 10 if SEGNALI_NEGOZIO.search(v["testo"]) else 0
    p_fre = 10 if ore <= 72 else 6 if ore <= 168 else 0
    tot = p_vel + p_eng + p_x + p_neg + p_fre
    if not e_prodotto(v.get("testo")):
        tot = min(tot, 40)   # virale ma senza prodotto: non arriva mai alla soglia "caldo"
    return round(tot), round(vel)


def radar(P, invia=True, adesso=None):
    cfg = yaml.safe_load((P.BASE / "radar.yaml").read_text(encoding="utf-8"))
    sc = yaml.safe_load((P.BASE / "scout.yaml").read_text(encoding="utf-8")) or {}
    adesso = adesso or datetime.now(timezone.utc)
    cartella = P.PAGINE / "_ricerca"; cartella.mkdir(exist_ok=True)
    fs = cartella / "radar_storico.json"
    storico = json.loads(fs.read_text()) if fs.exists() else {"visti": [], "tag": {}, "apify_mese": {}, "giro": 0}
    giro = storico.get("giro", 0)
    # ogni giro lavora una "squadra" di hashtag/profili diversa (rotazione), così in un giorno si copre tutta la lista
    tags = cfg.get("hashtag_tiktok", [])
    profili = sorted({p[7:] for lst in (sc.get("pagine") or {}).values() for p in lst or [] if str(p).startswith("tiktok:")} | set(cfg.get("profili_tiktok", [])))
    k = cfg.get("per_giro", 6)
    tags_g = [tags[(giro * k + i) % len(tags)] for i in range(min(k, len(tags)))] if tags else []
    prof_g = [profili[(giro * 3 + i) % len(profili)] for i in range(min(3, len(profili)))] if profili else []
    video, errori, squadre = [], [], {}
    token = os.environ.get("APIFY_TOKEN") or json.loads(os.environ.get("SEGRETI", "{}") or "{}").get("APIFY_TOKEN")
    for t in ([] if token else tags_g):    # con Apify gli hashtag li legge Apify (più affidabile)
        try:
            vv = tiktok_tag(t); video += vv; squadre.setdefault("Radar TikTok hashtag", []).append(f"#{t}: {len(vv)} video")
        except Exception as e:  # noqa: BLE001
            if "No working app info" in str(e):   # TikTok blocca la lettura gratis degli hashtag: inutile insistere
                squadre["Radar TikTok hashtag"] = ["TikTok non lascia leggere gli hashtag gratis: si accendono con Apify (secret APIFY_TOKEN)"]
                break
            errori.append(f"#{t}: {str(e)[:140]}")
    for p in prof_g:
        try:
            vv = tiktok_profilo(p); video += vv; squadre.setdefault("Radar TikTok profili", []).append(f"@{p}: {len(vv)} video")
        except Exception as e:  # noqa: BLE001
            errori.append(f"@{p}: {str(e)[:140]}")
    # Apify (facoltativo, con tetto mensile)
    mese = adesso.strftime("%Y-%m")
    usati = storico["apify_mese"].get(mese, 0)
    if token and usati < cfg.get("apify_risultati_mese", 1500):
        n = cfg.get("apify_per_giro", 15)
        try:
            vv = apify_tiktok(tags_g[:2], n, token); video += vv; usati += len(vv)
            squadre.setdefault("Radar Apify", []).append(f"TikTok {', '.join('#' + t for t in tags_g[:2])}: {len(vv)}")
            ig = cfg.get("hashtag_instagram", [])
            if ig:
                tg = [ig[giro % len(ig)]]
                vv = apify_instagram(tg, n, token); video += vv; usati += len(vv)
                squadre.setdefault("Radar Apify", []).append(f"Instagram #{tg[0]}: {len(vv)}")
        except Exception as e:  # noqa: BLE001
            errori.append(f"Apify: {str(e)[:160]}")
        storico["apify_mese"][mese] = usati
    elif not token:
        squadre["Radar Apify"] = ["Spento: manca il secret APIFY_TOKEN (piano gratis Apify, 5 $ al mese)"]
    else:
        squadre["Radar Apify"] = [f"Tetto del mese raggiunto ({usati} risultati)"]
    # punteggi, doppioni, novità
    unici = {}
    for v in video:
        v["punti"], v["views_ora"] = punteggio(v, adesso)
        if v["id"] not in unici or v["punti"] > unici[v["id"]]["punti"]:
            unici[v["id"]] = v
    visti = set(storico.get("visti", []))
    caldi = sorted((v for v in unici.values() if v["id"] not in visti), key=lambda v: -v["punti"])
    # trend hashtag: somma delle views/ora dei video di ogni hashtag, giorno per giorno
    oggi = adesso.strftime("%Y-%m-%d")
    for v in unici.values():
        for t in set(re.findall(r"#(\w{3,40})", v["testo"].lower())):
            storico["tag"].setdefault(t, {})
            storico["tag"][t][oggi] = storico["tag"][t].get(oggi, 0) + v["views_ora"]
    for t in list(storico["tag"]):
        storico["tag"][t] = {d: x for d, x in storico["tag"][t].items() if d >= (adesso - timedelta(days=14)).strftime("%Y-%m-%d")}
        if not storico["tag"][t]:
            del storico["tag"][t]
    ieri = (adesso - timedelta(days=1)).strftime("%Y-%m-%d")
    trend = []
    for t, giorni in storico["tag"].items():
        a, b = giorni.get(oggi, 0), giorni.get(ieri, 0)
        if a >= 500:
            trend.append({"tag": t, "oggi": a, "ieri": b, "crescita": round((a - b) / max(b, 1) * 100) if b else None,
                          "tipo": "broad" if a >= 50000 else "nicchia"})
    trend.sort(key=lambda x: (x["crescita"] is None, -(x["crescita"] or 0), -x["oggi"]))
    # Trend Google: ricerche in salita in Italia adesso (fonte ufficiale, gratis, HTTP). Fail-soft.
    gtrend = []
    try:
        import trend_google as TG
        gtrend = TG.trending_now(cfg.get("google_geo", "IT"))
        squadre["Trend Google"] = [f"{len(gtrend)} ricerche di tendenza in {cfg.get('google_geo', 'IT')}"]
    except Exception as e:  # noqa: BLE001
        squadre["Trend Google"] = [f"non disponibile: {str(e)[:120]}"]
    # Creative Center (hashtag ufficiali TikTok, aggiornati una volta al giorno): sola lettura del file
    cc = []
    try:
        ccf = cartella / "creative_center.json"
        if ccf.exists():
            ccd = json.loads(ccf.read_text())
            if ccd.get("ok"):
                cc = ccd.get("hashtag", [])
    except Exception:  # noqa: BLE001
        cc = []
    # salva
    storico["visti"] = (storico.get("visti", []) + [v["id"] for v in caldi[:200]])[-6000:]
    storico["giro"] = giro + 1
    fs.write_text(json.dumps(storico, ensure_ascii=False), encoding="utf-8")
    soglia = cfg.get("soglia_caldo", 70)
    dati = {"aggiornato": adesso.isoformat(timespec="minutes"), "giro": giro + 1, "video_letti": len(unici), "nuovi": len(caldi),
            "squadre": squadre, "errori": errori, "caldi": caldi[:25], "trend": trend[:20], "google_trends": gtrend[:15], "creative_center": cc[:15], "soglia": soglia}
    (cartella / "radar.json").write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
    md = [f"# Radar prodotti — giro {giro + 1}, {adesso:%d/%m %H:%M} UTC",
          f"{len(unici)} video letti, {len(caldi)} mai visti. Punti = velocità views + engagement + batte il profilo + segnali da negozio + freschezza.", ""]
    md += ["## Più caldi", "| punti | views | views/ora | dove | testo | link |", "|---|---|---|---|---|---|"]
    md += [f"| {v['punti']} | {v['views']:,} | {v['views_ora']:,} | {v['fonte']} | {v['testo'][:70].replace('|', '/')} | {v['link']} |" for v in caldi[:15]]
    md += ["", "## Trend hashtag", "| hashtag | oggi | crescita | tipo |", "|---|---|---|---|"]
    md += [f"| #{t['tag']} | {t['oggi']:,} | {'nuovo' if t['crescita'] is None else str(t['crescita']) + '%'} | {t['tipo']} |" for t in trend[:12]]
    if gtrend:
        md += ["", "## Trend Google (ricerche in salita in Italia)", "| ricerca | traffico |", "|---|---|"]
        md += [f"| {g['keyword'].replace('|', '/')} | {g.get('traffico') or '—'} |" for g in gtrend[:12]]
    if cc:
        md += ["", "## Creative Center TikTok (hashtag di tendenza in Italia)", "| hashtag | post | views |", "|---|---|---|"]
        md += [f"| #{h['hashtag']} | {h.get('posts') or '—'} | {h.get('views') or '—'} |" for h in cc[:12]]
    if errori:
        md += ["", "## Errori", *[f"- {e}" for e in errori]]
    (cartella / "RADAR.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md[:30]))
    if invia:
        import ufficio_client as U
        for v in [v for v in caldi if v["punti"] >= soglia][:cfg.get("proposte_max", 3)]:
            try:
                U.proponi("prodotto", f"🔥 Prodotto caldo ({v['punti']} pt): {v['testo'][:70] or v['autore']}",
                          f"{v['piattaforma']} · {v['fonte']} · @{v['autore']}\n{v['views']:,} views ({v['views_ora']:,}/ora), {v['like']:,} like, {v['commenti']:,} commenti\n"
                          f"{v['link']}\nSe approvi: scheda prodotto (domanda, passione, concorrenza, fornitore) e piano 2-2-2.",
                          dati=v, chiave_unica=f"radar:{v['id']}", agente="radar")
            except Exception as e:  # noqa: BLE001
                print(f"ufficio non raggiungibile: {str(e)[:160]}")
                break
    return dati


def forse(P):
    """Dal giro di pubblicazione: un giro di radar ogni 3 ore (mai bloccante)."""
    f = P.PAGINE / "_ricerca" / "radar.json"
    if f.exists():
        ultimo = datetime.fromisoformat(json.loads(f.read_text())["aggiornato"])
        if datetime.now(timezone.utc) - ultimo < timedelta(hours=3):
            return
    radar(P)
