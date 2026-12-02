"""Aluguel de ativos pelo BDI (F15.11, contrato §3.3/§4.8).

Nomes de tabela medidos no F15.0 em `GET /bdi/table/classifications`:

- `BTBLendingOpenPosition` — "Posições em aberto": `Saldo em quantidade do ativo`
  é a quantidade **em ações** (não contratos); traz preço médio e saldo em R$;
- `BTBLoanBalance` — "Empréstimos registrados": bloco `Taxa doador` e
  `Taxa tomador` (`Mínima; Média ponderada; Máxima`), com percentual explícito.

O POST é o mesmo do `open_interest.py` (`/bdi/table/export/csv`, corpo
`{"Name": …, "Date": …, "FinalDate": …, "ClientId": "", "Filters": null}`), o CSV
vem **UTF-8 com BOM** e o preâmbulo varia — o header é achado pelo conteúdo
(`Data;Código IF`), nunca por posição fixa. Janela da fonte: **D-21**; não há
backfill além dela (2026-09-01 já devolve `Nenhum resultado`).

**Data sem publicação não é `bad_data`** (medido em 02/12/2026): o BDI responde
200 com o header e uma única linha `Nenhum resultado` para a sessão que ainda não
foi publicada — a sessão de 02/12 e a de 01/12 antes da publicação, enquanto a de
01/12 publicada traz 2.979 linhas de posição. O `prepare` roda de madrugada, então
acertar uma sessão antes de o BDI publicá-la é o caminho normal, não defeito de
dado: nesse caso `LendingResult.published = False`, zero linha gravada (não se
chama o escritor, que levantaria `bad_data: nenhuma linha para gravar`) e o dia
continua pendente para o próximo ciclo — o aluguel de um dia não muda depois de
publicado. O que **é** `bad_data` é o corpo com header e zero linha **sem** o
marcador: aí o export mudou.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import httpx

from b3o.ingest.errors import SourceError, SourceFailure
from b3o.ingest.fetch import BROWSER_UA
from b3o.store.stock import write_lending

log = logging.getLogger(__name__)

BDI_EXPORT_URL = "https://arquivos.b3.com.br/bdi/table/export/csv"
OPEN_POSITION_TABLE = "BTBLendingOpenPosition"
LOAN_BALANCE_TABLE = "BTBLoanBalance"
SOURCE_BDI = "bdi"
DEFAULT_RETRY_DELAYS = (2.0, 5.0)
NO_DATA_MARKER = "nenhum resultado"
_HEADERS = {"User-Agent": BROWSER_UA, "Accept": "text/csv, */*"}
_HINT_NETWORK = (
    "confira rede/DNS do container e tente de novo; o BDI exige User-Agent de "
    "browser e o CSV do dia tem centenas de KB (use read ≥ 120 s no httpx)"
)


@dataclass(frozen=True, slots=True)
class LendingResult:
    """Resumo de uma coleta de aluguel.

    `published = False` com `errors` vazio é o caminho normal de P-N: a fonte
    respondeu `Nenhum resultado` para a sessão (ainda não publicada ou fora da
    janela D-21) e nada foi gravado. `rows = 0` com `published = True` é dado
    torto e vem acompanhado de `bad_data`.
    """

    refdate: date
    rows: int = 0
    positions: int = 0
    balances: int = 0
    errors: tuple[SourceError, ...] = field(default_factory=tuple)
    path: Path | None = None
    published: bool = True

    @property
    def ok(self) -> bool:
        return not self.errors


def fetch_lending(
    date_ref: date,
    *,
    client: httpx.Client,
    data_dir: Path,
    retry_delays: Sequence[float] = DEFAULT_RETRY_DELAYS,
) -> LendingResult:
    """Coleta as duas tabelas de aluguel da sessão e grava `lending`."""
    errors: list[SourceError] = []
    positions: dict[str, dict[str, object]] = {}
    balances: dict[str, dict[str, object]] = {}
    #: Alguma tabela respondeu com dado? `False` = as duas responderam
    #: `Nenhum resultado` (sessão ainda não publicada) — ver docstring do módulo.
    published = False

    try:
        text = _post_table(date_ref, OPEN_POSITION_TABLE, client=client, retry_delays=retry_delays)
        published = published or not _no_data_marker(text)
        positions = _parse_positions(text, date_ref)
    except SourceFailure as exc:
        errors.append(exc.error)
    try:
        text = _post_table(date_ref, LOAN_BALANCE_TABLE, client=client, retry_delays=retry_delays)
        published = published or not _no_data_marker(text)
        balances = _parse_balances(text, date_ref)
    except SourceFailure as exc:
        errors.append(exc.error)

    if not positions and not balances:
        if not errors and not published:
            log.info(
                "aluguel %s: BDI sem dado publicado (%s) — nada a gravar, "
                "dia continua pendente",
                date_ref,
                NO_DATA_MARKER,
            )
            return LendingResult(refdate=date_ref, published=False)
        if not errors:
            # Header presente, zero linha de dado e sem o marcador: não é
            # "ainda não publicou", é export/parse torto. Falha explícita (regra 5),
            # nunca o `bad_data: nenhuma linha para gravar` genérico do escritor.
            errors.append(_empty_failure(date_ref))
        return LendingResult(refdate=date_ref, errors=tuple(errors), published=published)

    rows: list[dict[str, object]] = []
    for ticker in sorted(set(positions) | set(balances)):
        position = positions.get(ticker, {})
        balance = balances.get(ticker, {})
        rows.append(
            {
                "refdate": date_ref,
                "ticker": ticker,
                "lent_qty": position.get("lent_qty", balance.get("lent_qty")),
                "lent_price_brl": position.get("lent_price_brl"),
                "lent_value_brl": position.get("lent_value_brl", balance.get("lent_value_brl")),
                "lend_rate_pct": balance.get("lend_rate_pct"),
            }
        )
    write = write_lending(rows, data_dir, refdates_replaced=[date_ref])
    return LendingResult(
        refdate=date_ref,
        rows=len(rows),
        positions=len(positions),
        balances=len(balances),
        errors=tuple(errors),
        path=Path(str(write.get("path"))) if write.get("path") else None,
    )


def _post_table(
    date_ref: date,
    name: str,
    *,
    client: httpx.Client,
    retry_delays: Sequence[float],
) -> str:
    body = {
        "Name": name,
        "Date": date_ref.isoformat(),
        "FinalDate": date_ref.isoformat(),
        "ClientId": "",
        "Filters": None,
    }
    attempts = 1 + len(retry_delays)
    last_error: SourceError | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = client.post(BDI_EXPORT_URL, json=body, headers=_HEADERS)
        except httpx.HTTPError as exc:
            last_error = SourceError(
                code="source_unavailable",
                message=f"{name} {date_ref}: falha de rede ({type(exc).__name__}: {exc})",
                hint=_HINT_NETWORK,
            )
        else:
            if response.status_code == 200:
                return _decode(response.content)
            last_error = SourceError(
                code="source_unavailable",
                message=f"{name} {date_ref}: HTTP {response.status_code} no BDI",
                hint=_HINT_NETWORK,
            )
        if attempt < attempts:
            delay = float(retry_delays[attempt - 1])
            log.warning(
                "aluguel %s %s: tentativa %d/%d falhou; nova em %.0fs",
                name,
                date_ref,
                attempt,
                attempts,
                delay,
            )
            time.sleep(delay)
    raise SourceFailure(
        last_error
        or SourceError(
            code="source_unavailable",
            message=f"{name} {date_ref}: sem resposta do BDI",
            hint=_HINT_NETWORK,
        )
    )


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip()]


def _header_index(lines: list[str]) -> int | None:
    for index, line in enumerate(lines):
        lowered = line.lower()
        if lowered.startswith("data;") or "código if" in lowered:
            return index
    return None


def _no_data_marker(text: str) -> bool:
    """A fonte respondeu que não há dado publicado (marcador nas primeiras linhas).

    Mensagem fixa da B3 ("Nenhum resultado"), independente da tabela: é o que
    distingue "sessão ainda não publicada" de "export vazio/torto".
    """
    return any(NO_DATA_MARKER in line.lower() for line in _lines(text)[:20])


def _empty_failure(date_ref: date) -> SourceError:
    """`bad_data` do corpo com header e zero linha **sem** o marcador."""
    return SourceError(
        code="bad_data",
        message=(
            f"aluguel {date_ref}: o BDI respondeu com header e zero linha de dado, "
            f"sem '{NO_DATA_MARKER}'"
        ),
        hint=(
            "o export do BDI entrou vazio ou o layout mudou; confira "
            "https://arquivos.b3.com.br/bdi/tabelas antes de confiar no arquivo"
        ),
    )


def _parse_positions(text: str, date_ref: date) -> dict[str, dict[str, object]]:
    lines = _lines(text)
    if not lines or _no_data_marker(text):
        return {}
    index = _header_index(lines)
    if index is None:
        raise _format_failure(OPEN_POSITION_TABLE, date_ref)
    quantities: dict[str, float] = {}
    values: dict[str, float] = {}
    totals: dict[str, tuple[float | None, float | None]] = {}
    for line in lines[index + 1 :]:
        fields = [part.strip() for part in line.split(";")]
        if len(fields) < 9 or not fields[1]:
            continue
        ticker = fields[1]
        qty = _number(fields[6])
        value = _number(fields[8])
        # A linha de total traz a palavra "Total" na coluna `Mercado` (índice 5).
        if any(part.lower() == "total" for part in fields[4:6]):
            totals[ticker] = (qty, value)
            continue
        if qty is not None:
            quantities[ticker] = quantities.get(ticker, 0.0) + qty
        if value is not None:
            values[ticker] = values.get(ticker, 0.0) + value
    result: dict[str, dict[str, object]] = {}
    for ticker in set(quantities) | set(totals):
        total_qty, total_value = totals.get(ticker, (None, None))
        qty = total_qty if total_qty is not None else quantities.get(ticker)
        value = total_value if total_value is not None else values.get(ticker)
        price = value / qty if qty and value is not None else None
        result[ticker] = {
            "lent_qty": qty,
            "lent_price_brl": price,
            "lent_value_brl": value,
        }
    return result


def _parse_balances(text: str, date_ref: date) -> dict[str, dict[str, object]]:
    lines = _lines(text)
    if not lines or _no_data_marker(text):
        return {}
    index = _header_index(lines)
    if index is None:
        raise _format_failure(LOAN_BALANCE_TABLE, date_ref)
    quantities: dict[str, float] = {}
    values: dict[str, float] = {}
    rates: dict[str, float] = {}
    for line in lines[index + 1 :]:
        fields = [part.strip() for part in line.split(";")]
        if len(fields) < 14 or not fields[1]:
            continue
        ticker = fields[1]
        if any(part.lower() == "total" for part in fields[:6]):
            continue
        qty = _number(fields[6])
        value = _number(fields[7])
        # 8–10 = Taxa doador, 11–13 = Taxa tomador; a média ponderada do tomador
        # é o custo de tomar alugado (§3.3). Há uma linha por modalidade, então
        # quantidade/valor somam; a taxa é a mesma por papel no dia.
        rate = _percent(fields[12])
        if qty is not None:
            quantities[ticker] = quantities.get(ticker, 0.0) + qty
        if value is not None:
            values[ticker] = values.get(ticker, 0.0) + value
        if rate is not None:
            rates.setdefault(ticker, rate)
    return {
        ticker: {
            "lent_qty": quantities.get(ticker),
            "lent_value_brl": values.get(ticker),
            "lend_rate_pct": rates.get(ticker),
        }
        for ticker in set(quantities) | set(values) | set(rates)
    }


def _format_failure(table: str, date_ref: date) -> SourceFailure:
    return SourceFailure(
        SourceError(
            code="source_unavailable",
            message=f"{table} {date_ref}: CSV sem o header `Data;Código IF`",
            hint="o preâmbulo do BDI mudou; guarde o bruto e revise o parser",
        )
    )


def _number(value: str) -> float | None:
    text = value.replace("%", "").strip()
    if not text:
        return None
    normalized = text.replace(".", "").replace(",", ".")
    try:
        return float(normalized)
    except ValueError:
        return None


def _percent(value: str) -> float | None:
    number = _number(value)
    return number


__all__ = [
    "LOAN_BALANCE_TABLE",
    "OPEN_POSITION_TABLE",
    "LendingResult",
    "fetch_lending",
]
