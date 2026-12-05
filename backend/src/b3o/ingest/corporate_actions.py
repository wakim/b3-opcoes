"""Proventos e eventos em ações **declarados** pela B3 (F15.3, contrato §3.2).

Fonte não oficial, medida no F15.0: `GET` em
`https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/CompanyCall/GetListedSupplementCompany/{b64}`,
com `b64 = base64(json.dumps({"issuingCompany": X, "language": "pt-br"}))`. O corpo
é **JSON puro, uma lista com um objeto** de companhia; as listas são `cashDividends`,
`stockDividends` e `subscriptions` (ver contrato §3.2 para as colunas reais).

Regras da fase:

- `ticker` sai do **ISIN** da linha contra o mapa `isin_underlying → ticker` das
  linhas `010`/`020` do COTAHIST; nunca por prefixo de ticker (armadilha 1). ISIN
  sem par vira `ticker = null` e conta em `isin_unmapped`.
- `ex_date` é a **primeira sessão do lake depois** da data-com (`lastDatePrior`);
  sem sessão depois (ou data-com antes da 1ª sessão) → `null`.
- `amount_brl` é o valor **bruto** por ação na escala da data ex; o JCP é a taxa
  bruta da fonte (a decisão de usar líquido é da §4.1, não da ingestão).
- `price_factor` só para `DESDOBRAMENTO`/`BONIFICACAO`: `100 / (100 + factor)`
  (medido: SBSP 28/04/2026, `factor = 400` → `0,2`, que casa com o B2 ×0,2 em
  29/04/2026). `GRUPAMENTO`/`CIS RED CAP` não têm convenção medida → `None` e
  contagem em `unknown_factor_convention`; nunca inventar.
- Merge pela chave natural `(isin, kind, last_date_prior, amount_brl, factor)`,
  `first_seen_at` mantém o primeiro, `last_seen_at` atualiza, **nunca apagar**.
- Escrita atômica **no diretório do alvo** (`fsutil.replace_file`); o staging em
  `/data/tmp` cruzaria sistemas de arquivos (EXDEV, ADR-072).
"""

from __future__ import annotations

import base64
import json
import logging
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

import duckdb
import httpx
import pyarrow as pa
import pyarrow.parquet as pq

from b3o.fsutil import replace_file
from b3o.ingest.errors import SourceError, SourceFailure

log = logging.getLogger(__name__)

B3_LISTED_URL: Final = (
    "https://sistemaswebb3-listados.b3.com.br/listedCompaniesProxy/"
    "CompanyCall/GetListedSupplementCompany/{payload}"
)
SOURCE_B3_LISTED: Final = "b3_listed"
DEFAULT_RETRY_DELAYS: Final = (2.0, 5.0)
CALL_INTERVAL_SECONDS: Final = 1.0
TABLE_DIR: Final = "corporate_actions"
PART_FILE: Final = "part-0.parquet"

BROWSER_UA: Final = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_HEADERS: Final = {"User-Agent": BROWSER_UA, "Accept": "application/json, */*"}

KIND_DIVIDEND: Final = "dividend"
KIND_JCP: Final = "jcp"
KIND_INCOME: Final = "income"
KIND_BONUS: Final = "bonus"
KIND_SPLIT: Final = "split"
KIND_REVERSE_SPLIT: Final = "reverse_split"
KIND_OTHER: Final = "other"

CASH_KINDS: Final = frozenset({KIND_DIVIDEND, KIND_JCP, KIND_INCOME})

#: Rótulos medidos no F15.0 (01/12/2026) em 7 emissores. Rótulo fora da tabela
#: vira `other` e conta em `unknown_labels` — guardando o `label_raw`.
LABEL_KIND: Final[dict[str, str]] = {
    "DIVIDENDO": KIND_DIVIDEND,
    "JRS CAP PROPRIO": KIND_JCP,
    "RENDIMENTO": KIND_INCOME,
    "DESDOBRAMENTO": KIND_SPLIT,
    "BONIFICACAO": KIND_BONUS,
    "GRUPAMENTO": KIND_REVERSE_SPLIT,
    "CIS RED CAP": KIND_OTHER,
    "SUBSCRICAO": KIND_OTHER,
}

#: Rótulos de evento em ações cujo `factor` a fase **não** sabe converter.
UNKNOWN_FACTOR_LABELS: Final = frozenset({"GRUPAMENTO", "CIS RED CAP"})

_HINT_NETWORK = (
    "o endpoint de lista da B3 exige User-Agent de browser; confira rede/DNS do "
    "container e tente de novo"
)

_SCHEMA = pa.schema(
    [
        pa.field("isin", pa.string(), nullable=False),
        pa.field("ticker", pa.string(), nullable=True),
        pa.field("kind", pa.string(), nullable=False),
        pa.field("label_raw", pa.string(), nullable=False),
        pa.field("approved_on", pa.date32(), nullable=True),
        pa.field("last_date_prior", pa.date32(), nullable=True),
        pa.field("ex_date", pa.date32(), nullable=True),
        pa.field("amount_brl", pa.float64(), nullable=True),
        pa.field("price_factor", pa.float64(), nullable=True),
        pa.field("source", pa.string(), nullable=False),
        pa.field("first_seen_at", pa.string(), nullable=False),
        pa.field("last_seen_at", pa.string(), nullable=False),
    ]
)


@dataclass(frozen=True, slots=True)
class CARow:
    """Uma linha de `corporate_actions` (contrato §3.2)."""

    isin: str
    ticker: str | None
    kind: str
    label_raw: str
    approved_on: date | None
    last_date_prior: date | None
    ex_date: date | None
    amount_brl: float | None
    price_factor: float | None
    source: str = SOURCE_B3_LISTED
    first_seen_at: str = ""
    last_seen_at: str = ""


@dataclass(frozen=True, slots=True)
class CAResult:
    """Resumo de uma coleta; falha de um emissor não derruba os outros (§9)."""

    rows: tuple[CARow, ...] = ()
    errors: tuple[SourceError, ...] = ()
    issuers: int = 0
    unknown_labels: dict[str, int] = field(default_factory=dict)
    isin_unmapped: int = 0
    unknown_factor_convention: int = 0
    path: Path | None = None
    skipped: int = 0
    """Emissores não tentados depois de `MAX_CONSECUTIVE_FAILURES` falhas seguidas."""

    @property
    def ok(self) -> bool:
        return not self.errors


def parse_listed_supplement(
    payload: object, *, issuer: str
) -> tuple[list[CARow], dict[str, int], int]:
    """JSON da B3 → `(linhas, rótulos desconhecidos, convenções de fator ausentes)`.

    `payload` pode ser a lista de um objeto (como a fonte devolve) ou o objeto.
    Datas `DD/MM/AAAA` e números com vírgula decimal (contrato §3.2).
    """
    root = payload[0] if isinstance(payload, list) and payload else payload
    if not isinstance(root, dict):
        raise SourceFailure(
            SourceError(
                code="source_unavailable",
                message=f"{issuer}: corpo da B3 não é objeto nem lista de objeto",
                hint="o formato mudou; guarde o bruto e revise o parser do F15.3",
            )
        )

    rows: list[CARow] = []
    unknown: Counter[str] = Counter()
    unknown_factor = 0
    now = _now()

    for raw in root.get("cashDividends") or []:
        if not isinstance(raw, dict):
            continue
        label = _text(raw.get("label"))
        kind = LABEL_KIND.get(label, KIND_OTHER)
        if label not in LABEL_KIND:
            unknown[label] += 1
        isin = _text(raw.get("isinCode")) or _text(raw.get("assetIssued"))
        if not isin:
            continue
        rows.append(
            CARow(
                isin=isin,
                ticker=None,
                kind=kind,
                label_raw=label,
                approved_on=_date(raw.get("approvedOn")),
                last_date_prior=_date(raw.get("lastDatePrior")),
                ex_date=None,
                amount_brl=_number(raw.get("rate")) if kind in CASH_KINDS else None,
                price_factor=None,
                first_seen_at=now,
                last_seen_at=now,
            )
        )

    for raw in root.get("stockDividends") or []:
        if not isinstance(raw, dict):
            continue
        label = _text(raw.get("label"))
        kind = LABEL_KIND.get(label, KIND_OTHER)
        if label not in LABEL_KIND:
            unknown[label] += 1
        isin = _text(raw.get("isinCode")) or _text(raw.get("assetIssued"))
        if not isin:
            continue
        factor = _number(raw.get("factor"))
        price_factor: float | None = None
        if label in UNKNOWN_FACTOR_LABELS:
            unknown_factor += 1
        elif factor is not None and factor > -100.0:
            price_factor = 100.0 / (100.0 + factor)
        rows.append(
            CARow(
                isin=isin,
                ticker=None,
                kind=kind,
                label_raw=label,
                approved_on=_date(raw.get("approvedOn")),
                last_date_prior=_date(raw.get("lastDatePrior")),
                ex_date=None,
                amount_brl=None,
                price_factor=price_factor,
                first_seen_at=now,
                last_seen_at=now,
            )
        )

    for raw in root.get("subscriptions") or []:
        if not isinstance(raw, dict):
            continue
        label = _text(raw.get("label"))
        if label not in LABEL_KIND:
            unknown[label] += 1
        isin = _text(raw.get("isinCode")) or _text(raw.get("assetIssued"))
        if not isin:
            continue
        rows.append(
            CARow(
                isin=isin,
                ticker=None,
                kind=LABEL_KIND.get(label, KIND_OTHER),
                label_raw=label,
                approved_on=_date(raw.get("approvedOn")),
                last_date_prior=_date(raw.get("lastDatePrior")),
                ex_date=None,
                amount_brl=None,
                price_factor=None,
                first_seen_at=now,
                last_seen_at=now,
            )
        )

    return rows, dict(unknown), unknown_factor


MAX_CONSECUTIVE_FAILURES: Final = 3
"""Falhas seguidas (cada uma já com os retries do `_fetch_one`) que encerram a coleta.

Com a lista da B3 fora do ar, insistir nos ~258 emissores custaria ~258 × 367 s; três
falhas seguidas já dizem que a fonte caiu. Os emissores não tentados contam em
`skipped` e a coleta parcial é gravada (o merge nunca apaga linha)."""


@dataclass(slots=True)
class CACollected:
    """Fase de rede da coleta (só HTTP; não lê o lake)."""

    rows: list[CARow] = field(default_factory=list)
    errors: list[SourceError] = field(default_factory=list)
    issuers: int = 0
    skipped: int = 0
    unknown: Counter[str] = field(default_factory=Counter)
    unknown_factor: int = 0


def fetch_corporate_actions(
    issuers: list[str] | tuple[str, ...],
    *,
    client: httpx.Client,
    data_dir: Path,
    retry_delays: tuple[float, ...] = DEFAULT_RETRY_DELAYS,
) -> CAResult:
    """Coleta os emissores, resolve ISIN e `ex_date`, faz merge e grava a tabela.

    `issuers` são os prefixos de 4 caracteres dos tickers do universo (quem chama
    monta, sem `IBOV11`). Um emissor que falha entra em `errors` e os demais
    seguem, até `MAX_CONSECUTIVE_FAILURES` falhas seguidas. Nunca levanta por falha
    de fonte: o estágio do prepare decide.
    """
    collected = collect_corporate_actions(issuers, client=client, retry_delays=retry_delays)
    return finalize_corporate_actions(collected, data_dir)


def collect_corporate_actions(
    issuers: list[str] | tuple[str, ...],
    *,
    client: httpx.Client,
    retry_delays: tuple[float, ...] = DEFAULT_RETRY_DELAYS,
) -> CACollected:
    """Fase de rede: pode rodar em paralelo com a reescrita do lake (não o lê)."""
    wanted = sorted({issuer.strip().upper() for issuer in issuers if issuer.strip()})
    collected = CACollected(issuers=len(wanted))
    consecutive = 0

    for position, issuer in enumerate(wanted):
        try:
            payload_rows, labels, factor_gap = _fetch_one(
                issuer, client=client, retry_delays=retry_delays
            )
        except SourceFailure as exc:
            collected.errors.append(exc.error)
            log.warning("proventos %s: %s", issuer, exc.error.message)
            consecutive += 1
            if consecutive >= MAX_CONSECUTIVE_FAILURES:
                collected.skipped = len(wanted) - position - 1
                log.warning(
                    "proventos: %d falhas seguidas; desisto dos %d emissor(es) restantes",
                    consecutive,
                    collected.skipped,
                )
                break
            continue
        consecutive = 0
        collected.rows.extend(payload_rows)
        collected.unknown.update(labels)
        collected.unknown_factor += factor_gap
        time.sleep(CALL_INTERVAL_SECONDS)
    return collected


def finalize_corporate_actions(collected: CACollected, data_dir: Path) -> CAResult:
    """Fase local: resolve ISIN/`ex_date` pelo lake (já reescrito), faz merge e grava."""
    rows = collected.rows
    errors = collected.errors
    unknown = collected.unknown
    unknown_factor = collected.unknown_factor
    wanted_count = collected.issuers

    if not rows and errors:
        return CAResult(
            errors=tuple(errors),
            issuers=wanted_count,
            unknown_labels=dict(unknown),
            unknown_factor_convention=unknown_factor,
            skipped=collected.skipped,
        )

    isin_map = _isin_map(data_dir)
    sessions = _lake_sessions(data_dir)
    resolved: list[CARow] = []
    unmapped = 0
    for row in rows:
        ticker = isin_map.get(row.isin)
        if ticker is None:
            unmapped += 1
        resolved.append(
            CARow(
                isin=row.isin,
                ticker=ticker,
                kind=row.kind,
                label_raw=row.label_raw,
                approved_on=row.approved_on,
                last_date_prior=row.last_date_prior,
                ex_date=_first_session_after(sessions, row.last_date_prior),
                amount_brl=row.amount_brl,
                price_factor=row.price_factor,
                source=row.source,
                first_seen_at=row.first_seen_at,
                last_seen_at=row.last_seen_at,
            )
        )

    merged = merge_corporate_actions(resolved, data_dir)
    return CAResult(
        rows=tuple(merged),
        errors=tuple(errors),
        issuers=wanted_count,
        unknown_labels=dict(unknown),
        isin_unmapped=unmapped,
        unknown_factor_convention=unknown_factor,
        path=Path(data_dir) / TABLE_DIR / PART_FILE,
        skipped=collected.skipped,
    )


def merge_corporate_actions(new_rows: list[CARow], data_dir: Path) -> list[CARow]:
    """Merge pela chave natural; nunca apaga linha (§3.2).

    `first_seen_at` do evento já gravado é preservado; `last_seen_at` recebe o
    valor novo. Linha que some da fonte continua na tabela (com o `last_seen_at`
    antigo) — é o que torna a série ajustada de sessões antigas reprodutível.
    """
    existing = read_corporate_actions(data_dir)
    merged: dict[tuple, CARow] = {_key(row): row for row in existing}
    for row in new_rows:
        key = _key(row)
        previous = merged.get(key)
        if previous is not None:
            row = CARow(
                isin=row.isin,
                ticker=row.ticker or previous.ticker,
                kind=row.kind,
                label_raw=row.label_raw,
                approved_on=row.approved_on or previous.approved_on,
                last_date_prior=row.last_date_prior or previous.last_date_prior,
                ex_date=row.ex_date or previous.ex_date,
                amount_brl=row.amount_brl,
                price_factor=row.price_factor,
                source=row.source,
                first_seen_at=previous.first_seen_at or row.first_seen_at,
                last_seen_at=row.last_seen_at,
            )
        merged[key] = row
    rows = sorted(
        merged.values(),
        key=lambda r: (
            r.isin,
            r.kind,
            r.last_date_prior or date.min,
            r.amount_brl or 0.0,
            r.price_factor or 0.0,
        ),
    )
    _write(rows, data_dir)
    return rows


def read_corporate_actions(data_dir: Path) -> list[CARow]:
    """Lê a tabela declarada; ausente devolve lista vazia (não é erro)."""
    path = Path(data_dir) / TABLE_DIR / PART_FILE
    if not path.is_file():
        return []
    table = pq.read_table(path)
    rows: list[CARow] = []
    for item in table.to_pylist():
        rows.append(
            CARow(
                isin=str(item["isin"]),
                ticker=item.get("ticker"),
                kind=str(item["kind"]),
                label_raw=str(item["label_raw"]),
                approved_on=item.get("approved_on"),
                last_date_prior=item.get("last_date_prior"),
                ex_date=item.get("ex_date"),
                amount_brl=item.get("amount_brl"),
                price_factor=item.get("price_factor"),
                source=str(item["source"]),
                first_seen_at=str(item["first_seen_at"]),
                last_seen_at=str(item["last_seen_at"]),
            )
        )
    return rows


def _fetch_one(
    issuer: str, *, client: httpx.Client, retry_delays: tuple[float, ...]
) -> tuple[list[CARow], dict[str, int], int]:
    payload = base64.b64encode(
        json.dumps(
            {"issuingCompany": issuer, "language": "pt-br"},
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).decode("ascii")
    url = B3_LISTED_URL.format(payload=payload)
    attempts = 1 + len(retry_delays)
    last_error: SourceError | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = client.get(url, headers=_HEADERS)
        except httpx.HTTPError as exc:
            last_error = SourceError(
                code="source_unavailable",
                message=f"{issuer}: falha de rede ({type(exc).__name__}: {exc})",
                hint=_HINT_NETWORK,
            )
        else:
            if response.status_code == 200:
                try:
                    return parse_listed_supplement(response.json(), issuer=issuer)
                except ValueError as exc:
                    raise SourceFailure(
                        SourceError(
                            code="source_unavailable",
                            message=f"{issuer}: resposta da B3 não é JSON ({exc})",
                            hint="o endpoint pode ter mudado; guarde o bruto",
                        )
                    ) from exc
            last_error = SourceError(
                code="source_unavailable",
                message=f"{issuer}: HTTP {response.status_code} na lista da B3",
                hint=_HINT_NETWORK,
            )
        if attempt < attempts:
            delay = float(retry_delays[attempt - 1])
            log.warning(
                "proventos %s: tentativa %d/%d falhou (%s); nova em %.0fs",
                issuer,
                attempt,
                attempts,
                last_error.message if last_error else "?",
                delay,
            )
            time.sleep(delay)
    raise SourceFailure(
        last_error
        or SourceError(
            code="source_unavailable",
            message=f"{issuer}: sem resposta da lista da B3",
            hint=_HINT_NETWORK,
        )
    )


def _isin_map(data_dir: Path) -> dict[str, str]:
    paths = _raw_paths(data_dir)
    if not paths:
        return {}
    con = duckdb.connect()
    try:
        rows = con.execute(
            "SELECT DISTINCT isin_underlying, ticker FROM read_parquet(?) "
            "WHERE tpmerc IN ('010', '020') AND isin_underlying IS NOT NULL "
            "ORDER BY isin_underlying, ticker",
            [list(map(str, paths))],
        ).fetchall()
    finally:
        con.close()
    mapping: dict[str, str] = {}
    for isin, ticker in rows:
        mapping.setdefault(str(isin), str(ticker))
    return mapping


def _lake_sessions(data_dir: Path) -> list[date]:
    paths = _raw_paths(data_dir)
    if not paths:
        return []
    con = duckdb.connect()
    try:
        rows = con.execute(
            "SELECT DISTINCT refdate FROM read_parquet(?) ORDER BY 1",
            [list(map(str, paths))],
        ).fetchall()
    finally:
        con.close()
    return [row[0] for row in rows]


def _raw_paths(data_dir: Path) -> list[Path]:
    return sorted((Path(data_dir) / "raw_cotahist").glob("year=*/part-0.parquet"))


def _write(rows: list[CARow], data_dir: Path) -> None:
    target = Path(data_dir) / TABLE_DIR / PART_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    table = pa.Table.from_pylist(
        [
            {
                "isin": row.isin,
                "ticker": row.ticker,
                "kind": row.kind,
                "label_raw": row.label_raw,
                "approved_on": row.approved_on,
                "last_date_prior": row.last_date_prior,
                "ex_date": row.ex_date,
                "amount_brl": row.amount_brl,
                "price_factor": row.price_factor,
                "source": row.source,
                "first_seen_at": row.first_seen_at,
                "last_seen_at": row.last_seen_at,
            }
            for row in rows
        ],
        schema=_SCHEMA,
    )
    staging = target.with_name(target.name + f".part-{time.time_ns()}")
    pq.write_table(table, staging, compression="zstd")
    replace_file(staging, target)


def _key(row: CARow) -> tuple:
    return (
        row.isin,
        row.kind,
        row.last_date_prior,
        None if row.amount_brl is None else round(row.amount_brl, 10),
        None if row.price_factor is None else round(row.price_factor, 10),
    )


def _first_session_after(sessions: list[date], day: date | None) -> date | None:
    if day is None or not sessions or day < sessions[0]:
        return None
    for session in sessions:
        if session > day:
            return session
    return None


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _date(value: object) -> date | None:
    text = _text(value)
    if not text:
        return None
    try:
        return datetime.strptime(text, "%d/%m/%Y").date()
    except ValueError:
        return None


def _number(value: object) -> float | None:
    text = _text(value)
    if not text:
        return None
    normalized = text.replace(".", "").replace(",", ".")
    try:
        return float(normalized)
    except ValueError:
        return None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


__all__ = [
    "CAResult",
    "CARow",
    "CASH_KINDS",
    "LABEL_KIND",
    "UNKNOWN_FACTOR_LABELS",
    "fetch_corporate_actions",
    "merge_corporate_actions",
    "parse_listed_supplement",
    "read_corporate_actions",
]
