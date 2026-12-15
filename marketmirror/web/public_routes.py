from fastapi import APIRouter, Request

from marketmirror import __version__
from marketmirror.core.roadmap import CURRENT_WEEK, Roadmap
from marketmirror.web.requests import FeedbackRequest, ProblemRequest, ScenarioRequest


class PublicRoutes:
    def __init__(self):
        self.router = APIRouter(prefix="/api", tags=["public"])
        self.router.add_api_route("/health", self.health, methods=["GET"])
        self.router.add_api_route("/public/overview", self.overview, methods=["GET"])
        self.router.add_api_route("/data", self.data, methods=["GET"])
        self.router.add_api_route("/defaults", self.defaults, methods=["POST"])
        self.router.add_api_route("/cash-check", self.cash_check, methods=["POST"])
        self.router.add_api_route("/compare", self.compare, methods=["POST"])
        self.router.add_api_route("/report.pdf", self.report, methods=["POST"])
        self.router.add_api_route("/problem", self.problem, methods=["POST"], status_code=201)
        self.router.add_api_route("/feedback", self.feedback, methods=["POST"], status_code=201)

    async def health(self, request: Request):
        database = request.app.state.database
        connected = database.is_connected()
        return {
            "status": "ok" if connected else "degraded",
            "version": __version__,
            "week": CURRENT_WEEK,
            "environment": request.app.state.settings.deployment,
            "database": "connected" if connected else "unavailable",
            "tables": database.tables() if connected else [],
        }

    async def overview(self):
        raise Roadmap.not_ready("The status overview", 3)

    async def data(self):
        raise Roadmap.not_ready("Market data", 2)

    async def defaults(self, scenario: ScenarioRequest):
        raise Roadmap.not_ready("Filled-in values", 2)

    async def cash_check(self, scenario: ScenarioRequest):
        raise Roadmap.not_ready("The cash check", 2)

    async def compare(self, scenario: ScenarioRequest):
        raise Roadmap.not_ready("The comparison", 2)

    async def report(self, scenario: ScenarioRequest):
        raise Roadmap.not_ready("The PDF report", 3)

    async def problem(self, problem: ProblemRequest):
        raise Roadmap.not_ready("Problem reports", 3)

    async def feedback(self, feedback: FeedbackRequest):
        raise Roadmap.not_ready("Survey answers", 3)
