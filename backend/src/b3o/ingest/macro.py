"""Agenda macro no **lake** e refresh só por fonte oficial (F18.4, contrato §3.3).

O YAML da imagem (`src/b3o/data/macro_calendar.yaml`) é **semente**: ele é copiado
para `<data_dir>/macro_calendar.yaml` na primeira vez e a partir daí a agenda vive
no volume do lake. O `prepare-watch` roda `refresh_macro_calendar` a cada ciclo,
mas o estado `macro_refresh_state.json` faz o trabalho acontecer **no máximo 1×
por dia de parede** (`refreshed_on`); depois disso o ciclo não faz rede.

Fontes lidas (e só elas):

- **IPCA** — `GET https://servicodados.ibge.gov.br/api/v3/calendario/9256`
  (JSON; `?produto=` no endpoint geral não filtra, então o filtro é
  `produto_id == 9256` em cada item, medido no F18.0). `data_divulgacao` é
  `dd/mm/aaaa hh:mm:ss`.
- **FOMC** — `https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm`
  (HTML; o 2º dia de cada reunião é a decisão).

**Copom não tem leitor automático** (SPA Angular sem as datas no HTML; a API do
site não é contrato público — medido no F17.7) e **payroll foi cortado** (S4
`fail`): as linhas existentes ficam como estão.

Regra do contrato: **nunca apaga nem edita linha existente**. O merge só
acrescenta `(data, tipo)` que falta; `valid_until` é recalculado sobre o conjunto
existente ∪ novo, então só pode subir. Data que está no YAML e sumiu da fonte é
**relatada**, não removida. Cada linha nova carrega a URL de onde veio. Fonte
fora do ar → nenhuma data inventada; o relatório registra `status`/`error` e o
estado marca a tentativa do dia (não martela a fonte a cada hora).
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import date
from html import unescape
from pathlib import Path
from typing import Any

import httpx
import yaml

from b3o.fsutil import replace_file
from b3o.ingest.errors import SourceError
from b3o.ingest.fetch import BROWSER_UA

log = logging.getLogger(__name__)

IBGE_URL = "https://servicodados.ibge.gov.br/api/v3/calendario/9256"
FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

IPCA_LABEL = "IPCA — divulgação"
FOMC_LABEL = "Fomc — decisão"

CALENDAR_FILE = "macro_calendar.yaml"
STATE_FILE = "macro_refresh_state.json"
BACKUP_FILE = "macro_calendar.yaml.bak"

HISTORY_PER_KIND = 8
"""Quantas datas passadas de cada tipo entram (o `event_moves` precisa de pregão)."""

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

_HINT_SEED = (
    "a semente mora em src/b3o/data/macro_calendar.yaml dentro da imagem; "
    "confira permissão de escrita no volume do lake (B3_DATA_DIR)"
)
_HINT_PARSE = (
    "confira o YAML da agenda no lake (macro_calendar.yaml); o refresh nunca "
    "grava YAML que não carrega e nunca apaga linha existente"
)


@dataclass(frozen=True, slots=True)
class MacroRefreshResult:
    """Resultado de uma rodada de refresh (ou do pulo diário).

    `skipped = True` é o caminho normal dos ciclos seguintes do dia:
    `macro_refresh_state.json` já tem `refreshed_on` de hoje. `applied` diz se o
    YAML do lake foi reescrito; `added` são as datas novas por tipo. `error`
    preenchido é falha de fonte/escrita — nenhuma data nasce dela.
    """

    skipped: bool = False
    applied: bool = False
    added: tuple[tuple[date, str], ...] = ()
    missing: tuple[tuple[date, str], ...] = ()
    sources: dict[str, object] = field(default_factory=dict)
    valid_until: date | None = None
    calendar_path: Path | None = None
    backup: Path | None = None
    error: SourceError | None = None


def calendar_path(data_dir: Path) -> Path:
    """Caminho da agenda no lake."""
    return Path(data_dir) / CALENDAR_FILE


def seed_path() -> Path:
    """Caminho da agenda-semente dentro da imagem."""
    return Path(__file__).resolve().parent.parent / "data" / CALENDAR_FILE


def ensure_calendar(data_dir: Path) -> Path:
    """Cria o YAML do lake a partir da semente quando ele ainda não existe."""
    target = calendar_path(data_dir)
    if target.is_file():
        return target
    source = seed_path()
    if not source.is_file():
        raise FileNotFoundError(f"semente da agenda macro ausente em {source}; {_HINT_SEED}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    log.info("agenda macro: semente copiada para %s", target)
    return target


def refresh_macro_calendar(
    data_dir: Path,
    *,
    today: date,
    session: date,
    lake_start: date,
    client: httpx.Client,
    apply: bool = True,
    force: bool = False,
) -> MacroRefreshResult:
    """Atualiza a agenda do lake (só IPCA/FOMC) no máximo 1× por dia de parede.

    `today` é a data de **parede** do carimbo `refreshed_on` (exceção declarada,
    como `corporate_actions.collected_on`); `session`/`lake_start` vêm do
    calendário do lake e delimitam o histórico aceito. `apply=False` só relata
    (o script manual sem `--apply`); `force=True` ignora o pulo diário.
    """
    path = ensure_calendar(data_dir)
    state = read_state(data_dir)
    if apply and not force and state.get("refreshed_on") == today.isoformat():
        return MacroRefreshResult(
            skipped=True, calendar_path=path, valid_until=_valid_until(path)
        )

    sources, found = probe(client)
    source_error: SourceError | None = None
    if not found and all(
        isinstance(entry, dict) and entry.get("status") == "fail"
        for entry in sources.values()
    ):
        source_error = SourceError(
            code="source_unavailable",
            message="IPCA (IBGE) e FOMC (Fed) indisponíveis na sondagem do dia",
            hint="a agenda continua a que estava no lake; o watch tenta de novo amanhã",
        )
    text = path.read_text(encoding="utf-8")
    payload = yaml.safe_load(text)
    if not isinstance(payload, dict):
        return MacroRefreshResult(
            calendar_path=path,
            sources=sources,
            error=SourceError(
                code="bad_data",
                message=f"{path} não é um mapa YAML",
                hint=_HINT_PARSE,
            ),
        )
    current = _events(payload)
    added, missing = merge(current, found, session, lake_start)
    events = sorted({(item["date"], str(item["kind"])) for item in current} | set(added))
    cover = covered_until(events, session)
    computed = min(cover.values()) if cover else None
    before = _valid_until(path)
    valid_until = computed if before is None else max(before, computed) if computed else before

    result = MacroRefreshResult(
        added=tuple(added),
        missing=tuple(missing),
        sources=sources,
        valid_until=valid_until,
        calendar_path=path,
        error=source_error,
    )
    if not apply:
        return result

    changed = bool(added) or valid_until != before
    if changed and valid_until is None:
        return MacroRefreshResult(
            added=result.added,
            missing=result.missing,
            sources=sources,
            calendar_path=path,
            error=SourceError(
                code="bad_data",
                message=f"{path} sem valid_until e sem data futura para calcular um",
                hint=_HINT_PARSE,
            ),
        )
    if changed:
        try:
            header, body = split_header(text)
            note = (
                f"Atualizado pelo prepare-watch na sessão {session.isoformat()} "
                "(IBGE API + página do Fed; Copom não é parseável)."
            )
            new_text = render(header, body, added, valid_until, note)
            yaml.safe_load(new_text)  # nunca grava YAML que não carrega
            backup = path.with_name(BACKUP_FILE)
            shutil.copyfile(path, backup)
            staged = _write_staged(path, new_text)
            replace_file(staged, path)
            result = MacroRefreshResult(
                added=result.added,
                missing=result.missing,
                sources=sources,
                valid_until=valid_until,
                calendar_path=path,
                backup=backup,
                applied=True,
                error=source_error,
            )
        except (OSError, ValueError) as exc:
            result = MacroRefreshResult(
                added=result.added,
                missing=result.missing,
                sources=sources,
                valid_until=valid_until,
                calendar_path=path,
                error=SourceError(
                    code="storage_error",
                    message=f"agenda macro não gravada em {path}: {exc}",
                    hint="confira espaço/permissão do volume do lake (B3_DATA_DIR)",
                ),
            )
            write_state(data_dir, _state(today, session, result))
            return result

    write_state(data_dir, _state(today, session, result))
    return result


def probe(client: httpx.Client) -> tuple[dict[str, object], dict[str, list[date]]]:
    """Lê IBGE (IPCA) e Fed (FOMC); devolve status por fonte e as datas achadas."""
    sources: dict[str, object] = {}
    found: dict[str, list[date]] = {}
    response, error = _fetch(client, IBGE_URL)
    entry: dict[str, object] = {"url": IBGE_URL, "kind": "ipca"}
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

    response, error = _fetch(client, FED_URL)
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
    return sources, found


def parse_ibge(payload: dict[str, Any]) -> list[date]:
    """Datas de divulgação do IPCA (`produto_id == 9256`; `dd/mm/aaaa`)."""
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


def merge(
    current: list[dict[str, Any]],
    found: dict[str, list[date]],
    session: date,
    lake_start: date,
) -> tuple[list[tuple[date, str]], list[tuple[date, str]]]:
    """`(adicionados, no YAML mas ausentes da fonte)`; nada é removido."""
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


def split_header(text: str) -> tuple[str, str]:
    """`(cabeçalho de comentários, corpo)`: o corpo começa na linha `valid_until:`."""
    match = re.search(r"^valid_until:", text, flags=re.MULTILINE)
    if not match:
        raise ValueError("YAML sem a chave valid_until")
    return text[: match.start()], text[match.start() :]


def event_line(day: date, kind: str) -> str:
    label, source = _label(kind)
    return f'  - {{date: {day.isoformat()}, kind: {kind}, label: "{label}", source: "{source}"}}'


def _label(kind: str) -> tuple[str, str]:
    if kind == "ipca":
        # A URL de onde a data veio é a API lida, não a página do produto.
        return IPCA_LABEL, IBGE_URL
    if kind == "fomc":
        return FOMC_LABEL, FED_URL
    raise ValueError(f"tipo sem fonte automática: {kind!r}")


def render(
    header: str, body: str, added: list[tuple[date, str]], valid_until: date, note: str
) -> str:
    """Reescreve `valid_until:` e `events:`, **preservando a linha existente**.

    As linhas que já estavam no YAML entram no arquivo novo byte a byte (inclusive
    Copom, que não tem leitor automático); só as `added` são renderizadas. A
    ordenação por `(data, tipo)` move a linha, não a edita.
    """
    notes_at = body.find("notes:")
    events_at = body.find("events:")
    if notes_at == -1 or events_at == -1:
        raise ValueError("YAML sem `notes:`/`events:`")
    notes_block = body[notes_at:events_at]
    raw = body[events_at + len("events:") :]
    decorated: list[tuple[tuple[str, str], str]] = []
    for line in raw.splitlines():
        if not line.strip():
            continue
        decorated.append((_line_key(line), line))
    for day, kind in added:
        line = event_line(day, kind)
        decorated.append(((day.isoformat(), kind), line))
    decorated.sort(key=lambda item: item[0])
    lines = "\n".join(line for _, line in decorated)
    if note not in header:
        header = header.rstrip("\n") + f"\n# {note}\n"
    return f"{header}valid_until: {valid_until.isoformat()}\n{notes_block}events:\n{lines}\n"


def _line_key(line: str) -> tuple[str, str]:
    """`(data, tipo)` de uma linha de evento; linha ilegível vai para o fim."""
    day = re.search(r"date:\s*(\d{4}-\d{2}-\d{2})", line)
    kind = re.search(r"kind:\s*([A-Za-z_]+)", line)
    if day and kind:
        return day.group(1), kind.group(1)
    return "9999-99-99", line


def read_state(data_dir: Path) -> dict[str, object]:
    """Estado do refresh (`refreshed_on`, fontes, adicionadas); ausente → `{}`."""
    path = Path(data_dir) / STATE_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def write_state(data_dir: Path, state: dict[str, object]) -> Path | None:
    """Grava o estado de forma atômica; falha de disco não derruba o ciclo."""
    target = Path(data_dir) / STATE_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = _write_staged(target, json.dumps(state, ensure_ascii=False, indent=2) + "\n")
        replace_file(staged, target)
    except OSError as exc:
        log.warning("agenda macro: estado não gravado em %s (%s)", target, exc)
        return None
    return target


def _state(today: date, session: date, result: MacroRefreshResult) -> dict[str, object]:
    return {
        "refreshed_on": today.isoformat(),
        "session": session.isoformat(),
        "applied": result.applied,
        "added": [{"date": day.isoformat(), "kind": kind} for day, kind in result.added],
        "missing": [{"date": day.isoformat(), "kind": kind} for day, kind in result.missing],
        "valid_until": result.valid_until.isoformat() if result.valid_until else None,
        "sources": result.sources,
        "error": result.error.to_dict() if result.error is not None else None,
    }


def _events(payload: dict[str, Any]) -> list[dict[str, Any]]:
    events = payload.get("events")
    if not isinstance(events, list):
        return []
    parsed: list[dict[str, Any]] = []
    for item in events:
        if not isinstance(item, dict):
            continue
        when = item.get("date")
        if isinstance(when, str):
            try:
                when = date.fromisoformat(when)
            except ValueError:
                continue
        if not isinstance(when, date):
            continue
        parsed.append({**item, "date": when, "kind": str(item.get("kind") or "")})
    return parsed


def _valid_until(path: Path) -> date | None:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    value = payload.get("valid_until")
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _fetch(client: httpx.Client, url: str) -> tuple[httpx.Response | None, str | None]:
    try:
        response = client.get(url)
        response.raise_for_status()
        return response, None
    except httpx.HTTPError as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _write_staged(target: Path, text: str) -> Path:
    """Escreve um `.part` no MESMO diretório (replace funciona no volume do lake)."""
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=target.parent, suffix=".part", delete=False
    ) as handle:
        handle.write(text)
        return Path(handle.name)


def default_client() -> httpx.Client:
    """Cliente do refresh (UA de browser; o IBGE/Fed não exigem, mas não custa)."""
    return httpx.Client(
        timeout=httpx.Timeout(60.0, connect=20.0),
        headers={"User-Agent": BROWSER_UA, "Accept": "*/*"},
        follow_redirects=True,
    )
