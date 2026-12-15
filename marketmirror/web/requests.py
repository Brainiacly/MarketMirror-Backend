from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ScenarioRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    city: Literal["San Diego, CA"]
    year: int = Field(ge=1900, le=2100)
    cash: float = Field(ge=0, le=100_000_000)
    years: int = Field(ge=1, le=50)
    years_in_home: int | None = Field(default=None, ge=1, le=50)
    price_tier: Literal["lower", "middle", "upper"] = "middle"
    loan: Literal["conventional", "fha", "va"] = "conventional"
    term: Literal[15, 30] = 30


class ProblemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: Literal["general", "calculation", "data", "accessibility"] = "general"
    message: str = Field(min_length=1, max_length=2000)


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: Literal["yes", "no", "partly"]
