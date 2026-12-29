"""Agente VALIDAZIONE — decide (proponendo a Yasso) KILL / STORE / SCALA per ogni prodotto in test. Gratis, GitHub Actions.

Regole del metodo Mani + TTPAnt (skill metodo-dropshipping-organico):
  - prodotto = parola chiave della CTA ("Commenta FUOCO" → FUOCO), così una pagina multi-prodotto si valuta prodotto per prodotto
  - OUTLIER = reel che fa almeno 3 volte la mediana del suo prodotto, con un minimo assoluto
    (views ≥ 10.000; finché Meta non dà le views — permesso insights — si usano i like: ≥ 100)
  - KILL    = 15 reel senza outlier, oppure 25 reel con meno di 2 outlier (mai se ha già ≥ 10 commenti con la parola: c'è domanda,
              e mai prima di 4 giorni dal primo reel: i reel hanno bisogno di tempo per prendere views)
  - RILANCIA = numeri da kill ma ≥ 10 persone hanno chiesto il prodotto (anche mesi fa): nuovo angolo/format, non si uccide
  - STORE   = domanda vera: ≥ 20 commenti con la parola chiave, oppure un reel ≥ 80.000 views — se la pagina non ha ancora il sito
  - SCALA   = pagina con sito e ≥ 50 commenti-parola in 7 giorni, oppure ≥ 3 outlier, oppure ≥ 300.000 views in 7 giorni
              → 3-6 account sullo stesso prodotto (struttura vincente, nuovo angolo, variante, paese)
Ogni proposta va all'Ufficio della Centrale (Yasso approva dal telefono). Quando approva un KILL, al giro dopo
l'agente mette i prefissi di quel prodotto in `sospesi` della pagina: i suoi reel non escono più.

A mano: python piattaforma.py validazione [--senza-invio]    Report: pagine/_validazione/REPORT.md
"""
import csv
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

SOGLIE = {"kill_reel": 15, "kill_salvo_cta": 10, "kill_giorni_min": 4, "kill_reel_esteso": 25, "outlier_x": 3, "outlier_views": 10000, "outlier_like": 100,
          "store_cta": 20, "store_views": 80000, "scala_cta_7g": 50, "scala_outlier": 3, "scala_views_7g": 300000}


def _num(v):
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _parola(testo):
    m = re.search(r"[Cc]ommenta\s+[«\"']?([A-ZÀ-Ü]{3,})", str(testo or ""))
    return m[1] if m else ""


def _prefisso(reel):
    m = re.match(r"[a-z]+", reel.lower())
    return m[0] if m else reel[:3].lower()


def domanda_storica(stato, parola):
    """Tutti i commenti con la parola chiave a cui il bot ha già risposto, da sempre (non solo gli ultimi 14 giorni).
    Senza questo, Lanella/PECORA a fine dicembre risultava "zero domanda" pur avendo avuto 20 richieste a inizio mese."""
    return sum(1 for x in (stato.get("risposte") or {}).values()
               if x.get("esito") == "inviato" and str(x.get("parola", "")).upper() == parola.upper())


def valuta_prodotto(righe, ha_sito, adesso, S=SOGLIE, storica=0):
    """righe = reel di UN prodotto (dal CSV delle statistiche). Ritorna metriche + verdetto."""
    tutte = len(righe)
    # reel senza numeri (errore di lettura, permesso mancante) NON contano come zero: si scartano
    righe = [r for r in righe if _num(r.get("views")) is not None or _num(r.get("like")) is not None]
    if not righe or len(righe) < 0.6 * tutte:
        return {"reel": tutte, "metrica": "—", "mediana": 0, "outlier": 0, "migliori": [], "cta": 0, "cta_7g": 0,
                "views_7g": 0, "views_max": 0, "prefissi": [], "verdetto": "dati_mancanti", "mancano_al_kill": 0,
                "acquisto": 0, "domanda_totale": storica}
    views = [_num(r.get("views")) for r in righe]
    usa_views = sum(v is not None and v > 0 for v in views) >= max(3, len(righe) // 2)
    met = [(_num(r.get("views")) if usa_views else _num(r.get("like"))) or 0 for r in righe]
    minimo = S["outlier_views"] if usa_views else S["outlier_like"]
    med = median(met) if met else 0
    outlier = [r for r, v in zip(righe, met) if v >= max(minimo, S["outlier_x"] * max(med, 1))]
    cta = sum(int(_num(r.get("commenti_cta")) or 0) for r in righe)
    acquisto = sum(int(_num(r.get("commenti_acquisto")) or _num(r.get("commenti_cta")) or 0) for r in righe)
    domanda = max(acquisto, cta, storica)      # chi vuole comprare: parola chiave o "quanto costa?", anche nel passato
    sett = adesso - timedelta(days=7)

    def recente(r):
        try:
            return datetime.fromisoformat(r["pubblicato"][:16].replace(" ", "T")) >= sett
        except (KeyError, ValueError):
            return False
    cta7 = sum(int(_num(r.get("commenti_cta")) or 0) for r in righe if recente(r))
    v7 = sum((_num(r.get("views")) or 0) for r in righe if recente(r)) if usa_views else 0
    vmax = max((_num(r.get("views")) or 0) for r in righe) if usa_views else 0
    n = len(righe)
    def quando(r):
        try:
            return datetime.fromisoformat(r["pubblicato"][:16].replace(" ", "T"))
        except (KeyError, ValueError):
            return adesso
    giorni_test = (adesso - min(map(quando, righe))).days
    if ha_sito and (cta7 >= S["scala_cta_7g"] or len(outlier) >= S["scala_outlier"] or v7 >= S["scala_views_7g"]):
        verdetto = "scala"
    elif not ha_sito and (domanda >= S["store_cta"] or vmax >= S["store_views"]):
        verdetto = "store"
    elif giorni_test >= S["kill_giorni_min"] and ((n >= S["kill_reel"] and not outlier) or (n >= S["kill_reel_esteso"] and len(outlier) < 2)):
        # domanda vera avuta ma reel fermi: è il contenuto che si è stancato, non il prodotto
        verdetto = "kill" if domanda < S["kill_salvo_cta"] else "rilancia"
    elif outlier and n < S["kill_reel_esteso"]:
        verdetto = "continua_esteso"      # c'è un outlier: si arriva a 25 video
    else:
        verdetto = "continua"
    return {"reel": n, "metrica": "views" if usa_views else "like", "mediana": round(med), "outlier": len(outlier),
            "migliori": sorted(({"reel": r["reel"], "link": r.get("link", ""), "valore": round(v)} for r, v in zip(righe, met)),
                               key=lambda x: -x["valore"])[:3],
            "cta": cta, "cta_7g": cta7, "acquisto": acquisto, "domanda_totale": domanda, "views_7g": round(v7), "views_max": round(vmax),
            "prefissi": sorted({_prefisso(r["reel"]) for r in righe}), "verdetto": verdetto, "giorni_test": giorni_test,
            "mancano_al_kill": max(0, (S["kill_reel_esteso"] if outlier else S["kill_reel"]) - n)}


def _applica_kill_approvati(P, U, cartella):
    """Decisioni KILL approvate da Yasso → prefissi in `sospesi` della pagina (idempotente)."""
    f = cartella / "decisioni.json"
    stato = json.loads(f.read_text()) if f.exists() else {"dopo": "2026-12-01T00:00:00Z", "fatti": []}
    try:
        dec = U.decisioni(stato["dopo"]).get("decisioni", [])
    except Exception as e:  # noqa: BLE001
        print(f"validazione: non leggo le decisioni ({str(e)[:150]})")
        return []
    fatti = []
    for d in dec:
        stato["dopo"] = max(stato["dopo"], str(d.get("deciso") or stato["dopo"]))
        dati = d.get("dati") or {}
        if d.get("tipo") != "kill" or d.get("stato") != "si" or d.get("agente") != "validazione" or d["id"] in stato["fatti"]:
            continue
        pag, pref = dati.get("pagina"), [p for p in dati.get("prefissi", []) if re.fullmatch(r"[a-z]{1,12}", p)]
        y = P.PAGINE / str(pag) / "pagina.yaml"
        if not pag or not pref or not y.exists():
            continue
        testo = y.read_text(encoding="utf-8")
        m = re.search(r"^sospesi:\s*\[([^\]]*)\]", testo, re.M)
        gia = [x.strip().strip("'\"") for x in m[1].split(",") if x.strip()] if m else []
        nuovi = [p for p in pref if p not in gia]
        if nuovi:
            riga = "sospesi: [" + ", ".join(f'"{x}"' for x in gia + nuovi) + "]"
            testo = testo[:m.start()] + riga + testo[m.end():] if m else testo.rstrip("\n") + f"\n\n{riga}   # KILL approvato dall'Ufficio\n"
            y.write_text(testo, encoding="utf-8")
            fatti.append(f"{pag}: sospesi {', '.join(nuovi)} (KILL {dati.get('prodotto')})")
        stato["fatti"].append(d["id"])
    stato["fatti"] = stato["fatti"][-500:]
    f.write_text(json.dumps(stato, indent=1))
    return fatti


def validazione(P, invia=True, aggiorna_statistiche=True, adesso=None):
    import statistiche as ST
    adesso = adesso or datetime.now()
    attive = [n for n in P.elenco_pagine() if P.cfg_pagina(n).get("attiva")]
    if aggiorna_statistiche:
        ST.statistiche(P, attive, 14)
    cartella = P.PAGINE / "_validazione"
    cartella.mkdir(exist_ok=True)
    risultati = []
    for nome in attive:
        pag = P.cfg_pagina(nome)
        f = P.PAGINE / "_statistiche" / f"{nome}.csv"
        if not f.exists():
            continue
        righe = list(csv.DictReader(f.open(encoding="utf-8")))
        sito = ((pag.get("risposte") or {}).get("sito") or "").strip()
        gruppi = defaultdict(list)
        for r in righe:
            if r.get("piattaforma") == "FB":
                continue                     # su FB le metriche non sono confrontabili: valuto Instagram
            gruppi[_parola(r.get("caption")) or _prefisso(r["reel"]).upper()].append(r)
        stato = P.leggi_stato(nome)
        for prodotto, rr in gruppi.items():
            v = valuta_prodotto(rr, bool(sito), adesso, storica=domanda_storica(stato, prodotto))
            risultati.append({"pagina": nome, "nome_pagina": pag.get("nome", nome), "prodotto": prodotto, "sito": sito, **v})
    ordine = {"scala": 0, "store": 1, "rilancia": 1.5, "kill": 2, "continua_esteso": 3, "continua": 4, "dati_mancanti": 5}
    risultati.sort(key=lambda r: (ordine[r["verdetto"]], r["pagina"]))
    ETI = {"scala": "🚀 SCALA", "store": "🛒 APRI STORE", "kill": "🪦 KILL", "rilancia": "🔁 RILANCIA (domanda c'è, cambia angolo)", "continua_esteso": "⭐ continua fino a 25", "continua": "🧪 continua",
           "dati_mancanti": "⚠️ Meta non dà i numeri"}
    md = [f"# Validazione — {adesso:%d/%m/%Y %H:%M}",
          "Regole Mani + TTPAnt: kill a 15 reel senza outlier (25 se c'è un outlier), store a 20 commenti-parola o 80k views, "
          "scala con sito e 50 commenti-parola/7gg, 3 outlier o 300k views/7gg. Outlier = 3× la mediana del prodotto.", "",
          "| pagina | prodotto | reel | metrica | mediana | outlier | commenti parola (7gg) | vogliono comprare (da sempre) | verdetto |", "|---|---|---|---|---|---|---|---|---|"]
    md += [f"| {r['nome_pagina']} | {r['prodotto']} | {r['reel']} | {r['metrica']} | {r['mediana']} | {r['outlier']} | "
           f"{r['cta']} ({r['cta_7g']}) | {r['domanda_totale']} | {ETI[r['verdetto']]} |" for r in risultati]
    if any(r["metrica"] == "like" for r in risultati):
        md += ["", "Nota: Meta non restituisce le views dei reel (manca il permesso insights), quindi l'outlier si misura sui like."]
    (cartella / "REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (cartella / "report.json").write_text(json.dumps({"aggiornato": adesso.isoformat(timespec="minutes"), "prodotti": risultati},
                                                       ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n".join(md))
    if not invia:
        return risultati
    import ufficio_client as U
    for x in _applica_kill_approvati(P, U, cartella):
        print("applicato:", x)
    settimana = adesso.strftime("%G-W%V")
    for r in risultati:
        pid = f"{r['pagina']}-{r['prodotto'].lower()}"
        stato = {"scala": "validato", "store": "validato"}.get(r["verdetto"])
        try:
            U.prodotto(id=pid, nome=f"{r['prodotto'].title()} ({r['nome_pagina']})", brand=r["nome_pagina"], stato=stato,
                       agente="validazione", evento=f"validazione: {r['verdetto']}",
                       scheda={"reel_pubblicati": r["reel"], "outlier": r["outlier"], f"mediana_{r['metrica']}": r["mediana"],
                               "commenti_parola": r["cta"], "vogliono_comprare": r["domanda_totale"], "verdetto_validazione": ETI[r["verdetto"]],
                               "migliori_reel": "\n".join(f"{m['valore']} {r['metrica']} · {m['link']}" for m in r["migliori"])})
            if r["verdetto"] not in ("kill", "store", "scala"):
                continue
            migliori = "\n".join(f"• {m['reel']}: {m['valore']} {r['metrica']} {m['link']}" for m in r["migliori"])
            if r["verdetto"] == "kill":
                tit = f"Kill «{r['prodotto'].title()}» su {r['nome_pagina']}? {r['reel']} reel, {r['outlier']} outlier"
                testo = (f"Mediana {r['mediana']} {r['metrica']}, commenti con la parola: {r['cta']}.\n"
                         f"Se approvi metto in pausa i reel che iniziano con: {', '.join(r['prefissi'])}.\n"
                         f"Prima di uccidere il prodotto si può provare un format nuovo (leva: angolo, concept, variante, paese).\n{migliori}")
            elif r["verdetto"] == "store":
                tit = f"Apri lo store per «{r['prodotto'].title()}» ({r['nome_pagina']})? {r['cta']} commenti con la parola"
                testo = (f"Domanda vera: {r['cta']} commenti con la parola chiave, reel migliore {r['views_max'] or '—'} views.\n"
                         f"Se approvi preparo il sito col motore degli store (pagina unica, bundle, FAQ, pagine legali).\n{migliori}")
            else:
                tit = f"Scala «{r['prodotto'].title()}» ({r['nome_pagina']})? {r['cta_7g']} commenti in 7 giorni, {r['outlier']} outlier"
                testo = (f"Proposta: 3-6 account sullo stesso prodotto (struttura vincente, nuovo angolo, variante, nuovo paese), "
                         f"più varianti dei reel migliori.\n{migliori}")
            U.proponi(r["verdetto"], tit, testo, prodotto=pid, agente="validazione",
                      chiave_unica=f"val:{r['pagina']}:{r['prodotto']}:{r['verdetto']}:{settimana}",
                      dati={"pagina": r["pagina"], "prodotto": r["prodotto"], "prefissi": r["prefissi"], "verdetto": r["verdetto"]})
        except Exception as e:  # noqa: BLE001
            print(f"ufficio non raggiungibile: {str(e)[:200]}")
            break
    return risultati


def una_volta_al_giorno(P):
    ora = datetime.now(ZoneInfo(P.cfg_generale()["fuso_orario"]))
    f = P.PAGINE / "_validazione" / "report.json"
    if ora.hour < 7 or ora.minute < 30 and ora.hour == 7:
        return
    if f.exists() and json.loads(f.read_text())["aggiornato"][:10] == datetime.now().strftime("%Y-%m-%d"):
        return
    validazione(P)
