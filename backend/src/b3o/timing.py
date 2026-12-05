"""Instrumentação do `prepare`: duração por estágio e tempo/tentativas por fonte HTTP.

Diagnóstico puro (vai para o `prepare_state.json`); nada aqui decide dado. O
relógio é `time.perf_counter` — duração, nunca data de referência (P-C).

- `StageClock.mark(nome, ok=...)` fecha o estágio que começou na marca anterior:
  os estágios do `run_prepare` são sequenciais, então uma marca por estágio basta
  e não obriga a reindentar o pipeline.
- `TimingTransport` embrulha o transporte do `httpx.Client` e conta cada
  requisição (cada retry dos módulos é uma requisição nova) por fonte, incluindo
  o tempo de leitura do corpo — o export do BDI passa a maior parte do tempo no
  stream, depois que `handle_request` já devolveu os cabeçalhos.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

_HOST_LABELS = {
    "bvmf.bmfbovespa.com.br": "cotahist",
    "sistemaswebb3-derivativos.b3.com.br": "rates_di",
    "sistemaswebb3-listados.b3.com.br": "b3_listados",
    "dados.cvm.gov.br": "cvm",
    "api.bcb.gov.br": "bcb_sgs",
    "servicodados.ibge.gov.br": "ibge",
    "www.federalreserve.gov": "fed",
}


def source_label(request: httpx.Request) -> str:
    """Fonte de uma requisição: host conhecido ou `host/1º segmento`; BDI por tabela.

    O BDI concentra OI, negócios e aluguel no mesmo endpoint: a tabela vem no
    `Name` do corpo (export CSV) ou no caminho (`/bdi/table/{Name}/...`).
    """
    parts = urlsplit(str(request.url))
    host = parts.hostname or "?"
    segments = [segment for segment in parts.path.split("/") if segment]
    if host == "arquivos.b3.com.br" and segments[:1] == ["bdi"]:
        name = None
        if request.method == "POST":
            try:
                body = json.loads(request.content or b"{}")
            except (ValueError, httpx.RequestNotRead):
                body = None
            if isinstance(body, dict) and isinstance(body.get("Name"), str):
                name = body["Name"]
        if name is None and len(segments) >= 3 and segments[1] == "table":
            name = segments[2]
        if name is None and len(segments) >= 2:
            name = segments[1]
        return f"bdi:{name}"
    if host == "sistemaswebb3-listados.b3.com.br" and len(segments) >= 3:
        return f"b3_listados:{segments[2]}"
    label = _HOST_LABELS.get(host)
    if label is not None:
        return label
    return f"{host}/{segments[0]}" if segments else host


@dataclass(slots=True)
class _SourceStats:
    requests: int = 0
    errors: int = 0
    seconds: float = 0.0
    max_seconds: float = 0.0
    statuses: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "requests": self.requests,
            "errors": self.errors,
            "seconds": round(self.seconds, 2),
            "max_seconds": round(self.max_seconds, 2),
            "statuses": dict(sorted(self.statuses.items())),
        }


class _TimedStream(httpx.SyncByteStream):
    """Stream do corpo: soma o tempo de leitura e respeita o prazo da fonte."""

    def __init__(
        self,
        inner: httpx.SyncByteStream,
        finish: Callable[[str | None], None],
        deadline: float | None,
        request: httpx.Request,
    ) -> None:
        self._inner = inner
        self._finish = finish
        self._deadline = deadline
        self._request = request
        self._done = False

    def __iter__(self) -> Iterator[bytes]:
        try:
            for chunk in self._inner:
                if self._deadline is not None and time.monotonic() > self._deadline:
                    raise httpx.ReadTimeout(
                        "prazo total da fonte esgotado durante a leitura do corpo",
                        request=self._request,
                    )
                yield chunk
        except Exception as exc:
            self._close(type(exc).__name__)
            raise

    def close(self) -> None:
        try:
            self._inner.close()
        finally:
            self._close(None)

    def _close(self, error: str | None) -> None:
        if not self._done:
            self._done = True
            self._finish(error)


_HOST_SLOTS: dict[tuple[str, int], threading.BoundedSemaphore] = {}
_HOST_SLOTS_LOCK = threading.Lock()


class TimingTransport(httpx.BaseTransport):
    """Transporte do `prepare` (thread-safe): mede, limita por host e impõe prazo.

    - `per_host` conexões simultâneas por host **no processo** (os semáforos são
      compartilhados entre clients): as fontes paralelas da B3 (OI, negócios,
      aluguel, proventos) não abrem mais que isso no mesmo servidor. O
      slot só volta quando o corpo foi lido/fechado (o export é streaming).
    - `deadline(segundos)` vale para a thread corrente: cada requisição tem o
      timeout cortado ao que sobra do prazo, e requisição depois do prazo falha na
      hora com `ReadTimeout` (o módulo da fonte trata como falha de rede, como sempre).
    """

    def __init__(self, inner: httpx.BaseTransport, *, per_host: int = 2) -> None:
        self._inner = inner
        self._lock = threading.Lock()
        self._stats: dict[str, _SourceStats] = {}
        self._per_host = per_host
        self._local = threading.local()

    @contextmanager
    def deadline(self, seconds: float) -> Iterator[None]:
        """Prazo total (parede) para as requisições desta thread dentro do bloco."""
        previous = getattr(self._local, "deadline", None)
        self._local.deadline = time.monotonic() + seconds
        try:
            yield
        finally:
            self._local.deadline = previous

    def _slot(self, host: str) -> threading.BoundedSemaphore:
        # O limite é do PROCESSO, não do client: a coleta de proventos tem client
        # próprio e pode atravessar o ciclo seguinte do watch (que abre outro).
        key = (host, self._per_host)
        with _HOST_SLOTS_LOCK:
            slot = _HOST_SLOTS.get(key)
            if slot is None:
                slot = _HOST_SLOTS[key] = threading.BoundedSemaphore(self._per_host)
            return slot

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        label = source_label(request)
        started = time.perf_counter()
        deadline: float | None = getattr(self._local, "deadline", None)
        slot = self._slot(request.url.host)
        if deadline is not None:
            remaining = deadline - time.monotonic()
            acquired = remaining > 0 and slot.acquire(timeout=remaining)
            remaining = deadline - time.monotonic()
            if not acquired or remaining <= 0:
                if acquired:
                    slot.release()
                self._record(label, started, "DeadlineExceeded")
                raise httpx.ReadTimeout(
                    f"prazo total da fonte esgotado antes de {label}", request=request
                )
            timeout = dict(request.extensions.get("timeout") or {})
            request.extensions["timeout"] = {
                key: remaining if value is None else min(value, remaining)
                for key, value in timeout.items()
            }
        else:
            slot.acquire()
        try:
            response = self._inner.handle_request(request)
        except BaseException as exc:
            slot.release()
            self._record(label, started, type(exc).__name__)
            raise

        status = str(response.status_code)
        released = threading.Event()

        def finish(error: str | None) -> None:
            if not released.is_set():
                released.set()
                slot.release()
            self._record(label, started, error or status, error=error is not None)

        stream = response.stream
        # Corpo já materializado (ex.: `MockTransport` com `content=`/`json=`): o
        # httpx não itera nem fecha o stream, então o tempo acaba aqui.
        materialized = getattr(response, "_content", None) is not None
        if isinstance(stream, httpx.SyncByteStream) and not materialized:
            response.stream = _TimedStream(stream, finish, deadline, request)
        else:
            finish(None)
        return response

    def close(self) -> None:
        self._inner.close()

    def _record(
        self, label: str, started: float, outcome: str, *, error: bool | None = None
    ) -> None:
        elapsed = time.perf_counter() - started
        failed = error if error is not None else not outcome.isdigit()
        with self._lock:
            stats = self._stats.setdefault(label, _SourceStats())
            stats.requests += 1
            stats.errors += int(failed)
            stats.seconds += elapsed
            stats.max_seconds = max(stats.max_seconds, elapsed)
            stats.statuses[outcome] = stats.statuses.get(outcome, 0) + 1

    def snapshot(self) -> dict[str, dict[str, object]]:
        """`{fonte: {requests, errors, seconds, max_seconds, statuses}}`."""
        with self._lock:
            return {label: stats.to_dict() for label, stats in sorted(self._stats.items())}


def source_deadline(client: httpx.Client, seconds: float) -> AbstractContextManager[None]:
    """Prazo total de uma fonte na thread corrente (no-op sem `TimingTransport`)."""
    transport = getattr(client, "_transport", None)
    if isinstance(transport, TimingTransport):
        return transport.deadline(seconds)
    return nullcontext()


def http_stats(client: httpx.Client) -> dict[str, dict[str, object]] | None:
    """Estatística do client se ele foi construído com `TimingTransport`."""
    transport = getattr(client, "_transport", None)
    return transport.snapshot() if isinstance(transport, TimingTransport) else None


class StageClock:
    """Duração por estágio sequencial: cada `mark` fecha o trecho desde a anterior."""

    def __init__(self) -> None:
        self._last = time.perf_counter()
        self.stages: list[dict[str, object]] = []

    def mark(self, stage: str, *, ok: bool | None = True, note: str | None = None) -> None:
        now = time.perf_counter()
        entry: dict[str, object] = {
            "stage": stage,
            "seconds": round(now - self._last, 2),
            "outcome": "ok" if ok else ("skipped" if ok is None else "failed"),
        }
        if note:
            entry["note"] = note
        self.stages.append(entry)
        self._last = now

    def add(self, stage: str, seconds: float, *, ok: bool | None = True, **extra: object) -> None:
        """Registra um estágio com duração própria e recomeça a contagem da principal."""
        entry: dict[str, object] = {
            "stage": stage,
            "seconds": round(seconds, 2),
            "outcome": "ok" if ok else ("skipped" if ok is None else "failed"),
        }
        entry.update({key: value for key, value in extra.items() if value is not None})
        self.stages.append(entry)
        self._last = time.perf_counter()

    def job(self, job: object, *, ok: bool | None = True) -> None:
        """Fonte que rodou em paralelo: duração dela, espera da principal e `parallel`."""
        seconds = getattr(job, "seconds", None) or 0.0
        waited = getattr(job, "waited", 0.0)
        self.add(
            str(getattr(job, "name", "?")),
            seconds,
            ok=ok,
            waited=round(waited, 2),
            parallel=True,
        )



def merge_http_stats(
    base: Mapping[str, Mapping[str, Any]] | None,
    extra: Mapping[str, Mapping[str, Any]] | None,
) -> dict[str, dict[str, object]] | None:
    """Soma duas fotos de `http_stats` (clients diferentes do mesmo ciclo).

    A coleta de proventos tem client próprio (atravessa o ciclo); a foto dela é
    somada à do ciclo quando entra no `prepare_state`.
    """
    if not extra:
        return None if base is None else {key: dict(value) for key, value in base.items()}
    merged: dict[str, dict[str, Any]] = {key: dict(value) for key, value in (base or {}).items()}
    for label, stats in extra.items():
        current = merged.get(label)
        if current is None:
            merged[label] = dict(stats)
            continue
        statuses: dict[str, int] = dict(current.get("statuses") or {})
        for code, count in (stats.get("statuses") or {}).items():
            statuses[code] = statuses.get(code, 0) + int(count)
        merged[label] = {
            "requests": int(current.get("requests") or 0) + int(stats.get("requests") or 0),
            "errors": int(current.get("errors") or 0) + int(stats.get("errors") or 0),
            "seconds": round(
                float(current.get("seconds") or 0.0) + float(stats.get("seconds") or 0.0), 2
            ),
            "max_seconds": max(
                float(current.get("max_seconds") or 0.0), float(stats.get("max_seconds") or 0.0)
            ),
            "statuses": dict(sorted(statuses.items())),
        }
    return dict(sorted(merged.items()))
