#!/usr/bin/env python3
"""Revisore — ultimo controllo prima di ogni push. Non modifica niente: legge e dà un verdetto.

    python revisore.py            controlla commit e modifiche non ancora su origin/main
    python revisore.py --tutto    applica i controlli delle code a tutte le pagine attive, non solo a quelle toccate

Esce con 1 se c'è almeno un BLOCCO (non fare push), con 0 se ci sono solo avvisi.
Ogni controllo nasce da un errore già successo: vedi "Errori già successi" in CLAUDE.md.
Non prova i token né guarda i video: quello lo fa l'agente in .claude/agents/revisore.md.
"""
import csv
import io
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import yaml

import freschezza
import piattaforma as P
import suoni

BASE = Path(__file__).resolve().parent
MAIN = "origin/main"
FIRMA = "auto-edit-post@users.noreply.github.com"
TESTO = {".py", ".yml", ".yaml", ".json", ".md", ".js", ".html", ".txt", ".csv", ".sh", ".env", ".toml", ".ini", ".cfg"}
CHIAVI = re.compile(
    r"EAA[A-Za-z0-9]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|AIza[\w-]{30,}|apify_api_[A-Za-z0-9]{20,}"
    r"|\b\d{8,10}:AA[\w-]{30,}|sk-[\w-]{24,}|AKIA[0-9A-Z]{16}|BEGIN [A-Z ]*PRIVATE KEY"
    r"|sessionid[\"'\s:=]{1,4}[\w%]{20,}"
    r"|(?:token|secret|password|api_?key|chiave)\w*[\"']?\s*[:=]\s*[\"'][\w-]{24,}[\"']", re.I)
FILE_VIETATI = re.compile(r"(^|/)(\.env[^/]*|cookies?\.(txt|json)|[^/]+\.(pem|key|p12))$", re.I)
CONSEGNA = re.compile(
    r"ordinat\w+ (alle|ieri|stanotte|stamattina)|arrivat\w+ (oggi|in \d)|in (24|48) ?(h\b|ore)"
    r"|consegna (lampo|veloce|rapida|express)|ordina(te)? entro", re.I)

blocchi, avvisi = [], []


def git(*a):
    r = subprocess.run(["git", "-c", "core.quotepath=off", *a], cwd=BASE, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    return r.stdout if r.returncode == 0 else None


def vecchio(f):
    return git("show", f"{MAIN}:{f}")


def modificati():
    """File cambiati rispetto al punto in cui ci siamo staccati da main (commit, modifiche e file nuovi)."""
    base = (git("merge-base", "HEAD", MAIN) or "").strip()
    if not base:
        raise SystemExit("Non trovo origin/main: fai prima `git fetch origin main`.")
    # un file escluso dal checkout parziale non risulta cancellato: git lo sa già
    f = set((git("diff", "--name-only", "-z", base) or "").split("\0"))
    f |= set((git("ls-files", "--others", "--exclude-standard", "-z") or "").split("\0"))
    return sorted(f - {""})


def controlla_git(file):
    indietro = int((git("rev-list", "--count", f"HEAD..{MAIN}") or "0").strip())
    if indietro:
        blocchi.append(f"il bot ha salvato {indietro} commit dopo il tuo: `git pull --rebase` e ripeti il controllo")
    for riga in (git("log", f"{MAIN}..HEAD", "--format=%h%x1f%ae%x1f%ce%x1f%B%x1e") or "").split("\x1e"):
        if not riga.strip():
            continue
        h, autore, chi, msg = riga.strip().split("\x1f", 3)
        if {autore, chi} != {FIRMA}:
            blocchi.append(f"commit {h} firmato {autore}: GitHub metterebbe in attesa tutti i turni")
        if re.search(r"co-authored-by:.*anthropic", msg, re.I):
            blocchi.append(f"commit {h}: togliere la riga Co-Authored-By")
    for f in file:
        if f.startswith(".github/workflows/"):
            blocchi.append(f"{f} modificato: i workflow li cambia solo Yasso dal sito GitHub")


def controlla_segreti(file):
    for f in file:
        if FILE_VIETATI.search(f) and (BASE / f).exists():
            blocchi.append(f"{f}: file di chiavi o cookie, il repo è pubblico")
    for f in (git("ls-files", "-z") or "").split("\0") + file:
        p = BASE / f
        if not f or p.suffix.lower() not in TESTO or not p.is_file():
            continue
        t = p.read_text(encoding="utf-8", errors="ignore")
        m = CHIAVI.search(t)
        if m:      # mai stampare la chiave: i log di un repo pubblico li leggono tutti
            riga = t.count("\n", 0, m.start()) + 1
            blocchi.append(f"{f} riga {riga}: sembra una chiave ({m.group()[:4]}…)")
        if p.suffix in {".py", ".yml"} and f != "revisore.py" and re.search(r"toJSON\(\s*secrets\s*\)", t):
            (blocchi if f in file else avvisi).append(f"{f}: passa TUTTI i secret (toJSON), vanno elencati uno per uno")


def controlla_sintassi(file):
    for f in file:
        p = BASE / f
        if not p.is_file():
            continue
        try:
            if p.suffix == ".py":
                compile(p.read_text(encoding="utf-8"), f, "exec")
            elif p.suffix in {".yaml", ".yml"}:
                yaml.safe_load(p.read_text(encoding="utf-8"))
            elif p.suffix == ".json":
                json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            blocchi.append(f"{f} non si legge: {str(e).splitlines()[0][:120]}")


def controlla_stato(n):
    """Nessun reel già uscito deve sparire dallo storico o dalla coda: il bot lo ripubblicherebbe."""
    prima = vecchio(f"pagine/{n}/stato.json")
    if prima:
        persi = set(json.loads(prima).get("usati", [])) - set(P.leggi_stato(n).get("usati", []))
        if persi:
            blocchi.append(f"{n}: {len(persi)} reel già usciti tolti da stato.json, uscirebbero di nuovo")
    prima = vecchio(f"pagine/{n}/coda/coda.csv")
    if prima:
        ids = {r["id"] for r in csv.DictReader(io.StringIO(prima.lstrip("\ufeff")))}
        persi = ids - {r["id"] for r in P.leggi_coda(n)} - set(P.leggi_stato(n).get("usati", []))
        if persi:
            avvisi.append(f"{n}: {len(persi)} reel mai usciti tolti dalla coda ({', '.join(sorted(persi)[:3])})")


def controlla_coda(n, ricette, tracciati):
    st, pag, coda = P.leggi_stato(n), P.cfg_pagina(n), P.leggi_coda(n)
    for i, q in Counter(r["id"] for r in coda).items():
        if q > 1:
            blocchi.append(f"{n}: id {i} ripetuto {q} volte in coda.csv")
    fuori = set(st.get("usati", [])) | set(st.get("scartati", {}))
    attesa = [r for r in coda if r["id"] not in fuori and not P.sospeso(pag, r)]
    for r in attesa:
        f = f"pagine/{n}/coda/{r['file']}"
        if not (BASE / f).exists() and f not in tracciati and not any(t.startswith(f + "/") for t in tracciati):
            blocchi.append(f"{n}: {r['id']} è in coda ma manca il file {r['file']}")
        x = ricette.get(Path(r.get("origine") or "").stem, {})
        testi = " ".join(str(v) for v in (r.get("caption"), x.get("testo"), x.get("testi"), x.get("cta")) if v)
        m = CONSEGNA.search(testi)
        if m:
            blocchi.append(f"{n}: {r['id']} parla di tempi di consegna (\"{m.group()}\")")
        if suoni.natalizio_ora(r.get("audio_file") or ""):
            blocchi.append(f"{n}: {r['id']} ha un brano natalizio fuori stagione")
    if (P.PAGINE / n / "coda" / "coda.csv").exists():
        for i, nome, h, u in freschezza.esamina(n, freschezza._ricette())[2]:
            blocchi.append(f"{n}: {i} {nome} usa un hook già uscito {u} volte ({h})")
    return len(attesa)


def main(arg):
    file = modificati()
    controlla_git(file)
    controlla_segreti(file)
    controlla_sintassi(file)
    toccate = {f.split("/")[1] for f in file if f.startswith("pagine/") and f.count("/") > 1} & set(P.elenco_pagine())
    tracciati = set((git("ls-files", "-z") or "").split("\0"))
    ricette = {}
    try:
        attive = [n for n in P.elenco_pagine() if P.cfg_pagina(n)["attiva"]]
        for f in P.PAGINE.glob("*/ricette.yaml"):
            for x in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("reel") or []:
                ricette[x["nome"]] = x
        for n in sorted(toccate):
            controlla_stato(n)
        code = {n: controlla_coda(n, ricette, tracciati) for n in sorted(toccate | (set(attive) if "--tutto" in arg else set()))}
        for n in attive:
            if n not in code:
                st, pag = P.leggi_stato(n), P.cfg_pagina(n)
                via = set(st.get("usati", [])) | set(st.get("scartati", {}))
                code[n] = sum(r["id"] not in via and not P.sospeso(pag, r) for r in P.leggi_coda(n))
        vuote = [n for n in attive if not code[n]]
        if vuote:
            avvisi.append("coda vuota, non pubblicano: " + ", ".join(vuote))
    except (yaml.YAMLError, ValueError, KeyError, TypeError, AttributeError) as e:
        blocchi.append(f"code non controllate, c'è un file di pagina rotto: {str(e).splitlines()[0][:120]}")

    print(f"{len(file)} file cambiati, pagine toccate: {', '.join(sorted(toccate)) or 'nessuna'}")
    for titolo, righe in (("⛔ BLOCCO", blocchi), ("⚠  avviso", avvisi)):
        for r in righe:
            print(f"{titolo}  {r}")
    print("VERDETTO: " + ("NON fare push" if blocchi else "via libera"))
    return 1 if blocchi else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
