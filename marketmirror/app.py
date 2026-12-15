import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from marketmirror import __version__
from marketmirror.core.settings import Settings
from marketmirror.database.database import Database
from marketmirror.web.admin_routes import AdminRoutes
from marketmirror.web.public_routes import PublicRoutes

log = logging.getLogger("marketmirror")


class MarketMirrorApp:
    def __init__(self, settings=None, database=None):
        self._settings = settings or Settings.load()
        self._database = database

    def build(self):
        app = FastAPI(title="Market Mirror", version=__version__, lifespan=self._lifespan)
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(self._settings.frontend_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
        )
        app.include_router(PublicRoutes().router)
        app.include_router(AdminRoutes().router)
        return app

    @asynccontextmanager
    async def _lifespan(self, app):
        database = self._database or Database.connect(self._settings.database.url())
        tables = database.initialize()
        log.info("Market Mirror %s started in %s with %d tables.", __version__, self._settings.deployment, len(tables))
        app.state.database = database
        app.state.settings = self._settings
        yield
        if self._database is None:
            database.close()


def create_app(settings=None, database=None):
    return MarketMirrorApp(settings, database).build()
