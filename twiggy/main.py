from fastapi import FastAPI

from .auth import router

app = FastAPI(title="Twiggy Genie")
app.include_router(router)
