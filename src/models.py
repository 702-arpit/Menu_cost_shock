
from typing import List, Optional
from pydantic import BaseModel, Field

class PriceShock(BaseModel):
    ingredient: str
    pct: Optional[float] = None  # percentage like 22 for 22%
    absolute_delta: Optional[float] = None  # additive $ or multiplicative factor (documented below)

class Delay(BaseModel):
    ingredient: str
    extra_days: int

class Assumptions(BaseModel):
    lead_time_threshold_days: int = 5

class Scenario(BaseModel):
    price_shocks: List[PriceShock] = Field(default_factory=list)
    delays: List[Delay] = Field(default_factory=list)
    assumptions: Assumptions = Field(default_factory=Assumptions)

class AnalyzeRequest(BaseModel):
    scenario: str

class AnalyzeResponse(BaseModel):
    scenario_json: Scenario
    tables: dict
    trace: List[str]
    notes: List[str]
