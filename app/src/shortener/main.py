"""HTTP API for the shortener service."""

import logging
import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, HttpUrl

from shortener import __version__
from shortener.store import LinkStore

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("shortener")

app = FastAPI(title="shortener", version=__version__)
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


@app.post("/links", response_model=LinkOut, status_code=201)
def create_link(body: LinkIn) -> LinkOut:
    code = store.create(str(body.url))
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