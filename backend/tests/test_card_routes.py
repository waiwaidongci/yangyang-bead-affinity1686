"""HTTP wiring tests for the color-card routes, with auth and services stubbed."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.enums import CardStation, Role
from src.principal import current_user, require
from src.routes import cards as cards_route


ANALYST = {"id": uuid4(), "username": "analyst", "role": "analyst"}


@pytest.fixture()
def client(monkeypatch):
    # Bypass JWT and role checks; every request runs as the analyst.
    app.dependency_overrides[current_user] = lambda: ANALYST
    app.dependency_overrides[require(Role.ANALYST)] = lambda: ANALYST

    captured = {}

    def fake_claim(run_id, station, actor_id, key):
        captured["claim"] = (run_id, station, actor_id, key)
        return _kit_payload(run_id)

    def fake_read(run_id):
        captured["read"] = run_id
        return _kit_payload(run_id)

    def fake_damage(run_id, bead_id, actor_id, note):
        captured["damage"] = (run_id, bead_id, note)
        return _kit_payload(run_id)

    monkeypatch.setattr(cards_route.cards, "claim", fake_claim)
    monkeypatch.setattr(cards_route.cards, "read_kits", fake_read)
    monkeypatch.setattr(cards_route.cards, "report_damage", fake_damage)
    monkeypatch.setattr(cards_route, "write_allowed", lambda *a, **k: True)
    yield TestClient(app), captured
    app.dependency_overrides.clear()


def _kit_payload(run_id):
    return {
        "run_id": str(run_id), "dataset_sha256": "a" * 64, "tolerance_line": 0.425833,
        "stations": [{
            "claim_id": str(uuid4()), "run_id": str(run_id),
            "station": CardStation.PHOTOGRAPHY, "confirmation_seq": 1, "status": "fulfilled",
            "created_at": "2026-11-30T08:00:00Z", "updated_at": "2026-11-30T08:00:00Z",
            "coverage": {
                "tolerance_line": 0.425833, "group_total": 5, "issued_total": 5, "short_total": 0,
                "mean_swatch_distance": 0.2, "p90_swatch_distance": 0.3,
                "max_swatch_distance": 0.35, "within_tolerance": True,
            },
            "lines": [
                {"group_id": "g1", "bead_id": "bead-affin-001",
                 "swatch_distance": 0.1, "state": "issued"},
                {"group_id": "g2", "bead_id": None, "swatch_distance": None, "state": "short"},
            ],
        }],
        "damage_reports": [],
    }


def test_claim_endpoint_serializes_kits(client):
    http, captured = client
    run_id = uuid4()
    response = http.post(
        f"/api/runs/{run_id}/card-claims",
        json={"station": "photography"}, headers={"Idempotency-Key": "k-1"},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["tolerance_line"] == 0.425833
    assert body["stations"][0]["coverage"]["within_tolerance"] is True
    assert captured["claim"][1] == CardStation.PHOTOGRAPHY


def test_claim_rejects_unknown_station(client):
    http, _ = client
    response = http.post(
        f"/api/runs/{uuid4()}/card-claims", json={"station": "studio"},
    )
    assert response.status_code == 422


def test_readback_and_damage_endpoints(client):
    http, captured = client
    run_id = uuid4()
    read = http.get(f"/api/runs/{run_id}/card-kits")
    assert read.status_code == 200
    assert captured["read"] == run_id

    damage = http.post(
        f"/api/runs/{run_id}/card-damage",
        json={"bead_id": "bead-affin-007", "note": "surface crack"},
    )
    assert damage.status_code == 200
    assert captured["damage"][1] == "bead-affin-007"


def test_damage_rejects_short_note(client):
    http, _ = client
    response = http.post(
        f"/api/runs/{uuid4()}/card-damage",
        json={"bead_id": "bead-affin-007", "note": "x"},
    )
    assert response.status_code == 422
