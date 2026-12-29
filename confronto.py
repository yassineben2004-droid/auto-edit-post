"""CONFRONTO A PARI ETÀ + COMMENTI D'ACQUISTO (dal 29/12/2026).

Un reel di 7 giorni ha per forza più views di uno di ieri: qui ogni reel si giudica a 24h, 72h e 7 giorni,
contro la mediana degli altri reel dello stesso prodotto ALLA STESSA ETÀ.
Ordine d'importanza: persone che vogliono comprare → quanto lo guardano (ritenzione) → views.

Verdetto per reel (dalle 72h in poi):
  TIENI          = 2+ persone interessate all'acquisto, oppure views ≥ 3× la mediana (e almeno 1.000)
  CAMBIA UNA COSA = promette ma non basta: dice QUALE cosa cambiare (hook, corpo, offerta/CTA) lasciando il resto uguale
  STOP           = niente di tutto questo: non farne altre varianti
Il KILL del prodotto resta a validazione.py e lo approva sempre Yasso.

Lo storico sta in pagine/_statistiche/storico.json, lo aggiorna statistiche.py a ogni giro.
"""
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import median

ETA = (24, 72, 168)
GIORNI_STORICO = 60
MIN_VIEWS = 300         # sotto queste views un "2 volte gli altri" è solo rumore
MIN_PARI = 5            # sotto questo numero di reel confrontabili la mediana non vuol dire niente

# "quanto costa?", "dove si compra?", "lo voglio", "mi mandi il link?"… ma non "quanto è carino"
ACQUISTO = re.compile(
    r"\b(quanto\s+(cost\w+|viene|vengono|vien)|(che|qual\s*[eè]\s*il)\s+prezzo|prezzo|prezzi|costo|"
    r"dove\s+(l[oaie]\s+|si\s+|posso\s+|la\s+|l')?\s*(compr\w+|trov\w+|acquist\w+|ordin\w+|prend\w+|pres\w+|hai\s+pres\w+|vend\w+)|"
    r"come\s+(l[oaie]\s+|si\s+|posso\s+|faccio\s+(a|ad|per)\s+)?\s*(compr\w+|acquist\w+|ordin\w+|aver\w+)|"
    r"(l[oaie]|ne)\s+(voglio|vorrei|compro|prendo|ordino)|(voglio|vorrei)\s+(comprar\w+|acquistar\w+|ordinar\w+|prender\w+)|"
    r"(mand\w+|invi\w+|pass\w+|hai|avete|aspetto|metti|mettete)\s+(\w+\s+)?(il\s+)?link|link\s*(please|per\s+favore|grazie|\?)|"
    r"sped(ite|izione|izioni)|disponibil\w+|"
    r"how\s+much|price|where\s+(can\s+i|to|do\s+i|did\s+you)\s+(buy|get|find)|i\s+(want|need)\s+(this|it|one)|link\s+please)\b"
    r"|^\s*(quanto|link|info|prezzo)\s*[?!. ]*$", re.I)
NEGATIVO = re.compile(r"\b(truffa|scam|fake|non\s+(l[oaie]\s+)?(compr\w+|prend\w+|vorrei|voglio)|mai\s+arrivat\w+|non\s+(è|e'|mi\s+è)\s+arrivat\w+|"
                      r"rimborso|non\s+funziona\w*)\b", re.I)


def vuole_comprare(testo, parola=""):
    """True se il commento è di qualcuno che vuole il prodotto (parola chiave oppure domanda d'acquisto)."""
    t = (testo or "").strip()
    if not t or NEGATIVO.search(t):
        return False
    if parola and re.search(rf"(?<!\w){re.escape(parola)}(?!\w)", t, re.I):
        return True
    return bool(ACQUISTO.search(t))


def interessati(commenti, parola="", nostri=()):
    """Quante PERSONE diverse vogliono comprare. commenti = [(autore, testo)]; chi commenta 3 volte vale 1."""
    nostri = {str(n).lower() for n in nostri if n}
    chi = set()
    for i, (autore, testo) in enumerate(commenti):
        a = str(autore or "").lower()
        if a and a in nostri:
            continue
        if vuole_comprare(testo, parola):
            chi.add(a or f"anonimo{i}")
    return len(chi)


def _n(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _quando(s):
    return datetime.fromisoformat(str(s)[:16].replace(" ", "T"))


def registra(storico, pagina, righe, adesso, parola_di):
    """Aggiunge allo storico una foto dei numeri di oggi per ogni reel. adesso = ora italiana senza fuso."""
    pag = storico.setdefault(pagina, {})
    for r in righe:
        v = _n(r.get("views"))
        if v is None or not r.get("media_id"):
            continue
        ore = round((adesso - _quando(r["pubblicato"])).total_seconds() / 3600, 1)
        if ore < 0:
            continue
        x = pag.setdefault(str(r["media_id"]), {"p": r["pubblicato"], "r": r["reel"], "l": r.get("link", ""),
                                                "k": parola_di(r), "f": r.get("piattaforma", "IG"), "s": []})
        acq = _n(r.get("commenti_acquisto"))
        if acq is None:
            acq = _n(r.get("commenti_cta")) or 0
        punto = [ore, int(v), int(_n(r.get("like")) or 0), int(acq), _n(r.get("ritenzione"))]
        x["s"] = sorted([p for p in x["s"] if abs(p[0] - ore) >= 1] + [punto], key=lambda p: p[0])
    limite = adesso - timedelta(days=GIORNI_STORICO)
    for k in [k for k, x in pag.items() if _quando(x["p"]) < limite]:
        del pag[k]
    return storico


def a_eta(reel, ore):
    """Views che il reel aveva a quell'età (interpolate fra due letture). None se non ci è ancora arrivato."""
    prima = [0.0, 0]
    for p in reel["s"]:
        if p[0] >= ore:
            # prima lettura molto dopo l'età chiesta: l'interpolazione inventerebbe il numero
            if p[0] - prima[0] > 60 and p[0] - ore > 12:
                return None
            quota = (ore - prima[0]) / max(p[0] - prima[0], 0.1)
            return round(prima[1] + (p[1] - prima[1]) * quota)
        prima = p
    # l'ultima lettura è di poco sotto l'età chiesta: vale lei
    return prima[1] if reel["s"] and ore - prima[0] <= ore * 0.1 else None


def giudica(storico_pagina, adesso):
    """Verdetto di ogni reel della pagina, dal più forte al più debole."""
    gruppi = defaultdict(list)
    for x in storico_pagina.values():
        gruppi[(x["k"], x.get("f", "IG"))].append(x)
    out = []
    for (prodotto, piatt), reel in gruppi.items():
        med = {}
        for e in ETA:
            vv = [v for v in (a_eta(x, e) for x in reel) if v is not None]
            med[e] = median(vv) if len(vv) >= MIN_PARI else None
        rit = [x["s"][-1][4] for x in reel if x["s"] and x["s"][-1][4]]
        med_rit = median(rit) if len(rit) >= MIN_PARI else None
        muti = len(reel) >= MIN_PARI and not any(x["s"] and x["s"][-1][1] for x in reel)   # Meta dà zero a tutti: numeri non veri
        for x in reel:
            if not x["s"]:
                continue
            ult = x["s"][-1]
            eta = (adesso - _quando(x["p"])).total_seconds() / 3600
            v = {e: a_eta(x, e) for e in ETA}
            # l'età più alta raggiunta per cui esiste un confronto
            base = next((e for e in reversed(ETA) if v[e] is not None and med[e] is not None), None)
            volte = round(v[base] / max(med[base], 1), 1) if base else None
            acq, r = ult[3], ult[4]
            perche, cambia = "", ""
            if acq >= 2 or (base and base >= 72 and volte >= 3 and v[base] >= 1000):
                verdetto = "tieni"
                perche = f"{acq} persone vogliono comprare" if acq >= 2 else f"{volte}× gli altri a {base}h"
            elif muti:
                verdetto, perche = "presto", "Meta dà zero views a tutti i reel: numeri da verificare"
            elif eta < 72 or not base or base < 72:
                verdetto = "presto"
                perche = "meno di 72 ore" if eta < 72 else "pochi reel per confrontarlo"
            elif acq == 1 or (volte >= 1.5 and v[base] >= MIN_VIEWS) or (volte >= 1 and r and med_rit and r >= 1.25 * med_rit):
                verdetto = "cambia"
                if volte >= 1.5 and r and med_rit and r < 0.8 * med_rit:
                    cambia = "corpo: hook ok, ma se ne vanno presto (accorcia, mostra prima il prodotto)"
                elif volte >= 1.5 and not acq:
                    cambia = "offerta/CTA: lo guardano ma nessuno chiede (altra promessa o altro angolo)"
                elif r and med_rit and r >= 1.25 * med_rit:
                    cambia = "hook: chi resta lo guarda, ma in pochi si fermano (stesso video, nuovi primi 2 secondi)"
                else:
                    cambia = "hook: qualcuno lo vuole ma lo vedono in pochi (nuovi primi 2 secondi)"
                perche = f"{volte}× gli altri a {base}h, {acq} interessati"
            else:
                verdetto, perche = "stop", f"{volte}× gli altri a {base}h, nessuno chiede"
            out.append({"reel": x["r"], "link": x["l"], "prodotto": prodotto, "piattaforma": piatt, "pubblicato": x["p"],
                        "v24": v[24], "v72": v[72], "v168": v[168], "views": ult[1], "acquisto": acq, "ritenzione": r,
                        "volte": volte, "eta_confronto": base, "verdetto": verdetto, "perche": perche, "cambia": cambia})
    ordine = {"tieni": 0, "cambia": 1, "presto": 2, "stop": 3}
    out.sort(key=lambda z: (ordine[z["verdetto"]], -z["acquisto"], -(z["volte"] or 0), -z["views"]))
    return out


ETI = {"tieni": "✅ TIENI", "cambia": "🔧 CAMBIA UNA COSA", "presto": "⏳ non si può dire", "stop": "⛔ STOP"}


def scrivi(cartella, storico, nomi, adesso, giorni=14):
    """Aggiorna storico.json, VERDETTI.md e verdetti.json (solo i reel degli ultimi `giorni`)."""
    (cartella / "storico.json").write_text(json.dumps(storico, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    limite = adesso - timedelta(days=giorni)
    md = [f"# Verdetti reel — {adesso:%d/%m/%Y %H:%M}",
          "Ogni reel contro gli altri dello stesso prodotto alla stessa età (24h, 72h, 7 giorni). "
          "Conta prima chi vuole comprare, poi quanto lo guardano, poi le views."]
    dati = {"aggiornato": adesso.isoformat(timespec="minutes"), "pagine": {}}
    for pagina in sorted(storico):
        vv = [v for v in giudica(storico[pagina], adesso) if _quando(v["pubblicato"]) >= limite]
        if not vv:
            continue
        conta = {k: sum(v["verdetto"] == k for v in vv) for k in ETI}
        dati["pagine"][pagina] = {"conta": conta, "interessati": sum(v["acquisto"] for v in vv), "reel": vv}
        md += [f"\n## {nomi.get(pagina, pagina)} — {len(vv)} reel: " + ", ".join(f"{ETI[k]} {n}" for k, n in conta.items() if n),
               "| verdetto | reel | 24h | 72h | 7gg | × pari età | vogliono comprare | ritenzione | cosa fare |", "|---|---|---|---|---|---|---|---|---|"]
        n_ = lambda z: "—" if z is None else z
        for v in [v for v in vv if v["verdetto"] != "stop"][:15] + [v for v in vv if v["verdetto"] == "stop"][:5]:
            md.append(f"| {ETI[v['verdetto']]} | [{v['reel'][:32]}]({v['link']}) | {n_(v['v24'])} | {n_(v['v72'])} | {n_(v['v168'])} | {n_(v['volte'])} | "
                      f"{v['acquisto']} | {str(round(v['ritenzione'] * 100)) + '%' if v['ritenzione'] else '—'} | {v['cambia'] or v['perche']} |")
    (cartella / "VERDETTI.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (cartella / "verdetti.json").write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
    return dati
