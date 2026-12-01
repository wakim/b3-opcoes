"""PTAX venda (SGS 1 do BCB) para o contexto do papel (F15.12, contrato §3.4).

Uma chamada para o intervalo inteiro, no formato do `selic.py`:

```
GET https://api.bcb.gov.br/dados/serie/bcdata.sgs.1/dados
    ?formato=json&dataInicial=DD/MM/AAAA&dataFinal=DD/MM/AAAA
```

Medições do F15.0 (01/12/2026):

- o SGS devolve `[{"data": "DD/MM/AAAA", "valor": "5.5501"}]`, em R$/US$;
- **sem `dataInicial`/`dataFinal` ou com intervalo > ~10 anos responde HTTP 406**
  (brutos `ptax-sem_datas.json` e `ptax-mais_de_10_anos.json`); o chamador pede
  janelas curtas e trata 406 como `SourceFailure`, nunca como zero;
- PTAX só publica em dia útil: sessão sem ponto usa o **último valor anterior**
  (mesma convenção da Selic), e a linha é gravada com `refdate` da sessão;
- falha de rede/HTTP ganha retry; erro de disco é `storage_error`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import httpx

from b3o.ingest.errors import SourceError, SourceFailure
from b3o.ingest.fetch import BROWSER_UA
from b3o.store.stock import write_fx

log = logging.getLogger(__name__)

SGS_PTAX_URL = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.1/dados"
SOURCE_PTAX = "sgs_1"
SERIES_PTAX = "ptax_sell"
DEFAULT_RETRY_DELAYS = (2.0, 5.0)
MAX_WINDOW_DAYS = 3650
"""O SGS recusa (> 10 anos) com 406; pedir em blocos evita a resposta vazia."""

_HINT_NETWORK = (
    "confira rede/DNS do container e tente de novo; a série 1 do SGS é pública e "
    "sem token, e o endpoint exige User-Agent de browser"
)
_HINT_RANGE = (
    "o SGS exige dataInicial e dataFinal e recusa intervalos acima de ~10 anos com "
    "HTTP 406; peça janelas curtas (o `fx` cobre o lake inteiro em blocos)"
)


@dataclass(frozen=True, slots=True)
class FxResult:
    """Resumo de uma coleta de PTAX."""

    rows: int = 0
    first: date | None = None
    last: date | None = None
    points: int = 0
    path: Path | None = None
    errors: tuple[SourceError, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return not self.errors


def fetch_fx(
    sessions: Sequence[date],
    *,
    client: httpx.Client,
    data_dir: Path,
    retry_delays: Sequence[float] = DEFAULT_RETRY_DELAYS,
) -> FxResult:
    """Baixa a PTAX venda do intervalo e grava uma linha por sessão do lake.

    `sessions` são as sessões do lake que precisam de câmbio. O valor de uma
    sessão sem ponto é o último anterior (PTAX não publica em fim de semana /
    feriado); sessão antes do primeiro ponto da série é falha explícita.
    """
    wanted = sorted(set(sessions))
    if not wanted:
        return FxResult()
    first, last = wanted[0], wanted[-1]
    if (last - first).days > MAX_WINDOW_DAYS:
        raise SourceFailure(
            SourceError(
                code="bad_request",
                message=(
                    f"intervalo de PTAX de {first} a {last} passa de ~10 anos; "
                    "chame em blocos"
                ),
                hint=_HINT_RANGE,
            )
        )
    points = _fetch_points(client, first, last, retry_delays=retry_delays)
    by_date = dict(points)
    rows: list[dict[str, object]] = []
    current: float | None = None
    for day in wanted:
        value = by_date.get(day, current)
        if value is None:
            raise SourceFailure(
                SourceError(
                    code="source_unavailable",
                    message=(
                        f"sem PTAX até {day.isoformat()}: o primeiro ponto do intervalo "
                        f"é {points[0][0].isoformat()}"
                    ),
                    hint=(
                        "a série 1 começa em 1984; uma sessão antes do primeiro ponto é "
                        "erro de calendário — confira `dataInicial`"
                    ),
                )
            )
        current = value
        rows.append(
            {
                "refdate": day,
                "series": SERIES_PTAX,
                "value": value,
                "source": SOURCE_PTAX,
            }
        )
    try:
        write = write_fx(rows, data_dir, refdates_replaced=wanted)
    except SourceFailure:
        raise
    except OSError as exc:  # pragma: no cover - o writer já converte em SourceFailure
        raise SourceFailure(
            SourceError(
                code="storage_error",
                message=f"fx não gravado: {exc}",
                hint="confira espaço/permissão do volume de dados (B3_DATA_DIR, /data)",
            )
        ) from exc
    return FxResult(
        rows=len(rows),
        first=wanted[0],
        last=wanted[-1],
        points=len(points),
        path=Path(str(write.get("path"))) if write.get("path") else None,
    )


def _fetch_points(
    client: httpx.Client,
    start: date,
    end: date,
    *,
    retry_delays: Sequence[float],
) -> list[tuple[date, float]]:
    params = {
        "formato": "json",
        "dataInicial": start.strftime("%d/%m/%Y"),
        "dataFinal": end.strftime("%d/%m/%Y"),
    }
    attempts = 1 + len(retry_delays)
    last_error: SourceError | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = client.get(
                SGS_PTAX_URL,
                params=params,
                headers={"User-Agent": BROWSER_UA, "Accept": "*/*"},
            )
            if response.status_code == 406:
                raise SourceFailure(
                    SourceError(
                        code="source_unavailable",
                        message="SGS 1 respondeu 406 (intervalo/datas recusados)",
                        hint=_HINT_RANGE,
                    )
                )
            if response.status_code >= 400:
                raise SourceFailure(
                    SourceError(
                        code="source_unavailable",
                        message=(
                            f"HTTP {response.status_code} no SGS 1 "
                            f"({start.isoformat()}…{end.isoformat()})"
                        ),
                        hint=_HINT_NETWORK,
                    )
                )
            return _parse(response)
        except (httpx.HTTPError, SourceFailure) as exc:
            last_error = (
                exc.error
                if isinstance(exc, SourceFailure)
                else SourceError(
                    code="source_unavailable",
                    message=f"falha de rede no SGS 1: {type(exc).__name__}: {exc}",
                    hint=_HINT_NETWORK,
                )
            )
            if attempt >= attempts:
                break
            delay = float(retry_delays[attempt - 1])
            log.warning(
                "SGS 1: tentativa %d/%d falhou (%s); nova em %.0fs",
                attempt,
                attempts,
                last_error.message,
                delay,
            )
            time.sleep(delay)
    raise SourceFailure(
        last_error
        or SourceError(
            code="source_unavailable",
            message="SGS 1 sem resposta",
            hint=_HINT_NETWORK,
        )
    )


def _parse(response: httpx.Response) -> list[tuple[date, float]]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise SourceFailure(
            SourceError(
                code="source_unavailable",
                message=f"resposta do SGS 1 não é JSON: {exc}",
                hint="confira https://api.bcb.gov.br/dados/serie/bcdata.sgs.1/dados",
            )
        ) from exc
    if not isinstance(payload, list):
        raise SourceFailure(
            SourceError(
                code="source_unavailable",
                message=f"SGS 1 devolveu {type(payload).__name__}, esperado lista",
                hint="o endpoint do BCB mudou de forma; guarde o bruto",
            )
        )
    points: list[tuple[date, float]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        try:
            when = datetime.strptime(str(item.get("data", "")), "%d/%m/%Y").date()
            # O SGS usa PONTO decimal ("5.5501") — não é o CSV brasileiro do BDI.
            raw = str(item.get("valor", "")).strip()
            value = float(raw.replace(",", "."))
        except ValueError:
            continue
        points.append((when, value))
    if not points:
        raise SourceFailure(
            SourceError(
                code="source_unavailable",
                message="SGS 1 sem nenhum ponto no intervalo",
                hint=_HINT_RANGE,
            )
        )
    return sorted(points)


__all__ = ["FxResult", "SERIES_PTAX", "SOURCE_PTAX", "fetch_fx"]
