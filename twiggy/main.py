from contextlib import asynccontextmanager

from fastapi import FastAPI

from . import api, auth
from .server import mcp


@asynccontextmanager
async def lifespan(app):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(api.router)


@app.get("/health")
def health():
    return {"status": "ok"}


app.mount("/", mcp.streamable_http_app())
