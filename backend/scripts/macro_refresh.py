"""F17.7 — atualiza a agenda macro (`src/b3o/data/macro_calendar.yaml`) só com datas lidas
de fonte oficial.

Fontes (as mesmas citadas no cabeçalho do YAML):

- IBGE (IPCA): `https://servicodados.ibge.gov.br/api/v3/calendario/9256` (JSON);
- Fed (FOMC): `https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm` (HTML);
- BCB (Copom): a página é um SPA Angular sem as datas no HTML e a API do site não é
  pública/estável — **registrada como não parseável**; nenhuma data de Copom é
  acrescentada por este script.

Fonte que não responde ou não parseia vira entrada em `sources` com `status` e `error`
no JSON de sondagem; **nenhuma data é inventada**. O saldo é: acrescenta datas
ausentes (futuras e as passadas dentro do lake, para o `event_moves` ter histórico),
recalcula `valid_until` (o último dia em que TODOS os tipos presentes estão publicados)
e grava o YAML de forma atômica com backup, preservando o cabeçalho de comentários.

Uso (no serviço `test`, que tem o código-fonte em bind):

    podman compose run --rm test python scripts/macro_refresh.py            # sonda e relata
    podman compose run --rm test python scripts/macro_refresh.py --apply    # e grava o YAML

A sondagem vai para `data/out/f17-macro-fontes-AAAA-MM-DD.json` (AAAA-MM-DD = última sessão
do lake, nunca o relógio). Código de saída 0 mesmo com fonte fora do ar (o ciclo diário não
pode quebrar por isso); 1 só para erro de uso/escrita.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from datetime import date
from html import unescape
from pathlib import Path
from typing import Any

import httpx
import yaml

from b3o.fsutil import replace_file
from b3o.ingest.fetch import BROWSER_UA
from b3o.query.service import QueryService

IBGE_URL = "https://servicodados.ibge.gov.br/api/v3/calendario/9256"
FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
BCB_URL = "https://www.bcb.gov.br/estabilidadefinanceira/copom"

IPCA_SOURCE = (
    "https://www.ibge.gov.br/estatisticas/economicas/precos-e-custos/"
    "9256-indice-nacional-de-precos-ao-consumidor-amplo.html?t=calendario"
)
LABELS = {
    "copom": ("Copom — decisão", "https://www.bcb.gov.br/estabilidadefinanceira/copom"),
    "fomc": ("Fomc — decisão", FED_URL),
    "ipca": ("IPCA — divulgação", IPCA_SOURCE),
}
MONTHS = {
    name: index
    for index, name in enumerate(
        (
            "January February March April May June July August September "
            "October November December"
        ).split(),
        start=1,
    )
}
HISTORY_PER_KIND = 8


def parse_ibge(payload: dict[str, Any]) -> list[date]:
    """Datas de divulgação do IPCA (`data_divulgacao` = `dd/mm/aaaa hh:mm:ss`)."""
    found: set[date] = set()
    for item in payload.get("items", []):
        if item.get("produto_id") != 9256:
            continue
        match = re.match(r"(\d{2})/(\d{2})/(\d{4})", str(item.get("data_divulgacao", "")))
        if match:
            found.add(date(int(match[3]), int(match[2]), int(match[1])))
    return sorted(found)


def parse_fed(html: str) -> list[date]:
    """Dia da decisão (2º dia) de cada reunião dos painéis `AAAA FOMC Meetings`."""
    found: set[date] = set()
    for panel in re.finditer(r"(\d{4}) FOMC Meetings</a></h4>", html):
        year = int(panel[1])
        end = html.find("panel-footer", panel.end())
        end = len(html) if end == -1 else end
        # o próximo painel começa antes do rodapé quando o ano não tem rodapé
        nxt = re.search(r"\d{4} FOMC Meetings</a></h4>", html[panel.end() : end])
        if nxt:
            end = panel.end() + nxt.start()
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
            # `Oct/Nov  30-1`: a decisão cai no mês do último nome
            found.add(date(year, MONTHS[names[-1]], int(digits[-1])))
    return sorted(found)


def split_header(text: str) -> tuple[str, str]:
    """`(cabeçalho de comentários, corpo)`: o corpo começa na linha `valid_until:`."""
    match = re.search(r"^valid_until:", text, flags=re.MULTILINE)
    if not match:
        raise ValueError("YAML sem a chave valid_until")
    return text[: match.start()], text[match.start() :]


def event_line(day: date, kind: str) -> str:
    label, source = LABELS[kind]
    return f'  - {{date: {day.isoformat()}, kind: {kind}, label: "{label}", source: "{source}"}}'


def merge(
    current: list[dict[str, Any]],
    found: dict[str, list[date]],
    session: date,
    lake_start: date,
) -> tuple[list[tuple[date, str]], list[tuple[date, str]]]:
    """`(adicionados, no YAML mas ausentes da fonte)`.

    Futuras (≥ sessão): todas as da fonte. Passadas: as `HISTORY_PER_KIND` mais recentes
    dentro do lake (o `event_moves` precisa de pregão para medir o movimento).
    """
    have = {(item["date"], str(item["kind"])) for item in current}
    added: list[tuple[date, str]] = []
    for kind, days in found.items():
        future = [day for day in days if day >= session]
        past = [day for day in days if lake_start <= day < session][-HISTORY_PER_KIND:]
        for day in [*past, *future]:
            if (day, kind) not in have:
                added.append((day, kind))
    missing = [
        (item["date"], str(item["kind"]))
        for item in current
        if str(item["kind"]) in found
        and item["date"] >= session
        and item["date"] not in found[str(item["kind"])]
    ]
    return sorted(added), sorted(missing)


def covered_until(events: list[tuple[date, str]], session: date) -> dict[str, date]:
    result: dict[str, date] = {}
    for day, kind in events:
        if day >= session and (kind not in result or day > result[kind]):
            result[kind] = day
    return result


def render(
    header: str, body: str, events: list[tuple[date, str]], valid_until: date, note: str
) -> str:
    """Reescreve `valid_until:` e `events:`; `notes:` fica como está."""
    notes_at = body.find("notes:")
    events_at = body.find("events:")
    if notes_at == -1 or events_at == -1:
        raise ValueError("YAML sem `notes:`/`events:`")
    notes_block = body[notes_at:events_at]
    lines = "\n".join(event_line(day, kind) for day, kind in sorted(events))
    if note not in header:
        header = header.rstrip("\n") + f"\n# {note}\n"
    return f"{header}valid_until: {valid_until.isoformat()}\n{notes_block}events:\n{lines}\n"


def fetch(client: httpx.Client, url: str) -> tuple[httpx.Response | None, str | None]:
    try:
        response = client.get(url)
        response.raise_for_status()
        return response, None
    except httpx.HTTPError as exc:
        return None, f"{type(exc).__name__}: {exc}"


def probe(client: httpx.Client) -> tuple[dict[str, Any], dict[str, list[date]]]:
    sources: dict[str, Any] = {}
    found: dict[str, list[date]] = {}
    # IBGE
    response, error = fetch(client, IBGE_URL)
    entry: dict[str, Any] = {"url": IBGE_URL, "kind": "ipca"}
    if response is None:
        entry.update(status="fail", error=error)
    else:
        try:
            days = parse_ibge(response.json())
        except (ValueError, KeyError) as exc:
            entry.update(status="not_parseable", error=f"{type(exc).__name__}: {exc}")
        else:
            entry.update(
                status="ok" if days else "empty",
                http=response.status_code,
                bytes=len(response.content),
                n_dates=len(days),
                first=days[0].isoformat() if days else None,
                last=days[-1].isoformat() if days else None,
            )
            if days:
                found["ipca"] = days
    sources["ibge"] = entry
    # Fed
    response, error = fetch(client, FED_URL)
    entry = {"url": FED_URL, "kind": "fomc"}
    if response is None:
        entry.update(status="fail", error=error)
    else:
        days = parse_fed(response.text)
        entry.update(
            status="ok" if days else "not_parseable",
            http=response.status_code,
            bytes=len(response.content),
            n_dates=len(days),
            first=days[0].isoformat() if days else None,
            last=days[-1].isoformat() if days else None,
        )
        if days:
            found["fomc"] = days
    sources["fed"] = entry
    # BCB: SPA sem datas no HTML; registrado, nada é acrescentado
    response, error = fetch(client, BCB_URL)
    entry = {"url": BCB_URL, "kind": "copom"}
    if response is None:
        entry.update(status="fail", error=error)
    else:
        has_years = bool(re.search(r"\b20(2[6-9])\b", response.text))
        entry.update(
            status="ok" if has_years else "not_parseable",
            http=response.status_code,
            bytes=len(response.content),
            note=(
                "HTML é o shell do SPA Angular (`<app-root>`), sem as datas; a API do site "
                "(`/api/servico/…`) respondeu 400/404 nas sondas e não é contrato público. "
                "Nenhuma data de Copom é acrescentada."
                if not has_years
                else "a página traz anos 2026+; parser de Copom ainda não existe"
            ),
        )
    sources["bcb"] = entry
    return sources, found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="grava o YAML (padrão: só relata)")
    parser.add_argument(
        "--yaml",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "src" / "b3o" / "data" / "macro_calendar.yaml",
    )
    parser.add_argument("--data-dir", type=Path, default=Path("/data"))
    parser.add_argument("--out", type=Path, default=None, help="padrão: <data-dir>/out")
    args = parser.parse_args()

    service = QueryService(args.data_dir)
    lake = service.lake_calendar()
    if not lake:
        print("lake vazio: não há sessão de referência", file=sys.stderr)
        return 1
    session, lake_start = lake[-1], lake[0]
    out_dir = args.out or args.data_dir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)

    with httpx.Client(
        timeout=httpx.Timeout(60.0, connect=20.0),
        headers={"User-Agent": BROWSER_UA, "Accept": "*/*"},
        follow_redirects=True,
    ) as client:
        sources, found = probe(client)

    text = args.yaml.read_text(encoding="utf-8")
    payload = yaml.safe_load(text)
    current = [
        {**item, "date": item["date"] if isinstance(item["date"], date) else date.fromisoformat(item["date"])}
        for item in payload.get("events", [])
    ]
    added, missing = merge(current, found, session, lake_start)
    events = sorted(
        {(item["date"], str(item["kind"])) for item in current} | set(added)
    )
    cover = covered_until(events, session)
    valid_until = min(cover.values()) if cover else None
    report: dict[str, Any] = {
        "session": session.isoformat(),
        "lake_start": lake_start.isoformat(),
        "sources": sources,
        "added": [{"date": d.isoformat(), "kind": k} for d, k in added],
        "in_yaml_not_in_source": [{"date": d.isoformat(), "kind": k} for d, k in missing],
        "covered_until": {kind: day.isoformat() for kind, day in sorted(cover.items())},
        "valid_until_before": str(payload.get("valid_until")),
        "valid_until_after": valid_until.isoformat() if valid_until else None,
        "applied": False,
    }
    if args.apply and (added or (valid_until and str(valid_until) != str(payload.get("valid_until")))):
        header, body = split_header(text)
        note = (
            f"Atualizado por scripts/macro_refresh.py na sessão {session.isoformat()} "
            "(IBGE API + página do Fed; Copom não é parseável)."
        )
        new_text = render(header, body, events, valid_until or payload["valid_until"], note)
        yaml.safe_load(new_text)  # nunca grava YAML que não carrega
        backup = out_dir / f"macro_calendar-{session.isoformat()}.yaml.bak"
        shutil.copyfile(args.yaml, backup)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", newline="\n", dir=args.yaml.parent, suffix=".part", delete=False
        ) as handle:
            handle.write(new_text)
            staged = Path(handle.name)
        replace_file(staged, args.yaml)
        report["applied"] = True
        report["backup"] = str(backup)
    target = out_dir / f"f17-macro-fontes-{session.isoformat()}.json"
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("added", "covered_until", "applied")}, ensure_ascii=False))
    print(f"relatório: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
