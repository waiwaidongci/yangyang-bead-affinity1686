from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas.cards import CardClaimInput, CardDamageInput, CardKitsView
from src.services import cards


router = APIRouter(prefix="/runs/{run_id}", tags=["Color-card kits"])


@router.post("/card-claims", response_model=CardKitsView, status_code=201)
def claim_kit(
    run_id: UUID,
    data: CardClaimInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    """Issue (or replay) one post's color card against an approved run."""
    if not write_allowed(f"card-claim:{user['id']}", 30):
        raise Problem(429, "card_limited", "Card claim quota reached.")
    return cards.claim(run_id, data.station, user["id"], key)


@router.get("/card-kits", response_model=CardKitsView)
def read_kits(run_id: UUID, _user=Depends(current_user)):
    """Read back both kits with per-line and card-level coverage error."""
    return cards.read_kits(run_id)


@router.post("/card-damage", response_model=CardKitsView)
def report_damage(
    run_id: UUID,
    data: CardDamageInput,
    user=Depends(require(Role.ANALYST)),
):
    """Book a damaged bead and re-plan the still-uncovered portion."""
    if not write_allowed(f"card-damage:{user['id']}", 30):
        raise Problem(429, "card_limited", "Card damage quota reached.")
    return cards.report_damage(run_id, data.bead_id, user["id"], data.note)
