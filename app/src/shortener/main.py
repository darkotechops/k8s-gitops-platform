"""HTTP API for the shortener service."""

import logging
import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse, RedirectResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, HttpUrl

from shortener import __version__
from shortener.metrics import LINKS_STORED, MetricsMiddleware
from shortener.store import LinkStore

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("shortener")

app = FastAPI(title="shortener", version=__version__)
app.add_middleware(MetricsMiddleware)
store = LinkStore()


class LinkIn(BaseModel):
    url: HttpUrl


class LinkOut(BaseModel):
    code: str
    url: str


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict:
    """Liveness: the process is up. Kubernetes restarts the pod if this fails."""
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)
def readyz() -> dict:
    """Readiness: the pod can take traffic. Kubernetes stops routing to it if this fails."""
    return {"status": "ready", "version": __version__}


@app.get("/metrics", include_in_schema=False)
def metrics() -> PlainTextResponse:
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.post("/links", response_model=LinkOut, status_code=200)
def create_link(body: LinkIn) -> LinkOut:
    code = store.create(str(body.url))
    LINKS_STORED.set(store.count())
    log.info("created link code=%s", code)
    return LinkOut(code=code, url=str(body.url))


@app.get("/links/{code}", response_model=LinkOut)
def get_link(code: str) -> LinkOut:
    url = store.get(code)
    if url is None:
        raise HTTPException(status_code=404, detail="link not found")
    return LinkOut(code=code, url=url)


@app.get("/{code}", include_in_schema=False)
def follow(code: str) -> RedirectResponse:
    url = store.get(code)
    if url is None:
        raise HTTPException(status_code=404, detail="link not found")
    return RedirectResponse(url, status_code=307)
