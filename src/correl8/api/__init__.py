"""The HTTP service. `web/contract/` is what it answers to."""
from __future__ import annotations

import importlib
import threading
from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException

from correl8 import __version__
from correl8.api import core

#: Each has a `router`. Routes name their path as the contract does, without the prefix.
ROUTERS = ("session", "admin", "profiles", "workspace", "first_steps", "evidence", "claims", "events", "groups", "money", "analysis", "reports", "search", "partners")
PREFIX = "/api/v1"


def create_app() -> FastAPI:
    from correl8.config import settings
    s = settings()

    @asynccontextmanager
    async def lifespan(_):
        from correl8 import store
        store.sweep()
        stop, worker = threading.Event(), None
        if s.inline_worker:
            from correl8 import jobs
            worker = threading.Thread(target=jobs.work, args=(stop,), name="worker", daemon=True)
            worker.start()
        yield
        stop.set()
        if worker:
            worker.join(10)

    app = FastAPI(title="Correl8", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    core.install_errors(app)
    for name in ROUTERS:
        app.include_router(importlib.import_module(f"correl8.api.{name}").router, prefix=PREFIX)
    from correl8 import partners
    from correl8.api import partner_gate
    app.include_router(partner_gate.router, prefix=partners.PREFIX)          # for machines: no session, and off unless the firm shares
    _serve_ui(app)
    app.add_middleware(core.Guard, max_upload=s.max_upload_bytes, secure=s.base_url.startswith("https://"))
    return app


def _serve_ui(app: FastAPI) -> None:
    """The built portal, when there is one. Any path that is not a file is a page of the single-page app."""
    root = Path(str(files("correl8"))) / "static"

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str):
        if path.startswith("api/") or not (root / "index.html").is_file():
            raise HTTPException(404)
        wanted = (root / path).resolve()
        if path and wanted.is_relative_to(root.resolve()) and wanted.is_file():
            forever = path.startswith("assets/")      # Vite names these after their content
            return FileResponse(wanted, headers={"cache-control": "public, max-age=31536000, immutable" if forever else "no-cache"})
        return FileResponse(root / "index.html", headers={"cache-control": "no-cache"})
