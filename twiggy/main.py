from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import api, auth, chat, groups, voice
from .server import mcp


@asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(api.router)
app.include_router(chat.router)
app.include_router(groups.router)
app.include_router(voice.router)
web = Path(__file__).resolve().parents[1] / "web" / "dist"

if web.is_dir():
    app.mount("/assets", StaticFiles(directory=web / "assets"), name="assets")
    if (web / "food").is_dir():
        app.mount("/food", StaticFiles(directory=web / "food"), name="food")

    @app.get("/genie.png", include_in_schema=False)
    def mascot():
        return FileResponse(web / "genie.png")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(web / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/health")
def health():
    return {"status": "ok"}


app.mount("/", mcp.streamable_http_app())
