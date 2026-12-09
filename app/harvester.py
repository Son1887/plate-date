"""Liest Rezepte von den Quellseiten aus und legt sie im Pool ab.

Ablauf je Seite:
1. Übersichtsseiten (start_urls) durchsuchen, inkl. einiger Folgeseiten
2. Sitemaps aus robots.txt lesen und weitere Rezept-Adressen sammeln
3. Adressen nacheinander abrufen, Rezeptdaten auslesen, prüfen und speichern
   bis die Obergrenze je Seite erreicht ist.
Es wird langsam (mit Pause zwischen den Abrufen) und gemäß robots.txt gelesen.
"""
import gzip
import json
import logging
import os
import random
import re
import threading
import time
import unicodedata
import urllib.robotparser
from urllib.parse import urljoin, urlparse, urldefrag
from xml.etree import ElementTree as ET

import httpx
from bs4 import BeautifulSoup
from recipe_scrapers import scrape_html

from . import db
from .course import check as course_check
from .diet import classify
from .sites import SITES, SITES_BY_KEY

log = logging.getLogger("platedate.harvester")

PER_SITE_LIMIT = int(os.environ.get("PER_SITE_LIMIT", "70"))
VEG_SHARE = float(os.environ.get("VEG_SHARE", "0.8"))
MAX_TIME = int(os.environ.get("MAX_TIME_MIN", "60"))
DELAY = float(os.environ.get("REQUEST_DELAY_SEC", "4"))
# Optional: FlareSolverr für Seiten mit Bot-Schutz, z. B. http://192.168.178.136:8191
FLARESOLVERR_URL = os.environ.get("FLARESOLVERR_URL", "").strip().rstrip("/")
MAX_CATEGORY_PAGES = int(os.environ.get("MAX_CATEGORY_PAGES", "15"))
MAX_SITEMAPS = int(os.environ.get("MAX_SITEMAPS", "15"))

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
HEADERS = {"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9,en;q=0.6"}

SKIP_PARTS = (
    "/tag/", "/category/", "/kategorie/", "/autor/", "/author/", "/page/", "/wp-content/",
    "/wp-json/", "/feed", "/suche", "/search", "/impressum", "/datenschutz", "/kontakt",
    "/newsletter", "/login", "/abo", "/shop", "/videos/", "/video/", "/galerie", "/gallery",
    "/cdn-cgi/", "/privacy", "/terms", "/cookie",
)
SKIP_EXT = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".pdf", ".xml", ".css", ".js", ".mp4")


class Status:
    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.stop_requested = False
        self.site = ""
        self.message = "Bereit"
        self.added = 0
        self.checked = 0
        self.started_at = None
        self.finished_at = None
        self.log: list[str] = []

    def note(self, msg: str):
        log.info(msg)
        with self.lock:
            self.message = msg
            self.log.append(time.strftime("%H:%M:%S ") + msg)
            self.log = self.log[-200:]

    def as_dict(self):
        with self.lock:
            return {
                "running": self.running, "site": self.site, "message": self.message,
                "added": self.added, "checked": self.checked,
                "started_at": self.started_at, "finished_at": self.finished_at,
                "log": self.log[-40:],
                "settings": {
                    "per_site_limit": PER_SITE_LIMIT, "veg_share": VEG_SHARE,
                    "max_time_min": MAX_TIME, "delay_sec": DELAY,
                },
            }


STATUS = Status()


def title_key(title: str) -> str:
    t = unicodedata.normalize("NFKD", title.lower())
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", t)


class Fetcher:
    def __init__(self):
        self.client = httpx.Client(headers=HEADERS, follow_redirects=True, timeout=25)
        self.last = 0.0
        self.last_status = None
        self.flare_hosts: set[str] = set()
        self.robots: dict[str, urllib.robotparser.RobotFileParser] = {}

    def _wait(self):
        pause = DELAY + random.uniform(0, DELAY / 2)
        gap = time.time() - self.last
        if gap < pause:
            time.sleep(pause - gap)
        self.last = time.time()

    def robots_for(self, base: str):
        if base not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            rp.sitemaps_found = []  # type: ignore[attr-defined]
            try:
                self._wait()
                r = self.client.get(base + "/robots.txt")
                if r.status_code in (403, 429, 503) and FLARESOLVERR_URL:
                    r = self._get_flare(base + "/robots.txt") or r
                    if r.status_code == 200:
                        # Chrome zeigt Textdateien in <pre> an
                        pre = BeautifulSoup(r.text, "html.parser").find("pre")
                        r.text = pre.get_text() if pre else BeautifulSoup(r.text, "html.parser").get_text("\n")
                lines = r.text.splitlines() if r.status_code == 200 else []
                rp.parse(lines)
                rp.sitemaps_found = [  # type: ignore[attr-defined]
                    l.split(":", 1)[1].strip() for l in lines if l.lower().startswith("sitemap:")
                ]
            except Exception as e:  # noqa: BLE001
                log.warning("robots.txt %s: %s", base, e)
                rp.parse([])
            self.robots[base] = rp
        return self.robots[base]

    def allowed(self, base: str, url: str) -> bool:
        try:
            return self.robots_for(base).can_fetch(UA, url)
        except Exception:  # noqa: BLE001
            return True

    def get(self, url: str):
        """Holt eine Seite. Sperrt die Seite automatische Abrufe (403/429/503) und ist
        FlareSolverr eingerichtet, wird über FlareSolverr (echter Chrome) abgerufen."""
        host = urlparse(url).netloc
        if FLARESOLVERR_URL and host in self.flare_hosts:
            return self._get_flare(url)
        self._wait()
        self.last_status = None
        try:
            r = self.client.get(url)
            self.last_status = r.status_code
            if r.status_code == 200:
                return r
            log.info("HTTP %s für %s", r.status_code, url)
        except Exception as e:  # noqa: BLE001
            log.info("Fehler bei %s: %s", url, e)
        if FLARESOLVERR_URL and self.last_status in (403, 429, 503):
            res = self._get_flare(url)
            if res is not None:
                self.flare_hosts.add(host)
                STATUS.note(f"{host} sperrt direkte Abrufe – nutze ab jetzt FlareSolverr")
            return res
        return None

    def _get_flare(self, url: str):
        self._wait()
        try:
            r = httpx.post(f"{FLARESOLVERR_URL}/v1", timeout=90, json={
                "cmd": "request.get", "url": url, "maxTimeout": 60000})
            data = r.json()
            sol = data.get("solution") or {}
            status = sol.get("status")
            self.last_status = status
            if data.get("status") == "ok" and status == 200:
                return FlareResponse(sol.get("url") or url, sol.get("response") or "")
            log.info("FlareSolverr: HTTP %s für %s (%s)", status, url, data.get("message"))
        except Exception as e:  # noqa: BLE001
            log.warning("FlareSolverr nicht erreichbar: %s", e)
            self.last_status = "FlareSolverr nicht erreichbar"
        return None


class FlareResponse:
    """Minimaler Ersatz für httpx.Response mit dem Ergebnis von FlareSolverr."""

    def __init__(self, url: str, html: str):
        self.url = url
        self.status_code = 200
        # Chrome zeigt XML (Sitemaps) in einer HTML-Hülle an – Inhalt wieder herausholen
        if "<urlset" not in html and "<sitemapindex" not in html and ("&lt;urlset" in html or "&lt;sitemapindex" in html):
            from html import unescape
            body = BeautifulSoup(html, "html.parser")
            pre = body.find("pre")
            html = unescape(pre.get_text() if pre else body.get_text())
        self.text = html
        self.content = html.encode("utf-8")


def same_site(url: str, base: str) -> bool:
    a = urlparse(url).netloc.removeprefix("www.")
    b = urlparse(base).netloc.removeprefix("www.")
    return a == b


# Sammelseiten wie „One-Pot-Rezepte – Gerichte aus einem Topf“ sind keine Rezepte
COLLECTION_TITLE = re.compile(r"\b(rezepte|ideen|gerichte aus|recipes|ideas)\b", re.I)


def looks_like_recipe(url: str, site: dict) -> bool:
    base = site["base"]
    if not same_site(url, base):
        return False
    path = urlparse(url).path.lower()
    pattern = site.get("recipe_pattern")
    if pattern and not re.match(pattern, path):
        return False
    if len(path.strip("/")) < 4:
        return False
    if any(p in path for p in SKIP_PARTS) or path.endswith(SKIP_EXT):
        return False
    if urlparse(url).query:
        return False
    return True


def links_on_page(html: str, page_url: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        href = urldefrag(urljoin(page_url, a["href"]))[0]
        if href.startswith("http"):
            out.append(href)
    return out


def next_pages(links: list[str], start_url: str) -> list[str]:
    """Folgeseiten einer Übersicht, z. B. ?page=2 oder /page/2/, aufsteigend sortiert."""
    found = {}
    for l in links:
        if not same_site(l, start_url):
            continue
        p = urlparse(l)
        m = re.search(r"/(?:page|seite)/(\d+)", p.path) or re.search(r"(?:^|&)(?:page|seite|pagenumber|p)=(\d+)", p.query, re.I)
        if m:
            n = int(m.group(1))
            if 0 < n <= 60:
                found.setdefault(l, n)
    return [u for u, _ in sorted(found.items(), key=lambda kv: kv[1])]


def collect_from_categories(f: Fetcher, site: dict) -> list[str]:
    urls: list[str] = []
    for start in site["start_urls"]:
        queue, seen_pages = [start], set()
        while queue and len(seen_pages) < MAX_CATEGORY_PAGES and not STATUS.stop_requested:
            page = queue.pop(0)
            if page in seen_pages:
                continue
            seen_pages.add(page)
            r = f.get(page)
            if not r:
                STATUS.note(f"{site['name']}: Übersichtsseite nicht abrufbar (HTTP {f.last_status}): {page}")
                continue
            links = links_on_page(r.text, str(r.url))
            urls += [l for l in links if looks_like_recipe(l, site) and l not in seen_pages]
            queue += [p for p in next_pages(links, start) if p not in seen_pages]
        STATUS.note(f"{site['name']}: {len(seen_pages)} Übersichtsseiten gelesen, {len(urls)} Rezept-Adressen")
    # Übersichtsseiten selbst sind keine Rezepte
    starts = {s.rstrip("/") for s in site["start_urls"]}
    return [u for u in dict.fromkeys(urls) if u.rstrip("/") not in starts]


def parse_sitemap(content: bytes) -> tuple[list[str], list[str]]:
    if content[:2] == b"\x1f\x8b":
        content = gzip.decompress(content)
    try:
        root = ET.fromstring(content)
    except ET.ParseError:
        return [], []
    tag = root.tag.lower()
    locs = [el.text.strip() for el in root.iter() if el.tag.lower().endswith("loc") and el.text]
    if tag.endswith("sitemapindex"):
        return locs, []
    return [], locs


def collect_from_sitemaps(f: Fetcher, site: dict) -> list[str]:
    rp = f.robots_for(site["base"])
    queue = list(getattr(rp, "sitemaps_found", [])) or [site["base"] + "/sitemap.xml"]
    seen, pages = set(), []
    while queue and len(seen) < MAX_SITEMAPS and not STATUS.stop_requested:
        # Sitemaps mit Rezept-Bezug zuerst
        queue.sort(key=lambda u: 0 if re.search(r"rezept|recipe", u, re.I) else 1)
        sm = queue.pop(0)
        if sm in seen:
            continue
        seen.add(sm)
        r = f.get(sm)
        if not r:
            STATUS.note(f"{site['name']}: Sitemap nicht abrufbar (HTTP {f.last_status}): {sm}")
            continue
        children, locs = parse_sitemap(r.content)
        # Kinder-Sitemaps ohne erkennbaren Rezeptbezug nur, wenn keine mit Bezug existieren
        recipe_children = [c for c in children if re.search(r"rezept|recipe|post", c, re.I)]
        queue += recipe_children or children
        pages += [l for l in locs if looks_like_recipe(l, site)]
    STATUS.note(f"{site['name']}: {len(seen)} Sitemaps gelesen, {len(pages)} Adressen gefunden")
    random.shuffle(pages)
    return pages


def german_yields(y):
    if not y:
        return y
    y = re.sub(r"\bservings?\b", lambda m: "Portionen" if m.group(0).endswith("s") else "Portion", y)
    return re.sub(r"\bitems?\b", "Stück", y)


def fallback_title(html: str) -> str:
    """Titel aus JSON-LD (Recipe.name), og:title oder <h1>, falls der Ausleser keinen findet."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "")
        except Exception:  # noqa: BLE001
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack += d
            elif isinstance(d, dict):
                types = d.get("@type")
                types = types if isinstance(types, list) else [types]
                if "Recipe" in types and isinstance(d.get("name"), str) and d["name"].strip():
                    return d["name"].strip()
                stack += [v for v in d.values() if isinstance(v, (list, dict))]
    og = soup.find("meta", property="og:title")
    if og and og.get("content"):
        return re.split(r"\s[|–-]\s", og["content"].strip())[0]
    h1 = soup.find("h1")
    return h1.get_text(" ", strip=True) if h1 else ""


def extract(html: str, url: str, site: dict) -> tuple[dict | None, str]:
    try:
        s = scrape_html(html, org_url=url, supported_only=False)
    except Exception as e:  # noqa: BLE001
        return None, f"keine Rezeptdaten ({type(e).__name__})"

    def safe(fn, default=None):
        try:
            v = fn()
            return v if v not in ("", None) else default
        except Exception:  # noqa: BLE001
            return default

    title = safe(s.title, "")
    ingredients = [i.strip() for i in safe(s.ingredients, []) if i and i.strip()]
    steps = [i.strip() for i in safe(s.instructions_list, []) if i and i.strip()]
    if not title:
        title = fallback_title(html)
    title = re.sub(r"\s+Rezept$", "", title.strip())
    if not title:
        return None, "kein Titel"
    if COLLECTION_TITLE.search(title):
        return None, "Sammelseite, kein Einzelrezept"
    category = safe(s.category, "") or ""
    keywords = safe(s.keywords, "") or ""
    if isinstance(category, list):
        category = ", ".join(map(str, category))
    if isinstance(keywords, list):
        keywords = ", ".join(map(str, keywords))
    not_main = course_check(title, str(category), str(keywords))
    if not_main:
        return None, not_main
    if len(ingredients) < 3:
        return None, "zu wenige Zutaten"
    if not steps:
        return None, "keine Zubereitungsschritte"
    total = safe(s.total_time)
    try:
        total = int(total) if total is not None else None
    except (TypeError, ValueError):
        total = None
    if total and MAX_TIME and total > MAX_TIME:
        return None, f"zu lang ({total} Min.)"
    diet, hits = classify(ingredients, title)
    return {
        "url": url,
        "source": site["key"],
        "lang": site["lang"],
        "title": title.strip(),
        "title_key": title_key(title),
        "image": safe(s.image),
        "total_time": total,
        "yields": german_yields(safe(s.yields)),
        "ingredients": ingredients,
        "instructions": steps,
        "diet": diet,
        "diet_hits": hits,
        "category": str(category)[:200],
        "keywords": str(keywords)[:500],
    }, "ok"


def harvest_site(f: Fetcher, site: dict):
    veg_target = round(PER_SITE_LIMIT * VEG_SHARE)
    meat_target = PER_SITE_LIMIT - veg_target
    counts = db.counts_for(site["key"])
    have_veg = counts["vegetarisch"]
    have_meat = counts["fleisch"] + counts["fisch"]
    if have_veg >= veg_target and have_meat >= meat_target:
        STATUS.note(f"{site['name']}: schon voll ({have_veg} vegetarisch, {have_meat} mit Fleisch/Fisch)")
        return

    STATUS.note(f"{site['name']}: suche Rezepte …")
    candidates = collect_from_categories(f, site)
    if have_veg + len(candidates) < veg_target or have_meat < meat_target:
        candidates += collect_from_sitemaps(f, site)
    candidates = [c for c in dict.fromkeys(candidates)]

    tries, max_tries = 0, PER_SITE_LIMIT * 5
    for url in candidates:
        if STATUS.stop_requested:
            return
        if have_veg >= veg_target and have_meat >= meat_target:
            break
        if tries >= max_tries:
            STATUS.note(f"{site['name']}: Versuchsgrenze erreicht")
            break
        if db.attempted(url):
            continue
        if not f.allowed(site["base"], url):
            db.log_attempt(url, site["key"], "skip", "robots.txt verbietet")
            continue
        tries += 1
        with STATUS.lock:
            STATUS.checked += 1
        r = f.get(url)
        if not r:
            db.log_attempt(url, site["key"], "fehler",
                           f"nicht erreichbar (HTTP {f.last_status})" if f.last_status else "nicht erreichbar")
            continue
        recipe, reason = extract(r.text, str(r.url), site)
        if not recipe:
            db.log_attempt(url, site["key"], "skip", reason)
            continue
        if db.title_exists(recipe["title_key"]):
            db.log_attempt(url, site["key"], "skip", "Titel schon im Pool")
            continue
        is_veg = recipe["diet"] == "vegetarisch"
        if is_veg and have_veg >= veg_target:
            db.log_attempt(url, site["key"], "skip", "genug vegetarische")
            continue
        if not is_veg and have_meat >= meat_target:
            db.log_attempt(url, site["key"], "skip", "genug mit Fleisch/Fisch")
            continue
        db.add_recipe(recipe)
        db.log_attempt(url, site["key"], "ok")
        if is_veg:
            have_veg += 1
        else:
            have_meat += 1
        with STATUS.lock:
            STATUS.added += 1
        STATUS.note(f"{site['name']}: + {recipe['title']} ({have_veg} veg. / {have_meat} Fleisch)")
    STATUS.note(f"{site['name']}: fertig – {have_veg} vegetarisch, {have_meat} mit Fleisch/Fisch")


def test_url(url: str) -> dict:
    """Prüft eine einzelne Adresse und sagt, ob und warum sie (nicht) übernommen würde."""
    site = next((s for s in SITES if same_site(url, s["base"])), None)
    if not site:
        return {"ok": False, "reason": "Adresse gehört zu keiner der Quellen"}
    f = Fetcher()
    out = {"site": site["name"], "pattern_ok": looks_like_recipe(url, site),
           "robots_ok": f.allowed(site["base"], url)}
    r = f.get(url)
    if not r:
        st = f.last_status
        why = (f"HTTP {st} – die Seite blockiert automatische Abrufe"
               + ("" if FLARESOLVERR_URL else "; FLARESOLVERR_URL setzen") if st in (401, 403, 429, 503)
               else f"HTTP {st}" if isinstance(st, int) else (st or "keine Verbindung"))
        return {**out, "ok": False, "reason": f"Seite nicht erreichbar ({why})"}
    recipe, reason = extract(r.text, str(r.url), site)
    if not recipe:
        return {**out, "ok": False, "reason": reason}
    return {**out, "ok": True, "reason": "würde übernommen", "recipe": {
        k: recipe[k] for k in ("title", "total_time", "yields", "diet", "diet_hits", "ingredients", "image", "category")}}


def run(site_keys: list[str] | None = None):
    with STATUS.lock:
        if STATUS.running:
            return False
        STATUS.running = True
        STATUS.stop_requested = False
        STATUS.added = 0
        STATUS.checked = 0
        STATUS.started_at = time.time()
        STATUS.finished_at = None

    def work():
        removed = db.remove_where(lambda r: COLLECTION_TITLE.search(r["title"])
                                  or course_check(r["title"], r.get("category") or "", r.get("keywords") or ""))
        if removed:
            STATUS.note(f"{removed} Rezept(e) aus dem Pool entfernt (kein Hauptgericht oder Sammelseite)")
        f = Fetcher()
        try:
            sites = [SITES_BY_KEY[k] for k in site_keys] if site_keys else SITES
            for site in sites:
                if STATUS.stop_requested:
                    break
                with STATUS.lock:
                    STATUS.site = site["name"]
                try:
                    harvest_site(f, site)
                except Exception as e:  # noqa: BLE001
                    log.exception("Fehler bei %s", site["name"])
                    STATUS.note(f"{site['name']}: Fehler – {e}")
            STATUS.note("Abgebrochen" if STATUS.stop_requested else
                        f"Fertig – {STATUS.added} neue Rezepte im Pool")
        finally:
            with STATUS.lock:
                STATUS.running = False
                STATUS.site = ""
                STATUS.finished_at = time.time()

    threading.Thread(target=work, daemon=True).start()
    return True


def stop():
    with STATUS.lock:
        STATUS.stop_requested = True
