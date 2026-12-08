import logging
import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, harvester
from .sites import SITES

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title="Plate Date")
STATIC = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.on_event("startup")
def startup():
    db.conn()
    if os.environ.get("AUTO_HARVEST_ON_START", "false").lower() == "true":
        harvester.run()


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/api/sites")
def sites():
    return [{"key": s["key"], "name": s["name"], "lang": s["lang"]} for s in SITES]


@app.get("/api/stats")
def stats():
    return {"sources": db.stats(), "settings": harvester.STATUS.as_dict()["settings"]}


@app.get("/api/status")
def status():
    return harvester.STATUS.as_dict()


class HarvestRequest(BaseModel):
    sites: list[str] | None = None


@app.post("/api/harvest")
def harvest(req: HarvestRequest | None = None):
    started = harvester.run(req.sites if req else None)
    if not started:
        raise HTTPException(409, "Läuft bereits")
    return {"started": True}


@app.post("/api/harvest/stop")
def harvest_stop():
    harvester.stop()
    return {"stopping": True}


@app.get("/api/recipes")
def recipes(source: str = "", diet: str = "", q: str = "", limit: int = 60, offset: int = 0):
    total, items = db.list_recipes(source, diet, q, min(limit, 200), offset)
    return {"total": total, "items": items}


@app.get("/api/recipes/{rid}")
def recipe(rid: int):
    r = db.get_recipe(rid)
    if not r:
        raise HTTPException(404)
    return r


class DietUpdate(BaseModel):
    diet: str


@app.post("/api/recipes/{rid}/diet")
def update_diet(rid: int, body: DietUpdate):
    if body.diet not in ("vegetarisch", "fleisch", "fisch"):
        raise HTTPException(400)
    db.set_diet(rid, body.diet)
    return {"ok": True}


@app.delete("/api/recipes/{rid}")
def remove(rid: int):
    db.delete_recipe(rid)
    return {"ok": True}
