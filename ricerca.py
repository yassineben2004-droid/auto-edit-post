"""Agente RICERCA PRODOTTO — gratis, gira su GitHub Actions.

Fonte principale: Meta Ad Library API ufficiale (ads_archive), che per legge (DSA) mostra TUTTI gli annunci
consegnati nell'UE, quindi anche gli store dropshipping che fanno ads in Italia adesso.
Il segnale più forte che esiste gratis: un annuncio ATTIVO da 30+ giorni = sta facendo soldi (nessuno paga
per settimane un'ad in perdita). Più annunci attivi dello stesso store = sta scalando.

Per ogni store trovato calcola un punteggio 0-100 (longevità, scaling, copertura UE, creatività nuove)
e i migliori li manda come proposta all'Ufficio nella Centrale (Yasso approva GO / NO dal telefono).
Poi la scheda completa (domanda, passione, wow, prezzo, concorrenza: metodo Mani + TTPAnt) la compila il
"cervello" (attività programmata di Claude) sui prodotti approvati.

Config: ricerca.yaml. Report: pagine/_ricerca/REPORT.md + report.json.
A mano: python piattaforma.py ricerca      (Actions → Pubblica Reel → Run workflow → "ricerca")
"""
import json
import math
import re
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urlparse

import yaml

from lib_meta import Meta

CAMPI = ("id,page_id,page_name,ad_delivery_start_time,ad_creative_bodies,ad_creative_link_titles,"
         "ad_creative_link_captions,ad_snapshot_url,publisher_platforms,eu_total_reach")
CAMPI_MIN = ("id,page_id,page_name,ad_delivery_start_time,ad_creative_bodies,ad_creative_link_titles,"
             "ad_creative_link_captions,ad_snapshot_url,publisher_platforms")


def _giorni(iso, adesso):
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return max(0, (adesso - d).days)
    except ValueError:
        return 0


def _dominio(caps):
    for c in caps or []:
        c = str(c).strip().lower()
        if not c:
            continue
        h = urlparse(c if "://" in c else "https://" + c).hostname or ""
        return h.removeprefix("www.")
    return ""


def cerca(meta, termine, paesi, pagine_max=2):
    """Annunci attivi che contengono la frase, consegnati nei paesi indicati."""
    out, after, campi = [], None, CAMPI
    for _ in range(pagine_max):
        p = {"search_terms": termine, "search_type": "KEYWORD_EXACT_PHRASE", "ad_type": "ALL",
             "ad_active_status": "ACTIVE", "ad_reached_countries": json.dumps(paesi), "fields": campi, "limit": 100}
        if after:
            p["after"] = after
        try:
            r = meta.get("ads_archive", **p)
        except Exception as e:  # noqa: BLE001
            if campi == CAMPI and "eu_total_reach" in str(e):
                campi = CAMPI_MIN
                continue
            raise
        out += r.get("data", [])
        after = ((r.get("paging") or {}).get("cursors") or {}).get("after")
        if not after or not (r.get("paging") or {}).get("next"):
            break
    return out


def punteggio(g):
    """0-100. Longevità (max 35) + scaling (max 25) + copertura (max 25) + creatività fresche (10) + focus (5)."""
    gg = g["giorni_max"]
    lon = 35 if gg >= 60 else 28 if gg >= 30 else 18 if gg >= 14 else 8 if gg >= 7 else 0
    sca = min(25, g["annunci"] * 3)
    rea = 0 if not g["copertura"] else min(25, max(0, round((math.log10(g["copertura"]) - 2) * 6.5)))
    fre = 10 if g["giorni_min"] <= 7 and gg >= 21 else 0
    foc = 5 if g["titoli_diversi"] <= 2 else 0
    return min(100, lon + sca + rea + fre + foc)


def raggruppa(annunci, adesso, escludi):
    gr = {}
    for a in annunci:
        pid = a.get("page_id")
        if not pid:
            continue
        nome = a.get("page_name") or ""
        dom = _dominio(a.get("ad_creative_link_captions"))
        if any(re.search(x, f"{nome} {dom}", re.I) for x in escludi):
            continue
        g = gr.setdefault(pid, {"page_id": pid, "pagina": nome, "dominio": dom, "ids": set(), "giorni_max": 0,
                                "giorni_min": 10 ** 6, "copertura": 0, "testi": [], "titoli": set(), "link": [],
                                "piattaforme": set(), "termini": set()})
        if a["id"] in g["ids"]:
            g["termini"].add(a.get("_termine", ""))
            continue
        g["ids"].add(a["id"])
        d = _giorni(a.get("ad_delivery_start_time"), adesso)
        g["giorni_max"], g["giorni_min"] = max(g["giorni_max"], d), min(g["giorni_min"], d)
        g["copertura"] += int(a.get("eu_total_reach") or 0)
        g["dominio"] = g["dominio"] or dom
        g["termini"].add(a.get("_termine", ""))
        g["piattaforme"].update(a.get("publisher_platforms") or [])
        for t in (a.get("ad_creative_link_titles") or [])[:1]:
            g["titoli"].add(" ".join(str(t).split())[:80])
        for b in (a.get("ad_creative_bodies") or [])[:1]:
            b = " ".join(str(b).split())
            if b and b not in g["testi"] and len(g["testi"]) < 3:
                g["testi"].append(b[:220])
        if len(g["link"]) < 3 and a.get("ad_snapshot_url"):
            g["link"].append(f"https://www.facebook.com/ads/library/?id={a['id']}")
    out = []
    for g in gr.values():
        g["annunci"] = len(g.pop("ids"))
        g["titoli_diversi"] = len(g["titoli"])
        g["titoli"], g["piattaforme"], g["termini"] = sorted(g["titoli"])[:4], sorted(g["piattaforme"]), sorted(g["termini"])
        g["punteggio"] = punteggio(g)
        out.append(g)
    return sorted(out, key=lambda g: g["punteggio"], reverse=True)


def ricerca(P, adesso=None, invia=True):
    cfg = yaml.safe_load((P.BASE / "ricerca.yaml").read_text(encoding="utf-8"))
    g = P.cfg_generale()
    adesso = adesso or datetime.now(timezone.utc)
    tok = ""
    for nome in P.elenco_pagine():
        tok = P.token_per(P.cfg_pagina(nome))
        if tok:
            break
    if not tok:
        raise RuntimeError("nessun token Meta disponibile")
    meta = Meta(tok, g["api_version"])
    annunci, errori = [], []
    for t in cfg["termini"]:
        try:
            for a in cerca(meta, t, cfg.get("paesi", ["IT"])):
                a["_termine"] = t
                annunci.append(a)
        except Exception as e:  # noqa: BLE001
            errori.append(f"«{t}»: {str(e)[:220]}")
            if "(#10)" in str(e) or "(#200)" in str(e) or "code\": 2332" in str(e):
                break  # permesso mancante: inutile provare gli altri termini
    gruppi = raggruppa(annunci, adesso, cfg.get("escludi", []))
    soglia, top = cfg.get("soglia_proposta", 60), cfg.get("proposte_max", 5)
    dati = {"aggiornato": adesso.isoformat(), "annunci": len(annunci), "store": gruppi[:40], "errori": errori}
    out = P.PAGINE / "_ricerca"
    out.mkdir(exist_ok=True)
    (out / "report.json").write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
    md = [f"# Ricerca prodotto — {adesso:%d/%m/%Y %H:%M} UTC",
          f"{len(annunci)} annunci attivi in {', '.join(cfg.get('paesi', ['IT']))} letti dalla Meta Ad Library, "
          f"{len(gruppi)} store. Punteggio = longevità + scaling + copertura UE + creatività nuove.", ""]
    if errori:
        md += ["## Errori", *[f"- {e}" for e in errori], ""]
    md += ["| # | punti | store | dominio | annunci | giorni (max) | copertura UE | titoli | esempio |", "|---|---|---|---|---|---|---|---|---|"]
    for i, s in enumerate(gruppi[:30], 1):
        md.append(f"| {i} | {s['punteggio']} | {s['pagina'][:30]} | {s['dominio']} | {s['annunci']} | {s['giorni_max']} | "
                  f"{s['copertura'] or '—'} | {' / '.join(s['titoli'])[:70].replace('|', '/')} | {s['link'][0] if s['link'] else ''} |")
    (out / "REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md[:45]))
    if not invia:
        return dati
    import ufficio_client as U
    mese = adesso.strftime("%Y-%m")
    inviate = 0
    for s in gruppi:
        if s["punteggio"] < soglia or inviate >= top:
            break
        nome = (s["titoli"][0] if s["titoli"] else s["pagina"])[:70]
        pid = f"ads-{s['page_id']}"
        testo = "\n".join([
            f"Store: {s['pagina']} ({s['dominio'] or 'dominio non indicato'})",
            f"{s['annunci']} annunci attivi in Italia, il più vecchio da {s['giorni_max']} giorni"
            + (f", il più nuovo da {s['giorni_min']}" if s['giorni_min'] < 10 ** 6 else ""),
            f"Copertura UE: {s['copertura']:,}".replace(",", ".") if s["copertura"] else "Copertura UE: non indicata",
            f"Trovato con: {', '.join(s['termini'])}",
            *[f"Testo ad: {t}" for t in s["testi"][:2]],
            *s["link"],
            "Se approvi: il cervello compila la scheda completa (domanda, passione, wow, prezzo, concorrenza) e il piano 2-2-2."])
        try:
            U.prodotto(id=pid, nome=nome, brand=s["pagina"], stato=None, punteggio=s["punteggio"], agente="ricerca",
                       evento="trovato nella Ad Library", scheda={"fonte": "Meta Ad Library IT", "store_competitor": s["pagina"],
                       "dominio": s["dominio"], "annunci_attivi": s["annunci"], "giorni_attivo": s["giorni_max"],
                       "copertura_ue": s["copertura"], "esempi": "\n".join(s["link"]), "testi_ads": "\n".join(s["testi"])})
            r = U.proponi("prodotto", f"GO su «{nome}»? (punteggio {s['punteggio']}, ads da {s['giorni_max']} gg)", testo,
                          dati=s | {"page_id": s["page_id"]}, prodotto=pid, chiave_unica=f"adlib:{s['page_id']}:{mese}", agente="ricerca")
            inviate += bool(r and r.get("nuova"))
        except Exception as e:  # noqa: BLE001
            print(f"ufficio non raggiungibile: {str(e)[:200]}")
            break
    print(f"\n{inviate} proposte nuove mandate all'Ufficio")
    return dati


def una_volta_al_giorno(P):
    """Dal giro di pubblicazione: una ricerca al giorno, dopo le 07:00 (mai bloccante)."""
    from zoneinfo import ZoneInfo
    ora = datetime.now(ZoneInfo(P.cfg_generale()["fuso_orario"]))
    f = P.PAGINE / "_ricerca" / "report.json"
    if ora.hour < 7:
        return
    if f.exists() and json.loads(f.read_text())["aggiornato"][:10] == datetime.now(timezone.utc).strftime("%Y-%m-%d"):
        return
    ricerca(P)
