"""Sprachmodell (Anthropic Claude) für Übersetzung, fleischfreie Alternative und Monsieur Cuisine."""
import json
import logging
import os
import re
import threading
import time

import httpx

from . import db

log = logging.getLogger("platedate.llm")

API_KEY = os.environ.get("ANTHROPIC_API_KEY", "").strip()
MODEL = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5").strip()
BASE = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")

SYSTEM = (
    "Du bist ein erfahrener Koch und Rezeptredakteur für einen deutschen Haushalt, "
    "der überwiegend vegetarisch kocht und einen Monsieur Cuisine (Lidl-Küchenmaschine, "
    "Stufen 1–10, Temperatur 37–130 °C, Linkslauf, Turbo) besitzt. "
    "Antworte ausschließlich mit gültigem JSON, ohne Erklärtext davor oder danach."
)


def configured() -> bool:
    return bool(API_KEY)


def init_tables():
    c = db.conn()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS recipe_extra (
            recipe_id INTEGER PRIMARY KEY,
            title_de TEXT,
            ingredients_de TEXT,
            steps_de TEXT,
            meat_alt TEXT,
            mc_worth INTEGER,
            mc_saves INTEGER,
            mc_note TEXT,
            mc_steps TEXT,
            error TEXT,
            updated_at REAL
        );
        """
    )
    c.commit()


def ask(prompt: str, max_tokens: int = 2500) -> dict:
    if not API_KEY:
        raise RuntimeError("ANTHROPIC_API_KEY ist nicht gesetzt")
    r = httpx.post(
        f"{BASE}/v1/messages", timeout=120,
        headers={"x-api-key": API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": MODEL, "max_tokens": max_tokens, "system": SYSTEM,
              "messages": [{"role": "user", "content": prompt}]},
    )
    if r.status_code != 200:
        raise RuntimeError(f"Sprachmodell antwortet mit {r.status_code}: {r.text[:200]}")
    text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise RuntimeError("Keine JSON-Antwort erhalten")
    return json.loads(m.group(0))


def check() -> dict:
    if not API_KEY:
        return {"ok": False, "message": "ANTHROPIC_API_KEY ist nicht gesetzt"}
    try:
        res = ask('Antworte mit {"ok": true}.', max_tokens=50)
        return {"ok": bool(res.get("ok")), "message": f"Verbunden ({MODEL})"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": str(e)[:200]}


# ---------- Daten ----------

def get_extra(recipe_id: int) -> dict | None:
    with db._lock:
        r = db.conn().execute("SELECT * FROM recipe_extra WHERE recipe_id=?", (recipe_id,)).fetchone()
    if not r:
        return None
    d = dict(r)
    for k in ("ingredients_de", "steps_de", "mc_steps"):
        d[k] = json.loads(d[k]) if d[k] else None
    return d


def extras_for(ids: list[int]) -> dict[int, dict]:
    return {i: e for i in ids if (e := get_extra(i))}


def _save(recipe_id: int, **fields):
    cur = get_extra(recipe_id) or {}
    cur.update(fields)
    vals = {k: (json.dumps(v, ensure_ascii=False) if k in ("ingredients_de", "steps_de", "mc_steps") and v is not None else v)
            for k, v in cur.items() if k != "recipe_id"}
    vals["updated_at"] = time.time()
    cols = ["recipe_id"] + list(vals)
    with db._lock:
        db.conn().execute(
            f"INSERT OR REPLACE INTO recipe_extra({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [recipe_id] + list(vals.values()))
        db.conn().commit()


# ---------- Anreichern ----------

def enrich(recipe: dict, force: bool = False) -> dict | None:
    """Übersetzung (bei englischen Rezepten), fleischfreie Alternative (bei Fleisch/Fisch)
    und Monsieur-Cuisine-Einschätzung – ein Aufruf pro Rezept."""
    if not API_KEY:
        return None
    have = get_extra(recipe["id"])
    if have and have.get("mc_worth") is not None and not have.get("error") and not force:
        return have
    en = recipe.get("lang") == "en"
    meat = recipe.get("diet") != "vegetarisch"
    prompt = f"""Rezept:
Titel: {recipe['title']}
Sprache: {'Englisch' if en else 'Deutsch'}
Ernährung: {recipe.get('diet')}
Gesamtzeit: {recipe.get('total_time') or 'unbekannt'} Minuten
Zutaten:
{chr(10).join('- ' + i for i in recipe['ingredients'])}
Zubereitung:
{chr(10).join(f'{n}. {s}' for n, s in enumerate(recipe['instructions'], 1))}

Aufgaben:
1. {"Übersetze Titel, Zutaten und Schritte natürlich ins Deutsche (metrische Einheiten, deutsche Zutatennamen, z. B. courgette → Zucchini, tin → Dose)." if en else "Keine Übersetzung nötig: title_de, ingredients_de und steps_de sind null."}
2. {"Das Rezept enthält Fleisch oder Fisch. Schlage eine konkrete fleischfreie Alternative vor, die geschmacklich passt (z. B. „Räuchertofu statt Speck, 2 EL Sojasoße zusätzlich“). Maximal 2 kurze Sätze." if meat else "Das Rezept ist vegetarisch: meat_alternative ist null."}
3. Schätze ein, ob sich der Monsieur Cuisine für dieses Gericht lohnt (Suppen, Currys, Risotto, Saucen, Teige, Pürees, Gedünstetes: ja; Ofen, Grill, Kurzgebratenes, Salate: meist nein). Wenn ja: wie viele Minuten Arbeit spart er ungefähr, und ein kurzer Grund.

Antworte genau in diesem JSON-Format:
{{"title_de": string|null, "ingredients_de": [string]|null, "steps_de": [string]|null,
 "meat_alternative": string|null,
 "mc": {{"worth": true|false, "saves_min": integer, "reason": string}}}}"""
    try:
        res = ask(prompt)
        mc = res.get("mc") or {}
        _save(recipe["id"],
              title_de=res.get("title_de") if en else None,
              ingredients_de=res.get("ingredients_de") if en else None,
              steps_de=res.get("steps_de") if en else None,
              meat_alt=res.get("meat_alternative") if meat else None,
              mc_worth=1 if mc.get("worth") else 0,
              mc_saves=int(mc.get("saves_min") or 0),
              mc_note=(mc.get("reason") or "")[:200],
              error=None)
    except Exception as e:  # noqa: BLE001
        log.warning("Anreichern von %s fehlgeschlagen: %s", recipe.get("title"), e)
        _save(recipe["id"], error=str(e)[:300])
    return get_extra(recipe["id"])


def mc_steps(recipe: dict) -> list[str] | None:
    """Monsieur-Cuisine-Schritte (nur wenn sich das Gerät lohnt)."""
    if not API_KEY:
        return None
    ex = get_extra(recipe["id"]) or enrich(recipe) or {}
    if not ex.get("mc_worth"):
        return None
    if ex.get("mc_steps"):
        return ex["mc_steps"]
    ingredients = ex.get("ingredients_de") or recipe["ingredients"]
    steps = ex.get("steps_de") or recipe["instructions"]
    prompt = f"""Schreibe dieses Rezept für den Monsieur Cuisine um.
Titel: {ex.get('title_de') or recipe['title']}
Zutaten:
{chr(10).join('- ' + i for i in ingredients)}
Klassische Zubereitung:
{chr(10).join(f'{n}. {s}' for n, s in enumerate(steps, 1))}

Regeln:
- Jeder Schritt nennt, was in den Mixtopf kommt, und dann in Klammern Zeit, Temperatur und Stufe,
  z. B. „Zwiebel und Knoblauch in den Mixtopf geben und zerkleinern (5 Sek., Stufe 5).“
  oder „Öl zugeben und andünsten (3 Min., 120 °C, Stufe 1).“
- Linkslauf angeben, wenn Stücke erhalten bleiben sollen (z. B. Linsen, Gemüsewürfel).
- Schritte außerhalb des Geräts (Ofen, Pfanne, Anrichten) normal beschreiben.
- Maximal 12 Schritte, kurz und konkret.

Antworte genau so: {{"steps": [string, ...]}}"""
    try:
        res = ask(prompt)
        st = [s for s in (res.get("steps") or []) if isinstance(s, str) and s.strip()]
        if st:
            _save(recipe["id"], mc_steps=st)
            return st
    except Exception as e:  # noqa: BLE001
        log.warning("MC-Schritte für %s fehlgeschlagen: %s", recipe.get("title"), e)
    return None


_bg_lock = threading.Lock()
BG = {"running": False, "done": 0, "total": 0}


def enrich_many_async(recipes: list[dict], force: bool = False):
    if not API_KEY or not recipes:
        return

    def work():
        with _bg_lock:
            BG.update(running=True, done=0, total=len(recipes))
            for r in recipes:
                enrich(r, force=force)
                BG["done"] += 1
            BG["running"] = False

    threading.Thread(target=work, daemon=True).start()
