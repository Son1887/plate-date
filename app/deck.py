"""Wochenrunde, Abstimmen und Matches."""
import datetime as dt
import json
import logging
import os
import random
import secrets
import threading
import time

from . import db, llm, mealie, offers

log = logging.getLogger("platedate.deck")

VEG_COUNT = int(os.environ.get("VEG_COUNT", "18"))
MEAT_COUNT = int(os.environ.get("MEAT_COUNT", "2"))
DECK_WEEKDAY = int(os.environ.get("DECK_WEEKDAY", "5"))  # 0=Mo … 5=Sa
DECK_HOUR = int(os.environ.get("DECK_HOUR", "6"))
REPEAT_AFTER_WEEKS = int(os.environ.get("REPEAT_AFTER_WEEKS", "8"))
# Abends soll es schnell gehen: die meisten Rezepte bis QUICK_MAX_MIN,
# höchstens LONG_PER_WEEK Rezepte dürfen länger dauern (z. B. fürs Wochenende)
QUICK_MAX_MIN = int(os.environ.get("QUICK_MAX_MIN", "30"))
LONG_PER_WEEK = int(os.environ.get("LONG_PER_WEEK", "5"))

MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August",
          "September", "Oktober", "November", "Dezember"]


# ---------- Nutzer ----------

def users() -> dict[str, str]:
    """Name → PIN aus USER1_NAME/USER1_PIN und USER2_NAME/USER2_PIN."""
    out = {}
    for i in (1, 2):
        name = os.environ.get(f"USER{i}_NAME", ["Sebastian", "Helen"][i - 1]).strip()
        pin = os.environ.get(f"USER{i}_PIN", "").strip()
        if name:
            out[name] = pin
    return out


def partner_of(user: str) -> str | None:
    others = [u for u in users() if u != user]
    return others[0] if others else None


def login(name: str, pin: str) -> str | None:
    u = users()
    if name not in u:
        return None
    if u[name] and not secrets.compare_digest(u[name], pin or ""):
        return None
    token = secrets.token_urlsafe(32)
    with db._lock:
        db.conn().execute("INSERT INTO sessions(token, user, created_at) VALUES (?,?,?)",
                          (token, name, time.time()))
        db.conn().commit()
    return token


def user_for(token: str | None) -> str | None:
    if not token:
        return None
    with db._lock:
        row = db.conn().execute("SELECT user FROM sessions WHERE token=?", (token,)).fetchone()
    if not row or row["user"] not in users():
        return None
    return row["user"]


def logout(token: str) -> None:
    with db._lock:
        db.conn().execute("DELETE FROM sessions WHERE token=?", (token,))
        db.conn().commit()


# ---------- Wochen ----------

def next_monday(today: dt.date | None = None) -> dt.date:
    today = today or dt.date.today()
    return today + dt.timedelta(days=(7 - today.weekday()) or 7)


def week_id_for(monday: dt.date) -> str:
    y, w, _ = monday.isocalendar()
    return f"{y}-W{w:02d}"


def week_label(monday: dt.date) -> tuple[str, str]:
    sunday = monday + dt.timedelta(days=6)
    w = monday.isocalendar()[1]
    if monday.month == sunday.month:
        rng = f"{monday.day}.–{sunday.day}. {MONTHS[sunday.month - 1]}"
    else:
        rng = f"{monday.day}. {MONTHS[monday.month - 1]} – {sunday.day}. {MONTHS[sunday.month - 1]}"
    return f"Woche {w}", rng


def current_week() -> dict | None:
    with db._lock:
        row = db.conn().execute("SELECT * FROM weeks ORDER BY monday DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def _recent_recipe_ids(weeks: int) -> set[int]:
    with db._lock:
        rows = db.conn().execute(
            """SELECT d.recipe_id FROM deck_items d JOIN weeks w ON w.id=d.week_id
               WHERE w.id IN (SELECT id FROM weeks ORDER BY monday DESC LIMIT ?)""", (weeks,)
        ).fetchall()
        cb = db.conn().execute("SELECT recipe_id FROM cookbook").fetchall()
    return {r[0] for r in rows} | {r[0] for r in cb}


def _is_quick(row) -> bool:
    return bool(row["total_time"]) and row["total_time"] <= QUICK_MAX_MIN


def _pick(diet_sql: str, count: int, exclude: set[int], quick: bool | None = None,
          offer_map: dict | None = None, taken: set[int] | None = None) -> list[int]:
    """quick=True: nur schnelle, quick=False: nur längere/unbekannte, None: alle.
    Rezepte mit Zutaten im Angebot werden bevorzugt."""
    if count <= 0:
        return []
    with db._lock:
        rows = db.conn().execute(
            f"SELECT id, source, total_time, ingredients FROM recipes WHERE {diet_sql}"
        ).fetchall()
    if quick is not None:
        rows = [r for r in rows if _is_quick(r) == quick]
    taken = taken or set()
    rows = [r for r in rows if r["id"] not in taken]  # schon in dieser Runde: nie doppelt
    fresh = [r for r in rows if r["id"] not in exclude]
    pool = fresh if len(fresh) >= count else list(rows)
    # Quellen abwechseln, damit nicht 10 Rezepte von derselben Seite kommen
    def score(r) -> float:
        hits = len(offers.recipe_offers(json.loads(r["ingredients"]), offer_map)) if offer_map else 0
        return min(hits, 3) + random.random() * 1.5

    by_src: dict[str, list[int]] = {}
    for r in sorted(pool, key=score):  # aufsteigend, pop() nimmt die besten zuerst
        by_src.setdefault(r["source"], []).append(r["id"])
    order = list(by_src)
    random.shuffle(order)
    picked: list[int] = []
    while len(picked) < count and any(by_src.values()):
        for src in order:
            if by_src[src] and len(picked) < count:
                picked.append(by_src[src].pop())
    return picked


def create_deck(monday: dt.date | None = None, replace: bool = False) -> dict:
    monday = monday or next_monday()
    wid = week_id_for(monday)
    with db._lock:
        exists = db.conn().execute("SELECT 1 FROM weeks WHERE id=?", (wid,)).fetchone()
    if exists and not replace:
        return {"week_id": wid, "created": False}
    exclude = _recent_recipe_ids(REPEAT_AFTER_WEEKS)
    total = VEG_COUNT + MEAT_COUNT
    quick_target = max(0, total - LONG_PER_WEEK)
    # erst schnelle Rezepte (anteilig auf vegetarisch und Fleisch verteilt) …
    meat_quick = round(MEAT_COUNT * quick_target / total) if total else 0
    veg_quick = quick_target - meat_quick
    offer_map = offers.active_offers(monday)
    meat = _pick("diet IN ('fleisch','fisch')", min(meat_quick, MEAT_COUNT), exclude, quick=True, offer_map=offer_map)
    veg = _pick("diet='vegetarisch'", min(veg_quick, VEG_COUNT), exclude, quick=True, offer_map=offer_map,
                taken=set(meat))
    # … dann die restlichen Plätze mit beliebigen Rezepten (schnell oder länger) auffüllen
    for diet_sql, lst, target in (("diet IN ('fleisch','fisch')", meat, MEAT_COUNT),
                                  ("diet='vegetarisch'", veg, VEG_COUNT)):
        lst += _pick(diet_sql, target - len(lst), exclude, offer_map=offer_map, taken=set(veg) | set(meat))
    ids = list(dict.fromkeys(veg + meat))
    random.shuffle(ids)
    with db._lock:
        c = db.conn()
        if exists:
            c.execute("DELETE FROM deck_items WHERE week_id=?", (wid,))
            c.execute("DELETE FROM votes WHERE week_id=?", (wid,))
        c.execute("INSERT OR REPLACE INTO weeks(id, monday, created_at) VALUES (?,?,?)",
                  (wid, monday.isoformat(), time.time()))
        c.executemany("INSERT INTO deck_items(week_id, recipe_id, position) VALUES (?,?,?)",
                      [(wid, rid, i) for i, rid in enumerate(ids)])
        c.commit()
    log.info("Neue Runde %s mit %d Rezepten (%d vegetarisch, %d Fleisch/Fisch)",
             wid, len(ids), len(veg), len(meat))
    llm.enrich_many_async([r for i in ids if (r := db.get_recipe(i))])
    return {"week_id": wid, "created": True, "count": len(ids)}


# ---------- Abstimmen ----------

def apply_extra(d: dict, ex: dict | None) -> dict:
    """Deutsche Fassung, Fleisch-Alternative und MC-Einschätzung ins Rezept übernehmen."""
    d["meat_alt"] = d["mc_worth"] = d["mc_saves"] = d["mc_note"] = None
    d["translated"] = False
    if not ex:
        return d
    if ex.get("title_de"):
        d["orig_title"] = d["title"]
        d["title"] = ex["title_de"]
        d["translated"] = True
    if ex.get("ingredients_de"):
        d["ingredients"] = ex["ingredients_de"]
    if ex.get("steps_de"):
        d["instructions"] = ex["steps_de"]
    d["meat_alt"] = ex.get("meat_alt")
    d["mc_worth"] = ex.get("mc_worth")
    d["mc_saves"] = ex.get("mc_saves")
    d["mc_note"] = ex.get("mc_note")
    return d



def _summary(row) -> dict:
    d = dict(row)
    d["ingredients"] = json.loads(d.get("ingredients") or "[]")
    d["instructions"] = json.loads(d.get("instructions") or "[]")
    d.pop("diet_hits", None)
    d.pop("title_key", None)
    return d


def deck_for(user: str) -> dict:
    wk = current_week()
    if not wk:
        return {"week": None, "items": []}
    partner = partner_of(user)
    monday = dt.date.fromisoformat(wk["monday"])
    title, rng = week_label(monday)
    with db._lock:
        c = db.conn()
        rows = c.execute(
            """SELECT r.*, d.position FROM deck_items d JOIN recipes r ON r.id=d.recipe_id
               WHERE d.week_id=? ORDER BY d.position""", (wk["id"],)
        ).fetchall()
        votes = c.execute("SELECT recipe_id, user, vote FROM votes WHERE week_id=?",
                          (wk["id"],)).fetchall()
        cb = {r[0]: r[1] for r in c.execute("SELECT recipe_id, reason FROM cookbook").fetchall()}
    offer_map = offers.active_offers(monday)
    extras = llm.extras_for([r["id"] for r in rows])
    mine = {v["recipe_id"]: v["vote"] for v in votes if v["user"] == user}
    theirs = {v["recipe_id"]: v["vote"] for v in votes if v["user"] == partner}
    items = []
    for r in rows:
        d = _summary(r)
        apply_extra(d, extras.get(r["id"]))
        d["offers"] = offers.recipe_offers(d["ingredients"], offer_map)
        d["my_vote"] = mine.get(r["id"])
        # verdeckt: die Stimme des anderen gibt es erst nach der eigenen
        d["partner_vote"] = theirs.get(r["id"]) if r["id"] in mine else None
        d["in_cookbook"] = r["id"] in cb
        items.append(d)
    return {
        "week": {"id": wk["id"], "title": title, "range": rng},
        "user": user,
        "partner": partner,
        "partner_done": len(theirs),
        "my_done": len(mine),
        "items": items,
    }


def vote(user: str, recipe_id: int, choice: str) -> dict:
    if choice not in ("yes", "no", "heart"):
        raise ValueError("ungültige Stimme")
    wk = current_week()
    if not wk:
        raise ValueError("keine Runde")
    partner = partner_of(user)
    with db._lock:
        c = db.conn()
        if not c.execute("SELECT 1 FROM deck_items WHERE week_id=? AND recipe_id=?",
                         (wk["id"], recipe_id)).fetchone():
            raise ValueError("Rezept gehört nicht zur Runde")
        c.execute("INSERT OR REPLACE INTO votes(week_id, recipe_id, user, vote, ts) VALUES (?,?,?,?,?)",
                  (wk["id"], recipe_id, user, choice, time.time()))
        c.commit()
        row = c.execute("SELECT vote FROM votes WHERE week_id=? AND recipe_id=? AND user=?",
                        (wk["id"], recipe_id, partner)).fetchone()
    partner_vote = row["vote"] if row else None
    added, reason = False, None
    if choice == "heart":
        added, reason = add_to_cookbook(recipe_id, wk["id"], "heart", user), "heart"
    elif choice == "yes" and partner_vote in ("yes", "heart"):
        added, reason = add_to_cookbook(recipe_id, wk["id"], "match", user), "match"
    return {
        "partner_vote": partner_vote,
        "match": choice in ("yes", "heart") and partner_vote in ("yes", "heart"),
        "added": added,
        "reason": reason,
    }


def add_to_cookbook(recipe_id: int, week_id: str | None, reason: str, by_user: str) -> bool:
    with db._lock:
        c = db.conn()
        cur = c.execute(
            """INSERT OR IGNORE INTO cookbook(recipe_id, week_id, reason, by_user, added_at)
               VALUES (?,?,?,?,?)""", (recipe_id, week_id, reason, by_user, time.time()))
        c.commit()
        new = cur.rowcount > 0
    if new:
        mealie.push_async(recipe_id)
    return new


def matches_for(user: str) -> dict:
    wk = current_week()
    partner = partner_of(user)
    out = {"week": None, "matches": [], "waiting_partner": [], "partner_waiting_count": 0,
           "earlier": []}
    with db._lock:
        c = db.conn()
        cb_rows = c.execute(
            """SELECT c.*, r.title, r.image, r.total_time, r.source, r.url, r.diet, r.lang
               FROM cookbook c JOIN recipes r ON r.id=c.recipe_id ORDER BY c.added_at DESC"""
        ).fetchall()
        votes = c.execute("SELECT recipe_id, user, vote FROM votes WHERE week_id=?",
                          (wk["id"] if wk else "",)).fetchall()
        deck_rows = c.execute(
            """SELECT r.id, r.title, r.image, r.total_time, r.source, r.diet FROM deck_items d
               JOIN recipes r ON r.id=d.recipe_id WHERE d.week_id=? ORDER BY d.position""",
            (wk["id"] if wk else "",)).fetchall()
    vmap: dict[int, dict] = {}
    for v in votes:
        vmap.setdefault(v["recipe_id"], {})[v["user"]] = v["vote"]
    base = mealie.base_url()
    cb_ids = set()
    ex_all = llm.extras_for([r["recipe_id"] for r in cb_rows] + [r["id"] for r in deck_rows])
    for r in cb_rows:
        d = dict(r)
        if ex_all.get(d["recipe_id"], {}).get("title_de"):
            d["title"] = ex_all[d["recipe_id"]]["title_de"]
        cb_ids.add(d["recipe_id"])
        d["mealie_link"] = mealie.recipe_link(d["mealie_slug"]) if base and d["mealie_slug"] else None
        d["votes"] = vmap.get(d["recipe_id"], {})
        if wk and d["week_id"] == wk["id"]:
            out["matches"].append(d)
        else:
            out["earlier"].append(d)
    if wk:
        monday = dt.date.fromisoformat(wk["monday"])
        title, rng = week_label(monday)
        out["week"] = {"id": wk["id"], "title": title, "range": rng}
        for r in deck_rows:
            v = vmap.get(r["id"], {})
            if r["id"] in cb_ids:
                continue
            if v.get(user) in ("yes", "heart") and partner not in v:
                item = dict(r)
                if ex_all.get(r["id"], {}).get("title_de"):
                    item["title"] = ex_all[r["id"]]["title_de"]
                out["waiting_partner"].append(item)
            if partner in v and user not in v:
                out["partner_waiting_count"] += 1
    return out


# ---------- Zeitplan ----------

OFFER_HOUR = int(os.environ.get("OFFER_HOUR", "5"))


def _scheduler():
    last_offer_day = None
    while True:
        try:
            now = dt.datetime.now()
            if now.hour >= OFFER_HOUR and last_offer_day != now.date():
                last_offer_day = now.date()
                upd = offers.status().get("updated_at")
                if not upd or time.time() - upd > 20 * 3600:
                    offers.refresh()
            if now.weekday() == DECK_WEEKDAY and now.hour >= DECK_HOUR:
                res = create_deck()
                if res.get("created"):
                    log.info("Automatische Runde erstellt: %s", res)
        except Exception:  # noqa: BLE001
            log.exception("Fehler im Zeitplan")
        time.sleep(600)


def start_scheduler():
    threading.Thread(target=_scheduler, daemon=True).start()
