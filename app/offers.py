"""Wöchentliche Angebote über Marktguru (bündelt die Prospekte von REWE, Aldi, Edeka …).

Ablauf:
1. Zugangsschlüssel von marktguru.de holen (steht im Seitenquelltext bzw. den Skripten)
2. Für jede typische Zutat (Zucchini, Feta, Kokosmilch …) Angebote zur Postleitzahl suchen
3. Nur Angebote der gewünschten Händler behalten und speichern
4. Rezepte bekommen eine Angebots-Punktzahl: wie viele ihrer Zutaten gerade im Angebot sind
"""
import datetime as dt
import json
import logging
import os
import re
import threading
import time

import httpx

from . import db

log = logging.getLogger("platedate.offers")

ZIP = os.environ.get("OFFER_ZIP", "50226").strip()
RETAILERS = [r.strip() for r in os.environ.get("OFFER_RETAILERS", "REWE,ALDI SÜD,EDEKA").split(",") if r.strip()]
SITE = os.environ.get("MARKTGURU_SITE", "https://www.marktguru.de").rstrip("/")
API = os.environ.get("MARKTGURU_API", "https://api.marktguru.de/api/v1").rstrip("/")
DELAY = float(os.environ.get("OFFER_DELAY_SEC", "1.5"))
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

# Zutat → (Suchbegriff bei Marktguru, Muster für Rezeptzutaten)
KEYWORDS: dict[str, tuple[str, str]] = {
    # Gemüse
    "Zucchini": ("Zucchini", r"zucchin"),
    "Aubergine": ("Aubergine", r"auberg|eggplant"),
    "Paprika": ("Paprika", r"paprika(?!pulver|edels|rosen|flocken|mark|creme)|paprikaschote|bell pepper"),
    "Tomaten": ("Tomaten", r"tomate(?!nmark)|tomato"),
    "Gurke": ("Gurke", r"gurke|cucumber"),
    "Möhren": ("Möhren", r"möhre|karotte|carrot"),
    "Kartoffeln": ("Kartoffeln", r"kartoffel(?!stärke|püreepulver)|potato(?!.*sweet)"),
    "Süßkartoffeln": ("Süßkartoffeln", r"süßkartoffel|sweet potato"),
    "Zwiebeln": ("Zwiebeln", r"(?<!frühlings)(?<!lauch)zwiebel(?!pulver)|\bonion"),
    "Knoblauch": ("Knoblauch", r"knoblauch(?!pulver|granulat)|garlic"),
    "Lauch": ("Lauch", r"\blauch\b|porree|leek"),
    "Frühlingszwiebeln": ("Frühlingszwiebeln", r"frühlingszwiebel|lauchzwiebel|spring onion"),
    "Brokkoli": ("Brokkoli", r"brokkoli|broccoli"),
    "Blumenkohl": ("Blumenkohl", r"blumenkohl|cauliflower"),
    "Spinat": ("Spinat", r"spinat|spinach"),
    "Champignons": ("Champignons", r"champignon|pilze|mushroom"),
    "Kürbis": ("Kürbis", r"kürbis(?!kern)|hokkaido|butternut|squash|pumpkin"),
    "Rote Bete": ("Rote Bete", r"rote bete|rote beete|beetroot"),
    "Kohlrabi": ("Kohlrabi", r"kohlrabi"),
    "Spitzkohl": ("Spitzkohl", r"spitzkohl"),
    "Rotkohl": ("Rotkohl", r"rotkohl|blaukraut|red cabbage"),
    "Weißkohl": ("Weißkohl", r"weißkohl|weisskohl"),
    "Wirsing": ("Wirsing", r"wirsing|savoy"),
    "Rosenkohl": ("Rosenkohl", r"rosenkohl|brussels sprout"),
    "Grünkohl": ("Grünkohl", r"grünkohl|kale"),
    "Fenchel": ("Fenchel", r"fenchel(?!saat|samen)|fennel(?! seed)"),
    "Sellerie": ("Sellerie", r"sellerie|celery"),
    "Spargel": ("Spargel", r"spargel|asparagus"),
    "Erbsen": ("Erbsen", r"(?<!kicher)erbsen|\bpeas\b"),
    "Mais": ("Mais", r"\bmais\b|sweetcorn|\bcorn\b"),
    "Bohnen": ("Bohnen", r"bohnen|\bbeans\b"),
    "Feldsalat": ("Feldsalat", r"feldsalat"),
    "Rucola": ("Rucola", r"rucola|rauke|rocket"),
    "Avocado": ("Avocado", r"avocado"),
    "Ingwer": ("Ingwer", r"ingwer(?!pulver)|ginger"),
    "Mangold": ("Mangold", r"mangold|chard"),
    "Pak Choi": ("Pak Choi", r"pak ?choi"),
    "Zuckerschoten": ("Zuckerschoten", r"zuckerschote|mangetout|sugar snap"),
    "Radieschen": ("Radieschen", r"radieschen|radish"),
    "Petersilie": ("Petersilie", r"petersilie|parsley"),
    "Basilikum": ("Basilikum", r"basilikum|basil"),
    "Koriander": ("Koriander", r"koriander(?!saat|samen|pulver)|coriander(?! seed)|cilantro"),
    # Obst
    "Zitronen": ("Zitronen", r"zitrone|lemon"),
    "Limetten": ("Limetten", r"limette|\blime"),
    "Äpfel": ("Äpfel", r"\bapfel|äpfel|\bapple"),
    "Mango": ("Mango", r"\bmango"),
    # Milchprodukte & Eier
    "Feta": ("Feta", r"\bfeta|hirtenkäse|schafskäse"),
    "Mozzarella": ("Mozzarella", r"mozzarella"),
    "Burrata": ("Burrata", r"burrata"),
    "Parmesan": ("Parmesan", r"parmesan|parmigiano|grana padano"),
    "Gouda": ("Gouda", r"gouda"),
    "Emmentaler": ("Emmentaler", r"emmentaler"),
    "Bergkäse": ("Bergkäse", r"bergkäse"),
    "Halloumi": ("Halloumi", r"halloumi|grillkäse"),
    "Ziegenkäse": ("Ziegenkäse", r"ziegenkäse|goat"),
    "Ricotta": ("Ricotta", r"ricotta"),
    "Mascarpone": ("Mascarpone", r"mascarpone"),
    "Frischkäse": ("Frischkäse", r"frischkäse|cream cheese"),
    "Sahne": ("Sahne", r"sahne(?!meerrettich)|\bcream\b"),
    "Schmand": ("Schmand", r"schmand|saure sahne|sour cream"),
    "Crème fraîche": ("Creme fraiche", r"cr[eè]me fra[iî]che"),
    "Joghurt": ("Joghurt", r"joghurt|yoghurt|yogurt"),
    "Quark": ("Quark", r"\bquark"),
    "Butter": ("Butter", r"\bbutter\b|butterschmalz"),
    "Milch": ("Milch", r"\bmilch\b|\bmilk\b"),
    "Eier": ("Eier", r"\beier\b|\bei\b|\beggs?\b"),
    # Vorrat
    "Nudeln": ("Nudeln", r"nudeln|pasta|spaghetti|penne|fusilli|tagliatelle|linguine|rigatoni|farfalle|orecchiette|makkaroni|bandnudeln|maccheroni"),
    "Reis": ("Reis", r"\breis\b|basmati|jasmin|risottoreis|\brice\b"),
    "Gnocchi": ("Gnocchi", r"gnocchi"),
    "Tortellini": ("Tortellini", r"tortellini|ravioli"),
    "Linsen": ("Linsen", r"linsen|lentil"),
    "Kichererbsen": ("Kichererbsen", r"kichererbse|chickpea"),
    "Kokosmilch": ("Kokosmilch", r"kokosmilch|coconut milk"),
    "Tofu": ("Tofu", r"tofu"),
    "Couscous": ("Couscous", r"couscous"),
    "Bulgur": ("Bulgur", r"bulgur"),
    "Quinoa": ("Quinoa", r"quinoa"),
    "Tortilla": ("Tortilla Wraps", r"tortilla|wraps"),
    "Blätterteig": ("Blätterteig", r"blätterteig|puff pastry"),
    "Pizzateig": ("Pizzateig", r"pizzateig"),
    "Oliven": ("Oliven", r"oliven(?!öl)|\bolives"),
    "Passierte Tomaten": ("Passierte Tomaten", r"passierte tomaten|passata|stückige tomaten|tomatenstücke|dosentomaten|chopped tomatoes"),
    "Pesto": ("Pesto", r"pesto"),
    # Fleisch & Fisch
    "Hähnchen": ("Hähnchen", r"hähnchen|hühnchen|chicken"),
    "Hackfleisch": ("Hackfleisch", r"hackfleisch|\bhack\b|rinderhack|mince"),
    "Lachs": ("Lachs", r"lachs|salmon"),
    "Garnelen": ("Garnelen", r"garnele|shrimp|prawn"),
    "Speck": ("Speck", r"speck|bacon|pancetta"),
    "Chorizo": ("Chorizo", r"chorizo"),
}

# Angebote mit diesen Wörtern passen nicht zur Zutat (Paprika-Chips, Tomatensaft …)
OFFER_NOISE = re.compile(
    r"chips|snack|saft|getränk|drink|bonbon|riegel|schokolade|keks|gummi|eis\b|eiscreme|"
    r"hundefutter|katzenfutter|tiernahrung|shampoo|duschgel|pflanze|samen|saatgut|kerze|duft",
    re.I)

_ING_RX = {k: re.compile(v[1], re.I) for k, v in KEYWORDS.items()}
_lock = threading.Lock()
STATUS = {"running": False, "message": "", "updated_at": None, "count": 0, "error": None}
_key_cache = {"key": None}


def init_tables():
    c = db.conn()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS offers (
            id TEXT PRIMARY KEY,
            keyword TEXT NOT NULL,
            retailer TEXT NOT NULL,
            product TEXT NOT NULL,
            brand TEXT,
            price REAL,
            old_price REAL,
            unit TEXT,
            valid_from TEXT,
            valid_to TEXT,
            image TEXT,
            fetched_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_offers_keyword ON offers(keyword);
        CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
        """
    )
    c.commit()


def _kv_get(k):
    with db._lock:
        r = db.conn().execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return r[0] if r else None


def _kv_set(k, v):
    with db._lock:
        db.conn().execute("INSERT OR REPLACE INTO kv(k, v) VALUES (?,?)", (k, v))
        db.conn().commit()


# ---------- Marktguru ----------

def _find_key_candidates(text: str) -> list[str]:
    out = []
    for rx in (r"x-apikey\s*['\"]?\s*[:=]\s*['\"]([^'\"]{10,})['\"]",
               r"apiKey\s*['\"]?\s*[:=]\s*['\"]([^'\"]{10,})['\"]"):
        out += re.findall(rx, text, re.I)
    for m in re.findall(r"[A-Za-z0-9+/]{40,80}={0,2}", text):
        if 40 <= len(m) <= 60 and "=" in m:
            out.append(m)
    return list(dict.fromkeys(out))


def _valid_key(client: httpx.Client, key: str) -> bool:
    try:
        r = client.get(f"{API}/offers/search", params={"as": "web", "q": "milch", "limit": 1, "zipCode": ZIP},
                       headers={"x-apikey": key, "accept": "application/json"})
        return r.status_code == 200
    except Exception:  # noqa: BLE001
        return False


def get_key(client: httpx.Client, force: bool = False) -> str:
    if not force:
        key = _key_cache["key"] or _kv_get("marktguru_key")
        if key and _valid_key(client, key):
            _key_cache["key"] = key
            return key
    html = ""
    for path in ("/", "/search", "/suche"):
        try:
            r = client.get(SITE + path, headers={"user-agent": UA, "accept": "text/html"})
            if r.status_code == 200:
                html = r.text
                break
        except Exception:  # noqa: BLE001
            continue
    if not html:
        raise RuntimeError("marktguru.de nicht erreichbar")
    candidates = _find_key_candidates(html)
    # ältere Variante: Konfiguration als JSON im Quelltext
    for m in re.findall(r'<script\s+type="application/json">(.*?)</script>', html, re.S):
        try:
            cfg = json.loads(m).get("config", {})
            if cfg.get("apiKey"):
                candidates.insert(0, cfg["apiKey"])
        except Exception:  # noqa: BLE001
            pass
    scripts = re.findall(r"<script[^>]+src=[\"']([^\"']+)[\"']", html)[:20]
    for src in scripts:
        if src.startswith("//"):
            src = "https:" + src
        elif src.startswith("/"):
            src = SITE + src
        if not src.startswith("http"):
            continue
        try:
            js = client.get(src, headers={"user-agent": UA}).text
            candidates += _find_key_candidates(js)
        except Exception:  # noqa: BLE001
            continue
    for key in dict.fromkeys(candidates):
        if _valid_key(client, key):
            _key_cache["key"] = key
            _kv_set("marktguru_key", key)
            return key
    raise RuntimeError("Kein gültiger Marktguru-Schlüssel gefunden – die Seite hat sich evtl. geändert")


def _retailer_of(offer: dict) -> str | None:
    names = [a.get("name") or "" for a in offer.get("advertisers") or []]
    for want in RETAILERS:
        for n in names:
            if want.lower() in n.lower() or n.lower() in want.lower():
                return want
    return None


def _offer_text(o: dict) -> str:
    return " ".join(filter(None, [(o.get("product") or {}).get("name"), (o.get("brand") or {}).get("name"),
                                  o.get("description")]))


def search(client: httpx.Client, key: str, term: str) -> list[dict]:
    r = client.get(f"{API}/offers/search", params={"as": "web", "q": term, "limit": 60, "offset": 0, "zipCode": ZIP},
                   headers={"x-apikey": key, "accept": "application/json"})
    if r.status_code == 401:
        raise PermissionError("Schlüssel abgelaufen")
    r.raise_for_status()
    return r.json().get("results") or []


def refresh(only: list[str] | None = None) -> dict:
    """Holt die Angebote für alle (oder ausgewählte) Zutaten neu."""
    with _lock:
        if STATUS["running"]:
            return {"started": False}
        STATUS.update(running=True, error=None, message="Hole Zugangsschlüssel …")
    found = 0
    try:
        with httpx.Client(timeout=25, follow_redirects=True, headers={"user-agent": UA}) as client:
            key = get_key(client)
            rows = []
            items = [(k, v) for k, v in KEYWORDS.items() if not only or k in only]
            for i, (kw, (term, _)) in enumerate(items, 1):
                STATUS["message"] = f"Suche {term} ({i}/{len(items)})"
                try:
                    results = search(client, key, term)
                except PermissionError:
                    key = get_key(client, force=True)
                    results = search(client, key, term)
                except Exception as e:  # noqa: BLE001
                    log.info("Suche %s fehlgeschlagen: %s", term, e)
                    results = []
                for o in results:
                    retailer = _retailer_of(o)
                    if not retailer:
                        continue
                    text = _offer_text(o)
                    if OFFER_NOISE.search(text) or not _ING_RX[kw].search(text):
                        continue
                    vd = (o.get("validityDates") or [{}])[0]
                    rows.append((
                        f"{o.get('id')}:{kw}", kw, retailer, (o.get("product") or {}).get("name") or text[:80],
                        (o.get("brand") or {}).get("name"), o.get("price"), o.get("oldPrice"),
                        (o.get("unit") or {}).get("shortName"), (vd.get("from") or "")[:10], (vd.get("to") or "")[:10],
                        f"https://mg2de.b-cdn.net/api/v1/offers/{o.get('id')}/images/default/0/small.jpg",
                        time.time(),
                    ))
                time.sleep(DELAY)
            with db._lock:
                c = db.conn()
                if only:
                    c.executemany("DELETE FROM offers WHERE keyword=?", [(k,) for k in only])
                else:
                    c.execute("DELETE FROM offers")
                c.executemany("INSERT OR REPLACE INTO offers VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows)
                c.commit()
            found = len(rows)
        STATUS.update(message=f"{found} passende Angebote gefunden", count=found,
                      updated_at=time.time())
        _kv_set("offers_updated_at", str(time.time()))
        log.info("Angebote aktualisiert: %d", found)
    except Exception as e:  # noqa: BLE001
        log.warning("Angebote: %s", e)
        STATUS.update(message=f"Fehler: {e}", error=str(e))
    finally:
        STATUS["running"] = False
    return {"started": True, "found": found}


def refresh_async():
    threading.Thread(target=refresh, daemon=True).start()


def status() -> dict:
    s = dict(STATUS)
    if not s.get("updated_at"):
        v = _kv_get("offers_updated_at")
        s["updated_at"] = float(v) if v else None
    with db._lock:
        s["count"] = db.conn().execute("SELECT COUNT(*) FROM offers").fetchone()[0]
    s["zip"] = ZIP
    s["retailers"] = RETAILERS
    return s


# ---------- Abgleich mit Rezepten ----------

def active_offers(for_monday: dt.date | None = None) -> dict[str, list[dict]]:
    """Angebote je Zutat, die in der Woche ab for_monday (oder jetzt) gelten."""
    start = (for_monday or dt.date.today()).isoformat()
    end = ((for_monday or dt.date.today()) + dt.timedelta(days=6)).isoformat()
    with db._lock:
        rows = db.conn().execute(
            """SELECT * FROM offers WHERE (valid_to = '' OR valid_to >= ?) AND (valid_from = '' OR valid_from <= ?)
               ORDER BY price""", (start, end)).fetchall()
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["keyword"], []).append(dict(r))
    return out


def matched_keywords(ingredients: list[str]) -> list[str]:
    text = " \n ".join(ingredients).lower()
    return [k for k, rx in _ING_RX.items() if rx.search(text)]


def recipe_offers(ingredients: list[str], offers: dict[str, list[dict]]) -> list[dict]:
    """Zutaten des Rezepts, die gerade im Angebot sind, mit günstigstem Angebot."""
    out = []
    for kw in matched_keywords(ingredients):
        if kw in offers:
            best = offers[kw][0]
            out.append({"keyword": kw, "retailer": best["retailer"], "price": best["price"],
                        "product": best["product"], "retailers": sorted({o["retailer"] for o in offers[kw]})})
    return out


def list_offers() -> list[dict]:
    with db._lock:
        rows = db.conn().execute("SELECT * FROM offers ORDER BY keyword, price").fetchall()
    return [dict(r) for r in rows]
