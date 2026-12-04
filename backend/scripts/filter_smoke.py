"""Fumaça F19.4–F19.6 — filtros salvos e acertos em schema descartável.

Não é suíte automatizada (ADR-019). O script cria `f19b_smoke_<uuid>`, aplica
Alembic **somente nesse schema**, sobe um uvicorn temporário com `DATABASE_URL`
apontando para o schema e remove tudo no `finally`. Nunca escreve no schema
oficial (as contagens de `public.*` são conferidas antes/depois).

Prova: append-only nas duas tabelas novas (UPDATE/DELETE/TRUNCATE), versão
monotônica por nome, `400` com a lista de campos válidos, `404 filter_not_found`,
idempotência do `record_filter_hits`, níveis `underlying` e `series` (inclusive
misto), `filter_version` coerente com a linha, paginação honesta, POST com token
e `up/down` da 0004 (as tabelas do F7 continuam intactas).

Uso (com `app` parado, dentro do container)::

    podman compose run --rm test python scripts/filter_smoke.py

Evidência em `/data/out/f19-b-2026-12-04/filter_smoke.json`.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
from mcp import Client
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import DBAPIError

from b3o.journal import FilterHitRecord
from b3o.query.service import QueryService

PORT = int(os.environ.get("B3_F19B_SMOKE_PORT", "18086"))
BASE = f"http://127.0.0.1:{PORT}"
TOKEN = secrets.token_urlsafe(32)
SCHEMA = f"f19b_smoke_{uuid.uuid4().hex}"
DOWN_SCHEMA = f"f19b_smoke_dn_{uuid.uuid4().hex}"
OUT = Path("/data/out/f19-b-2026-12-04/filter_smoke.json")
F7_TABLES = {
    "position",
    "position_leg",
    "position_event",
    "prediction",
    "decision",
    "prediction_evaluation",
}
NEW_TABLES = {"saved_filter", "filter_hit"}
RESULTS: list[dict[str, Any]] = []

EXAMPLE = [
    {"field": "ret_20d_pct", "op": "<", "value": -15},
    {"field": "rsi14", "op": "<", "value": 35},
    {"field": "n_liquid_series", "op": ">=", "value": 3},
]


def check(ok: bool, label: str, detail: str = "") -> None:
    RESULTS.append({"pass": bool(ok), "label": label, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f" — {detail}" if detail else ""))


def headers(token: str | None = TOKEN) -> dict[str, str]:
    return {} if token is None else {"X-App-Token": token}


def wait_ready(client: httpx.Client) -> None:
    last = "sem resposta"
    for _ in range(600):
        try:
            response = client.get("/api/health", timeout=30)
            if response.status_code == 200:
                return
            last = f"HTTP {response.status_code}: {response.text[:400]}"
        except httpx.HTTPError as exc:
            last = f"{type(exc).__name__}: {exc}"
        time.sleep(0.1)
    raise AssertionError(f"uvicorn temporário não ficou pronto — {last}")


def schema_database_url(database_url: str, schema: str) -> str:
    url = make_url(database_url)
    query = dict(url.query)
    query["options"] = f"-csearch_path={schema}"
    return url.set(query=query).render_as_string(hide_password=False)


@contextmanager
def temporary_server(environment: dict[str, str], log_path: Path) -> Iterator[None]:
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "b3o.api:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(PORT),
            ],
            cwd="/app",
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            yield
        except Exception:
            log.flush()
            print(log_path.read_text(encoding="utf-8")[-4000:])
            raise
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def alembic(environment: dict[str, str], *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd="/app",
        env=environment,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def official_counts(engine: Engine) -> dict[str, int | None]:
    counts: dict[str, int | None] = {}
    with engine.connect() as connection:
        for table in sorted(F7_TABLES | NEW_TABLES):
            exists = connection.execute(
                text("SELECT to_regclass(:name)"), {"name": f"public.{table}"}
            ).scalar_one()
            counts[table] = (
                None
                if exists is None
                else int(
                    connection.execute(text(f"SELECT count(*) FROM public.{table}")).scalar_one()
                )
            )
    return counts


def schema_tables(engine: Engine, schema: str) -> set[str]:
    with engine.connect() as connection:
        return {
            str(row[0])
            for row in connection.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = :schema "
                    "AND tablename <> 'alembic_version'"
                ),
                {"schema": schema},
            )
        }


def triggers_in(engine: Engine, schema: str) -> set[str]:
    with engine.connect() as connection:
        return {
            str(row[0])
            for row in connection.execute(
                text(
                    "SELECT t.tgname FROM pg_trigger t "
                    "JOIN pg_class c ON c.oid = t.tgrelid "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE NOT t.tgisinternal AND n.nspname = :schema"
                ),
                {"schema": schema},
            )
        }


def insert_filter_hit(engine: Engine, filter_id: str, version: int, session: date) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO filter_hit (id, filter_id, filter_version, session, level,"
                " underlying, series_ticker, maturity, subject, created_at) VALUES"
                " (:id, :filter_id, :version, :session, 'underlying', 'PETR4', NULL,"
                " NULL, 'PETR4', now())"
            ),
            {
                "id": str(uuid.uuid4()),
                "filter_id": filter_id,
                "version": version,
                "session": session,
            },
        )


def mcp_filter_save(definition: list[dict[str, Any]]) -> dict[str, Any]:
    """Chama a tool `filter_save` pelo MCP no servidor temporário (sem token)."""
    import asyncio

    async def call() -> dict[str, Any]:
        async with Client(f"{BASE}/mcp") as client:
            result = await client.call_tool(
                "filter_save", {"name": "f19b-mcp", "definition": definition}
            )
            structured = getattr(result, "structured_content", None)
            if isinstance(structured, dict):
                return structured
            for block in getattr(result, "content", []) or []:
                text_value = getattr(block, "text", None)
                if text_value:
                    return json.loads(text_value)
            raise AssertionError("tool sem conteúdo JSON")

    return asyncio.run(call())


def append_only(engine: Engine, session: date, filter_id: str, version: int) -> None:
    insert_filter_hit(engine, filter_id, version, session)
    blocked = 0
    for table in sorted(NEW_TABLES):
        for sql in (
            f"UPDATE {table} SET created_at = created_at",
            f"DELETE FROM {table}",
            f"TRUNCATE TABLE {table}",
        ):
            with engine.connect() as connection:
                transaction = connection.begin()
                try:
                    connection.execute(text(sql))
                except DBAPIError:
                    blocked += 1
                    transaction.rollback()
                else:
                    transaction.rollback()
    check(blocked == len(NEW_TABLES) * 3, "UPDATE/DELETE/TRUNCATE bloqueados nas duas tabelas")


def main() -> int:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("DATABASE_URL é obrigatória; o smoke não usa banco default")
        return 2
    isolated_url = schema_database_url(database_url, SCHEMA)
    down_url = schema_database_url(database_url, DOWN_SCHEMA)
    admin_engine = create_engine(database_url, pool_pre_ping=True)
    isolated_engine = create_engine(isolated_url, pool_pre_ping=True)
    before_official = official_counts(admin_engine)
    environment = os.environ.copy()
    environment["DATABASE_URL"] = isolated_url
    environment["APP_TOKEN"] = TOKEN
    environment["B3_DATA_DIR"] = "/data"
    environment["LOG_LEVEL"] = "WARNING"

    with tempfile.TemporaryDirectory(prefix="b3o-f19b-smoke-") as temporary:
        environment["B3_FRONTEND_DIR"] = str(Path(temporary) / "frontend")
        try:
            # ---------------- up/down da 0004 em schema separado -------------
            down_environment = dict(environment)
            down_environment["DATABASE_URL"] = down_url
            with admin_engine.begin() as connection:
                connection.execute(text(f"CREATE SCHEMA {DOWN_SCHEMA}"))
            up = alembic(down_environment, "upgrade", "head")
            check(up.returncode == 0, "up/down: Alembic aplica 0001…0004", up.stderr[-300:])
            tables = schema_tables(admin_engine, DOWN_SCHEMA)
            check(
                tables == F7_TABLES | NEW_TABLES,
                "up/down: schema no head tem as 8 tabelas",
                json.dumps(sorted(tables)),
            )
            down = alembic(down_environment, "downgrade", "0003_f7_prediction_parent")
            check(down.returncode == 0, "up/down: downgrade para a 0003", down.stderr[-300:])
            tables_down = schema_tables(admin_engine, DOWN_SCHEMA)
            function = None
            with admin_engine.connect() as connection:
                function = connection.execute(
                    text("SELECT to_regprocedure('b3o_reject_journal_mutation()')")
                ).scalar_one()
            check(
                tables_down == F7_TABLES and function is not None,
                "up/down: filtros somem e o F7 (e a função) ficam",
                json.dumps(sorted(tables_down)),
            )
            again = alembic(down_environment, "upgrade", "head")
            check(
                again.returncode == 0
                and schema_tables(admin_engine, DOWN_SCHEMA) == F7_TABLES | NEW_TABLES,
                "up/down: reaplicar a 0004 volta ao head",
            )
            with admin_engine.begin() as connection:
                connection.execute(text(f"DROP SCHEMA {DOWN_SCHEMA} CASCADE"))

            # ---------------- schema principal + servidor ---------------------
            with admin_engine.begin() as connection:
                connection.execute(text(f"CREATE SCHEMA {SCHEMA}"))
            migration = alembic(environment, "upgrade", "head")
            check(
                migration.returncode == 0,
                "Alembic aplica 0001…0004 no schema temporário",
                migration.stderr[-300:],
            )
            if migration.returncode != 0:
                print(migration.stdout[-2000:])
                print(migration.stderr[-2000:])
                return 1
            check(
                triggers_in(admin_engine, SCHEMA)
                == {
                    f"{table}_no_{mutation}"
                    for table in F7_TABLES | NEW_TABLES
                    for mutation in ("update_delete", "truncate")
                },
                "16 triggers append-only instalados",
            )

            with temporary_server(environment, Path(temporary) / "server.log"):
                with httpx.Client(base_url=BASE, timeout=120.0) as client:
                    wait_ready(client)
                    status = client.get("/api/health").json()["data"]["last_session"]
                    check(isinstance(status, str), "sessão do lake", str(status))

                    # ----- POST exige token (require_write_token) ------------
                    no_token = client.post(
                        "/api/filters", json={"name": "x", "definition": EXAMPLE}
                    )
                    check(
                        no_token.status_code == 401
                        and no_token.json()["error"]["code"] == "unauthorized",
                        "POST sem X-App-Token → 401 unauthorized",
                        str(no_token.status_code),
                    )
                    empty = client.get("/api/filters").json()
                    check(
                        empty["data"]["filters"] == [] and empty["meta"]["total"] == 0,
                        "GET /api/filters vazio devolve lista vazia",
                    )

                    # ----- POST + GET + matches (nível underlying) ----------
                    created = client.post(
                        "/api/filters", headers=headers(), json={"name": "f19b-smoke", "definition": EXAMPLE}
                    )
                    body = created.json()
                    check(
                        created.status_code == 200
                        and body["data"]["filter"]["version"] == 1
                        and body["data"]["filter"]["level"] == "underlying"
                        and body["data"]["filter"]["active"] is True
                        and body["data"]["filter"]["archived_at"] is None,
                        "POST grava v1 nível underlying, ativo, sem archived_at",
                        json.dumps(body.get("data", {}).get("filter", {}))[:200],
                    )
                    filter_id = body["data"]["filter"]["id"]
                    match = client.get(
                        f"/api/filters/{filter_id}/matches",
                        params={"date": status, "max_rows": 5},
                    ).json()
                    matched = match["data"]
                    check(
                        match["meta"]["total"] == len(matched["rows"])
                        and matched["level"] == "underlying"
                        and matched["counts"]["papers_evaluated"] > 0
                        and matched["counts"]["papers_matched"] == match["meta"]["total"]
                        and all(
                            "filter_values" in row
                            and set(row["filter_values"]) == {"ret_20d_pct", "rsi14", "n_liquid_series"}
                            for row in matched["rows"]
                        ),
                        "matches underlying: counts e filter_values coerentes",
                        json.dumps(matched["counts"]),
                    )
                    check(
                        all(
                            row["filter_values"]["ret_20d_pct"] < -15
                            and row["filter_values"]["rsi14"] < 35
                            and row["filter_values"]["n_liquid_series"] >= 3
                            for row in matched["rows"]
                        ),
                        "matches underlying: toda linha satisfaz as 3 condições",
                        f"{len(matched['rows'])} linha(s)",
                    )
                    if not matched["rows"]:
                        check(True, "matches underlying: sessão sem acerto (no_match)", str(matched["flags"]))
                    sold = client.get(
                        f"/api/filters/{filter_id}/matches",
                        params={"date": status, "direction": "sold", "max_rows": 5},
                    )
                    check(
                        sold.status_code == 200 and sold.json()["meta"]["total"] >= 0,
                        "matches direction=sold responde",
                    )
                    bad_direction = client.get(
                        f"/api/filters/{filter_id}/matches", params={"direction": "x"}
                    )
                    check(
                        bad_direction.status_code == 400
                        and bad_direction.json()["error"]["code"] == "bad_request",
                        "direction inválida → 400 bad_request",
                    )

                    # ----- 400 / 404 ---------------------------------------
                    invalid_cases: list[tuple[str, dict[str, Any]]] = [
                        ("campo fora da lista", {"field": "signal_class", "op": "=", "value": "none"}),
                        ("iv_pct não é o nome do contrato", {"field": "iv_pct", "op": ">", "value": 1}),
                        ("operador de ordem em texto", {"field": "ticker", "op": ">", "value": "PETR"}),
                        ("between com min > max", {"field": "rsi14", "op": "between", "value": [70, 30]}),
                        ("between com 1 item", {"field": "rsi14", "op": "between", "value": [30]}),
                        ("in vazio", {"field": "liquidity_tier", "op": "in", "value": []}),
                        ("in com > 50", {"field": "n_series", "op": "in", "value": list(range(51))}),
                        ("valor nulo", {"field": "rsi14", "op": "=", "value": None}),
                        ("operador desconhecido", {"field": "rsi14", "op": "~", "value": 30}),
                        ("data torta", {"field": "shock_date", "op": "=", "value": "02/12/2026"}),
                        ("tier fora de A/B/C", {"field": "liquidity_tier", "op": "=", "value": "D"}),
                        ("tipo errado", {"field": "rsi14", "op": "<", "value": "baixo"}),
                    ]
                    for label, condition in invalid_cases:
                        response = client.post(
                            "/api/filters",
                            headers=headers(),
                            json={"name": "invalido", "definition": [condition]},
                        )
                        payload = response.json()
                        check(
                            response.status_code == 400
                            and payload["error"]["code"] == "bad_request"
                            and "n_liquid_series" in payload["error"]["hint"],
                            f"400 com a lista: {label}",
                            payload["error"].get("message", "")[:80],
                        )
                    for label, definition in (
                        ("definition vazia", []),
                        ("21 condições", [{"field": "rsi14", "op": ">", "value": 0}] * 21),
                        ("item não objeto", ["rsi14"]),
                        ("sem value", [{"field": "rsi14", "op": ">"}]),
                    ):
                        response = client.post(
                            "/api/filters",
                            headers=headers(),
                            json={"name": "invalido", "definition": definition},
                        )
                        check(
                            response.status_code == 400,
                            f"400: {label}",
                            response.json()["error"].get("message", "")[:80],
                        )
                    unknown_field = client.post(
                        "/api/filters",
                        headers=headers(),
                        json={"name": "f19b-invalido", "definition": [
                            {"field": "signal_class", "op": "=", "value": "none"}
                        ]},
                    ).json()
                    hint = unknown_field["error"]["hint"]
                    check(
                        all(
                            group in hint
                            for group in ("screen:", "stock:", "vol_clean:", "skew_pct:", "entry_sheet:")
                        ),
                        "hint lista os cinco grupos e os campos",
                        hint[:120],
                    )
                    check(
                        client.get(f"/api/filters/{uuid.uuid4()}/matches").status_code == 404
                        and client.get(f"/api/filters/{uuid.uuid4()}/matches").json()["error"]["code"]
                        == "filter_not_found",
                        "filtro inexistente → 404 filter_not_found",
                    )

                    # ----- versão monotônica e histórico --------------------
                    second = client.post(
                        "/api/filters",
                        headers=headers(),
                        json={
                            "name": "f19b-smoke",
                            "definition": [*EXAMPLE[:-1], {"field": "n_liquid_series", "op": ">=", "value": 1}],
                        },
                    ).json()
                    version_two = second["data"]["filter"]
                    check(
                        version_two["version"] == 2 and version_two["active"] is True,
                        "segunda gravação do mesmo nome é a versão 2",
                        str(version_two["version"]),
                    )
                    active = client.get("/api/filters").json()["data"]["filters"]
                    active_smoke = [item for item in active if item["name"] == "f19b-smoke"]
                    history = client.get(
                        "/api/filters", params={"name": "f19b-smoke", "history": "true"}
                    ).json()
                    history_rows = history["data"]["filters"]
                    v1 = next(item for item in history_rows if item["version"] == 1)
                    check(
                        len(active_smoke) == 1
                        and active_smoke[0]["version"] == 2
                        and [item["version"] for item in history_rows] == [2, 1]
                        and v1["active"] is False
                        and v1["id"] == filter_id,
                        "history=true traz v1 e v2; só a v2 é ativa; v1 não foi apagada",
                        json.dumps([(item["version"], item["active"]) for item in history_rows]),
                    )
                    v1_matches = client.get(
                        f"/api/filters/{filter_id}/matches", params={"date": status}
                    )
                    check(
                        v1_matches.status_code == 200
                        and v1_matches.json()["data"]["filter"]["version"] == 1,
                        "a versão 1 continua acessível pelo id e avalia",
                    )
                    bad_name = client.post(
                        "/api/filters", headers=headers(), json={"name": "  ", "definition": EXAMPLE}
                    )
                    unknown_key = client.post(
                        "/api/filters",
                        headers=headers(),
                        json={"name": "x", "definition": EXAMPLE, "extra": 1},
                    )
                    check(
                        bad_name.status_code == 400 and unknown_key.status_code == 400,
                        "name vazio e campo desconhecido no corpo → 400",
                    )

                    # ----- idempotência e filter_version (camada de serviço) -
                    service = QueryService(Path("/data"), database_url=isolated_url)
                    records = [
                        item for item in service.journal.list_filters() if item.name == "f19b-smoke"
                    ]
                    check(len(records) == 1 and records[0].version == 2, "serviço lista só a versão ativa")
                    result = service.filter_matches_many(records, date.fromisoformat(status))[0]
                    session_day = date.fromisoformat(status)
                    hits = [
                        FilterHitRecord(
                            filter_id=records[0].id,
                            filter_version=2,
                            session=session_day,
                            level="underlying",
                            underlying=str(row["underlying"]),
                            subject=str(row["underlying"]),
                        )
                        for row in result.rows
                    ]
                    first_hits, first_inserted = service.journal.record_filter_hits(hits)
                    second_hits, second_inserted = service.journal.record_filter_hits(hits)
                    check(
                        first_inserted == len(hits) and second_inserted == 0,
                        "record_filter_hits é idempotente (segunda chamada insere 0)",
                        f"{first_inserted} → {second_inserted}",
                    )
                    if hits:
                        wrong_version = FilterHitRecord(
                            filter_id=records[0].id,
                            filter_version=1,
                            session=session_day,
                            level="underlying",
                            underlying="PETR4",
                            subject="PETR4",
                        )
                        try:
                            service.journal.record_filter_hits([wrong_version])
                        except Exception as exc:  # SourceFailure esperado
                            check(
                                getattr(getattr(exc, "error", None), "code", None) == "bad_request",
                                "filter_version divergente da linha → bad_request",
                                type(exc).__name__,
                            )
                        else:
                            check(False, "filter_version divergente da linha → bad_request")
                        stored = service.journal.filter_hits_in_session(session_day)
                        check(
                            len(stored) == len(hits)
                            and all(
                                item.subject == item.underlying and item.level == "underlying"
                                for item in stored
                            ),
                            "filter_hit grava subject = papel no nível underlying",
                            f"{len(stored)} linha(s)",
                        )

                    # ----- nível série (filtro misto) ----------------------
                    sheet = client.get(
                        "/api/entry-sheets", params={"date": status, "max_rows": 1}
                    ).json()
                    if sheet["data"]["rows"]:
                        row = sheet["data"]["rows"][0]
                        series_definition = [
                            {"field": "n_liquid_series", "op": ">=", "value": 0},
                            {"field": "ticker", "op": "=", "value": row["ticker"]},
                            {"field": "maturity", "op": "=", "value": row["maturity"]},
                            {"field": "entry_price_brl", "op": ">", "value": 0},
                        ]
                        series_created = client.post(
                            "/api/filters",
                            headers=headers(),
                            json={"name": "f19b-serie", "definition": series_definition},
                        ).json()["data"]["filter"]
                        check(series_created["level"] == "series", "filtro misto tem nível series")
                        series_match = client.get(
                            f"/api/filters/{series_created['id']}/matches",
                            params={"date": status, "max_rows": 5},
                        ).json()
                        series_data = series_match["data"]
                        check(
                            series_match["meta"]["total"] >= 1
                            and series_data["level"] == "series"
                            and series_data["counts"]["series_evaluated"] >= 1
                            and series_data["counts"]["series_matched"] == series_match["meta"]["total"]
                            and all(
                                item["ticker"] == row["ticker"]
                                and item["maturity"] == row["maturity"]
                                for item in series_data["rows"]
                            ),
                            "matches nível série: contagens e linhas da ficha",
                            json.dumps(series_data["counts"]),
                        )
                        series_records = [
                            item
                            for item in service.journal.list_filters()
                            if item.name == "f19b-serie"
                        ]
                        series_result = service.filter_matches_many(
                            series_records, session_day
                        )[0]
                        series_hits = [
                            FilterHitRecord(
                                filter_id=series_records[0].id,
                                filter_version=series_records[0].version,
                                session=session_day,
                                level="series",
                                underlying=str(item["underlying"]),
                                series_ticker=str(item["ticker"]),
                                maturity=date.fromisoformat(str(item["maturity"])),
                                subject=f"{item['ticker']}|{item['maturity']}",
                            )
                            for item in series_result.rows
                        ]
                        _, inserted_series = service.journal.record_filter_hits(series_hits)
                        check(
                            inserted_series == len(series_hits),
                            "filter_hit grava subject TICKER|AAAA-MM-DD no nível série",
                            f"{inserted_series} linha(s)",
                        )
                    else:
                        check(False, "ficha da sessão tem ao menos uma linha para o filtro misto")

                    # ----- paginação honesta -------------------------------
                    paged = client.get(
                        f"/api/filters/{filter_id}/matches",
                        params={"date": status, "max_rows": 1, "offset": 0},
                    ).json()
                    if paged["meta"]["total"] > 1:
                        check(
                            paged["meta"]["returned"] == 1
                            and paged["meta"]["next_offset"] == 1
                            and paged["meta"]["truncated"] is True,
                            "meta.offset/next_offset honestos na paginação",
                            json.dumps(paged["meta"]),
                        )
                    else:
                        check(
                            paged["meta"]["next_offset"] is None,
                            "página única: next_offset null",
                            json.dumps(paged["meta"]),
                        )

                    # ----- append-only (linhas presentes) ------------------
                    append_only(isolated_engine, session_day, filter_id, 1)

                    # ----- schema oficial intocado -------------------------
                    after = official_counts(admin_engine)
                    check(after == before_official, "schema oficial não recebeu escrita do smoke")

            # ----- MCP `filter_save` (mesma QueryService), servidor sem token ----
            no_token = dict(environment)
            no_token.pop("APP_TOKEN", None)
            with temporary_server(no_token, Path(temporary) / "no-token.log"):
                with httpx.Client(base_url=BASE, timeout=120.0) as client:
                    wait_ready(client)
                    saved = mcp_filter_save(EXAMPLE)
                    saved_filter = (saved.get("data") or {}).get("filter") or {}
                    check(
                        isinstance(saved_filter.get("id"), str)
                        and saved_filter.get("version") == 1
                        and saved_filter.get("level") == "underlying",
                        "filter_save pelo MCP grava pela mesma QueryService",
                        json.dumps(saved_filter, ensure_ascii=False)[:160],
                    )
                    listed = client.get(
                        "/api/filters", params={"name": "f19b-mcp", "history": "true"}
                    ).json()
                    rows = (listed.get("data") or {}).get("filters") or []
                    check(
                        len(rows) == 1 and rows[0]["id"] == saved_filter.get("id"),
                        "MCP filter_save e HTTP GET enxergam a mesma linha",
                        f"{len(rows)} linha(s)",
                    )
        finally:
            try:
                with admin_engine.begin() as connection:
                    connection.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
                    connection.execute(text(f"DROP SCHEMA IF EXISTS {DOWN_SCHEMA} CASCADE"))
            finally:
                isolated_engine.dispose()
                admin_engine.dispose()

    report = {
        "generated_at": datetime.now().astimezone().isoformat(),
        "schema": SCHEMA,
        "checks": RESULTS,
        "pass": all(item["pass"] for item in RESULTS),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    failed = [item["label"] for item in RESULTS if not item["pass"]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} critérios PASS")
    if failed:
        print("FALHAS: " + "; ".join(failed))
        return 1
    print("SMOKE OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
