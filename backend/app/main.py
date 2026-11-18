from fastapi import FastAPI

from app.api.reports import router as reports_router
from app.line.webhook import router as line_router

app = FastAPI(title="SlipGuard API")

app.include_router(line_router)
app.include_router(reports_router)


@app.get("/healthz")
def healthz():
    return {"status": "ok"}
