"""Freschezza dei reel in coda: lo stesso hook (prima clip del montaggio) esce al massimo MAX_HOOK volte in tutto.

Chiesto da Yasso il 31/12/2026 ("basta clip riciclate"): a dicembre, su 76 reel con l'hook già uscito 6 o più volte,
nessuno ha superato 1.000 views. Cambiare solo testo o musica su un hook già visto NON fa un reel nuovo.
Il corpo (clip del prodotto) si può riusare.

uso:  python freschezza.py                 mostra la situazione delle pagine attive
      python freschezza.py applica [pag…]  mette i reel riciclati in `sospesi` di pagina.yaml (restano in coda, non escono)
Per riattivarne uno: togliere il suo nome da `sospesi`.
"""
import csv, json, re, sys
from collections import Counter
from pathlib import Path

import yaml

PAGINE = Path(__file__).parent / "pagine"
MAX_HOOK = 3


def _ricette():
    """nome del montaggio → hook (prima clip, senza cartella né versione 60 fps), da tutte le pagine."""
    out = {}
    for f in sorted(PAGINE.glob("*/ricette.yaml")):
        for x in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("reel") or []:
            pezzi = x.get("pezzi") or []
            if pezzi:
                clip = str(pezzi[0]).split()[0].split("/")[-1]
                out[x["nome"]] = re.sub(r"(_60fps)?(\.mp4)?$", "", clip)
    return out


def esamina(nome, ricette):
    """(freschi, riciclati): righe di coda ancora da pubblicare. Le ricette sconosciute contano come fresche."""
    d = PAGINE / nome
    pag = yaml.safe_load((d / "pagina.yaml").read_text(encoding="utf-8")) or {}
    st = json.loads((d / "stato.json").read_text(encoding="utf-8")) if (d / "stato.json").exists() else {}
    fatti, via = set(st.get("usati", [])), set(st.get("scartati", {}))
    with open(d / "coda" / "coda.csv", encoding="utf-8", newline="") as f:
        righe = list(csv.DictReader(f))
    stem = lambda r: Path(r.get("origine") or "").stem
    pref = tuple(str(x) for x in pag.get("sospesi") or [])
    usi = Counter(ricette[stem(r)] for r in righe if r["id"] in fatti and stem(r) in ricette)
    freschi, riciclati = [], []
    for r in righe:
        if r["id"] in fatti or r["id"] in via or (pref and stem(r).startswith(pref)):
            continue
        h = ricette.get(stem(r))
        if h and usi[h] >= MAX_HOOK:
            riciclati.append((r["id"], stem(r), h, usi[h]))
        else:
            if h:
                usi[h] += 1
            freschi.append((r["id"], stem(r), h, usi[h] if h else 0))
    return pag, freschi, riciclati


def sospendi(nome, nomi):
    f = PAGINE / nome / "pagina.yaml"
    testo = f.read_text(encoding="utf-8")
    m = re.search(r"^sospesi:\s*\[([^\]]*)\]", testo, re.M)
    gia = [x.strip().strip("\"'") for x in m.group(1).split(",") if x.strip()] if m else []
    riga = "sospesi: [" + ", ".join(f'"{x}"' for x in gia + [n for n in nomi if n not in gia]) + "]"
    if m:
        testo = testo[:m.start()] + riga + testo[m.end():]
    elif re.search(r"^sospesi:", testo, re.M):
        raise SystemExit(f"{nome}: `sospesi` scritto su più righe, sistemarlo a mano")
    else:
        testo = testo.rstrip("\n") + f"\n\n# reel fermi: hook già uscito {MAX_HOOK} volte (freschezza.py)\n{riga}\n"
    yaml.safe_load(testo)
    f.write_text(testo, encoding="utf-8")


def main(arg):
    applica = bool(arg) and arg[0] == "applica"
    scelte = arg[1:] if applica else arg
    ric = _ricette()
    for d in sorted(PAGINE.glob("*/coda/coda.csv")):
        nome = d.parent.parent.name
        if scelte and nome not in scelte:
            continue
        pag, ok, vecchi = esamina(nome, ric)
        if not scelte and not pag.get("attiva"):
            continue
        print(f"{nome}: {len(ok)} freschi, {len(vecchi)} riciclati" + (" → sospesi" if applica and vecchi else ""))
        for i, n, h, u in ok:
            print(f"   ok  {i} {n} ({h}, uscita {u})")
        if applica and vecchi:
            sospendi(nome, [n for _, n, _, _ in vecchi])


if __name__ == "__main__":
    main(sys.argv[1:])
