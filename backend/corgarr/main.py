import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .api.routes import router
from .config import env, get_settings
from .db import SessionLocal, init_engine

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("apscheduler").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("corgarr")


@asynccontextmanager
async def lifespan(app: FastAPI):
    env.config_dir.mkdir(parents=True, exist_ok=True)
    init_engine(env.db_url())
    scheduler = None
    if env.scheduler:
        from .jobs import scheduler as jobs
        from .jobs import tasks
        from .sources import suwayomi

        scheduler = jobs.start()
        threading.Thread(target=tasks.rematch_packs, daemon=True).start()
        try:  # chapters must come out of Suwayomi as CBZ
            with SessionLocal() as db:
                sw = suwayomi.from_settings(get_settings(db))
                sw.ensure_cbz()
                sw.apply_flaresolverr(get_settings(db))
        except Exception as exc:
            logger.warning("Suwayomi is not reachable yet: %s", exc)
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(title="CorgArr", lifespan=lifespan)
app.include_router(router)

if (env.static_dir / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=env.static_dir / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    """Serve the built frontend; unknown paths fall back to index.html for client-side routing."""
    if path.startswith("api/"):
        raise HTTPException(404, "Not found")
    index = env.static_dir / "index.html"
    if not index.is_file():
        raise HTTPException(404, "Frontend is not built")
    target = (env.static_dir / path).resolve()
    if path and target.is_file() and env.static_dir.resolve() in target.parents:
        return FileResponse(target)
    return FileResponse(index)
