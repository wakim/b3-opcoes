"""Prova da F18.4 (agenda macro no lake, refresh só por fonte) — sem `b3o` no verificador.

Critério do PLAN: "datas novas no YAML com URL oficial por linha, lidas pelo
script; nenhuma digitada".

O script monta uma agenda de teste **capenga** (uma linha de Copom e uma de IPCA
antiga, `valid_until` no passado), roda `refresh_macro_calendar` uma vez e então,
com um parser **independente**, confere:

- as linhas que já existiam continuam **byte a byte** (Copom preservado, IPCA
  antigo preservado) — nada é apagado ou editado;
- toda data nova de IPCA aparece na resposta do IBGE e toda de FOMC no HTML do
  Fed, baixados de novo aqui, com a URL oficial no campo `source`;
- `valid_until` subiu;
- a segunda rodada do dia é pulada (`refreshed_on`);
- o YAML **real** do lake existe e toda linha tem URL `http`.

    podman compose run --rm test python /app/scripts/f18_4_proof.py \
        --out /data/out/f18-4-2026-12-03
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
from datetime import date
from html import unescape
from pathlib import Path

import httpx
import yaml

from b3o.ingest.macro import default_client, refresh_macro_calendar

IBGE_URL = "https://servicodados.ibge.gov.br/api/v3/calendario/9256"
FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
MONTHS = {
    name: index
    for index, name in enumerate(
        "January February March April May June July August September October "
        "November December".split(),
        start=1,
    )
}
TRIM = """# agenda de teste
valid_until: 2026-12-01
notes:
  - "nota preservada"
events:
  - {date: 2026-12-09, kind: copom, label: "Copom — decisão", source: "https://www.bcb.gov.br/estabilidadefinanceira/copom"}
  - {date: 2026-12-11, kind: ipca, label: "IPCA — divulgação", source: "https://exemplo.invalido"}
"""


def independent_ibge(payload: dict) -> set[date]:
    found: set[date] = set()
    for item in payload.get("items", []):
        if item.get("produto_id") != 9256:
            continue
        match = re.match(r"(\d{2})/(\d{2})/(\d{4})", str(item.get("data_divulgacao", "")))
        if match:
            found.add(date(int(match[3]), int(match[2]), int(match[1])))
    return found


def independent_fed(html: str) -> set[date]:
    found: set[date] = set()
    for panel in re.finditer(r"(\d{4}) FOMC Meetings</a></h4>", html):
        year = int(panel[1])
        end = html.find("panel-footer", panel.end())
        end = len(html) if end == -1 else end
        segment = html[panel.end() : end]
        for month, days in re.findall(
            r'fomc-meeting__month[^>]*><strong>([^<]+)</strong></div>\s*'
            r'<div class="fomc-meeting__date[^>]*>([^<]*)',
            segment,
        ):
            names = [part.strip() for part in unescape(month).split("/")]
            digits = re.findall(r"\d+", days)
            if not digits or any(name not in MONTHS for name in names):
                continue
            found.add(date(year, MONTHS[names[-1]], int(digits[-1])))
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="/data/out/f18-4-2026-12-03")
    parser.add_argument("--data-dir", default="/data")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    root = Path(tempfile.mkdtemp(prefix="f18_4_"))
    (root / "macro_calendar.yaml").write_text(TRIM, encoding="utf-8")
    checks: list[dict[str, object]] = []

    def check(name: str, ok: bool, detail: object = None) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    try:
        with default_client() as client:
            first = refresh_macro_calendar(
                root,
                today=date(2026, 12, 3),
                session=date(2026, 12, 2),
                lake_start=date(2024, 1, 2),
                client=client,
                apply=True,
            )
            second = refresh_macro_calendar(
                root,
                today=date(2026, 12, 3),
                session=date(2026, 12, 2),
                lake_start=date(2024, 1, 2),
                client=client,
                apply=True,
            )
        text = (root / "macro_calendar.yaml").read_text(encoding="utf-8")
        payload = yaml.safe_load(text)
        events = payload.get("events") or []
        copom_lines = [line for line in text.splitlines() if "kind: copom" in line]
        check(
            "existing_copom_line_byte_identical",
            copom_lines == [
                '  - {date: 2026-12-09, kind: copom, label: "Copom — decisão", '
                'source: "https://www.bcb.gov.br/estabilidadefinanceira/copom"}'
            ],
            copom_lines,
        )
        check(
            "existing_ipca_line_preserved",
            any(item.get("source") == "https://exemplo.invalido" for item in events),
            None,
        )
        check(
            "all_events_have_http_source",
            bool(events) and all(str(item.get("source", "")).startswith("http") for item in events),
            {"n": len(events)},
        )
        added_pairs = {(day.isoformat(), kind) for day, kind in first.added}
        new_ipca = [
            item
            for item in events
            if item["kind"] == "ipca" and (str(item["date"]), "ipca") in added_pairs
        ]
        new_fomc = [
            item
            for item in events
            if item["kind"] == "fomc" and (str(item["date"]), "fomc") in added_pairs
        ]
        check(
            "new_ipca_and_fomc_lines_have_official_url",
            new_ipca
            and new_fomc
            and all(item["source"] == IBGE_URL for item in new_ipca)
            and all(item["source"] == FED_URL for item in new_fomc),
            {"ipca": len(new_ipca), "fomc": len(new_fomc)},
        )
        check(
            "valid_until_raised",
            str(payload.get("valid_until")) > "2026-12-01",
            str(payload.get("valid_until")),
        )

        with httpx.Client(timeout=httpx.Timeout(60.0, connect=20.0)) as client:
            ibge = independent_ibge(client.get(IBGE_URL).json())
            fed = independent_fed(client.get(FED_URL).text)
        added_ipca = {day for day, kind in first.added if kind == "ipca"}
        added_fomc = {day for day, kind in first.added if kind == "fomc"}
        check(
            "every_added_ipca_date_is_in_the_independent_source",
            bool(added_ipca) and added_ipca <= ibge,
            {"added": len(added_ipca), "fonte": len(ibge)},
        )
        check(
            "every_added_fomc_date_is_in_the_independent_source",
            bool(added_fomc) and added_fomc <= fed,
            {"added": len(added_fomc), "fonte": len(fed)},
        )
        check(
            "second_call_same_day_is_skipped",
            second.skipped and not second.applied,
            {"skipped": second.skipped, "applied": second.applied},
        )

        real = Path(args.data_dir) / "macro_calendar.yaml"
        real_payload = yaml.safe_load(real.read_text(encoding="utf-8")) if real.is_file() else {}
        real_events = real_payload.get("events") or []
        check(
            "lake_calendar_exists_and_every_line_has_url",
            real.is_file()
            and bool(real_events)
            and all(str(item.get("source", "")).startswith("http") for item in real_events),
            {"path": str(real), "events": len(real_events)},
        )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    ok = all(item["ok"] for item in checks)
    report = {
        "ok": ok,
        "first": {
            "applied": first.applied,
            "added": [{"date": day.isoformat(), "kind": kind} for day, kind in first.added],
            "valid_until": first.valid_until.isoformat() if first.valid_until else None,
            "sources": first.sources,
        },
        "checks": checks,
    }
    (out / "f18-4-proof.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
