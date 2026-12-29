"""Dati dell'app Ufficio (pijamamania.it/ufficio): scrive pagine/_ufficio/dati.json dai file del bot.

Gira da solo a ogni giro di pubblicazione (veloce, nessuna chiamata a Meta) e scrive solo se qualcosa è cambiato.
A mano: python ufficio/dati.py
Struttura: un palazzo di vetro. Dall'alto: piani in costruzione, Direzione, Ricerca, Validazione, Studio creativo,
un piano per ogni store attivo, Lobby (approvazioni nella Centrale). I piani fissi e gli agenti sono in ufficio/piani.yaml.
"""
import csv
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

BASE = Path(__file__).resolve().parent.parent
PAGINE = BASE / "pagine"


def _json(p, vuoto=None):
    f = PAGINE / p
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else (vuoto if vuoto is not None else {})
    except ValueError:
        return vuoto if vuoto is not None else {}


def _breve(s, n=140):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _errore_meta(s):
    s = str(s)
    if "(#10)" in s or "2332002" in s:
        return "permesso Meta mancante"
    if "(#200)" in s:
        return "permesso insights mancante"
    return _breve(s, 80)


def store(nome, adesso, validazione, scout):
    pag = yaml.safe_load((PAGINE / nome / "pagina.yaml").read_text(encoding="utf-8")) or {}
    st = _json(f"{nome}/stato.json")
    f = PAGINE / nome / "coda" / "coda.csv"
    coda = list(csv.DictReader(f.open(encoding="utf-8"))) if f.exists() else []
    usati = set(st.get("usati", [])) | set(st.get("scartati", {}))
    sosp = tuple(str(s) for s in pag.get("sospesi") or [])
    pronti = [r for r in coda if r["id"] not in usati and not (sosp and Path(r.get("origine", "")).stem.startswith(sosp))]
    orari = (pag.get("orari") or {}).get("ogni_giorno", [])
    copertura = round(len(pronti) / max(len(orari), 1), 1)
    sett = (adesso - timedelta(days=7)).strftime("%Y-%m-%d %H:%M")
    oggi = adesso.strftime("%Y-%m-%d")
    turni = sorted((k, v) for k, v in st.get("turni", {}).items() if k >= sett)
    ok = [(k, v) for k, v in turni if v.get("esito") == "pubblicato"]
    ko = [(k, v) for k, v in turni if v.get("esito") not in ("pubblicato", None)]
    oggi_ok = sum(1 for k, _ in ok if k.startswith(oggi))
    # errori ancora aperti (il bot li toglie quando il turno va a buon fine), ultime 6 ore
    limite = (adesso - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M")
    aperti = sorted((e.get("quando", ""), e.get("errore", "")) for lst in (st.get("errori") or {}).values() for e in lst
                    if str(e.get("quando", ""))[:16] >= limite)
    ultimo_err = aperti[-1][1] if aperti else None
    errore_recente = bool(aperti) and not (ok and ok[-1][1].get("ora", "")[:16] > aperti[-1][0][:16])
    prodotti = [p for p in validazione if p.get("pagina") == nome]
    allarmi = []
    if errore_recente:
        allarmi.append(f"Pubblicazione bloccata: {_errore_meta(ultimo_err)}")
    if copertura < 1:
        allarmi.append(f"Coda quasi vuota: {len(pronti)} video")
    elif copertura < 2:
        allarmi.append(f"Coda per {copertura} giorni")
    for p in prodotti:
        if p["verdetto"] in ("kill", "store", "scala"):
            allarmi.append({"kill": "🪦 Verso il kill", "store": "🛒 Pronto per lo store", "scala": "🚀 Pronto per scalare"}[p["verdetto"]]
                           + f": {p['prodotto'].title()}")
    sc = scout.get(nome, {})
    eventi = [{"t": (v.get("ora") or k.replace(" ", "T"))[:16], "tipo": "reel", "agente": "Pubblicazione",
               "testo": f"Reel pubblicato ({v.get('id', '')})", "link": v.get("link")} for k, v in ok[-8:]]
    eventi += [{"t": str(e.get("quando", ""))[:16], "tipo": "errore", "agente": "Pubblicazione",
                "testo": f"Turno {k[11:]} non uscito: {_errore_meta(e.get('errore'))}"} for k, lst in (st.get("errori") or {}).items()
               for e in lst[-1:] if str(e.get("quando", ""))[:16] >= (adesso - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M")]
    eventi.sort(key=lambda e: e["t"], reverse=True)
    stato = "rosso" if errore_recente or copertura < 1 else "giallo" if allarmi else "verde"
    ETI = {"scala": "Scala", "store": "Apri store", "kill": "Kill", "rilancia": "Rilancia con un nuovo angolo", "continua_esteso": "Continua fino a 25",
           "continua": "In test", "dati_mancanti": "Senza numeri"}
    return {
        "id": nome, "tipo": "store", "nome": pag.get("nome", nome), "sottotitolo": (pag.get("risposte") or {}).get("sito") or "senza sito",
        "stato": stato, "allarmi": allarmi, "eventi": eventi[:10],
        "kpi": [{"l": "In coda", "v": len(pronti)}, {"l": "Giorni", "v": copertura}, {"l": "Oggi", "v": f"{oggi_ok}/{len(orari)}"},
                {"l": "7 giorni", "v": len(ok)}],
        "agenti": [
            {"nome": "Contenuti", "tipo": "operaio", "stato": "rosso" if copertura < 1 else "verde",
             "righe": [f"{len(pronti)} video pronti, {copertura} giorni di copertura"]
                      + [f"Prossimo: {Path(r.get('origine') or r.get('file', '')).stem}" for r in pronti[:1]]},
            {"nome": "Pubblicazione", "tipo": "operaio", "stato": "rosso" if errore_recente else "verde",
             "righe": [f"{len(ok)} reel usciti in 7 giorni, {len(ko)} turni non andati", f"{len(orari)} turni al giorno"]
                      + ([f"Ultimo errore: {_errore_meta(ultimo_err)}"] if errore_recente else [])
                      + ([f"Trial reel alle {', '.join((pag.get('trial') or {}).get('orari', []))}"] if (pag.get("trial") or {}).get("attivo") else []),
             "link": [{"t": f"Ultimo reel · {k[5:]}", "u": v.get("link")} for k, v in ok[-1:] if v.get("link")]},
            {"nome": "Validazione", "tipo": "operaio", "stato": "giallo" if any(p["verdetto"] == "kill" for p in prodotti) else "verde",
             "righe": [f"{p['prodotto'].title()}: {ETI.get(p['verdetto'], p['verdetto'])} · {p['reel']} reel, {p['outlier']} outlier, "
                       f"{p.get('domanda_totale', p['cta'])} vogliono comprare" for p in prodotti] or ["Ancora nessuna valutazione"]},
            {"nome": "Competitor", "tipo": "operaio", "stato": "giallo" if sc.get("errori") else "verde",
             "righe": [f"@{r['profilo']} ×{r['x']}" for r in sc.get("trovati", [])[:4]]
                      or ([f"{len(sc.get('errori', []))} profili non leggibili ({_errore_meta(sc['errori'][0])})"] if sc.get("errori")
                          else ["Niente sopra la media"] if sc else ["Nessun competitor in scout.yaml"]),
             "link": [{"t": f"@{r['profilo']} ×{r['x']}", "u": r["link"]} for r in sc.get("trovati", [])[:4]]},
        ]}


def costruisci():
    tz = ZoneInfo("Europe/Rome")
    adesso = datetime.now(tz).replace(tzinfo=None)
    cfg = yaml.safe_load((BASE / "ufficio" / "piani.yaml").read_text(encoding="utf-8"))
    val = _json("_validazione/report.json")
    scout = _json("_scout/report.json")
    ric = _json("_ricerca/report.json")
    rad = _json("_ricerca/radar.json")
    validazione = val.get("prodotti", [])
    attive, pausa = [], []
    for y in sorted(PAGINE.glob("*/pagina.yaml")):
        p = yaml.safe_load(y.read_text(encoding="utf-8")) or {}
        if y.parent.name in (cfg.get("escludi") or []):
            continue
        (attive if p.get("attiva") else pausa).append(y.parent.name if p.get("attiva") else p.get("nome", y.parent.name))
    stores = [store(n, adesso, validazione, scout.get("pagine", {})) for n in attive]

    def fisso(chiave, stato, allarmi, kpi, righe_per_agente, link=None):
        c = cfg[chiave]
        return {"id": chiave, "tipo": "team", "nome": c["nome"], "sottotitolo": c["sottotitolo"], "stato": stato, "allarmi": allarmi,
                "kpi": kpi, "agenti": [{"nome": a["nome"], "tipo": a.get("tipo", "operaio"), "compito": a["compito"], "stato": stato if i == 0 else "verde",
                                       "righe": righe_per_agente.get(a["nome"], []), "link": (link or {}).get(a["nome"], [])}
                                      for i, a in enumerate(c["agenti"])]}

    # Direzione
    tutti_allarmi = [f"{s['nome']}: {a}" for s in stores for a in s["allarmi"]]
    rossi = sum(s["stato"] == "rosso" for s in stores)
    pronti = sum(s["kpi"][0]["v"] for s in stores)
    usciti = sum(s["kpi"][3]["v"] for s in stores)
    direzione = fisso("direzione", "rosso" if rossi else "giallo" if tutti_allarmi else "verde", tutti_allarmi[:8],
                      [{"l": "Store attivi", "v": len(stores)}, {"l": "Video pronti", "v": pronti}, {"l": "Reel 7 gg", "v": usciti},
                       {"l": "Allarmi", "v": len(tutti_allarmi)}],
                      {"Boss": [f"{len(stores)} store attivi, {len(pausa)} in pausa"] + ([f"In pausa: {', '.join(pausa)}"] if pausa else []),
                       "Controllo code": [f"{s['nome']}: {s['kpi'][0]['v']} video, {s['kpi'][1]['v']} giorni" for s in stores],
                       "Controllo qualità": [f"{s['nome']}: {s['kpi'][3]['v']} reel in 7 giorni" for s in stores]})
    # Ricerca
    r_err = [_errore_meta(e) for e in ric.get("errori", [])[:1]]
    sc_err = sum(len(p.get("errori", [])) for p in scout.get("pagine", {}).values())
    sc_top = [(n, r) for n, p in scout.get("pagine", {}).items() for r in p.get("trovati", [])]
    sc_top.sort(key=lambda t: -t[1]["x"])
    ricerca = fisso("ricerca", "rosso" if r_err else "giallo" if sc_err else "verde",
                    ([f"Ad Library: {r_err[0]} — serve la verifica dell'identità su facebook.com/ads/library/api"] if r_err else [])
                    + ([f"Scout: {sc_err} profili Instagram non leggibili"] if sc_err else []),
                    [{"l": "Video letti", "v": rad.get("video_letti", 0)}, {"l": "Caldi", "v": sum(v["punti"] >= rad.get("soglia", 70) for v in rad.get("caldi", []))},
                     {"l": "Trend", "v": len(rad.get("trend", []))}, {"l": "Errori", "v": len(r_err) + sc_err + len(rad.get("errori", []))}],
                    {"Agente Ad Library": [f"{s['punteggio']} pt · {s['pagina']} · {s['annunci']} ads · {s['giorni_max']} gg" for s in ric.get("store", [])[:5]]
                                          or ([f"Bloccato: {r_err[0]}"] if r_err else ["Primo giro domani mattina"]),
                     "Scout virale": [f"{n}: @{r['profilo']} ×{r['x']}" for n, r in sc_top[:5]] or [f"Niente sopra la media · aggiornato {str(scout.get('aggiornato', 'mai'))[:16]}"],
                     "Analista prodotto": ["Compila la scheda quando approvi un GO nella Centrale"],
                     "Radar TikTok hashtag": (rad.get("squadre", {}).get("Radar TikTok hashtag") or ["Primo giro entro 3 ore"])
                                             + [f"{v['punti']} pt · {v['views']:,} views · {v['testo'][:50]}" for v in rad.get("caldi", [])[:4] if v["fonte"].startswith("#")],
                     "Radar TikTok profili": (rad.get("squadre", {}).get("Radar TikTok profili") or ["In attesa del giro"])
                                             + [f"{v['punti']} pt · @{v['autore']} ×{v.get('x_profilo')}" for v in rad.get("caldi", []) if v["fonte"].startswith("@")][:3],
                     "Radar Apify": rad.get("squadre", {}).get("Radar Apify") or ["In attesa del giro"],
                     "Trend": [f"#{t['tag']} · {'nuovo' if t['crescita'] is None else ('+' if t['crescita'] >= 0 else '') + str(t['crescita']) + '%'} · {t['tipo']}" for t in rad.get("trend", [])[:6]]
                              or ["Servono almeno 2 giorni di dati per vedere la crescita"]},
                    {"Radar TikTok hashtag": [{"t": f"{v['punti']} pt · {v['views']:,}", "u": v["link"]} for v in rad.get("caldi", [])[:5] if v.get("link")],
                     "Agente Ad Library": [{"t": s["pagina"], "u": s["link"][0]} for s in ric.get("store", [])[:5] if s.get("link")],
                     "Scout virale": [{"t": f"@{r['profilo']} ×{r['x']}", "u": r["link"]} for _, r in sc_top[:5]]})
    # Validazione
    conta = {k: sum(p["verdetto"] == k for p in validazione) for k in ("kill", "store", "scala", "continua", "continua_esteso", "dati_mancanti")}
    ETI = {"scala": "🚀", "store": "🛒", "kill": "🪦", "rilancia": "🔁", "continua_esteso": "⭐", "continua": "🧪", "dati_mancanti": "⚠️"}
    validaz = fisso("validazione", "giallo" if conta["kill"] or conta["dati_mancanti"] else "verde",
                    [f"{conta['dati_mancanti']} prodotti senza numeri da Meta (token o permessi)"] if conta["dati_mancanti"] else [],
                    [{"l": "Prodotti", "v": len(validazione)}, {"l": "Kill", "v": conta["kill"]}, {"l": "Store", "v": conta["store"]},
                     {"l": "Scala", "v": conta["scala"]}],
                    {"Agente validazione": [f"{ETI.get(p['verdetto'], '•')} {p['nome_pagina']} · {p['prodotto'].title()} · {p['reel']} reel" for p in validazione[:12]]
                                           or ["Primo giro domani mattina"],
                     "Statistiche": [f"Aggiornate {str(val.get('aggiornato', 'mai'))[:16].replace('T', ' ')}",
                                     "Views non disponibili: si misura sui like" if any(p.get("metrica") == "like" for p in validazione) else "Misura sulle views"]})
    studio = fisso("studio", "verde", [], [{"l": "Video pronti", "v": pronti}, {"l": "Crediti usati", "v": 0}], {})
    eventi = [dict(e, piano=s["id"], nome_piano=s["nome"]) for s in stores for e in s["eventi"]]
    if val.get("aggiornato"):
        eventi.append({"t": str(val["aggiornato"])[:16], "tipo": "analisi", "agente": "Agente validazione", "piano": "validazione",
                       "nome_piano": "Validazione", "testo": f"Valutati {len(validazione)} prodotti: {conta['kill']} verso il kill, {conta['store']} store, {conta['scala']} scala"})
    if scout.get("aggiornato"):
        eventi.append({"t": str(scout["aggiornato"]).replace(" ", "T")[:16], "tipo": "analisi", "agente": "Scout virale", "piano": "ricerca",
                       "nome_piano": "Ricerca prodotto", "testo": f"Giro dello scout: {len(sc_top)} video sopra la media, {sc_err} profili non letti"})
    if rad.get("aggiornato"):
        caldi = [v for v in rad.get("caldi", []) if v["punti"] >= rad.get("soglia", 70)]
        eventi.append({"t": datetime.fromisoformat(rad["aggiornato"]).astimezone(ZoneInfo("Europe/Rome")).strftime("%Y-%m-%dT%H:%M"),
                       "tipo": "analisi", "agente": "Radar", "piano": "ricerca", "nome_piano": "Ricerca prodotto",
                       "testo": f"Radar giro {rad.get('giro')}: {rad.get('video_letti', 0)} video letti, {len(caldi)} caldi"
                                + (f" — il top: {caldi[0]['testo'][:40]}" if caldi else ""), "link": caldi[0]["link"] if caldi else None})
    if ric.get("aggiornato"):
        eventi.append({"t": str(ric["aggiornato"])[:16], "tipo": "errore" if r_err else "analisi", "agente": "Agente Ad Library", "piano": "ricerca",
                       "nome_piano": "Ricerca prodotto", "testo": f"Ad Library: {r_err[0]}" if r_err else f"{ric.get('annunci', 0)} annunci letti, {len(ric.get('store', []))} store"})
    # profili analizzati su ordine dall'Ufficio
    for md in sorted((PAGINE / "_scout" / "profili").glob("*.md")):
        righe = md.read_text(encoding="utf-8").splitlines()
        m = re.search(r"Analisi del (\d\d)/(\d\d)/(\d{4}) (\d\d:\d\d)", righe[1] if len(righe) > 1 else "")
        if m:
            t = datetime(int(m[3]), int(m[2]), int(m[1]), int(m[4][:2]), int(m[4][3:]), tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo("Europe/Rome"))
            eventi.append({"t": t.strftime("%Y-%m-%dT%H:%M"), "tipo": "analisi", "agente": "Scout virale", "piano": "ricerca", "nome_piano": "Ricerca prodotto",
                           "testo": righe[0].lstrip("# "),
                           "link": f"https://github.com/yassineben2004-droid/auto-edit-post/blob/main/pagine/_scout/profili/{md.name}"})
    eventi.sort(key=lambda e: e["t"], reverse=True)
    for p in (direzione, ricerca, validaz, studio):
        p["eventi"] = [e for e in eventi if e.get("piano") == p["id"]][:10]
    direzione["eventi"] = [e for e in eventi if e["tipo"] == "errore"][:10]
    # Finanza: i numeri veri (Stripe) li legge l'app dalla Centrale, qui solo il team
    finanza = {**fisso("finanza", "verde", [], [], {}), "tipo": "finanza"}
    ads = {**fisso("ads", "grigio", [], [], {}), "tipo": "ads"}
    brand = {**fisso("brand", "verde", [], [], {}), "tipo": "brand"}   # store e bozze: li legge l'app dalla Centrale   # numeri veri da Meta: li legge l'app dalla Centrale
    cantieri = [{"id": f"cantiere-{i}", "tipo": "cantiere", "nome": c["nome"], "sottotitolo": c["sottotitolo"], "stato": "grigio",
                 "allarmi": [], "kpi": [], "agenti": []} for i, c in enumerate(cfg.get("in_costruzione", []))]
    # i 4 manager: ognuno vede lo stato dei suoi piani (il Boss li legge per i briefing)
    sotto = [finanza, ads, brand, ricerca, validaz, studio] + stores + cantieri
    for a, conf in zip(direzione["agenti"], cfg["direzione"]["agenti"]):
        g = conf.get("gestisce")
        if not g:
            continue
        miei = [p for p in sotto if p["id"] in g or p["tipo"] in g]
        a["gestisce"] = [p["id"] for p in miei]
        a["stato"] = "rosso" if any(p["stato"] == "rosso" for p in miei) else "giallo" if any(p["stato"] == "giallo" for p in miei) else "verde"
        a["righe"] = [f"{p['nome']}: " + ("tutto ok" if p["stato"] in ("verde", "grigio") and not p["allarmi"] else (p["allarmi"] or ["da controllare"])[0])
                      for p in miei][:10]
    out = {"generato": adesso.strftime("%Y-%m-%dT%H:%M"), "eventi": eventi[:40],
           "piani": [direzione] + cantieri + [brand, finanza, ads, ricerca, validaz, studio] + stores
                    + [{"id": "lobby", "tipo": "lobby", "nome": "Lobby", "sottotitolo": "Approvazioni · Centrale", "stato": "verde",
                        "allarmi": [], "kpi": [], "agenti": []}]}
    return out


def scrivi():
    out = costruisci()
    f = PAGINE / "_ufficio" / "dati.json"
    f.parent.mkdir(exist_ok=True)
    prima = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    if {k: v for k, v in prima.items() if k != "generato"} == {k: v for k, v in out.items() if k != "generato"}:
        return False
    f.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    _manda_allarmi(out)
    return True


GRAVE = re.compile(r"bloccat|vuota|permesso|scadut", re.I)


def _manda_allarmi(out):
    """Allarmi gravi dei piani (coda vuota, pubblicazione bloccata, permessi/token) → notifica sul telefono."""
    lista = [{"piano": p["id"], "nome": p["nome"], "testo": a} for p in out["piani"]
             if p["id"] != "direzione" for a in (p.get("allarmi") or []) if GRAVE.search(a)]
    if not lista:
        return
    try:
        import sys
        sys.path.insert(0, str(BASE))
        import ufficio_client
        r = ufficio_client.allarmi(lista)
        print("ufficio: allarmi", r)
    except Exception as e:
        print("ufficio: allarmi non inviati:", e)


if __name__ == "__main__":
    print("scritto" if scrivi() else "niente di nuovo", PAGINE / "_ufficio" / "dati.json")
