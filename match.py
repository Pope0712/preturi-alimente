"""Potrivește produsele din magazine (raw/sortiment_<lant>.json) cu ingredientele
(ingrediente.json) și scrie prețurile pe lanț pentru aplicație.

Rezultat: ../app/assets/data/preturi.json (sau calea din PRETURI_IESIRE)  +  raw/acoperire.txt (raport)
Rulare:   python -X utf8 match.py [--verbose ingredient_id] [--forteaza]

Plase de siguranță (date proaste nu ajung în aplicație):
- un preț mult sub sau peste mediana celorlalte lanțuri e aproape sigur alt produs: îl scoatem;
- un lanț care azi acoperă mult mai puține ingrediente decât ultima dată păstrează prețurile
  de data trecută (cel mult MAX_ZILE zile);
- dacă azi ies în total mult mai puține prețuri decât data trecută, nu scriem nimic și ieșim
  cu codul 2: în workflow, site-ul (și preturi.json) rămân cele de ieri.
Data trecută = PRETURI_ANTERIOARE (cale) sau, implicit, preturi.json din aplicație.
"""
import datetime
import json
import math
import os
import re
import statistics
import sys
import unicodedata
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(HERE, "raw")
OUT = os.environ.get("PRETURI_IESIRE") or os.path.normpath(os.path.join(HERE, "..", "app", "assets", "data", "preturi.json"))

LANTURI = ["lidl", "kaufland", "carrefour", "mega", "penny", "profi", "auchan"]
NUME = {"lidl": "Lidl", "kaufland": "Kaufland", "carrefour": "Carrefour", "mega": "Mega Image",
        "penny": "Penny", "profi": "Profi", "auchan": "Auchan"}
CONGELATE = {117, 118, 119, 120, 145, 156}
MAX_VARIANTE = 4
SUSPECT_JOS, SUSPECT_SUS = 0.4, 2.5   # față de mediana lanțurilor (doar când sunt cel puțin 4)
PRAG_LANT = 0.8    # acoperirea unui lanț sub 80% din cea de data trecută = date proaste
PRAG_TOTAL = 0.7   # sub 70% din prețurile de data trecută = nu publicăm
MAX_ZILE = 7
# lanțurile pun același tip de produs în categorii diferite (ex. Mega pune toate legumele la 142,
# Auchan pieptul de pui la 121), deci căutăm în toată familia categoriei
FAMILII = [
    {129, 132, 133, 134, 142, 143, 144, 146},           # fructe și legume
    {135, 136, 137, 138, 139, 141},                      # lactate
    {167, 168, 169, 172, 173},                           # pâine
    {153, 156},                                          # pește
]
# categorii unde un produs fără gramaj în nume e de obicei vândut la kilogram
VRAC_CATS = {113, 114, 115, 116, 121, 129, 132, 133, 142, 143, 144, 146, 153, 135}


# pentru legume/fructe contează substantivul de bază al produsului: „cartofi roșii” sunt cartofi,
# nu roșii; „mere roșii” sunt mere
CAPETE = ["cartof", "mere", "mar ", "pere", "prune", "portocal", "mandarin", "clement", "grapefruit", "lamai",
          "lime", "banan", "kiwi", "ananas", "struguri", "piersic", "nectarin", "caise", "cirese", "visine",
          "afine", "zmeur", "capsun", "coacaz", "mure", "pepene", "rodie", "avocado", "mango", "ceapa", "usturoi",
          "praz", "ardei", "gogosar", "rosii", "tomate", "castrav", "cornison", "salata", "lollo", "iceberg",
          "rucola", "spanac", "varz", "conopid", "broccoli", "dovlece", "dovleac", "vinete", "morcov", "pastarnac",
          "telin", "sfecl", "ridich", "gulii", "ciuperc", "champignon", "pleurotus", "porumb", "fasole", "mazare",
          "patrunjel", "marar", "leustean", "busuioc", "menta", "cartofi", "fenicul", "anghinare", "sparanghel"]


def cap(nm):
    for w in nm.words:
        for h in CAPETE:
            if w.startswith(h.strip()):
                return w
    return None


def expand(cats):
    out = set(cats)
    for fam in FAMILII:
        if out & fam:
            out |= fam
    return out


def ascii_lower(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


class Nume:
    """Numele unui produs, pregătit pentru potrivire."""

    def __init__(self, raw):
        s = ascii_lower(raw).replace("_", " ").replace("-", " ")
        s = re.sub(r"(?<=[a-z])(?=\d)", " ", s)          # ovaz250ml -> ovaz 250ml
        self.text = s
        self.words = re.findall(r"[a-z]+|\d+", s)
        self.padded = " " + re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%,.*/]+", " ", s)).strip() + " "

    def has(self, pattern):
        p = ascii_lower(pattern)
        if re.fullmatch(r"[a-z]+", p):
            return any(w.startswith(p) for w in self.words)
        return (" " + p.strip() + (" " if p.endswith(" ") else "")) in self.padded


UNIT_G = {"g": 1, "gr": 1, "grame": 1, "kg": 1000, "ml": 1, "l": 1000, "litri": 1000, "litru": 1000, "cl": 10}
LICHID = {"ml", "l", "litri", "litru", "cl"}
NUM = r"(\d+(?:[.,]\d+)?)"
UNIT = r"(kg|grame|gr|g|ml|cl|litri|litru|l)(?![a-z])"
RE_MULTI = re.compile(r"(\d+)\s*[x*]\s*" + NUM + r"\s*" + UNIT)
RE_SIZE = re.compile(NUM + r"\s*" + UNIT)
RE_BUC = re.compile(r"(\d+)\s*(?:buc|bc|bucati|oua|pcs)(?![a-z])")
RE_OU_MARIME = re.compile(r"(?<![\d.,])(\d+)\s*(?:xl|m/l|m|l|s)(?![a-z/])")


def num(x):
    return float(x.replace(",", "."))


def parse_size(text, dens):
    """Greutatea netă în grame dintr-un text (nume sau unitate Lidl), sau None."""
    m = RE_MULTI.search(text)
    if m:
        n, q, u = int(m.group(1)), num(m.group(2)), m.group(3)
        g = n * q * UNIT_G[u]
        return g * (dens if u in LICHID else 1)
    found = list(RE_SIZE.finditer(text))
    if not found:
        return None
    m = found[-1]
    q, u = num(m.group(1)), m.group(2)
    if q <= 0:
        return None
    g = q * UNIT_G[u]
    return g * (dens if u in LICHID else 1)


def classify(prod, chain, ing, nm):
    """('pack', grame) | ('kg', None) | ('buc', bucăți) | None"""
    pot = ing["potrivire"]
    dens = ing.get("dens", 1.0)
    unit = (prod.get("u") or "").strip()
    unit_l = ascii_lower(unit)
    if pot.get("per_buc"):  # ouă: număr de bucăți
        m = RE_BUC.search(nm.text) or RE_OU_MARIME.search(nm.text)
        if chain == "lidl" and not m:
            m = RE_BUC.search(unit_l)
        return ("buc", int(m.group(1))) if m and int(m.group(1)) > 0 else None
    if chain == "lidl":
        if unit_l.startswith("ca"):
            return ("kg", None)
        g = parse_size(unit_l.replace(" ", ""), dens)
        if g:
            return ("pack", g)
        m = RE_BUC.search(unit_l)
        if m and ing.get("bucata"):
            return ("buc", int(m.group(1)))
        return None
    g = parse_size(nm.text, dens)
    if g:
        return ("pack", g)
    m = RE_BUC.search(nm.text)
    if m and ing.get("bucata"):
        return ("buc", int(m.group(1)))
    if re.search(r"(?<![0-9])\s*\b(buc|bucata)\b", nm.text) and ing.get("bucata"):
        return ("buc", 1)
    if (prod.get("cn") or "").startswith("Vrac") or re.search(r"(?<![\d.,])\s*\bkg\b", nm.text) \
            or unit in ("KG", "KILOGRAM", "kg"):
        return ("kg", None)
    # Carrefour/Auchan/Profi pun „K”/„Kg” la aproape orice; fără gramaj în nume, în carne/legume/brânză
    # e de obicei vânzare la kilogram (intervalul lei_kg prinde greșelile)
    if unit in ("K", "Kg") and prod["cat"] in VRAC_CATS and chain in ("carrefour", "auchan", "profi"):
        return ("kg", None)
    if pot.get("lei_buc") and ing.get("bucata"):
        return ("buc", 1)
    return None


def pretty(name):
    s = re.sub(r"^(BUC_|Z )", "", name.strip()).strip(" -_")
    if s.upper() == s:
        s = s.lower()
        s = re.sub(r"(\d)\s*(g|gr|kg|ml|l)\b", r"\1 \2", s)
        s = s[:1].upper() + s[1:]
    return re.sub(r"\s+", " ", s)


def candidates(ing, chain, produse):
    pot = ing.get("potrivire")
    if not pot:
        return []
    cats = expand(pot["cats"])
    rand = ing.get("randament", 1.0)
    max_g = pot.get("max_g") or ((3000 if ing.get("raion") == "legume_fructe" else 2000) if ing.get("perisabil") else None)
    out = []
    for prod in produse:
        if prod["cat"] not in cats or prod.get("p") in (None, 0):
            continue
        nm = Nume(prod["n"])
        if not all(any(nm.has(w) for w in grp) for grp in pot["inc"]):
            continue
        if ing.get("raion") == "legume_fructe" and prod["cat"] in FAMILII[0]:
            head = cap(nm)
            if head and not any(head.startswith(ascii_lower(x).split()[0]) for x in pot["inc"][0] if x.strip()):
                continue
        if any(nm.has(w) for w in pot.get("exc", [])):
            continue
        if pot.get("require_cong") and prod["cat"] not in CONGELATE and not (nm.has("cong") or nm.has("frozen")):
            continue
        kind = classify(prod, chain, ing, nm)
        if not kind:
            continue
        price = float(prod["p"])
        lo_kg, hi_kg = pot.get("lei_kg") or (0, 1e9)
        lo_b, hi_b = pot.get("lei_buc") or (0, 1e9)
        # etichetat „kg”, dar prețul e evident pe bucată (ex. salată verde la Mega: 3,19 „lei/kg”)
        if kind[0] == "kg" and price < lo_kg and pot.get("lei_buc") and ing.get("bucata") and lo_b <= price <= hi_b:
            kind = ("buc", 1)
        if kind[0] == "buc":
            per_buc = price / kind[1]
            if not ing.get("bucata") or not (lo_b <= per_buc <= hi_b):
                continue
            eff = per_buc / (ing["bucata"] / 1000)  # lei pe kg comestibil
            v = {"t": "buc", "q": kind[1], "p": round(price, 2)}
        else:
            if kind[0] == "pack" and max_g and kind[1] > max_g:
                continue
            pk = price if kind[0] == "kg" else price / (kind[1] / 1000)
            if not (lo_kg <= pk <= hi_kg):
                continue
            eff = pk / rand
            v = {"t": kind[0], "q": round(kind[1]) if kind[0] == "pack" else None, "p": round(price, 2)}
        v.update({"n": pretty(prod["n"]), "pk": round(eff, 2), "o": bool(prod.get("promo")), "id": prod["id"]})
        out.append(v)
    return out


def select(cands):
    """Păstrează puține variante utile: cea mai ieftină pe kg, plus ambalaje mai mici dacă sunt
    mai ieftine la casă (pentru cantități mici)."""
    if not cands:
        return []
    seen, uniq = set(), []
    for c in sorted(cands, key=lambda c: (c["pk"], c["p"])):
        key = (c["t"], c["q"], c["p"])
        if key not in seen:
            seen.add(key)
            uniq.append(c)
    keep = [uniq[0]]
    # frontiera: preț la casă mai mic decât tot ce am păstrat deja (variante mai mici)
    best_price = uniq[0]["p"] if uniq[0]["t"] != "kg" else uniq[0]["p"] * 0.3
    for c in uniq[1:]:
        price = c["p"] if c["t"] != "kg" else c["p"] * 0.3
        if price < best_price * 0.85 and c["pk"] <= uniq[0]["pk"] * 2.2:
            keep.append(c)
            best_price = price
        if len(keep) >= MAX_VARIANTE:
            break
    return keep


def load_chain(chain):
    path = os.path.join(RAW, f"sortiment_{chain}.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def zi_iso(d):
    """'05.12.2026' -> date"""
    try:
        return datetime.datetime.strptime(d[:10], "%d.%m.%Y").date()
    except (TypeError, ValueError):
        return None


def load_prev():
    fn = os.environ.get("PRETURI_ANTERIOARE") or OUT
    if not os.path.exists(fn):
        return None
    with open(fn, encoding="utf-8") as f:
        return json.load(f)


def main(argv):
    verbose = argv[argv.index("--verbose") + 1] if "--verbose" in argv else None
    prev = load_prev()
    cat = json.load(open(os.path.join(HERE, "ingrediente.json"), encoding="utf-8"))
    ings = [i for i in cat["ingrediente"] if i.get("potrivire")]
    data = {c: load_chain(c) for c in LANTURI}
    dates = Counter(p["d"][:10] for c in LANTURI for p in data[c]["produse"] if p.get("d"))
    zi = dates.most_common(1)[0][0] if dates else ""
    preturi, report = {}, []
    lipsa = {c: [] for c in LANTURI}
    for ing in ings:
        row = {}
        for c in LANTURI:
            cands = candidates(ing, c, data[c]["produse"])
            if verbose == ing["id"]:
                for x in sorted(cands, key=lambda x: x["pk"]):
                    print(f"  {c:10} {x['pk']:7.2f} lei/kg  {x['t']:4} {x['q']}  {x['p']:6.2f}  {x['n']}")
            sel = select(cands)
            if sel:
                row[c] = [{k: v for k, v in s.items() if k != "id"} for s in sel]
            else:
                lipsa[c].append(ing["id"])
        best = {c: v[0]["pk"] for c, v in row.items()}
        med = statistics.median(best.values()) if best else 0
        if len(best) >= 4:
            jos = ing["potrivire"].get("suspect_jos", SUSPECT_JOS)  # unde calitatea variază mult (ex. șuncă)
            for c in [c for c, b in best.items() if b < med * jos or b > med * SUSPECT_SUS]:
                report.append(f"      scos {c}: {row[c][0]['n']} ({row[c][0]['pk']} lei/kg, mediana {med:.1f})")
                del row[c], best[c]
                lipsa[c].append(ing["id"])
        preturi[ing["id"]] = row
        flags = [c for c, b in best.items() if med and (b < med * 0.45 or b > med * 2.2)]
        cells = "  ".join(f"{c[:4]}:{best[c]:.0f}" if c in best else f"{c[:4]}:--" for c in LANTURI)
        report.append(f"{ing['id']:16} med {med:6.1f} | {cells}" + (f"   !! {flags}" if flags else ""))
        for c in flags:
            report.append(f"      {c}: {row[c][0]['n']} ({row[c][0]['p']} lei)")
    report.append("")
    lanturi = {}
    for c in LANTURI:
        n_ok = len(ings) - len(lipsa[c])
        report.append(f"{NUME[c]:11} {n_ok}/{len(ings)}  lipsă: {', '.join(lipsa[c])}")
        zile = Counter(p["d"][:10] for p in data[c]["produse"] if p.get("d"))
        lanturi[c] = {"nume": NUME[c], "magazin": data[c]["store"],
                      "acoperire": round(n_ok / len(ings), 3),
                      "data": zile.most_common(1)[0][0] if zile else zi}
        if data[c].get("din_ultima_zi_buna"):
            report.append(f"            categorii din ultima zi bună: {data[c]['din_ultima_zi_buna']}")

    # lanț cu date proaste azi: păstrăm prețurile lui de data trecută, dacă nu sunt prea vechi
    if prev and "--forteaza" not in argv:
        for c in LANTURI:
            pl = prev.get("lanturi", {}).get(c)
            if not pl or lanturi[c]["acoperire"] >= pl["acoperire"] * PRAG_LANT:
                continue
            d_prev, d_azi = zi_iso(pl.get("data") or prev.get("data")), zi_iso(zi)
            if d_prev and d_azi and (d_azi - d_prev).days <= MAX_ZILE:
                report.append(f"!! {NUME[c]}: acoperire {lanturi[c]['acoperire']:.0%} față de {pl['acoperire']:.0%} "
                              f"pe {pl.get('data') or prev.get('data')}: păstrăm prețurile de atunci")
                lanturi[c] = dict(pl, data=pl.get("data") or prev.get("data"))
                for iid, row in preturi.items():
                    row.pop(c, None)
                    old = prev["preturi"].get(iid, {}).get(c)
                    if old:
                        row[c] = old
            else:
                report.append(f"!! {NUME[c]}: acoperire {lanturi[c]['acoperire']:.0%} față de {pl['acoperire']:.0%}, "
                              f"dar datele vechi au peste {MAX_ZILE} zile; rămân cele de azi")

    n_azi = sum(len(r) for r in preturi.values())
    n_prev = sum(len(r) for r in prev["preturi"].values()) if prev else 0
    report.append(f"\nprețuri: {n_azi} (data trecută: {n_prev})")
    if prev and n_azi < n_prev * PRAG_TOTAL and "--forteaza" not in argv:
        respins = os.path.join(RAW, "preturi_respins.json")
        with open(respins, "w", encoding="utf-8") as f:
            json.dump({"data": zi, "preturi": preturi}, f, ensure_ascii=False)
        print("\n".join(report))
        print(f"\nNU PUBLIC: {n_azi} prețuri azi față de {n_prev} data trecută (sub {PRAG_TOTAL:.0%}). "
              f"Rezultatul e în {respins}; cu --forteaza îl scrii oricum.")
        sys.exit(2)

    out = {
        "sursa": "Monitorul Prețurilor la produse alimentare (Consiliul Concurenței), date deschise, Legea 179/2022",
        "sursa_url": "https://monitorulpreturilor.info",
        "data": zi,
        "nota": "Prețuri de referință dintr-un magazin al fiecărui lanț (București); pot varia între magazine.",
        "lanturi": lanturi,
        "preturi": preturi,
    }
    os.makedirs(os.path.dirname(os.path.abspath(OUT)), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    txt = "\n".join(report)
    with open(os.path.join(RAW, "acoperire.txt"), "w", encoding="utf-8") as f:
        f.write(txt)
    if not verbose:
        print(txt)
    print(f"\n-> {OUT} ({os.path.getsize(OUT) // 1024} KB), data {zi}")


if __name__ == "__main__":
    main(sys.argv[1:])
