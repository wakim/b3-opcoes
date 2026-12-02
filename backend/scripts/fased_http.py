"""Prova HTTP da Fase D: `POST /api/structure` com `liquid_only` (stack FastAPI real).

Um único `TestClient`: o session manager do MCP só pode rodar uma vez por processo
(armadilha do mount Streamable HTTP).
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from b3o.api.app import app

DAY = "2026-12-01"


def show(label: str, response, payload: dict[str, object]) -> None:
    print(f"{label:<28}: {response.status_code} {json.dumps(payload, ensure_ascii=False)[:220]}")


liquid = {
    "date": DAY,
    "legs": [{"kind": "option", "ticker": "PETRL44", "side": "long", "quantity": 100}],
    "liquid_only": True,
}
illiquid = {
    "date": DAY,
    "legs": [{"kind": "option", "ticker": "PETRL42", "side": "long", "quantity": 100}],
    "liquid_only": True,
}
default_body = {
    "date": DAY,
    "legs": [{"kind": "option", "ticker": "PETRL42", "side": "long", "quantity": 100}],
}

with TestClient(app) as client:
    response = client.post("/api/structure", json=liquid)
    payload = response.json()
    show("líquida + liquid_only", response, payload["data"]["executability"])
    assert response.status_code == 200
    assert payload["data"]["executability"]["flags"] == []
    print(
        "   n_liquid_series", payload["data"]["executability"]["n_liquid_series"],
        "· executable", payload["data"]["executability"]["executable"],
    )

    response = client.post("/api/structure", json=illiquid)
    payload = response.json()
    show("ilíquida + liquid_only", response, payload)
    assert response.status_code == 409 and payload["error"]["code"] == "no_executable_legs"

    response = client.post("/api/structure", json=default_body)
    payload = response.json()
    show("ilíquida sem liquid_only", response, payload["data"])
    assert response.status_code == 200 and "illiquid_leg" in payload["data"]["flags"]
    print(
        "   executability.flags", payload["data"]["executability"]["flags"],
        "· perna", payload["data"]["executability"]["legs"][0]["reason"],
    )

    response = client.post("/api/structure", json={**liquid, "liquid_only": "sim"})
    payload = response.json()
    show("liquid_only texto", response, payload)
    assert response.status_code == 400 and payload["error"]["code"] == "bad_request"

    response = client.post("/api/structure", json={**default_body, "campo_novo": 1})
    payload = response.json()
    show("campo desconhecido", response, payload)
    assert response.status_code == 400

print("\nRESULT=OK — HTTP (POST /api/structure) com liquid_only")
