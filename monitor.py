"""Client mic pentru Monitorul Prețurilor (Consiliul Concurenței), cu cache pe disc.

Reutilizare în temeiul Legii 179/2022 (date deschise). Reguli pe care le respectăm:
o cerere pe rând, pauză între cereri, cache, User-Agent care ne identifică, oprire la 429.
"""
import hashlib
import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://monitorulpreturilor.info/pmonsvc/Retail"
UA = "PreturiAlimente/1.0 (date deschise; o extragere pe zi)"
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
PAUSE = 0.8
# Serverul trimite alt certificat intermediar decât cel care i-a semnat certificatul. Windows îl găsește
# singur, Linux nu, așa că îl aducem noi. Verificarea rămâne completă, până la autoritățile sistemului.
TLS = ssl.create_default_context()
TLS.load_verify_locations(os.path.join(HERE, "certificat_intermediar.pem"))
_last = [0.0]


class RateLimited(Exception):
    pass


def get(path, params=None, max_age_h=20, cache=True):
    qs = urllib.parse.urlencode(params or {}, safe=",")
    url = f"{BASE}/{path}" + (f"?{qs}" if qs else "")
    key = hashlib.sha1(url.encode()).hexdigest()[:20]
    fn = os.path.join(CACHE, f"{path}_{key}.json")
    if cache and os.path.exists(fn) and time.time() - os.path.getmtime(fn) < max_age_h * 3600:
        with open(fn, encoding="utf-8") as f:
            return json.load(f)
    wait = PAUSE - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60, context=TLS) as r:
                data = json.loads(r.read().decode("utf-8") or "{}")
            break
        except urllib.error.HTTPError as e:
            if e.code == 429:
                if attempt == 2:
                    raise RateLimited(url)
                time.sleep(30 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))
    _last[0] = time.time()
    items = data.get("Items") or []
    os.makedirs(CACHE, exist_ok=True)
    with open(fn, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False)
    return items


def networks():
    return get("GetRetailNetworks", max_age_h=24 * 7)


def search(prodname=None, categ_ids=None):
    p = {}
    if categ_ids:
        p["CSVcategids"] = ",".join(str(c) for c in categ_ids)
    if prodname:
        p["prodname"] = prodname
    return get("GetCatalogProductsByNameNetwork", p)


def stores_for_products(uat_id, prod_ids, order="price"):
    return get("GetStoresForProductsByUat", {"uatId": uat_id, "csvprodids": ",".join(prod_ids), "OrderBy": order})


def uat(name):
    return get("GetUATByName", {"uatname": name}, max_age_h=24 * 30)
