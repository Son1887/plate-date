import logging
import os

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, deck, harvester, llm, mealie, offers
from .sites import SITES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Plate Date")
STATIC = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=STATIC), name="static")
COOKIE = "pd_token"


@app.on_event("startup")
def startup():
    db.conn()
    offers.init_tables()
    llm.init_tables()
    deck.start_scheduler()
    if os.environ.get("AUTO_HARVEST_ON_START", "false").lower() == "true":
        harvester.run()


def current_user(request: Request) -> str:
    user = deck.user_for(request.cookies.get(COOKIE))
    if not user:
        raise HTTPException(401, "Nicht angemeldet")
    return user


# ---------- Seiten ----------

NO_CACHE = {"Cache-Control": "no-cache, must-revalidate"}


@app.get("/")
def app_page():
    # immer frisch laden, damit nach einem Update sofort die neue Version erscheint
    return FileResponse(os.path.join(STATIC, "app.html"), headers=NO_CACHE)


@app.get("/pool")
def pool_page(request: Request):
    if not deck.user_for(request.cookies.get(COOKIE)):
        return RedirectResponse("/")
    return FileResponse(os.path.join(STATIC, "pool.html"), headers=NO_CACHE)


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(os.path.join(STATIC, "manifest.webmanifest"),
                        media_type="application/manifest+json")


# ---------- Anmeldung ----------

@app.get("/api/users")
def list_users():
    return [{"name": n, "pin": bool(p)} for n, p in deck.users().items()]


class LoginBody(BaseModel):
    name: str
    pin: str = ""


@app.post("/api/login")
def do_login(body: LoginBody, response: Response):
    token = deck.login(body.name, body.pin)
    if not token:
        raise HTTPException(403, "Falsche PIN")
    response.set_cookie(COOKIE, token, max_age=60 * 60 * 24 * 400, httponly=True, samesite="lax")
    return {"user": body.name}


@app.post("/api/logout")
def do_logout(request: Request, response: Response):
    tok = request.cookies.get(COOKIE)
    if tok:
        deck.logout(tok)
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(user: str = Depends(current_user)):
    return {"user": user, "partner": deck.partner_of(user)}


# ---------- Swipen ----------

@app.get("/api/deck")
def get_deck(user: str = Depends(current_user)):
    return deck.deck_for(user)


class VoteBody(BaseModel):
    recipe_id: int
    vote: str


@app.post("/api/vote")
def post_vote(body: VoteBody, user: str = Depends(current_user)):
    try:
        return deck.vote(user, body.recipe_id, body.vote)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/matches")
def get_matches(user: str = Depends(current_user)):
    return deck.matches_for(user)


class NewDeckBody(BaseModel):
    replace: bool = False


@app.post("/api/deck/new")
def new_deck(body: NewDeckBody | None = None, user: str = Depends(current_user)):
    return deck.create_deck(replace=bool(body and body.replace))


@app.get("/api/settings")
def get_settings(user: str = Depends(current_user)):
    with db._lock:
        n_pool = db.conn().execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
        n_cb = db.conn().execute("SELECT COUNT(*) FROM cookbook").fetchone()[0]
    return {
        "pool": n_pool, "cookbook": n_cb,
        "veg_count": deck.VEG_COUNT, "meat_count": deck.MEAT_COUNT,
        "deck_weekday": deck.DECK_WEEKDAY, "deck_hour": deck.DECK_HOUR,
        "quick_max": deck.QUICK_MAX_MIN, "long_per_week": deck.LONG_PER_WEEK,
        "mealie": {"configured": mealie.configured(), "url": mealie.base_url(), "tag": mealie.tag_name()},
        "llm": {"configured": llm.configured(), "model": llm.MODEL},
        "offers": offers.status(),
    }


@app.get("/api/llm/check")
def llm_check(user: str = Depends(current_user)):
    return llm.check()


@app.post("/api/llm/enrich-deck")
def llm_enrich_deck(user: str = Depends(current_user)):
    if not llm.configured():
        raise HTTPException(400, "ANTHROPIC_API_KEY ist nicht gesetzt")
    wk = deck.current_week()
    if not wk:
        return {"started": 0}
    with db._lock:
        ids = [r[0] for r in db.conn().execute("SELECT recipe_id FROM deck_items WHERE week_id=?", (wk["id"],))]
    llm.enrich_many_async([r for i in ids if (r := db.get_recipe(i))], force=True)
    return {"started": len(ids)}


@app.get("/api/llm/status")
def llm_status(user: str = Depends(current_user)):
    return {"configured": llm.configured(), "model": llm.MODEL, **llm.BG}


@app.get("/api/offers/status")
def offers_status(user: str = Depends(current_user)):
    return offers.status()


@app.post("/api/offers/refresh")
def offers_refresh(user: str = Depends(current_user)):
    if offers.STATUS["running"]:
        raise HTTPException(409, "Läuft bereits")
    offers.refresh_async()
    return {"started": True}


@app.get("/api/offers")
def offers_list(user: str = Depends(current_user)):
    return offers.list_offers()


@app.get("/api/mealie/check")
def mealie_check(user: str = Depends(current_user)):
    return mealie.check()


@app.post("/api/mealie/retry")
def mealie_retry(user: str = Depends(current_user)):
    return {"started": mealie.retry_open()}


# ---------- Rezept-Pool ----------

@app.get("/api/sites")
def sites(user: str = Depends(current_user)):
    return [{"key": s["key"], "name": s["name"], "lang": s["lang"]} for s in SITES]


@app.get("/api/stats")
def stats(user: str = Depends(current_user)):
    return {"sources": db.stats(), "settings": harvester.STATUS.as_dict()["settings"]}


@app.get("/api/status")
def status(user: str = Depends(current_user)):
    return harvester.STATUS.as_dict()


class HarvestRequest(BaseModel):
    sites: list[str] | None = None


@app.post("/api/harvest")
def harvest(req: HarvestRequest | None = None, user: str = Depends(current_user)):
    started = harvester.run(req.sites if req else None)
    if not started:
        raise HTTPException(409, "Läuft bereits")
    return {"started": True}


@app.post("/api/harvest/stop")
def harvest_stop(user: str = Depends(current_user)):
    harvester.stop()
    return {"stopping": True}


@app.get("/api/skip-reasons")
def skip_reasons(user: str = Depends(current_user)):
    return db.skip_reasons()


@app.post("/api/attempts/reset")
def reset_attempts(user: str = Depends(current_user)):
    if harvester.STATUS.as_dict()["running"]:
        raise HTTPException(409, "Erst stoppen")
    return {"reset": db.reset_failed()}


@app.get("/api/test-url")
def test_url(url: str, user: str = Depends(current_user)):
    return harvester.test_url(url)


@app.get("/api/recipes")
def recipes(source: str = "", diet: str = "", q: str = "", limit: int = 60, offset: int = 0,
            user: str = Depends(current_user)):
    total, items = db.list_recipes(source, diet, q, min(limit, 200), offset)
    return {"total": total, "items": items}


@app.get("/api/recipes/{rid}")
def recipe(rid: int, user: str = Depends(current_user)):
    r = db.get_recipe(rid)
    if not r:
        raise HTTPException(404)
    return r


class DietUpdate(BaseModel):
    diet: str


@app.post("/api/recipes/{rid}/diet")
def update_diet(rid: int, body: DietUpdate, user: str = Depends(current_user)):
    if body.diet not in ("vegetarisch", "fleisch", "fisch"):
        raise HTTPException(400)
    db.set_diet(rid, body.diet)
    return {"ok": True}


@app.delete("/api/recipes/{rid}")
def remove(rid: int, user: str = Depends(current_user)):
    db.delete_recipe(rid)
    return {"ok": True}
