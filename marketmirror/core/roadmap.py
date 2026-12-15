from fastapi import HTTPException

CURRENT_WEEK = 1

WEEKS = {
    1: "clickable prototype",
    2: "comparison with historical market data",
    3: "forecasts, reports and status",
    4: "administration and security",
}


class Roadmap:
    @staticmethod
    def label(week):
        return WEEKS.get(week, "a later build")

    @classmethod
    def not_ready(cls, feature, week):
        return HTTPException(
            status_code=501,
            detail=f"{feature} arrives in Week {week}: {cls.label(week)}.",
        )
