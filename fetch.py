"""Descarcă sortimentul (cu prețuri) al câte unui magazin de referință din fiecare lanț,
pe categoriile de alimente care ne interesează. Rezultat: raw/sortiment_<lant>.json

Rulare: python fetch.py            (folosește cache-ul de azi dacă există)

Plasa de siguranță: serverul răspunde uneori gol pentru o categorie întreagă (pe 5 decembrie 2026
Carrefour a trimis 0 produse la orez, paste și congelate). Dacă o categorie vine cu mult mai puține
produse decât în ultima zi bună, mai încercăm o dată; dacă tot e goală, păstrăm produsele din ultima
zi bună (cel mult MAX_ZILE zile). Ultima zi bună stă în raw/ultim_bun/<lant>.json.
"""
import datetime
import json
import os
import sys
import time

import monitor as m

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")

# magazin de referință pe lanț (București, format mare); prețurile la Lidl/Kaufland/Penny/Profi/Mega
# sunt practic aceleași în toată țara, la Carrefour/Auchan pot varia ușor între magazine.
LANTURI = {
    "lidl": {"nume": "Lidl", "net": "4055329000008", "store": "3179"},
    "kaufland": {"nume": "Kaufland", "net": "KAUFLAND", "store": "1403"},
    # 536 nu mai raportează din 5 decembrie 2026 orez, paste, congelate și conserve; rezerva
    # completează categoriile care vin goale de la magazinul principal
    "carrefour": {"nume": "Carrefour", "net": "5940475006709", "store": "541", "rezerve": ["532"]},
    "mega": {"nume": "Mega Image", "net": "5940475870003", "store": "2302"},
    "penny": {"nume": "Penny", "net": "PENNY", "store": "1525"},
    "profi": {"nume": "Profi", "net": "PROFI", "store": "5148"},
    "auchan": {"nume": "Auchan", "net": "AUCHAN", "store": "2538"},
}

CATEGORII = [166, 159, 161, 160, 165, 162, 163, 174, 113, 114, 115, 116, 117, 118, 119, 120, 121, 152,
             175, 177, 129, 132, 133, 134, 135, 136, 137, 138, 139, 141, 142, 143, 144, 145, 146, 182,
             167, 168, 169, 171, 172, 173, 153, 156, 184, 147, 183]
LIMITA = 500  # serviciul întoarce cel mult 500 de produse pe cerere
ULTIM = os.path.join(RAW, "ultim_bun")
PRAG = 0.3     # sub 30% din produsele ultimei zile bune, categoria e suspectă
MIN_PROD = 5   # categoriile mici (sub 5 produse) nu le verificăm
MAX_ZILE = 7   # cât timp folosim produsele vechi ale unei categorii


def load_last(key):
    fn = os.path.join(ULTIM, f"{key}.json")
    if os.path.exists(fn):
        with open(fn, encoding="utf-8") as f:
            return json.load(f)
    return {"cats": {}}


def save_last(key, last):
    os.makedirs(ULTIM, exist_ok=True)
    with open(os.path.join(ULTIM, f"{key}.json"), "w", encoding="utf-8") as f:
        json.dump(last, f, ensure_ascii=False, separators=(",", ":"))


def slim(p, cat):
    return {"id": p.get("id"), "n": (p.get("name") or "").strip(), "u": (p.get("unit") or "").strip(),
            "b": (p.get("brand") or "").strip(" -"), "p": p.get("price"), "promo": bool(p.get("promo")),
            "cp": (p.get("catprod") or {}).get("id"), "cn": ((p.get("catprod") or {}).get("name") or "").strip(),
            "cat": cat, "d": p.get("pricedate")}


def ingredient_queries():
    """Cuvinte de căutare pe categorie, din regulile de potrivire ale ingredientelor
    (folosite doar unde serverul a tăiat lista la 500)."""
    d = json.load(open(os.path.join(HERE, "ingrediente.json"), encoding="utf-8"))
    out = {}
    for ing in d["ingrediente"]:
        p = ing.get("potrivire")
        if not p:
            continue
        words = list(p.get("q") or []) or list(p["inc"][0])
        for cat in p.get("cats", []):
            out.setdefault(cat, set()).update(w for w in words if len(w) >= 3)
    return out


def fetch_chain(key, extra_queries=()):
    info = LANTURI[key]
    prods, capped, vechi, din_rezerva = {}, [], [], []
    last = load_last(key)
    azi = datetime.date.today()
    for cat in CATEGORII:
        params = {"categid": cat, "storeid": info["store"]}
        items = [p for p in m.get("GetProductsFromStore", params) if p.get("price") is not None]
        for rs in info.get("rezerve", ()) if not items else ():
            items = [p for p in m.get("GetProductsFromStore", {"categid": cat, "storeid": rs})
                     if p.get("price") is not None]
            if items:
                din_rezerva.append(cat)
                break
        prev = last["cats"].get(str(cat))
        prev_n = len(prev["produse"]) if prev else 0
        if prev_n >= MIN_PROD and len(items) < prev_n * PRAG:
            time.sleep(10)
            items = [p for p in m.get("GetProductsFromStore", params, cache=False) if p.get("price") is not None]
        if prev_n >= MIN_PROD and len(items) < prev_n * PRAG                 and (azi - datetime.date.fromisoformat(prev["zi"])).days <= MAX_ZILE:
            vechi.append(cat)
            for p in prev["produse"]:
                prods[p["id"]] = p
            continue
        if len(items) >= LIMITA:
            capped.append(cat)
        for p in items:
            if p.get("price") is not None:
                prods[p["id"]] = slim(p, cat)
    iq = ingredient_queries()
    todo = set()
    for cat in capped:
        todo.update((cat, w) for w in iq.get(cat, ()))
        todo.update((c, q) for c, q in extra_queries if c == cat)
    for cat, q in sorted(todo):
        for p in m.get("GetProductsFromStore", {"categid": cat, "storeid": info["store"], "prodname": q}):
            if p.get("price") is not None:
                prods[p["id"]] = slim(p, cat)
    noi = {}
    for p in prods.values():
        if p["cat"] not in vechi:
            noi.setdefault(str(p["cat"]), []).append(p)
    for cat, lst in noi.items():
        last["cats"][cat] = {"zi": azi.isoformat(), "produse": lst}
    save_last(key, last)
    out = {"lant": key, "nume": info["nume"], "store": info["store"], "plafonate": capped,
           "cautari_extra": len(todo), "din_ultima_zi_buna": vechi,
           "din_magazinul_rezerva": din_rezerva,
           "produse": sorted(prods.values(), key=lambda x: (x["cat"], x["n"]))}
    with open(os.path.join(RAW, f"sortiment_{key}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=0)
    return out


def main(argv):
    extra = []
    qf = os.path.join(HERE, "cautari_extra.json")
    if os.path.exists(qf):
        extra = [tuple(x) for x in json.load(open(qf, encoding="utf-8"))]
    for key in (argv or LANTURI):
        out = fetch_chain(key, extra)
        print(f"{key}: {len(out['produse'])} produse, plafonate: {out['plafonate']}, "
              f"din ultima zi bună: {out['din_ultima_zi_buna']}, din rezervă: {out['din_magazinul_rezerva']}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
