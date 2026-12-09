"""Überträgt Rezepte aus dem Kochbuch nach Mealie (Import per URL + Tag)."""
import logging
import os
import threading

import uuid

import httpx

from . import db, llm

log = logging.getLogger("platedate.mealie")
_push_lock = threading.Lock()


def base_url() -> str:
    return os.environ.get("MEALIE_URL", "").strip().rstrip("/")


def token() -> str:
    return os.environ.get("MEALIE_API_TOKEN", "").strip()


def tag_name() -> str:
    return os.environ.get("MEALIE_TAG", "Plate Date").strip() or "Plate Date"


def recipe_link(slug: str) -> str:
    # Mealie 2.x: /g/<Gruppe>/r/<slug>, Mealie 1.x: /recipe/<slug>
    path = os.environ.get("MEALIE_RECIPE_PATH", "/g/home/r/{slug}")
    return base_url() + path.replace("{slug}", slug)


def configured() -> bool:
    return bool(base_url() and token())


def _client() -> httpx.Client:
    return httpx.Client(base_url=base_url(), timeout=90,
                        headers={"Authorization": f"Bearer {token()}"})


def check() -> dict:
    if not configured():
        return {"ok": False, "message": "MEALIE_URL und MEALIE_API_TOKEN sind nicht gesetzt"}
    try:
        with _client() as c:
            r = c.get("/api/users/self")
            if r.status_code == 200:
                name = r.json().get("fullName") or r.json().get("username") or "?"
                return {"ok": True, "message": f"Verbunden als {name}"}
            return {"ok": False, "message": f"Mealie antwortet mit {r.status_code}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "message": f"Nicht erreichbar: {e}"}


def _set(recipe_id: int, status: str, slug: str | None = None, error: str | None = None):
    with db._lock:
        db.conn().execute(
            "UPDATE cookbook SET mealie_status=?, mealie_slug=COALESCE(?, mealie_slug), mealie_error=? WHERE recipe_id=?",
            (status, slug, (error or "")[:300] or None, recipe_id))
        db.conn().commit()


def _ensure_tag(c: httpx.Client, name: str | None = None) -> dict:
    name = name or tag_name()
    r = c.get("/api/organizers/tags", params={"search": name, "perPage": 50})
    r.raise_for_status()
    for t in r.json().get("items", []):
        if t.get("name", "").lower() == name.lower():
            return t
    r = c.post("/api/organizers/tags", json={"name": name})
    r.raise_for_status()
    return r.json()


def _create_from_url(c: httpx.Client, url: str) -> str:
    last = None
    for path in ("/api/recipes/create/url", "/api/recipes/create-url"):
        r = c.post(path, json={"url": url, "includeTags": False})
        if r.status_code in (200, 201):
            slug = r.json()
            if isinstance(slug, dict):
                slug = slug.get("slug")
            return str(slug)
        last = r
        if r.status_code not in (404, 405):
            break
    raise RuntimeError(f"Import fehlgeschlagen ({last.status_code}): {last.text[:200]}")


def push(recipe_id: int) -> None:
    if not configured():
        _set(recipe_id, "nicht verbunden")
        return
    rec = db.get_recipe(recipe_id)
    if not rec:
        return
    _set(recipe_id, "läuft")
    try:
        with _client() as c:
            slug = _create_from_url(c, rec["url"])
            tag = _ensure_tag(c)
            r = c.get(f"/api/recipes/{slug}")
            r.raise_for_status()
            current = r.json()
            tags = current.get("tags") or []
            if not any(t.get("id") == tag.get("id") for t in tags):
                tags.append(tag)
                r = c.patch(f"/api/recipes/{slug}", json={"tags": tags})
                r.raise_for_status()
            slug = _enrich_in_mealie(c, rec, slug, current, tags) or slug
        _set(recipe_id, "ok", slug=slug)
        log.info("Nach Mealie übertragen: %s → %s", rec["title"], slug)
    except Exception as e:  # noqa: BLE001
        log.warning("Mealie-Import für %s fehlgeschlagen: %s", rec["title"], e)
        _set(recipe_id, "fehler", error=str(e))


def _push_locked(recipe_id: int) -> None:
    with _push_lock:  # nacheinander, damit der Tag nicht doppelt angelegt wird
        push(recipe_id)


def _step(text: str, title: str = "") -> dict:
    return {"id": str(uuid.uuid4()), "title": title, "text": text, "ingredientReferences": []}


def _enrich_in_mealie(c: httpx.Client, rec: dict, slug: str, current: dict, tags: list) -> str | None:
    """Deutsche Fassung, Monsieur-Cuisine-Version und Fleisch-Alternative ergänzen."""
    if not llm.configured():
        return None
    ex = llm.enrich(rec) or {}
    mc = llm.mc_steps(rec) if ex.get("mc_worth") else None
    patch: dict = {}
    steps = current.get("recipeInstructions") or []
    if ex.get("steps_de"):
        steps = [_step(s) for s in ex["steps_de"]]
    if mc:
        steps = [dict(s) for s in steps]
        if steps:
            steps[0]["title"] = "Klassisch"
        steps += [_step(s, "Monsieur Cuisine" if i == 0 else "") for i, s in enumerate(mc)]
    if ex.get("steps_de") or mc:
        patch["recipeInstructions"] = steps
    if ex.get("title_de"):
        patch["name"] = ex["title_de"]
    if ex.get("meat_alt"):
        notes = list(current.get("notes") or [])
        notes.append({"title": "Fleischfreie Alternative", "text": ex["meat_alt"]})
        patch["notes"] = notes
    if mc:
        mc_tag = _ensure_tag(c, "Monsieur Cuisine")
        if not any(t.get("id") == mc_tag.get("id") for t in tags):
            patch["tags"] = tags + [mc_tag]
    if ex.get("ingredients_de"):
        patch["recipeIngredient"] = [
            {"referenceId": str(uuid.uuid4()), "note": i, "display": i, "originalText": i,
             "quantity": 0, "unit": None, "food": None, "disableAmount": True}
            for i in ex["ingredients_de"]]
    if not patch:
        return None
    r = c.patch(f"/api/recipes/{slug}", json=patch)
    if r.status_code >= 400 and "recipeIngredient" in patch:
        # ältere/neuere Mealie-Versionen erwarten ein anderes Zutatenformat – ohne Zutaten erneut
        patch.pop("recipeIngredient")
        r = c.patch(f"/api/recipes/{slug}", json=patch)
    if r.status_code >= 400:
        log.warning("Mealie-Ergänzung für %s fehlgeschlagen: %s %s", slug, r.status_code, r.text[:200])
        return None
    try:
        return r.json().get("slug") or slug
    except Exception:  # noqa: BLE001
        return slug


def push_async(recipe_id: int) -> None:
    threading.Thread(target=_push_locked, args=(recipe_id,), daemon=True).start()


def retry_open() -> int:
    with db._lock:
        rows = db.conn().execute(
            "SELECT recipe_id FROM cookbook WHERE mealie_status IN ('fehler','nicht verbunden','offen')"
        ).fetchall()
    for r in rows:
        push_async(r[0])
    return len(rows)
