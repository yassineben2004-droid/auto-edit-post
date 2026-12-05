"""Collegamento degli agenti all'Ufficio nella Centrale (pijamamania.it/centrale → scheda Ufficio).

Gli agenti propongono, Yasso approva dal telefono (notifica push). Serve il secret UFFICIO_CHIAVE su GitHub
(la chiave si copia dalla Centrale → Ufficio → 🔑). Senza chiave le funzioni non fanno niente e lo dicono.
"""
import json
import os

import requests

URL = os.environ.get("UFFICIO_URL", "https://pijamamania.it/api/c-ufficio")


def chiave():
    k = os.environ.get("UFFICIO_CHIAVE")
    if k:
        return k
    try:
        return json.loads(os.environ.get("SEGRETI", "{}")).get("UFFICIO_CHIAVE", "")
    except ValueError:
        return ""


def _post(corpo):
    k = chiave()
    if not k:
        print("ufficio: manca il secret UFFICIO_CHIAVE, salto l'invio alla Centrale")
        return None
    r = requests.post(URL, json=corpo, headers={"x-ufficio-chiave": k}, timeout=40)
    if r.status_code >= 400:
        raise RuntimeError(f"ufficio HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


def proponi(tipo, titolo, testo="", dati=None, prodotto=None, chiave_unica=None, agente="agente", notifica=True):
    """Manda una decisione a Yasso. chiave_unica evita di riproporre la stessa cosa ogni giorno."""
    return _post({"azione": "proponi", "tipo": tipo, "titolo": titolo, "testo": testo, "dati": dati or {},
                  "prodotto": prodotto, "chiave": chiave_unica, "agente": agente, "notifica": notifica})


def prodotto(nome=None, id=None, brand=None, stato=None, punteggio=None, scheda=None, evento=None, agente="agente"):
    """Crea o aggiorna la scheda di un prodotto nel fascicolo (la scheda si unisce a quella esistente)."""
    return _post({"azione": "prodotto", "nome": nome, "id": id, "brand": brand, "stato": stato, "punteggio": punteggio,
                  "scheda": scheda or {}, "evento": evento, "agente": agente})


def allarmi(lista):
    """Allarmi gravi → notifica sul telefono (la Centrale non ripete lo stesso allarme prima di 12 ore)."""
    return _post({"azione": "allarmi", "lista": lista})


def decisioni(dopo="1970-01-01T00:00:00Z"):
    k = chiave()
    if not k:
        return {"decisioni": [], "prodotti": []}
    r = requests.get(URL, params={"decise_dopo": dopo}, headers={"x-ufficio-chiave": k}, timeout=40)
    r.raise_for_status()
    return r.json()
