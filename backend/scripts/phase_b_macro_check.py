"""Confere o YAML da agenda macro como o `health` o lê (Fase B, item 3)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml

path = Path("/app/src/b3o/data/macro_calendar.yaml")
payload = yaml.safe_load(path.read_text(encoding="utf-8"))
valid_until = date.fromisoformat(str(payload["valid_until"]))
today = date.today()
print("arquivo:", path)
print("valid_until:", valid_until, "| hoje:", today, "| dias:", (valid_until - today).days)
print("stale (<60 dias):", (valid_until - today).days < 60)
print("eventos:", len(payload["events"]))
for event in payload["events"]:
    if event["kind"] == "ipca":
        print("  ipca:", event["date"], "|", event["source"])
print("notes:", payload["notes"])
