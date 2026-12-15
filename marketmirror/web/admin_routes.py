from fastapi import APIRouter

from marketmirror.core.roadmap import Roadmap

SECTIONS = ("data", "models", "tests", "recovery", "alerts", "settings")


class AdminRoutes:
    def __init__(self):
        self.router = APIRouter(prefix="/admin", tags=["admin"])
        self.router.add_api_route("", self.dashboard, methods=["GET"])
        self.router.add_api_route("/login", self.login, methods=["GET", "POST"])
        self.router.add_api_route("/{section}", self.section, methods=["GET"])

    async def dashboard(self):
        raise Roadmap.not_ready("The administrator site", 4)

    async def login(self):
        raise Roadmap.not_ready("Administrator sign-in", 4)

    async def section(self, section: str):
        if section not in SECTIONS:
            raise Roadmap.not_ready("This administrator page", 4)
        raise Roadmap.not_ready(f"Administrator {section} page", 4)
