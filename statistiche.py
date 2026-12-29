"""Statistiche dei reel pubblicati dal bot: views, like, commenti, condivisioni, salvataggi e commenti con la parola chiave.
uso: python piattaforma.py statistiche [pagina ...] [--giorni N]
Scrive pagine/_statistiche/<pagina>.csv e pagine/_statistiche/RIEPILOGO.md"""
import csv, json, re
from datetime import datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

import confronto as CF
import lib_meta
from lib_meta import ErroreAPI, Meta

NOTE = []
CAMPI = ["pubblicato", "turno", "piattaforma", "reel", "media_id", "link", "views", "reach", "like", "commenti",
         "condivisioni", "salvati", "commenti_cta", "audio", "caption", "commenti_acquisto", "ritenzione"]


def _ig(m, mid, parola, nostro="", durata=0):
    d, err = {}, []
    for metriche in ("views,reach,likes,comments,shares,saved", "plays,reach,likes,comments,shares,saved",
                     "reach,likes,comments,shares,saved"):
        try:
            r = m.get(f"{mid}/insights", metric=metriche)
            for x in r.get("data", []):
                d[x["name"]] = (x.get("values") or [{}])[0].get("value", x.get("total_value", {}).get("value"))
            break
        except ErroreAPI as e:
            err.append(f"{metriche.split(',')[0]}: {str(e)[:160]}")
            continue
    NOTE.extend(err[:1])
    if not d:
        try:
            r = m.get(mid, fields="like_count,comments_count")
            d = {"likes": r.get("like_count"), "comments": r.get("comments_count")}
        except ErroreAPI as e:
            d = {"errore": str(e)[:120]}
    cta = acq = rit = ""
    if d.get("comments") != 0:      # zero commenti: inutile chiederli
        try:
            cc = [(c.get("username", ""), c.get("text", "")) for c in m.get(f"{mid}/comments", fields="text,username", limit=100).get("data", [])]
            cta = sum(1 for _, t in cc if parola and parola.lower() in t.lower())
            acq = CF.interessati(cc, parola, (nostro,))
        except ErroreAPI:
            pass
    else:
        cta = acq = 0
    if durata and "errore" not in d:   # quanta parte del reel guardano in media (tempo medio / durata)
        try:
            w = m.get(f"{mid}/insights", metric="ig_reels_avg_watch_time").get("data", [])
            ms = _n((w[0].get("values") or [{}])[0].get("value")) if w else 0
            rit = round(ms / 1000 / durata, 3) if ms else ""
        except ErroreAPI:
            pass
    return {"views": d.get("views", d.get("plays", "")), "reach": d.get("reach", ""), "like": d.get("likes", ""),
            "commenti": d.get("comments", ""), "condivisioni": d.get("shares", ""), "salvati": d.get("saved", ""),
            "commenti_cta": cta, "commenti_acquisto": acq, "ritenzione": rit}


def _fb(m, page_id, vid, parola):
    tok = m.token_pagina(page_id)
    mp = Meta(tok, m.v)
    d = {}
    try:
        r = mp.get(f"{vid}/video_insights")
        for x in r.get("data", []):
            v = (x.get("values") or [{}])[0].get("value")
            d[x["name"]] = v
    except ErroreAPI as e:
        d["errore"] = str(e)[:120]; NOTE.append("FB video_insights: " + str(e)[:200])
    like = com = cta = acq = ""
    try:
        r = mp.get(vid, fields="likes.summary(true).limit(0),comments.summary(true).limit(100){message,from}")
        like = (r.get("likes") or {}).get("summary", {}).get("total_count", "")
        cc = r.get("comments") or {}
        com = cc.get("summary", {}).get("total_count", "")
        if parola:
            cta = sum(1 for c in cc.get("data", []) if parola.lower() in (c.get("message") or "").lower())
        acq = CF.interessati([((c.get("from") or {}).get("id", ""), c.get("message")) for c in cc.get("data", [])], parola, (str(page_id),))
    except ErroreAPI:
        pass
    reaz = d.get("post_video_likes_by_reaction_type")
    if isinstance(reaz, dict) and like == "":
        like = sum(reaz.values())
    soc = d.get("post_video_social_actions") or {}
    return {"views": d.get("blue_reels_play_count", d.get("fb_reels_total_plays", "")),
            "reach": d.get("post_impressions_unique", ""), "like": like, "commenti": com,
            "condivisioni": soc.get("SHARE", soc.get("share", "")) if isinstance(soc, dict) else "",
            "salvati": "", "commenti_cta": cta, "commenti_acquisto": acq, "ritenzione": ""}


def _parola(testo):
    m = re.search(r"[Cc]ommenta\s+[\"“«]?([A-ZÀ-Ü]{3,})", testo or "")
    return m.group(1) if m else ""


def _n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def punteggio(r):
    """Interazioni pesate: like 1, commento 2, condivisione/salvataggio 3, commento con parola chiave 4."""
    return (_n(r.get("like")) + 2 * _n(r.get("commenti")) + 3 * _n(r.get("condivisioni"))
            + 3 * _n(r.get("salvati")) + 4 * _n(r.get("commenti_cta")))


def classifica(nome_pagina, righe, adesso=None, ore_minime=48):
    """Classifica per prodotto, audio, orario e singolo reel. Conta solo i reel online da almeno ore_minime."""
    adesso = adesso or datetime.now()
    maturi = [r for r in righe
              if datetime.fromisoformat(r["pubblicato"].replace(" ", "T")) <= adesso - timedelta(hours=ore_minime)]
    out = [f"\n## {nome_pagina} — {len(maturi)} reel online da almeno {ore_minime}h (su {len(righe)})"]
    if not maturi:
        return out
    con_views = sum(1 for r in maturi if _n(r.get("views")) > 0)
    valore = (lambda r: _n(r.get("views"))) if con_views > len(maturi) / 2 else punteggio
    unita = "views" if con_views > len(maturi) / 2 else "punti interazione (views non disponibili)"
    media = sum(map(valore, maturi)) / len(maturi)
    out.append(f"Misura: {unita}. Media pagina: {media:.1f}")
    gruppi = (("Prodotto", lambda r: _parola(r.get("caption")) or "-"),
              ("Audio", lambda r: str(r.get("audio") or "-")),
              ("Orario", lambda r: r["turno"]))
    for titolo, chiave in gruppi:
        g = {}
        for r in maturi:
            g.setdefault(chiave(r), []).append(valore(r))
        voci = sorted(((median(v), sum(v) / len(v), len(v), k) for k, v in g.items() if len(v) >= 3), reverse=True)
        out.append(f"\n### {titolo} (almeno 3 reel)\n| {titolo.lower()} | reel | mediana | media |\n|---|---|---|---|")
        out += [f"| {k} | {n} | {md:.1f} | {me:.1f} |" for md, me, n, k in voci]
    out.append("\n### Migliori 10 reel\n| reel | valore | audio | link |\n|---|---|---|---|")
    out += [f"| {r['reel']} | {valore(r):.0f} | {r.get('audio','')} | {r.get('link','')} |"
            for r in sorted(maturi, key=valore, reverse=True)[:10]]
    return out


def statistiche(P, pagine=None, giorni=7):
    g = P.cfg_generale()
    out_dir = P.PAGINE / "_statistiche"
    out_dir.mkdir(exist_ok=True)
    riepilogo = [f"# Statistiche reel — {datetime.now().strftime('%d/%m/%Y %H:%M')} (ultimi {giorni} giorni)\n"]
    classifiche = []
    ora_it = datetime.now(ZoneInfo(g["fuso_orario"])).replace(tzinfo=None)   # i turni sono in ora italiana
    fs = out_dir / "storico.json"
    storico = json.loads(fs.read_text(encoding="utf-8")) if fs.exists() else {}
    nomi = {}
    for nome in (pagine or P.elenco_pagine()):
        pag = P.cfg_pagina(nome)
        st = P.leggi_stato(nome)
        coda = {r["id"]: r for r in P.leggi_coda(nome)}
        m = Meta(P.token_per(pag), g["api_version"])
        cta_txt = str(pag.get("caption_cta") or "")
        generica = _parola(cta_txt)
        limite = datetime.now() - timedelta(days=giorni)
        nostro = ""
        if str(pag.get("ig_user_id", "")).isdigit():
            try:
                nostro = m.get(str(pag["ig_user_id"]), fields="username").get("username", "")
            except Exception:  # noqa: BLE001
                pass
        righe = []
        for k, t in sorted(st.get("turni", {}).items()):
            if not isinstance(t, dict) or t.get("esito") != "pubblicato" or not t.get("media_id"):
                continue
            try:
                if datetime.fromisoformat(k[:16].replace(" ", "T")) < limite:
                    continue
            except ValueError:
                pass
            r = coda.get(t.get("id"), {})
            reel = (r.get("origine") or t.get("file") or "").split("/")[-1]
            fb = t.get("piattaforma") == "facebook"
            parola = _parola(r.get("caption")) or generica  # ogni prodotto ha la sua parola chiave
            try:
                met = _fb(m, pag["fb_page_id"], t["media_id"], parola) if fb else _ig(m, t["media_id"], parola, nostro, _n(r.get("durata")))
            except Exception as e:  # noqa: BLE001
                met = {"views": f"errore: {str(e)[:80]}"}
            righe.append({"pubblicato": k, "turno": k[-5:], "piattaforma": "FB" if fb else "IG", "reel": reel,
                          "media_id": t["media_id"], "link": t.get("link", ""), "audio": t.get("audio_file") or t.get("audio", ""),
                          "caption": (r.get("caption") or "").replace("\n", " ")[:80], **met})
        if not righe:
            continue
        with open(out_dir / f"{nome}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CAMPI, extrasaction="ignore"); w.writeheader(); w.writerows(righe)
        num = lambda x: x if isinstance(x, (int, float)) else -1
        top = sorted(righe, key=lambda x: num(x.get("views")), reverse=True)
        riepilogo.append(f"\n## {pag.get('nome', nome)} — {len(righe)} reel (parola CTA: quella di ogni caption)\n")
        riepilogo.append("| reel | quando | views | like | commenti | cta | condiv. | audio |\n|---|---|---|---|---|---|---|---|")
        for x in top:
            riepilogo.append(f"| {x['reel'][:34]} | {x['pubblicato'][5:16]} | {x.get('views','')} | {x.get('like','')} | "
                             f"{x.get('commenti','')} | {x.get('commenti_cta','')} | {x.get('condivisioni','')} | {str(x.get('audio',''))[:24]} |")
        print(f"✓ {nome}: {len(righe)} reel")
        classifiche.extend(classifica(pag.get("nome", nome), righe))
        CF.registra(storico, nome, righe, ora_it, lambda r: _parola(r.get("caption")) or "-")
    if classifiche:
        (out_dir / "CLASSIFICA.md").write_text(
            f"# Classifica — {datetime.now().strftime('%d/%m/%Y %H:%M')}\n" + "\n".join(classifiche) + "\n",
            encoding="utf-8")
    try:
        for n in P.elenco_pagine():
            nomi[n] = P.cfg_pagina(n).get("nome", n)
        CF.scrivi(out_dir, storico, nomi, ora_it)
    except Exception as e:  # noqa: BLE001 — i verdetti non devono mai fermare statistiche e validazione
        print(f"verdetti a pari età non riusciti: {str(e)[:200]}")
    if NOTE:
        riepilogo.append("\n## Errori Meta (primi)\n" + "\n".join(f"- {x}" for x in list(dict.fromkeys(NOTE))[:6]))
    (out_dir / "RIEPILOGO.md").write_text("\n".join(riepilogo) + "\n", encoding="utf-8")
    print("\n".join(riepilogo))
