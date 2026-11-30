from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.enums import CardStation


class CardClaimInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    station: CardStation


class CardLine(BaseModel):
    group_id: str
    bead_id: str | None
    swatch_distance: float | None
    state: str


class CardCoverage(BaseModel):
    tolerance_line: float
    group_total: int
    issued_total: int
    short_total: int
    mean_swatch_distance: float | None
    p90_swatch_distance: float | None
    max_swatch_distance: float | None
    within_tolerance: bool


class CardClaimView(BaseModel):
    claim_id: UUID
    run_id: UUID
    station: CardStation
    confirmation_seq: int
    status: str
    created_at: datetime
    updated_at: datetime
    coverage: CardCoverage
    lines: list[CardLine]


class CardKitsView(BaseModel):
    run_id: UUID
    dataset_sha256: str
    tolerance_line: float
    stations: list[CardClaimView]
    damage_reports: list[dict[str, Any]]


class CardDamageInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    bead_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    note: str = Field(min_length=4, max_length=600)
