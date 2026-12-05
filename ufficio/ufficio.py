"""Ufficio Dropshipping 3D: legge i dati veri del bot e scrive ufficio/ufficio.html.
Uso: python ufficio/ufficio.py                (dal repo)
     python ufficio.py --online              (senza clonare: scarica solo i file che servono da GitHub)"""
import argparse, csv, io, json, re, urllib.error, urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

QUI = Path(__file__).resolve().parent
GREZZO = "https://raw.githubusercontent.com/yassineben2004-droid/auto-edit-post/main/"
API = "https://api.github.com/repos/yassineben2004-droid/auto-edit-post/contents/pagine"
a = argparse.ArgumentParser(); a.add_argument("--online", action="store_true"); a.add_argument("--note"); a.add_argument("--out")
x = a.parse_args()


def leggi(p):
    if x.online:
        try:
            return urllib.request.urlopen(GREZZO + p, timeout=60).read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return ""
            raise
    f = QUI.parent / p
    return f.read_text(encoding="utf-8") if f.exists() else ""


def pagine():
    if x.online:
        return [d["name"] for d in json.load(urllib.request.urlopen(API, timeout=60)) if d["type"] == "dir" and d["name"][0] != "_"]
    return sorted(p.parent.name for p in (QUI.parent / "pagine").glob("*/pagina.yaml"))


adesso = datetime.now(ZoneInfo("Europe/Rome"))
settimana = (adesso - timedelta(days=7)).strftime("%Y-%m-%d %H:%M")
scout = json.loads(leggi("pagine/_scout/report.json") or '{"pagine":{},"aggiornato":"mai"}')
classifica = leggi("pagine/_statistiche/CLASSIFICA.md")
note = json.loads(Path(x.note).read_text()) if x.note else {}
data_cl = (re.search(r"# Classifica — (\S+)", classifica) or [None, "mai"])[1]


def migliori(titolo, sezione):
    m = re.search(rf"### {sezione}[^\n]*\n\|[^\n]*\n\|[-|]*\n((?:\|[^\n]*\n)+)", titolo)
    return [[c.strip() for c in r.strip("|").split("|")] for r in m[1].splitlines()] if m else []


COLORI = ["#4b8fe8", "#e0584f", "#38b27a", "#e39b34", "#a266e0", "#2fb7c4", "#e06aa6", "#8fae3c", "#c9805a"]
stanze, tutti_allarmi, spente, tot = [], [], [], [0, 0, 0]
for nome in pagine():
    testo = leggi(f"pagine/{nome}/pagina.yaml")
    if not testo:
        continue
    pag = yaml.safe_load(testo)
    if not pag.get("attiva"):
        spente.append(pag.get("nome", nome)); continue
    st = json.loads(leggi(f"pagine/{nome}/stato.json") or "{}")
    coda = list(csv.DictReader(io.StringIO(leggi(f"pagine/{nome}/coda/coda.csv"))))
    usati = set(st.get("usati", [])) | set(st.get("scartati", {}))
    sosp = tuple(str(s) for s in pag.get("sospesi") or [])
    pronti = [r for r in coda if r["id"] not in usati and not (sosp and Path(r.get("origine", "")).stem.startswith(sosp))]
    orari = (pag.get("orari") or {}).get("ogni_giorno", [])
    giorni = len(pronti) / max(len(orari), 1)
    turni = [(k, v) for k, v in sorted(st.get("turni", {}).items()) if k >= settimana]
    ok = [(k, v) for k, v in turni if v.get("esito") == "pubblicato"]
    ko = [(k, v) for k, v in turni if v.get("esito") in ("mancato", "coda_vuota")]
    tot = [tot[0] + len(ok), tot[1] + len(ko), tot[2] + len(pronti)]
    allarmi = []
    if giorni < 2:
        allarmi.append(f"Coda quasi finita: {len(pronti)} video ({giorni:.1f} giorni)")
    if len(ko) > 2:
        allarmi.append(f"{len(ko)} turni saltati negli ultimi 7 giorni")
    tutti_allarmi += [f"{pag['nome']}: {m}" for m in allarmi]
    sez = next((s for s in classifica.split("\n## ") if s.startswith(pag["nome"] + " —")), "")
    analisi = [f"Prodotto migliore: {r[0]} (mediana {r[2]}, {r[1]} reel)" for r in migliori(sez, "Prodotto")[:1]]
    analisi += [f"Audio migliore: {r[0]} (mediana {r[2]})" for r in migliori(sez, "Audio")[:1]]
    analisi += [f"Orario migliore: {r[0]} (mediana {r[2]})" for r in migliori(sez, "Orario")[:1]]
    sc = scout["pagine"].get(nome, {})
    trial = pag.get("trial") or {}
    stanze.append({"id": nome, "nome": pag["nome"], "colore": COLORI[len(stanze) % len(COLORI)], "allarmi": allarmi, "team": [
        {"ruolo": "Responsabile contenuti", "righe": [f"{len(pronti)} video pronti, copertura {giorni:.1f} giorni"]
            + [f"Prossimo: {Path(r.get('origine') or r.get('file', '')).stem}" for r in pronti[:1]]},
        {"ruolo": "Addetto pubblicazione", "righe": [f"{len(ok)} reel usciti in 7 giorni, {len(ko)} saltati", f"{len(orari)} orari al giorno"]
            + ([f"Trial reel alle {', '.join(trial.get('orari', []))}"] if trial.get("attivo") else ["Trial reel spenti"])
            + [f"Ultimo ({k[5:]}): {v.get('link', '')}" for k, v in ok[-1:]]},
        {"ruolo": f"Analista (classifica del {data_cl})", "righe": analisi or ["Ancora nessuna classifica per questo store"]},
        {"ruolo": "Osservatore competitor", "righe": [f"{r['n']}. @{r['profilo']} x{r['x']} {r['link']}" for r in sc.get("trovati", [])[:4]]
            or [f"Niente sopra la media. Profili non letti: {len(sc.get('errori', []))}/{sc.get('profili', 0)}"]},
    ]})

proposte = []
for s in stanze:
    righe = s["team"][2]["righe"]
    if righe[0].startswith("Prodotto"):
        proposte.append(f"{s['nome']}: più varianti sul vincente. " + " · ".join(righe[:2]))
viste = [f"{n}: @{r['profilo']} x{r['x']} {r['link']}" for n, p in scout["pagine"].items() for r in p.get("trovati", [])[:2]]
rotti = sum(len(p.get("errori", [])) for p in scout["pagine"].values())
stanze.insert(0, {"id": "coordinamento", "breve": "Coordinamento", "nome": "Coordinamento e controllo", "colore": "#f2c14e", "allarmi": tutti_allarmi, "team": [
    {"ruolo": "Direttore operativo", "righe": note.get("coordinamento") or [f"{len(stanze)} store attivi", f"{tot[2]} video pronti in tutto"]},
    {"ruolo": "Controllo qualità", "righe": [f"{tot[0]} reel usciti e {tot[1]} turni saltati in 7 giorni"]},
    {"ruolo": "Controllo code", "righe": tutti_allarmi or ["Nessun allarme"]},
    {"ruolo": "Store in pausa", "righe": spente or ["Nessuno"]}]})
stanze.insert(1, {"id": "rs", "breve": "Ricerca e sviluppo", "nome": "Ricerca, sviluppo e miglioramento", "colore": "#7ce0d0",
    "allarmi": [f"Scout: {rotti} profili non leggibili (ultimo giro {scout['aggiornato']})"] if rotti else [], "team": [
    {"ruolo": "Ricerca virali", "righe": viste[:6] or ["Ancora nessun video sopra la media trovato"]},
    {"ruolo": "Sviluppo creativo", "righe": note.get("creativo") or ["Reel animati in codice: mascotte Squalino (PijamaMania), primo episodio pronto"]},
    {"ruolo": "Miglioramento", "righe": note.get("miglioramento") or proposte or ["In attesa di una classifica"]},
    {"ruolo": "Esperimenti", "righe": ["Trial reel su PijamaMania: confrontarli con i reel normali dopo 7 giorni"]}]})

dati = json.dumps({"aggiornato": adesso.strftime("%d/%m %H:%M"), "stanze": stanze}, ensure_ascii=False).replace("<", "\\u003c")
modello = leggi("ufficio/modello.html")
out = Path(x.out) if x.out else QUI / "ufficio.html"
out.write_text(modello.replace("/*DATI*/null", dati), encoding="utf-8")
print(out, "-", len(stanze), "stanze;", len(tutti_allarmi), "allarmi")
for m in tutti_allarmi:
    print(" -", m)
