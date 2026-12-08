import json
import os
import sqlite3
import threading
import time

DB_PATH = os.environ.get("DB_PATH", "/data/platedate.db")
_lock = threading.Lock()


def connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


_conn = None


def conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = connect()
        init(_conn)
    return _conn


def init(c: sqlite3.Connection) -> None:
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS recipes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            url TEXT UNIQUE NOT NULL,
            source TEXT NOT NULL,
            lang TEXT NOT NULL DEFAULT 'de',
            title TEXT NOT NULL,
            title_key TEXT NOT NULL,
            image TEXT,
            total_time INTEGER,
            yields TEXT,
            ingredients TEXT NOT NULL,
            instructions TEXT NOT NULL,
            diet TEXT NOT NULL,
            diet_hits TEXT,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_recipes_source ON recipes(source);
        CREATE INDEX IF NOT EXISTS idx_recipes_title_key ON recipes(title_key);
        CREATE TABLE IF NOT EXISTS attempts (
            url TEXT PRIMARY KEY,
            source TEXT NOT NULL,
            status TEXT NOT NULL,
            reason TEXT,
            ts REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS weeks (
            id TEXT PRIMARY KEY,
            monday TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS deck_items (
            week_id TEXT NOT NULL,
            recipe_id INTEGER NOT NULL,
            position INTEGER NOT NULL,
            PRIMARY KEY (week_id, recipe_id)
        );
        CREATE TABLE IF NOT EXISTS votes (
            week_id TEXT NOT NULL,
            recipe_id INTEGER NOT NULL,
            user TEXT NOT NULL,
            vote TEXT NOT NULL,
            ts REAL NOT NULL,
            PRIMARY KEY (week_id, recipe_id, user)
        );
        CREATE TABLE IF NOT EXISTS cookbook (
            recipe_id INTEGER PRIMARY KEY,
            week_id TEXT,
            reason TEXT NOT NULL,
            by_user TEXT,
            added_at REAL NOT NULL,
            mealie_status TEXT NOT NULL DEFAULT 'offen',
            mealie_slug TEXT,
            mealie_error TEXT
        );
        """
    )
    cols = {r[1] for r in c.execute("PRAGMA table_info(recipes)").fetchall()}
    for col in ("category", "keywords"):
        if col not in cols:
            c.execute(f"ALTER TABLE recipes ADD COLUMN {col} TEXT")
    c.commit()


def attempted(url: str) -> bool:
    with _lock:
        row = conn().execute("SELECT 1 FROM attempts WHERE url=?", (url,)).fetchone()
    return row is not None


def log_attempt(url: str, source: str, status: str, reason: str = "") -> None:
    with _lock:
        conn().execute(
            "INSERT OR REPLACE INTO attempts(url, source, status, reason, ts) VALUES (?,?,?,?,?)",
            (url, source, status, reason[:300], time.time()),
        )
        conn().commit()


def title_exists(title_key: str) -> bool:
    with _lock:
        row = conn().execute("SELECT 1 FROM recipes WHERE title_key=?", (title_key,)).fetchone()
    return row is not None


def add_recipe(r: dict) -> None:
    with _lock:
        conn().execute(
            """INSERT OR IGNORE INTO recipes
            (url, source, lang, title, title_key, image, total_time, yields,
             ingredients, instructions, diet, diet_hits, created_at, category, keywords)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                r["url"], r["source"], r["lang"], r["title"], r["title_key"], r.get("image"),
                r.get("total_time"), r.get("yields"),
                json.dumps(r["ingredients"], ensure_ascii=False),
                json.dumps(r["instructions"], ensure_ascii=False),
                r["diet"], json.dumps(r.get("diet_hits", []), ensure_ascii=False), time.time(),
                r.get("category"), r.get("keywords"),
            ),
        )
        conn().commit()


def counts_for(source: str) -> dict:
    with _lock:
        rows = conn().execute(
            "SELECT diet, COUNT(*) n FROM recipes WHERE source=? GROUP BY diet", (source,)
        ).fetchall()
    out = {"vegetarisch": 0, "fleisch": 0, "fisch": 0}
    for r in rows:
        out[r["diet"]] = r["n"]
    return out


def stats() -> list[dict]:
    with _lock:
        rows = conn().execute(
            """SELECT source,
                SUM(diet='vegetarisch') veg, SUM(diet='fleisch') fleisch, SUM(diet='fisch') fisch,
                COUNT(*) total
               FROM recipes GROUP BY source"""
        ).fetchall()
        tried = conn().execute(
            "SELECT source, COUNT(*) n, SUM(status='ok') ok FROM attempts GROUP BY source"
        ).fetchall()
    tried_map = {r["source"]: dict(r) for r in tried}
    out, seen = [], set()
    for r in rows:
        d = dict(r)
        d["tried"] = tried_map.get(r["source"], {}).get("n", 0)
        out.append(d)
        seen.add(r["source"])
    for src, t in tried_map.items():
        if src not in seen:
            out.append({"source": src, "veg": 0, "fleisch": 0, "fisch": 0, "total": 0, "tried": t["n"]})
    return out


def list_recipes(source: str = "", diet: str = "", q: str = "", limit: int = 60, offset: int = 0):
    sql = "SELECT id, url, source, lang, title, image, total_time, yields, diet, diet_hits, ingredients FROM recipes WHERE 1=1"
    args: list = []
    if source:
        sql += " AND source=?"
        args.append(source)
    if diet:
        sql += " AND diet=?"
        args.append(diet)
    if q:
        sql += " AND (title LIKE ? OR ingredients LIKE ?)"
        args += [f"%{q}%", f"%{q}%"]
    count_sql = "SELECT COUNT(*) FROM (" + sql + ")"
    sql += " ORDER BY id DESC LIMIT ? OFFSET ?"
    with _lock:
        total = conn().execute(count_sql, args).fetchone()[0]
        rows = conn().execute(sql, args + [limit, offset]).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["diet_hits"] = json.loads(d["diet_hits"] or "[]")
        d["ingredients"] = json.loads(d["ingredients"])
        items.append(d)
    return total, items


def get_recipe(rid: int):
    with _lock:
        r = conn().execute("SELECT * FROM recipes WHERE id=?", (rid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    for k in ("ingredients", "instructions", "diet_hits"):
        d[k] = json.loads(d[k] or "[]")
    return d


def set_diet(rid: int, diet: str) -> None:
    with _lock:
        conn().execute("UPDATE recipes SET diet=? WHERE id=?", (diet, rid))
        conn().commit()


def delete_recipe(rid: int) -> None:
    with _lock:
        row = conn().execute("SELECT url, source FROM recipes WHERE id=?", (rid,)).fetchone()
        conn().execute("DELETE FROM recipes WHERE id=?", (rid,))
        if row:
            conn().execute(
                "INSERT OR REPLACE INTO attempts(url, source, status, reason, ts) VALUES (?,?,?,?,?)",
                (row["url"], row["source"], "entfernt", "von Hand entfernt", time.time()),
            )
        conn().commit()


def remove_where(reject) -> int:
    """Entfernt Rezepte, für die reject(row) einen Grund liefert."""
    with _lock:
        rows = conn().execute("SELECT id, title, category, keywords FROM recipes").fetchall()
    ids = [r["id"] for r in rows if reject(dict(r))]
    for rid in ids:
        delete_recipe(rid)
    return len(ids)


def skip_reasons() -> list[dict]:
    with _lock:
        rows = conn().execute(
            """SELECT source, COALESCE(NULLIF(reason, ''), status) reason, COUNT(*) n
               FROM attempts WHERE status != 'ok' GROUP BY source, 2 ORDER BY source, n DESC"""
        ).fetchall()
    return [dict(r) for r in rows]


def reset_failed() -> int:
    with _lock:
        cur = conn().execute("DELETE FROM attempts WHERE status IN ('skip', 'fehler')")
        conn().commit()
    return cur.rowcount
